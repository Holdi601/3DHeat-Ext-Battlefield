"""
A Battlefield 4 or Battlefield 1 multiplayer level as one 3DHeat level.

What is placed
--------------
The walk starts at the level's own partition (its `LevelData`) and follows
what the game loads for the PC:

- `SubWorldReferenceObjectData`: a sub-level, by its bundle name, unless it
  is flagged as not for the PC (`IsWin32SubLevel`);
- anything with `Objects` (sub-levels, world parts, layers, prefabs) and
  anything with a `Blueprint` and a `BlueprintTransform` (references to
  world parts, layers, objects, prefabs), the transform composed on the way
  down; references flagged `Excluded` are not followed, nor effects,
  vehicles, soldiers, sound or logic;
- `StaticModelEntityData`: its mesh, at its own transform;
- `StaticModelGroupEntityData`: each member's mesh at each copy. A member's
  copies are in its `InstanceTransforms` when they are there; for most they
  are not, and they come from the group's collision (`legacyhavok`).

The game mode's own sub-level (the largest conquest one there is) is walked
too, for what that mode adds to the map.

Detail
------
With `kinds` a mesh that stands about often enough is kept as itself, in the
game's own levels of detail (`legacykinds`), and the rest is melted together:
every melted mesh starts at its finest level of detail; while the triangles
of all copies exceed the budget, the mesh whose copies cost most drops one
level. If the coarsest levels still do not fit, the smallest meshes are left
out, smallest first. The terrain (`legacyterrain`) is two grids: the play area - the
placed copies' extent and a margin - at up to `FINE` samples a side, and the
whole square around it coarser, with the play area cut out of it.

Parts carry flat colours by what the mesh's path says it is (the names
`frostbitelevel.category` gives), and the ground its colour map where the
game has one (Battlefield 1) or a tint by slope, baked into a texture with
`textures` (`baked_colour_map`). Backdrop terrain is ground (`legacy_category`).

Left out: pictures on cards (`frostbitelevel.is_card`, `CARD_NAME`), a
backdrop's upright skirts (`card_faces`), and what lies beyond reach of the
play area and the heightfield (`frostbitelevel.REACH`). Every part's name ends in
` @<game>/<level>` (`ground:terrain @battlefield-1/MP_Amiens`), which is how
the viewer knows the map; the file's `asset.extras` say the same.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from .frostbite import UnsupportedFrostbite
from .frostbitelevel import (BACKDROP_PART, BACKDROP_SIDE, CARD_NAME, CINEMATIC, COLOURS, EFFECTS, LARGEST, LIGHTING,
                             card_faces, category, is_card, play_rect, reach_rect, within)
from .legacytexture import COLOUR_NAME, NOT_COLOUR
from .legacy import LegacyInstall, open_install
from .legacyebx import Import, Partition, Ref, partition_guid, read_partition

MESHSET = 0x49B156D4

#: Reference types whose blueprints are not scenery.
NOT_SCENERY = re.compile(
    r"^(Effect|Sound|Vehicle|Character|Soldier|Logic|VisualEnvironment|Camera|UI|Light|"
    r"Interactive|Spawn|AlternateSpawn|Ant|Gameplay|Squad|Player|Weapon|Projectile)",
)

#: Meshes that are not the map's surfaces: front-end and calibration
#: scenery, cloud cards and sky domes, heat-haze planes, objective lights.
NOT_SURFACE = re.compile(
    r"(^|/)levels/frontend/|(^|/)ui_|calibration|cloud|skydome|sky_dome|heatplane|heathaze|"
    r"capturelight|bomblight|lightshaft|godray",
    re.I,
)

#: Backdrop scenery: distant terrain, ground and mountains round the play area, by the mesh's name.
BACKDROP = re.compile(r"backdrop|(^|_)bd_|vista", re.I)
#: Backdrop terrain, drawn as ground (`frostbitelevel.BACKDROP_PART`).
BACKDROP_TERRAIN = re.compile(r"terrain|ground|mountain|landscape", re.I)
#: The terrain surface maps every level shares.
SHARED_TERRAIN = "objects/_commontextures/terrain/"
#: Maps under a terrain folder that are not a surface's colour.
SURFACE_NOT = re.compile(r"meshscattering|distance|backdrop|water|road|decal|mask|billboard|leaves|plants|shrub|tree",
                         re.I)

#: A sub-level's names as the game modes call them; the first found is walked.
MODE_SUBLEVELS = ("conquestlarge0", "conquestlarge", "conquest0", "conquest", "conquestlarge1")

#: The terrain: samples a side for the play area and for the whole square.
FINE = 768
COARSE = 384
#: Metres added round the placed copies' extent for the fine terrain.
MARGIN = 150.0

#: Default triangle budget for the placed meshes.
BUDGET = 3_000_000


def _matrix(values) -> np.ndarray:
    m = np.asarray(values, np.float64).reshape(4, 4).copy()
    m[:, 3] = (0, 0, 0, 1)
    return m


@dataclass
class Placed:
    #: Mesh partition name -> list of (4, 4) row-vector transforms.
    meshes: dict[str, list[np.ndarray]] = field(default_factory=dict)
    groups: int = 0
    group_copies: int = 0
    group_missing: int = 0
    notes: list[str] = field(default_factory=list)

    def add(self, mesh: str, rows) -> None:
        self.meshes.setdefault(mesh, []).extend(np.asarray(rows).reshape(-1, 4, 4))


class World:
    """A level's partitions, by name and by GUID, read as they are needed."""

    def __init__(self, install: LegacyInstall, level: str):
        self.install = install
        self.level = install.open_level(level)
        self._parts: dict[str, Partition | None] = {}
        self._names: dict[bytes, str] | None = None
        self._guids: dict[str, dict[bytes, object]] = {}

    def partition(self, name: str) -> Partition | None:
        key = name.lower()
        if key not in self._parts:
            entry = self.level.ebx.get(key)
            part = None
            if entry is not None:
                try:
                    part = read_partition(self.install.payload(entry), key)
                except (UnsupportedFrostbite, ValueError, IndexError, KeyError, OSError):
                    part = None
            self._parts[key] = part
        return self._parts[key]

    def name_of(self, guid: bytes) -> str | None:
        if self._names is None:
            self._names = {}
            for name, entry in self.level.ebx.items():
                try:
                    head = partition_guid(self.install.payload(entry))
                except (UnsupportedFrostbite, OSError, ValueError):
                    continue
                self._names.setdefault(head, name)
        return self._names.get(guid)

    def resolve(self, part: Partition, value):
        """(partition, instance) a pointer leads to, or None."""
        if isinstance(value, Ref):
            return part, part.instances[value.index]
        if isinstance(value, Import):
            name = self.name_of(value.partition)
            other = self.partition(name) if name else None
            if other is None:
                return None
            table = self._guids.get(name)
            if table is None:
                table = self._guids[name] = {i.guid: i for i in other.instances if i.guid}
            inst = table.get(value.instance)
            return (other, inst) if inst is not None else None
        return None


