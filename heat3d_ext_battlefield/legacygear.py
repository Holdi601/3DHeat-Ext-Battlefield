"""
Battlefield 4 and Battlefield 1 vehicles: a catalogue and a local model pack, from the user's own install.

Where they are
--------------
The multiplayer vehicles have superbundles of their own (`MpVehicles`, and in Battlefield 4 one per expansion,
`XP<n>Vehicles`), with their buffers in the chunk tables beside them (`...Chunks`). Each vehicle is a
`VehicleBlueprint` partition whose `VehicleEntityData` holds a tree of components, each with a transform relative
to its parent (Frostbite's linear transform: right, up, forward, translation; row vectors):

- `ChassisComponentData`, `PartComponentData`: pieces of the model; their health states name the part index of the
  composite mesh the piece draws (`HealthStateData.PartIndex`);
- `ChildComponentData` with a `ChildRotationBodyData` (`MovingBody`): a joint turning about its local y
  (`RotationAxis` 1: a turret) or x (0: a gun);
- `TrackWheelComponentData`, `WheelComponentData`: running gear;
- `MeshComponentData`: a mesh, composite (`CompositeMeshAsset`: each vertex names its part in its blend index, and
  lies in that part's own frame) or skinned (antennas, stowage: in bind pose, in the component's frame);
- `TrackComponentData`, `CharacterMeshComponentData`: a skinned mesh (a track loop, in its bind pose around the
  wheels) in the component's frame.

Every level of detail of the meshes is read: the vehicle's level k is each mesh's level k (or its last); the pack
takes the finest whole and the game's own lower levels (`modelpack.lods_of`).

So a vertex's place on the vehicle is its part's chain of transforms; the part's place in the tree says whether it
turns with the turret, rises with the gun or is running gear. The frame is Frostbite's (x, y up, z forward; the
viewer's levels use it as is, so x is the vehicle's left), turned to the viewer's figure frame (x forward, y up, z
right): (z, y, -x).

Names are the vehicle's `NameSid` and blueprint bundle (`vehicle_<kind>_<class>_<side>_<name>`); the real vehicle
each stands for is looked up in `REAL`.
"""

from __future__ import annotations

import hashlib
import re
from struct import error as struct_error
from pathlib import Path

import numpy as np

from .frostbite import UnsupportedFrostbite
from .legacy import LegacyEntry, LegacyInstall, LegacyLevel, read_flat_bundle, read_toc, read_tree
from .legacyebx import Import, Ref, read_partition

#: Real vehicles by the words of their blueprint's name (normalised: letters and digits only), first match wins.
REAL = (
    ("m1abrams|m1a2", "M1A2 SEP", "US"), ("t90", "T-90A", "RU"), ("type99", "Type 99A", "CN"),
    ("lav25", "LAV-25", "US"), ("btr90", "BTR-90", "RU"), ("zbd09", "ZBD-09", "CN"), ("aav7", "AAV-7A1", "US"),
    ("lavad", "LAV-AD", "US"), ("tunguska", "2K22 Tunguska", "RU"), ("pgz95", "PGZ-95", "CN"),
    ("himars", "M142 HIMARS", "US"), ("cougar", "Cougar MRAP", "US"), ("spm3", "SPM-3", "RU"),
    ("zfb05", "ZFB-05", "CN"), ("growler", "Growler ITV", "US"), ("vdvbuggy", "VDV Buggy", "RU"),
    ("lyt2021", "LYT2021", "CN"), ("quadbike", "Quad bike", ""), ("ah1z", "AH-1Z Viper", "US"),
    ("mi28", "Mi-28N", "RU"), ("z10", "Z-10", "CN"), ("venom", "UH-1Y Venom", "US"),
    ("ka60", "Ka-60 Kasatka", "RU"), ("z9", "Z-9", "CN"), ("ah6|littlebird", "AH-6 Little Bird", "US"),
    ("z11", "Z-11W", "CN"), ("f35", "F-35B", "US"), ("pakfa|t50", "Su-57 (T-50)", "RU"), ("j20", "J-20", "CN"),
    ("a10", "A-10C", "US"), ("su25", "Su-25TM", "RU"), ("q5", "Q-5 Fantan", "CN"), ("cb90", "CB90", "US"),
    ("dv15", "DV-15", ""), ("rhib", "RHIB", ""), ("jetski|pwc", "Jet ski", ""), ("tow2", "BGM-71 TOW", "US"),
    ("kornet", "9M133 Kornet", "RU"), ("hj8", "HJ-8", "CN"), ("centurion|cram", "Centurion C-RAM", "US"),
    ("pantsir", "Pantsir-S1", "RU"), ("ld2000", "LD-2000", "CN"), ("ac130|gunship", "AC-130", "US"),
    ("gunshieldtripod|50cal", "M2 Browning", ""), ("m1128|stryker", "M1128 Stryker", "US"),
    ("2s25|sprut", "2S25 Sprut-SD", "RU"), ("zbd05", "ZBD-05", "CN"), ("rawr", "R.A.W.R.", ""), ("dpv", "DPV", "US"),
    ("skidloader", "Skid loader", ""), ("b1lancer", "B-1 Lancer", "US"), ("h6k", "H-6K", "CN"),
    ("klr650|dirtbike", "Kawasaki KLR650", ""), ("hovercraft", "Hovercraft", ""), ("hovertank", "Hover tank", ""),
    ("metalstorm", "Metal Storm", ""), ("snowmobile", "Snowmobile", ""),
    # Battlefield 1
    ("markv", "Mark V", "UK"), ("a7v", "A7V", "DE"), ("ft17", "Renault FT", "FR"), ("stchamond|saintchamond", "Saint-Chamond", "FR"),
    ("char2c", "Char 2C", "FR"), ("rollsroyce", "Rolls-Royce Armoured Car", "UK"), ("ehrhardt", "Ehrhardt E-V/4", "DE"),
    ("romfell", "Romfell", "AH"), ("fiatterni", "Fiat-Terni Tripoli", "IT"), ("piercearrow", "Pierce-Arrow AA lorry", "UK"),
    ("putilov", "Putilov-Garford", "RU"), ("spad", "SPAD S.XIII", "FR"), ("sopwith", "Sopwith Camel", "UK"),
    ("fokkerdr1", "Fokker Dr.I", "DE"), ("albatros", "Albatros D.III", "DE"), ("halberstadt", "Halberstadt CL.II", "DE"),
    ("bristol", "Bristol F.2B", "UK"), ("dh10", "Airco DH.10", "UK"), ("gotha", "Gotha G.IV", "DE"),
    ("caproni", "Caproni Ca.5", "IT"), ("ilyamuromets", "Ilya Muromets", "RU"), ("hansabrandenburg", "Hansa-Brandenburg G.I", "AH"),
    ("rumpler", "Rumpler C.I", "DE"), ("salmson", "Salmson 2", "FR"), ("astratorres", "Astra-Torres airship", "FR"),
    ("zeppelin", "Zeppelin L30", "DE"), ("ironduke", "Iron Duke class battleship", "UK"), ("hmslance", "HMS Lance", "UK"),
    ("itamas|mas15", "MAS 15", "IT"), ("ylighter", "Y-Lighter", "UK"), ("mercedes37", "Mercedes 37/95", "AH"),
    ("benz", "Benz MG carrier", "DE"), ("nsu", "NSU motorcycle", "DE"), ("harleydavidson", "Harley-Davidson 18J", "US"),
    ("dodge", "Dodge Model 30", "US"), ("fk96", "FK 96 field gun", "DE"), ("bl9", "BL 9.2-inch gun", "UK"),
    ("qf1", "QF 1-pounder AA gun", "UK"), ("sk45|coastalcannon", "SK L/45 coastal gun", "DE"), ("dago", "Coastal battery", "RU"),
    ("vickers", "Vickers HMG", "UK"), ("fortressturret", "Fortress turret", "FR"), ("horse", "Horse", ""),
)
NATIONS = {"us": "US", "usa": "US", "ru": "RU", "ch": "CN", "cn": "CN", "uk": "UK", "gbr": "UK", "de": "DE", "ger": "DE",
           "fr": "FR", "fra": "FR", "it": "IT", "ita": "IT", "ot": "OT", "ott": "OT", "ahu": "AH", "aht": "AH"}
