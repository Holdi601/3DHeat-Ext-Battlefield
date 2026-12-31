"""
The older games' meshes kept as themselves: each in the game's own levels of detail, with its copies as placements.

`legacylevel.LegacyLevelModel` melts every copy of every mesh into one; a mesh that stands about often enough
(`heat3d_gamefiles.placedkinds.worth_placing`) is better written once per level of detail, the copies as places, as
`frostbitelevel` does for Battlefield 6. The readers of all older games (Battlefield 3, 4, 1, V, Bad Company 2, the
Refractor games) build a level the same way, so they share this: they say which meshes there are and what each
level draws, `own_meshes` says which to keep, and `write` puts them into the written level.

How far a level is drawn
------------------------
Battlefield 3, 4, 1 and V: a mesh's asset names a `MeshLodGroup` (`LodGroup`), and that says it outright:
`Lod1Distance` is where the second level of detail starts, in metres, up to `Lod5Distance` (`Lod6Distance`). The
group of most meshes, `lodgroups/world` (10, 30, 60, 100 and 140 m in Battlefield 4), is in none of a level's own
bundles but in a shared superbundle; `GroupTable` looks there once an install. A distance of kilometres
(200,000 m) is the game's way to say never: the levels after it are left out.

Bad Company 2: the mesh's asset names a settings partition (`frostbite15.lod_distances`). Battlefield 1942 and
Vietnam: the scripts say it per geometry (`refractor1.script_distances`). A level those say no distance of is left out. In
Battlefield 1942 and Vietnam a level that is far off the finest one's shape comes in later than they say (`seen_alike`).

Battlefield 2's, 2142's and Heroes' files hold none for scenery (2142's scripts set them for vehicles only): there the
viewer goes by the size on the screen.

A house's far levels
--------------------
Battlefield 1 draws the far levels of its houses with a graph of their own (`housepresetlod_overlay`): one plain brick
tinted by a picture of the whole wall, which is not read. `match_far` draws such a level in the colour maps of the
finest one instead, so that a wall does not change its look from one level to the next.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .frostbite import UnsupportedFrostbite

#: A distance past this is never reached: the game's way to leave a level of detail out.
NEVER = 20_000.0


@dataclass
class KindPiece:
    """What one level of detail draws in one look: a colour map (a name in the level's `textures`) or a flat colour."""

    points: np.ndarray
    faces: np.ndarray
    colour: tuple[float, float, float]
    texture: str | None = None
    uvs: np.ndarray | None = None
    #: Drawn by a graph made for far levels of detail (`match_far`).
    far: bool = False


@dataclass
class LegacyKind:
    mesh: str
    #: The part its copies would be melted into (`structure:buildings`).
    part: str
    #: Finest first.
    levels: list[list[KindPiece]]
    #: (n, 4, 4) row-vector transforms.
    rows: np.ndarray
    #: How far each level but the last is drawn, metres; None where the game does not say.
    distances: list[float] | None = None

    def triangles(self, level: int = 0) -> int:
        return sum(len(p.faces) for p in self.levels[level])


def may_be_kept(part: str) -> bool:
    """Ground, water and backdrop terrain stay melted: the viewer drapes and shades those."""
    return part.startswith("structure")


def own_meshes(costs: dict[str, tuple[int, list[int]]], budget: int) -> dict[str, int]:
    """
    The meshes to keep as themselves and the finest level of each to write. `costs`: name -> (copies, triangles per
    level of detail, finest first). Each level is written once, however many copies there are; the costliest meshes
    go without their finest level first where all of them do not fit `budget`.
    """
    from heat3d_gamefiles.detail import choose_levels
    from heat3d_gamefiles.placedkinds import worth_placing

    once = {n: (1, [sum(each[i:]) for i in range(len(each))]) for n, (copies, each) in costs.items()
            if each and each[0] and worth_placing(copies, each)}
    return choose_levels(once, budget)


class GroupTable:
    """An install's `MeshLodGroup` distances by the group's partition GUID; shared superbundles read when asked for one."""

    def __init__(self, install):
        self.install = install
        self.runs: dict[bytes, list[float] | None] = {}
        self._shared = None

    @staticmethod
    def of(install) -> "GroupTable":
        table = getattr(install, "_lod_groups", None)
        if table is None:
            table = GroupTable(install)
            try:
                install._lod_groups = table
            except AttributeError:
                pass
        return table

    def add(self, ebx: dict) -> None:
        """Every group among a level's or a bundle's partitions."""
        from .legacyebx import read_partition

        for name, entry in ebx.items():
            if "lodgroup" not in name.lower():
                continue
            try:
                part = read_partition(self.install.payload(entry), name)
            except (UnsupportedFrostbite, ValueError, IndexError, KeyError, OSError):
                continue
            run = distances_of(part.primary) if part.primary is not None else None
            if run:
                self.runs.setdefault(part.guid, run)

    def find(self, wanted: set[bytes]) -> None:
        """Look through the shared superbundles until every group of `wanted` is known, or there are none left."""
        if self._shared is None:
            self._shared = shared_ebx(self.install)
        while wanted - self.runs.keys():
            ebx = next(self._shared, None)
            if ebx is None:
                break
            self.add(ebx)
        for guid in wanted:
            # Not looked for again.
            self.runs.setdefault(guid, None)


def distances_of(group) -> list[float] | None:
    """The distances of a `MeshLodGroup` instance: where its second, third ... level of detail starts."""
    run = [group.get(f"Lod{i}Distance") for i in range(1, 7)]
    run = [float(v) for v in run if isinstance(v, (int, float))]
    if not run or run[0] <= 0 or any(b <= a for a, b in zip(run, run[1:])):
        return None
    return run


def shared_ebx(install):
    """The partitions of each superbundle that is no level's, the smallest first; of a manifest install (Battlefield V)
    every bundle's, the largest first: the shared ones hold nearly all groups and carry no names there."""
    from .legacy import LegacyLevel, read_toc, read_tree

    if hasattr(install, "bundles_by_size"):  # a manifest install (`manifest`)
        for entries in install.bundles_by_size():
            try:
                yield {e.name: e for e in entries() if e.res_type == -1}
            except (UnsupportedFrostbite, ValueError, IndexError, KeyError, OSError):
                continue
        return
    tables = []
    for order, layer in enumerate(install.layers):
        for toc in layer.glob("Win32/**/*.toc"):
            sb = toc.with_suffix(".sb")
            if "levels" not in [p.lower() for p in toc.relative_to(layer).parts] and sb.is_file():
                tables.append((sb.stat().st_size, order, toc, sb))
    for _size, _order, toc, sb in sorted(tables):
        level = LegacyLevel(toc.stem, toc)
        try:
            tree = read_toc(toc)
            if not tree.get("cas"):
                install._add_flat(level, [toc], tree)
            else:
                data = sb.read_bytes()
                for bundle in tree.get("bundles") or []:
                    if not bundle.get("base"):
                        install._add_bundle(level, read_tree(data, int(bundle["offset"]), toc.name), str(bundle.get("id", "")))
        except (UnsupportedFrostbite, ValueError, IndexError, KeyError, OSError):
            continue
        yield level.ebx


def lod_runs(world, meshes) -> dict[str, list[float]]:
    """The distances of each of `meshes` (partition names) whose group is found."""
    from .legacyebx import Import

    table = GroupTable.of(world.install)
    table.add(world.level.ebx)
    group: dict[str, bytes] = {}
    for name in meshes:
        part = world.partition(name)
        value = part.primary.get("LodGroup") if part is not None and part.primary is not None else None
        if isinstance(value, Import):
            group[name] = value.partition
    table.find(set(group.values()))
    return {n: table.runs[g] for n, g in group.items() if table.runs.get(g)}


def fit_distances(run: list[float] | None, indices: list[int]) -> tuple[list[float] | None, int]:
    """
    How far each of the levels numbered `indices` (rising) but the last is drawn, by its group's `run`, and how many
    of them are drawn at all: a level that starts at a distance nobody reaches (`NEVER`) is not.
    """
    if not run:
        return None, len(indices)
    out: list[float] = []
    for i in indices[1:]:
        if i > len(run):
            return None, len(indices)
        if run[i - 1] >= NEVER:
            break
        out.append(run[i - 1])
    return out, len(out) + 1


#: Pixels a metre covers a metre away on the screen the viewer takes distances for (1080 high, 60 degrees).
FOCAL_PX = 935.0
#: As many pixels off its finest level's surface a level may be where it comes in (`seen_alike`).
OFF_PX = 2.0


def _samples(corners: np.ndarray, count: int) -> np.ndarray:
    """`count` points spread over triangles by their area, the same ones each time."""
    area = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1)
    if not area.sum() > 0:
        return corners.reshape(-1, 3)[:count]
    random = np.random.default_rng(1)
    at = np.searchsorted(np.cumsum(area) / area.sum(), (np.arange(count) + 0.5) / count).clip(0, len(area) - 1)
    u, v = random.random((2, count, 1))
    over = u + v > 1
    u, v = np.where(over, 1 - u, u), np.where(over, 1 - v, v)
    a, b, c = corners[at].transpose(1, 0, 2)
    return a + (b - a) * u + (c - a) * v


