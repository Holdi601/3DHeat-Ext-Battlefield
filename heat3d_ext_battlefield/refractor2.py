"""
A Battlefield 2, Battlefield 2142 or Battlefield Heroes level (Refractor 2) as one 3DHeat level.

The install
-----------
A Refractor 2 game keeps its content in mods: `<game>/mods/<mod>/`, each a
folder of zip archives that the game mounts into one tree of files::

    Common_client.zip, Common_server.zip      -> Common/
    Objects_client.zip, Objects_server.zip    -> Objects/              (Battlefield 2)
    Objects/<Kind>_client.zip, ..._server.zip -> Objects/<Kind>/       (Battlefield 2142)
    Levels/<level>/client.zip, server.zip     -> Levels/<level>/

The `_server` archives hold the scripts (`.con`, `.tweak`) and what the
server needs, the `_client` ones the meshes and textures. A mod that ships
`ClientArchives.con` / `ServerArchives.con` names its archives and where they
mount (`fileManager.mountArchive <zip> <mount>`), its own before those of a
mod it builds on, and the first listed that holds a file is the one read.
Without them the layout above is taken, and patch archives (`..._patch...`,
`..._\\d+.zip`) replace the files of the ones they patch. Paths compare
without case, with `/` between folders. The shipped installs tried have no
archives scripts beside their archives; that branch is untested.

Which game it is follows from the mod's folder name (`bf2`, `xpack` and the
booster packs are Battlefield 2, `bf2142` Battlefield 2142); any other folder
with the Refractor 2 layout (`Levels/` and object archives) is taken as
Battlefield Heroes, which this reader has not been tried on.

The level
---------
Three things make a level for 3DHeat:

- the terrain: `Heightdata.con` sets up a 3 x 3 cluster of heightmaps; the
  middle one, `HeightmapPrimary.raw`, is the play area (see `HeightCluster`);
- the placed objects: `StaticObjects.con` (and `Overgrowth/OvergrowthCollision.con`,
  the trees of the overgrowth that have collision), run by `refractorcon`;
  a template the level places but does not define is in the objects' scripts
  at `<template>.con`, which is how the game finds it too;
- the meshes: a StaticMesh or BundledMesh geometry template named `<name>`,
  created in a script in folder `F`, draws `F/meshes/<name>.staticmesh` or
  `.bundledmesh` (`staticmesh`).

Parts carry flat colours by what the template's path says it is
(`frostbitelevel.category`; Refractor 2 spells the folder `vegitation`), and
with `textures` each material's colour map. Every part's name ends in
` @<game>/<level>` as the other Battlefield games' do.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .frostbite import UnsupportedFrostbite

#: Default triangle budget for the placed meshes.
BUDGET = 3_000_000

#: Mod folder name -> game.
MOD_GAMES = {"bf2": "bf2", "xpack": "bf2", "bf2142": "bf2142"}
#: Game -> (title, the folder name 3DHeat files its levels under).
GAMES = {
    "bf2": ("Battlefield 2", "battlefield-2"),
    "bf2142": ("Battlefield 2142", "battlefield-2142"),
    "heroes": ("Battlefield Heroes", "battlefield-heroes"),
}

_PATCH = re.compile(r"(patch|booster|_\d+\.zip$)", re.I)


class Refractor2Error(UnsupportedFrostbite):
    pass


# ---------------------------------------------------------------------------
# The mounted archives


class ArchiveFS:
    """
    The files of mounted zip archives as one tree: `read(path)` gives a file's
    bytes or None. Paths are without case, `/` or `\\` between folders, a
    leading `/` or none.
    """

    def __init__(self):
        #: Lower-case path -> (archive, member name).
        self.files: dict[str, tuple[Path, str]] = {}
        self._zips: dict[Path, zipfile.ZipFile] = {}
        self.mounted: list[tuple[Path, str]] = []

    @staticmethod
    def key(path: str) -> str:
        path = path.replace("\\", "/").lower()
        while "//" in path:
            path = path.replace("//", "/")
        parts = []
        for p in path.strip("/").split("/"):
            if p in ("", "."):
                continue
            if p == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(p)
        return "/".join(parts)

    def mount(self, archive: Path, prefix: str) -> int:
        """Mount a zip at `prefix` (`objects`, `levels/<name>`); its files replace the same files mounted before."""
        archive = Path(archive)
        try:
            z = zipfile.ZipFile(archive)
        except (OSError, zipfile.BadZipFile) as exc:
            raise Refractor2Error(f"{archive.name}: not a zip archive ({exc})") from exc
        self._zips[archive] = z
        base = self.key(prefix)
        n = 0
        for info in z.infolist():
            if info.is_dir():
                continue
            name = self.key(info.filename)
            self.files[f"{base}/{name}" if base else name] = (archive, info.filename)
            n += 1
        self.mounted.append((archive, base))
        return n

    def read(self, path: str) -> bytes | None:
        entry = self.files.get(self.key(path))
        if entry is None:
            return None
        archive, member = entry
        try:
            return self._zips[archive].read(member)
        except (OSError, KeyError, zipfile.BadZipFile, NotImplementedError):
            return None

    def exists(self, path: str) -> bool:
        return self.key(path) in self.files

    def under(self, folder: str) -> list[str]:
        """Every file below a folder (lower-case paths)."""
        base = self.key(folder) + "/"
        return [p for p in self.files if p.startswith(base)]

    def close(self) -> None:
        for z in self._zips.values():
            z.close()
        self._zips.clear()


def _mount_order(paths: list[Path]) -> list[Path]:
    """Base archives first, then patches, each by name: a later archive wins."""
    return sorted(paths, key=lambda p: (bool(_PATCH.search(p.name)), p.name.lower()))


def _mount_point(archive: Path, mod: Path) -> str | None:
    """Where the game mounts an archive of the mod's own folders, without an archives script."""
    rel = archive.relative_to(mod)
    stem = re.sub(r"_(client|server)(_.*)?$", "", archive.stem, flags=re.I)
    if len(rel.parts) == 1:
        return stem.lower()
    if len(rel.parts) == 2:
        return f"{rel.parts[0]}/{stem}".lower()
    return None