#: A blueprint bundle's words -> the viewer's domain and class, first match wins.
KIND = (
    (r"zeppelin_[a-z0-9]*_aa|_aa_|_tank_aa|spaa|ciws|c-ram|pantsir|_qf1", "ground", "spaa"),
    (r"_heli_attack|_ahe_", "air", "heli-attack"), (r"_heli_scout|_heli_trans|_heli_|_lthe", "air", "heli-transport"),
    (r"_jet_stealth|_fjet|_jet_fighter|_air_fighter|_air_scout", "air", "fighter"),
    (r"_jet_attack|_jet_", "air", "attack"),
    (r"_bomber|heavybomber|zeppelin|airship|gunship", "air", "bomber"), (r"_plane|_air_", "air", "fighter"),
    (r"_boat|_fac_|_pwc|_rhib|dreadnaught|dreadnought|_destroyer_|torpedoboat|hovercraft|lighter", "sea", "boat"),
    (r"_tank_mbt|_mbt_|heavytank|_tank_heavy|lighttank|_tank_light|assaulttank|superheavytank|hovertank", "ground", "mbt"),
    (r"_tank_ifv|_ifv_|_apc|_aav", "ground", "ifv"),
    (r"_tank_mlrs|artillery|_arty", "ground", "artillery"), (r"_tank_td|_td_", "ground", "tank-destroyer"),
    (r"_car_|_mrap|_fav|_atv|armoredcar|armoredtruck|transportcar|truck|motorcycle|_bike|snowmobile|skidloader", "ground", "car"),
    (r"_station|_stationary|_static|fieldgun|emplacement|launcher", "ground", "stationary"),
    (r"horse", "ground", "horse"), (r"_bot_|robot", "ground", "car"),
)
#: Blueprints that are not vehicles one rides: guided missiles and drones flown from a launcher or a gunner's seat.
NOT_VEHICLE = re.compile(r"hellfire|agm-|_tv$|missile|_pod$|supplydrop|ucav|eod_bot|_mav$|suav", re.I)
#: Sections that are not the vehicle as it stands: shadow and water occluder helpers, the cockpit and interior behind
#: the canopy and crew, a rotor's blur disc, and unlockable kits (reactive armour, cages, camouflage nets). Glass,
#: lamps, decals, markings and soot are kept: they are part of the shape (a marking fills its own cut-out in the hull).
SKIP_MATERIAL = re.compile(r"shadow|_lod_|cockpit|interior|pilot|driver(?!_?port)|"
                           r"rotorblur|blur|disc|reactive_armor|cage|camonet|camo_net|wateroc|"
                           r"lightcone|light_cone|lightbeam|flare", re.I)
#: Components that draw a mesh of their own.
MESH_COMPONENTS = {"MeshComponentData", "TrackComponentData", "CharacterMeshComponentData",
                   "CharacterAnimatableMeshProxyComponentData"}