def _far_from(points: np.ndarray, corners: np.ndarray) -> np.ndarray:
    """Each point's distance to the nearest of the triangles."""
    middle = corners.reshape(-1, 3).mean(0)
    points, corners = points - middle, corners - middle
    # Per point and triangle, the square: to its edges, and to its plane where the point stands over it.
    near = np.full((len(points), len(corners)), np.inf)
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    inside = np.broadcast_to((normal ** 2).sum(1) > 1e-18, near.shape)
    for k in range(3):
        q, e = corners[:, k], corners[:, (k + 1) % 3] - corners[:, k]
        size = np.maximum((e * e).sum(1), 1e-12)
        along = points @ e.T - (q * e).sum(1)
        t = np.clip(along / size, 0, 1)
        away = (points ** 2).sum(1)[:, None] - 2 * points @ q.T + (q * q).sum(1)
        near = np.minimum(near, away - 2 * t * along + t * t * size)
        inwards = np.cross(normal, e)
        inside = inside & (points @ inwards.T >= (q * inwards).sum(1))
    unit = normal / np.maximum(np.linalg.norm(normal, axis=1), 1e-12)[:, None]
    over = (points @ unit.T - (corners[:, 0] * unit).sum(1)) ** 2
    return np.sqrt(np.maximum(np.where(inside, np.minimum(over, near), near).min(1), 0))


