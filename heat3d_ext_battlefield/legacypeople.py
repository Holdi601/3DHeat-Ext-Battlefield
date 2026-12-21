"""
The soldiers of Battlefield 4 and Battlefield 1 for the model pack: each side's classes in the kit they start with,
with a typical rifle, posed as the game stands them, from the user's own install.

Battlefield 4: `MpCharacter`, one outfit per side (US, Russia, China) and class; what it wears is listed by
`persistence/unlocks/soldiers/visual/mp/<side>/defaultcamo/<side>_<class>_mp_appearance_default_bpb`
(`MeshAndVariationPair`: a mesh and the variation that paints it). The skeleton is a `SkeletonAsset` partition of
any multiplayer level.

Battlefield 1: `characters/soldier_appearance/<army>/<army>_<class>_appearance` in the levels (the expansions' armies
in the expansions' levels): a list of pieces (`..._visualunlock`), each naming its mesh the same way or through an
object blueprint. The skeleton is only in the animation bank (`legacyanim.bank_skeleton`).

Both: a section's vertices name joints through its own palette (`palettes`), up to four with a weight each; they are
skinned from the skeleton's rest pose to the first key of the rifle idle clip (`legacyanim.Poses`), the rifle's
third-person mesh in the weapon joint.

Clothes (`PeopleLooks`): Battlefield 4 keeps their colour in `ColorMask` (its alpha says where the camouflage goes,
`CamoTile` repeated `CamoRepeat` times; `Diffuse` is a map of folds and weave, not a colour). Battlefield 1's are
drawn from a colour map as its vehicles are.
"""

from __future__ import annotations

import hashlib
import re
import struct
from functools import cached_property
from pathlib import Path

import numpy as np

from .frostbite import UnsupportedFrostbite
from .frostbitepeople import RIG_BONES, skin, to_frame
from .frostbitepose import quat_matrix
from .legacy import LegacyLevel
from .legacyanim import Poses, bank_skeleton, level_banks
from .legacyebx import Import, Ref
from .legacygear import VehicleLooks, Vehicles
from .legacymesh import INLINE_ALIGN, LAYOUTS, inline_buffers, read_meshset
from .soldiergear import pretty

#: Where a mesh section keeps its joint palette (pointer to u16s) and how many it lists (u8).
PALETTE = {"bf4": (0x28, 0x27), "bf1": (0x44, 0x41)}
#: The rifle idle clips of both games, by stance.
CLIPS = {"stand": "Rifle_StandIdle_Pose", "crouch": "Rifle_CrouchIdle_Pose", "prone": "Rifle_ProneIdle_Pose"}
WEAPON_JOINT = "Wep_Root"
#: The joints of a weapon in the order Battlefield 4's weapon animations list them, by how many they list (their channel
#: list is in no bank; Battlefield 1's, which names them, has the same order).
_FRONT = ["Extra1", "Trigger", "Slide", "Grenade1", "Grenade2", "Mag", "Mag_Ammo", "Physic1", "Physic2", "Physic3"]
_BACK = ["Bipod1", "Bipod2", "Bipod3", "Extra2", "Extra3"]
WEAPON_JOINTS = {
    21: [*_FRONT, *(f"Belt{k}" for k in range(1, 6)), *_BACK, "Aim"],
    33: [*_FRONT, "Physic4", "Physic5", *(f"Belt{k}" for k in range(1, 11)), *_BACK, "Extra4", "Extra5", "Scope1",
         "Scope2", "Mag_Extra1", "Aim"],
}
#: Weapons of light steel, whose wood cannot be told apart by its colour.
ALL_METAL = re.compile(r"maxim", re.I)
#: The animation that holds where a weapon's own parts stand.
WEAPON_POSE = "IK_NoAddon_StandPose"
#: Pieces that hang on the head as a whole (their vertices name no joints).
ON_HEAD = re.compile(r"head|helm|hat|cap(?!e)|face|mask|goggle|glasses", re.I)
#: Sections that are not the soldier as others see him.
SKIP = re.compile(r"shadow|zonly|_1p(_|$)|proxy|eyelash|hair_?card", re.I)


def palettes(res: bytes, generation: str) -> list[list[np.ndarray]]:
    """The joints each section of each level of detail draws with: a vertex's indices count in its section's list."""
    lay, (at_list, at_count) = LAYOUTS[generation], PALETTE[generation]
    out = []
    for at in struct.unpack_from(f"<{lay['slots']}q", res, lay["lods"]):
        if not 0 < at < len(res):
            continue
        (n,) = struct.unpack_from("<I", res, at + lay["count"])
        (first,) = struct.unpack_from("<q", res, at + lay["sections_at"])
        sections = []
        for k in range(n):
            s = first + k * lay["section"]
            (where,), count = struct.unpack_from("<q", res, s + at_list), res[s + at_count]
            ok = 0 < where and where + 2 * count <= len(res)
            sections.append(np.frombuffer(res, "<u2", count, where).astype(np.int64) if ok else np.zeros(0, np.int64))
        out.append(sections)
    return out