AERIAL = re.compile(r"antenna|aerial|whip", re.I)
#: Meshes that are an effect, not a body: a lamp's light beam.
EFFECT_MESH = re.compile(r"beam_mesh|lightbeam|lightcone|light_cone|lensflare", re.I)
#: Components left out with all under them: cameras, effects, lights, sounds, logic, weapons, and unlocks (kits and
#: loadouts the player picks: Battlefield 1's packages). A stance filter (what a seat's view shows) is walked through.
SKIP_TYPES = {
    "EffectComponentData", "CameraComponentData", "UnlockComponentData", "LightComponentData",
    "LensFlareComponentData", "VehicleExitPointComponentData", "BFUnlockComponentData", "CameraComponentSoundData",
    "AlternateCameraViewData", "LocatorComponentData", "SupplySphereComponentData", "SpottingComponentData",
    "PlayerLogoComponentData", "RadarSweepComponentData", "BlockSpottingComponentData", "FlagComponentData",
    "LocalWindForceSphereComponentData", "LockingTargetComponentData", "WeaponComponentData",
}


def _mat(t) -> np.ndarray:
    m = np.eye(4)
    if t is None:
        return m
    a = np.asarray(t, np.float64).reshape(4, 4)
    m[:3, :3] = a[:3, :3]
    m[3, :3] = a[3, :3]
    return m


def to_frame(v: np.ndarray) -> np.ndarray:
    return np.stack([v[:, 2], v[:, 1], -v[:, 0]], 1)


class Vehicles:
    """The vehicle superbundles of an install, opened together, with every chunk table's chunks."""

    def __init__(self, install: LegacyInstall):
        self.install = install
        self.sb = LegacyLevel("vehicles", Path("."))
        names: dict[str, list[Path]] = {}
        for layer in install.layers:
            for toc in sorted(layer.glob("Win32/*.toc")):
                if re.search(r"vehicles", toc.stem, re.I) and toc.with_suffix(".sb").is_file():
                    names.setdefault(toc.stem.lower(), []).append(toc)
        if not names:
            raise UnsupportedFrostbite("no vehicle superbundle (MpVehicles) in this install")
        for tocs in names.values():
            self._open(tocs)
        for layer in install.layers:
            for toc in sorted(layer.glob("Win32/**/*.toc")):
                try:
                    tree = read_toc(toc)
                except (UnsupportedFrostbite, ValueError, OSError):
                    continue
                sb = toc.with_suffix(".sb")
                for c in tree.get("chunks") or []:
                    if not isinstance(c.get("id"), bytes):
                        continue
                    if c.get("sha1"):
                        self.sb.chunks.setdefault(c["id"], LegacyEntry(name="chunk", sha1=c["sha1"]))
                    elif "offset" in c and "size" in c and sb.is_file():
                        # A chunk table not in cas mode: the chunk's stored bytes are in the .sb beside it.
                        at = int(c["offset"])
                        self.sb.chunks.setdefault(c["id"], LegacyEntry(name="chunk", sha1=None, span=(sb, at, at + int(c["size"]))))
        self._parts: dict[str, object] = {}
        self._names: dict[bytes, str] | None = None

    def _open(self, tocs: list[Path]) -> None:
        toc = tocs[0]
        tree = read_toc(toc)
        if not tree.get("cas", False):
            self.install._add_flat(self.sb, tocs, tree)
            return
        sb = toc.with_suffix(".sb").read_bytes()
        base = None
        for bundle in tree.get("bundles", []):
            if bundle.get("base"):
                if base is None:
                    bt = self.install._base_of(toc)
                    if bt is None:
                        continue
                    base = bt.with_suffix(".sb").read_bytes()
                src = base
            else:
                src = sb
            self.install._add_bundle(self.sb, read_tree(src, int(bundle["offset"]), toc.name), str(bundle.get("id", "")))

    def partition(self, name: str):
        key = name.lower()
        if key not in self._parts:
            e = self.sb.ebx.get(key)
            try:
                self._parts[key] = read_partition(self.install.payload(e), key) if e else None
            except (UnsupportedFrostbite, ValueError, IndexError, KeyError, OSError):
                self._parts[key] = None
        return self._parts[key]

    def name_of(self, guid: bytes) -> str | None:
        if self._names is None:
            self._names = {}
            for name, entry in self.sb.ebx.items():
                try:
                    head = self.install.payload(entry)[0x28:0x38]
                except (UnsupportedFrostbite, OSError, ValueError):
                    continue
                self._names.setdefault(head, name)
        return self._names.get(guid)

    def blueprints(self) -> list[str]:
        """Every ebx that is a vehicle blueprint (its first instance a `VehicleBlueprint`)."""
        out = []
        for name in sorted(self.sb.ebx):
            if "vehicles/" not in name or re.search(r"_mesh$|_physics|_win32$|/kitunlock/|_networkregistry|/fx/|sound|/ui/", name):
                continue
            p = self.partition(name)
            if (p is not None and p.primary is not None and p.primary.type == "VehicleBlueprint" and p.of_type("VehicleEntityData")
                    and not NOT_VEHICLE.search(name.rsplit("/", 1)[-1])):
                out.append(name)
            elif p is not None:
                self._parts.pop(name, None)
        return out

    def bundle_of(self, name: str) -> str:
        e = self.sb.ebx.get(name.lower())
        b = e.bundle if e else ""
        return b.rsplit("/", 1)[-1]

    def mesh_levels(self, mesh_ebx: str) -> int:
        """How many levels of detail a mesh asset has (0 when it is not in the install)."""
        from .legacymesh import read_meshset

        e = self.sb.res.get(mesh_ebx.lower())
        if e is None:
            return 0
        return len(read_meshset(self.install.payload(e), self.install.generation, mesh_ebx).lods)

    def mesh_geometry(self, mesh_ebx: str, lod_index: int = 0):
        """(sections' (positions, faces, part index per vertex), kind) of a mesh asset's MeshSet res."""
        from .frostbitemesh import decode_sections
        from .legacymesh import inline_buffers, read_meshset

        e = self.sb.res.get(mesh_ebx.lower())
        if e is None:
            raise UnsupportedFrostbite(f"no MeshSet res {mesh_ebx}")
        res = self.install.payload(e)
        mesh = read_meshset(res, self.install.generation, mesh_ebx)
        lod = mesh.lods[min(lod_index, len(mesh.lods) - 1)]
        if lod.chunk == bytes(16):
            buf = inline_buffers(mesh, res, e.res_meta).get(mesh.lods.index(lod))
        else:
            ce = self.sb.chunks.get(lod.chunk) or self.install.any_chunk(lod.chunk)
            buf = self.install.payload(ce) if ce is not None else None
        if buf is None:
            raise UnsupportedFrostbite(f"{mesh_ebx}: its buffers are in no chunk the install has")
        out = []
        for g in decode_sections(lod, buf, mesh_ebx):
            s = lod.sections[g.index]
            part = None
            for usage, _fmt, off, stream in s.elements:
                if usage == 2:  # blend indices: the composite part
                    at = s.vertex_offset + s.vertex_count * sum(s.streams[:stream])
                    stride = s.streams[stream]
                    raw = np.frombuffer(buf, np.uint8, s.vertex_count * stride, at).reshape(-1, stride)
                    part = raw[:, off].astype(np.int64)
                    break
            uv = np.asarray(g.uvs, np.float32) if g.uvs is not None else np.zeros((len(g.positions), 2), np.float32)
            uv2 = np.asarray(g.uvs2, np.float32) if g.uvs2 is not None else None
            out.append((np.asarray(g.positions, np.float64), np.asarray(g.faces, np.int64).reshape(-1, 3), part, s.material,
                        (uv, uv2), s.material_index))
        return out


