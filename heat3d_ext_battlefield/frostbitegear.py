"""
Battlefield 6 vehicles: a catalogue and a local model pack, from the user's own install.

The vehicles' art is in the `vehicles` table (`Data/Win32/vehicles.toc`): one skinned MeshSet per vehicle,
`common/hardware/vehicles/<kind>/<name>/art/ob_veh_<kind>_<name>_base_mesh`, in the vehicle's frame and bind pose
(x left, y up, z forward, as the levels use it). The blueprints that would name the joints are in a type library this
reader does not have, so the parts are found from the mesh itself:

- turret: the sections whose material names the turret (`M_Turret`); its yaw pivot the centre of its lowest band;
- gun: of the turret's bones, the one whose vertices reach furthest forward over at least 1.5 m (the barrel); its
  pitch pivot the back of that bone's vertices;
- running gear: materials naming wheels, tyres or tracks;
- rotor: materials naming the main rotor's blades; its pivot their centre.

Every level of detail is read: the pack takes the finest whole and the game's own lower levels
(`modelpack.lods_of`); the joints' pivots come from the finest. Left out: interiors and cockpits (behind the
canopy), destruction debris and damaged-state copies, first-person parts, shadow and depth-only helpers, decals and
dirt films, a rotor's blur disc. Glass and lamps are kept: they are part of the shape.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import numpy as np

BASE = re.compile(r"vehicles/([^/_]+)/([^/]+)/art/ob_veh_[^/]+_base_mesh$")
SKIP = re.compile(r"interior|destruction|damage|cockpit|decal|1p|shadow|zonly|lod|broken|dirt|blur|disc", re.I)
TURRET = re.compile(r"turret", re.I)
GEAR = re.compile(r"wheel|tyre|tire|track", re.I)
ROTOR = re.compile(r"rotorblade|mainrotor|main_rotor|rotor_main", re.I)

#: The real vehicle each stands for, by its folder name.
REAL = {
    "abrams": ("M1A2 SEPv3", "US", "mbt"), "leopard": ("Leopard 2A7", "DE", "mbt"), "bradley": ("M2A4 Bradley", "US", "ifv"),
    "cv90": ("CV90", "SE", "ifv"), "gepard": ("Gepard", "DE", "spaa"), "cheetah": ("Cheetah", "", "spaa"),
    "ah64e": ("AH-64E", "US", "heli-attack"), "ah6m": ("AH-6M Little Bird", "US", "heli-transport"),
    "uh60": ("UH-60M", "US", "heli-transport"), "mh47": ("MH-47G", "US", "heli-transport"),
    "eurocopter": ("Eurocopter", "", "heli-transport"), "trv150": ("TRV-150", "", "heli-transport"),
    "f16": ("F-16C", "US", "fighter"), "f22": ("F-22A", "US", "fighter"), "f14": ("F-14", "US", "fighter"),
    "fa18f": ("F/A-18F", "US", "fighter"), "jas39": ("JAS 39 Gripen", "SE", "fighter"), "su57": ("Su-57", "RU", "fighter"),
    "b1bomber": ("B-1B Lancer", "US", "bomber"), "mq9": ("MQ-9 Reaper", "US", "uav"),
    "cb90": ("CB90", "SE", "boat"), "rhib": ("RHIB", "", "boat"), "himars": ("M142 HIMARS", "US", "artillery"),
    "jltv": ("JLTV", "US", "car"), "marauder": ("Marauder", "ZA", "car"), "vector": ("Vector", "", "car"),
    "flyer60": ("Flyer 60", "US", "car"), "ptv": ("PTV", "", "car"), "quadbike": ("Quad bike", "", "car"),
    "couch": ("Couch", "", "car"), "dirtbike01": ("Dirt bike", "", "car"), "dirtbike02": ("Dirt bike", "", "car"),
    "bgm71tow": ("BGM-71 TOW", "US", "stationary"), "m2mg": ("M2 Browning", "US", "stationary"),
    "gdf009": ("Oerlikon GDF-009", "CH", "spaa"), "phalanx": ("Phalanx CIWS", "US", "spaa"),
    "cws": ("CROWS", "US", "stationary"),
}
DOMAIN = {"airplane": "air", "helicopter": "air", "boat": "sea"}


def to_frame(v: np.ndarray) -> np.ndarray:
    return np.stack([v[:, 2], v[:, 1], -v[:, 0]], 1)


def bf6_vehicles_table(install: Path) -> Path | None:
    p = Path(install) / "Data" / "Win32" / "vehicles.toc"
    return p if p.is_file() else None


def vehicles(cat) -> dict[str, str]:
    """Vehicle id (`<kind>_<name>`) -> its base mesh's res name."""
    out = {}
    for name in sorted(cat.res):
        m = BASE.search(name)
        if m:
            out[f"{m.group(1)}_{m.group(2)}"] = name
    return out