def influences(section, buffers: bytes, palette: np.ndarray, name: str) -> tuple[np.ndarray, np.ndarray] | None:
    """(joints (n, k), weights) of a section's vertices, or None for one without joints."""
    from .frostbitemesh import _element

    el = {e[0]: e for e in section.elements}
    if 2 not in el or not len(palette):
        return None
    index, weight = {12: ("<u1", 4), 13: ("<u1", 4), 22: ("<u2", 4), 23: ("<u2", 4)}, {12: ("<u1", 4), 13: ("<u1", 4)}
    bones = [_element(buffers, section, el[k], index, name).astype(np.int64) for k in (2, 3) if k in el]
    if 4 in el:
        weights = [_element(buffers, section, el[k], weight, name) for k in (4, 5) if k in el]
        bones = bones[: len(weights)]
        weights = weights[: len(bones)]
    else:
        weights, bones = [np.tile([255.0, 0, 0, 0], (section.vertex_count, 1))], bones[:1]
    b, w = np.hstack(bones), np.hstack(weights)
    inside = b < len(palette)
    return palette[np.where(inside, b, 0)], np.where(inside, w, 0)


def drape(cloth: np.ndarray, body: list[tuple], moves: np.ndarray, near: int = 12) -> np.ndarray:
    """Cloth the game simulates (coat tails, capes: no joints of its own), hung on the pose: each vertex moves as the
    skinned clothes nearest to it at rest do. `body`: (rest positions, joints, weights) of each of them."""
    k = max(j.shape[1] for _v, j, _w in body)
    pad = lambda x: np.pad(x, ((0, 0), (0, k - x.shape[1])))  # noqa: E731
    v = np.concatenate([p for p, _j, _w in body])
    joints = np.concatenate([pad(j) for _p, j, _w in body])
    weights = np.concatenate([pad(np.asarray(w, np.float64)) for _p, _j, w in body])
    use = np.flatnonzero(weights.sum(1) > 0)[:: max(1, len(v) // 20_000)]
    v, joints, weights = v[use].astype(np.float32), joints[use], weights[use] / weights[use].sum(1, keepdims=True)
    out = np.empty_like(cloth)
    near = min(near, len(v))
    for at in range(0, len(cloth), 512):
        p = cloth[at : at + 512]
        d = ((p[:, None].astype(np.float32) - v[None]) ** 2).sum(2)
        i = np.argpartition(d, near - 1, 1)[:, :near]
        share = 1 / (np.take_along_axis(d, i, 1) + 1e-4)
        w = weights[i] * (share / share.sum(1, keepdims=True))[..., None]
        m = np.einsum("vnk,vnkij->vij", w, moves[joints[i]][..., :3, :])
        out[at : at + 512] = np.einsum("vij,vj->vi", m[..., :3], p) + m[..., 3]
    return out


def weapon_pose(bank) -> dict[str, np.ndarray]:
    """{channel: value} of a weapon's parts (its magazine in its well, its bipod folded) from its own bank."""
    from .legacyanim import first_key

    for a in bank.assets:
        if bank.kind(a) != "RawAnimationAsset":
            continue
        x = bank.read(a)
        names = WEAPON_JOINTS.get(x.get("QuatCount"))
        if (not x["__name"].startswith(WEAPON_POSE) or x.get("base", {}).get("Additive") or names is None
                or x["Vec3Count"] != len(names)):
            continue
        key = first_key(x)
        if key is None:
            continue
        out = {}
        for k, n in enumerate(names):
            if n != "Aim":  # hangs on the soldier's chest, not on the weapon
                out[f"Wep_{n}.q"], out[f"Wep_{n}.t"] = key[k], key[len(names) + k]
        return out
    return {}


class Skeleton:
    """A soldier's joints: names, parents and rest pose, and any pose given as channels (`legacyanim.Poses.pose`)."""

    def __init__(self, names: list[str], parents: list[int], local: np.ndarray):
        self.names, self.parents, self.local = names, parents, np.asarray(local, np.float64)
        self.at = {n: i for i, n in reversed(list(enumerate(names)))}
        self.bind = self.world({})

    @classmethod
    def of_asset(cls, fields: dict) -> Skeleton:
        """A `SkeletonAsset` partition's (its matrices hold right, up, forward and place as rows)."""
        local = []
        for t in fields["LocalPose"]:
            a, m = np.asarray(t, np.float64).reshape(4, -1), np.eye(4)
            m[:3, :3], m[:3, 3] = a[:3, :3].T, a[3, :3]
            local.append(m)
        return cls(list(fields["BoneNames"]), [int(p) for p in fields["Hierarchy"]], np.array(local))

    @classmethod
    def of_bank(cls, names: list[str], parents: list[int], rest: dict[str, np.ndarray]) -> Skeleton:
        return cls(names, parents, _posed(names, np.tile(np.eye(4), (len(names), 1, 1)), rest))

    def world(self, pose: dict[str, np.ndarray]) -> np.ndarray:
        """Each joint's place (4 x 4) in a pose; what the pose does not name stays at rest."""
        local = _posed(self.names, self.local, pose)
        out = np.empty_like(local)
        for i, p in enumerate(self.parents):
            out[i] = out[p] @ local[i] if p >= 0 else local[i]
        return out


def _posed(names: list[str], local: np.ndarray, pose: dict[str, np.ndarray]) -> np.ndarray:
    out = np.array(local, np.float64)
    for i, n in enumerate(names):
        q, t = pose.get(f"{n}.q"), pose.get(f"{n}.t")
        if q is not None:
            out[i, :3, :3] = quat_matrix(np.asarray(q, np.float64))
        if t is not None:
            out[i, :3, 3] = np.asarray(t, np.float64)[:3]
    return out


class PeopleLooks(VehicleLooks):
    """The materials of soldiers and their weapons."""

    #: {mesh: the variation it is worn in}, set per soldier.
    worn: dict = {}

    def begin(self, bundles: list[str] | None, worn: dict[str, int]):
        """Reset for one soldier; `bundles` whose variation databases paint him (None: all there are)."""
        self.for_unit("")
        for db in self.dbs.values() if bundles is None else [self.dbs.get(b.rsplit("/", 1)[-1].lower()) for b in bundles]:
            if db:
                self.mats.read_variation_db(db)
        self.worn = worn
        self._materials = {}
        return self

    def materials(self, mesh: str, variation: int = 0, source=None) -> list:
        return super().materials(mesh, variation or self.worn.get(mesh, 0), source)

    def second_uv(self, mesh: str, index: int) -> bool:
        """Never: clothes and weapons lay their colour map on by the first coordinates, unlike vehicles."""
        return False

    def _recipe(self, mat, mats: list, name: str, mesh: str, index: int) -> dict:
        t, v = mat.textures, mat.vectors
        if t.get("colormask"):
            num = lambda k, d: float(v[k][0]) if k in v and v[k][0] else d  # noqa: E731
            r = {"kind": "cloth", "name": name, "texture": t["colormask"], "camo": t.get("camotile"),
                 "repeat": num("camorepeat", 1.0), "normal": t.get("normal")}
            r["key"] = ("cloth", r["texture"], r["camo"], r["repeat"], r["normal"])
            return r
        if not mat.texture:
            for key, make in (("iriscolor", _eye), ("eyemaincolor", _eye), ("tapecolor", _tape), ("opacity", _lens),
                              ("transp_mult", _lens)):
                if key in v:
                    m = make(name, v)
                    return {"kind": "made", "name": name, "made": m, "key": (key, m["colour"])}
        r = super()._recipe(mat, mats, name, mesh, index)
        nmo, smooth = t.get("normal_metalmask_ao"), t.get("basecolor_smoothness")
        if self.gen != "bf4" and r["kind"] != "glass":
            # Battlefield 1's soldiers: normal x, y, metal and occlusion in one map; a face's has roughness in blue.
            nro = t.get("normal")
            r.update(paint=None, kind="paint", normal=(nmo or nro, True) if nmo or nro else r["normal"], mask=None,
                     metal=(nmo, 2) if nmo else None, rough=(smooth, 3, "smooth") if smooth else None)
            if t.get("woodpattern") and nro and not ALL_METAL.search(mat.texture or ""):
                # A weapon: its colour map is grey where it is wood, the wood's grain and colour apart.
                tile = v.get("woodtiling")
                colour = v.get("camowoodcolor")
                r.update(wood=t["woodpattern"], woodTile=float(tile[0]) if tile is not None and tile[0] else 1.0, grain=nro,
                         stain=tuple(float(x) for x in colour[:3]) if colour is not None else (0.21, 0.14, 0.10),
                         rough=(mat.texture, 3, "smooth"))
            r["key"] = ("coat", mat.texture, nmo or nro, smooth, r.get("wood"), r.get("woodTile"), r.get("stain"))
        if r.get("second"):
            r.update(second=False, key=(*r["key"], "first"))
        return r

    def _make(self, r: dict, geos: list) -> dict:
        if r["kind"] == "made":
            return r["made"]
        if r["kind"] == "cloth":
            return self._cloth(r)
        m = super()._make(r, geos)
        if r.get("wood") and m.get("image") is not None:
            self._stain(m, r, geos)
        return m

    def _stain(self, m: dict, r: dict, geos: list) -> None:
        """A weapon's wood: the grain, tiled, in the stain's colour over the map's own light and dark."""
        from . import looks

        shape = m["image"].shape[:2]
        grain, wood = self.image(r["wood"], largest=512), self._wood(m["image"], r, geos)
        if grain is None or not (wood > 0.5).any():
            return
        field = _tiled(grain, shape, r["woodTile"])
        field = field / max(float(field.mean()), 1e-3) * np.asarray(r["stain"], np.float32)
        m["image"] = looks.painted(m["image"], wood, field)
        m["colour"] = looks.average(m["image"])

    def _wood(self, image: np.ndarray, r: dict, geos: list) -> np.ndarray:
        """Where a weapon's colour map is wood (0-1): where the normal map's alpha is off, when it draws such a mask;
        else the connected pieces of its surface that are light and grey (its metal is darker)."""
        from . import uvbake
        from .modelpack import pieces

        h, w = image.shape[:2]
        metal = self._channel((r["grain"], 3), (h, w))
        if metal is not None and (metal < 0.25).mean() > 0.03 and (metal > 0.5).mean() > 0.03:
            return np.clip(1.0 - metal / 0.5, 0, 1)
        tris, owner, first = [], [], 0
        for g in geos:
            f = np.asarray(g["faces"], np.int64).reshape(-1, 3)
            tris.append(np.asarray(g["uv"], np.float32)[f])
            _names, group = np.unique(pieces(f, len(g["uv"]))[f[:, 0]], return_inverse=True)
            owner.append(group.ravel() + first)
            first += int(group.max()) + 1 if len(group) else 0
        if not tris:
            return np.zeros((h, w), np.float32)
        tid, _bary = uvbake.raster(np.concatenate(tris), w, h)
        return light_pieces(image, np.where(tid >= 0, np.concatenate(owner)[np.maximum(tid, 0)], -1), first)

    def _cloth(self, r: dict) -> dict:
        from . import looks

        im = self.image(r["texture"], alpha=True)
        if im is None:
            return looks.flat(r["name"], "paint")
        rgb = np.ascontiguousarray(im[..., :3])
        mask = im[..., 3].astype(np.float32) / 255.0 if im.shape[2] == 4 else np.zeros(im.shape[:2], np.float32)
        camo = self.image(r["camo"], largest=1024) if r["camo"] and (mask > 0.5).any() else None
        if camo is not None:
            rgb = looks.painted(rgb, mask, _tiled(camo, rgb.shape[:2], r["repeat"]))
        key = "cloth " + hashlib.sha1(repr(r["key"]).encode()).hexdigest()[:12]
        m = looks.textured(r["texture"].rsplit("/", 1)[-1], rgb, "paint", key=key)
        m.update(roughness=0.85, metallic=0.0)
        n = self.image(r["normal"], alpha=True, largest=looks.DETAIL_SIDE) if r["normal"] else None
        return looks.with_maps(m, looks.normal_map(n, two_channel=False) if n is not None else None, None, key=key)


def light_pieces(image: np.ndarray, piece: np.ndarray, count: int) -> np.ndarray:
    """1 on the grey pieces of a map lighter than the split that best parts light from dark (Otsu's, each piece
    weighing its texels), 0 elsewhere; `piece`: which of `count` each texel is on, -1 none."""
    from . import uvbake

    on = piece >= 0
    rgb = image[..., :3].astype(np.float64)
    size = np.maximum(np.bincount(piece[on], minlength=count), 1e-9)
    mean = np.stack([np.bincount(piece[on], rgb[on][:, c], minlength=count) / size for c in range(3)], -1)
    grey = (mean.max(-1) - mean.min(-1) < 16) & (size > 1)
    light = mean.mean(-1)
    order = np.argsort(light[grey])
    v, n = light[grey][order], size[grey][order]
    if len(v) < 2:
        return np.zeros(piece.shape, np.float32)
    left, below = np.cumsum(n)[:-1], np.cumsum(n * v)[:-1]
    right, above = n.sum() - left, (n * v).sum() - below
    k = int(np.argmax(left * right * (below / left - above / right) ** 2))
    wood = grey & (light > (v[k] + v[k + 1]) / 2)
    out = np.where(on, wood[np.maximum(piece, 0)], False).astype(np.float32)
    return uvbake.grow(out, on)


def _tiled(image: np.ndarray, shape, times: float) -> np.ndarray:
    """A repeating pattern laid `times` times over a map of `shape`, linear RGB."""
    from . import looks, uvbake

    h, w = shape
    ys, xs = np.mgrid[0:h, 0:w]
    uv = np.stack([(xs + 0.5) / w, (ys + 0.5) / h], -1).astype(np.float32) * times
    return looks.to_linear(uvbake.sample_wrap(image[..., :3], uv).astype(np.float32) / 255.0)


def _eye(name: str, _v: dict) -> dict:
    return {"name": name, "image": None, "colour": (0.42, 0.36, 0.32), "kind": "paint", "roughness": 0.25, "metallic": 0.0}


def _tape(name: str, v: dict) -> dict:
    c = np.clip(np.asarray(v["tapecolor"][:3], np.float64), 0, 1) ** (1 / 2.2)
    return {"name": name, "image": None, "colour": tuple(float(x) for x in c), "kind": "paint", "roughness": 0.6, "metallic": 0.0}


def _lens(name: str, v: dict) -> dict:
    """Glasses and goggles: dark, as opaque as the game draws them."""
    seen = v["opacity"] if "opacity" in v else v["transp_mult"]
    return {"name": name, "image": None, "colour": (0.06, 0.06, 0.07), "alpha": "BLEND", "double": True, "kind": "glass",
            "opacity": float(np.clip(seen[0], 0.3, 1.0))}


def open_tables(install, tables: list[list[Path]]) -> Vehicles:
    """The bundles of these superbundles (each its table in every layer, newest first), opened together."""
    vs = object.__new__(Vehicles)
    vs.install, vs.sb = install, LegacyLevel("people", Path("."))
    vs._parts, vs._names = {}, None
    for tocs in tables:
        vs._open(tocs)
    return vs


class LegacySoldiers:
    """What both games share: a soldier is his pieces (mesh, variation), a weapon and a pose."""

    generation = ""
    game = ""
    skeleton_level = ""
    weapon_skeleton = ""

    def __init__(self, install, textures: bool = True):
        self.install, self.textures = install, textures
        self._looks: dict[int, PeopleLooks] = {}

    # -- found by each game ------------------------------------------------------------------------------------

    def describe(self) -> list[dict]:
        """Every soldier as {id, name, names, side, role, faction, weapon, pieces, bundles, source, rifle}."""
        raise NotImplementedError

    @cached_property
    def arms(self) -> Vehicles:
        raise NotImplementedError

    # -- shared ------------------------------------------------------------------------------------------------

    @cached_property
    def _stage(self) -> tuple[Skeleton, Poses]:
        """The skeleton and the poses, from a level's banks."""
        level = self.install.open_level(self.skeleton_level)
        poses = Poses(level_banks(self.install, level))
        return self._skeleton(level, poses), poses

    def _skeleton(self, level, poses: Poses) -> Skeleton:
        raise NotImplementedError

    def fingerprint(self, d: dict) -> str:
        vs, arms = d["source"], self.arms
        parts = [(m, h, vs.sb.res[m].sha1 or vs.sb.res[m].size) for m, h in d["pieces"] if m in vs.sb.res]
        parts += [(m, arms.sb.res[m].sha1 or arms.sb.res[m].size) for m in d["rifle"] if m in arms.sb.res]
        return hashlib.sha1(repr((d["name"], d["names"], parts)).encode()).hexdigest()[:16]

    def _look(self, vs: Vehicles) -> PeopleLooks | None:
        if not self.textures:
            return None
        if id(vs) not in self._looks:
            self._looks[id(vs)] = PeopleLooks(vs)
        return self._looks[id(vs)]

    def _buffers(self, vs: Vehicles, lod, inline: bytes | None = None):
        if lod.chunk == bytes(16) and inline is not None:
            return inline
        ce = vs.sb.chunks.get(lod.chunk) or self.install.any_chunk(lod.chunk)
        if ce is None:
            raise UnsupportedFrostbite("its buffers are in no chunk the install has")
        return self.install.payload(ce)

    def _levels(self, vs: Vehicles, looks: PeopleLooks | None, mesh: str, moves: np.ndarray | None, hold=None) -> list[list]:
        """Each level of detail of a mesh as items for `modelpack.merge_geo`, in the figure frame: skinned with
        `moves` (a joint's rest-to-pose matrix each), or whole in the frame `hold` (a weapon)."""
        from .frostbitemesh import decode_sections

        res = self.install.payload(vs.sb.res[mesh])
        ms, lists = read_meshset(res, self.generation, mesh), palettes(res, self.generation)
        inside = inline_buffers(ms, res, vs.sb.res[mesh].res_meta or b"", INLINE_ALIGN.get(self.generation, 1))
        out = []
        for k, lod in enumerate(ms.lods):
            try:
                buf = self._buffers(vs, lod, inside.get(k))
                sections = decode_sections(lod, buf, mesh, inline=k in inside)
            except UnsupportedFrostbite:
                if not out:
                    raise
                continue
            items = []
            for g in sections:
                s = lod.sections[g.index]
                if SKIP.search(s.material or "") or not len(g.faces):
                    continue
                v = np.asarray(g.positions, np.float64)
                inf = influences(s, buf, lists[k][g.index], mesh) if moves is not None else None
                if inf is not None:
                    if not out:
                        self._skinned.append((v, np.clip(inf[0], 0, len(moves) - 1), inf[1]))
                    v = skin(v, np.clip(inf[0], 0, len(moves) - 1), inf[1], moves)
                elif hold is None:
                    if ON_HEAD.search(mesh.rsplit("/", 1)[-1]):
                        head = moves[self._stage[0].at["Head"]]
                        v = v @ head[:3, :3].T + head[:3, 3]
                    elif self._skinned:
                        v = drape(v, self._skinned, moves)
                    else:
                        continue
                if hold is not None:
                    v = v @ hold[:3, :3].T + hold[:3, 3]
                f = np.asarray(g.faces, np.int64).reshape(-1, 3)
                if looks is None:
                    items.append((to_frame(v), f))
                    continue
                uv = np.asarray(g.uvs, np.float32) if g.uvs is not None else np.zeros((len(v), 2), np.float32)
                uv2 = np.asarray(g.uvs2, np.float32) if g.uvs2 is not None else None
                geo = {"faces": f, "uv": uv, "uv2": uv2, "paint": None} if k == 0 else None
                at = looks.of_section(mesh, s.material_index, s.material or "", geo)
                if uv2 is not None and looks.second_uv(mesh, s.material_index):
                    uv = uv2
                items.append((to_frame(v), f, uv, np.full(len(f), at)))
            if items:
                out.append(items)
        return out

    @cached_property
    def _weapon_skeleton(self) -> Skeleton | None:
        part = self.arms.partition(self.weapon_skeleton)
        return Skeleton.of_asset(part.instances[0].fields) if part is not None else None

    def _weapon_parts(self, d: dict) -> dict[str, np.ndarray]:
        """{channel: value} of where a weapon's own parts stand; empty when the game's files do not say."""
        raise NotImplementedError

    def _weapon_moves(self, d: dict) -> np.ndarray | None:
        """A weapon's joints from their rest to where they stand on this weapon."""
        sk = self._weapon_skeleton
        return None if sk is None else sk.world(self._weapon_parts(d)) @ np.linalg.inv(sk.bind)

    def _wearing(self, d: dict, moves: np.ndarray, notes: list[str]) -> tuple[list, list]:
        """(parts: per mesh its levels, materials) of the soldier and his weapon."""
        world = moves[1]
        self._skinned = []  # the clothes with joints, at rest: what the cloth without them hangs on, so it comes last
        parts, materials = [], []
        jobs = [(d["source"], sorted((m for m, _h in d["pieces"]), key=lambda m: "cloth" in m.rsplit("/", 1)[-1]), None), (self.arms, d["rifle"], world[self._stage[0].at[WEAPON_JOINT]])]
        for vs, meshes, hold in jobs:
            looks = self._look(vs)
            if looks is not None:
                looks.begin(d["bundles"] if hold is None else d["armsBundles"], dict(d["pieces"]) if hold is None else {})
            offset, here = len(materials), []
            for m in meshes:
                try:
                    here.append(self._levels(vs, looks, m, moves[0] if hold is None else self._weapon_moves(d), hold))
                except (UnsupportedFrostbite, KeyError, ValueError, struct.error) as exc:
                    notes.append(f"{m.rsplit('/', 1)[-1]}: {exc}")
            if looks is not None:
                materials += looks.items
                here = [[[(*i[:3], i[3] + offset) for i in items] for items in levels] for levels in here]
            if hold is None and not any(here):
                raise UnsupportedFrostbite("no body: " + "; ".join(notes[:2]))
            parts += [p for p in here if p]
        return parts, materials

    def build(self, d: dict, stance: str = "stand") -> tuple[list, dict | None, list[dict] | None, list[str]]:
        """(levels for `modelpack.Pack.add`, rig, materials, notes) of one soldier."""
        from . import rig
        from .modelpack import merge_geo

        skeleton, poses = self._stage
        world = skeleton.world(poses.pose(CLIPS[stance]))
        notes: list[str] = []
        parts, materials = self._wearing(d, (world @ np.linalg.inv(skeleton.bind), world), notes)
        levels = [(i, {"hull": merge_geo([x for p in parts for x in p[min(i, len(p) - 1)]])})
                  for i in range(max(len(p) for p in parts))]
        pts = {j: to_frame(world[skeleton.at[b]][None, :3, 3])[0].tolist() for j, b in RIG_BONES.items()}
        block = rig.rig_block(pts, RIG_BONES, pose=f"rifle {stance}", armed=True)
        return levels, block, materials if self.textures else None, notes


# ----------------------------------------------------------------------------------------------- Battlefield 4

SIDES4 = {"us": "US", "ru": "Russia", "ch": "China"}
CLASSES4 = ("assault", "engineer", "support", "recon")
#: The rifle each side's class is shown with (its folder under `gameplay/weapons/`).
RIFLES4 = {"us": ("m16a4", "m4a1", "m249", "m40a5"), "ru": ("aek971", "a91", "pecheneg", "sv98"),
           "ch": ("qbz951", "js2", "qbb95", "qbu88")}
APPEARANCE4 = "persistence/unlocks/soldiers/visual/mp/{0}/defaultcamo/{0}_{1}_mp_appearance_default_bpb"
SKELETON4 = "animations/skeletons/warsawantske01"


class Soldiers4(LegacySoldiers):
    """The twelve soldiers of a Battlefield 4 install."""

    generation, game, skeleton_level = "bf4", "battlefield-4", "mp_naval"
    weapon_skeleton = "animations/skeletons/weapon/weaponske01"

    @cached_property
    def people(self) -> Vehicles:
        from .soldiergear import open_superbundles

        return open_superbundles(self.install, r"^(MpCharacter|Globals)$")

    @cached_property
    def arms(self) -> Vehicles:
        from .soldiergear import open_superbundles

        return open_superbundles(self.install, r"^WeaponsAndAttachments$")

    def _skeleton(self, level, poses: Poses) -> Skeleton:
        from .legacyebx import read_partition

        e = level.ebx.get(SKELETON4)
        if e is None:
            raise UnsupportedFrostbite(f"no {SKELETON4} in {self.skeleton_level}")
        return Skeleton.of_asset(read_partition(self.install.payload(e), SKELETON4).instances[0].fields)

    def _weapon_parts(self, d: dict) -> dict[str, np.ndarray]:
        from .legacyanim import AntBank

        part = self.arms.partition(d["armsBank"])
        guid = part.primary.get("StreamingGuid") if part is not None and part.primary is not None else None
        ce = guid and (self.arms.sb.chunks.get(guid) or self.install.any_chunk(guid))
        return weapon_pose(AntBank(self.install.payload(ce))) if ce else {}

    def describe(self) -> list[dict]:
        out = []
        for side, label in SIDES4.items():
            for role, rifle in zip(CLASSES4, RIFLES4[side]):
                bundle = APPEARANCE4.format(side, role)
                pieces = pairs(self.people, bundle)
                if not pieces:
                    continue
                name = f"{label} {role.capitalize()}"
                out.append({"id": f"{side}_{role}", "name": name, "side": side, "role": role, "faction": label,
                            "names": [f"battlefield-4-soldier:{side}:{role}", name], "weapon": pretty(rifle),
                            "pieces": pieces, "bundles": [bundle], "source": self.people,
                            "rifle": [f"gameplay/weapons/{rifle}/{rifle}_mesh3p_mesh"], "armsBundles": [f"{rifle}_bpb"],
                            "armsBank": f"animations/antanimations/gameplay/weapons/{rifle}/{rifle}_3p_antstate_chunk"})
        return out


def pairs(vs: Vehicles, name: str) -> list[tuple[str, int]]:
    """The (mesh, variation hash) pairs a partition wears: its `MeshAndVariationPair`s, or its blueprint's mesh."""
    part = vs.partition(name)
    out = []
    for x in part.of_type("MeshAndVariationPair") if part is not None else []:
        mesh = vs.name_of(x["MeshAsset"].partition) if isinstance(x.get("MeshAsset"), Import) else None
        if mesh:
            out.append((mesh.lower(), variation_hash(vs, part, x.get("Variation"))))
    return out


def variation_hash(vs: Vehicles, part, value) -> int:
    if isinstance(value, Import):
        name = vs.name_of(value.partition)
        part, got = vs.partition(name) if name else None, None
        if part is not None:
            got = next((i for i in part.instances if i.guid == value.instance), part.primary)
    else:
        got = part.resolve(value) if isinstance(value, Ref) else None
    return int(got.get("NameHash") or 0) & 0xFFFFFFFF if got is not None and hasattr(got, "get") else 0


# ----------------------------------------------------------------------------------------------- Battlefield 1

#: Each army: its name, and the levels its soldiers are taken from (the first one installed).
_FRONT_END = ("soldierpresentationsublevel",)
ARMIES1 = {
    "uk": ("British Empire", _FRONT_END), "ger": ("German Empire", _FRONT_END), "usa": ("United States", _FRONT_END),
    "ita": ("Kingdom of Italy", _FRONT_END), "ahu": ("Austro-Hungarian Empire", _FRONT_END),
    "otm": ("Ottoman Empire", _FRONT_END), "fr": ("French Republic", ("mp_fields", "mp_graveyard", "mp_underworld", "mp_verdun")),
    "rus": ("Russian Empire", ("mp_bridge", "mp_islands", "mp_ravines", "mp_valley")),
    "bol": ("Red Army", ("mp_tsaritsyn", "mp_volga")),
}
#: Classes: what the game calls them -> their display name.
CLASSES1 = {"assault": "Assault", "medic": "Medic", "support": "Support", "scout": "Scout", "cavalry": "Cavalry",
            "hussar": "Hussar", "tanker": "Tanker", "pilot": "Pilot", "sentry": "Sentry", "flamethrower": "Flame Trooper",
            "antitank": "Tank Hunter", "trenchraider": "Trench Raider", "infiltrator": "Infiltrator"}
APPEARANCE1 = re.compile(r"/soldier_appearance/(?:fieldkits/infiltrator_)?([a-z]+)(?:/\1_([a-z]+))?_appearance$")
#: Pieces he does not show: the gas mask he carries, what only he himself sees.
HIDDEN1 = re.compile(r"gasmask|1p([_/]|$)", re.I)
#: A class's weapon for every army, or by army: a weapon folder's name.
RIFLES1 = {
    "assault": {"": "mp18", "ahu": "hellriegel1915", "ita": "berettam1918", "usa": "winchester1897", "fr": "ribeyrolles"},
    "medic": {"": "mausersl1916", "ger": "mondragon", "uk": "farquharhill", "usa": "winchesterm1907", "fr": "rsc1917",
              "ita": "ceirigottim1895", "rus": "fedorovavtomat", "bol": "generalliurifle"},
    "support": {"": "madsenmg", "ger": "bergmann1915mg", "uk": "lewismg", "usa": "barm1918", "fr": "chauchat"},
    "scout": {"": "gewehr98", "uk": "leeenfieldsmle", "usa": "springfieldm1903", "ahu": "steyrmanm1895",
              "ita": "carcanocarbinem1891", "fr": "lebel1886", "rus": "mosinnagant1891", "bol": "mosinnagant1891"},
    "tanker": {"": "c93carbine"}, "pilot": {"": "piepercarbine"}, "sentry": {"": "armoredlmg"},
    "flamethrower": {"": "flamethrower"}, "antitank": {"": "tankgewehr"}, "trenchraider": {"": "winchester1897"},
    "infiltrator": {"": "martinigrenadelauncher"},
}
RIFLES1["cavalry"] = RIFLES1["hussar"] = RIFLES1["scout"]
#: The third-person meshes a weapon is put together from, by the end of their names.
PARTS1 = re.compile(r"(mesh_?3p|_(rearsight|frontsight|straightmag|longhguard|woodguard)_?3p)_mesh$")
NOT_PARTS1 = re.compile(r"battlepack|/accessories/|set_\d|bipod|_alt|m1918a2|bayonet")
#: How the weapon's own pose is called where not by its folder's name.
POSES1 = {"hellriegel1915": "h1915", "winchester1897": "winchesterm1897", "ceirigottim1895": "cei_rigotti",
          "luger1906": "1906", "generalliurifle": "liu", "gewehr98": "g98", "carcanocarbinem1891": "carcanom1891carbine",
          "c93carbine": "c93stock", "piepercarbine": "la_piepercarbine", "armoredlmg": "maxim",
          "martinigrenadelauncher": "martini_gl", "barm1918": "la_barm1918_ik_bipod_weaponassemblerpose_bar"}
#: Display names of the weapons whose folder does not read well.
NAMES1 = {"hellriegel1915": "Hellriegel 1915", "berettam1918": "Beretta M1918", "winchester1897": "Winchester 1897",
          "mausersl1916": "Mauser SL 1916", "farquharhill": "Farquhar-Hill", "winchesterm1907": "Winchester M1907",
          "rsc1917": "RSC 1917", "ceirigottim1895": "Cei-Rigotti", "fedorovavtomat": "Fedorov Avtomat",
          "generalliurifle": "General Liu Rifle", "madsenmg": "Madsen MG", "bergmann1915mg": "Bergmann MG 15",
          "lewismg": "Lewis Gun", "barm1918": "BAR M1918", "gewehr98": "Gewehr 98", "leeenfieldsmle": "Lee-Enfield SMLE",
          "springfieldm1903": "Springfield M1903", "steyrmanm1895": "Steyr-Mannlicher M1895", "tankgewehr": "Tankgewehr M1918",
          "carcanocarbinem1891": "Carcano M91 Carbine", "lebel1886": "Lebel Model 1886", "flamethrower": "Wex",
          "mosinnagant1891": "Mosin-Nagant M91", "c93carbine": "C93 Carbine", "piepercarbine": "Pieper M1893",
          "armoredlmg": "MG 08/15", "martinigrenadelauncher": "Martini-Henry Grenade Launcher"}


def weapon_clip(names, weapon: str) -> str | None:
    """The clip that holds where a Battlefield 1 weapon's parts stand (`<weapon>[_ik]_weaponassemblerpose[_noaddon]`)."""
    key = POSES1.get(weapon, weapon)
    ends = ("_ik_weaponassemblerpose_noaddon", "_ik_noaddon_weaponassemblerpose", "_noaddon_weaponassemblerpose")
    return key if key in names else next((key + e for e in ends if key + e in names), None)


class Soldiers1(LegacySoldiers):
    """The soldiers of a Battlefield 1 install: every army's classes and elites."""

    generation, game, skeleton_level = "bf1", "battlefield-1", "mp_amiens"
    weapon_skeleton = "animations/skeletons/weaponskeleton"

    def __init__(self, install, textures: bool = True):
        super().__init__(install, textures)
        self._sources: dict[str, Vehicles] = {}

    @cached_property
    def _tables(self) -> dict[str, list[Path]]:
        return self.install.level_tocs()

    def _source(self, levels: tuple[str, ...]) -> Vehicles | None:
        name = next((n for n in levels if n in self._tables), None)
        if name and name not in self._sources:
            self._sources[name] = open_tables(self.install, [self._tables[name]])
        return self._sources.get(name)

    @cached_property
    def arms(self) -> Vehicles:
        from .soldiergear import open_superbundles

        return open_superbundles(self.install, r"^WeaponsAndAttachments(Preloaded)?$")

    def _skeleton(self, level, poses: Poses) -> Skeleton:
        return Skeleton.of_bank(*bank_skeleton(poses, "Tunguska3p[Skeleton]"))

    def _weapon_parts(self, d: dict) -> dict[str, np.ndarray]:
        poses = self._stage[1]
        clip = weapon_clip(set(poses.names()), d["weaponId"])
        try:
            return {k: v for k, v in poses.pose(clip).items() if not k.startswith("Wep_Aim")} if clip else {}
        except UnsupportedFrostbite:
            return {}

    def weapon_meshes(self, weapon: str) -> list[str]:
        found = [n for n in self.arms.sb.res if f"/{weapon}/" in n and PARTS1.search(n) and not NOT_PARTS1.search(n)]
        return sorted(found, key=lambda n: (not re.search(r"mesh_?3p_mesh$", n), n))

    def describe(self) -> list[dict]:
        out = []
        for army, (label, levels) in ARMIES1.items():
            vs = self._source(levels)
            found = {}
            for n in vs.sb.ebx if vs is not None else []:
                m = APPEARANCE1.search(n)
                if m and m.group(1) == army and (m.group(2) or "infiltrator") in CLASSES1:
                    found[m.group(2) or "infiltrator"] = n
            for role, title in CLASSES1.items():
                if role not in found:
                    continue
                rifle = RIFLES1[role].get(army) or RIFLES1[role].get("") or "gewehr98"
                name = f"{label} {title}"
                out.append({"id": f"{army}_{role}", "name": name, "side": army, "role": role, "faction": label,
                            "names": [f"battlefield-1-soldier:{army}:{role}", name],
                            "weapon": NAMES1.get(rifle) or pretty(rifle),
                            "pieces": self._pieces(vs, found[role]), "bundles": None, "source": vs, "weaponId": rifle,
                            "rifle": self.weapon_meshes(rifle), "armsBundles": None})
        return [d for d in out if d["pieces"]]

    def _pieces(self, vs: Vehicles, appearance: str) -> list[tuple[str, int]]:
        part = vs.partition(appearance)
        out: dict[str, int] = {}
        for asset in part.of_type("VisualUnlockAsset") if part is not None else []:
            for v in asset.get("VisualUnlockAssets") or []:
                unlock = vs.name_of(v.partition) if isinstance(v, Import) else None
                if unlock and not HIDDEN1.search(unlock):
                    for mesh, h in pairs(vs, unlock) or _blueprint_mesh(vs, unlock):
                        if not HIDDEN1.search(mesh):
                            out.setdefault(mesh, h)
        return list(out.items())


def _blueprint_mesh(vs: Vehicles, unlock: str) -> list[tuple[str, int]]:
    """The mesh an unlock draws through an object blueprint."""
    out = []
    part = vs.partition(unlock)
    for x in part.of_type("VisualUnlockAsset") if part is not None else []:
        b = x.get("OutObjectBlueprint")
        name = vs.name_of(b.partition) if isinstance(b, Import) else None
        blueprint = vs.partition(name) if name else None
        for y in blueprint.instances if blueprint is not None else []:
            mesh = vs.name_of(y["Mesh"].partition) if isinstance(y.get("Mesh"), Import) else None
            if mesh:
                out.append((mesh.lower(), 0))
    return out


def open_people(game, textures: bool = True):
    """The soldiers of an open Battlefield 4 or 1 install, or None for another game or without their tables."""
    kind = {"bf4": Soldiers4, "bf1": Soldiers1}.get(game.generation)
    if kind is None:
        return None
    people = kind(game, textures)
    try:
        return people if people.describe() else None
    except UnsupportedFrostbite:
        return None