def _asset_name(world: World, part: Partition, value) -> str | None:
    found = world.resolve(part, value)
    if found is None:
        return None
    name = found[1].get("Name")
    return name.lower() if isinstance(name, str) else None


def _havok_name(world: World, part: Partition, smg) -> str | None:
    """The group's havok asset, found within a few pointers of the group."""
    seen = set()
    queue = [(part, smg, 0)]
    while queue:
        p, inst, depth = queue.pop(0)
        if id(inst) in seen or depth > 3:
            continue
        seen.add(id(inst))
        if inst.type == "GroupHavokAsset" and isinstance(inst.get("Name"), str):
            return inst["Name"].lower()
        for key, value in inst.fields.items():
            items = value if isinstance(value, list) else [value]
            for item in items:
                if isinstance(item, (Ref, Import)):
                    got = world.resolve(p, item)
                    if got:
                        queue.append((got[0], got[1], depth + 1))
    return None


def _group(world: World, part: Partition, smg, parent: np.ndarray, placed: Placed) -> None:
    from .legacyhavok import compounds, member_transforms

    members = smg.get("MemberDatas") or []
    own = smg.get("Transform")
    base = _matrix(own) @ parent if own is not None and len(own) == 16 else parent
    havok = None
    placed.groups += 1
    for k, member in enumerate(members):
        mesh = _asset_name(world, part, member.get("MeshAsset"))
        if mesh is None:
            got = world.resolve(part, member.get("MemberType"))
            if got:
                mesh = _asset_name(world, got[0], got[1].get("Mesh"))
        count = int(member.get("InstanceCount", 0) or 0)
        rows = member.get("InstanceTransforms")
        if isinstance(rows, np.ndarray) and len(rows) == count and count:
            transforms = rows.reshape(-1, 4, 4).astype(np.float64)
            transforms[:, :, 3] = (0, 0, 0, 1)
        else:
            if havok is None:
                name = _havok_name(world, part, smg)
                entry = world.level.res.get(name) if name else None
                try:
                    found = compounds(world.install.payload(entry), name) if entry else None
                    havok = member_transforms(members, found) if found else []
                except UnsupportedFrostbite as exc:
                    placed.notes.append(f"{part_name(part)}: {exc}")
                    havok = []
            transforms = havok[k] if k < len(havok) else np.zeros((0, 4, 4))
        placed.group_copies += count
        placed.group_missing += count - len(transforms)
        if mesh and len(transforms):
            placed.add(mesh, transforms @ base)


def part_name(part: Partition) -> str:
    return getattr(part, "name", "") or part.guid.hex()


def walk(world: World, root_name: str) -> Placed:
    placed = Placed()
    visited: set[tuple[int, int]] = set()

    def visit(part: Partition, inst, parent: np.ndarray, depth: int) -> None:
        if inst is None or depth > 40:
            return
        key = (id(inst), hash(parent.round(3).tobytes()))
        if key in visited:
            return
        visited.add(key)
        t = inst.type
        if t == "StaticModelGroupEntityData":
            _group(world, part, inst, parent, placed)
            return
        if t == "StaticModelEntityData":
            mesh = _asset_name(world, part, inst.get("Mesh"))
            own = inst.get("Transform")
            m = _matrix(own) @ parent if own is not None and len(own) == 16 else parent
            if mesh:
                placed.add(mesh, m)
            return
        if t == "SubWorldReferenceObjectData":
            if inst.get("IsWin32SubLevel", True) is False or not inst.get("BundleName"):
                return
            sub = world.partition(inst["BundleName"])
            if sub is not None and sub.instances:
                visit(sub, sub.primary, _matrix(inst["BlueprintTransform"]) @ parent, depth + 1)
            return
        if t.endswith("ReferenceObjectData") and "Blueprint" in inst.fields:
            if inst.get("Excluded") or NOT_SCENERY.match(t):
                return
            got = world.resolve(part, inst.get("Blueprint"))
            if got:
                transform = inst.get("BlueprintTransform")
                m = _matrix(transform) @ parent if transform is not None else parent
                visit(got[0], got[1], m, depth + 1)
            return
        if NOT_SCENERY.match(t):
            return
        for name in ("Object",):
            if isinstance(inst.get(name), (Ref, Import)):
                got = world.resolve(part, inst[name])
                if got:
                    visit(got[0], got[1], parent, depth + 1)
        objects = inst.get("Objects")
        if isinstance(objects, list):
            for item in objects:
                got = world.resolve(part, item)
                if got:
                    visit(got[0], got[1], parent, depth + 1)

    prefix = root_name.rsplit("/", 1)[0] + "/"
    root = world.partition(root_name)
    if root is None:
        raise UnsupportedFrostbite(f"the level partition {root_name} does not read")
    identity = np.eye(4)
    visit(root, root.primary, identity, 0)
    for mode in MODE_SUBLEVELS:
        sub = world.partition(prefix + mode)
        if sub is not None and sub.instances:
            visit(sub, sub.primary, identity, 0)
            placed.notes.append(f"mode sub-level {mode}")
            break
    return placed


def level_root(world: World) -> str:
    """
    The level's own partition (its `LevelData`): `<folder>/<name>`, where the
    folder is the one the table sits in and the name the table's
    (`levels/mp/mp_prison/mp_prison`; an expansion level's folder can be
    named otherwise than its table, `.../mp_subway/xp0_metro`).
    """
    name = str(world.level.name).lower()
    folder = world.level.toc.parent.name.lower()
    for candidate in sorted(world.level.ebx):
        parts = candidate.split("/")
        if len(parts) >= 3 and "levels" in parts and parts[-2] == folder and parts[-1] in (name, folder):
            return candidate
    raise UnsupportedFrostbite(f"no level partition named {world.level.name}")


