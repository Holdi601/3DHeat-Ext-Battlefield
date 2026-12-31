"""
Battlefield 1942 and Battlefield Vietnam (Refractor 1) levels as 3DHeat levels.

The install
-----------
A Refractor 1 game keeps its content per mod, `Mods/<mod>/Archives/`, in
`.rfa` archives (`rfa`): the objects' scripts (`objects.rfa`), their meshes
(`standardMesh.rfa`), textures (`texture.rfa`), and one archive per level
under `Archives/<mod>/levels/` (`Bf1942/levels/Wake.rfa`). A file name inside
an archive is the whole path (`bf1942/levels/wake/init.con`), so every
archive of a mod mounts at the mod's root. A patch ships further archives
(`texture_001.rfa`, `Wake_001.rfa`) whose files replace the same ones in the
archives before them, or replaces an archive outright. The expansions of
Battlefield 1942 (`Mods/XPack1`, `Mods/XPack2`) build on `Mods/bf1942`: their
archives are read over it.

The level
---------
- **Placed objects** come from running the level's scripts (`refractorcon`):
  `init/terrain.con` (the terrain, and a few objects) and `staticobjects.con`
  (the buildings, walls, trees with collision, props). The templates they
  place are defined by the objects' scripts, every `.con` under `objects/`,
  which are run first. A `LodObject` draws its first (finest) child.
- **Meshes**: a `StandardMesh` geometry names its file (`GeometryTemplate.file`),
  `standardmesh/<file>.sm`, read by `read_sm`. Its materials' colour maps are
  in the `.rs` file beside it (`subshader "<material>" { texture "<path>"; }`).
- **Terrain**: the terrain geometry (`GeometryTemplate.create patchTerrain`)
  names its heightmap (`<file>.raw`, little-endian 16-bit words, a square
  of `n x n`), the world's side (`worldSize`, metres), and `yScale`: a
  sample's height is `word x yScale / 256` metres; rows run along +z and
  columns along +x from the origin, `worldSize / n` metres apart. Checked on
  two Battlefield Vietnam levels: the median gap between a placed object's
  height and the ground under it is 0.24 to 0.31 m this way and 0.6 to 12 m in
  any of the seven other ways the square could lie, and the ratio of an
  object's height to the word under it is yScale / 256 to 0.1 %
  (`tools/probe_refractor1_ground.py` repeats the check). `waterLevel` is
  the sea's height.

The StandardMesh file
---------------------
A version word (9 or 10), a word, the bounding box (two float triples), then
the collision meshes (not read) and the visible mesh. The visible mesh is
found by its first material record, which no collision data can be taken
for::

    u32 levels of detail (1 or 6), u32 material count
    per material:   u32 name length, the name; u32 0, 0, 0; u32 4 (a
                    triangle list); u32 vertex format (0x411, 0x2411);
                    u32 vertex size (32, 40 or 64); u32 vertices; u32 indices;
                    u32 (0, or 4 for a sorted, blended material)
    then per material, in order: its vertices, then its 16-bit indices

A vertex starts with its position, normal (two float triples) and texture
coordinates (two floats); the rest of its size (a lightmap's coordinates; in
the 64-byte form also a tangent frame) is not read. The vertices are stored
one after the other (Battlefield 1942's 40-byte form), or in two blocks:
first the 32 bytes of every vertex, then the rest of every vertex
(Battlefield Vietnam's 64-byte form, where read interleaved a quarter of a
large mesh's positions come out as not-a-number). Each material is read
the way whose positions lie in the file's bounding box and whose normals
are of unit length (95 % of them at least). The first
level of detail is the finest. Every index has to name a vertex of its
material and the last material's indices have to end inside the file, or
the mesh is refused, and so it is if a position lies outside the file's
bounding box. Of the meshes of both games' archives, the ones without
a visible mesh are collision-only (`_c99`) and first-person soldier meshes.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .frostbite import UnsupportedFrostbite
from .rfa import ArchiveSet, RfaError

BUDGET = 3_000_000

#: Mod folder -> (game key, title, level folder name).
GAMES = {
    "bf1942": ("bf1942", "Battlefield 1942", "battlefield-1942"),
    "xpack1": ("bf1942", "Battlefield 1942", "battlefield-1942"),
    "xpack2": ("bf1942", "Battlefield 1942", "battlefield-1942"),
    "bfvietnam": ("bfvietnam", "Battlefield Vietnam", "battlefield-vietnam"),
}
#: Mods a mod is read over, when it does not say so itself.
BASES = {"xpack1": ["bf1942"], "xpack2": ["bf1942"]}

_PATCH = re.compile(r"^(.*?)_(\d{3})$")


class Refractor1Error(UnsupportedFrostbite):
    pass


# ---------------------------------------------------------------------------
# Meshes

_MATERIAL = re.compile(rb"([\x01-\x7f])\x00\x00\x00([\x20-\x7e]{1,127})\x00{12}\x04\x00\x00\x00", re.S)


@dataclass
class SmMaterial:
    name: str
    positions: np.ndarray
    normals: np.ndarray
    uvs: np.ndarray
    faces: np.ndarray


class SmError(Refractor1Error):
    pass


def read_sm(data: bytes, name: str = "mesh") -> list[SmMaterial]:
    """The finest visible mesh of a StandardMesh file, one entry per material."""
    return read_sm_lods(data, name, 1)[0]


def read_sm_lods(data: bytes, name: str = "mesh", most: int = 16) -> list[list[SmMaterial]]:
    """
    The visible meshes of a StandardMesh file, finest first, each one entry per material; `most` of them at most.
    A level of detail is a material count, the materials' heads and their vertices and indices, and the next one
    starts right behind it.
    """
    if len(data) < 32 or struct.unpack_from("<I", data, 0)[0] not in (9, 10):
        raise SmError(f"{name}: not a StandardMesh file of a version this reads")
    for m in _MATERIAL.finditer(data, 32):
        if m.group(1)[0] != len(m.group(2)):
            continue
        start = m.start()
        if start < 8:
            continue
        lods, count = struct.unpack_from("<II", data, start - 8)
        if not 1 <= count <= 256 or not 1 <= lods <= 16:
            continue
        try:
            finest, end = _materials(data, start, count, name)
        except (SmError, struct.error, ValueError):
            continue
        out = [finest]
        while len(out) < min(lods, most):
            try:
                (count,) = struct.unpack_from("<I", data, end)
                if not 1 <= count <= 256:
                    break
                coarser, end = _materials(data, end + 4, count, name)
            except (SmError, struct.error, ValueError):
                break
            out.append(coarser)
        return out
    raise SmError(f"{name}: no visible mesh")


def _materials(data: bytes, at: int, count: int, name: str) -> tuple[list[SmMaterial], int]:
    """One level of detail, its materials' heads at `at`, and where it ends."""
    heads = []
    for _ in range(count):
        (length,) = struct.unpack_from("<I", data, at)
        material = data[at + 4 : at + 4 + length].decode("latin-1")
        at += 4 + length
        words = struct.unpack_from("<9I", data, at)
        at += 36
        if words[3] != 4 or words[5] < 32 or words[5] % 4:
            raise SmError(f"{name}: material {material} is not a triangle list of a known vertex size")
        heads.append((material, words[5], words[6], words[7]))
    box = np.frombuffer(data, "<f4", 6, 8).reshape(2, 3)
    slack = 1.0 + 0.1 * np.abs(box[1] - box[0])
    out = []
    for material, stride, vertices, indices in heads:
        end = at + stride * vertices + 2 * indices
        if end > len(data) or indices % 3:
            raise SmError(f"{name}: material {material} runs past the file")
        faces = np.frombuffer(data, "<u2", indices, at + stride * vertices).astype(np.int64).reshape(-1, 3)
        if len(faces) and faces.max() >= vertices:
            raise SmError(f"{name}: material {material} has an index past its vertices")
        # Interleaved (each vertex `stride` bytes) or in two blocks (32 bytes a vertex, then the rest).
        interleaved = np.frombuffer(data, np.uint8, stride * vertices, at).reshape(vertices, stride)[:, :32]
        blocks = np.frombuffer(data, np.uint8, 32 * vertices, at).reshape(vertices, 32)
        for raw in (interleaved, blocks):
            floats = raw.copy().view("<f4")
            if _plausible(floats, box, slack):
                break
        else:
            raise SmError(f"{name}: material {material}'s vertices read neither interleaved nor in two blocks")
        out.append(SmMaterial(material, floats[:, 0:3], floats[:, 3:6], floats[:, 6:8], faces))
        at = end
    return out, at