def _archives_scripts(mod: Path) -> list[tuple[Path, str]] | None:
    """`fileManager.mountArchive <zip> <mount>` lines of the mod's archives scripts, in order, or None."""
    rows = []
    found = False
    for name in ("ServerArchives.con", "ClientArchives.con"):
        script = next((p for p in mod.iterdir() if p.name.lower() == name.lower()), None)
        if script is None:
            continue
        found = True
        for line in script.read_text("latin-1").splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0].lower() == "filemanager.mountarchive":
                path = (mod / parts[1].replace("\\", "/")).resolve()
                if path.is_file():
                    rows.append((path, parts[2]))
    return rows if found and rows else None


# ---------------------------------------------------------------------------
# The install


def _is_mod(folder: Path) -> bool:
    if not folder.is_dir():
        return False
    names = {p.name.lower() for p in folder.iterdir()}
    if "levels" not in names:
        return False
    if any(n.startswith("objects_") and n.endswith(".zip") for n in names):
        return True
    objects = next((p for p in folder.iterdir() if p.name.lower() == "objects"), None)
    return objects is not None and objects.is_dir() and any(p.suffix.lower() == ".zip" for p in objects.iterdir())


def find_mod(root: str | Path) -> Path:
    """The mod folder: `root` itself, or `root/mods/<mod>` - the game's own mod (bf2, bf2142) first."""
    root = Path(root)
    if _is_mod(root):
        return root
    mods = next((p for p in root.iterdir() if p.name.lower() == "mods"), None) if root.is_dir() else None
    if mods is None:
        raise Refractor2Error(f"{root}: no mods folder and no Refractor 2 mod")
    candidates = [p for p in sorted(mods.iterdir()) if _is_mod(p)]
    if not candidates:
        raise Refractor2Error(f"{root}: no mod with levels and object archives")
    for preferred in ("bf2142", "bf2"):
        for p in candidates:
            if p.name.lower() == preferred:
                return p
    return candidates[0]


@dataclass
class LevelInfo:
    name: str
    folder: Path
    server: Path | None
    client: Path | None


