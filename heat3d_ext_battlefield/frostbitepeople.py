"""
Battlefield 6 soldiers: a figure per operator with his kit and a typical rifle, posed as the game stands him, from
the user's own install.

- Who: the operators' art, `characters` table, `common/characters/mp/main/<operator>/`: the outfit `set/set_001/`
  (body, headgear, backpack, cloth) and the face `face/_base/`. Which side an operator fights for (NATO or Pax
  Armata) and his class (assault, engineer, support, recon) come from the levels' shared team and kit lists.
- How he stands: the game's third-person skeleton and its rifle idle pose (`frostbitepose`); the vertices are skinned
  to it (eight joints a vertex; a mesh's own extra bones - pouches, straps - move with the joint they hang on).
- The rifle: the class's typical one, put together from its parts (`weapons` table), in the pose's weapon joint.
- `rig`: the pose's joints, for a viewer that walks, crouches or lays the figure down.

Left out: first-person arms, name patches (the art holds a test picture), hair strands, eyelashes, simulated helpers.
"""

from __future__ import annotations

import hashlib
import re
from functools import cached_property
from pathlib import Path

import numpy as np

from .frostbite import UnsupportedFrostbite
from .frostbitegear import VehicleLooks
from .soldiergear import pretty

ROOT = "common/characters/mp/main/"
OUTFIT = "set_001"
OPERATOR = re.compile(r"^common/characters/mp/main/(cha\d+[a-z]+)/set/set_001/\1_set_001_mesh$")
#: An outfit's meshes besides the body, by the end of their names.
WORN = ("headgear", "helmet", "backpack", "cloth", "headgear_cloth", "backpack_cloth", "ghillie", "ghillie_cloth",
        "velcro", "headgear_velcro", "backpack_velcro")
FACE = ("face_base_standard", "face_parts_standard")
SIDES = {"alliance": "nato", "coalition": "pax"}
SIDE_NAMES = {"nato": "NATO", "pax": "Pax Armata"}
#: The full level is the game's finest one after which the next has fewer triangles than this.
FULL_MIN = 40000
CLASSES = ("assault", "engineer", "support", "recon")
TEAM_LIST = re.compile(r"/gamemodes/_shared/teams/bfteamdata_(alliance|coalition)$")
CLASS_LIST = re.compile(r"/modbuilder_characterlist_(assault|engineer|support|recon)$")
OPERATOR_ASSET = re.compile(r"/(?:u_character|cd|character)_(cha\d+[a-z]+)$")

#: The typical weapon of each side's classes: (weapon folder, its parts).
RIFLES = {
    ("nato", "assault"): ("assaultrifle/hk433", ("base", "barrel420mm", "magazine", "sight")),
    ("nato", "engineer"): ("carbine/m4a1", ("base", "barrel12inch", "magazine", "ironsights", "frontironsights", "muzzle")),
    ("nato", "support"): ("mg/m250", ("base", "457mmbarrel", "magazine", "sight")),
    ("nato", "recon"): ("boltaction/m2010esr", ("base", "barrel26in", "magazine5rnd", "+nx84")),
    ("pax", "assault"): ("assaultrifle/6p67", ("base", "barrel415mm", "magazine30rd", "muzzle", "sights")),
    ("pax", "engineer"): ("carbine/ak205", ("base", "barrel314mm", "handguard", "magazine", "sights314mm", "stock")),
    ("pax", "support"): ("mg/pkm", ("base", "barrel603mm", "handguard", "magpolymer", "muzzle", "sight")),
    ("pax", "recon"): ("boltaction/sv98m", ("base", "barrel650mm", "magazine", "muzzle", "+1p885")),
}


#: Weapons whose barrel does not start at the magazine: how far forward it goes, metres.
BARREL_FORWARD = {"mg/pkm": 0.18}
#: Weapon joints a barrel and what sits at its muzzle hang on (`Wep_Barrel_ATT` .. `Wep_Muzzle_FX`).
BARREL_BONES = range(4, 9)
#: How far before a magazine's front the chamber (the barrel's back end) (the part of it in the well) sits, metres.
CHAMBER = 0.01
#: A shift smaller than this is left out: the front sight standing on the barrel would leave it.
SHIFT_MIN = 0.03