class _Node:
    __slots__ = ("type", "world", "parent", "axis", "parts", "mesh", "skinned", "kids", "inst", "hidden", "health")

    def __init__(self, type_, world, parent):
        self.type, self.world, self.parent = type_, world, parent
        self.axis = None
        self.parts: list[int] = []
        self.mesh = None
        self.skinned = False
        self.kids: list[_Node] = []
        self.hidden: set[int] = set()
        self.health: dict[int, tuple[float, bool]] = {}  # part index -> (health, indestructible)


def component_tree(vs: Vehicles, part, ve) -> _Node:
    root = _Node("VehicleEntityData", _mat(ve.get("Transform")), None)

    def mesh_name(value):
        if isinstance(value, Import):
            return vs.name_of(value.partition)
        return None

    if ve.get("Mesh") is not None:
        root.mesh = mesh_name(ve.get("Mesh"))

    def visit(ref, parent: _Node, depth: int):
        x = part.resolve(ref) if isinstance(ref, Ref) else None
        if x is None or not hasattr(x, "type") or x.type in SKIP_TYPES or depth > 40:
            return
        n = _Node(x.type, _mat(x.get("Transform")) @ parent.world, parent)
        if x.type == "ChildComponentData":
            body = part.resolve(x.get("MovingBody")) if isinstance(x.get("MovingBody"), Ref) else None
            if body is not None and getattr(body, "type", "") == "ChildRotationBodyData":
                n.axis = int(body.get("RotationAxis", -1))
        for h in x.get("HealthStates") or []:
            hs = part.resolve(h) if isinstance(h, Ref) else None
            pi = hs.get("PartIndex") if hs is not None and hasattr(hs, "get") else None
            if isinstance(pi, int) and 0 <= pi < 0xFFFF:
                n.parts.append(pi)
                n.health.setdefault(pi, (float(hs.get("Health") or 0.0), bool(hs.get("Indestructable"))))
        if x.type == "RotorComponentData":
            # The blades (drawn when slow) are this rotor's part; the blur disc (drawn when fast) is left out.
            lo, hi = x.get("LowRpmModel") or {}, x.get("HighRpmModel") or {}
            if isinstance(lo, dict) and isinstance(lo.get("PartIndex"), int) and 0 <= lo["PartIndex"] < 0xFFFF:
                n.parts.append(lo["PartIndex"])
            if isinstance(hi, dict) and isinstance(hi.get("PartIndex"), int) and 0 <= hi["PartIndex"] < 0xFFFF:
                root.hidden.add(hi["PartIndex"])
            n.axis = 10 + int(x.get("RotationAxis", 0))
        if x.type in MESH_COMPONENTS:
            n.mesh = mesh_name(x.get("Mesh"))
            n.skinned = x.get("Skeleton") is not None
        parent.kids.append(n)
        for c in x.get("Components") or []:
            visit(c, n, depth + 1)

    for c in ve.get("Components") or []:
        visit(c, root, 0)
    return root


def _nodes(root: _Node):
    stack = [root]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(n.kids)


def _ancestors(n: _Node):
    while n is not None:
        yield n
        n = n.parent


GEAR = {"TrackWheelComponentData", "WheelComponentData", "TrackComponentData", "TireTrailVehicleComponentData"}