class Refractor2Install:
    """
    A Refractor 2 game's mod: its archives mounted (`fs`), its levels
    (`levels()`), and the object scripts by file name (`template_script`).
    """

    def __init__(self, root: str | Path):
        self.mod = find_mod(root)
        name = self.mod.name.lower()
        self.game = MOD_GAMES.get(name) or ("bf2" if name.startswith(("bf2", "booster")) and name != "bf2142" else "heroes")
        self.title, self.folder = GAMES[self.game]
        #: Heroes is read as Battlefield 2 is; it has not been tried.
        self.untested = self.game == "heroes"
        self.fs = ArchiveFS()
        scripted = _archives_scripts(self.mod)
        if scripted:
            # A mod lists its own archives before those of the mod it builds on (`../bf2/...`), and the
            # first one listed that holds a file is the one the game reads: mounted here last to first.
            for path, mount in reversed(scripted):
                if not ArchiveFS.key(mount).startswith("levels"):
                    self.fs.mount(path, mount)
        else:
            archives = [p for p in self.mod.glob("*.zip")] + [p for d in self.mod.iterdir()
                                                               if d.is_dir() and d.name.lower() != "levels"
                                                               for p in d.glob("*.zip")]
            for path in _mount_order(archives):
                point = _mount_point(path, self.mod)
                if point is not None:
                    self.fs.mount(path, point)
        self._levels: dict[str, LevelInfo] | None = None
        self._mounted_level: str | None = None
        self._scripts: dict[str, str] | None = None

    def levels(self) -> dict[str, LevelInfo]:
        """The levels, by name in the game's own spelling (their folder's name)."""
        if self._levels is None:
            self._levels = {}
            levels = next((p for p in self.mod.iterdir() if p.name.lower() == "levels"), None)
            for folder in sorted(levels.iterdir()) if levels else []:
                if not folder.is_dir():
                    continue
                zips = {p.name.lower(): p for p in folder.glob("*.zip")}
                server, client = zips.get("server.zip"), zips.get("client.zip")
                if server is None:
                    continue
                self._levels[folder.name] = LevelInfo(folder.name, folder, server, client)
        return self._levels

    def level(self, name: str) -> LevelInfo:
        levels = self.levels()
        info = levels.get(name) or next((v for k, v in levels.items() if k.lower() == name.lower()), None)
        if info is None:
            raise Refractor2Error(f"no level {name} in {self.mod}")
        return info

    def mount_level(self, name: str) -> LevelInfo:
        """Mount a level's archives at `levels/<name>` (patch archives of the folder after them)."""
        info = self.level(name)
        if self._mounted_level == info.name:
            return info
        if self._mounted_level is not None:
            prefix = f"levels/{self._mounted_level.lower()}/"
            for key in [k for k in self.fs.files if k.startswith(prefix)]:
                del self.fs.files[key]
        rest = [p for p in info.folder.glob("*.zip") if p.name.lower() not in ("server.zip", "client.zip")]
        for path in [info.server, info.client] + _mount_order(rest):
            if path is not None:
                self.fs.mount(path, f"levels/{info.name}")
        self._mounted_level = info.name
        return info

    def template_script(self, template: str) -> str | None:
        """The objects' script named `<template>.con`, which defines that template."""
        if self._scripts is None:
            self._scripts = {}
            for path in sorted(self.fs.files):
                if path.startswith("objects/") and path.endswith(".con"):
                    self._scripts.setdefault(path.rsplit("/", 1)[-1][:-4], path)
        return self._scripts.get(template.lower())


# ---------------------------------------------------------------------------
# The terrain


@dataclass
class Heightmap:
    """One heightmap of the cluster: its cell, samples a side, scale (x, height, z), bits a sample and file."""

    cell: tuple[int, int]
    size: tuple[int, int] = (0, 0)
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)
    bits: int = 16
    file: str = ""
    heights: np.ndarray | None = None

    def origin(self, extent: float) -> tuple[float, float]:
        """World x and z of sample (0, 0): the cell's middle is `cell x extent` from the world's."""
        w, h = self.size
        return (self.cell[0] * extent - (w - 1) / 2 * self.scale[0], self.cell[1] * extent - (h - 1) / 2 * self.scale[2])