def describe(vid: str, mesh: str) -> dict:
    kind, name = vid.split("_", 1)
    real, nation, cls = REAL.get(name, (name.upper(), "", {"tank": "mbt", "car": "car", "motorcycle": "car",
                                                           "stationary": "stationary"}.get(kind, kind)))
    dom = DOMAIN.get(kind, "ground")
    return {"id": vid, "kind": "vehicle", "name": real, "class": cls, "domain": dom, "nation": nation, "key": real,
            "mesh": mesh}


def build(cat, mesh_name: str, domain: str, cls: str, raw: bool = False, looks=None) -> tuple[list, dict, list[str]]:
    """([(level, {part: (verts, faces)})] for every level of detail of the vehicle's mesh, finest first, in the figure
    frame; the pivots (of the finest); notes). `raw`: every drawn section of the finest level, nothing left out.
    With `looks` (a `VehicleLooks`), each part is (verts, faces, uvs, mats) and the materials are in `looks.items`."""
    from .frostbitemesh import read_meshset

    e = cat.res[mesh_name]
    mesh = read_meshset(cat.read(e.location), mesh_name)
    out, pivots, notes = [], {}, []
    for k, lod in enumerate(mesh.lods[:1] if raw else mesh.lods):
        try:
            buf = cat.chunk(lod.chunk)
            parts, piv, why = _level(lod, buf, mesh_name, domain, cls, raw, looks)
        except Exception as exc:  # noqa: BLE001 - a lower level that does not read is left to the others
            if k == 0:
                raise
            notes.append(f"level {k}: {exc}")
            continue
        if k == 0:
            pivots, notes = piv, why + notes
        if parts:
            out.append((k, parts))
    return out, pivots, notes