def _plausible(floats: np.ndarray, box: np.ndarray, slack: np.ndarray) -> bool:
    """Finite, inside the file's bounding box (with slack), and nearly every normal of unit length."""
    if not len(floats):
        return True
    if not np.isfinite(floats).all():
        return False
    p = floats[:, 0:3]
    if (p < box[0] - slack).any() or (p > box[1] + slack).any():
        return False
    length = np.linalg.norm(floats[:, 3:6], axis=1)
    return float(np.mean(np.abs(length - 1) < 0.05)) >= 0.95


_SUBSHADER = re.compile(r'subshader\s+"([^"]+)"[^{]*\{(.*?)\}', re.S | re.I)
_TEXTURE = re.compile(r'\btexture\s+"([^"]+)"', re.I)
_ALPHA = re.compile(r"\b(alphatestref|transparent|blendsrc)\b", re.I)


def read_rs(text: str) -> dict[str, tuple[str, bool]]:
    """A `.rs` shader file: material name (lower case) -> (colour map path, alpha-tested)."""
    out = {}
    for m in _SUBSHADER.finditer(text):
        tex = _TEXTURE.search(m.group(2))
        if tex:
            out[m.group(1).lower()] = (tex.group(1).replace("\\", "/"), bool(_ALPHA.search(m.group(2))))
    return out