@dataclass
class HeightCluster:
    """
    A level's terrain as `Heightdata.con` sets it up::

        heightmapcluster.addHeightmap <name> <i> <j>   a heightmap in cell (i, j) of the
                                                       cluster, then for it:
        heightmap.setSize <w> <h>                      its samples a side (1025, 513, 257)
        heightmap.setScale <x>/<y>/<z>                 metres between samples, and a step of height
        heightmap.setBitResolution <16|8>              u16 or u8 samples
        heightmap.loadHeightData <file>                the samples, row by row
        heightmapcluster.setSeaWaterLevel <y>          the water's height

    The primary heightmap is cell (0, 0), the play area; the eight around it
    (`HeightmapSecondary_*`) are coarse, 8-bit, and reach as far again on each
    side. A sample's height is its word times the scale's y, no offset; the
    heightmap is centred on the world's origin, columns along +x and rows
    along +z, and a cell (i, j) lies `i` and `j` primary extents along +x and
    +z. Checked on the 23 shipped levels of the two games:

    - the primary's orientation: of the eight ways the square could lie (two
      axes, two signs each), only this one puts the levels' spawn points
      (the game modes' `SpawnPoint` objects) on the ground, with the middle
      sample on the origin (`(size - 1) / 2`): median 0.008 m from the surface
      on an open level (97 % within 0.5 m), every other way 5 to 64 m off;
    - the cells: the secondaries' edges meet the primary's edges with +j
      along +z (median gap 0 to 1 m, a step of their 8-bit heights, in most
      levels) and do not with +j along -z (10 to 150 m).
    """

    primary: Heightmap
    secondary: list[Heightmap] = field(default_factory=list)
    water: float | None = None

    @property
    def extent(self) -> float:
        return (self.primary.size[0] - 1) * self.primary.scale[0]

    def height_at(self, x, z) -> np.ndarray:
        from .legacyterrain import height_at

        x0, z0 = self.primary.origin(self.extent)
        return height_at(self.primary.heights, x0, z0, self.primary.scale[0], x, z)


class _Recorder:
    """Runs a script through `refractorcon` and keeps its commands in order (for `Heightdata.con`)."""

    def __init__(self, read):
        from .refractorcon import Interpreter

        self.rows: list[tuple[str, list[str]]] = []
        rows = self.rows

        class Recording(Interpreter):
            def _command(self, command, argv, folder, path, args):
                rows.append((command.lower(), [self._value(a, args) for a in argv]))
                super()._command(command, argv, folder, path, args)

        self.interpreter = Recording(read)


def read_heights(install: Refractor2Install, level: str) -> HeightCluster:
    """The level's heightmap cluster with its samples read (see `HeightCluster`)."""
    base = f"levels/{level}"
    rec = _Recorder(install.fs.read)
    if not rec.interpreter.run(f"{base}/heightdata.con"):
        raise Refractor2Error(f"{level}: no Heightdata.con")
    maps: list[Heightmap] = []
    water = None
    for command, argv in rec.rows:
        if command == "heightmapcluster.addheightmap" and len(argv) >= 3:
            maps.append(Heightmap((int(float(argv[1])), int(float(argv[2])))))
        elif command == "heightmapcluster.setseawaterlevel" and argv:
            water = float(argv[0])
        elif not maps:
            continue
        elif command == "heightmap.setsize" and len(argv) >= 2:
            maps[-1].size = (int(argv[0]), int(argv[1]))
        elif command == "heightmap.setscale" and argv:
            maps[-1].scale = tuple(float(v) for v in argv[0].split("/")[:3])
        elif command == "heightmap.setbitresolution" and argv:
            maps[-1].bits = int(argv[0])
        elif command == "heightmap.loadheightdata" and argv:
            maps[-1].file = argv[0]
    for m in maps:
        data = install.fs.read(m.file) if m.file else None
        w, h = m.size
        dtype = "<u2" if m.bits == 16 else "u1"
        if data is None or len(data) != w * h * np.dtype(dtype).itemsize or w < 2 or h < 2:
            continue
        m.heights = np.frombuffer(data, dtype).reshape(h, w).astype(np.float32) * np.float32(m.scale[1])
    primary = next((m for m in maps if m.cell == (0, 0) and m.heights is not None), None)
    if primary is None:
        raise Refractor2Error(f"{level}: the primary heightmap does not read")
    return HeightCluster(primary, [m for m in maps if m is not primary and m.heights is not None], water)


#: Samples a side the primary heightmap is drawn with at most, and the step the secondaries are drawn at.
PRIMARY_SIDE = 1025
SECONDARY_STEP = 2