def _geometry(vs: Vehicles, meshes: list[_Node], root: _Node, part_node: dict, lod: int, notes: list[str],
              raw: bool = False, unread: set | None = None, looks=None) -> list:
    """Level `lod` of every mesh (each mesh's last level where it has fewer), placed on the vehicle: [(verts, faces,
    owner node per vertex, part index per triangle, material, composite, uvs, look per triangle)] in the game's frame
    (the last two None without `looks`). `raw` keeps every drawn section (the game's whole model as it stands, to
    compare the pack with). The meshes not read go to `unread`."""
    geoms = []
    for mn in meshes:
        if not raw and EFFECT_MESH.search(mn.mesh.rsplit("/", 1)[-1]):
            continue
        secs = None
        for k in range(lod, -1, -1):
            # A level of a mesh not in the install: its next finer level stands in.
            try:
                secs = vs.mesh_geometry(mn.mesh, k)
                break
            except (UnsupportedFrostbite, ValueError, IndexError, KeyError) as e:
                if lod == 0:
                    notes.append(f"{mn.mesh}: {e}")
                if unread is not None and k == lod:
                    unread.add(id(mn))
        if secs is None:
            continue
        for pos, faces, pidx, material, *more in secs:
            uv, mindex = more if len(more) == 2 else ((np.zeros((len(pos), 2), np.float32), None), -1)
            if not raw and SKIP_MATERIAL.search(material or ""):
                continue
            look = np.full(len(faces), looks.of_section(mn.mesh, mindex, material or ""), np.int64) if looks else None
            uv = (uv[1] if uv[1] is not None and looks.second_uv(mn.mesh, mindex) else uv[0]) if looks else None
            if pidx is not None and not mn.skinned and mn is root:
                # Composite: each vertex in its part's frame. A part no component places (an unlock's or a weapon's
                # piece: missiles, kits) and a rotor's blur disc are left out.
                world = pos.copy()
                owner = np.empty(len(pos), object)
                off = set(root.hidden) | {int(pi) for pi in np.unique(pidx) if int(pi) not in part_node}
                if off:
                    keep = ~np.isin(pidx, list(off))
                    kept = keep[faces].all(1)
                    faces = faces[kept]
                    if look is not None:
                        look = look[kept]
                for pi in np.unique(pidx):
                    sel = pidx == pi
                    pn = part_node.get(int(pi))
                    m = pn.world if pn is not None else mn.world
                    world[sel] = pos[sel] @ m[:3, :3] + m[3, :3]
                    owner[sel] = pn if pn is not None else mn
                geoms.append((world, faces, owner, pidx[faces[:, 0]] if len(faces) else np.zeros(0, np.int64), material,
                              True, uv, look))
            else:
                # A rigid mesh, or a skinned one (tracks, antennas) in its bind pose: in its component's frame.
                world = pos @ mn.world[:3, :3] + mn.world[3, :3]
                owner = np.empty(len(pos), object)
                owner[:] = mn
                geoms.append((world, faces, owner, np.full(len(faces), -1, np.int64), material, False, uv, look))
    return geoms


