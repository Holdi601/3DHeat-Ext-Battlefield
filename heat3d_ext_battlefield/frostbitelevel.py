"""
A Frostbite level as one model: its static meshes where the level puts them.

What places a mesh
------------------
A level is a tree of partitions — the level, its sub-worlds, their layers — and
the content pipeline gathers everything static in each of them into a static
model group: an array of members, one per mesh, each with an array of instance
transforms. That array is where nearly all of a level's buildings, props and
scenery are. Battlefield 6 ships no type library in readable form (see
`frostbiteebx`), so the member's layout was read off the data and is pinned here
by its type GUID and signature, which are in every partition that uses it::

    member (224 bytes)       +88   array of instance transforms
                             +112  the object blueprint, an import
                             +160  the mesh asset, an import
    instance transform (64)  right, up, forward, translation: four vec3,
                             each padded to sixteen bytes

The evidence for the reading: in the member arrays of a level, the field at +160
imports a partition named like a MeshSet in every member, and every copy of a
level resolved to one; the array at +88 is always of the
64-byte type; its first three rows are a rotation, scaled — two in three copies
have a determinant of 1 to a thousandth, the rest are scaled or mirrored props —
and the translations draw the level's buildings where its sub-world names say
they are, on the terrain backdrop's hole for the play area. A mirrored copy
(negative determinant) has its triangles re-wound. The type GUIDs and signatures are the same in every
level, so a game update that changes the layout changes the signature, and the
reader then finds nothing and says so rather than misreading.

A point of a mesh lands at ``x·right + y·up + z·forward + translation``, in the
game's own frame: metres, Y up. The group's own transform is the identity in
every group of the levels checked, and is not applied.

The partition a member imports its mesh from is named after the mesh, so the
MeshSet res of the same name is the geometry.

What is not here
----------------
- Objects placed one by one rather than grouped: destructible prefabs and
  gameplay objects. They are a small part of what is drawn, and each kind has
  its own layout to pin down.
- The terrain's own colour at the resolution the game draws it near a player.
  The play area's heightfield (`frostbiteterrain`) is coloured from the terrain
  backdrop's colour map, 32 m a pixel.

The ground
----------
Two parts: `ground:terrain`, the heightfield of the terrain square, and
`ground:terrain backdrop`, the coarse terrain meshes the game draws for the
distance — tens of kilometres round the map, with a hole where the heightfield
is — which the level places in its own static model group. Meshes whose
material blends into the terrain are `ground:terrain blend`.

Textures
--------
With a texture size, each drawn section's colour map is found through the
level's shader block depots (`frostbitematerial`) and written with the
section's texture coordinates, which tile; the parts are then one per
category and texture, `structure:buildings t_<texture>`.

A block's tint (`frostbitematerial.block_tint`) on a grey map rides in the
vertices: the part `... (tinted)` keeps the map as one image and carries the
tint as its `COLOR_0`, its material flagged `extras.tintByVertexColor` (the
viewer multiplies the texture by it). Tints brighter than the map (a channel
above 1, up to 2) go to `... (tinted bright)`, drawn with one copy of the map
brightened by the largest such tint it takes in the level, the rest of each
tint in `COLOR_0`. See `palette_building` for the backdrop buildings drawn
through a palette.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .frostbite import UnsupportedFrostbite
from .frostbitebundle import LevelCatalogue
from .frostbiteebx import Partition, partition_guid, read_partition
from .frostbitematerial import CUTOUT_NAME
from .frostbitemesh import MESHSET, decode_sections, read_meshset

#: The static model group member, and the transform its instances are.
MEMBER = (bytes.fromhex("ad13064e92c8195914bc2c0dee33e139"), 0xF861A878)
TRANSFORM = (bytes.fromhex("101dce064e9a64fc2a9fa9d482576ffa"), 0x5E6D8C37)

MEMBER_SIZE = 224
MEMBER_TRANSFORMS = 88
MEMBER_MESH = 160
#: An array of one pointer a copy: the object variation it is drawn in, or null.
MEMBER_VARIATIONS = 32
#: An object variation's type; its name hash is a u32 32 bytes into its instance.
OBJECT_VARIATION = bytes.fromhex("235f2a9c2c2819d359772c072bc47082")
VARIATION_HASH = 32
TRANSFORM_SIZE = 64

#: Part names by what a mesh's asset path says it is. The first match wins;
#: anything else is a prop. The patterns are Frostbite's own folder names.
CATEGORIES = (
    ("water:water", re.compile(r"water", re.I)),
    ("structure:trees", re.compile(r"/(vegetation|foliage|trees?)/|tree|bush|grass", re.I)),
    ("structure:rocks", re.compile(r"/rocks?/|rock|cliff|boulder", re.I)),
    ("structure:buildings", re.compile(r"/architecture/|building|house|wall", re.I)),
    ("structure:infrastructure", re.compile(r"road|bridge|pylon|pipeline|fence|rail", re.I)),
)
TERRAIN_PART = "ground:terrain"
#: The soldiers' walkable surfaces, from the level's navigation mesh.
NAV_PART = "nav:walkable"
#: The level's distant terrain meshes, and meshes that blend into the terrain.
BACKDROP_PART = "ground:terrain backdrop"
BLEND_PART = "ground:terrain blend"
GROUND_PARTS = (BACKDROP_PART, BLEND_PART)

#: Meshes that are effects rather than surfaces — smoke plumes, scaled up
#: hundreds of times into a sheet over the whole level — by their asset path.
EFFECTS = re.compile(r"(^|/)fx/", re.I)
#: Meshes made for cinematics: a helicopter flying through a scene, placed
#: where the scene starts and drawn there in cyan through its channel mask.
CINEMATIC = re.compile(r"/cinematics?/|_cin_mesh$", re.I)
#: Lighting helpers: planes that block light, never drawn in the game, which
#: stood out of a level as flat cards.
LIGHTING = re.compile(r"(^|/)lighting/meshes/|light_?blocker", re.I)

#: A mesh whose own bounding box is longer than this is not geometry this
#: reader decodes right: the level's cable sets declare boxes of 70 to 300
#: kilometres and are placed at zero scale. The terrain backdrop is exempt.
LARGEST = 20_000.0

#: Pictures on cards: matte paintings, skyline planes and smoke plumes, painted to be seen from the play area. Seen
#: from anywhere else they are walls hundreds of metres high (one level's five skyline meshes: 358 cards of 70,000
#: square metres on average).
CARD_NAME = re.compile(r"matte_?painting|backdrop_?planes?|smoke_?plumes?|skyline_?cards?|plane_?render", re.I)
#: A mesh is such a card by its shape too: its triangles this large on average (square metres), and this share of
#: their area standing upright. A building's walls, low-poly as backdrop buildings are, average a few hundred.
CARD_AREA = 20_000.0
CARD_UPRIGHT = 0.7
#: How far round the play area and the heightfield geometry is kept, in metres. The distant backdrops of the newer
#: levels reach 37 to 210 km and stray copies lie 15 km out; drawn whole, they made a level's bounds that wide and
#: its play area a speck in them.
REACH = 2_000.0


def _areas(points: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each triangle's area and whether it stands upright (its normal within 17 degrees of level)."""
    p = np.asarray(points, np.float64)
    a, b, c = p[faces[:, 0]], p[faces[:, 1]], p[faces[:, 2]]
    cross = np.cross(b - a, c - a)
    area = np.linalg.norm(cross, axis=1) / 2
    return area, np.abs(cross[:, 1]) < 0.3 * 2 * area


def is_card(points: np.ndarray, faces: np.ndarray) -> bool:
    """Whether a placed mesh is pictures on upright cards (see `CARD_AREA`), by its world-space triangles."""
    if not len(faces):
        return False
    area, upright = _areas(points, faces)
    total = area.sum()
    if total <= 0 or total / len(faces) < CARD_AREA:
        return False
    return bool(area[upright].sum() / total >= CARD_UPRIGHT)


def card_faces(points: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """The upright triangles larger than `CARD_AREA`, as a mask: in a backdrop terrain, the skirts and cards round
    its edge, walls kilometres long when seen from beside the play area."""
    if not len(faces):
        return np.zeros(0, bool)
    area, upright = _areas(points, faces)
    return upright & (area > CARD_AREA)


def play_rect(origins: np.ndarray, margin: float = 150.0) -> tuple[float, float, float, float] | None:
    """The play area on x and z: where the middle 98 % of the placed copies stand, and a margin."""
    if origins is None or not len(origins):
        return None
    lo = np.percentile(origins[:, [0, 2]], 1, axis=0) - margin
    hi = np.percentile(origins[:, [0, 2]], 99, axis=0) + margin
    return float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])


def reach_rect(rect: tuple[float, float, float, float], reach: float = REACH) -> tuple[float, float, float, float]:
    """`rect` grown by `reach` on every side."""
    x0, z0, x1, z1 = rect
    return x0 - reach, z0 - reach, x1 + reach, z1 + reach


def within(points: np.ndarray, faces: np.ndarray, rect: tuple[float, float, float, float]) -> np.ndarray:
    """The faces whose corners all lie inside `rect` (x and z), as a mask: a backdrop's triangles reach
    kilometres, so one with a corner inside can still span the whole backdrop."""
    if not len(faces):
        return np.zeros(0, bool)
    x0, z0, x1, z1 = rect
    p = np.asarray(points)
    inside = (p[:, 0] >= x0) & (p[:, 0] <= x1) & (p[:, 2] >= z0) & (p[:, 2] <= z1)
    return inside[faces].all(axis=1)


#: The largest side of a terrain backdrop's colour map, in pixels: one map spans kilometres of land.
BACKDROP_SIDE = 2048

#: Flat colours, as the other games' exports use for untextured parts.
COLOURS = {
    "ground:terrain": (0.42, 0.38, 0.30),
    "ground:terrain backdrop": (0.42, 0.38, 0.30),
    "ground:terrain blend": (0.45, 0.40, 0.32),
    "structure:buildings": (0.62, 0.60, 0.56),
    "structure:props": (0.55, 0.50, 0.42),
    "structure:trees": (0.25, 0.38, 0.20),
    "structure:rocks": (0.48, 0.45, 0.40),
    "structure:infrastructure": (0.45, 0.45, 0.47),
    "water:water": (0.20, 0.35, 0.50),
    "nav:walkable": (0.10, 0.80, 0.30),
}


def find_level(root: str | Path, name: str):
    """
    A level's tables (a `frostbitebundle.LevelTable`) by its name, or by a path
    to the `.toc` itself.
    """
    from .frostbitebundle import LevelTable, level_sources

    tables = level_sources(root)
    if Path(name).suffix.lower() == ".toc" and Path(name).is_file():
        toc = Path(name)
        known = tables.get(toc.stem.lower())
        supplements = known.supplements if known and known.toc.resolve() == toc.resolve() else ()
        return LevelTable(toc.stem.lower(), toc, "given", supplements)
    key = name.lower()
    if key in tables:
        return tables[key]
    near = sorted(t for t in tables if key in t)
    if len(near) == 1:
        return tables[near[0]]
    raise UnsupportedFrostbite(
        f"no level called {name!r}"
        + (f"; did you mean one of {', '.join(near)}?" if near else "; `levels` lists them")
    )


def ebx_prefix(toc: Path) -> str:
    """
    The path a level's own partitions are named under.

    A level's table sits at `Data/Win32/<path>/<level>.toc`, and its partitions
    are named `<path>/...` — lower case, forward slashes.
    """
    parts = [p.lower() for p in toc.parent.parts]
    if "win32" not in parts:
        raise UnsupportedFrostbite(f"{toc} is not under a Win32 folder")
    return "/".join(parts[parts.index("win32") + 1 :]) + "/"


@dataclass
class Placements:
    #: Mesh name -> instance transforms, (N, 4, 4) float32 rows as stored.
    meshes: dict[str, list[np.ndarray]] = field(default_factory=dict)
    #: Partition name -> copies placed from it.
    partitions: dict[str, int] = field(default_factory=dict)
    #: Members whose mesh import names no MeshSet the level has.
    unresolved: int = 0
    #: Copies placed one by one, by object and prefab references.
    objects: int = 0
    #: Grouped copies drawn in an object variation rather than as the mesh is.
    variations: int = 0

    def copies(self) -> int:
        return sum(len(t) for blocks in self.meshes.values() for t in blocks)


def _members(partition: Partition, name: str) -> list[tuple[int, np.ndarray, list[int | None]]]:
    """
    (import index of the mesh, transforms, import index of each copy's object
    variation or None) for each member of each group.
    """
    member = partition.type_index(*MEMBER)
    transform = partition.type_index(*TRANSFORM)
    if not member:
        return []
    data = partition.data
    out = []
    for array in partition.arrays:
        if array.type not in member:
            continue
        for i in range(array.count):
            at = array.offset + i * MEMBER_SIZE
            if at + MEMBER_SIZE > len(data):
                raise UnsupportedFrostbite(f"{name}: a group member runs past the data")
            kind, index = partition.pointer(at + MEMBER_MESH)
            if kind != "import":
                continue
            block = partition.array_at(at + MEMBER_TRANSFORMS)
            if block is None or block.type not in transform:
                raise UnsupportedFrostbite(
                    f"{name}: member {i} has no transform array where one should be; "
                    "the member layout is not the one this reader knows"
                )
            if not block.count:
                continue
            rows = np.frombuffer(
                data, dtype="<f4", count=16 * block.count, offset=block.offset
            ).reshape(block.count, 4, 4)
            variations: list[int | None] = [None] * block.count
            chosen = partition.array_at(at + MEMBER_VARIATIONS)
            if chosen is not None and chosen.count == block.count:
                for k in range(chosen.count):
                    what, which = partition.pointer(chosen.offset + 8 * k)
                    variations[k] = which if what == "import" else None
            out.append((index, rows.copy(), variations))
    return out


def variation_hash(level: LevelCatalogue, name: str) -> int:
    """An object variation partition's name hash, 0 when it is not one."""
    entry = level.ebx.get(name)
    if entry is None:
        return 0
    try:
        part = read_partition(level.read(entry.location), name)
    except UnsupportedFrostbite:
        return 0
    if not part.instances:
        return 0
    at = part.instances[0]
    (kind,) = struct.unpack_from("<H", part.data, at)
    if kind not in part.type_index(OBJECT_VARIATION) or at + VARIATION_HASH + 4 > len(part.data):
        return 0
    return struct.unpack_from("<I", part.data, at + VARIATION_HASH)[0]