def _grid(heights: np.ndarray, x0: float, z0: float, spacing: float, step: int):
    """(points, faces, normal y) of a heightmap drawn every `step` samples."""
    from .legacylevel import _grid_faces, _normals_y

    sub = heights[::step, ::step]
    rows, cols = sub.shape
    gx, gz = np.meshgrid(x0 + np.arange(cols) * spacing * step, z0 + np.arange(rows) * spacing * step)
    points = np.stack([gx.ravel(), sub.ravel(), gz.ravel()], 1).astype(np.float32)
    return points, _grid_faces(rows, cols, np.ones(sub.shape, bool)), _normals_y(sub, spacing * step).ravel()


def add_terrain(model, cluster: HeightCluster, report: dict, colour_map=None) -> None:
    """The cluster as `ground:terrain` (the primary at up to `PRIMARY_SIDE` samples a side, the secondaries
    coarser), tinted by slope; `colour_map` (image, x0, z0, metres a texel) textures the primary."""
    from .legacylevel import _ground_colours

    p = cluster.primary
    extent = cluster.extent
    step = max(1, int(np.ceil((p.size[0] - 1) / (PRIMARY_SIDE - 1))))
    x0, z0 = p.origin(extent)
    points, faces, ny = _grid(p.heights, x0, z0, p.scale[0], step)
    colours = _ground_colours(points, ny, None)
    if colour_map is not None:
        image, mx0, mz0, texel = colour_map
        h, w = image.shape[:2]
        uvs = np.stack([(points[:, 0] - mx0) / (texel * w), (points[:, 2] - mz0) / (texel * h)], 1)
        model.textures["ground:terrain"] = image
        model.add("ground:terrain", points, faces, colours, uvs)
    else:
        model.add("ground:terrain", points, faces, colours)
    report["terrain"] = f"{p.size[0]}x{p.size[1]} at {p.scale[0]:g} m, drawn at {p.scale[0] * step:g} m"
    far = 0
    for m in cluster.secondary:
        sx0, sz0 = m.origin(extent)
        points, faces, ny = _grid(m.heights, sx0, sz0, m.scale[0], SECONDARY_STEP)
        model.add("ground:terrain far", points, faces, _ground_colours(points, ny, None))
        far += 1
    if far:
        report["terrain"] += f", {far} surrounding heightmaps at {cluster.secondary[0].scale[0] * SECONDARY_STEP:g} m"
    lowest = min(float(np.nanmin(m.heights)) for m in [p] + cluster.secondary)
    if cluster.water is not None and lowest < cluster.water:
        half = extent * (1.5 if cluster.secondary else 0.5)
        corners = np.array([[-half, cluster.water, -half], [half, cluster.water, -half], [half, cluster.water, half],
                            [-half, cluster.water, half]], np.float32)
        from .frostbitelevel import COLOURS

        model.add("water:water", corners, np.array([[0, 2, 1], [0, 3, 2]]), np.array(COLOURS["water:water"], np.float32))
        report["water"] = f"at {cluster.water:g} m"
    model.heightfield = (p.heights, x0, z0, p.scale[0])


# ---------------------------------------------------------------------------
# The placed objects


#: Mesh folders that are not scenery: effects, editor helpers, the sky.
NOT_SURFACE = re.compile(r"(^|/)(effects|develop|sky|soldiers|kits|weapons|vehicles)/|(^|/)common/(glow|flags)/", re.I)