def build_vehicle(vs: Vehicles, name: str, domain: str, dm: list | None = None,
                  raw: bool = False, looks=None) -> tuple[list, dict, list[str]]:
    """([(level, {part: (verts, faces)})] for every level of detail the vehicle's meshes have, finest first, in the
    figure frame; pivots; notes) of one blueprint. Its hit regions (from the finest level) are appended to `dm` when a
    list is given (`hit_regions`). `raw`: every drawn section of every mesh, nothing left out (one level). With
    `looks` (a `VehicleLooks` made `for_unit` of this blueprint) each part is (verts, faces, uvs, mats)."""
    part = vs.partition(name)
    ve = part.of_type("VehicleEntityData")[0]
    root = component_tree(vs, part, ve)
    nodes = list(_nodes(root))
    part_node: dict[int, _Node] = {}
    for n in nodes:
        for pi in n.parts:
            part_node.setdefault(pi, n)
    notes: list[str] = []
    # Unlockable kits (armour cages, extra plates) are not the vehicle as it spawns: they sit under unlock components,
    # which the tree leaves out; kit meshes named so outside them (a tank's antennas, stowage) are its default look.
    meshes = [n for n in nodes if n.mesh]
    if not meshes:
        raise UnsupportedFrostbite("no mesh component")
    main = root if root.mesh else meshes[0]
    try:
        levels = 1 if raw else max(1, vs.mesh_levels(main.mesh))
    except (UnsupportedFrostbite, ValueError, IndexError, KeyError, struct_error):
        levels = 1

    def role(n: _Node | None) -> str:
        for a in _ancestors(n):
            if a.type in GEAR:
                return "gear"
        if n is not None and n.mesh and n is not root and n.skinned and re.search(r"track", n.mesh.rsplit("/", 1)[-1]):
            return "gear"
        if n is not None and n.mesh and n is not root and AERIAL.search(n.mesh.rsplit("/", 1)[-1]):
            return "aerial"
        return "hull"

    geoms = _geometry(vs, meshes, root, part_node, 0, notes, raw, looks=looks)
    if not geoms:
        raise UnsupportedFrostbite("no geometry read: " + "; ".join(notes[:2]))
    # Joints: the yaw joint with the most vertices under it is the turret; the pitch joint under it with the most, the gun.
    per_joint: dict[int, int] = {}  # id(yaw/pitch node) -> vertices under it
    joint_of: dict[int, _Node] = {}
    for world, faces, owner, *_ in geoms:
        for o in set(owner.tolist()):
            cnt = int((owner == o).sum())
            for a in _ancestors(o):
                if a.axis in (0, 1):
                    per_joint[id(a)] = per_joint.get(id(a), 0) + cnt
                    joint_of[id(a)] = a
    yaw = max((joint_of[k] for k in per_joint if joint_of[k].axis == 1), key=lambda j: per_joint[id(j)], default=None)
    pitch = None
    if yaw is not None:
        # The main gun: of the pitch joints on the turret, the one whose geometry reaches furthest forward of its joint
        # (the barrel), not the one with most vertices (a remote weapon station can have more).
        under = [joint_of[k] for k in per_joint if joint_of[k].axis == 0 and yaw in list(_ancestors(joint_of[k]))[1:]]

        def reach(j: _Node) -> float:
            best = 0.0
            for world, _f, owner, *_ in geoms:
                sel = np.array([j in list(_ancestors(o)) for o in owner.tolist()]) if len(owner) else np.zeros(0, bool)
                if sel.any():
                    best = max(best, float((world[sel, 2] - j.world[3, 2]).max()))
            return best

        pitch = max(under, key=reach, default=None)
    if domain != "ground":
        yaw = pitch = None
    rotor = None
    if domain == "air":
        rotors = [n for n in nodes if n.type == "RotorComponentData" and n.axis == 11]
        if rotors:
            def spread(r: _Node) -> float:
                ext = 0.0
                for world, _f, owner, *_ in geoms:
                    sel = np.array([r in list(_ancestors(o)) for o in owner.tolist()]) if len(owner) else np.zeros(0, bool)
                    if sel.any():
                        d = world[sel] - r.world[3, :3]
                        ext = max(ext, float(np.hypot(d[:, 0], d[:, 2]).max()))
                return ext

            rotor = max(rotors, key=spread)
            if spread(rotor) < 1.0:
                rotor = None
    if raw:
        yaw = pitch = rotor = None
    cache: dict[int, str] = {}

    def label(o: _Node) -> str:
        if id(o) not in cache:
            anc = list(_ancestors(o))
            if rotor is not None and rotor in anc:
                cache[id(o)] = "rotor"
            elif pitch is not None and pitch in anc:
                cache[id(o)] = "gun"
            elif yaw is not None and yaw in anc:
                cache[id(o)] = "turret"
            else:
                cache[id(o)] = role(o)
        return cache[id(o)]

    def tag(geoms: list) -> tuple[dict, list]:
        acc: dict[str, list] = {}
        tagged = []  # (verts, faces, part per triangle, part index per triangle, material)
        for world, faces, owner, tri_pidx, material, _composite, uv, look in geoms:
            labels = np.empty(len(world), object)
            for o in set(owner.tolist()):
                labels[owner == o] = label(o)
            # A triangle goes with its first vertex's part.
            tri_part = labels[faces[:, 0]]
            tagged.append((world, faces, tri_part, tri_pidx, material))
            for p in set(tri_part.tolist()):
                on = tri_part == p
                acc.setdefault(p, []).append((world, faces[on]) if look is None else (world, faces[on], uv, look[on]))
        from .modelpack import merge_geo

        parts = {}
        for p, items in acc.items():
            g = merge_geo(items)
            parts[p] = (to_frame(g[0]),) + tuple(g[1:])
        return parts, tagged

    full, tagged = tag(geoms)
    out = [(0, full)]
    for k in range(1, levels):
        # A level whose main mesh is not in the install (its buffers stream with a level) is skipped: the next one
        # stands in, or one simplified from the finest.
        unread: set = set()
        g = _geometry(vs, meshes, root, part_node, k, notes, raw, unread, looks)
        if id(main) in unread:
            if not any(n.startswith("lower levels") for n in notes):
                notes.append(f"lower levels of {main.mesh} not in the install")
            continue
        if g:
            out.append((k, tag(g)[0]))
    pivots = {}
    if yaw is not None and "turret" in full:
        pivots["turret"] = [round(float(x), 4) for x in to_frame(yaw.world[3:4, :3])[0]]
    if pitch is not None and "gun" in full:
        pivots["gun"] = [round(float(x), 4) for x in to_frame(pitch.world[3:4, :3])[0]]
    if rotor is not None and "rotor" in full:
        pivots["rotor"] = [round(float(x), 4) for x in to_frame(rotor.world[3:4, :3])[0]]
    if dm is not None:
        health: dict[int, tuple[float, bool]] = {}
        for n in nodes:
            for pi, h in n.health.items():
                health.setdefault(pi, h)
        dm.extend(hit_regions(tagged, health, zones(ve)))
    return out, pivots, notes


#: The blueprint's direction zones (`<Front|Rear|Left|Right|Top>HealthZone`): which way a hit comes from on the vehicle.
ZONES = ("front", "rear", "left", "right", "top")


def zones(ve) -> dict[str, dict]:
    """The vehicle's direction zones that have health: {zone: {hp, shield, minAngle, angleMultiplier, angleDamage}}."""
    out = {}
    for z in ZONES:
        hz = ve.get(z.capitalize() + "HealthZone")
        if not isinstance(hz, dict) or not float(hz.get("MaxHealth") or 0) > 0:
            continue
        out[z] = {"hp": float(hz["MaxHealth"]), "shield": float(hz.get("MaxShieldHealth") or 0.0),
                  "minAngle": float(hz.get("MinDamageAngle") or 0.0),
                  "angleMultiplier": round(float(hz.get("DamageAngleMultiplier") or 1.0), 4),
                  "angleDamage": bool(hz.get("UseDamageAngleCalculation"))}
    return out


def zone_of_normals(n: np.ndarray, have: set[str], at: np.ndarray | None = None) -> np.ndarray:
    """The direction zone each face (unit normal, figure frame: x forward, y up, z right) faces: front, rear, left,
    right, or top where the vehicle has a top zone. A face that points mostly down, or up without a top zone, goes
    with the side it lies on: its centre `at` against the part's box (by the normal's own side when not given)."""
    def side(d: np.ndarray) -> np.ndarray:
        return np.where(np.abs(d[:, 0]) >= np.abs(d[:, 2]), np.where(d[:, 0] >= 0, "front", "rear"),
                        np.where(d[:, 2] >= 0, "right", "left")).astype(object)

    out = side(n)
    flat = np.abs(n[:, 1]) > np.maximum(np.abs(n[:, 0]), np.abs(n[:, 2]))
    if at is not None and flat.any():
        lo, hi = at.min(0), at.max(0)
        rel = (at - (lo + hi) / 2) / np.maximum((hi - lo) / 2, 1e-6)
        out[flat] = side(rel[flat])
    if "top" in have:
        out[flat & (n[:, 1] > 0)] = "top"
    return out