def tree_proxy(data: bytes | None) -> list[SmMaterial] | None:
    """
    A tree (`TreeMesh`, `.tm`) as a cone over a trunk the size of the tree:
    the file's bounding box (two float triples at byte 12, after a version
    word 3, a word and a count) gives its height and crown. The tree's own
    mesh is not read yet.
    """
    if not data or len(data) < 36 or struct.unpack_from("<I", data, 0)[0] != 3:
        return None
    lo, hi = np.frombuffer(data, "<f4", 6, 12).reshape(2, 3).astype(np.float64)
    if not (np.isfinite(lo).all() and np.isfinite(hi).all()) or (hi - lo).min() < 0 or hi[1] - lo[1] <= 0:
        return None
    cx, cz = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2
    radius = max(0.3, min(hi[0] - lo[0], hi[2] - lo[2]) / 2)
    height = hi[1] - max(lo[1], 0.0)
    base = max(lo[1], 0.0)
    crown = base + 0.25 * height
    k = 8
    angles = np.arange(k) * 2 * np.pi / k
    ring = np.stack([cx + radius * np.cos(angles), np.full(k, crown), cz + radius * np.sin(angles)], 1)
    trunk = np.stack([cx + 0.15 * radius * np.cos(angles), np.full(k, base), cz + 0.15 * radius * np.sin(angles)], 1)
    top = np.array([[cx, hi[1], cz]])
    points = np.concatenate([ring, top, trunk]).astype(np.float32)
    faces = [[i, k, (i + 1) % k] for i in range(k)]  # the crown's sides
    faces += [[i, (i + 1) % k, k + 1 + i] for i in range(k)]  # under the crown down to the trunk
    faces = np.array(faces, np.int64)
    normals = np.zeros_like(points)
    normals[:, 1] = 1
    return [SmMaterial("tree", points, normals, np.zeros((len(points), 2), np.float32), faces)]


# ---------------------------------------------------------------------------
# The install


def _archive_key(path: Path, root: Path) -> tuple:
    rel = path.relative_to(root).with_suffix("")
    m = _PATCH.match(rel.name)
    stem, number = (m.group(1), int(m.group(2))) if m else (rel.name, 0)
    return (str(rel.parent).lower(), stem.lower(), number)