def find_placements(
    level: LevelCatalogue,
    prefix: str,
    skip: tuple[str, ...] = (),
    report=print,
    partitions: dict[bytes, str] | None = None,
) -> Placements:
    """
    Every grouped mesh copy the level's partitions place, each carrying its
    object variation's hash (see `with_variations`) when `partitions`
    (partition GUID -> name) is given to find the variations by.

    `skip` leaves out partitions whose name contains any of the given strings —
    a game mode's layer, say, when only the common layout is wanted.
    """
    placements = Placements()
    meshes = {e.name for e in level.res.values() if e.res_type == MESHSET}
    guid_names: dict[bytes, str] = {}
    pending: list[tuple[str, bytes, np.ndarray, np.ndarray]] = []
    hashes: dict[bytes, int] = {}

    names = sorted(n for n in level.ebx if n.startswith(prefix))
    if not names:
        raise UnsupportedFrostbite(f"no partition of {level.toc.name} is named under {prefix}")
    for name in names:
        if any(s and s.lower() in name for s in skip):
            continue
        raw = level.read(level.ebx[name].location)
        if MEMBER[0] not in raw:
            continue
        partition = read_partition(raw, name)
        found = _members(partition, name)
        for index, rows, variations in found:
            chosen = np.zeros(len(rows), dtype=np.uint32)
            for k, which in enumerate(variations):
                if which is None or partitions is None:
                    continue
                guid = partition.imports[which][0]
                if guid not in hashes:
                    hashes[guid] = variation_hash(level, partitions[guid]) if guid in partitions else 0
                chosen[k] = hashes[guid]
            pending.append((name, partition.imports[index][0], with_variations(rows, chosen), chosen))

    wanted = {guid for _, guid, _, _ in pending}
    for mesh in sorted(meshes):
        if mesh in level.ebx and len(guid_names) < len(wanted):
            guid = partition_guid(level.read(level.ebx[mesh].location))
            if guid in wanted:
                guid_names[guid] = mesh

    for name, guid, rows, chosen in pending:
        mesh = guid_names.get(guid)
        if mesh is None:
            placements.unresolved += 1
            continue
        placements.meshes.setdefault(mesh, []).append(rows)
        placements.variations += int(np.count_nonzero(chosen))
        short = name[len(prefix) :]
        placements.partitions[short] = placements.partitions.get(short, 0) + len(rows)
    return placements


#: Objects placed one by one: an object reference places an object blueprint,
#: a prefab reference a prefab of further references. Both carry a
#: LinearTransform at +32 (right, up, forward, translation, each a vec3 padded
#: to 16) and the blueprint as an import at +112.
OBJECT_REFERENCE = (bytes.fromhex("a9a6a6ad0d73a898e77c534f52b03d78"), 0xC4856BEC)
PREFAB_REFERENCE = (bytes.fromhex("117c746e0f2b24f790846b609eb8dd3e"), 0xDE3FE9B4)
#: What a partition is, by its first instance: a prefab's definition, or a
#: world or layer that places things. Only the latter are walked from.
PREFAB_BLUEPRINT = (bytes.fromhex("134919fc829d1166507c3345a01b1a05"), 0x0247807D)
#: Blueprints staged out of play, which no player sees: development and test
#: assets, the round-end cinematic's set (a helicopter and light blockers
#: 47 m under the ground in three levels) and the death camera's controller,
#: whose gadgets stand at the world's origin.
STAGED = re.compile(r"^(game/dev/|test/)|/deathflow/|_gameend_")
REFERENCE_TRANSFORM = 32
REFERENCE_BLUEPRINT = 112
#: The object variation an object reference draws its blueprint in, or null.
REFERENCE_VARIATION = 120

#: Prefabs nest; deeper than this is a loop or a mistake.
PREFAB_DEPTH = 8


def partition_names(level: LevelCatalogue) -> dict[bytes, str]:
    """Every partition's GUID -> its name: what an import's GUID refers to."""
    names: dict[bytes, str] = {}
    for name, entry in level.ebx.items():
        try:
            names[partition_guid(level.read(entry.location))] = name
        except UnsupportedFrostbite:
            continue
    return names


def _matrix(rows: np.ndarray) -> np.ndarray:
    """A LinearTransform's four rows as a 4 x 4 matrix acting on row vectors."""
    out = np.zeros((4, 4), dtype=np.float64)
    out[:, :3] = rows[:, :3]
    out[3, 3] = 1.0
    return out


def find_objects(
    level: LevelCatalogue, prefix: str, names: dict[bytes, str], skip: tuple[str, ...] = ()
) -> Placements:
    """
    Every mesh that object and prefab references place, through nested
    prefabs, in world space.

    These are what the content pipeline could not group: destructible
    objects, containers, debris piles. A grouped prefab is referenced as its
    `..._nongroupable_autogen` remainder, so nothing here is also in a static
    model group. An object blueprint is drawn as the meshes it imports — the
    intact ones, not the destroyed (`dc_`) states.

    The walk starts only from worlds and layers: not from a prefab's
    definition (its first instance a prefab blueprint), nor from a partition a
    reference names. A level keeps many of its prefabs under its own folder,
    placed by its worlds in ways other than these references, and a prefab
    walked from as if it were the world puts its contents at its local
    coordinates: in the test level hundreds of copies piled round the
    world's origin, far under the ground.
    """
    meshes = {e.name for e in level.res.values() if e.res_type == MESHSET}
    found = Placements()
    cache: dict[str, Partition | None] = {}
    hashes: dict[bytes, int] = {}

    def partition(name: str) -> Partition | None:
        if name not in cache:
            entry = level.ebx.get(name)
            cache[name] = None
            if entry is not None:
                try:
                    cache[name] = read_partition(level.read(entry.location), name)
                except UnsupportedFrostbite:
                    pass
        return cache[name]

    def references(part: Partition):
        """(transform rows, target partition, variation hash) of each reference in a partition."""
        kinds = set(part.type_index(*OBJECT_REFERENCE)) | set(part.type_index(*PREFAB_REFERENCE))
        for at in part.instances:
            (kind,) = struct.unpack_from("<H", part.data, at)
            if kind not in kinds:
                continue
            what, index = part.pointer(at + REFERENCE_BLUEPRINT)
            if what != "import":
                continue
            target = names.get(part.imports[index][0])
            if target is None or STAGED.search(target):
                continue
            chosen = 0
            if at + REFERENCE_VARIATION + 8 <= len(part.data):
                what, which = part.pointer(at + REFERENCE_VARIATION)
                if what == "import":
                    guid = part.imports[which][0]
                    if guid not in hashes:
                        hashes[guid] = variation_hash(level, names[guid]) if guid in names else 0
                    chosen = hashes[guid]
            yield np.frombuffer(part.data, dtype="<f4", count=16, offset=at + REFERENCE_TRANSFORM), target, chosen

    def visit(name: str, parent: np.ndarray, depth: int, origin: str, variation: int = 0) -> None:
        part = partition(name)
        if part is None or depth > PREFAB_DEPTH:
            return
        kinds = set(part.type_index(*OBJECT_REFERENCE)) | set(part.type_index(*PREFAB_REFERENCE))
        drawn = [
            names.get(guid) for guid, _ in part.imports
            if names.get(guid) in meshes and not names.get(guid).rsplit("/", 1)[-1].startswith("dc_")
        ]
        if depth > 0 and not kinds:
            for mesh in dict.fromkeys(drawn):
                rows = np.zeros((1, 4, 4), dtype=np.float32)
                rows[0, :, :3] = parent[:, :3]
                found.meshes.setdefault(mesh, []).append(with_variations(rows, [variation]))
                found.variations += bool(variation)
                found.partitions[origin] = found.partitions.get(origin, 0) + 1
            return
        for rows, target, chosen in references(part):
            local = _matrix(rows.reshape(4, 4).astype(np.float64))
            visit(target, local @ parent, depth + 1, origin, chosen or variation)

    holders = []
    targets: set[str] = set()
    for name in sorted(n for n in level.ebx if n.startswith(prefix)):
        raw = level.read(level.ebx[name].location)
        if OBJECT_REFERENCE[0] not in raw and PREFAB_REFERENCE[0] not in raw:
            continue
        part = partition(name)
        if part is None:
            continue
        targets.update(target for _rows, target, _chosen in references(part))
        (first,) = struct.unpack_from("<H", part.data, part.instances[0]) if part.instances else (-1,)
        if first not in part.type_index(*PREFAB_BLUEPRINT):
            holders.append(name)
    for name in holders:
        if name in targets or any(s and s.lower() in name for s in skip):
            continue
        visit(name, np.eye(4), 0, name[len(prefix):])
    return found


#: Materials of a stand-in for distant views, which a mesh's last level of
#: detail may switch to: a flat card or silhouette (`M_LastLod`, `M_Billboard`,
#: `M_Vista`, `M_ProjectionLod`). A power pylon's lattice of 32,080 triangles
#: ends in a 164-triangle `M_Vista` silhouette, which drawn up close is a
#: solid dark spike 64 m tall.
PROXY_MATERIAL = re.compile(r"last_?lod|billboard|vista|projection|project_?lod|(^|_)lod(_?\d+)?$", re.I)


#: What a destructible mesh's parts are named with: a mesh is destructible
#: when the level has a destruction asset of its own name
#: (`.../br_x.destruction` beside `.../br_x_mesh`), the breakable buildings,
#: walls and props a match can knock down. Its parts carry
#: `{"destructible": true}` as glTF extras.
DESTRUCTIBLE = " (destructible)"
DESTRUCTION_SUFFIX = ".destruction"


def destructible(level, mesh: str) -> bool:
    """Whether the level has a destruction asset named after the mesh."""
    stem = mesh[: -len("_mesh")] if mesh.endswith("_mesh") else mesh
    return stem + DESTRUCTION_SUFFIX in level.res or stem + DESTRUCTION_SUFFIX in level.ebx


#: Placeholder blockout materials: a few large untextured triangles some
#: buildings keep beside their real surfaces, which stand out of the level as
#: white fins.
BLOCKOUT = re.compile(r"whitebox|blockout", re.I)


def with_variations(rows: np.ndarray, hashes: np.ndarray) -> np.ndarray:
    """
    Rows that carry each copy's object variation hash in their fourth column,
    which a LinearTransform does not use (0: the mesh as it is).
    """
    rows = rows.copy()
    rows[:, :, 3] = 0.0
    rows[:, 0, 3] = np.asarray(hashes, dtype=np.uint32).view(np.float32)
    return rows


def variation_hashes(rows: np.ndarray) -> np.ndarray:
    """The object variation hash each copy carries (see `with_variations`)."""
    return np.ascontiguousarray(rows[:, 0, 3]).view(np.uint32)


def variant_keys(key: bytes, hashes: np.ndarray, links) -> list[bytes]:
    """
    The shader block key each copy of a section draws with: its variation's
    (see `MaterialLinks.variant`), or its own where the variation leaves the
    section as it is.
    """
    if links is None:
        return [key] * len(hashes)
    out = []
    cache: dict[int, bytes] = {}
    for h in hashes.tolist():
        if h not in cache:
            cache[h] = links.variant(key, h) or key
        out.append(cache[h])
    return out


def _billboard(lod) -> bool:
    """Whether a level of detail is nothing but the pictures a tree or bush is drawn as from afar (`M_Billboard`)."""
    drawn = [s.material for i, s in enumerate(lod.sections) if i in lod.drawn]
    return bool(drawn) and all(re.search(r"billboard", m, re.I) for m in drawn)


def _proxy(lod, finest) -> bool:
    """Whether a level of detail is a distant-view stand-in rather than the mesh."""
    own = {s.material.lower() for i, s in enumerate(finest.sections) if i in finest.drawn}
    return any(
        PROXY_MATERIAL.search(s.material) and s.material.lower() not in own
        for i, s in enumerate(lod.sections)
        if i in lod.drawn
    )


def category(mesh: str, materials: list[str]) -> str:
    lowered = [m.lower() for m in materials]
    # Backdrop terrain is named one of three ways: `M_TerrainBackdrop`, a
    # backdrop-prefixed terrain material such as `M_BD_<site>_Terrain..._Near`,
    # or a plain terrain material (`M_<region>_Terrain<site>_04_Far`) on a
    # backdrop mesh, `bd_..._terrain<site>_04_far_mesh`.
    tail = mesh.rsplit("/", 1)[-1].lower()
    if any("terrainbackdrop" in m or ("bd_" in m and "terrain" in m) for m in lowered) or (
        tail.startswith("bd_") and "terrain" in tail and any("terrain" in m for m in lowered)
    ):
        return BACKDROP_PART
    if any("terrain" in m.lower() for m in materials):
        return BLEND_PART
    path = "/" + mesh
    for part, pattern in CATEGORIES:
        if pattern.search(path):
            return part
    return "structure:props"