def _level(lod, buf: bytes, mesh_name: str, domain: str, cls: str, raw: bool = False,
           looks=None) -> tuple[dict, dict, list[str]]:
    from .frostbitemesh import decode_sections

    groups: dict[str, list] = {"hull": [], "gear": [], "turret": [], "rotor": []}
    turret_bones: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    notes: list[str] = []
    for g in decode_sections(lod, buf, mesh_name):
        s = lod.sections[g.index]
        material = s.material or ""
        if SKIP.search(material) and not raw:
            continue
        v = to_frame(np.asarray(g.positions, np.float64))
        f = np.asarray(g.faces, np.int64).reshape(-1, 3)
        if looks is not None:
            uv = g.uvs if g.uvs is not None else np.zeros((len(v), 2), np.float32)
            mat = np.full(len(f), looks.of_section(mesh_name, s), np.int64)
        else:
            uv = mat = None
        if raw:
            groups["hull"].append(_item(v, f, uv, mat))
        elif domain == "ground" and TURRET.search(material) and cls not in ("car",):
            bones = None
            for usage, _fmt, off, stream in s.elements:
                if usage == 2:
                    at = s.vertex_offset + s.vertex_count * sum(s.streams[:stream])
                    st = s.streams[stream]
                    bones = np.frombuffer(buf, np.uint8, s.vertex_count * st, at).reshape(-1, st)[:, off].astype(np.int64)
                    break
            turret_bones.append((v, f, bones if bones is not None else np.zeros(len(v), np.int64), uv, mat))
        elif GEAR.search(material):
            groups["gear"].append(_item(v, f, uv, mat))
        elif domain == "air" and ROTOR.search(material):
            groups["rotor"].append(_item(v, f, uv, mat))
        else:
            groups["hull"].append(_item(v, f, uv, mat))
    pivots: dict = {}
    gun: list = []
    if turret_bones:
        # Turret-material pieces low on the hull or far from the turret's core (side armour, stowage) stay on the hull.
        cents = np.concatenate([v[f].mean(1) for v, f, *_ in turret_bones])
        core = np.median(cents, 0)
        kept = []
        for v, f, bones, uv, mat in turret_bones:
            c = v[f].mean(1)
            on = (c[:, 1] >= core[1] - 0.6) & (np.hypot(c[:, 0] - core[0], c[:, 2] - core[2]) <= 8.0)
            if (~on).any():
                groups["hull"].append(_item(v, f[~on], uv, None if mat is None else mat[~on]))
            kept.append((v, f[on], bones, uv, None if mat is None else mat[on]))
        turret_bones = [t for t in kept if len(t[1])]
    if turret_bones:
        allv = np.concatenate([v[np.unique(f)] for v, f, *_ in turret_bones])
        lo_y = float(np.percentile(allv[:, 1], 5))
        pivots["turret"] = [round(float(np.median(allv[:, 0])), 4), round(lo_y, 4), round(float(np.median(allv[:, 2])), 4)]
        # The barrel: the bone reaching furthest forward, over at least 1.5 m.
        best, barrels = None, []
        for b in np.unique(np.concatenate([t[2] for t in turret_bones])):
            pts = np.concatenate([t[0][np.unique(t[1])][t[2][np.unique(t[1])] == b] for t in turret_bones])
            if len(pts) < 8:
                continue
            ext = pts.max(0) - pts.min(0)
            # A barrel: long and thin (not a bone that carries the whole turret).
            if ext[0] >= 1.5 and ext[0] > 2.2 * max(ext[1], ext[2]):
                barrels.append((b, float(pts[:, 0].max())))
        if barrels:
            best_reach = max(r for _b, r in barrels)
            # Twin guns (an anti-aircraft tank's pair) reach about as far: both rise together.
            best = [b for b, r in barrels if r >= best_reach - 0.6]
        for v, f, bones, uv, mat in turret_bones:
            if best is not None:
                on_gun = np.isin(bones, best)
                tri_gun = on_gun[f[:, 0]]
                gun.append(_item(v, f[tri_gun], uv, None if mat is None else mat[tri_gun]))
                groups["turret"].append(_item(v, f[~tri_gun], uv, None if mat is None else mat[~tri_gun]))
            else:
                groups["turret"].append(_item(v, f, uv, mat))
        if best is not None:
            pts = np.concatenate([t[0][np.unique(t[1])][np.isin(t[2][np.unique(t[1])], best)] for t in turret_bones])
            back = pts[pts[:, 0] < pts[:, 0].min() + 0.3]
            pivots["gun"] = [round(float(back[:, 0].mean()), 4), round(float(np.median(pts[:, 1])), 4),
                             round(float(np.median(pts[:, 2])), 4)]
        else:
            notes.append("no barrel found among the turret's bones: the gun turns with the turret")
    if groups["rotor"]:
        rv = np.concatenate([g[0][np.unique(g[1])] for g in groups["rotor"]])
        pivots["rotor"] = [round(float(rv[:, 0].mean()), 4), round(float(rv[:, 1].max()), 4), round(float(rv[:, 2].mean()), 4)]
    from .modelpack import merge_geo

    parts = {}
    for name, items in list(groups.items()) + [("gun", gun)]:
        if items:
            g = merge_geo(items)
            if len(g[1]):
                parts[name] = g
    return parts, pivots, notes