def find_mods(root: str | Path) -> Path:
    """The `Mods` folder of a Refractor 1 install (given the game's folder, `Mods`, or a mod's folder)."""
    root = Path(root)
    for candidate in (root / "Mods", root, root.parent):
        if candidate.is_dir() and any((m / "Archives").is_dir() and any((m / "Archives").rglob("*.rfa"))
                                      for m in candidate.iterdir() if m.is_dir()):
            return candidate
    raise Refractor1Error(f"{root} holds no Refractor 1 mod (Mods\\<mod>\\Archives\\*.rfa)")


@dataclass
class R1Level:
    name: str
    mod: str
    archives: list[Path] = field(default_factory=list)


class Refractor1Install:
    """Battlefield 1942 (with its expansions) or Battlefield Vietnam: mods, levels and the archives they read."""

    def __init__(self, root: str | Path):
        self.mods_folder = find_mods(root)
        self.mods = {m.name.lower(): m for m in self.mods_folder.iterdir()
                     if m.is_dir() and (m / "Archives").is_dir()}
        known = [GAMES[m] for m in self.mods if m in GAMES]
        if not known:
            raise Refractor1Error(f"{self.mods_folder} has no Battlefield 1942 or Battlefield Vietnam mod")
        self.game, self.title, self.folder = known[0]
        self.untested = False
        self._sets: dict[str, ArchiveSet] = {}
        self._templates: dict[str, object] = {}

    def chain(self, mod: str) -> list[str]:
        """The mod and those it is read over, base first."""
        bases = list(BASES.get(mod, []))
        init = self.mods[mod] / "init.con"
        if init.is_file():
            for line in init.read_text("latin-1").splitlines():
                m = re.match(r"\s*game\.addModPath\s+mods/([^/\s]+)", line, re.I)
                if m and m.group(1).lower() != mod and m.group(1).lower() not in bases:
                    bases.append(m.group(1).lower())
        return [b for b in reversed(bases) if b in self.mods] + [mod]

    def _common(self, mod: str) -> list[Path]:
        """A mod's archives outside its levels folder, in reading order."""
        root = self.mods[mod] / "Archives"
        paths = [p for p in root.rglob("*.rfa") if "levels" not in [q.lower() for q in p.relative_to(root).parts[:-1]]]
        return sorted(paths, key=lambda p: _archive_key(p, root))

    def archives(self, mod: str) -> ArchiveSet:
        if mod not in self._sets:
            files = []
            for m in self.chain(mod):
                files += self._common(m)
            self._sets[mod] = ArchiveSet(files)
        return self._sets[mod]

    def levels(self) -> dict[str, R1Level]:
        out: dict[str, R1Level] = {}
        for mod in sorted(self.mods, key=lambda m: (m not in ("bf1942", "bfvietnam"), m)):
            root = self.mods[mod] / "Archives"
            for path in sorted(root.rglob("*.rfa"), key=lambda p: _archive_key(p, root)):
                parts = [q.lower() for q in path.relative_to(root).parts[:-1]]
                if "levels" not in parts:
                    continue
                stem = path.stem
                m = _PATCH.match(stem)
                base = m.group(1) if m else stem
                level = out.get(base.lower())
                if level is None:
                    if m:
                        continue  # a patch of a level that is not here
                    level = out[base.lower()] = R1Level(base, mod)
                level.archives.append(path)
        return {v.name: v for v in out.values()}

    def level(self, name: str) -> R1Level:
        for key, value in self.levels().items():
            if key.lower() == name.lower():
                return value
        raise Refractor1Error(f"no level {name} in {self.mods_folder}")


# ---------------------------------------------------------------------------
# Scripts


class _Files:
    """The level's archives over the mod's: what the scripts read."""

    def __init__(self, common: ArchiveSet, level: ArchiveSet):
        self.common, self.own = common, level

    def read(self, name: str) -> bytes | None:
        key = name.lower().replace("\\", "/").lstrip("/")
        for source in (self.own, self.common):
            if key in source:
                try:
                    return source.read(key)
                except RfaError:
                    return None
        return None

    def names(self, prefix: str = "") -> list[str]:
        return sorted(set(self.own.names(prefix)) | set(self.common.names(prefix)))