def barrel_length(part: str) -> float | None:
    """A barrel part's length by its name (`barrel420mm`, `barrel26in`), metres."""
    m = re.search(r"(\d+)(mm|in)", part)
    if m is None:
        return None
    return int(m.group(1)) * (0.001 if m.group(2) == "mm" else 0.0254)


def barrel_shift(muzzle: float, length: float | None, magazine: float | None) -> float:
    """How far forward a barrel goes on its weapon. Every barrel is made with its muzzle at the same place whatever
    its length; the weapon moves its barrel joint. Here from the weapon itself: the chamber sits at the front of the
    magazine."""
    if length is None or magazine is None:
        return 0.0
    shift = float(magazine + CHAMBER - (muzzle - length))
    return shift if abs(shift) >= SHIFT_MIN else 0.0


def to_frame(v: np.ndarray) -> np.ndarray:
    """Frostbite (x left, y up, z forward) -> the figure frame (x forward, y up, z right)."""
    v = np.asarray(v, np.float64)
    return np.stack([v[..., 2], v[..., 1], -v[..., 0]], -1)


def skin(positions: np.ndarray, bones: np.ndarray, weights: np.ndarray, matrices: np.ndarray) -> np.ndarray:
    """Vertices moved by their joints: `bones`, `weights` (n, k), `matrices` (joints, 4, 4) from bind to pose."""
    w = np.asarray(weights, np.float64)
    total = w.sum(1, keepdims=True)
    w = np.where(total > 0, w / np.maximum(total, 1e-9), 0)
    w[total[:, 0] <= 0, 0] = 1.0
    m = np.einsum("vk,vkij->vij", w, matrices[bones][..., :3, :])
    p = np.asarray(positions, np.float64)
    return np.einsum("vij,vj->vi", m[..., :3], p) + m[..., 3]


#: Joints as the viewer's `rig` names them -> the skeleton's.
RIG_BONES = {"pelvis": "Hips", "spine": "Spine1", "neck": "Neck", "head": "Head",
             "hip_l": "LeftUpLeg", "knee_l": "LeftLeg", "ankle_l": "LeftFoot",
             "hip_r": "RightUpLeg", "knee_r": "RightLeg", "ankle_r": "RightFoot",
             "shoulder_l": "LeftArm", "elbow_l": "LeftForeArm", "wrist_l": "LeftHand",
             "shoulder_r": "RightArm", "elbow_r": "RightForeArm", "wrist_r": "RightHand"}


def section_influences(section, buffers: bytes, name: str) -> tuple[np.ndarray, np.ndarray] | None:
    """(bones (n, k) with render bones as -1 - k, weights) of a section's vertices, or None for a rigid one."""
    from .frostbitemesh import _element

    el = {e[0]: e for e in section.elements}
    if 2 not in el:
        return None
    index, weight = {23: ("<u2", 4), 13: ("<u1", 4)}, {13: ("<u1", 4)}
    bones = [_element(buffers, section, el[k], index, name).astype(np.int64) for k in (2, 3) if k in el]
    if 4 in el:
        weights = [_element(buffers, section, el[k], weight, name) for k in (4, 5) if k in el][: len(bones)]
        bones = bones[: len(weights)]
    else:
        weights = [np.tile([255.0, 0, 0, 0], (section.vertex_count, 1))]
        bones = bones[:1]
    b = np.hstack(bones)
    return np.where(b & 0x8000, -1 - (b & 0x7FFF), b), np.hstack(weights)


#: The maps every eye is made of: the white of the eye, and an iris that fills its map to `IRIS_EDGE` of the half width.
EYE_MAPS = ("common/characters/_shared/facerig/textures/t_eye_sclera_c", "common/characters/_shared/facerig/textures/t_eye_iris_brown_c")
#: How wide the iris lies on the white's map (its radius, in the map's width), and in its own.
IRIS_ON_EYE, IRIS_EDGE = 0.2, 0.41