def _item(v, f, uv, mat) -> tuple:
    return (v, f) if uv is None else (v, f, uv, mat)


def fingerprint(cat, mesh_name: str) -> str:
    e = cat.res[mesh_name]
    return hashlib.sha1(repr((mesh_name, getattr(e, "location", None))).encode()).hexdigest()[:16]


#: A Battlefield 6 vehicle's faction look: the object variation beside its model named for the faction
#: (`ov_veh_airplane_f14_base_pax`), the default being the other side's look.
FACTION_VARIATION = re.compile(r"/ov_[^/]*?(?:_|)(pax)(?:_[^/]*)?$", re.I)
#: The faction ids written: the variation's word, and the default's.
FACTION_IDS = {"pax": "PAX"}
DEFAULT_FACTION = "NATO"


class VehicleLooks:
    """The materials of Battlefield 6 vehicles (see `looks`): a section's colour map is the one its shader block in
    the vehicles table names (`frostbitematerial.MaterialLinks.colour_map`), with the block's tint laid on; glass and
    lamps by their material's name. Beside it, from the same block: the normal map (`..._nmt`: x, y in red and green,
    metal in blue) and the colour map's alpha as smoothness (roughness = 1 - alpha).

    Variants (`variants`): the faction look a vehicle has as an object variation of its own (`..._pax`: the Pax
    Armata's paint of the F-14, the F/A-18F, the CB90, the HIMARS, the Marauder): its blocks are the default
    blocks' keys shifted by the variation's name hash (`MaterialLinks.variant`). Made once for the table, reset per
    vehicle (`for_unit`)."""

    def __init__(self, cat, largest: int = 1024):
        from .frostbitematerial import link_materials

        self.cat = cat
        self.links = link_materials(cat)
        self.largest = largest
        self.images: dict = {}
        self.unit = None

    def for_unit(self, mesh: str | None = None):
        from .looks import Looks

        self.unit = Looks()
        self.mesh = mesh
        self._sections: dict = {}  # section key -> (item, material name)
        return self

    @property
    def items(self) -> list[dict]:
        return self.unit.items

    def _image(self, texture: str, largest: int | None = None, alpha: bool = False):
        from .frostbite import UnsupportedFrostbite
        from .frostbitelevel import _colour_map, _image

        key = (texture, largest or self.largest, alpha)
        if key not in self.images:
            try:
                self.images[key] = (_image(self.cat, self.links, texture, largest or self.largest, alpha=True) if alpha
                                    else _colour_map(self.cat, self.links, texture, largest or self.largest))
            except (UnsupportedFrostbite, ValueError, KeyError, OSError):
                self.images[key] = None
                if self.unit is not None:
                    self.unit.counts["failed"] += 1
        return self.images[key]

    def _normal_of(self, texture: str, block: bytes) -> str | None:
        """The normal map beside a colour map in its block: `<name>_nmt` for `<name>_cs` (or the block's one `_nmt`
        of the same folder)."""
        names = self.links.blocks.get(block, ())
        stem = texture.rsplit("_", 1)[0]
        for n in names:
            if n.rsplit("_", 1)[0] == stem and n.rsplit("_", 1)[-1].lower() in ("nmt", "nm", "nma") and n in self.links.headers:
                return n
        folder = texture.rsplit("/", 1)[0]
        same = [n for n in set(names) if n.rsplit("/", 1)[0] == folder and n.lower().endswith("_nmt") and n in self.links.headers]
        return same[0] if len(same) == 1 else None

    def of_section(self, mesh: str, section) -> int:
        name = section.material or ""
        at = self._material(mesh, name, section.key, section.key)
        self._sections.setdefault(section.key, (at, name))
        return at

    def _material(self, mesh: str, name: str, block: bytes, default: bytes, made: dict | None = None):
        """The material of a section drawn with shader block `block` (its own block `default`): its index in the
        unit (`made` None), or the material itself in `made` (keyed as the unit would key it)."""
        from . import looks

        kind = looks.kind_of(name)
        if kind == "glass":
            key, make = ("glass", name.lower()), (lambda: looks.glass(name))
        else:
            texture = (self.links.colour_map(mesh, name, block) if block == default
                       else self.links.variant_colour_map(mesh, name, block, default))
            image = self._image(texture) if texture else None
            if image is not None and kind == "light" and np.mean(image[..., :3]) < looks.DARK:
                image = None  # an emissive mask, black where it does not glow: the lamp is drawn in its colour
            if image is None:
                key, make = ("flat", kind, name.lower() if kind == "light" else ""), (lambda: looks.flat(name, kind))
            else:
                tint = self.links.tints.get(block)
                normal = self._normal_of(texture, block)
                key = (texture, tint, normal)

                def make():
                    im = looks.tinted(image, tint) if tint is not None else image
                    cut = im.ndim == 3 and im.shape[2] == 4
                    k = f"{texture} {tint}" if tint is not None else texture
                    m = looks.textured(texture.rsplit("/", 1)[-1], im, kind, cut, key=k)
                    nm = self._image(normal, looks.DETAIL_SIDE, alpha=True) if normal else None
                    cs = None if cut else self._image(texture, looks.DETAIL_SIDE, alpha=True)
                    mr = None
                    if cs is not None:
                        metal = None
                        if nm is not None:
                            metal = nm[..., 2].astype(np.float32) / 255.0
                        mr = looks.mr_map(1.0 - cs[..., 3].astype(np.float32) / 255.0, metal)
                    else:
                        m.update(roughness=0.7, metallic=0.0)
                    return looks.with_maps(m, looks.normal_map(nm, two_channel=True) if nm is not None else None, mr,
                                           key=k)
        if made is None:
            return self.unit.index(key, make)
        if key not in made:
            made[key] = make()
        return key

    @property
    def variants(self) -> list[dict]:
        """The vehicle's faction looks besides its default (see `modelpack.Pack.add`); empty when it has none."""
        from .frostbitelevel import variation_hash

        if not self.mesh:
            return []
        folder = self.mesh.rsplit("/art/", 1)[0] + "/art/"
        found = []
        # The base model's variation first (a vehicle may have more: its launcher's, its wheels').
        for name in sorted(self.cat.ebx, key=lambda n: ("_base" not in n.rsplit("/", 1)[-1], n)):
            m = FACTION_VARIATION.search(name)
            if m and name.startswith(folder) and "/skins/" not in name:
                h = variation_hash(self.cat, name)
                if h:
                    found.append((FACTION_IDS[m.group(1).lower()], h))
        out = []
        for faction, h in found:
            if any(v["name"] == faction for v in out):
                continue
            made: dict = {}
            swapped: dict[int, dict] = {}
            for key, (at, name) in self._sections.items():
                block = self.links.variant(key, h)
                if block is None or at in swapped:
                    continue
                k = self._material(self.mesh, name, block, key, made)
                own = next((kk for kk, i in self.unit._at.items() if i == at), None)
                if k != own:
                    swapped[at] = made[k]
            if swapped:
                out.append({"name": faction, "extras": {"faction": faction, "team": faction, "source": "faction",
                                                        "label": faction}, "materials": swapped})
        if out:
            out.insert(0, {"name": "default", "extras": {"default": True, "faction": DEFAULT_FACTION,
                                                         "team": DEFAULT_FACTION, "source": "default",
                                                         "label": "default"}, "materials": {}})
        return out