def level_scripts(install: Refractor1Install, level: R1Level, files: _Files):
    """The templates of the objects' scripts and the level's placed objects."""
    from .refractorcon import Interpreter, Scripts

    key = level.mod
    if key not in install._templates:
        templates = Interpreter(files.read)
        for path in files.common.names("objects/"):
            if path.endswith(".con") and path.rsplit("/", 1)[-1] in ("geometries.con", "objects.con"):
                templates.run_text(files.common.read(path).decode("latin-1"), path)
        install._templates[key] = templates.out
    base: Scripts = install._templates[key]
    scripts = Scripts(objects=dict(base.objects), geometries=dict(base.geometries))
    interpreter = Interpreter(files.read, scripts)
    root = level_root(files, level.name)
    interpreter.run(f"{root}/init/terrain.con")
    interpreter.run(f"{root}/staticobjects.con")
    return scripts, root


def level_root(files: _Files, name: str) -> str:
    """The level's folder inside its archives (`bf1942/levels/wake`)."""
    tail = f"/levels/{name.lower()}/"
    for path in files.own.names():
        i = path.find(tail)
        if i >= 0:
            return path[: i + len(tail) - 1]
    raise Refractor1Error(f"the archives of {name} hold no level folder")


# ---------------------------------------------------------------------------
# Terrain


@dataclass
class Terrain:
    heights: np.ndarray
    spacing: float
    water: float | None