def eye_image(sclera: np.ndarray, iris: np.ndarray, side: int = 128) -> np.ndarray:
    """An eyeball's colour map: the iris in the middle of the white, which the shader lays there from its own map."""
    c = (np.arange(side) + 0.5) / side - 0.5
    x, y = np.meshgrid(c, c)
    at = lambda im, u, v: im[np.clip((v * im.shape[0]).astype(int), 0, im.shape[0] - 1),  # noqa: E731
                             np.clip((u * im.shape[1]).astype(int), 0, im.shape[1] - 1), :3].astype(np.float32)
    k = IRIS_EDGE / IRIS_ON_EYE
    edge = np.clip((IRIS_ON_EYE - np.hypot(x, y)) * side / 2, 0, 1)[..., None]
    out = at(sclera, x + 0.5, y + 0.5) * (1 - edge) + at(iris, x * k + 0.5, y * k + 0.5) * edge
    return np.round(out).astype(np.uint8)


class PeopleLooks(VehicleLooks):
    """The materials of characters and weapons: as a vehicle's, but a face's skin is the texture beside it (its shader
    block names none)."""

    #: Set by the caller: face mesh -> skin texture.
    skins: dict = {}

    def _material(self, mesh, name, block, default, made=None):
        from . import looks

        if name.lower().startswith("eye") and self.links.colour_map(mesh, name, block) is None:
            maps = [self._image(n) if n in self.links.headers else None for n in EYE_MAPS]
            if all(m is not None for m in maps):
                def eye():
                    m = looks.textured("eye", eye_image(*maps), "paint", key="eye")
                    m.update(roughness=0.2, metallic=0.0)
                    return m

                return self.unit.index(("eye",), eye)
        skin_map = self.skins.get(mesh) if name.lower().startswith("head") else None
        if skin_map is None and self.links.colour_map(mesh, name, block) is None:
            # A block that names no texture (a ghillie's net): the mesh's own, by its name.
            folder, stem = mesh.rsplit("/", 1)
            own = f"{folder}/textures/t_{re.sub('_mesh$', '', stem)}_cs"
            skin_map = own if own in self.links.headers else None
        if skin_map is None or made is not None or looks.kind_of(name) == "glass":
            return super()._material(mesh, name, block, default, made)
        im = self._image(skin_map)
        if im is None:
            return self.unit.index(("skin", "flat"), lambda: looks.flat(name, "paint", (0.62, 0.45, 0.36)))

        def make():
            m = looks.textured(skin_map.rsplit("/", 1)[-1], im[..., :3], "paint", key=skin_map)
            m.update(roughness=0.6, metallic=0.0)
            n = skin_map.rsplit("_", 1)[0] + "_nmt"
            nm = self._image(n, looks.DETAIL_SIDE, alpha=True) if n in self.links.headers else None
            return looks.with_maps(m, looks.normal_map(nm, two_channel=True) if nm is not None else None, None, key=skin_map)

        return self.unit.index(("skin", skin_map), make)


def operators(names) -> list[str]:
    return sorted({m.group(1) for n in names if (m := OPERATOR.match(n))})


def code_name(operator: str) -> str:
    return re.sub(r"^cha\d+", "", operator)


#: One look of a character's face, as a level's tables name it.
FACE_LOOK = re.compile(r"^(common/characters/.+/cha\d+[a-z]+)/face/(face_\d+)/u_pf_\w+$")


def lent_faces(level, ids) -> dict[str, tuple[str, str]]:
    """{operator: (the folder of the character whose face he has, which look of it)} from a level's table, for the
    `ids` given: what his own assets there refer to. A masked operator has none."""
    from .frostbiteebx import partition_guid, read_partition

    faces = {partition_guid(level.read(level.ebx[n].location)): (m.group(1), m.group(2))
             for n in level.ebx for m in (FACE_LOOK.match(n),) if m}
    out: dict[str, tuple[str, str]] = {}
    for n in sorted(level.ebx):
        m = re.match(re.escape(ROOT) + r"(cha\d+[a-z]+)/", n)
        if m is None or m.group(1) not in ids or m.group(1) in out:
            continue
        for g, _i in read_partition(level.read(level.ebx[n].location), n).imports:
            if g in faces:
                out.setdefault(m.group(1), faces[g])
    return out


def skin_of(face: str, textures, look: str = "face_001") -> str | None:
    """The skin of the face in folder `face` (`.../cha0009roar`): that look's, else the first there is."""
    who = face.rsplit("/", 1)[-1]
    looks = re.compile(re.escape(face) + rf"/face/face_\d+/textures/t_{who}_face_\d+_cs$")
    own = f"{face}/face/{look}/textures/t_{who}_{look}_cs"
    return own if own in textures else next((n for n in sorted(textures) if looks.match(n)), None)