#: Triangles kept for the hit regions, more than the visual levels keep: the zones of all moving parts together,
#: and each destructible piece.
DM_ZONE_BUDGET = 20000
DM_PIECE_BUDGET = 2000


def hit_regions(tagged: list, health: dict[int, tuple[float, bool]], zone_hp: dict[str, dict]) -> list:
    """The `dm` nodes of one vehicle as (name, verts, faces, extras):

    - `<part>_<zone>`: the surface of a part (hull, turret, gun, rotor) facing each direction zone of the
      blueprint, extras {part, group: "zone", zone, hp, shield, minAngle, angleMultiplier, angleDamage};
    - `piece<index>`: each destructible piece of the composite model (a `HealthStateData` whose health can run
      out), extras {part, group: "piece", hp, material}.
    """
    from .modelpack import merge, simplify, weld

    out = []
    if zone_hp:
        by_part: dict[str, list] = {}
        for world, faces, tri_part, _pi, _mat in tagged:
            for p in set(tri_part.tolist()):
                if p != "gear":
                    by_part.setdefault(p, []).append((world, faces[tri_part == p]))
        full = {}
        for p, items in by_part.items():
            v, f = merge(items)
            v, f = weld(to_frame(v), f)
            if len(f):
                full[p] = (v, f)
        for p, (v, f) in sorted(simplify(full, DM_ZONE_BUDGET).items()):
            if not len(f):
                continue
            tri = v[f].astype(np.float64)
            nrm = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
            nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
            zone = zone_of_normals(nrm, set(zone_hp), tri.mean(1))
            for z in ZONES:
                sel = zone == z
                if z in zone_hp and sel.any():
                    zv, zf = weld(v, f[sel], 1e-5)
                    out.append((f"{p}_{z}", zv, zf, {"part": p, "group": "zone", "zone": z, **zone_hp[z]}))
    pieces: dict[int, list] = {}
    info: dict[int, dict] = {}
    for world, faces, tri_part, tri_pidx, material in tagged:
        for pi in set(tri_pidx.tolist()):
            hp = health.get(pi)
            if pi < 0 or hp is None or hp[1] or not 0 < hp[0] < 10000:
                continue
            sel = tri_pidx == pi
            pieces.setdefault(pi, []).append((world, faces[sel]))
            c = info.setdefault(pi, {"parts": {}, "material": material or ""})
            for p in tri_part[sel].tolist():
                c["parts"][p] = c["parts"].get(p, 0) + 1
    for pi in sorted(pieces):
        v, f = merge(pieces[pi])
        v, f = weld(to_frame(v), f)
        if not len(f):
            continue
        v, f = simplify({"piece": (v, f)}, DM_PIECE_BUDGET)["piece"]
        c = info[pi]
        part = max(c["parts"], key=c["parts"].get)
        out.append((f"piece{pi}", v, f, {"part": part, "group": "piece", "hp": health[pi][0],
                                         "material": c["material"].rsplit("/", 1)[-1]}))
    return out


def describe(vs: Vehicles, name: str) -> dict:
    """The catalogue entry of a blueprint: id, name, class, nation, key, domain."""
    part = vs.partition(name)
    ve = part.of_type("VehicleEntityData")[0]
    sid = str(ve.get("NameSid") or "")
    bundle = vs.bundle_of(name)
    stem = name.rsplit("/", 1)[-1]
    words = (bundle or stem).lower()
    domain, cls = "ground", "vehicle"
    for rx, d, c in KIND:
        if re.search(rx, "_" + words + "_"):
            domain, cls = d, c
            break
    m = re.match(r"vehicle_[a-z]+_[a-z]+_([a-z]{2,3})_", words)
    nation = NATIONS.get(m.group(1), "") if m else ""
    m = re.match(r"([a-z]{2,3})_", stem)
    if not nation and m:
        nation = NATIONS.get(m.group(1), "")
    key, real_nation = "", ""
    for text in (stem, words):
        flat = re.sub(r"[^a-z0-9]", "", text.lower())
        for rx, k, nat in REAL:
            if re.search(rx, flat):
                key, real_nation = k, nat
                break
        if key:
            break
    label = key or re.sub(r"^id_p_vname_|^id_vname_", "", sid.lower()).upper() or stem.upper()
    if re.search(r"night", words):
        label += " (night)"
    return {"id": stem, "kind": "vehicle", "name": label, "class": cls, "nation": nation or real_nation,
            "key": key, "domain": domain, "blueprint": name, "nameSid": sid, "bundle": bundle}


def fingerprint(vs: Vehicles, name: str) -> str:
    e = vs.sb.ebx.get(name.lower())
    return hashlib.sha1(repr((name, e.sha1 if e else None)).encode()).hexdigest()[:16]


#: Camouflage colour parameters, background first; the weights each gets where the pattern is not read.
CAMO = ("camobackground", "camocolor1", "camocolor2", "camocolor3")
CAMO_WEIGHTS = (0.4, 0.2, 0.2, 0.2)
#: The texture parameters that hold a paint mask (its third channel: where the paint goes), and the camouflage pattern.
MASK_PARAMS = ("masks", "specular")
PATTERN_PARAMS = ("camopatterntexture", "camo")