def read_terrain(scripts, files: _Files) -> Terrain:
    terrain = next((g for g in scripts.geometries.values() if g.kind.lower() == "patchterrain"), None)
    if terrain is None or not terrain.file:
        raise Refractor1Error("the level makes no terrain geometry")
    data = files.read(terrain.file.replace("\\", "/") + ".raw")
    if data is None:
        raise Refractor1Error(f"the heightmap {terrain.file}.raw is not in the archives")
    n = int(round((len(data) // 2) ** 0.5))
    if n * n * 2 != len(data):
        raise Refractor1Error(f"the heightmap holds {len(data)} bytes, not a square of 16-bit words")
    world = float((scripts.setting("geometrytemplate.worldsize") or ["0"])[0] or 0) or float(n * 4)
    yscale = float((scripts.setting("geometrytemplate.yscale") or ["1"])[0] or 1)
    water = scripts.setting("geometrytemplate.waterlevel")
    heights = np.frombuffer(data, "<u2").reshape(n, n).astype(np.float32) * (yscale / 256.0)
    return Terrain(heights, world / n, float(water[0]) if water else None)


def height_at(terrain: Terrain, x: np.ndarray, z: np.ndarray) -> np.ndarray:
    n = terrain.heights.shape[0]
    c = np.clip(np.round(np.asarray(x) / terrain.spacing).astype(int), 0, n - 1)
    r = np.clip(np.round(np.asarray(z) / terrain.spacing).astype(int), 0, n - 1)
    return terrain.heights[r, c]


#: Terrain drawn with at most this many samples a side.
TERRAIN_SIDE = 1025


#: One tile of the ground's picture is this many metres wide, in every level of the game.
TILE_METRES = 256.0
#: The picture of a whole terrain is at most this many texels a side.
PICTURE_SIDE = 4096


def ground_picture(scripts, files: _Files, terrain: Terrain, names, largest: int):
    """
    The ground's picture over the whole terrain, `(image, x0, z0, metres a texel)`, or None without tiles.
    `<texBaseName>AAxBB.dds` are tiles of 256 m: `AA` counts along +x and `BB` along +z, a tile's columns run along +x and
    its rows along +z; the first lies `texOffsetX` and `texOffsetY` tiles in from the terrain's low corner, counted
    round (Tobruk says -10 of 16). Checked on Kursk, Wake, Omaha Beach, Aberdeen and Stalingrad: roads, shores and
    trenches lie on those of the heightmap. Ground without a tile (the sea round an island) has the middle colour of
    the picture's rim.
    """
    from PIL import Image

    from .refractor2 import decode_dds

    base = (scripts.setting("geometrytemplate.texbasename") or [""])[0].replace("\\", "/").lower()
    side_m = terrain.heights.shape[0] * terrain.spacing
    n = int(round(side_m / TILE_METRES))
    if not base or n < 1:
        return None

    def offset(axis: str) -> int:
        return int(float((scripts.setting(f"geometrytemplate.texoffset{axis}") or ["0"])[0] or 0))

    side = max(8, min(1024, max(largest, PICTURE_SIDE) // n))
    image = np.zeros((n * side, n * side, 3), np.uint8)
    have = np.zeros((n, n), bool)
    tile_name = re.compile(re.escape(base.rsplit("/", 1)[-1]) + r"(\d+)x(\d+)\.dds$", re.I)
    folder = base.rsplit("/", 1)[0] if "/" in base else ""
    for name in names:
        low = str(name).replace("\\", "/").lower()
        m = tile_name.match(low.rsplit("/", 1)[-1])
        if not m or (folder and low.rsplit("/", 1)[0] != folder):
            continue
        data = files.read(str(name))
        tile = decode_dds(data, side) if data else None
        if tile is None:
            continue
        a, b = (int(m.group(1)) + offset("x")) % n, (int(m.group(2)) + offset("y")) % n
        tile = tile[..., :3]
        if tile.shape[:2] != (side, side):
            tile = np.asarray(Image.fromarray(np.ascontiguousarray(tile)).resize((side, side)))
        image[b * side : (b + 1) * side, a * side : (a + 1) * side] = tile
        have[b, a] = True
    if not have.any():
        return None
    if not have.all():
        texels = np.repeat(np.repeat(have, side, 0), side, 1)

        def inner(depth: int) -> np.ndarray:
            out = texels.copy()
            for axis in (0, 1):
                for way in (depth, -depth):
                    out &= np.roll(texels, way, axis)
            return out

        # Some levels' outermost texels are a red line (Berlin): not of the ground, and nothing to colour the rest by.
        whole = inner(max(1, side // 64))
        rim = whole & ~inner(max(2, side // 16))
        image[~whole] = np.median(image[rim if rim.any() else texels], axis=0).round().astype(np.uint8)
    return image, 0.0, 0.0, side_m / (n * side)


def add_terrain(model, terrain: Terrain, report: dict, picture=None) -> None:
    """The heightmap as `ground:terrain`, tinted by slope; `picture` (`ground_picture`) is its texture."""
    from .frostbitelevel import COLOURS
    from .legacylevel import _ground_colours
    from .refractor2 import _grid

    n = terrain.heights.shape[0]
    step = max(1, int(np.ceil((n - 1) / (TERRAIN_SIDE - 1))))
    points, faces, ny = _grid(terrain.heights, 0.0, 0.0, terrain.spacing, step)
    report["terrain"] = f"{n}x{n} at {terrain.spacing:g} m"
    if picture is None:
        model.add("ground:terrain", points, faces, _ground_colours(points, ny, None))
    else:
        image, x0, z0, texel = picture
        h, w = image.shape[:2]
        uvs = np.stack([(points[:, 0] - x0) / (texel * w), (points[:, 2] - z0) / (texel * h)], 1).astype(np.float32)
        model.textures["ground:terrain"] = image
        model.add("ground:terrain", points, faces, _ground_colours(points, ny, None), uvs)
        report["terrain"] += ", colour map"
    if terrain.water is not None and float(terrain.heights.min()) < terrain.water:
        side = n * terrain.spacing
        corners = np.array([[-side, terrain.water, -side], [2 * side, terrain.water, -side],
                            [2 * side, terrain.water, 2 * side], [-side, terrain.water, 2 * side]], np.float32)
        model.add("water:water", corners, np.array([[0, 2, 1], [0, 3, 2]]), np.array(COLOURS["water:water"], np.float32))
        report["water"] = f"at {terrain.water:g} m"
    model.heightfield = (terrain.heights, 0.0, 0.0, terrain.spacing)


# ---------------------------------------------------------------------------
# The level


_BUILDING = re.compile(r"build|house|hut|bunker|church|temple|facade|barrack|hangar|tower|shed|factory|station|"
                       r"villa|farm|barn|chapel|castle|fort|warehouse|depot|shack|wall", re.I)
_TREE = re.compile(r"palm|tree|bush|hedge|jungle|bamboo|plant|grass|vegetation", re.I)
#: Templates and meshes that are not scenery.
_NOT_SURFACE = re.compile(r"(^|/)(effects|soldiers|kits|weapons|handweapons|vehicles|sky)/|^e_|^1p|_c99_|lightmap",
                          re.I)


def kind_of(folder: str, geometry: str) -> str:
    from .frostbitelevel import category

    if _TREE.search(geometry) or "/vegetation/" in f"/{folder}/":
        return "structure:trees"
    if _BUILDING.search(geometry):
        return "structure:buildings"
    return category(f"{folder}/{geometry}", [])


def script_distances(template) -> list[float] | None:
    """Where a geometry's second, third ... level of detail starts by its script, as far as the script says."""
    starts = template.lod_distances if template is not None else {}
    run: list[float] = []
    while starts.get(len(run) + 1, 0.0) > (run[-1] if run else 0.0):
        run.append(starts[len(run) + 1])
    return run or None


def build_refractor1_level(install, name: str, textures: int = 0, budget: int = BUDGET, log=print, kinds: bool = False):
    """The level's terrain and placed meshes as a `legacylevel.LegacyLevelModel`, named as the game names it. `kinds`:
    meshes kept as themselves in the game's own levels of detail (`legacykinds`)."""
    from types import SimpleNamespace

    from . import legacykinds
    from .frostbitelevel import COLOURS, place
    from .legacylevel import LegacyLevelModel, _choose
    from .refractor2 import decode_dds
    from .refractorcon import placed_geometries

    game = install if isinstance(install, Refractor1Install) else Refractor1Install(install)
    level = game.level(name)
    files = _Files(game.archives(level.mod), ArchiveSet(level.archives))
    scripts, root = level_scripts(game, level, files)
    model = LegacyLevelModel(level.name)
    report = model.report
    if game.untested:
        report["note"] = f"{game.title} has not been tried"
    placed = placed_geometries(scripts)
    report["placed objects"] = len(scripts.placed)
    meshes: dict[str, tuple] = {}
    copies: dict[str, np.ndarray] = {}
    missing = unread = skipped = trees = 0
    for geometry, rows in sorted(placed.items()):
        template = scripts.geometries.get(geometry)
        if template is not None and template.kind.lower() == "treemesh" and template.file:
            file = template.file.replace("\\", "/").rsplit("/", 1)[-1]
            materials = tree_proxy(files.read(f"treemesh/{file}.tm"))
            if materials is None:
                missing += 1
                continue
            rows = np.array(rows)
            rows = rows[np.abs(np.linalg.det(rows[:, :3, :3])) > 1e-9]
            if len(rows):
                pts = materials[0].positions
                meshes[geometry] = (file, [materials], "structure:trees", [len(materials[0].faces)], pts.min(0), pts.max(0))
                copies[geometry] = rows
                trees += len(rows)
            continue
        if template is None or template.kind.lower() != "standardmesh" or not template.file:
            if template is None or template.kind.lower() not in ("patchterrain", "treemesh"):
                missing += 1
            else:
                skipped += len(rows)
            continue
        file = template.file.replace("\\", "/").rsplit("/", 1)[-1]
        if _NOT_SURFACE.search(template.folder + "/") or _NOT_SURFACE.search(file):
            skipped += len(rows)
            continue
        data = files.read(f"standardmesh/{file}.sm")
        if data is None:
            missing += 1
            continue
        try:
            lods = read_sm_lods(data, file)
        except SmError as exc:
            unread += 1
            log(f"  unread: {exc}")
            continue
        rows = np.array(rows)
        rows = rows[np.abs(np.linalg.det(rows[:, :3, :3])) > 1e-9]
        if not len(rows):
            continue
        pts = np.concatenate([m.positions for m in lods[0]])
        meshes[geometry] = (file, lods, kind_of(template.folder, file), [sum(len(m.faces) for m in one) for one in lods],
                            pts.min(0), pts.max(0))
        copies[geometry] = rows
    report["placed meshes"] = len(meshes)
    report["placed copies"] = int(sum(len(v) for v in copies.values()))
    report["meshes missing"] = missing
    if unread:
        report["meshes unread"] = unread
    if trees:
        report["trees (drawn as a cone the size of the tree)"] = trees
    if skipped:
        report["copies left out (effects, helpers)"] = skipped
    own = legacykinds.own_meshes({n: (len(copies[n]), v[3]) for n, v in meshes.items()
                                  if legacykinds.may_be_kept(v[2])}, budget) if kinds else {}
    budget = max(budget - sum(sum(meshes[n][3][i:]) for n, i in own.items()), budget // 4) if own else budget
    shims = {n: SimpleNamespace(triangles=v[3], mesh=SimpleNamespace(low=v[4], high=v[5]))
             for n, v in meshes.items() if n not in own}
    chosen = {**_choose(shims, {n: len(v) for n, v in copies.items()}, budget), **own}
    images: dict[str, np.ndarray | None] = {}
    textured = flat = 0
    for geometry, (file, lods, part, _tris, _lo, _hi) in sorted(meshes.items()):
        if chosen[geometry] < 0:
            report["left out for the budget"] = report.get("left out for the budget", 0) + 1
            continue
        rows = copies[geometry]
        shaders = {}
        if textures:
            rs = files.read(f"standardmesh/{file}.rs")
            shaders = read_rs(rs.decode("latin-1")) if rs else {}
        colour = np.array(COLOURS.get(part, COLOURS["structure:props"]), np.float32)
        pieces = []
        for number in range(chosen[geometry], len(lods) if geometry in own else chosen[geometry] + 1):
            level = []
            for material in lods[number]:
                if not len(material.faces):
                    continue
                piece = legacykinds.KindPiece(material.positions, material.faces, colour)
                level.append(piece)
                image = None
                shader = shaders.get(material.name.lower())
                if shader is not None:
                    path, alpha = shader
                    key = path.lower()
                    if key not in images:
                        data = files.read(key + ".dds") or files.read(key + ".tga") or files.read(key)
                        images[key] = decode_dds(data, textures, alpha)
                    image = images[key]
                if image is None:
                    if textures:
                        flat += 1
                    continue
                textured += 1
                piece.texture = f"{part} t_{shader[0].rsplit('/', 1)[-1].lower()}"
                # The game's texture coordinates run down the image; glTF's do too, from the top.
                piece.uvs = material.uvs
                model.textures[piece.texture] = image
            pieces.append(level)
        if geometry in own:
            pieces = pieces[: next((i for i, level in enumerate(pieces) if not level), len(pieces))]
            if pieces:
                run = script_distances(scripts.geometries.get(geometry))
                if run:
                    # A level of detail the scripts say no distance of is not drawn.
                    pieces = pieces[: max(len(run) + 1 - chosen[geometry], 1)]
                distances, drawn = legacykinds.fit_distances(
                    run, list(range(chosen[geometry], chosen[geometry] + len(pieces))))
                model.kinds.append(legacykinds.LegacyKind(
                    file, part, pieces[:drawn], rows, legacykinds.seen_alike(pieces[:drawn], distances)))
            continue
        flip = np.linalg.det(rows[:, :3, :3]) < 0
        for piece in pieces[0]:
            world = place(piece.points, rows)
            k = len(piece.points)
            faces = (piece.faces[None, :, :] + (np.arange(len(rows)) * k)[:, None, None]).reshape(-1, 3)
            if flip.any():
                mask = np.repeat(flip, len(piece.faces))
                faces[mask] = faces[mask][:, ::-1]
            if piece.texture is None:
                model.add(part, world, faces, colour)
            else:
                model.add(piece.texture, world, faces, colour, np.tile(piece.uvs, (len(rows), 1)))
    try:
        terrain = read_terrain(scripts, files)
    except Refractor1Error as exc:
        report["terrain"] = f"none ({exc})"
        terrain = None
    if terrain is not None:
        picture = None
        if textures:
            from .legacylevel import baked_colour_map

            picture = ground_picture(scripts, files, terrain, files.own.names(), textures) or \
                baked_colour_map(terrain.heights, 0.0, 0.0, terrain.spacing)
        add_terrain(model, terrain, report, picture)
    if textures:
        report["textured sections"] = f"{textured} of {textured + flat}"
        report["colour maps"] = sum(1 for v in images.values() if v is not None)
    report["triangles"] = model.triangles()
    return model