def rosters(cat, only: set[str]) -> tuple[dict[str, str], dict[str, str]]:
    """({operator: side}, {operator: class}) from a level table's team and kit lists: each list refers to its
    operators' assets."""
    from .frostbiteebx import partition_guid, read_partition

    lists = [(n, m) for n in cat.ebx for m in (TEAM_LIST.search(n) or CLASS_LIST.search(n),) if m]
    if not lists:
        return {}, {}
    assets = {}
    for n in cat.ebx:
        m = OPERATOR_ASSET.search(n)
        if m and m.group(1) in only:
            assets[partition_guid(cat.read(cat.ebx[n].location))] = m.group(1)
    side: dict[str, str] = {}
    role: dict[str, str] = {}
    for n, m in lists:
        for g, _i in read_partition(cat.read(cat.ebx[n].location), n).imports:
            who = assets.get(g)
            if who is None:
                continue
            if m.group(1) in SIDES:
                side.setdefault(who, SIDES[m.group(1)])
            else:
                role.setdefault(who, m.group(1))
    return side, role


def tables(install: Path) -> dict[str, Path]:
    base = Path(install) / "Data" / "Win32"
    return {t: base / f"{t}.toc" for t in ("characters", "weapons", "globals")}


def available(install: Path) -> bool:
    return all(p.is_file() for p in tables(install).values())


def detail_tables(install: Path, table: str) -> list[Path]:
    """The high-resolution texture pack's tables of `characters` or `weapons`, where it is installed."""
    return sorted(Path(install).glob(f"Update/*/Data/Win32/installation/detail/*/{table}.toc"))