def off_by(fine: list[KindPiece], coarse: list[KindPiece], samples: int = 300) -> float:
    """Metres all but a thirtieth of a level's surface lie at most off the finest one's, the worse way round."""
    one, two = (np.concatenate([np.asarray(p.points, np.float64)[p.faces] for p in level]) for level in (fine, coarse))
    return max(float(np.quantile(_far_from(_samples(x, samples), y), 0.97)) for x, y in ((one, two), (two, one)))


def seen_alike(levels: list[list[KindPiece]], distances: list[float] | None) -> list[float] | None:
    """
    The distances, each moved out to where its level is no more than `OFF_PX` pixels off the finest one's surface.
    Battlefield 1942's and Vietnam's go for screens 600 pixels high and a view that ends in fog a few hundred metres
    out: their last levels are houses with fallen-in roofs and walls, and seen from above a whole town was made of them.
    """
    if not distances:
        return distances
    out: list[float] = []
    for level, start in zip(levels[1:], distances):
        start = max(start, off_by(levels[0], level) * FOCAL_PX / OFF_PX)
        out.append(max(start, out[-1] + 1.0) if out else start)
    return out


def _normals(corners: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each triangle's normal, and its area (twice)."""
    n = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    size = np.linalg.norm(n, axis=1)
    return n / np.maximum(size, 1e-12)[:, None], size


def match_far(levels: list[list[KindPiece]]) -> None:
    """Draw what a graph made for far levels draws (`KindPiece.far`) in the looks of the finest level: each triangle in
    the colour map of the surface there that lies nearest, facing the same way, with its own texture coordinates."""
    if not levels or any(p.far for p in levels[0]) or not any(p.far for level in levels[1:] for p in level):
        return
    finest = [p for p in levels[0] if len(p.faces)]
    if not finest:
        return
    corners = np.concatenate([p.points[p.faces] for p in finest]).astype(np.float64)
    owner = np.repeat(np.arange(len(finest)), [len(p.faces) for p in finest])
    normals, area = _normals(corners)
    # Places on the finest level, spread by surface area.
    count = 6000
    at = np.minimum(np.searchsorted(np.cumsum(area), (np.arange(count) + 0.5) / count * area.sum()), len(area) - 1)
    u = np.random.default_rng(0).random((count, 2))
    u[u.sum(axis=1) > 1] = 1 - u[u.sum(axis=1) > 1]
    places = corners[at, 0] + (corners[at, 1] - corners[at, 0]) * u[:, :1] + (corners[at, 2] - corners[at, 0]) * u[:, 1:]
    facing, owner = normals[at], owner[at]
    # The middle of a triangle and three places towards its corners: what most of them lie on.
    weights = np.array([[1, 1, 1], [4, 1, 1], [1, 4, 1], [1, 1, 4]], np.float64)
    weights /= weights.sum(axis=1, keepdims=True)
    for number, level in enumerate(levels[1:], 1):
        out: list[KindPiece] = []
        for piece in level:
            if not piece.far or not len(piece.faces):
                out.append(piece)
                continue
            tri = piece.points[piece.faces].astype(np.float64)
            normal, _area = _normals(tri)
            look = np.empty(len(tri), np.int64)
            for i in range(len(tri)):
                votes = np.zeros(len(finest))
                away = np.where(facing @ normal[i] > 0.5, 0.0, 1e12)
                for one in weights @ tri[i]:
                    votes[owner[(((places - one) ** 2).sum(axis=1) + away).argmin()]] += 1
                look[i] = votes.argmax()
            for k in np.unique(look):
                like = finest[k]
                used, faces = np.unique(piece.faces[look == k], return_inverse=True)
                textured = like.texture is not None and piece.uvs is not None
                out.append(KindPiece(piece.points[used], faces.reshape(-1, 3), like.colour,
                                     like.texture if textured else None, piece.uvs[used] if textured else None))
        levels[number] = out


def keep_kinds_within(kinds: list[LegacyKind], rect: tuple[float, float, float, float]) -> int:
    """Leave out the copies that stand outside `rect` (x and z); the number of triangles left out, at their finest."""
    dropped = 0
    for one in kinds:
        x, z = one.rows[:, 3, 0], one.rows[:, 3, 2]
        inside = (x >= rect[0]) & (z >= rect[1]) & (x <= rect[2]) & (z <= rect[3])
        dropped += int((~inside).sum()) * one.triangles()
        one.rows = one.rows[inside]
    kinds[:] = [k for k in kinds if len(k.rows)]
    return dropped


def write(path, model, map_name: str) -> dict | None:
    """Put the model's kinds into the level written at `path`; what `add_placed_kinds` says of them."""
    if not model.kinds:
        return None
    from heat3d_gamefiles.placedkinds import Kind, Surface, add_placed_kinds

    names: dict[str, int] = {}
    out = []
    for one in model.kinds:
        name = one.mesh.replace("\\", "/").rsplit("/", 1)[-1]
        names[name] = names.get(name, 0) + 1
        matrices = np.asarray(one.rows, np.float64).copy()
        matrices[:, :, 3] = [0.0, 0.0, 0.0, 1.0]
        levels = []
        for level in one.levels:
            surfaces = []
            for piece in level:
                image = model.textures.get(piece.texture) if piece.texture else None
                surfaces.append(Surface(
                    piece.points, piece.faces,
                    uvs=piece.uvs if image is not None else None,
                    colour=None if image is not None else tuple(float(v) for v in piece.colour),
                    texture=image,
                    alpha_cutoff=0.5 if image is not None and image.shape[2] == 4 else None,
                ))
            levels.append(surfaces)
        out.append(Kind(
            name if names[name] == 1 else f"{name} {names[name]}", levels, matrices,
            distances=one.distances or None, labels=[f"lod{i}" for i in range(len(levels))],
            family=one.part.split(":", 1)[-1], structure=one.part != "structure:trees"))
    stats = add_placed_kinds(path, out, map_name=map_name)
    steps = sum(len(k.levels) > 1 for k in model.kinds)
    print(f"{stats['copies']:,} copies of {len(model.kinds):,} meshes kept as themselves, {steps:,} of them in the game's "
          f"own levels of detail: {stats['triangles']:,} triangles at their finest, {stats['unique']:,} in the file.",
          flush=True)
    return stats