# ---------------------------------------------------------------------------
# Meshes


@dataclass
class MeshInfo:
    name: str
    mesh: object
    res: bytes
    meta: bytes
    #: Drawn triangles per level of detail.
    triangles: list[int]


def _load_meshes(world: World, names, report) -> dict[str, MeshInfo]:
    from .legacymesh import read_meshset

    out = {}
    for name in names:
        entry = world.level.res.get(name)
        if entry is None or entry.res_type != MESHSET:
            report["no mesh res"] = report.get("no mesh res", 0) + 1
            continue
        try:
            res = world.install.payload(entry)
            mesh = read_meshset(res, world.install.generation, name)
        except (UnsupportedFrostbite, ValueError, IndexError) as exc:
            report[f"unread mesh: {str(exc)[-50:]}"] = report.get(f"unread mesh: {str(exc)[-50:]}", 0) + 1
            continue
        size = np.abs(mesh.high - mesh.low).max()
        if not np.isfinite(size) or size > LARGEST:
            report["mesh box too large"] = report.get("mesh box too large", 0) + 1
            continue
        out[name] = MeshInfo(name, mesh, res, entry.res_meta, [lod.triangles for lod in mesh.lods])
    return out


def _choose(meshes: dict[str, MeshInfo], copies: dict[str, int], budget: int) -> dict[str, int]:
    level = {n: 0 for n in meshes}
    total = sum(meshes[n].triangles[0] * copies[n] for n in meshes)
    import heapq

    heap = [(-meshes[n].triangles[0] * copies[n], n) for n in meshes]
    heapq.heapify(heap)
    while total > budget and heap:
        cost, n = heapq.heappop(heap)
        info = meshes[n]
        if level[n] + 1 >= len(info.triangles):
            continue
        before = info.triangles[level[n]] * copies[n]
        level[n] += 1
        after = info.triangles[level[n]] * copies[n]
        total += after - before
        heapq.heappush(heap, (-after, n))
    # Still over: the smallest meshes go first; a heatmap's context is the
    # buildings and the ground, not the cans on a table.
    if total > budget:
        for n in sorted(meshes, key=lambda n: float(np.linalg.norm(meshes[n].mesh.high - meshes[n].mesh.low))):
            if total <= budget:
                break
            total -= meshes[n].triangles[level[n]] * copies[n]
            level[n] = -1
    return level


def _geometry(world: World, info: MeshInfo, index: int, chunks):
    from .frostbitemesh import decode_sections
    from .legacymesh import INLINE_ALIGN, inline_buffers

    gen = world.install.generation
    lod = info.mesh.lods[index]
    if lod.chunk == bytes(16):
        buffers = inline_buffers(info.mesh, info.res, info.meta, INLINE_ALIGN.get(gen, 1)).get(index)
    elif lod.chunk in world.level.chunks:
        buffers = world.install.payload(world.level.chunks[lod.chunk])
    else:
        buffers = chunks.get(lod.chunk)
        if buffers is None:
            elsewhere = world.install.any_chunk(lod.chunk)
            if elsewhere is not None:
                try:
                    buffers = world.install.payload(elsewhere)
                except UnsupportedFrostbite:
                    buffers = None
    if buffers is None:
        raise UnsupportedFrostbite("its buffers are in no chunk the install has")
    return decode_sections(lod, buffers, info.name, inline=gen in INLINE_ALIGN)


# ---------------------------------------------------------------------------
# Terrain


def _grid_faces(rows: int, cols: int, valid: np.ndarray) -> np.ndarray:
    """Two triangles per grid cell whose four corners are all valid."""
    r, c = np.meshgrid(np.arange(rows - 1), np.arange(cols - 1), indexing="ij")
    a = r * cols + c
    ok = valid[:-1, :-1] & valid[1:, :-1] & valid[:-1, 1:] & valid[1:, 1:]
    a = a[ok]
    b, d, e = a + 1, a + cols, a + cols + 1
    return np.concatenate([np.stack([a, d, b], 1), np.stack([b, d, e], 1)])


def _resample(grid: np.ndarray, factor: int) -> np.ndarray:
    return grid[::factor, ::factor]


#: The colour of steep ground where the game gives none.
ROCK = (0.47, 0.46, 0.44)
#: The largest side of the ground's colour baked from its slope (pixels), for a terrain without a colour map.
BAKED_SIDE = 2048


def _slope_tint(normals_y: np.ndarray, base=None) -> np.ndarray:
    """The ground's colour by its slope: `base` (the terrain's colour) on the flat, rock on the steep."""
    base = np.array(COLOURS["ground:terrain"] if base is None else base, np.float32)
    rock = np.array(ROCK, np.float32)
    steep = np.clip((0.85 - normals_y) / 0.3, 0, 1)[..., None]
    return base * (1 - steep) + rock * steep


def _ground_colours(points: np.ndarray, normals_y: np.ndarray, colour_map, base=None) -> np.ndarray:
    out = _slope_tint(normals_y, base)
    if colour_map is not None:
        from .legacyterrain import height_at

        rgb, x0, z0, spacing = colour_map
        cols = []
        for ch in range(3):
            cols.append(height_at(rgb[:, :, ch].astype(np.float32), x0, z0, spacing, points[:, 0], points[:, 2]))
        sampled = np.stack(cols, 1) / 255.0
        have = np.isfinite(sampled).all(1)
        out[have] = sampled[have]
    return out.astype(np.float32)


def _normals_y(heights: np.ndarray, spacing: float) -> np.ndarray:
    gz, gx = np.gradient(np.nan_to_num(heights, nan=np.nanmean(heights)), spacing)
    return 1.0 / np.sqrt(1 + gx * gx + gz * gz)