def level_scripts(install: Refractor2Install, level: str, log=print):
    """
    The level's placed objects and every template they use, by running
    `StaticObjects.con` and `Overgrowth/OvergrowthCollision.con` as the game
    does, then each template the level places but does not define from
    `<template>.con` (the level's own folders first, then the objects'), until
    no more are found; a geometry named but not defined, from `<geometry>.con`. Templates still missing then are looked for in the
    editor's list at the top of `StaticObjects.con` (`if v_arg1 == BF2Editor`).
    """
    from .refractorcon import Interpreter, Scripts

    base = f"levels/{level}"
    scripts = Scripts()
    run = Interpreter(install.fs.read, scripts)
    run.run(f"{base}/staticobjects.con")
    if install.fs.exists(f"{base}/overgrowth/overgrowthcollision.con"):
        run.run(f"{base}/overgrowth/overgrowthcollision.con")
    own = {p.rsplit("/", 1)[-1][:-4]: p for p in install.fs.under(base) if p.endswith(".con")}

    def wanted() -> set[str]:
        need, seen = set(), set()

        def visit(name: str, depth: int) -> None:
            key = name.lower()
            if key in seen or depth > 12:
                return
            seen.add(key)
            template = scripts.objects.get(key)
            if template is None:
                need.add(key)
                return
            for child in template.children:
                visit(child.name, depth + 1)

        for obj in scripts.placed:
            visit(obj.template, 0)
        return need

    tried: set[str] = set()
    while True:
        need = wanted() - tried
        if not need:
            break
        for name in sorted(need):
            tried.add(name)
            path = own.get(name) or install.template_script(name)
            if path:
                run.run(path)
    # A geometry the templates name but no script run defines: its own script, by its name.
    for template in list(scripts.objects.values()):
        geometry = (template.geometry or "").lower()
        if geometry and geometry not in scripts.geometries and geometry not in tried:
            tried.add(geometry)
            path = own.get(geometry) or install.template_script(geometry)
            if path:
                run.run(path)
    missing = wanted()
    if missing:
        extra = Scripts()
        Interpreter(install.fs.read, extra).run(f"{base}/staticobjects.con", ["BF2Editor"])
        for key, value in extra.objects.items():
            scripts.objects.setdefault(key, value)
        for key, value in extra.geometries.items():
            scripts.geometries.setdefault(key, value)
    return scripts


def mesh_path(geometry) -> str | None:
    """Where a StaticMesh or BundledMesh geometry template's file is: `<its script's folder>/meshes/<name>.<kind>`."""
    from .staticmesh import KINDS

    kind = geometry.kind.lower()
    if kind not in KINDS:
        return None
    return f"{geometry.folder}/meshes/{geometry.name}.{kind}".lower()


def kind_of(path: str) -> str:
    """The part name (`frostbitelevel.category`) a mesh's path gives; Refractor 2 spells vegetation `vegitation`."""
    from .frostbitelevel import category

    return category(re.sub(r"vegitation", "vegetation", path, flags=re.I), [])


class _Textures:
    """Colour maps (`.dds` in the archives) decoded once each, no larger than `largest` pixels a side."""

    def __init__(self, install: Refractor2Install, largest: int):
        self.install, self.largest = install, largest
        self.images: dict[str, np.ndarray | None] = {}

    def image(self, path: str, alpha: bool) -> np.ndarray | None:
        key = ArchiveFS.key(path)
        if key not in self.images:
            self.images[key] = decode_dds(self.install.fs.read(key), self.largest, alpha)
        return self.images[key]