def place(positions: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """Every copy of a mesh in world space: (copies x vertices, 3)."""
    rotation = rows[:, :3, :3].astype(np.float64)
    translation = rows[:, 3, :3].astype(np.float64)
    world = np.einsum("vi,cij->cvj", positions.astype(np.float64), rotation) + translation[:, None, :]
    return world.reshape(-1, 3)


@dataclass
class Piece:
    """One export part: its points, triangles, and texture coordinates if textured."""

    points: list[np.ndarray] = field(default_factory=list)
    faces: list[np.ndarray] = field(default_factory=list)
    uvs: list[np.ndarray] = field(default_factory=list)
    texture: str | None = None
    count: int = 0
    #: A tinted part's (`TINTED`) vertex tints, linear RGB; empty for any other.
    colours: list[np.ndarray] = field(default_factory=list)
    tinted: bool = False

    def add(self, points: np.ndarray, faces: np.ndarray, uvs: np.ndarray | None = None, colours=None) -> None:
        # u32, as the file stores them: int64 indices doubled a big city's memory (mp_granite past 8 GB).
        self.faces.append((faces + self.count).astype(np.uint32))
        self.points.append(points.astype(np.float32))
        if self.texture is not None:
            self.uvs.append(uvs.astype(np.float32))
        if self.tinted:
            tint = np.ones((len(points), 3), np.float32) if colours is None else np.asarray(colours, np.float32)
            self.colours.append(np.broadcast_to(tint, (len(points), 3)).astype(np.float32))
        self.count += len(points)

    def keep_within(self, rect: tuple[float, float, float, float]) -> int:
        """Leave out the triangles not inside `rect` (`within`) and the points they alone used; how many triangles
        were left out."""
        if not self.faces:
            return 0
        points = np.concatenate(self.points)
        faces = np.concatenate(self.faces)
        inside = within(points, faces, rect)
        if inside.all():
            return 0
        faces = faces[inside]
        used, local = np.unique(faces, return_inverse=True)
        self.points = [points[used]]
        self.faces = [local.reshape(-1, 3)] if len(faces) else []
        if self.texture is not None:
            self.uvs = [np.concatenate(self.uvs)[used]]
        if self.tinted:
            self.colours = [np.concatenate(self.colours)[used]]
        self.count = len(used)
        return int((~inside).sum())


@dataclass
class MeshKind:
    """A mesh kept as itself: what each of its levels of detail draws, in its own space, and its copies."""

    mesh: str
    #: The part it would be melted into (`category`).
    kind: str
    #: Finest first: the parts one copy at the origin gives (`_draw`).
    levels: list[dict[str, Piece]]
    #: (n, 4, 4) rows as stored.
    rows: np.ndarray
    #: How far each level but the last is drawn, for a copy of size 1; None where the game's is not known.
    distances: list[float] | None = None
    destructible: bool = False

    def triangles(self, level: int = 0) -> int:
        return sum(len(f) for piece in self.levels[level].values() for f in piece.faces)


@dataclass
class LevelModel:
    parts: dict[str, Piece] = field(default_factory=dict)
    #: Meshes written once per level of detail with their copies as placements, not melted into `parts`.
    kinds: list[MeshKind] = field(default_factory=list)
    placements: Placements = field(default_factory=Placements)
    budget: int = 0
    coarser: int = 0
    #: Copies left out because even at their coarsest the budget would not
    #: hold them, of how many there were.
    dropped: int = 0
    skipped: dict[str, str] = field(default_factory=dict)
    #: Texture name -> decoded image (None when it could not be decoded).
    images: dict[str, np.ndarray | None] = field(default_factory=dict)
    #: Drawn sections given a colour map, of all drawn sections placed; a section drawn in two object variations counts twice.
    textured: tuple[int, int] = (0, 0)
    #: What the ground is, for the summary.
    ground: str = ""
    #: Triangles drawn in their texture's average colour: see `UNTILE_PIECES`.
    flattened: int = 0
    #: What the navigation mesh part holds, for the summary.
    navmesh: str = ""
    #: Triangles of placeholder blockout sections left out: see `BLOCKOUT`.
    blockout: int = 0
    #: Drawn copies of sections given their object variation's own shader block.
    varied: int = 0
    #: Triangles of destructible meshes: see `DESTRUCTIBLE`.
    destructible: int = 0
    #: Drawn sections given their object's overlay through its second texture
    #: coordinates rather than their colour map.
    overlaid: int = 0
    #: Section copies whose cut-out sheet is laid on by a later texture
    #: coordinate set (see `_sheet_uvs`).
    sheets: int = 0
    #: The heightfield's flat colour when no colour map covers it.
    ground_colour: tuple[float, float, float] | None = None
    #: The heightfield's square (x0, z0, x1, z1), when there is one.
    square: tuple[float, float, float, float] | None = None
    #: Triangles left out beyond reach of the play area (`REACH`), and upright backdrop skirts (`card_faces`).
    beyond: int = 0
    skirts: int = 0
    #: Section copies drawn in their block's tint through their vertices, and
    #: maps brightened for tints above 1 (see the module's notes).
    tinted: int = 0
    brightened: int = 0
    #: Triangles of palette buildings drawn through their facade and roof arrays (`_facade_drawings`, or
    #: `palette_building` for a block without the shader's parameters).
    facades: int = 0
    #: A palette building's baked image -> the means (linear RGB) its vertex
    #: tints are worked out from (`_facade_drawings`): weathered and clean.
    facade_means: dict[str, tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)
    #: Estimated bytes of the placed meshes before and after `fit_bytes`, and
    #: the meshes it made coarser; None when the levels for the budget fit.
    byte_fit: tuple[int, int, int] | None = None
    #: 2D array textures read (`_array`): name -> slices, None when unreadable.
    arrays: dict[str, list[np.ndarray] | None] = field(default_factory=dict)

    def triangles(self) -> int:
        return sum(len(f) for piece in self.parts.values() for f in piece.faces)

    def pieces(self) -> list[tuple[str, Piece]]:
        """Every drawn piece with its part's name: the melted parts and the kinds' levels."""
        return list(self.parts.items()) + [p for k in self.kinds for level in k.levels for p in level.items()]


#: Swatches a palette side has: 16 x 16 cells of 16 texels in the 256 x 256
#: palettes of the levels checked.
PALETTE_CELLS = 16


def _sheet_uvs(section) -> np.ndarray | None:
    """
    The texture coordinates a cut-out sheet is laid over its section with,
    where they are not the first set.

    A warehouse's painted number is a section of the wall whose first set
    tiles the wall's plaster across the panel - u -0.2 to 1.7 - while the
    number sheet, a single "01" in its alpha over solid paint, is laid over
    the panel exactly once by the fourth set (u -1 to 0, v 1 to 2). Drawn
    through the first, the panel shows the number almost twice. So where the
    first set leaves one copy of the image and the fourth (else the third)
    lies within one copy, spanning a real part of it, that set is used,
    moved by whole copies into 0..1. The second set is an object's unwrap
    for its overlay (see the overlay rule) and is not taken here.
    """
    if section.uvs is None or not len(section.uvs):
        return None
    lo, hi = section.uvs.min(axis=0), section.uvs.max(axis=0)
    if (np.floor(lo + 0.01) == np.floor(hi - 0.01)).all():
        return None
    for uvs in (section.uvs4, section.uvs3):
        if uvs is None or not len(uvs):
            continue
        # Stored as halves, a corner meant to sit on a whole number lands a
        # few thousandths past it in the coarser levels of detail.
        lo, hi = uvs.min(axis=0), uvs.max(axis=0)
        cell = np.floor(lo + 0.01)
        if (cell == np.floor(hi - 0.01)).all() and ((hi - lo) > 0.05).all():
            return np.clip(uvs - cell, 0.0, 1.0).astype(np.float32)
    return None


#: How far a sheet is drawn in front of the surface it is painted on, in
#: metres: enough that the two do not fight over which is nearer at a
#: distance, too little to see.
SHEET_LIFT = 0.01


def _lifted(points: np.ndarray, faces: np.ndarray, distance: float) -> np.ndarray:
    """Points moved `distance` along the normals of the triangles they make, outwards by their winding."""
    p = points.astype(np.float64)
    face = np.cross(p[faces[:, 1]] - p[faces[:, 0]], p[faces[:, 2]] - p[faces[:, 0]])
    normal = np.zeros_like(p)
    for corner in range(3):
        np.add.at(normal, faces[:, corner], face)
    length = np.linalg.norm(normal, axis=1, keepdims=True)
    return p + np.where(length > 0, normal / np.maximum(length, 1e-12), 0.0) * distance


def _unwrapped(uvs: np.ndarray) -> bool:
    """Texture coordinates that lie within one copy of the image: an unwrap, not a tiling."""
    return bool(len(uvs)) and float(uvs.min()) >= -0.05 and float(uvs.max()) <= 1.05


def _palette_uvs(palette: np.ndarray) -> np.ndarray:
    """Texture coordinates at the centre of the swatch each vertex names (x, y out of 255)."""
    cell = np.floor(palette[:, :2].astype(np.float32) / 256 * PALETTE_CELLS)
    return ((cell + 0.5) / PALETTE_CELLS).astype(np.float32)


#: A colour map whose channels' means differ by less than this share of the
#: brightest is grey: the shader paints it with the material's tint.
GREY_MAP = 0.06

#: Part name suffixes: a tint in the vertices (`COLOR_0`) multiplies the
#: part's texture; "bright", a brightened copy of it (see the module's notes).
TINTED = " (tinted)"
TINTED_BRIGHT = " (tinted bright)"


def _tint(model, texture: str, tint) -> tuple[float, float, float] | None:
    """
    The tint a section's texture is drawn in: its block's tint on a grey
    map, in linear light; None on a map with colour of its own, or with no
    tint.
    """
    if tint is None:
        return None
    image = model.images[texture]
    means = image[..., :3].reshape(-1, 3).mean(0)
    if means.max() - means.min() > GREY_MAP * max(means.max(), 1.0):
        return None
    return tuple(float(v) for v in tint)


def _scaled(image: np.ndarray, scale: float) -> np.ndarray:
    """An 8-bit sRGB image times `scale` in linear light, its alpha kept."""
    linear = (image[..., :3].astype(np.float32) / 255.0) ** 2.2 * scale
    rgb = (np.clip(linear, 0.0, 1.0) ** (1 / 2.2) * 255.0 + 0.5).astype(np.uint8)
    return np.concatenate([rgb, image[..., 3:]], axis=-1) if image.shape[-1] == 4 else rgb


def brighten_tints(model) -> int:
    """
    Give the `... (tinted bright)` parts their brightened map: one copy of
    each map, brightened by the largest tint channel its parts carry, and
    their vertex tints divided by it so every one is within 0..1. The copies
    made.
    """
    largest: dict[str, float] = {}
    pieces = model.pieces()
    for name, piece in pieces:
        if TINTED_BRIGHT in name and piece.colours:
            top = float(max(c.max() for c in piece.colours))
            largest[piece.texture] = max(largest.get(piece.texture, 1.0), top)
    made = 0
    for name, piece in pieces:
        if TINTED_BRIGHT not in name or piece.texture not in largest:
            continue
        scale = largest[piece.texture]
        bright = f"{piece.texture} brightened {scale:.3f}"
        if bright not in model.images:
            model.images[bright] = _scaled(model.images[piece.texture], scale)
            made += 1
        piece.texture = bright
        piece.colours = [np.clip(c / scale, 0.0, 1.0).astype(np.float32) for c in piece.colours]
    return made


#: A palette building's facade texel says which of six surfaces it is - its
#: alpha in steps of a fifth (the block's float 5.0) - and that surface's
#: colour is the palette's swatch at a tenth of its height a step: rows 0,
#: 0.1, ... 0.5, which the palettes' bands of colour are laid out round
#: (plaster, trim, glass, frames ...). The last falls on the half's edge and
#: is kept in the upper half.
FACADE_STEPS = 5
FACADE_ROW_STEP = 0.1
#: A vertex's fourth palette byte has this bit on a roof: it is drawn from
#: the roof array, not the facade array.
ROOF_FLAG = 8
#: A roof's swatch - in the levels checked always the lower half's ramp from
#: black to white in sixteen even linear steps, picked at random per roof - is
#: taken as a variation of the roof's brightness, between this and 1: as a
#: colour it drew one roof in sixteen black.
ROOF_FLOOR = 0.7
#: How far a facade's detail (its third channel over its median) may darken or
#: lighten the swatch.
DETAIL_RANGE = (0.35, 1.6)


def _linear(srgb: np.ndarray) -> np.ndarray:
    return (np.asarray(srgb, np.float32) / 255.0) ** 2.2


def _srgb(linear: np.ndarray) -> np.ndarray:
    return (np.clip(linear, 0.0, 1.0) ** (1 / 2.2) * 255.0 + 0.5).astype(np.uint8)


#: A facade array is read as surfaces only where this share of its texels'
#: alpha lies within `SURFACE_SLACK` of a fifth: another layout is left to the
#: palette alone.
SURFACE_SHARE = 0.85
SURFACE_SLACK = 12


def surfaces_in_fifths(slices: list[np.ndarray]) -> bool:
    """Whether facade slices carry their surface in alpha, in steps of a fifth (`FACADE_STEPS`)."""
    alpha = np.concatenate([s[..., 3].ravel() for s in slices]).astype(np.int32)
    step = 255 // FACADE_STEPS
    return bool(len(alpha)) and float((np.abs(alpha - np.rint(alpha / step) * step) <= SURFACE_SLACK).mean()) >= SURFACE_SHARE


def used_slices(slices: list[np.ndarray]) -> list[int]:
    """The slices of a facade array that hold a facade: a blank one is one surface throughout."""
    return [k for k, s in enumerate(slices) if np.ptp(s[..., 3]) > 32] or list(range(len(slices)))


def facade_image(facade: np.ndarray, palette: np.ndarray, column: int) -> np.ndarray:
    """
    A facade slice (RGBA: a normal in red and green, detail in blue, the
    surface in alpha) painted in a palette column's colours: each texel the
    swatch its surface names, darkened or lightened by its detail, in linear
    light. 8-bit sRGB.
    """
    height, width = palette.shape[:2]
    rows = np.minimum((np.arange(FACADE_STEPS + 1) * FACADE_ROW_STEP * height).astype(int), height // 2 - 1)
    x = min(width - 1, int((column + 0.5) * width / PALETTE_CELLS))
    swatches = _linear(palette[rows, x, :3])
    surface = np.clip(np.rint(facade[..., 3].astype(np.float32) / 255.0 * FACADE_STEPS), 0, FACADE_STEPS).astype(int)
    detail = facade[..., 2].astype(np.float32)
    detail = np.clip(detail / max(float(np.median(detail)), 1.0), *DETAIL_RANGE)
    return _srgb(swatches[surface] * detail[..., None])


def roof_image(roof: np.ndarray) -> np.ndarray:
    """A roof slice's colour: its detail channel (blue) as grey, a linear value. 8-bit sRGB."""
    grey = roof[..., 2].astype(np.float32) / 255.0
    return np.repeat(_srgb(grey)[..., None], 3, axis=-1)


def roof_tints(palette: np.ndarray, bytes4: np.ndarray) -> np.ndarray:
    """Per vertex, its roof's brightness (`ROOF_FLOOR` to 1, linear) from the swatch it names."""
    height, width = palette.shape[:2]
    cells = np.floor(bytes4[:, :2].astype(np.float32) / 256 * PALETTE_CELLS)
    x = np.minimum(((cells[:, 0] + 0.5) * width / PALETTE_CELLS).astype(int), width - 1)
    y = np.minimum(((cells[:, 1] + 0.5) * height / PALETTE_CELLS).astype(int), height - 1)
    swatch = _linear(palette[y, x, :3])
    return (ROOF_FLOOR + (1.0 - ROOF_FLOOR) * swatch).astype(np.float32)


def palette_building(bytes4: np.ndarray, faces: np.ndarray, facade_slices: int, roof_slices: int):
    """
    How a palette building's triangles are drawn: a list of (what, index,
    triangle mask), `what` "facade" with a palette column, or "roof" with a
    roof slice.

    The backdrop buildings of a city level are a few meshes of whole blocks,
    drawn through a 16 x 16 palette and two texture arrays, facades and
    roofs, that the section's block names. Each vertex carries four bytes,
    the same on every corner of a triangle in the first, second and fourth:

    - a wall (fourth byte 0): the first is its building's palette column out
      of 256, and the facade slice in turn - its quarter, with four facades
      in the array (the block's int 4), so each slice has four columns of
      colour; the second is 0;
    - a roof (fourth byte 8): the first and second name a swatch (see
      `ROOF_FLOOR`), the first its slice out of the roof array's two (the
      block's int 2), by the same rule;
    - the third runs 0 to 255 across each face, bottom to top on a wall:
      a gradient, not read.

    The texture coordinates tile the slice over the wall, a floor of windows
    a step. In the game a facade texel's surface picks the swatch's row
    (`facade_image`); the palette alone, drawn at each vertex's swatch, was
    one flat colour a face - the plain boxes - and a roof's black swatch a
    black square.
    """
    first = bytes4[faces[:, 0]].astype(np.int64)
    roof = (first[:, 3] & ROOF_FLAG) != 0
    groups = []
    columns = first[:, 0] * PALETTE_CELLS // 256
    for column in np.unique(columns[~roof]):
        groups.append(("facade", int(column), ~roof & (columns == column)))
    if roof.any():
        slices = np.minimum(first[:, 0] * max(1, roof_slices) // 256, max(1, roof_slices) - 1)
        for k in np.unique(slices[roof]):
            groups.append(("roof", int(k), roof & (slices == k)))
    return groups


def facade_slice(column: int, slices: list[int]) -> int:
    """The facade slice a palette column draws: the columns shared evenly among the slices in use."""
    return slices[min(len(slices) - 1, column * len(slices) // PALETTE_CELLS)]


def _tint_suffix(colours) -> str:
    """A part's name suffix for its vertex tints: none, `TINTED`, or `TINTED_BRIGHT` with a channel above 1."""
    if colours is None:
        return ""
    return TINTED_BRIGHT if float(np.max(colours)) > 1.0 + 1e-6 else TINTED


def _palette_drawings(level, links, model, key: bytes, section, textures: int) -> list:
    """
    A palette building's section drawn through its facade and roof arrays
    (`palette_building`): a drawing - (texture, coordinates, triangles, vertex
    tints) - for each palette column its walls use and each roof slice; empty
    where the block names no facade array or a texture cannot be read.
    """
    arrays = links.palette_arrays(key)
    palette = links.palette(key)
    if arrays is None or palette is None or section.uvs is None:
        return []
    if palette not in model.images:
        try:
            model.images[palette] = _colour_map(level, links, palette, textures)
        except UnsupportedFrostbite:
            model.images[palette] = None
    colours = model.images[palette]
    facade, roof = arrays
    slices = _array(level, links, model, facade, textures)
    roofs = _array(level, links, model, roof, textures) if roof is not None else None
    if colours is None or not slices:
        return []
    used = used_slices(slices)
    flags = set(np.unique(section.palette[:, 3]).tolist())
    if not flags <= {0, ROOF_FLAG} or not surfaces_in_fifths([slices[k] for k in used]):
        return []
    out = []
    for what, index, chosen in palette_building(section.palette, section.faces, len(used), len(roofs or ())):
        if what == "facade":
            name = f"{facade} column {index:02d}"
            if name not in model.images:
                model.images[name] = facade_image(slices[facade_slice(index, used)], colours, index)
            out.append((name, section.uvs, chosen, None))
        elif roofs:
            name = f"{roof} slice {index}"
            if name not in model.images:
                model.images[name] = roof_image(roofs[index])
            out.append((name, section.uvs, chosen, roof_tints(colours, section.palette)))
        else:
            out.append((palette, _palette_uvs(section.palette), chosen, None))
    return out


#: Vertex tints this close to 1 are left out: the part is drawn untinted.
NEUTRAL_TINT = 0.004


def _facade_drawings(level, links, model, key: bytes, section, textures: int) -> list:
    """
    A palette building's section coloured as the game's shader colours it
    (`frostbitefacade`): a drawing - (texture, coordinates, triangles, vertex
    tints) - for each facade slice and palette lookup its walls use and each
    roof slice and swatch; the image of each baked once a level. Empty where
    the section's block lacks the shader's parameters or a texture cannot be
    read.
    """
    from .frostbitefacade import facade_groups, roof_colour, roof_tints, sample, wall_colour, wall_tints

    block = links.facades.get(key)
    if block is None or section.uvs is None or section.palette is None:
        return []
    palette = block.palette
    if palette not in model.images:
        try:
            model.images[palette] = _colour_map(level, links, palette, textures)
        except UnsupportedFrostbite:
            model.images[palette] = None
    colours = model.images[palette]
    slices = _array(level, links, model, block.facade, textures)
    roofs = _array(level, links, model, block.roof, textures) if block.roof is not None else None
    if colours is None or not slices:
        return []
    linear = _linear(colours[..., :3])
    uvs = section.uvs * np.asarray(block.tiling, np.float32)
    z = section.palette[:, 2].astype(np.float32) / 255.0
    out = []
    groups = facade_groups(block, section.palette, section.bands, section.faces, len(slices), len(roofs or ()))
    for what, chosen in groups:
        if what[0] == "wall":
            _, index, lookup, band, fourth = what
            name = f"{block.facade} slice {index} at {lookup:.4f} band {band:.2f} dirt {block.wall_dirt:.2f}"
            name += f" fourth {fourth:.3f}" if fourth >= 0 else ""
            if name not in model.images:
                clean, dirty = wall_colour(slices[index], linear, lookup, band, block.wall_dirt,
                                           None if fourth < 0 else fourth)
                model.images[name] = _srgb(clean)
                model.facade_means[name] = (dirty.reshape(-1, 3).mean(0), clean.reshape(-1, 3).mean(0))
            dirty, clean = model.facade_means[name]
            tints = wall_tints(block, z, dirty / np.maximum(clean, 1e-6))
        elif roofs:
            _, index, u, band = what
            swatch = sample(linear, np.array([u]), np.array([band + 0.03]))[0]
            name = (f"{block.roof} slice {index} swatch {swatch[0]:.3f} {swatch[1]:.3f} {swatch[2]:.3f}"
                    f" dirt {block.roof_dirt:.2f}")
            if name not in model.images:
                worn, plain = roof_colour(roofs[index], swatch, block.roof_dirt)
                model.images[name] = _srgb(worn)
                model.facade_means[name] = (worn.reshape(-1, 3).mean(0), plain.reshape(-1, 3).mean(0))
            worn, plain = model.facade_means[name]
            tints = roof_tints(z, worn, plain)
        else:
            out.append((palette, _palette_uvs(section.palette), chosen, None))
            continue
        used = np.unique(section.faces[chosen])
        if np.abs(tints[used] - 1.0).max(initial=0.0) <= NEUTRAL_TINT:
            tints = None
        out.append((name, uvs, chosen, tints))
    return out


def _array(level, links, model, name: str, largest: int) -> list[np.ndarray] | None:
    """A 2D array texture's slices (`decode_texture_array`), read once a level; None where unreadable."""
    from .frostbitematerial import decode_texture_array

    if name not in model.arrays:
        try:
            info = links.headers[name]
            if info.chunk not in level.chunks:
                raise UnsupportedFrostbite(f"{name}: its chunk is not in this level")
            model.arrays[name] = decode_texture_array(info, level.chunk(info.chunk), largest)
        except UnsupportedFrostbite:
            model.arrays[name] = None
    return model.arrays[name]


def _short(texture: str) -> str:
    return texture.rsplit("/", 1)[-1]


def _draw(level, links, model, mesh: str, lod, sections, rows: np.ndarray, kind: str, breakable: bool, textures: int,
          by_mesh: bool, parts: dict[str, Piece], backdrop_uv: list) -> tuple[int, int]:
    """
    One level of detail of a mesh, drawn at every copy of `rows` into `parts`: each section in the colour map, tint,
    facade or overlay its shader block gives it. The sections (once a look) given a colour map, and all of them.
    """
    textured = drawn = 0
    mirrored = np.linalg.det(rows[:, :3, :3].astype(np.float64)) < 0
    variations = variation_hashes(rows)
    for section in sections:
        if BLOCKOUT.search(section.material):
            model.blockout += len(section.faces) * len(rows)
            continue
        keys = variant_keys(lod.sections[section.index].key, variations, links)
        for key in dict.fromkeys(keys):
            # Counted per look, as `textured` is: a section in two variations is two.
            drawn += 1
            chosen_rows = np.array([k == key for k in keys])
            group, flipped = rows[chosen_rows], mirrored[chosen_rows]
            if key != lod.sections[section.index].key:
                model.varied += len(group)
            texture = None
            if textures and links is not None and section.uvs is not None:
                texture = links.variant_colour_map(mesh, section.material, key, lod.sections[section.index].key)
            if texture is not None and texture not in model.images:
                # A backdrop's map is one picture of kilometres of land: it is read larger.
                largest = max(textures, BACKDROP_SIDE) if kind == BACKDROP_PART else textures
                try:
                    model.images[texture] = _colour_map(level, links, texture, largest)
                except UnsupportedFrostbite:
                    model.images[texture] = None
            if texture is not None and model.images[texture] is None:
                texture = None
            uvs_of = section.uvs
            image = model.images.get(texture) if texture is not None else None
            sheet = None
            if image is not None and CUTOUT_NAME.search(texture.rsplit("/", 1)[-1]):
                sheet = _sheet_uvs(section)
                if sheet is not None:
                    uvs_of = sheet
                    model.sheets += len(group)
                    if image.ndim != 3 or image.shape[2] != 4:
                        # Opaque - a billboard's print: it covers its
                        # panel and needs nothing under it.
                        sheet = None
            overlay = links.overlay(key) if textures and links is not None else None
            if overlay is not None and section.uvs2 is not None and _unwrapped(section.uvs2):
                # An object's overlay (its painted bands, rust and panels) is
                # an unwrap of the whole object in the second coordinate set,
                # where the colour map tiles a trim sheet through the first;
                # the overlay is what the object looks like from afar.
                if overlay not in model.images:
                    try:
                        model.images[overlay] = _colour_map(level, links, overlay, textures)
                    except UnsupportedFrostbite:
                        model.images[overlay] = None
                if model.images[overlay] is not None:
                    texture, uvs_of = overlay, section.uvs2
                    model.overlaid += 1
            tint = _tint(model, texture, links.tints.get(key)) if texture is not None and links is not None else None
            # (texture, its coordinates, which triangles - None for all -, vertex tints or a tint, or None)
            drawings = [(texture, uvs_of, None, tint)]
            if texture is None and textures and links is not None and section.palette is not None:
                painted = _facade_drawings(level, links, model, key, section, textures)
                painted = painted or _palette_drawings(level, links, model, key, section, textures)
                if painted:
                    drawings = painted
                    texture = painted[0][0]
                    model.facades += len(section.faces) * len(group)
                else:
                    # A backdrop that looks its colours up in a palette and
                    # names no facade array: each vertex says which swatch,
                    # so the palette is drawn through those, each at its
                    # swatch's centre.
                    palette = links.palette(key)
                    if palette is not None and palette not in model.images:
                        try:
                            model.images[palette] = _colour_map(level, links, palette, textures)
                        except UnsupportedFrostbite:
                            model.images[palette] = None
                    if palette is not None and model.images[palette] is not None:
                        texture = palette
                        drawings = [(palette, _palette_uvs(section.palette), None, None)]
            textured += texture is not None
            world = place(section.positions, group)
            copies = len(group)
            every = section.faces[None, :, :] + (np.arange(copies) * len(section.positions))[:, None, None]
            # A mirrored copy turns its triangles inside out; winding them the
            # other way round keeps the computed normals pointing outwards.
            every[flipped] = every[flipped][:, :, ::-1]
            if breakable:
                model.destructible += len(section.faces) * len(group)
            for texture, uvs_of, subset, tint in drawings:
                points = world
                uvs = np.tile(uvs_of, (copies, 1)) if texture is not None else None
                colours = None
                if tint is not None:
                    colours = np.tile(tint, (copies, 1)) if np.ndim(tint) == 2 else np.tile(tint, (len(world), 1))
                    model.tinted += copies
                tri = every.reshape(-1, 3)
                if subset is not None:
                    # Some of the section's triangles: their points alone.
                    used, local = np.unique(every[:, subset].reshape(-1, 3), return_inverse=True)
                    tri, points = local.reshape(-1, 3), world[used]
                    uvs = uvs[used] if uvs is not None else None
                    colours = colours[used] if colours is not None else None
                if kind == BACKDROP_PART:
                    skirts = card_faces(points, tri)
                    model.skirts += int(skirts.sum())
                    tri = tri[~skirts]
                part = kind if texture is None else f"{kind} {_short(texture)}" + _tint_suffix(colours)
                if breakable:
                    part += DESTRUCTIBLE
                if by_mesh:
                    part = f"{part} | {mesh} | {section.material}"
                if sheet is not None:
                    # The surface the sheet is painted on, under it: the block's
                    # colour map other than the sheet, through the first set.
                    # Without it the sheet's empty texels show whatever is
                    # behind the panel - the inside of the wall.
                    base = links.colour_map(mesh, section.material, key, skip=CUTOUT_NAME)
                    if base is not None and base not in model.images:
                        try:
                            model.images[base] = _colour_map(level, links, base, textures)
                        except UnsupportedFrostbite:
                            model.images[base] = None
                    if base is not None and model.images[base] is not None:
                        under_tint = _tint(model, base, links.tints.get(key))
                        under_colours = None if under_tint is None else np.tile(under_tint, (len(points), 1))
                        under = f"{kind} {_short(base)}" + _tint_suffix(under_colours)
                        under += DESTRUCTIBLE if breakable else ""
                        if by_mesh:
                            under = f"{under} | {mesh} | {section.material}"
                        parts.setdefault(
                            under, Piece(texture=base, tinted=under_colours is not None)
                        ).add(points, tri, np.tile(section.uvs, (copies, 1)), under_colours)
                        points = _lifted(points, tri, SHEET_LIFT)
                piece = parts.setdefault(part, Piece(texture=texture, tinted=colours is not None))
                piece.add(points, tri, uvs, colours)
            if kind == BACKDROP_PART and links is not None and section.uvs is not None:
                # The backdrop's colour map colours the heightfield, textured
                # export or not.
                colour = links.colour_map(mesh, section.material, key)
                if colour is not None:
                    backdrop_uv.append((world, np.tile(section.uvs, (copies, 1)), colour))
    return textured, drawn


def build_level(
    root: str | Path,
    name: str,
    *,
    budget: int | None = None,
    skip: tuple[str, ...] = (),
    textures: int = 0,
    ground_spacing: float = 4.0,
    ground_texture: float = 0.0,
    navmesh: bool = False,
    by_mesh: bool = False,
    report=print,
    max_bytes: int | None = None,
    kinds: bool = False,
) -> LevelModel:
    """
    Read a level and place its meshes, at levels of detail that fit `budget`,
    and that keep the file within `max_bytes` (default `GLB_TARGET`; see
    `fit_bytes`).

    `textures` is the largest texture side to write, in pixels; 0 writes flat
    colours. The terrain heightfield is drawn no finer than `ground_spacing`
    metres; 0 leaves it out. `ground_texture`, in metres a pixel, bakes the
    terrain decals into the heightfield's colour where they are; 0 does not.

    With `kinds`, a mesh placed often, or one with coarser levels of its own,
    is kept as itself in every level (`LevelModel.kinds`): it costs its
    triangles once, however many copies stand there.
    """
    from heat3d_gamefiles.detail import DEFAULT_BUDGET, auto_budget, choose_levels

    table = find_level(root, name)
    toc = table.toc
    level = LevelCatalogue(toc, table.supplements)
    prefix = ebx_prefix(toc)
    report(f"{toc.stem}: {level.bundle_count} bundles, {len(level.ebx):,} partitions, {len(level.res):,} resources")
    names = partition_names(level)
    placements = find_placements(level, prefix, skip, report, names)
    objects = find_objects(level, prefix, names, skip)
    for mesh, blocks in objects.meshes.items():
        placements.meshes.setdefault(mesh, []).extend(blocks)
    placements.objects = sum(objects.partitions.values())
    placements.variations += objects.variations
    model = LevelModel(placements=placements)
    links = None
    if textures or ground_texture:
        from .frostbitematerial import link_materials

        links = link_materials(level)

    sets = {}
    costs = {}
    for mesh in placements.meshes:
        if EFFECTS.search(mesh):
            model.skipped[mesh] = "an effect, not a surface"
            continue
        if CINEMATIC.search(mesh):
            model.skipped[mesh] = "made for a cinematic"
            continue
        if LIGHTING.search(mesh):
            model.skipped[mesh] = "a lighting helper, not drawn"
            continue
        entry = level.res[mesh]
        try:
            meshset = read_meshset(level.read(entry.location), mesh)
        except UnsupportedFrostbite as exc:
            model.skipped[mesh] = str(exc)
            continue
        rows = np.concatenate(placements.meshes[mesh])
        # A copy scaled to nothing draws nothing.
        rows = rows[np.abs(np.linalg.det(rows[:, :3, :3].astype(np.float64))) > 1e-9]
        if not len(rows):
            model.skipped[mesh] = "every copy is scaled to nothing"
            continue
        placements.meshes[mesh] = [rows]
        lods = [lod for lod in meshset.lods if lod.chunk != bytes(16) and lod.chunk in level.chunks]
        lods = lods[:1] + [lod for lod in lods[1:] if not _proxy(lod, lods[0])]
        if not lods:
            model.skipped[mesh] = "no level of detail stored in a chunk"
            continue
        if CARD_NAME.search(mesh.rsplit("/", 1)[-1]):
            model.skipped[mesh] = "pictures on cards"
            continue
        terrain_like = category(mesh, [x.material for x in lods[0].sections]) in GROUND_PARTS
        if not terrain_like and np.linalg.norm(meshset.high - meshset.low) > LARGEST:
            model.skipped[mesh] = "a bounding box tens of kilometres long"
            continue
        sets[mesh] = (meshset, lods)
        copies = sum(len(r) for r in placements.meshes[mesh])
        costs[mesh] = (copies, [lod.triangles for lod in lods])

    terrain = {
        m for m, (s, lods) in sets.items()
        if category(m, [x.material for x in lods[0].sections]) in GROUND_PARTS
    }
    model.budget = budget if budget else max(DEFAULT_BUDGET, auto_budget(costs, pinned=terrain))
    room = GLB_TARGET if max_bytes is None else max_bytes
    own: dict[str, int] = {}
    if kinds and not by_mesh:
        own, taken = _own_levels(sets, costs, terrain, model.budget, room)
        room -= taken
        if len(own) == len(sets) and own:
            # A level has a melted mesh, whatever else stands in it: here the lightest of all.
            del own[min(own, key=lambda m: costs[m][0] * costs[m][1][0])]
    every_set, sets = sets, {m: s for m, s in sets.items() if m not in own}
    costs = {m: c for m, c in costs.items() if m not in own}
    if own and not budget:
        model.budget = max(DEFAULT_BUDGET, auto_budget(costs, pinned=terrain))
    chosen = choose_levels(costs, model.budget, pinned=terrain)
    chosen = fit_bytes(sets, costs, chosen, terrain, model, room)
    model.coarser = sum(1 for m, level_ in [*chosen.items(), *own.items()] if level_ > 0)
    keep = _fit(sets, placements, chosen, terrain, model)

    textured = drawn = 0
    backdrop_uv: list[tuple[np.ndarray, np.ndarray, str]] = []
    for mesh, (meshset, lods) in sets.items():
        lod = lods[chosen[mesh]]
        try:
            sections = decode_sections(lod, level.chunk(lod.chunk), mesh)
        except UnsupportedFrostbite as exc:
            model.skipped[mesh] = str(exc)
            continue
        rows = np.concatenate(placements.meshes[mesh])[keep[mesh]]
        if not len(rows) or not sections:
            continue
        kind = category(mesh, [s.material for s in lod.sections])
        if kind not in GROUND_PARTS and _mesh_card(sections, rows):
            model.skipped[mesh] = "pictures on cards"
            continue
        breakable = destructible(level, mesh)
        done, every = _draw(level, links, model, mesh, lod, sections, rows, kind, breakable, textures, by_mesh,
                            model.parts, backdrop_uv)
        textured += done
        drawn += every
    groups = lod_groups(level) if own else {}
    for mesh, first in own.items():
        done, every = _add_kind(level, links, model, mesh, every_set[mesh], first,
                                np.concatenate(placements.meshes[mesh]), textures, groups)
        textured += done
        drawn += every
    model.textured = (textured, drawn)
    model.brightened = brighten_tints(model)

    if ground_spacing:
        _add_ground(level, model, ground_spacing, backdrop_uv, links, ground_texture, report)
    # Far scenery and stray copies: kept within reach of the play area and the heightfield (`REACH`).
    origins = [np.concatenate(placements.meshes[m])[keep[m]][:, 3, :3] for m in sets if m not in terrain]
    origins += [k.rows[:, 3, :3] for k in model.kinds]
    origins = [o for o in origins if len(o)]
    area = play_rect(np.concatenate(origins)) if origins else None
    if model.square is not None:
        sq = model.square
        area = sq if area is None else (min(area[0], sq[0]), min(area[1], sq[1]), max(area[2], sq[2]),
                                        max(area[3], sq[3]))
    if area is not None:
        reach = reach_rect(area)
        for name in list(model.parts):
            model.beyond += model.parts[name].keep_within(reach)
            if not model.parts[name].faces:
                del model.parts[name]
        for one in model.kinds:
            x, z = one.rows[:, 3, 0], one.rows[:, 3, 2]
            inside = (x >= reach[0]) & (z >= reach[1]) & (x <= reach[2]) & (z <= reach[3])
            model.beyond += int((~inside).sum()) * one.triangles()
            one.rows = one.rows[inside]
        model.kinds = [k for k in model.kinds if len(k.rows)]
    if navmesh:
        from .frostbitenav import soldier_layer

        walkable = soldier_layer(level, prefix)
        if walkable is None:
            model.navmesh = "no navigation mesh could be read"
        else:
            piece = Piece()
            piece.add(walkable.positions, walkable.faces)
            model.parts[NAV_PART] = piece
            model.navmesh = (
                f"{len(walkable.faces):,} triangles of {walkable.name.rsplit('/', 1)[-1]} "
                f"(agent {walkable.agent[0]:.1f} m tall, {walkable.agent[2]:.1f} m wide); "
                f"{walkable.refused} of {walkable.tiles:,} tiles refused"
            )
    return model


def _own_levels(sets, costs, terrain, budget: int, room: int) -> tuple[dict[str, int], int]:
    """
    The meshes to keep as themselves, each with the finest of its levels to write, and the bytes they take: every
    mesh `worth_placing`, but terrain and water, their levels' triangles - once each - within `budget` and their bytes
    within three quarters of `room`, the costliest going without their finest first.
    """
    from heat3d_gamefiles.detail import choose_levels
    from heat3d_gamefiles.placedkinds import worth_placing

    triangles, sizes = {}, {}
    for mesh, (copies, each) in costs.items():
        lods = sets[mesh][1]
        if mesh in terrain or category(mesh, [x.material for x in lods[0].sections]).startswith("water"):
            continue
        if not each[0] or not worth_placing(copies, each):
            continue
        bytes_ = [VERTEX_BYTES * _lod_vertices(lod) + TRIANGLE_BYTES * lod.triangles for lod in lods]
        triangles[mesh] = (1, [sum(each[i:]) for i in range(len(each))])
        sizes[mesh] = (1, [sum(bytes_[i:]) for i in range(len(bytes_))])
    first = choose_levels(triangles, budget)
    first = choose_levels(sizes, room * 3 // 4, start=first)
    return first, sum(sizes[m][1][i] for m, i in first.items())


#: A MeshLodGroup, the one asset a mesh's own ebx refers to: how far each level of detail of the meshes of its kind
#: (`.../lodgroups/props_medium`) is drawn. Its type, and where its first instance holds the distance to the second,
#: third ... sixth level (a mesh has six at most). Read off the 20 groups the meshes of one level refer to: only in
#: this order do these numbers rise in every one of them, from 3, 8, 15, 20 and 25 m (tiny props) to 10, 30, 110, 180
#: and 200 m (trees). The field between them is the share of the screen below which nothing is drawn.
LODGROUP = bytes.fromhex("e4c441009d48259aa18579632f49565e")
LODGROUP_DISTANCES = (0x38, 0x48, 0x3C, 0x5C, 0x40)


def lod_groups(level) -> dict[bytes, list[float]]:
    """Each MeshLodGroup's distances in metres, by its partition's GUID."""
    out = {}
    for name, entry in level.ebx.items():
        if "lodgroup" not in name.lower():
            continue
        try:
            p = read_partition(level.read(entry.location), name)
        except UnsupportedFrostbite:
            continue
        if LODGROUP not in p.types or not p.instances or len(p.data) < p.instances[0] + max(LODGROUP_DISTANCES) + 4:
            continue
        run = [struct.unpack_from("<f", p.data, p.instances[0] + at)[0] for at in LODGROUP_DISTANCES]
        if run[0] > 0 and all(a < b < 1e6 for a, b in zip(run, run[1:])):
            out[p.guid] = run
    return out


def lod_distances(level, mesh: str, groups: dict[bytes, list[float]]) -> list[float] | None:
    """How far each level of detail of `mesh` but the last is drawn, or None where its group is not among `groups`."""
    entry = level.ebx.get(mesh)
    if entry is None:
        return None
    try:
        imports = read_partition(level.read(entry.location), mesh).imports
    except UnsupportedFrostbite:
        return None
    return next((groups[guid] for guid, _ in imports if guid in groups), None)


def _add_kind(level, links, model: LevelModel, mesh: str, found, first: int, rows: np.ndarray, textures: int, groups) -> tuple[int, int]:
    """
    A mesh as `MeshKind`s, one for each look its copies' object variations give it: every level of detail from `first`
    on, drawn once at the origin. The finest level's sections given a colour map, and all of them.
    """
    meshset, lods = found
    # The pictures a tree ends in are a stand-in (`_proxy`) no melted copy is drawn as, but right far away: the tree from
    # the front, the side and above, crossed in it and cut out by their alpha.
    ends = [e for e in meshset.lods if _billboard(e) and e.chunk in level.chunks and not any(e is lod for lod in lods)]
    decoded = []
    for lod in lods[first:] + ends:
        try:
            decoded.append((lod, decode_sections(lod, level.chunk(lod.chunk), mesh)))
        except UnsupportedFrostbite as exc:
            if not decoded:
                model.skipped[mesh] = str(exc)
                return 0, 0
            break
    if not decoded[0][1] or not len(rows):
        return 0, 0
    decoded = decoded[: next((i for i, (_, s) in enumerate(decoded) if not s), len(decoded))]
    kind = category(mesh, [s.material for s in decoded[0][0].sections])
    if _mesh_card(decoded[0][1], rows):
        model.skipped[mesh] = "pictures on cards"
        return 0, 0
    breakable = destructible(level, mesh)
    hashes = variation_hashes(rows)
    looks: dict[tuple, list[int]] = {}
    for h in np.unique(hashes).tolist():
        one = np.array([h], np.uint32)
        look = tuple(variant_keys(lod.sections[s.index].key, one, links)[0] for lod, sections in decoded for s in sections)
        looks.setdefault(look, []).append(h)
    distances = lod_distances(level, mesh, groups)
    if distances is not None:
        # A level is drawn as far as the game starts drawing the next one here.
        at = [next(i for i, one in enumerate(meshset.lods) if one is lod) for lod, _ in decoded[1:]]
        distances = [distances[i - 1] for i in at] if all(0 < i <= len(distances) for i in at) else None
    textured = drawn = 0
    for same in looks.values():
        copies = rows[np.isin(hashes, np.array(same, np.uint32))]
        origin = with_variations(np.eye(4, dtype=np.float32)[None], np.array(same[:1], np.uint32))
        levels = []
        for i, (lod, sections) in enumerate(decoded):
            parts: dict[str, Piece] = {}
            done, every = _draw(level, links, model, mesh, lod, sections, origin, kind, breakable, textures, False, parts, [])
            if not i:
                textured += done
                drawn += every
            levels.append({n: p for n, p in parts.items() if p.faces and sum(len(f) for f in p.faces)})
        levels = levels[: next((i for i, parts in enumerate(levels) if not parts), len(levels))]
        if levels:
            model.kinds.append(MeshKind(mesh, kind, levels, copies, distances and distances[: len(levels) - 1], breakable))
    return textured, drawn


def _mesh_card(sections, rows: np.ndarray) -> bool:
    """Whether a mesh's sections, at its largest copy, are pictures on cards (`is_card`)."""
    biggest = rows[np.argmax(np.abs(np.linalg.det(rows[:, :3, :3].astype(np.float64))))][None]
    points, faces, base = [], [], 0
    for s in sections:
        points.append(s.positions)
        faces.append(s.faces + base)
        base += len(s.positions)
    return is_card(place(np.concatenate(points), biggest), np.concatenate(faces))


def _colour_map(level, links, texture: str, largest: int) -> np.ndarray:
    """
    A surface's colour map: RGBA when it is cut out (leaves, fences, decals), by
    the opacity map beside it (`opacity_map`) or its own alpha (`is_cutout`),
    else RGB.
    """
    from .frostbitematerial import ALPHA_CUTOFF, CUTOUT_NAME, is_cutout, opacity_map

    beside = opacity_map(texture, links.headers) if links is not None else None
    if beside is not None:
        rgb = _image(level, links, texture, largest)
        try:
            opacity = _image(level, links, beside, largest)[:, :, 0]
        except UnsupportedFrostbite:
            opacity = None
        if opacity is not None:
            if opacity.shape != rgb.shape[:2]:
                from PIL import Image

                opacity = np.asarray(Image.fromarray(opacity).resize((rgb.shape[1], rgb.shape[0]), Image.BILINEAR))
            if (opacity >= 255 * ALPHA_CUTOFF).mean() >= 0.005:
                return np.dstack([rgb, opacity])
    if CUTOUT_NAME.search(texture.rsplit("/", 1)[-1]):
        rgba = _image(level, links, texture, largest, alpha=True)
        return rgba if is_cutout(texture, rgba) else np.ascontiguousarray(rgba[:, :, :3])
    return _image(level, links, texture, largest)


def _image(level, links, texture: str, largest: int, alpha: bool = False) -> np.ndarray:
    from .frostbitematerial import decode_texture

    info = links.headers[texture]
    if info.chunk not in level.chunks:
        raise UnsupportedFrostbite(f"{texture}: its chunk is not in this level")
    chunk = level.chunk(info.chunk)
    # The largest mips sit in a high-resolution pack's chunk; they are worth
    # reading only when a mip the main chunk lacks is wanted.
    if info.detail and info.detail in level.chunks and len(chunk) < sum(info.sizes):
        first = next((k for k in range(len(info.sizes)) if sum(info.sizes[k:]) == len(chunk)), 0)
        if first and min(info.width >> (first - 1), info.height >> (first - 1)) <= largest:
            detail = level.chunk(info.detail)
            if len(detail) + len(chunk) == sum(info.sizes):
                chunk = detail + chunk
    return decode_texture(info, chunk, largest, alpha)


def _add_ground(
    level, model: LevelModel, spacing: float, backdrop_uv, links=None, metres: float = 0.0, report=print
) -> None:
    """
    The heightfield as `ground:terrain`, coloured from the terrain backdrop's
    colour map where the backdrop has one: the backdrop's texture coordinates
    are a linear function of world x and z, fitted on its vertices, and the
    same function gives the heightfield's. In the level checked the map covers
    a 65,536 m square, turned a quarter (u follows z, v follows -x), and 99% of
    the backdrop's vertices sit within 0.001 of the fit, which is half-float
    rounding; the fit is used only if that holds. That is 32 m a pixel at the
    largest mip the level ships — the colour of the land, not of a path.
    """
    from .frostbiteterrain import STREAMING_TREE, build_ground, read_colormap, read_tree

    trees = [e for e in level.res.values() if e.res_type == STREAMING_TREE]
    if not trees:
        model.ground = "no terrain streaming tree; only the backdrop"
        return
    try:
        tree = read_tree(level.read(trees[0].location), trees[0].name)
        ground = build_ground(tree, level.chunk, spacing)
    except UnsupportedFrostbite as exc:
        model.ground = f"the heightfield could not be read ({exc}); only the backdrop"
        return
    colour = _backdrop_colour(level, links, backdrop_uv, ground, tree.square)
    # Where no backdrop map covers the heightfield, the ground is coloured from
    # the terrain's own surface materials before the backdrop round it: what a
    # backdrop shows can be another landscape altogether, and in one level its
    # average turned the play area's ground a grey the game does not show.
    surfaces = None
    layered = refused = None
    if (colour is None or colour[0] == "flat") and links is not None:
        try:
            layered = _layered_ground(level, links, tree)
        except UnsupportedFrostbite as exc:
            layered, refused = None, str(exc)
        surfaces = layered[1] if layered else _surface_colour(level, links)
        if surfaces is not None:
            colour = ("flat", surfaces)
    texture = uvs = base = None
    x0, _z0, x1, _z1 = tree.square
    model.square = tuple(float(v) for v in tree.square)
    model.ground = f"the heightfield, {x1 - x0:,.0f} m square, drawn at {spacing:g} m or coarser"
    if colour is not None and colour[0] == "map":
        _kind, name, fit, full = colour
        g = ground.positions[:, [0, 2]].astype(np.float64)
        uvs = (np.column_stack([g, np.ones(len(g))]) @ fit).astype(np.float32)
        # The heightfield is a small part of the map, so it gets its own crop
        # of the largest mip there is rather than the capped copy the backdrop
        # uses.
        h, w = full.shape[:2]
        lo = np.floor(uvs.min(axis=0) * (w, h)).astype(int).clip(0, (w - 1, h - 1))
        hi = np.ceil(uvs.max(axis=0) * (w, h)).astype(int).clip(lo + 1, (w, h))
        texture = name + " (heightfield)"
        model.images[texture] = np.ascontiguousarray(full[lo[1] : hi[1], lo[0] : hi[0]])
        uvs = ((uvs * (w, h) - lo) / (hi - lo)).astype(np.float32)
        model.ground += ", coloured from the terrain backdrop's colour map"
        base = _map_sampler(fit, full)
    elif colour is not None:
        flat = colour[1]
        model.ground += (
            f", {layered[2]}"
            if layered is not None
            else ", in the middle colour of the terrain's surface materials"
            + (f" ({refused})" if refused else "")
            if surfaces is not None
            else ", in the average colour of the terrain backdrop round it (no colour map "
            "of the level covers the heightfield)"
        )
        base = (
            layered[0]
            if layered is not None
            else lambda gx, gz: np.broadcast_to(np.array(flat, np.float32), gx.shape + (3,)).copy()
        )
        model.ground_colour = flat
    colormap = None
    if metres and base is not None:
        colormap = read_colormap(tree, level.chunk, lambda guid: guid in level.chunks)
    if colormap is not None:
        # The engine draws the colormap as an overlay on its splatted surface
        # layers: twice the layers' colour times the map's, so that mid-grey
        # leaves them as they are. Where the map has no texels the ground
        # takes its median brightness, grey, so that its edge does not show
        # as a step in brightness and its tint is not spread beyond it.
        plain = base
        known = colormap.image[colormap.image[..., 3] > 0, :3]
        grey = float(2.0 * np.median(known, axis=0).mean() / 255.0) if len(known) else 1.0
        tint = np.full(3, grey, np.float32)

        def base(gx, gz):
            overlay = 2.0 * colormap.sample(gx, gz)
            return plain(gx, gz) * np.where(np.isnan(overlay), tint, overlay)

        model.ground += ", under the terrain's colormap"
    keep = np.ones(len(ground.faces), dtype=bool)
    if metres and base is not None:
        keep = _bake_ground(level, links, model, ground, base, metres, report, colormap)
    elif metres:
        model.ground += "; no terrain backdrop colour to bake on"
    faces = ground.faces[keep]
    if len(faces):
        used, local = np.unique(faces, return_inverse=True)
        piece = Piece(texture=texture)
        piece.add(ground.positions[used], local.reshape(-1, 3), None if uvs is None else uvs[used])
        model.parts[TERRAIN_PART] = piece


@dataclass
class TerrainLayer:
    index: int
    colour_map: str | None
    colour: tuple[float, float, float] | None


def terrain_layers(level, links) -> list[TerrainLayer]:
    """
    The terrain's surface layers, by the index the mask records use: the
    layer-graph res lists one 32-byte entry per layer, in index order, each
    naming its section key in the layer graph's shader block depot; the block
    names the layer's maps, and its `_cv` map is the layer's colour. In one
    level the res has 34 entries, the depot 34 sections, and the records'
    layer indices run 0 to 33. A layer's colour is its map's mean: the tiling
    scale is not found, so the map is not drawn tiled.
    """
    from .frostbitematerial import SHADER_BLOCK_DEPOT

    graphs = [e for e in level.res.values() if "layergraph" in e.name and e.res_type != SHADER_BLOCK_DEPOT]
    depots = [e for e in level.res.values() if "layergraph" in e.name and e.res_type == SHADER_BLOCK_DEPOT]
    if not graphs or not depots:
        return []
    graph = level.read(graphs[0].location)
    depot = level.read(depots[0].location)
    blocks: dict[bytes, bytes] = {}
    at = 16
    while at + 16 <= len(depot):
        key = depot[at : at + 8]
        (where,) = struct.unpack_from("<Q", depot, at + 8)
        if not 0 < where <= len(depot) - 24:
            break
        block_at, _hash, size = struct.unpack_from("<QQQ", depot, where)
        blocks[key] = depot[block_at : block_at + size]
        at += 16
    layers = []
    for p in range(len(graph) - 7):
        key = graph[p : p + 8]
        if key not in blocks:
            continue
        block = blocks[key]
        names = [
            links.by_guid[block[q : q + 16]] for q in range(len(block) - 15) if block[q : q + 16] in links.by_guid
        ]
        colour_map = next(
            (n for n in names if n.rsplit("/", 1)[-1].endswith("_cv") and "default" not in n), None
        )
        colour = None
        if colour_map is not None and colour_map in links.headers:
            try:
                colour = tuple(float(v) for v in _image(level, links, colour_map, 64).reshape(-1, 3).mean(axis=0) / 255.0)
            except UnsupportedFrostbite:
                colour = None
        layers.append(TerrainLayer(len(layers), colour_map, colour))
    return layers


def _upsample(coarse: np.ndarray, step: int, h: int, w: int) -> np.ndarray:
    """A grid sampled every `step` texels, bilinearly back to h x w texels."""
    rows = np.minimum(np.arange(h) / step, coarse.shape[0] - 1)
    cols = np.minimum(np.arange(w) / step, coarse.shape[1] - 1)
    r0 = np.floor(rows).astype(int)
    c0 = np.floor(cols).astype(int)
    r1 = np.minimum(r0 + 1, coarse.shape[0] - 1)
    c1 = np.minimum(c0 + 1, coarse.shape[1] - 1)
    fr = (rows - r0)[:, None]
    fc = (cols - c0)[None, :]
    top = coarse[np.ix_(r0, c0)] * (1 - fc) + coarse[np.ix_(r0, c1)] * fc
    bottom = coarse[np.ix_(r1, c0)] * (1 - fc) + coarse[np.ix_(r1, c1)] * fc
    return (top * (1 - fr) + bottom * fr).astype(np.float32)


#: Slopes, in degrees, between which the ground goes from its flat surfaces
#: to its rocky ones.
ROCK_SLOPE = (20.0, 40.0)


def _layered_ground(level, links, tree):
    """
    The ground's colour from its surface layers and their masks, by a rule
    of this exporter's own: the engine mixes them in a compiled shader graph
    of masks, slope, height and noise, which is not read.

    - Layers named for distance are the far view's stand-ins and are left
      out.
    - The textured layers that cover nine tenths of the terrain or more are
      the base: their masks are full nearly everywhere, so where each lies is
      decided by the shader, not by them. Those named for rock or cliff
      colour slopes steeper than 40 degrees, those named for gravel flat
      ground (the other base layers when none is), blended between 20 and 40
      degrees by the heightfield's slope.
    - Every other textured layer is laid over the base by its own mask, in
      layer order.

    A layer's colour is its `_cv` map's mean; the tiling scale is not found.
    Returns (sampler, flat colour, description) or None.
    """
    from .frostbiteterrain import read_masks, sample_heights

    layers = terrain_layers(level, links)
    masks = read_masks(tree, level.chunk, lambda guid: guid in level.chunks) if layers else None
    if masks is None:
        return None
    textured = {
        l.index: l
        for l in layers
        if l.colour is not None and l.index in masks.tiles and "distance" not in (l.colour_map or "").lower()
    }
    if not textured:
        return None
    x0, z0, x1, z1 = tree.square
    coarse = 16.0
    side = int(round((x1 - x0) / coarse))
    cover = {i: float(np.nanmean(np.nan_to_num(masks.raster(i, (x0, z0), coarse, (side, side)), nan=0.0))) for i in textured}
    base = [textured[i] for i in textured if cover[i] >= 0.9]
    painted = [textured[i] for i in sorted(textured) if cover[i] < 0.9]
    if not base:
        return None
    rocky = [l for l in base if any(w in (l.colour_map or "").lower() for w in ("rock", "cliff"))]
    others = [l for l in base if l not in rocky]
    flat_layers = [l for l in others if "gravel" in (l.colour_map or "").lower()] or others or base
    flat = np.median([l.colour for l in flat_layers], axis=0).astype(np.float32)
    steep = np.median([l.colour for l in rocky], axis=0).astype(np.float32) if rocky else flat

    def sample(gx, gz):
        h, w = gx.shape
        metres = float(gx[0, 1] - gx[0, 0]) if w > 1 else 1.0
        origin = (float(gx[0, 0]) - metres / 2, float(gz[0, 0]) - metres / 2)
        # Slope from the heightfield, every eighth texel.
        step = 8
        sx, sz = gx[::step, ::step], gz[::step, ::step]
        heights = sample_heights(tree, level.chunk, sx.ravel(), sz.ravel()).reshape(sx.shape)
        dz, dx = np.gradient(heights, metres * step)
        slope = np.degrees(np.arctan(np.hypot(dx, dz)))
        # Spread back over every texel bilinearly: repeated in blocks, the
        # 20 to 40 degree ramp drew the rocky colour as hard-edged patches.
        slope = _upsample(slope, step, h, w)
        t = np.clip((slope - ROCK_SLOPE[0]) / (ROCK_SLOPE[1] - ROCK_SLOPE[0]), 0.0, 1.0)[..., None]
        out = flat * (1 - t) + steep * t
        for layer in painted:
            m = np.nan_to_num(masks.raster(layer.index, origin, metres, (h, w)), nan=0.0)[..., None]
            out = out * (1 - m) + np.array(layer.colour, np.float32) * m
        return out.astype(np.float32)

    description = (
        f"in its surface layers: {len(base)} covering the terrain as the base"
        + (f" ({len(rocky)} rocky on steep ground)" if rocky else "")
        + f", {len(painted)} laid over it by their masks"
    )
    return sample, tuple(float(v) for v in flat), description


def _surface_colour(level, links) -> tuple[float, float, float] | None:
    """
    The middle colour of the terrain's surface materials: the colour maps
    (`..._cv`) its layer graph's shader blocks name, each averaged, then the
    median of each channel. For a level without a terrain backdrop. One such
    level names 27 surfaces - sand, gravels, soils, grass, cracked concrete -
    The engine's default surface is left out.
    """
    from .frostbitematerial import SHADER_BLOCK_DEPOT

    names = set()
    for entry in level.res.values():
        if entry.res_type != SHADER_BLOCK_DEPOT or "layergraph" not in entry.name:
            continue
        data = level.read(entry.location)
        names.update(
            links.by_guid[data[p : p + 16]] for p in range(len(data) - 15) if data[p : p + 16] in links.by_guid
        )
    colours = []
    for name in sorted(names):
        tail = name.rsplit("/", 1)[-1]
        if not tail.endswith("_cv") or "default" in tail or name not in links.headers:
            continue
        try:
            colours.append(_image(level, links, name, 64).reshape(-1, 3).mean(axis=0) / 255.0)
        except UnsupportedFrostbite:
            continue
    if not colours:
        return None
    return tuple(float(v) for v in np.median(colours, axis=0))


def _map_sampler(fit, full):
    """World (x, z) grids -> colours 0..1, bilinear from a colour map by a UV fit."""
    fh, fw = full.shape[:2]
    image = full.astype(np.float32) / 255.0

    def sample(gx, gz):
        uv = np.stack([gx, gz, np.ones_like(gx)], -1) @ fit
        pu, pv = uv[..., 0] * fw - 0.5, uv[..., 1] * fh - 0.5
        c0, r0 = np.floor(pu).astype(int), np.floor(pv).astype(int)
        fu, fv = (pu - c0)[..., None], (pv - r0)[..., None]

        def at(r, c):
            return image[r.clip(0, fh - 1), c.clip(0, fw - 1)]

        return (
            at(r0, c0) * (1 - fu) * (1 - fv) + at(r0, c0 + 1) * fu * (1 - fv)
            + at(r0 + 1, c0) * (1 - fu) * fv + at(r0 + 1, c0 + 1) * fu * fv
        )

    return sample


def _backdrop_colour(level, links, backdrop_uv, ground, square):
    """
    What colours the heightfield: ("map", texture, fit, image) when a terrain
    backdrop's colour map covers it, else ("flat", rgb) — the average colour of
    the backdrop within a kilometre round the terrain square — or None.

    Each backdrop texture is fitted on its own: its texture coordinates are a
    linear function of world x and z (99% of vertices within 0.001, half-float
    rounding; seam vertices refitted away). One level maps a single 65 km
    texture over everything and so over the heightfield too; another gives
    each of eight tiles round the play area its own texture, and none of them
    reaches the heightfield.
    """
    if links is None or not backdrop_uv:
        return None
    groups: dict[str, list] = {}
    for world, uv, name in backdrop_uv:
        groups.setdefault(name, []).append((world, uv))
    g = ground.positions[:, [0, 2]].astype(np.float64)
    gd = np.column_stack([g, np.ones(len(g))])
    x0, z0, x1, z1 = square
    samples = []
    for name, items in sorted(groups.items()):
        xz = np.concatenate([w[:, [0, 2]] for w, _ in items]).astype(np.float64)
        uv = np.concatenate([u for _, u in items]).astype(np.float64)
        design = np.column_stack([xz, np.ones(len(xz))])
        fit, *_ = np.linalg.lstsq(design, uv, rcond=None)
        good = np.abs(design @ fit - uv).max(axis=1) < 0.01
        if good.mean() < 0.99:
            continue
        fit, *_ = np.linalg.lstsq(design[good], uv[good], rcond=None)
        if np.percentile(np.abs(design[good] @ fit - uv[good]), 99) >= 2e-3:
            continue
        try:
            full = _image(level, links, name, 1 << 14)
        except UnsupportedFrostbite:
            continue
        mapped = gd @ fit
        lo, hi = uv[good].min(axis=0) - 1e-3, uv[good].max(axis=0) + 1e-3
        if (mapped >= lo).all() and (mapped <= hi).all():
            return ("map", name, fit, np.ascontiguousarray(full))
        # Not covering: what it shows right round the square is the colour.
        near = (
            (xz[:, 0] > x0 - 1000) & (xz[:, 0] < x1 + 1000)
            & (xz[:, 1] > z0 - 1000) & (xz[:, 1] < z1 + 1000)
        )
        if near.any():
            h, w = full.shape[:2]
            frac = uv[near] % 1.0
            px = full[(frac[:, 1] * h).astype(int).clip(0, h - 1), (frac[:, 0] * w).astype(int).clip(0, w - 1)]
            samples.append(px.reshape(-1, 3).astype(np.float64) / 255.0)
    if samples:
        return ("flat", tuple(float(v) for v in np.concatenate(samples).mean(axis=0)))
    return None


#: A binary glTF cannot be larger than 4 GiB (its lengths are u32). A level is
#: fitted to `GLB_TARGET`, of which `GLB_RESERVE` is kept for what is not a
#: placed mesh's geometry: the images, the heightfield and the navigation mesh.
GLB_LIMIT = 2**32 - 1
#: 1.5 GiB: the level is held in memory two to three times over while it is
#: built, and at 3.5 GiB the whole of mp_granite (the city its eight portal
#: levels are cut from) took more than 8 GB. Every other level checked stays
#: under 1.4 GB, so only that one now steps to coarser levels of detail.
GLB_TARGET = 3 * 2**29  # 1.5 GiB
GLB_RESERVE = 2**29
#: Kept free under the limit for what the estimate leaves out (the JSON).
GLB_MARGIN = 2**26
#: What a written vertex costs at most (position 12, normal 4, float UVs 8, a
#: tint's colour 4) and a triangle (three u32 indices).
VERTEX_BYTES = 28
TRIANGLE_BYTES = 12


def _lod_vertices(lod) -> int:
    """The vertices of a level of detail's drawn sections."""
    return sum(s.vertex_count for k, s in enumerate(lod.sections) if k in lod.drawn and s.triangles)


def fit_bytes(sets, costs, chosen, terrain, model, max_bytes: int) -> dict:
    """
    Levels of detail that keep the placed meshes' geometry within `max_bytes`
    less `GLB_RESERVE`: where the levels `chosen` for the triangle budget
    would write more (100 million triangles in one level, over 4 GiB), the
    meshes costing most bytes step to coarser levels, as for the budget; if
    even the coarsest are too many, the triangle budget is lowered by as much,
    and `_fit` leaves out the smallest copies. Recorded in
    `model.byte_fit` (estimated bytes before, after, meshes made coarser).
    """
    from heat3d_gamefiles.detail import choose_levels

    target = max(1, max_bytes - GLB_RESERVE)
    sizes = {
        mesh: (copies, [VERTEX_BYTES * _lod_vertices(lod) + TRIANGLE_BYTES * lod.triangles for lod in sets[mesh][1]])
        for mesh, (copies, _triangles) in costs.items()
    }

    def total(levels, table):
        return sum(copies * per[levels[mesh]] for mesh, (copies, per) in table.items())

    before = total(chosen, sizes)
    if before <= target:
        return chosen
    fitted = choose_levels(sizes, target, pinned=terrain, start=chosen)
    after = total(fitted, sizes)
    coarser = sum(1 for mesh in fitted if fitted[mesh] > chosen[mesh])
    triangles = total(fitted, costs)
    if after > target:
        # Coarsest everywhere and still too large: fewer copies.
        triangles = int(triangles * target / after)
        after = target
    model.budget = min(model.budget, triangles)
    model.byte_fit = (before, after, coarser)
    return fitted


def _fit(sets, placements, chosen, terrain, model) -> dict[str, np.ndarray]:
    """
    Which copies to keep: all of them, unless even the coarsest levels exceed
    the budget. Then the smallest copies go first — size being the mesh's
    bounding-box diagonal times the copy's scale — because a level has no lap to
    measure distance from, and a crate is missed less than a hangar. The
    terrain backdrop is never left out.
    """
    keep = {
        mesh: np.ones(sum(len(r) for r in placements.meshes[mesh]), dtype=bool) for mesh in sets
    }
    cost = {mesh: lods[chosen[mesh]].triangles for mesh, (_s, lods) in sets.items()}
    total = sum(cost[mesh] * len(k) for mesh, k in keep.items())
    if total <= model.budget:
        return keep

    sizes, owners, index = [], [], []
    for mesh, (meshset, _lods) in sets.items():
        if mesh in terrain:
            continue
        rows = np.concatenate(placements.meshes[mesh])
        scale = np.abs(np.linalg.det(rows[:, :3, :3].astype(np.float64))) ** (1 / 3)
        sizes.append(scale * float(np.linalg.norm(meshset.high - meshset.low)))
        owners += [mesh] * len(rows)
        index.append(np.arange(len(rows)))
    if not sizes:
        return keep
    order = np.argsort(np.concatenate(sizes), kind="stable")
    index = np.concatenate(index)
    for at in order:
        if total <= model.budget:
            break
        mesh = owners[at]
        keep[mesh][index[at]] = False
        total -= cost[mesh]
        model.dropped += 1
    return keep


#: The paint of a decal whose material names none: a runway's white lines.
DECAL_WHITE = (0.92, 0.92, 0.90)

#: The largest side of one baked ground tile, in pixels.
GROUND_TILE = 4096


def _decal_layers(level, links, decals, largest: int = 512):
    """
    What each decal batch draws with: its colour map and opacity, decoded.

    Batches that use the same map share one array, and so do the shapes made from
    it (an opacity channel, a painted multiply map, a mask's strength): a big city
    has tens of thousands of batches over a few hundred maps, and one array per
    batch took mp_granite past 8 GB. The maps stay bytes (0-255, a quarter of
    floats: mp_granite holds over a thousand of them); `bake` scales what it samples.
    """
    from .frostbitedecals import MASK_PAINT, Layer

    cache: dict[str, np.ndarray | None] = {}
    made: dict[tuple, np.ndarray] = {}

    def image(name):
        if name not in cache:
            try:
                cache[name] = np.ascontiguousarray(_image(level, links, name, largest), dtype=np.uint8)
            except UnsupportedFrostbite:
                cache[name] = None
        return cache[name]

    def shape(key, build):
        if key not in made:
            made[key] = np.ascontiguousarray(build())
        return made[key]

    v = decals.vertices
    layers = []
    for batch in decals.batches:
        tri = v[batch.first : batch.first + 3 * batch.triangles]
        world = bool(len(tri)) and bool(np.all(tri["u"] == tri["x"]) and np.all(tri["v"] == tri["z"]))
        colour_name, opacity_name, mask_name, mult_name = (
            batch.texture("_cv"), batch.texture("_op"), batch.texture("_rgb"), batch.texture("_mult")
        )
        colour = image(colour_name) if colour_name else None
        opacity = image(opacity_name) if opacity_name else None
        mult = image(mult_name) if mult_name else None
        alpha = None if opacity is None else shape(("op", opacity_name), lambda: opacity[:, :, 0])
        paint = batch.paint
        if colour is not None:
            layers.append(Layer(colour, None, alpha, world, batch.tiling))
        elif mult is not None and opacity is not None:
            # A runway's worn white line: the line is the opacity map, its
            # wear the multiply map over the paint.
            tint = tuple(paint or DECAL_WHITE)
            worn = shape(("mult", mult_name, tint), lambda: np.clip(mult[:, :, :3] * np.asarray(tint, np.float32) + 0.5, 0, 255).astype(np.uint8))
            layers.append(Layer(worn, None, alpha, world, batch.tiling))
        elif mask_name and image(mask_name) is not None:
            fallback, strength = next(
                (c, k) for pattern, c, k in MASK_PAINT if pattern.search(mask_name.rsplit("/", 1)[-1])
            )
            layers.append(
                Layer(None, paint or fallback, shape(("mask", mask_name, strength), lambda: np.clip(image(mask_name).max(axis=2) * strength + 0.5, 0, 255).astype(np.uint8)), world, batch.tiling)
                if strength
                else None
            )
        elif opacity is not None and paint is not None:
            # A tyre track: paint in the material's colour, shaped by the opacity map.
            layers.append(Layer(None, paint, alpha, world, batch.tiling))
        else:
            layers.append(None)
    return layers


def _bake_ground(level, links, model, ground, base_colour, metres: float, report, colormap=None) -> np.ndarray:
    """
    Bake tiles of ground colour under the terrain decals and cut the
    heightfield's triangles there into parts that carry them. Returns the mask
    of triangles left to the plain backdrop colour.
    """
    from .frostbitedecals import TERRAIN_DECALS, bake, read_decals

    keep = np.ones(len(ground.faces), dtype=bool)
    entries = [e for e in level.res.values() if e.res_type == TERRAIN_DECALS]
    if not entries:
        model.ground += "; no terrain decals to bake"
        return keep
    try:
        decals = read_decals(level.read(entries[0].location), links.by_guid, entries[0].name)
    except UnsupportedFrostbite as exc:
        model.ground += f"; the terrain decals could not be read ({exc})"
        return keep
    layers = _decal_layers(level, links, decals)

    v = decals.vertices
    margin = 32.0
    lo = np.floor((np.array([v["x"].min(), v["z"].min()]) - margin) / metres) * metres
    hi = np.ceil((np.array([v["x"].max(), v["z"].max()]) + margin) / metres) * metres
    if colormap is not None:
        # The colormap's own extent is baked too: it is the ground's look where
        # no decal lies.
        h, w = colormap.image.shape[:2]
        lo = np.minimum(lo, np.floor(np.array(colormap.origin) / metres) * metres)
        hi = np.maximum(hi, np.ceil((np.array(colormap.origin) + (w * colormap.metres, h * colormap.metres)) / metres) * metres)
    g_lo = ground.positions[:, [0, 2]].min(axis=0)
    g_hi = ground.positions[:, [0, 2]].max(axis=0)
    lo, hi = np.maximum(lo, g_lo), np.minimum(hi, g_hi)
    if (hi <= lo).any():
        return keep
    span = GROUND_TILE * metres
    tiles_x = int(np.ceil((hi[0] - lo[0]) / span))
    tiles_z = int(np.ceil((hi[1] - lo[1]) / span))

    centres = ground.positions[ground.faces].mean(axis=1)[:, [0, 2]]
    baked = 0
    for j in range(tiles_z):
        for i in range(tiles_x):
            x0 = lo[0] + i * span
            z0 = lo[1] + j * span
            w = int(round(min(span, hi[0] - x0) / metres))
            h = int(round(min(span, hi[1] - z0) / metres))
            if w < 2 or h < 2:
                continue
            inside = (
                keep
                & (centres[:, 0] >= x0) & (centres[:, 0] < x0 + w * metres)
                & (centres[:, 1] >= z0) & (centres[:, 1] < z0 + h * metres)
            )
            if not inside.any():
                continue
            xs = x0 + (np.arange(w) + 0.5) * metres
            zs = z0 + (np.arange(h) + 0.5) * metres
            gx, gz = np.meshgrid(xs, zs)
            base = base_colour(gx, gz)
            image = bake(decals, layers, base, (x0, z0), metres)
            name = f"{TERRAIN_PART} x{int(x0)} z{int(z0)}"
            texture = f"{name} (baked)"
            model.images[texture] = (np.clip(image, 0, 1) * 255).astype(np.uint8)

            faces = ground.faces[inside]
            used, local = np.unique(faces, return_inverse=True)
            points = ground.positions[used]
            uvs = np.stack(
                [(points[:, 0] - x0) / (w * metres), (points[:, 2] - z0) / (h * metres)], 1
            ).astype(np.float32)
            piece = Piece(texture=texture)
            piece.add(points, local.reshape(-1, 3), uvs)
            model.parts[name] = piece
            keep &= ~inside
            baked += 1
    drawn = sum(1 for layer in layers if layer is not None)
    model.ground += (
        f"; {baked} tile{'s' if baked != 1 else ''} baked at {metres:g} m a pixel "
        f"with {drawn:,} of {len(layers):,} decal batches"
    )
    return keep


#: Only for clamped output (`write_level(..., clamped=True)`): triangles whose
#: texture repeats more often than this across them are left as they are rather
#: than cut into that many pieces a side.
UNTILE_MOST = 16
#: Only for clamped output: a triangle its texture would cut into more pieces
#: than this is drawn in the texture's average colour, in a part of its own.
#: Bark repeats down every branch of a tree: cut, one tree's 1,099 triangles
#: became 51,735, and a level's trees 6.4 million became 24 million. Cut-out
#: maps (leaves) are never flattened.
UNTILE_PIECES = 4


def untile(
    points: np.ndarray, faces: np.ndarray, uvs: np.ndarray, most: int = UNTILE_MOST
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    The same surface with every triangle's texture coordinates inside 0..1.

    Frostbite repeats textures: a container's ribbed side runs from -1.6 to
    1.8, and a fifth of a level's textured triangles reach outside 0..1. A
    renderer that packs textures into an atlas and clamps them, rather than
    wrapping each in its own cell as the 3DHeat viewer does, draws such a
    texture smeared, stretched along one axis or reversed, differently for
    every texture. For that renderer - `write_level(..., clamped=True)` - each
    triangle is cut along the whole-number lines it crosses, and each piece
    moved by whole repeats into 0..1: the same pixels on the same surface.
    Triangles already inside keep their shared vertices.
    """
    eps = 1e-4
    tri_uv = uvs[faces].astype(np.float64)
    inside = ((tri_uv >= -eps) & (tri_uv <= 1 + eps)).all(axis=(1, 2))
    span = tri_uv.max(axis=1) - np.floor(tri_uv.min(axis=1) + eps)
    huge = (span > most + eps).any(axis=1)
    loose = ~inside & ~huge
    if not loose.any():
        return points, faces, uvs
    xyz = points[faces[loose]].astype(np.float64)
    tex = tri_uv[loose]
    for axis in (0, 1):
        done_xyz, done_tex = [], []
        while len(tex):
            lo = np.floor(tex[:, :, axis].min(axis=1) + eps)
            cut = lo + 1
            crossing = tex[:, :, axis].max(axis=1) > cut + eps
            done_xyz.append(xyz[~crossing])
            done_tex.append(tex[~crossing])
            xyz, tex = _split(xyz[crossing], tex[crossing], axis, cut[crossing])
        xyz, tex = np.concatenate(done_xyz), np.concatenate(done_tex)
    # Each piece now lies within one repeat: move it there.
    tex = tex - np.floor(tex.mean(axis=1, keepdims=True))
    tex = tex.clip(0.0, 1.0)
    # The pieces' corners, each once: pieces of one repeat share their edges.
    width = points.shape[1]
    corners = np.concatenate([xyz.reshape(-1, width), tex.reshape(-1, 2)], axis=1).astype(np.float32)
    corners, cut_faces = np.unique(corners, axis=0, return_inverse=True)
    keep_faces = faces[~loose]
    used, local = np.unique(keep_faces, return_inverse=True)
    n = len(used)
    out_points = np.concatenate([points[used], corners[:, :width]])
    out_uvs = np.concatenate([uvs[used], corners[:, width:]])
    out_faces = np.concatenate([local.reshape(-1, 3), n + cut_faces.reshape(-1, 3)])
    return out_points, out_faces, out_uvs


def _pieces(faces: np.ndarray, uvs: np.ndarray) -> np.ndarray:
    """Per triangle, how many repeats of its texture it spans: the pieces
    `untile` would cut it into, at most."""
    tri = uvs[faces].astype(np.float64)
    span = np.ceil(tri.max(axis=1) - np.floor(tri.min(axis=1) + 1e-4) - 1e-4).clip(1, None)
    return span[:, 0] * span[:, 1]


def _split(xyz: np.ndarray, tex: np.ndarray, axis: int, cut: np.ndarray):
    """
    Triangles that cross the line `tex[axis] == cut`, each cut into the
    triangle on one side and the two that fill the other, winding kept.
    """
    if not len(xyz):
        return xyz, tex
    above = tex[:, :, axis] > cut[:, None]
    # The corner alone on its side, then the other two in their order.
    alone = np.where(above.sum(axis=1) == 1, above.argmax(axis=1), (~above).argmax(axis=1))
    order = (alone[:, None] + np.arange(3)) % 3
    rows = np.arange(len(xyz))[:, None]
    p, t = xyz[rows, order], tex[rows, order]

    def meet(i, j):
        f = (cut - t[:, i, axis]) / (t[:, j, axis] - t[:, i, axis])
        return p[:, i] + f[:, None] * (p[:, j] - p[:, i]), t[:, i] + f[:, None] * (t[:, j] - t[:, i])

    pab, tab = meet(0, 1)
    pac, tac = meet(0, 2)
    out_p = np.concatenate([
        np.stack([p[:, 0], pab, pac], 1),
        np.stack([pab, p[:, 1], p[:, 2]], 1),
        np.stack([pab, p[:, 2], pac], 1),
    ])
    out_t = np.concatenate([
        np.stack([t[:, 0], tab, tac], 1),
        np.stack([tab, t[:, 1], t[:, 2]], 1),
        np.stack([tab, t[:, 2], tac], 1),
    ])
    return out_p, out_t


class TooLarge(UnsupportedFrostbite):
    """A level that would be more than a .glb can hold: `size`, its estimated bytes."""

    def __init__(self, size: int):
        super().__init__(f"the level would be {size / 2**30:.1f} GiB, over the 4 GiB a .glb can hold")
        self.size = size


def glb_estimate(positions: list[np.ndarray], parts: list, tinted: dict) -> int:
    """
    An upper estimate of the .glb `write_level` is about to write: each
    part's vertices (written once a part) and indices, its colours where
    tinted, and its image, once, as a fifth of its raw size (JPEG; the
    level checked came to a tenth).
    """
    count = sum(len(p) for p in positions)
    size = 4096
    images: dict[int, int] = {}
    for part in parts:
        faces = part.faces
        used = len(np.unique(faces)) if len(faces) < 4_000_000 else min(count, faces.size)
        size += used * (VERTEX_BYTES - 4) + faces.size * (2 if used <= 65535 else 4) + 64
        if part.name in tinted:
            size += used * 4
        if part.texture is not None:
            images[id(part.texture)] = part.texture.nbytes // 5
    return size + sum(images.values())


#: The viewer multiplies a texture's stored, sRGB-coded texel by `COLOR_0`
#: as it is; a tint in linear light is written raised to this power, so the
#: product is the texel tinted in linear light.
TINT_GAMMA = 1 / 2.2


def add_vertex_tints(path: str | Path, tints: dict[str, np.ndarray]) -> None:
    """
    Give the named meshes of a written .glb a `COLOR_0` - each mesh's vertex
    tints (linear RGB, 0..1) in the order of its vertices - and their
    materials `extras.tintByVertexColor: true`, so the viewer multiplies the
    texture by it (3DHeat's docs/model-levels.md). Colours are written as the
    file's other colours are: normalised bytes, four a vertex.
    """
    import json

    path = Path(path)
    data = path.read_bytes()
    magic, version, _total = struct.unpack_from("<III", data, 0)
    json_length, json_kind = struct.unpack_from("<II", data, 12)
    document = json.loads(data[20 : 20 + json_length])
    bin_at = 20 + json_length
    bin_length, _bin_kind = struct.unpack_from("<II", data, bin_at)
    binary = bytearray(data[bin_at + 8 : bin_at + 8 + bin_length])
    del data
    views, accessors = document["bufferViews"], document["accessors"]
    for mesh in document["meshes"]:
        colours = tints.get(mesh["name"])
        if colours is None:
            continue
        primitive = mesh["primitives"][0]
        count = accessors[primitive["attributes"]["POSITION"]]["count"]
        if len(colours) != count:
            raise ValueError(f"{mesh['name']}: {len(colours)} tints for {count} vertices")
        raw = np.zeros((count, 4), np.uint8)
        raw[:, :3] = np.clip(np.round(np.clip(colours, 0.0, 1.0) ** TINT_GAMMA * 255.0), 0, 255)
        binary.extend(b"\x00" * ((-len(binary)) % 4))
        views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": raw.nbytes, "target": 34962, "byteStride": 4})
        binary.extend(raw.tobytes())
        accessors.append({"bufferView": len(views) - 1, "componentType": 5121, "count": count, "type": "VEC3",
                          "normalized": True})
        primitive["attributes"]["COLOR_0"] = len(accessors) - 1
        material = document["materials"][primitive["material"]]
        material.setdefault("extras", {})["tintByVertexColor"] = True
    binary.extend(b"\x00" * ((-len(binary)) % 4))
    document["buffers"][0]["byteLength"] = len(binary)
    text = json.dumps(document, separators=(",", ":")).encode("utf-8")
    text += b" " * ((-len(text)) % 4)
    temporary = path.with_name(path.name + ".tints")
    with temporary.open("wb") as fh:
        fh.write(struct.pack("<III", magic, version, 12 + 8 + len(text) + 8 + len(binary)))
        fh.write(struct.pack("<II", len(text), json_kind))
        fh.write(text)
        fh.write(struct.pack("<II", len(binary), 0x004E4942))
        fh.write(binary)
    temporary.replace(path)


def write_level(model: LevelModel, out: str | Path, clamped: bool = False) -> Path:
    """
    The level as a binary glTF.

    Textures repeat as the game repeats them: UVs are written as they are,
    unclamped, with a REPEAT sampler, and a brick wall is one triangle pair
    whose UV runs 0 to 40. `clamped` is for a consumer that cannot repeat a
    texture - an atlas that clamps each image into its cell: every textured
    triangle is cut into pieces inside 0..1 (`untile`), and one its texture
    would cut into more than `UNTILE_PIECES` is drawn in the texture's average
    colour instead, in a part named '... (average colour)'.
    """
    from .frostbitematerial import ALPHA_CUTOFF
    from heat3d_gamefiles.glb import Part, write_glb

    positions = []
    uvs = []
    parts = []
    base = 0
    tinted: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    textured = any(p.texture for p in model.parts.values())
    for name in sorted(model.parts, key=lambda n: (not n.startswith("ground"), n)):
        piece = model.parts[name]
        block = np.concatenate(piece.points)
        faces = np.concatenate(piece.faces)
        image = model.images.get(piece.texture) if piece.texture else None
        if piece.texture:
            coords = np.concatenate(piece.uvs)
        tints = np.concatenate(piece.colours) if piece.tinted and image is not None else None
        if piece.texture and clamped:
            dense = _pieces(faces, coords) > UNTILE_PIECES
            if image is not None and image.shape[2] == 3 and dense.any():
                # Repeating too densely to cut: its average colour instead.
                average = tuple(float(v) for v in image.reshape(-1, 3).mean(axis=0) / 255.0)
                used, local = np.unique(faces[dense], return_inverse=True)
                positions.append(block[used])
                if textured:
                    uvs.append(np.zeros((len(used), 2), np.float32))
                parts.append(
                    Part(
                        name=f"{name} (average colour)",
                        faces=local.reshape(-1, 3) + base,
                        colour=average,
                        extras={"destructible": True} if DESTRUCTIBLE in name else None,
                    )
                )
                base += len(used)
                model.flattened += int(dense.sum())
                faces = faces[~dense]
            if not len(faces):
                continue
            if tints is not None:
                carried, faces, coords = untile(np.concatenate([block, tints], axis=1), faces, coords)
                block, tints = carried[:, :3], carried[:, 3:]
            else:
                block, faces, coords = untile(block, faces, coords)
        if tints is not None:
            tinted[name] = (faces, tints)
        positions.append(block)
        if textured:
            uvs.append(coords if image is not None else np.zeros((len(block), 2), np.float32))
        kind = name.split(" ", 1)[0] if image is not None else name.replace(DESTRUCTIBLE, "")
        parts.append(
            Part(
                name=name,
                faces=faces + base,
                colour=None if image is not None else (
                    model.ground_colour
                    if name == TERRAIN_PART and model.ground_colour
                    else COLOURS.get(kind, COLOURS["structure:props"])
                ),
                texture=image,
                alpha_cutoff=ALPHA_CUTOFF if image is not None and image.shape[2] == 4 else None,
                extras={"destructible": True} if DESTRUCTIBLE in name else None,
            )
        )
        base += len(block)
    if not parts:
        raise UnsupportedFrostbite("nothing was placed: no static model group was recognised")
    size = glb_estimate(positions, parts, tinted) + kinds_estimate(model)
    if size > GLB_LIMIT - GLB_MARGIN:
        raise TooLarge(size)
    path = write_glb(
        out,
        np.concatenate(positions),
        parts=parts,
        uvs=np.concatenate(uvs) if textured else None,
        repeat=textured,
    )
    if tinted:
        # Each part's vertices in the order the writer gives them: the ones its
        # triangles use, by index.
        add_vertex_tints(path, {name: tints[np.unique(faces)] for name, (faces, tints) in tinted.items()})
    if model.kinds:
        from heat3d_gamefiles.placedkinds import add_placed_kinds

        st = add_placed_kinds(path, _placed_kinds(model), map_name=path.stem)
        steps = sum(len(k.levels) > 1 for k in model.kinds)
        print(
            f"{st['copies']:,} copies of {len(model.kinds):,} meshes kept as themselves, {steps:,} of them in the game's "
            f"own levels of detail: {st['triangles']:,} triangles at their finest, {st['unique']:,} in the file.",
            flush=True,
        )
    from . import lodsteps

    lodsteps.add(path)
    return path


def kinds_estimate(model: LevelModel) -> int:
    """An upper estimate of the bytes the kinds add to the file, as `glb_estimate`'s."""
    size, images = 0, {}
    for one in model.kinds:
        size += len(one.rows) * 60 + 4096
        for level in one.levels:
            for piece in level.values():
                size += piece.count * (VERTEX_BYTES + 4) + sum(f.size for f in piece.faces) * 4 + 1024
                image = model.images.get(piece.texture) if piece.texture else None
                if image is not None:
                    images[id(image)] = image.nbytes // 5
    return size + sum(images.values())


def _placed_kinds(model: LevelModel) -> list:
    """The kinds as 3DHeat-GameFiles writes them."""
    from .frostbitematerial import ALPHA_CUTOFF
    from heat3d_gamefiles.placedkinds import Kind, Surface

    def surface(name: str, piece: Piece, kind: str) -> Surface:
        image = model.images.get(piece.texture) if piece.texture else None
        return Surface(
            np.concatenate(piece.points),
            np.concatenate(piece.faces),
            uvs=np.concatenate(piece.uvs) if image is not None else None,
            colour=None if image is not None else COLOURS.get(kind, COLOURS["structure:props"]),
            texture=image,
            alpha_cutoff=ALPHA_CUTOFF if image is not None and image.shape[2] == 4 else None,
            tints=np.clip(np.concatenate(piece.colours), 0.0, 1.0) ** TINT_GAMMA if piece.tinted and image is not None else None,
        )

    names: dict[str, int] = {}
    out = []
    for one in model.kinds:
        name = one.mesh.rsplit("/", 1)[-1]
        names[name] = names.get(name, 0) + 1
        matrices = one.rows.astype(np.float64)
        matrices[:, :, 3] = [0.0, 0.0, 0.0, 1.0]
        out.append(
            Kind(
                name if names[name] == 1 else f"{name} {names[name]}",
                [[surface(n, p, one.kind) for n, p in level.items()] for level in one.levels],
                matrices,
                distances=one.distances,
                labels=[f"lod{i}" for i in range(len(one.levels))],
                family=one.kind.split(":", 1)[-1],
                structure=one.kind != "structure:trees",
                extras={"destructible": True} if one.destructible else {},
            )
        )
    return out