class Soldiers:
    """The operators of a Battlefield 6 install and what each is made of."""

    def __init__(self, install: Path, textures: bool = True):
        from .frostbitebundle import LevelCatalogue

        self._tables = tables(install)
        self.install, self.textures = Path(install), textures
        self.cat = LevelCatalogue(self._tables["characters"], detail_tables(install, "characters"))
        self.ids = operators(self.cat.res)
        self.side: dict[str, str] = {}
        self.role: dict[str, str] = {}
        self._faces: dict[str, tuple[str, str]] = {}
        for toc in sorted(Path(install).glob("Data/Win32/game/glaciermp/levels/mp_*/mp_*.toc")):
            try:
                level = LevelCatalogue(toc)
                side, role = rosters(level, set(self.ids))
                faces = lent_faces(level, {w for w in self.ids
                                           if f"{ROOT}{w}/face/_base/{w}_face_base_standard_mesh" not in self.cat.res})
            except (UnsupportedFrostbite, OSError, ValueError):
                continue
            if side:
                self.side, self.role, self._faces = side, role, faces
                break
        self._render: dict[str, list[int]] = {}

    @cached_property
    def arms(self):
        from .frostbitebundle import LevelCatalogue

        return LevelCatalogue(self._tables["weapons"], detail_tables(self.install, "weapons"))

    @cached_property
    def skeleton(self):
        from .frostbitebundle import LevelCatalogue
        from .frostbitepose import Skeleton

        return Skeleton(LevelCatalogue(self._tables["globals"]))

    @cached_property
    def bind_inverse(self) -> np.ndarray:
        return np.linalg.inv(self.skeleton.bind_world)

    @cached_property
    def _looks(self):
        return (PeopleLooks(self.cat), PeopleLooks(self.arms)) if self.textures else (None, None)

    def describe(self) -> list[dict]:
        """Every operator as {id, name, names, side, role, code, rifle}; the first of each side's class stands for the
        class (`battlefield-6-soldier:nato:assault`). An operator without a class carries his side's classes'
        weapons in turn."""
        out, first, turn = [], set(), 0
        for who in self.ids:
            side, role, code = self.side.get(who), self.role.get(who), code_name(who).capitalize()
            carries = role
            if carries is None:
                carries = CLASSES[turn % 2]
                turn += 1
            label = SIDE_NAMES.get(side or "", "Battlefield 6")
            name = f"{label} {(role or 'operator').capitalize()} ({code})"
            names = [f"battlefield-6-soldier:{side or 'any'}:{code.lower()}", name, who]
            if side and role and (side, role) not in first:
                first.add((side, role))
                names += [f"battlefield-6-soldier:{side}:{role}", f"{label} {role.capitalize()}"]
            out.append({"id": who, "name": name, "names": names, "side": side, "role": role, "code": code.lower(), "faction": label,
                        "carries": (side or "nato", carries),
                        "weapon": pretty(RIFLES[(side or "nato", carries)][0].rsplit("/", 1)[-1])})
        return out

    def face(self, who: str) -> tuple[str, str]:
        """(the folder of the character whose face he has, its look)."""
        return self._faces.get(who, (f"{ROOT}{who}", "face_001"))

    def meshes(self, who: str) -> list[str]:
        base = f"{ROOT}{who}/"
        o = f"{base}set/{OUTFIT}/{who}_{OUTFIT}"
        face = self.face(who)[0]
        want = [f"{o}_mesh"] + [f"{o}_{w}_mesh" for w in WORN] + [f"{face}/face/_base/{face.rsplit('/', 1)[-1]}_{f}_mesh" for f in FACE]
        return [n for n in want if n in self.cat.res]

    def rifle(self, carries: tuple[str, str]) -> list[str]:
        """The meshes of a class's weapon, the receiver first (a scope's lies in the weapon's own frame too)."""
        folder, parts = RIFLES[carries]
        stem = f"common/hardware/weapons/{folder}/art/ob_wep_{folder.replace('/', '_')}"
        out = []
        for p in parts:
            if p.startswith("+"):
                o = p[1:]
                n = f"common/hardware/weapons/_attachments/sniperoptic/{o}/art/ob_wepatt_sniperoptic_{o}_base_3p_mesh"
            else:
                n = f"{stem}_{p}_3p_mesh"
            if n in self.arms.res:
                out.append(n)
        return out

    def fingerprint(self, d: dict) -> str:
        parts = [(n, self.cat.res[n].location) for n in self.meshes(d["id"])]
        parts += [(n, self.arms.res[n].location) for n in self.rifle(d["carries"])]
        return hashlib.sha1(repr((d["name"], d["names"], parts)).encode()).hexdigest()[:16]

    def _render_joints(self, mesh: str) -> list[int]:
        from .frostbiteebx import read_partition
        from .frostbitepose import render_bone_joints, render_bone_parents

        if mesh not in self._render:
            data = re.sub(r"_mesh$", "_renderbonesdata", mesh)
            parents = []
            if data in self.cat.ebx:
                parents = render_bone_parents(read_partition(self.cat.read(self.cat.ebx[data].location), data))
            self._render[mesh] = render_bone_joints(parents, len(self.skeleton.names))
        return self._render[mesh]

    def _levels(self, cat, looks, mesh: str, matrices, rigid=None, forward: float = 0.0) -> list[tuple]:
        """Each level of detail of a mesh as one part (verts, faces, uvs, mats) in the figure frame. `matrices`: each
        joint's bind-to-pose matrix; `rigid`: one matrix for the whole mesh (a weapon's parts), `forward` how far its
        barrel goes forward first (`barrel_shift`)."""
        from .frostbitemesh import decode_sections, read_meshset
        from .modelpack import merge_geo

        ms = read_meshset(cat.read(cat.res[mesh].location), mesh)
        spare = self.skeleton.at.get("Spine2", 0)
        out = []
        for lod in ms.lods:
            try:
                buf = cat.chunk(lod.chunk)
                sections = decode_sections(lod, buf, mesh)
            except UnsupportedFrostbite:
                if not out:
                    raise
                continue
            items = []
            for g in sections:
                s = lod.sections[g.index]
                if re.search(r"shadow|zonly|_1p(_|$)|proxy", s.material or "", re.I):
                    continue
                v = np.asarray(g.positions, np.float64)
                if rigid is not None:
                    inf = section_influences(s, buf, mesh) if forward else None
                    if inf is not None:
                        v = v.copy()
                        v[np.isin(inf[0][:, 0], list(BARREL_BONES)), 2] += forward
                    v = v @ rigid[:3, :3].T + rigid[:3, 3]
                else:
                    inf = section_influences(s, buf, mesh)
                    if inf is None:
                        head = matrices[self.skeleton.at["Head"]]
                        v = v @ head[:3, :3].T + head[:3, 3]
                    else:
                        b, w = inf
                        extra = self._render_joints(mesh)
                        table = np.array([extra[k] if k < len(extra) else spare for k in range(max(1, int(-b.min())))])
                        b = np.where(b < 0, table[np.clip(-1 - b, 0, len(table) - 1)], b)
                        v = skin(v, np.clip(b, 0, len(matrices) - 1), w, matrices)
                f = np.asarray(g.faces, np.int64).reshape(-1, 3)
                if looks is None:
                    items.append((to_frame(v), f))
                else:
                    uv = g.uvs if g.uvs is not None else np.zeros((len(v), 2), np.float32)
                    items.append((to_frame(v), f, uv, np.full(len(f), looks.of_section(mesh, s))))
            if items:
                out.append(merge_geo(items))
            elif not out:
                return []
        return out

    def build(self, d: dict, stance: str = "stand") -> tuple[list, dict | None, list[dict] | None, list[str]]:
        """(levels for `modelpack.Pack.add`, rig, materials, notes) of one operator."""
        from . import rig
        from .looks import Looks
        from .modelpack import merge_geo

        world = self.skeleton.stance(stance)
        moves = world @ self.bind_inverse
        hold = world[self.skeleton.at["Wep_Align"]]
        looks, arm_looks = self._looks
        materials = None
        if looks is not None:
            unit = Looks()
            for lk in (looks, arm_looks):
                lk.unit, lk.mesh, lk._sections = unit, None, {}
            who = d["id"]
            face, look = self.face(who)
            skin_map = skin_of(face, looks.links.headers, look)
            looks.skins = {n: skin_map for n in self.meshes(who)} if skin_map else {}
            materials = unit.items
        parts, notes = [], []
        for n in self.meshes(d["id"]):
            try:
                parts.append(self._levels(self.cat, looks, n, moves))
            except UnsupportedFrostbite as exc:
                notes.append(f"{n.rsplit('/', 1)[-1]}: {exc}")
        if not parts or not parts[0]:
            raise UnsupportedFrostbite("no body")
        forward = self._barrel_forward(d["carries"])
        for n in self.rifle(d["carries"]):
            try:
                parts.append(self._levels(self.arms, arm_looks, n, moves, rigid=hold, forward=forward))
            except UnsupportedFrostbite as exc:
                notes.append(f"{n.rsplit('/', 1)[-1]}: {exc}")
        parts = [p for p in parts if p]
        levels = [(i, {"hull": merge_geo([p[min(i, len(p) - 1)] for p in parts])})
                  for i in range(max(len(p) for p in parts))]
        # The close-up level (over 100,000 triangles) is the game's for menus; a level holds many soldiers.
        while len(levels) > 3 and len(levels[1][1]["hull"][1]) >= FULL_MIN:
            levels.pop(0)
        pts = {j: to_frame(world[self.skeleton.at[b]][None, :3, 3])[0].tolist() for j, b in RIG_BONES.items()}
        block = rig.rig_block(pts, RIG_BONES, pose=f"rifle {stance}", armed=True)
        return levels, block, materials, notes

    def _barrel_forward(self, carries: tuple[str, str]) -> float:
        from .frostbitemesh import decode_sections, read_meshset

        if RIFLES[carries][0] in BARREL_FORWARD:
            return BARREL_FORWARD[RIFLES[carries][0]]
        muzzle = length = magazine = None
        for n in self.rifle(carries):
            part = n.rsplit("/", 1)[-1]
            if "barrel" not in part and "_mag" not in part:
                continue
            lod = read_meshset(self.arms.read(self.arms.res[n].location), n).lods[0]
            v = np.concatenate([g.positions for g in decode_sections(lod, self.arms.chunk(lod.chunk), n)])
            if "barrel" in part:
                muzzle, length = float(v[:, 2].max()), barrel_length(part)
            else:
                well = v[(v[:, 1] > 0) & (np.abs(v[:, 0]) < 0.012)]  # not the curved foot, nor a box beside it
                magazine = float(well[:, 2].max()) if len(well) else None
        return barrel_shift(muzzle, length, magazine) if muzzle is not None else 0.0