class VehicleLooks:
    """The materials of Battlefield 4 and 1 vehicles (see `looks`): a section's material is its mesh asset's
    material at the section's index (`legacytexture.LegacyMaterials`), its colour map the one the bundle's variation
    database or the shader names. The vehicles' grey colour maps take their paint in the shader: the paint mask's
    third channel says where, the base colour and the camouflage colours what - mixed in the shares the camouflage
    pattern covers (by its channels; the share each colour gets where the pattern is not in the install is
    `CAMO_WEIGHTS`). The pattern itself is not laid on: the paint is its average."""

    def __init__(self, vs: Vehicles, largest: int = 1024):
        from .legacytexture import LegacyMaterials

        self.vs = vs
        self.gen = vs.install.generation
        self.mats = LegacyMaterials(vs, self.gen)
        self.largest = largest
        self.images: dict = {}
        self.dbs = {}
        for name in vs.sb.ebx:
            if name.endswith("/meshvariationdb_win32"):
                self.dbs.setdefault(name.rsplit("/", 2)[-2], name)
        self._materials: dict[str, list] = {}
        self.unit = None

    def for_unit(self, blueprint: str):
        from .looks import Looks

        db = self.dbs.get(self.vs.bundle_of(blueprint).lower())
        if db:
            self.mats.read_variation_db(db)
        self.unit = Looks()
        return self

    @property
    def items(self) -> list[dict]:
        return self.unit.items

    def image(self, name: str, alpha: bool = False, largest: int | None = None):
        from .legacytexture import texture_image

        key = (name, alpha, largest or self.largest)
        if key not in self.images:
            try:
                self.images[key] = texture_image(self.vs.install, self.vs.sb.res, self.vs.sb.chunks, self.gen, name,
                                                 largest or self.largest, alpha)
            except (UnsupportedFrostbite, ValueError, KeyError, OSError, struct_error):
                self.images[key] = None
                if self.unit is not None:
                    self.unit.counts["failed"] += 1
        return self.images[key]

    def paint(self, mat, siblings: list = ()) -> tuple[np.ndarray | None, tuple | None]:
        """(mask, linear paint colour) of a material, or (None, None) where its shader gives no paint. A camouflaged
        material that sets no colours of its own (the shader's defaults, which are not in the bundles) takes those of
        a sibling in the same mesh that does."""
        v = mat.vectors
        if "camo" in mat.textures and not any(k in v for k in CAMO):
            v = next((m.vectors for m in siblings if any(k in m.vectors for k in CAMO)), v)
        colours = [v.get(k) for k in CAMO]
        base = v.get("color")
        if base is not None and colours[0] is None:
            colours[0] = base
        have = [(k, c) for k, c in enumerate(colours) if c is not None and len(c) >= 3 and np.isfinite(c[:3]).all()]
        if not have:
            return None, None
        weights = np.array(CAMO_WEIGHTS, np.float64)
        pattern = next((mat.textures[p] for p in PATTERN_PARAMS if mat.textures.get(p)), None)
        cover = self.image(pattern, largest=128) if pattern else None
        if cover is not None:
            c = cover[..., :3].reshape(-1, 3).astype(np.float64) / 255.0
            share = (c > 0.5).mean(0)
            weights = np.array([max(0.0, 1.0 - share.sum()), *share])
        cols = np.array([np.clip(c[:3], 0, 1) for _k, c in have], np.float64)
        w = np.array([weights[k] for k, _c in have], np.float64)
        if w.sum() <= 0:
            w = np.ones(len(have))
        paint = tuple(float(x) for x in (cols * w[:, None]).sum(0) / w.sum())
        mask_name = next((mat.textures[p] for p in MASK_PARAMS if mat.textures.get(p)), None)
        mask = self.image(mask_name) if mask_name else None
        return mask, paint

    def second_uv(self, mesh: str, index: int) -> bool:
        """Whether a section's colour map is laid on by its second texture coordinates: Battlefield 4's camouflaged
        materials tile the camouflage over the first set and lay the colour map on with the second."""
        mats = self._materials.get(mesh) or []
        return self.gen == "bf4" and 0 <= index < len(mats) and "camo" in mats[index].textures

    def of_section(self, mesh: str, index: int, name: str) -> int:
        from . import looks

        if mesh not in self._materials:
            self._materials[mesh] = self.mats.materials(mesh)
        mats = self._materials[mesh]
        mat = mats[index] if 0 <= index < len(mats) else None
        kind = looks.kind_of(name, mat.shader if mat else "", (mat.texture or "") if mat else "")
        if kind == "glass":
            tint = mat.vectors.get("colortint") if mat else None
            colour = tuple(float(x) for x in np.clip(np.asarray(tint[:3]) ** (1 / 2.2), 0, 1)) if tint is not None else None
            return self.unit.index(("glass", colour), lambda: looks.glass(name, colour))
        image = self.image(mat.texture, alpha=True) if mat is not None and mat.texture else None
        if image is not None and kind == "light" and np.mean(image[..., :3]) < looks.DARK:
            image = None
        if image is None:
            return self.unit.index(("flat", kind, name.lower() if kind == "light" else ""), lambda: looks.flat(name, kind))
        mask, paint = self.paint(mat, mats) if kind in ("paint", "decal") else (None, None)

        def make():
            from .legacytexture import cutout

            im = image
            if paint is not None:
                m = None
                if mask is not None:
                    from PIL import Image

                    mk = mask[..., 2]
                    if mk.shape != im.shape[:2]:
                        mk = np.asarray(Image.fromarray(mk).resize((im.shape[1], im.shape[0]), Image.BILINEAR))
                    m = mk.astype(np.float32) / 255.0
                im = looks.painted(im, m, paint)
            cut = cutout(mat.texture, mat.shader, im)
            if not cut:
                im = np.ascontiguousarray(im[..., :3])
            return looks.textured(mat.texture.rsplit("/", 1)[-1], im, kind, cut,
                                  key=f"{mat.texture} {paint}" if paint else mat.texture)

        return self.unit.index((mat.texture, paint), make)