def decode_dds(data: bytes | None, largest: int, alpha: bool = False) -> np.ndarray | None:
    """A DDS texture (DXT1/3/5 or plain) as 8-bit RGB, or RGBA when `alpha` and its alpha cuts anything out; None
    when it does not decode."""
    if not data:
        return None
    import io

    from PIL import Image

    from .looks import resize_bands

    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            im = im.convert("RGBA")
            if max(im.size) > largest:
                scale = largest / max(im.size)
                im = resize_bands(im, (max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
            rgba = np.asarray(im)
    except (OSError, ValueError, SyntaxError, NotImplementedError):
        return None
    if alpha and (rgba[..., 3] < 128).mean() > 0.01:
        return np.ascontiguousarray(rgba)
    return np.ascontiguousarray(rgba[..., :3])


@dataclass
class _Loaded:
    name: str
    path: str
    mesh: object
    part: str
    #: Triangles of each LOD of the first geom.
    triangles: list[int]
    low: np.ndarray
    high: np.ndarray


def build_refractor2_level(install, name: str, textures: int = 0, budget: int = BUDGET, log=print, kinds: bool = False):
    """
    The level's terrain and placed meshes as a `legacylevel.LegacyLevelModel`
    named in the game's own spelling. `textures`: the largest side of the
    colour maps, in pixels (0: flat colours by kind). `kinds`: meshes kept as
    themselves in the game's own levels of detail (`legacykinds`).
    """
    from types import SimpleNamespace

    from . import legacykinds
    from .frostbitelevel import COLOURS, place
    from .legacylevel import LegacyLevelModel, _choose
    from .refractorcon import placed_geometries
    from .staticmesh import MeshError, read_mesh

    game = install if isinstance(install, Refractor2Install) else Refractor2Install(install)
    info = game.mount_level(name)
    model = LegacyLevelModel(info.name)
    report = model.report
    if game.untested:
        report["note"] = f"{game.title} is read as Battlefield 2 is and has not been tried"
    scripts = level_scripts(game, info.name, log)
    placed = placed_geometries(scripts)
    report["placed objects"] = len(scripts.placed)
    loaded: dict[str, _Loaded] = {}
    copies: dict[str, np.ndarray] = {}
    missing = unread = skipped = 0
    for geometry, rows in sorted(placed.items()):
        template = scripts.geometries.get(geometry)
        path = mesh_path(template) if template is not None else None
        if path is None:
            if template is not None and template.kind.lower() == "skinnedmesh":
                skipped += len(rows)
            else:
                missing += 1
            continue
        if NOT_SURFACE.search(path):
            skipped += len(rows)
            continue
        data = game.fs.read(path)
        if data is None:
            missing += 1
            report.setdefault("missing mesh files", [])
            if len(report["missing mesh files"]) < 5:
                report["missing mesh files"].append(path)
            continue
        try:
            mesh = read_mesh(data, path.rsplit(".", 1)[-1], path)
        except MeshError as exc:
            unread += 1
            log(f"  unread: {exc}")
            continue
        lods = mesh.geoms[0]
        rows = np.array(rows)
        det = np.linalg.det(rows[:, :3, :3])
        rows = rows[np.abs(det) > 1e-9]
        if not len(rows):
            continue
        loaded[geometry] = _Loaded(geometry, path, mesh, kind_of(path), [lod.triangles for lod in lods],
                                   lods[0].low, lods[0].high)
        copies[geometry] = rows
    report["placed meshes"] = len(loaded)
    report["placed copies"] = int(sum(len(v) for v in copies.values()))
    report["meshes missing"] = missing
    if unread:
        report["meshes unread"] = unread
    if skipped:
        report["copies left out (effects, animated, helpers)"] = skipped
    shims = {n: SimpleNamespace(triangles=v.triangles, mesh=SimpleNamespace(high=v.high, low=v.low))
             for n, v in loaded.items()}
    own = legacykinds.own_meshes({n: (len(copies[n]), v.triangles) for n, v in loaded.items()
                                  if legacykinds.may_be_kept(v.part)}, budget) if kinds else {}
    budget = max(budget - sum(sum(loaded[n].triangles[i:]) for n, i in own.items()), budget // 4) if own else budget
    chosen = {**_choose({n: v for n, v in shims.items() if n not in own}, {n: len(v) for n, v in copies.items()}, budget),
              **own}
    looks = _Textures(game, textures) if textures else None
    textured = flat = 0

    def pieces(item: _Loaded, index: int, colour) -> list:
        """What one LOD of a mesh draws, by the colour map (None: flat, in the part's colour)."""
        nonlocal textured, flat
        positions = item.mesh.positions()
        bundled = item.mesh.kind == "bundledmesh"
        groups: dict = {}
        for material, used, faces in item.mesh.sections(0, index):
            texture, uvs = None, None
            if looks is not None:
                path, uvset = material.colour_map(bundled)
                coords = item.mesh.uvs(uvset) if path else None
                wants_alpha = material.alpha != 0 or "alpha" in material.technique.lower()
                if coords is not None and looks.image(path, wants_alpha) is not None:
                    texture, uvs = ArchiveFS.key(path), coords[used]
                    textured += 1
                else:
                    flat += 1
            groups.setdefault(texture, []).append((positions[used], faces, uvs))
        out = []
        for texture, members in groups.items():
            faces, base = [], 0
            for m in members:
                faces.append(m[1] + base)
                base += len(m[0])
            piece = legacykinds.KindPiece(np.concatenate([m[0] for m in members]), np.concatenate(faces), colour)
            if texture is not None:
                piece.texture = f"{item.part} t_{texture.rsplit('/', 1)[-1].rsplit('.', 1)[0]}"
                piece.uvs = np.concatenate([m[2] for m in members])
                model.textures[piece.texture] = looks.images[texture]
            out.append(piece)
        return out

    for n, item in sorted(loaded.items()):
        index = chosen[n]
        if index < 0:
            report["left out for the budget"] = report.get("left out for the budget", 0) + 1
            continue
        if index:
            report["coarser LOD for the budget"] = report.get("coarser LOD for the budget", 0) + 1
        rows = copies[n]
        colour = np.array(COLOURS.get(item.part, COLOURS["structure:props"]), np.float32)
        try:
            drawn = pieces(item, index, colour)
        except MeshError as exc:
            log(f"  unread: {exc}")
            continue
        if n in own:
            levels = [drawn]
            for coarser in range(index + 1, len(item.triangles)):
                try:
                    levels.append(pieces(item, coarser, colour))
                except MeshError:
                    continue
            levels = [level for level in levels if sum(len(p.faces) for p in level)]
            if levels:
                model.kinds.append(legacykinds.LegacyKind(item.path, item.part, levels, rows))
            continue
        flip = np.linalg.det(rows[:, :3, :3]) < 0
        for piece in drawn:
            pts, faces = piece.points, piece.faces
            world = place(pts, rows)
            k = len(pts)
            all_faces = (faces[None, :, :] + (np.arange(len(rows)) * k)[:, None, None]).reshape(-1, 3)
            if flip.any():
                mask = np.repeat(flip, len(faces))
                all_faces[mask] = all_faces[mask][:, ::-1]
            if piece.texture is None:
                model.add(item.part, world, all_faces, colour)
                continue
            model.add(piece.texture, world, all_faces, colour, np.tile(piece.uvs, (len(rows), 1)))
    try:
        cluster = read_heights(game, info.name)
    except Refractor2Error as exc:
        report["terrain"] = f"none ({exc})"
        cluster = None
    if cluster is not None:
        colour_map = terrain_colour_map(game, info.name, cluster, textures) if textures else None
        add_terrain(model, cluster, report, colour_map)
    if looks is not None:
        report["textured sections"] = f"{textured} of {textured + flat}"
        report["colour maps"] = sum(1 for v in looks.images.values() if v is not None)
    report["triangles"] = model.triangles()
    return model


#: The terrain's colour map is drawn this many pixels a side at least, whatever the meshes' maps are held to.
TERRAIN_SIDE = 2048


def terrain_colour_map(install: Refractor2Install, level: str, cluster: HeightCluster, largest: int):
    """
    The primary heightmap's colour map as one image, (image, x0, z0, metres a
    texel), or None. `Colormaps/txAAxBB.dds` are square tiles: `AA` counts
    along +x and `BB` along +z, a tile's columns run along +x and its rows
    along +z, and together they cover the primary heightmap edge to edge.
    Checked on four shipped levels (two of each game): of the 64 ways the
    tiles could be laid and turned, only the 8 that are one turn of this
    layout give seamless joins between neighbouring tiles (mean step 3.6 to
    6.1 of 255 against 12 to 34); the terrain's lightmaps, which share the
    tiling, correlate with the sun's shading of the heightmap in this layout
    (0.27 to 0.83, the next best 0.16 to 0.50), and the colour map's edges
    with the lightmap's edges best in it too. A tile that is not there is
    filled with the mean colour of the others. The map is no larger than
    `largest` or `TERRAIN_SIDE` pixels a side, whichever is more.
    """
    tiles = {}
    for path in install.fs.under(f"levels/{level}/colormaps"):
        m = re.search(r"/tx(\d+)x(\d+)\.dds$", path)
        if m:
            tiles[(int(m.group(1)), int(m.group(2)))] = path
    if not tiles:
        return None
    n = max(max(k) for k in tiles) + 1
    side = max(8, min(512, max(largest, TERRAIN_SIDE) // n))
    image = np.zeros((n * side, n * side, 3), np.uint8)
    have = np.zeros((n, n), bool)
    for (a, b), path in tiles.items():
        tile = decode_dds(install.fs.read(path), side)
        if tile is None:
            continue
        if tile.shape[:2] != (side, side):
            from PIL import Image

            tile = np.asarray(Image.fromarray(tile).resize((side, side)))
        image[b * side : (b + 1) * side, a * side : (a + 1) * side] = tile[..., :3]
        have[b, a] = True
    if not have.any():
        return None
    mean = image.reshape(n, side, n, side, 3).transpose(0, 2, 1, 3, 4)[have].reshape(-1, 3).mean(0)
    for b, a in zip(*np.nonzero(~have)):
        image[b * side : (b + 1) * side, a * side : (a + 1) * side] = mean.astype(np.uint8)
    extent = cluster.extent
    return image, -extent / 2, -extent / 2, extent / (n * side)