def baked_colour_map(heights: np.ndarray, x0: float, z0: float, spacing: float, base=None,
                     largest: int = BAKED_SIDE):
    """
    The ground's slope tint (`_slope_tint`) as a colour map over the heightfield, `(rgb, x0, z0, spacing)` as
    `legacyterrain.read_colormap` gives one, no more than `largest` texels a side: for a terrain whose game keeps no
    colour map (Battlefield 4), so that its ground is drawn as a texture like the others'. Drawn by its vertex
    colours alone, the viewer showed such ground white.
    """
    step = max(1, int(np.ceil(max(heights.shape) / largest)))
    # Every step-th sample and the last, so that the map reaches the heightfield's far edges.
    rows = np.minimum(np.arange(-(-(heights.shape[0] - 1) // step) + 1) * step, heights.shape[0] - 1)
    cols = np.minimum(np.arange(-(-(heights.shape[1] - 1) // step) + 1) * step, heights.shape[1] - 1)
    grid = heights[np.ix_(rows, cols)]
    s = spacing * step
    rgb = _slope_tint(_normals_y(grid, s), base)
    rgb = np.clip(np.round(rgb * 255), 0, 255).astype(np.uint8)
    # Texel (r, c) is where sample (r x step, c x step) is, as `terrain` lays a colour map on the ground.
    return np.ascontiguousarray(rgb), x0, z0, s


def _laid_ground(install, level: str, files, heights, x0, z0, spacing, flat_colour, report):
    """The ground's picture and the words for it: the game's colour map, else its layers by their masks (`legacyground`;
    Battlefield 4 has both, its map tints the layers), with the roads and marks on it. None and the reason when the
    files hold neither."""
    from . import legacyground
    from .legacyterrain import is_tint, read_colormap, tinted, without_paints

    try:
        ground = legacyground.Ground(install, level, files) if files is not None else None
    except (UnsupportedFrostbite, ValueError, IndexError, KeyError, OSError) as exc:
        report["ground layers"] = f"not read ({exc})"
        ground = None
    if ground is not None and ground.notes:
        report["ground layers"] = "; ".join(ground.notes)
    layers = None
    if ground is not None and ground.layered:
        layers = ground.picture(baked_colour_map(heights, x0, z0, spacing, flat_colour), (heights, x0, z0, spacing))
    try:
        colour_map = read_colormap(install, level, max_size=4096, under=layers)
    except (UnsupportedFrostbite, ValueError, IndexError):
        colour_map = None
    said = []
    tint = colour_map is not None and install.generation == "bf4"
    if colour_map is not None and layers is not None and install.generation in ("bf1", "bfv"):
        colour_map = without_paints(colour_map, layers)
        tint = is_tint(colour_map[0])
    if tint:
        picture = tinted(layers or baked_colour_map(heights, x0, z0, spacing, flat_colour), colour_map)
        said += (["layers"] if layers else []) + ["colour map"]
    elif colour_map is not None:
        rgb, mx, mz, step = colour_map
        picture = (rgb, mx + step / 2, mz + step / 2, step)
        said.append("colour map")
    elif layers is not None:
        picture = layers
        said.append("layers")
    else:
        picture = None
    if ground is not None and ground.decals is not None:
        if picture is None:
            picture = baked_colour_map(heights, x0, z0, spacing, flat_colour)
        marked = ground.with_marks(picture)
        if marked is not picture:
            picture = marked
            said.append("roads")
        elif not said:
            picture = None
    return picture, " and ".join(said)


def terrain(install, level: str, play: tuple[float, float, float, float] | None, report, textured: bool = False,
            flat_colour=None, files=None):
    """(points, faces, colours, heightfield, painted) of the ground, or None when the level has no terrain.
    `painted` is None, or with `textured` (image, uvs, faces inside the map): the colour map as one texture over the
    ground, the faces whose corners all lie on it; a terrain without a colour map gets its slope tint baked into one
    (`baked_colour_map`). `flat_colour`: the colour of its flat ground (default `COLOURS`). `files`: the level's
    files, for the layers and roads of its ground."""
    from .legacyterrain import read_heightfield

    try:
        heights, x0, z0, spacing = read_heightfield(install, level, max_size=4096)
    except UnsupportedFrostbite as exc:
        report["terrain"] = f"none ({exc})"
        return None
    colour_map, looks = _laid_ground(install, level, files, heights, x0, z0, spacing, flat_colour, report)
    rows, cols = heights.shape
    pieces = []
    # The whole square, coarse.
    # The play area's step first, then the whole square's as a multiple of
    # it, so the fine grid's edge lies on the coarse grid's lines.
    fine_step = 1
    if play is not None:
        extent = max(play[2] - play[0], play[3] - play[1]) / spacing
        fine_step = max(1, int(np.ceil(extent / FINE)))
    step = max(1, int(np.ceil(max(rows, cols) / COARSE)))
    step = max(fine_step, int(np.ceil(step / fine_step)) * fine_step)
    coarse = _resample(heights, step)
    cr, cc = coarse.shape
    cs = spacing * step
    valid = np.isfinite(coarse)
    cut = None
    if play is not None:
        ax0, az0, ax1, az1 = play
        c0, c1 = int(np.floor((ax0 - x0) / cs)), int(np.ceil((ax1 - x0) / cs))
        r0, r1 = int(np.floor((az0 - z0) / cs)), int(np.ceil((az1 - z0) / cs))
        c0, r0 = max(c0, 0), max(r0, 0)
        c1, r1 = min(c1, cc - 1), min(r1, cr - 1)
        if c1 > c0 and r1 > r0:
            cut = (r0, r1, c0, c1)
    xs = x0 + np.arange(cc) * cs
    zs = z0 + np.arange(cr) * cs
    gx, gz = np.meshgrid(xs, zs)
    faces = _grid_faces(cr, cc, valid)
    if cut is not None:
        r0, r1, c0, c1 = cut
        fr = (faces[:, 0] // cc)
        fc = (faces[:, 0] % cc)
        inside = (fr >= r0) & (fr < r1) & (fc >= c0) & (fc < c1)
        faces = faces[~inside]
    pts = np.stack([gx.ravel(), np.nan_to_num(coarse).ravel(), gz.ravel()], 1)
    pieces.append((pts, faces, _normals_y(coarse, cs).ravel()))
    detail = f"{cr}x{cc} at {cs:g} m"
    if cut is not None:
        r0, r1, c0, c1 = cut
        fr0, fr1, fc0, fc1 = r0 * step, r1 * step, c0 * step, c1 * step
        sub = heights[fr0 : fr1 + 1 : fine_step, fc0 : fc1 + 1 : fine_step]
        sr, sc = sub.shape
        fs = spacing * fine_step
        gx, gz = np.meshgrid(x0 + fc0 * spacing + np.arange(sc) * fs, z0 + fr0 * spacing + np.arange(sr) * fs)
        pts = np.stack([gx.ravel(), np.nan_to_num(sub).ravel(), gz.ravel()], 1)
        pieces.append((pts, _grid_faces(sr, sc, np.isfinite(sub)), _normals_y(sub, fs).ravel()))
        detail += f", play area {sr}x{sc} at {fs:g} m"
    points, faces_all, ny = [], [], []
    base = 0
    for pts, f, n in pieces:
        used, local = np.unique(f, return_inverse=True)
        points.append(pts[used])
        faces_all.append(local.reshape(-1, 3) + base)
        ny.append(n[used])
        base += len(used)
    points = np.concatenate(points).astype(np.float32)
    colours = _ground_colours(points, np.concatenate(ny), colour_map, flat_colour)
    report["terrain"] = detail + (f", {looks}" if colour_map is not None else ", tinted by slope")
    faces_all = np.concatenate(faces_all)
    painted = None
    if textured and colour_map is None:
        colour_map = baked_colour_map(heights, x0, z0, spacing, flat_colour)
        report["terrain"] += " (baked)"
    if textured and colour_map is not None:
        rgb, mx0, mz0, mspacing = colour_map
        h, w = rgb.shape[:2]
        u = ((points[:, 0] - mx0) / mspacing + 0.5) / w
        v = ((points[:, 2] - mz0) / mspacing + 0.5) / h
        on = (u >= 0) & (u <= 1) & (v >= 0) & (v <= 1)
        inside = on[faces_all].all(1)
        if inside.any():
            painted = (np.ascontiguousarray(rgb[..., :3], np.uint8), np.stack([u, v], 1).astype(np.float32), inside)
            report["terrain"] += " as a texture"
    return points, faces_all, colours, (heights, x0, z0, spacing), painted


# ---------------------------------------------------------------------------
# The whole level


@dataclass
class LegacyLevelModel:
    name: str
    points: list = field(default_factory=list)
    colours: list = field(default_factory=list)
    uvs: list = field(default_factory=list)
    parts: dict[str, list] = field(default_factory=dict)
    count: int = 0
    report: dict = field(default_factory=dict)
    heightfield: tuple | None = None
    #: Part name -> its colour map (8-bit RGB, or RGBA when its alpha cuts it out), for textured parts.
    textures: dict[str, np.ndarray] = field(default_factory=dict)
    #: The meshes kept as themselves (`legacykinds.LegacyKind`), beside the melted parts.
    kinds: list = field(default_factory=list)

    def add(self, part: str, points: np.ndarray, faces: np.ndarray, colour, uvs: np.ndarray | None = None) -> None:
        self.points.append(points.astype(np.float32))
        c = np.empty((len(points), 3), np.float32)
        c[:] = colour
        self.colours.append(c if np.ndim(colour) == 1 else colour.astype(np.float32))
        self.uvs.append(np.zeros((len(points), 2), np.float32) if uvs is None else np.asarray(uvs, np.float32))
        self.parts.setdefault(part, []).append(faces + self.count)
        self.count += len(points)

    def triangles(self) -> int:
        return sum(len(f) for faces in self.parts.values() for f in faces)

    def keep_within(self, rect: tuple[float, float, float, float]) -> int:
        """Leave out the triangles not inside `rect` (x and z; `frostbitelevel.within`) and the points no triangle
        uses; the number of triangles left out."""
        if not self.points:
            return 0
        points = np.concatenate(self.points)
        dropped = 0
        for name in list(self.parts):
            faces = np.concatenate(self.parts[name])
            inside = within(points, faces, rect)
            dropped += int((~inside).sum())
            if inside.all():
                self.parts[name] = [faces]
            elif inside.any():
                self.parts[name] = [faces[inside]]
            else:
                del self.parts[name]
                self.textures.pop(name, None)
        if not dropped:
            return 0
        used = np.zeros(len(points), bool)
        for faces in self.parts.values():
            used[faces[0].ravel()] = True
        remap = np.cumsum(used) - 1
        self.points = [points[used]]
        self.colours = [np.concatenate(self.colours)[used]]
        self.uvs = [np.concatenate(self.uvs)[used]]
        self.parts = {name: [remap[faces[0]]] for name, faces in self.parts.items()}
        self.count = int(used.sum())
        return dropped


def build_legacy_level(install: str | Path | LegacyInstall, level: str, budget: int = BUDGET, log=print,
                       textures: int = 0, kinds: bool = False) -> LegacyLevelModel:
    """The level's placed meshes and terrain. `textures`: the largest side of the surfaces' colour maps, in pixels
    (0: flat colours by kind); with it the ground takes the game's colour map as one texture where it has one.
    `kinds`: meshes kept as themselves in the game's own levels of detail (`legacykinds`), not all melted."""
    from . import legacykinds
    from .frostbitelevel import place
    from .legacyterrain import chunk_table

    game = install if isinstance(install, LegacyInstall) else open_install(install)
    world = World(game, level)
    root_name = level_root(world)
    root = world.partition(root_name)
    # The table's name, in the level's own spelling where that is the same name.
    own = str(root.primary.get("Name") or "").replace("\\", "/").rsplit("/", 1)[-1] if root else ""
    display = own if own.lower() == str(world.level.name).lower() else str(world.level.name)
    model = LegacyLevelModel(display)
    report = model.report
    placed = walk(world, root_name)
    keep = {n: v for n, v in placed.meshes.items()
            if not (EFFECTS.search(n) or CINEMATIC.search(n) or LIGHTING.search(n) or NOT_SURFACE.search(n)
                    or CARD_NAME.search(n.rsplit("/", 1)[-1]))}
    report["placed meshes"] = len(keep)
    report["placed copies"] = sum(len(v) for v in keep.values())
    report["group copies"] = f"{placed.group_copies - placed.group_missing} of {placed.group_copies} in {placed.groups} groups"
    for note in placed.notes[:20]:
        log(f"  note: {note}")
    meshes = _load_meshes(world, keep, report)
    # Copies with a vanishing scale are not drawn.
    copies = {}
    for n in meshes:
        rows = np.array(keep[n])
        det = np.abs(np.linalg.det(rows[:, :3, :3]))
        keep[n] = rows[det > 1e-6]
        copies[n] = len(keep[n])
    own: dict[str, int] = {}
    if kinds:
        parts = {n: legacy_category(n, [s.material for s in info.mesh.lods[0].sections]) for n, info in meshes.items()}
        own = legacykinds.own_meshes({n: (copies[n], info.triangles) for n, info in meshes.items()
                                      if copies[n] and legacykinds.may_be_kept(parts[n])}, budget)
        budget = max(budget - sum(sum(meshes[n].triangles[i:]) for n, i in own.items()), budget // 4)
    runs = legacykinds.lod_runs(world, own) if own else {}
    chosen = {**_choose({n: i for n, i in meshes.items() if n not in own}, copies, budget), **own}
    chunks = chunk_table(game)
    looks = LevelLooks(world, textures) if textures else None
    # The colour of the flat ground, from the terrain's surface maps: for a terrain without a colour map and the
    # backdrop terrain without one of its own.
    ground_colour = looks.ground_colour(root_name) if looks is not None else None
    origins = []

    def pieces(n: str, info: MeshInfo, index: int, sections, part: str, colour) -> list:
        """What one level of detail of a mesh draws, by the colour map (None: flat, in the part's colour)."""
        groups: dict = {}
        far: set = set()
        for s in sections:
            section = info.mesh.lods[index].sections[s.index]
            # A house shell's graph draws each triangle from an array slice of its own (`legacyhouse`).
            split = looks.house(n, section, s) if looks else None
            for texture, faces in split or ():
                groups.setdefault(texture, []).append((replace(s, faces=faces), s.uvs))
            if split:
                continue
            texture, uv = looks.section(n, section, s) if looks else (None, None)
            groups.setdefault(texture, []).append((s, uv))
            if looks and looks.far_graph(n, section):
                far.add(texture)
        out = []
        for texture, members in groups.items():
            faces, base = [], 0
            for s, _uv in members:
                faces.append(s.faces + base)
                base += len(s.positions)
            piece = legacykinds.KindPiece(np.concatenate([s.positions for s, _uv in members]), np.concatenate(faces), colour)
            if texture is not None:
                piece.texture = f"{part} t_{texture.rsplit('/', 1)[-1]}"
                piece.uvs = np.concatenate([uv for _s, uv in members])
                model.textures[piece.texture] = looks.images[texture]
            piece.far = texture in far
            out.append(piece)
        return out

    for n, info in sorted(meshes.items()):
        if not copies[n]:
            continue
        index = chosen[n]
        if index < 0:
            report["left out for the budget"] = report.get("left out for the budget", 0) + 1
            continue
        while True:
            try:
                sections = _geometry(world, info, index, chunks)
                break
            except UnsupportedFrostbite as exc:
                if index + 1 < len(info.mesh.lods):
                    index += 1
                    continue
                report[f"unread: {str(exc)[-60:]}"] = report.get(f"unread: {str(exc)[-60:]}", 0) + 1
                sections = []
                break
        if not sections:
            continue
        rows = keep[n]
        biggest = rows[np.argmax(np.abs(np.linalg.det(rows[:, :3, :3])))][None]
        if _card(sections, biggest):
            report["pictures on cards left out"] = report.get("pictures on cards left out", 0) + 1
            continue
        origins.append(rows[:, 3, :3])
        part = legacy_category(n, [s.material for s in sections])
        colour = np.array(COLOURS.get(part, COLOURS["structure:props"]), np.float32)
        if part == BACKDROP_PART and ground_colour is not None:
            colour = np.array(ground_colour, np.float32)
        if n in own:
            levels, indices = [pieces(n, info, index, sections, part, colour)], [index]
            for coarser in range(index + 1, len(info.mesh.lods)):
                try:
                    sections = _geometry(world, info, coarser, chunks)
                except UnsupportedFrostbite:
                    continue
                if sections:
                    levels.append(pieces(n, info, coarser, sections, part, colour))
                    indices.append(coarser)
            distances, drawn = legacykinds.fit_distances(runs.get(n), indices)
            levels = levels[:drawn]
            legacykinds.match_far(levels)
            model.kinds.append(legacykinds.LegacyKind(n, part, levels, rows, distances))
            continue
        flip = np.linalg.det(rows[:, :3, :3]) < 0
        for piece in pieces(n, info, index, sections, part, colour):
            pts, faces = piece.points, piece.faces
            world_pts = place(pts, rows)
            k = len(pts)
            all_faces = (faces[None, :, :] + (np.arange(len(rows)) * k)[:, None, None]).reshape(-1, 3)
            # A mirrored copy (negative determinant) turns its triangles over.
            if flip.any():
                per = len(faces)
                mask = np.repeat(flip, per)
                all_faces[mask] = all_faces[mask][:, ::-1]
            if part == BACKDROP_PART:
                skirts = card_faces(world_pts, all_faces)
                if skirts.any():
                    report["backdrop skirts left out"] = report.get("backdrop skirts left out", 0) + int(skirts.sum())
                    all_faces = all_faces[~skirts]
            if piece.texture is None:
                model.add(part, world_pts, all_faces, colour)
                continue
            model.add(piece.texture, world_pts, all_faces, colour, np.tile(piece.uvs, (len(rows), 1)))
    play = play_rect(np.concatenate(origins), MARGIN) if origins else None
    ground = terrain(game, level, play, report, textured=bool(textures), flat_colour=ground_colour,
                     files=world.level)
    if ground is not None:
        points, faces, colours, heightfield, painted = ground
        if painted is None:
            model.add("ground:terrain", points, faces, colours)
        else:
            image, uvs, inside = painted
            model.textures["ground:terrain"] = image
            model.add("ground:terrain", points, faces[inside], colours, uvs)
            if (~inside).any():
                model.add("ground:terrain outside the colour map", points, faces[~inside], colours)
        model.heightfield = heightfield
    # Far scenery and stray copies: kept within reach of the play area and the heightfield (`REACH`).
    area = play
    if ground is not None:
        # Where the heightfield has heights: its square can be twice as wide as its terrain.
        heights, hx0, hz0, hs = ground[3]
        rows = np.flatnonzero(np.isfinite(heights).any(axis=1))
        cols = np.flatnonzero(np.isfinite(heights).any(axis=0))
        square = (hx0 + cols[0] * hs, hz0 + rows[0] * hs, hx0 + cols[-1] * hs, hz0 + rows[-1] * hs)
        area = square if area is None else (min(area[0], square[0]), min(area[1], square[1]),
                                            max(area[2], square[2]), max(area[3], square[3]))
    if area is not None:
        dropped = model.keep_within(reach_rect(area)) + legacykinds.keep_kinds_within(model.kinds, reach_rect(area))
        if dropped:
            report["triangles beyond reach of the play area"] = dropped
    if looks is not None:
        # Ground drawn without a colour map is drawn in its colour through a texture of that colour: untextured
        # ground the viewer shades white.
        for name in model.parts:
            if name.startswith("ground") and name not in model.textures:
                faces = model.parts[name][0] if len(model.parts[name]) == 1 else np.concatenate(model.parts[name])
                colours = np.concatenate(model.colours)
                mean = colours[np.unique(faces)].mean(axis=0) if len(faces) else np.array(COLOURS["ground:terrain"])
                model.textures[name] = np.full((4, 4, 3), np.clip(np.round(mean * 255), 0, 255), np.uint8)
    if looks is not None:
        report["textured sections"] = f"{looks.textured} of {looks.textured + looks.flat}"
        report["colour maps"] = sum(1 for v in looks.images.values() if v is not None)
    report["triangles"] = model.triangles()
    return model


def legacy_category(mesh: str, materials: list[str]) -> str:
    """`frostbitelevel.category`, and backdrop terrain by its mesh's name (`BACKDROP`, `BACKDROP_TERRAIN`): the
    distant ground and mountains round the play area are ground."""
    tail = mesh.rsplit("/", 1)[-1]
    if BACKDROP.search(tail) and BACKDROP_TERRAIN.search(tail):
        return BACKDROP_PART
    return category(mesh, materials)


def _card(sections, rows: np.ndarray) -> bool:
    """Whether a mesh's sections, placed at `rows`, are pictures on cards (`frostbitelevel.is_card`)."""
    from .frostbitelevel import place

    points, faces, base = [], [], 0
    for s in sections:
        points.append(s.positions)
        faces.append(s.faces + base)
        base += len(s.positions)
    return is_card(place(np.concatenate(points), rows), np.concatenate(faces))


def write_legacy_level(model: LegacyLevelModel, out: str | Path, game: str) -> Path:
    from heat3d_gamefiles.glb import Part, write_glb

    if not model.parts:
        raise UnsupportedFrostbite("nothing was placed and there is no terrain")
    parts = []
    for name in sorted(model.parts, key=lambda n: (not n.startswith("ground"), n)):
        # The game and level ride on every part's name, so a viewer can tell
        # which map a loaded model is (`structure:buildings @battlefield-4/MP_Prison`).
        image = model.textures.get(name)
        parts.append(Part(name=f"{name} @{game}/{model.name}", faces=np.concatenate(model.parts[name]), texture=image,
                          alpha_cutoff=0.5 if image is not None and image.shape[2] == 4 else None))
    textured = bool(model.textures)
    path = write_glb(
        out,
        np.concatenate(model.points),
        parts=parts,
        colours=np.concatenate(model.colours),
        uvs=np.concatenate(model.uvs) if textured else None,
        repeat=textured,
        extras={"game": game, "level": model.name, "source": "heat3d-battlefield-maps"},
    )
    from . import legacykinds, lodsteps

    legacykinds.write(path, model, model.name)
    lodsteps.add(path)
    return path


class LevelLooks:
    """The colour maps of a level's placed meshes (see `legacytexture`): a section's material is its mesh asset's
    at the section's index, its colour map the one the level's variation databases or its shader name. A map that
    is not in the level's bundles, or does not decode, leaves the section in its kind's flat colour."""

    def __init__(self, world: World, largest: int):
        from .legacytexture import TEXTURE_RES, LegacyMaterials

        self.world = world
        self.gen = world.install.generation
        self.largest = largest
        self.mats = LegacyMaterials(world, self.gen)
        for name in list(world.level.ebx):
            if name.endswith("meshvariationdb_win32"):
                self.mats.read_variation_db(name)
        res_type = TEXTURE_RES[self.gen]
        self.res = {n: e for n, e in world.level.res.items() if e.res_type == res_type}
        self._materials: dict[str, list] = {}
        self._folders: dict[str, list[str]] | None = None
        self.images: dict[str, np.ndarray | None] = {}
        #: Texture arrays (name -> slices, None: unread) and maps read for their alpha, not drawn.
        self._arrays: dict[str, list | None] = {}
        self._read: dict[str, np.ndarray | None] = {}
        self._pairs: dict = {}
        self.textured = self.flat = 0

    def _image(self, texture: str, shader: str, largest: int = 0, alpha: bool = False):
        """A colour map as drawn (RGB, or RGBA where its alpha cuts out); with `alpha` the map with its alpha, for
        reading (kept apart from the drawn ones)."""
        from .legacytexture import cutout, texture_image

        store = self._read if alpha else self.images
        if texture not in store:
            try:
                rgba = texture_image(self.world.install, self.res, self.world.level.chunks, self.gen, texture,
                                     max(largest, self.largest), alpha=True)
                keep = alpha or cutout(texture, shader, rgba)
                store[texture] = rgba if keep else np.ascontiguousarray(rgba[..., :3])
            except (UnsupportedFrostbite, ValueError, KeyError, OSError):
                store[texture] = None
        return store[texture]

    def _material(self, mesh: str, section):
        if mesh not in self._materials:
            try:
                self._materials[mesh] = self.mats.materials(mesh)
            except (UnsupportedFrostbite, ValueError, KeyError, IndexError):
                self._materials[mesh] = []
        mats = self._materials[mesh]
        k = section.material_index
        return mats[k] if 0 <= k < len(mats) else None

    def far_graph(self, mesh: str, section) -> bool:
        """Whether a section is drawn by a house graph made for the far levels of detail (`legacykinds`)."""
        mat = self._material(mesh, section)
        return mat is not None and "presetlod" in (mat.shader or "").rsplit("/", 1)[-1].lower()

    def _array(self, name: str) -> list | None:
        from .legacytexture import texture_array

        if name not in self._arrays:
            try:
                self._arrays[name] = texture_array(self.world.install, self.res, self.world.level.chunks, self.gen,
                                                   name, self.largest)
            except (UnsupportedFrostbite, ValueError, KeyError, OSError):
                self._arrays[name] = None
        return self._arrays[name]

    def house(self, mesh: str, section, geometry) -> list[tuple[str | None, np.ndarray]] | None:
        """
        A house shell's section (`legacyhouse`): [(colour map, triangles)] by the vector-array entry each triangle
        is drawn with, the colour map an array slice in the entry's tints (in `images`; None: flat). None for a
        section that is not drawn by a house graph the level holds the arrays of.
        """
        from .legacyhouse import (ROOF_MIX, entry_faces, entry_slice, house_arrays, house_colour, house_part,
                                  uses_tilebreaker)

        mat = self._material(mesh, section)
        if mat is None or geometry.uvs is None or "_exteriorslice" not in mat.arrays:
            return None
        part = house_part(mat.shader)
        if (part, mat.shader) not in self._pairs:
            self._pairs[(part, mat.shader)] = house_arrays(self.res, part, mat.shader) if part else None
        pair = self._pairs[(part, mat.shader)]
        colour = self._array(pair[0]) if pair else None
        if not colour:
            return None
        normal = self._array(pair[1]) if pair[1] else None
        slices = mat.arrays["_exteriorslice"]
        breaker = mat.arrays.get("_exteriortilebreakerslice")
        if breaker is not None and part in ("exterior", "lod"):
            overlay = mat.textures.get("_overlaytexture")
            if overlay and uses_tilebreaker(self._image(overlay, "", 0, alpha=True)):
                slices = breaker
        grey = np.full((1, 3), 0.5)
        tint1 = mat.arrays.get("_exteriortint1", grey)
        tint2 = mat.arrays.get("_exteriortint2", grey)
        out = []
        for k, faces in entry_faces(geometry.faces, geometry.bands).items():
            row = min(k, len(slices) - 1)
            index = entry_slice(part, slices[row][0], len(colour))
            if index is None:
                self.flat += 1
                out.append((None, faces))
                continue
            t1, t2 = tint1[min(k, len(tint1) - 1)][:3], tint2[min(k, len(tint2) - 1)][:3]
            name = (f"{pair[0]} slice {index} tints " + " ".join(f"{v:.3f}" for v in (*t1, *t2)))
            if name not in self.images:
                n = normal[min(index, len(normal) - 1)] if normal else None
                self.images[name] = house_colour(colour[index], n, t1, t2, ROOF_MIX if part == "roof" else None)
            self.textured += 1
            out.append((name, faces))
        return out

    def section(self, mesh: str, section, geometry) -> tuple[str | None, np.ndarray | None]:
        """(colour map, texture coordinates) of one drawn section, or (None, None)."""
        mat = self._material(mesh, section)
        uvs = geometry.uvs
        if mat is not None and self.gen == "bf4" and "camo" in mat.textures and geometry.uvs2 is not None:
            uvs = geometry.uvs2
        texture = (mat.texture or self.named_map(mesh, mat.shader)) if mat is not None else None
        # A backdrop terrain's map is one picture of kilometres of land: it is read larger.
        tail = mesh.rsplit("/", 1)[-1]
        largest = BACKDROP_SIDE if BACKDROP.search(tail) and BACKDROP_TERRAIN.search(tail) else 0
        if texture is None or uvs is None or self._image(texture, mat.shader, largest) is None:
            self.flat += 1
            return None, None
        self.textured += 1
        return texture, np.asarray(uvs, np.float32)

    def _folder(self, folder: str) -> list[str]:
        if self._folders is None:
            self._folders = {}
            for name in self.res:
                tail = name.rsplit("/", 1)[-1]
                if COLOUR_NAME.search(tail) and not NOT_COLOUR.search(tail):
                    self._folders.setdefault(name.rsplit("/", 1)[0], []).append(name)
        return self._folders.get(folder, [])

    def named_map(self, mesh: str, shader: str = "") -> str | None:
        """
        The colour map of a mesh whose material names none (its shader is a graph that keeps its textures to
        itself, as the levels' backdrop terrain, mountains and skylines do): the colour map beside the mesh named
        after it or its shader (`t_<mesh>_cs` for `<mesh>_mesh`, `t_<name>_d` for the shader `ss_<name>`), or, for
        backdrop scenery, the only colour map in its folder. None when there is no such map.
        """
        folder, tail = mesh.rsplit("/", 1) if "/" in mesh else ("", mesh)
        stems = [re.sub(r"_mesh$", "", tail)]
        if shader:
            stems.append(re.sub(r"^ss_", "", shader.rsplit("/", 1)[-1].lower()))
        maps = self._folder(folder)
        for stem in stems:
            for name in maps:
                own = name.rsplit("/", 1)[-1]
                if re.fullmatch(rf"(t_)?{re.escape(stem)}_[a-z]+", own):
                    return name
        if BACKDROP.search(tail):
            only = [n for n in maps if "distance" not in n.rsplit("/", 1)[-1]]
            if len(only) == 1:
                return only[0]
        return None

    def ground_colour(self, root: str) -> tuple[float, float, float] | None:
        """
        The colour of the level's flat ground: the median of the mean colours of the terrain's surface maps the
        level holds (`.../terrain/...` in the level's own folder or the shared terrain folder; no masks, normals,
        scattered meshes or distance maps). The shader graph that mixes them is not read, so where each lies is not
        known; this is the colour the ground is drawn in where the game keeps no colour map.
        """
        from .legacytexture import texture_image

        folder = root.rsplit("/", 1)[0] + "/"
        surfaces = [
            name for name in sorted(self.res)
            if re.search(r"terrain[^/]*/", name) and COLOUR_NAME.search(name.rsplit("/", 1)[-1])
            and not NOT_COLOUR.search(name.rsplit("/", 1)[-1]) and not SURFACE_NOT.search(name)
        ]
        own = [name for name in surfaces if name.startswith((folder, SHARED_TERRAIN))]
        if not own:
            # Battlefield 1 and V keep them by climate (`.../arctic/terraintextures/`); a level also loads a few of
            # other climates, so the folder it takes most from counts alone, if it takes at least three there.
            own = [name for name in surfaces if "/terraintextures" in name]
            climates = Counter(name.rsplit("/", 1)[0] for name in own)
            most = max(climates, key=lambda f: (climates[f], f), default="")
            if climates[most] >= 3:
                own = [name for name in own if name.rsplit("/", 1)[0] == most]
        colours = []
        for name in own:
            try:
                image = texture_image(self.world.install, self.res, self.world.level.chunks, self.gen, name, 64)
            except (UnsupportedFrostbite, ValueError, KeyError, OSError):
                continue
            colours.append(image[..., :3].reshape(-1, 3).mean(axis=0) / 255.0)
        if not colours:
            return None
        return tuple(float(v) for v in np.median(colours, axis=0))
