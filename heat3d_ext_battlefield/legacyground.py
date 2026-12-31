"""
The ground's colours in Battlefield 3, 4, 1 and V where the game keeps no colour map of it: its surface layers laid
over each other by their masks, then the roads and marks.

The engine draws the ground with shader graphs it compiles for every mix of layers a place has, named for them:
`<terrain>__0mv_3mv_4mv__2d__0` draws layers 0, 3 and 4 as they are seen from afar, `...__3d__0` near by. The names
of the maps each samples are in the shader database (`shaderdb`). Which map is whose follows from all the mixes
together: a map belongs to the layers without which no mix has it (`layer_maps`); on the levels checked this leaves
no map unexplained, and the masks agree with the names (a layer whose maps are grass is painted as fields, one with
forest seen from above over the hills around).

Each layer is drawn in the mean colour of its colour maps, layer over layer in their order, as the masks say
(`legacymasks`). The graphs also tint, vary and slope-blend their maps by constants inside the compiled shaders, which
are not read. Two things follow from the maps' names instead. A layer without a colour map gets its colour from such a
constant: one whose other maps are named for snow, grass, sand and so on is drawn in that ground's usual colour
(`NAMED`); one with no such map leaves what lies under it. And a cliff's layer is painted over whole mountains, flat
snow fields included, for the shader to show where the ground is steep: it is drawn there only (`CLIFF`).
"""

from __future__ import annotations

import re

import numpy as np

from .frostbite import UnsupportedFrostbite

MIX = re.compile(r"__((?:\d+m[a-z]*_)*\d+m[a-z]*)__(2d|3d)(?:__d)?__\d+$")
#: A colour map's name; one level pack ends its own with the level's.
COLOUR_MAP = re.compile(r"_(d|cs|c|ca|cu|color)(_xp\d+_\d+|_\d+|_skipmipconsole)*$")
#: Paved ground: grey, whatever its colour map keeps in blue.
PAVED = re.compile(r"asphalt|tarmac|concrete")
#: Sand is never bluer than green or greener than red (149, 151, 168 and 168, 176, 97 are packed).
SAND = re.compile(r"sand(?!bag)")
#: The colours of layers that have no colour map, by what their other maps are named for, the first that fits: the
#: means of these games' own colour maps of such ground.
NAMED = ((PAVED, (0.46, 0.46, 0.45)),
         (re.compile(r"snow|_ice_|arctic"), (0.82, 0.81, 0.80)),
         (re.compile(r"grass|meadow|crop|moss"), (0.36, 0.37, 0.20)),
         (re.compile(r"oceanfloor|seabed"), (0.42, 0.40, 0.33)),
         (re.compile(r"cliff|rock|stone"), (0.41, 0.40, 0.39)),
         (re.compile(r"sand|beach|desert"), (0.62, 0.55, 0.45)),
         (re.compile(r"mud|dirt|soil|gravel|ground"), (0.47, 0.41, 0.34)))
SNOW = NAMED[1]
SNOW_RELIEF = re.compile(r"(snow|_ice).*_n[a-z]*(_\d+)*$")
#: How much snow lies on a layer that has a snow's relief map beside the colour map of what is under it (mud): its
#: shader lays the snow, whole but for steep and trodden places. Seen on Battlefield V's Fjell 652, whose play area was
#: brown in a white mountain range.
SNOW_LIES = 0.8
#: Layers drawn on steep ground only, from none of them to whole between these two slopes (metres up a metre along).
CLIFF = re.compile(r"cliff|mountainrock|rock_?(wall|face)")
STEEP = (0.5, 0.9)
#: Layers the shader scatters over the ones below rather than covering them: their masks say where, whole, and noise
#: inside the shader how much. Drawn at `SCATTERED` of their mask.
SCATTER = re.compile(r"soot|burnt|ashes|footprint|tracks")
SCATTERED = 0.5
#: The share of the terrain from which the lowest layer with a colour is taken for the ground under everything.
BASE_SHARE = 0.3
#: Texels a side of the ground picture at most, and rows painted at a time.
LARGEST = 4096
STRIP = 512


def layer_maps(mixes: list[tuple[frozenset[int], list[str]]]) -> dict[int, list[str]]:
    """
    Which maps each layer samples, from (the layers of a mix, the maps its graph samples). A map is a layer's when
    every mix with the layer has it, and at least one that has it holds no other layer that could account for it.
    """
    layers = sorted({k for mix, _ in mixes for k in mix})
    out: dict[int, list[str]] = {}
    for texture in dict.fromkeys(t for _, maps in mixes for t in maps):
        may = {k for k in layers if all(texture in maps for mix, maps in mixes if k in mix)}
        for k in sorted(may):
            if any(k in mix and not (mix & may) - {k} for mix, _ in mixes):
                out.setdefault(k, []).append(texture)
    return out


def terrain_mixes(names, database, kind: str) -> list[tuple[frozenset[int], list[str]]]:
    """The mixes of layers the level has a graph of that kind for (`2d` far, `3d` near), with their maps."""
    out = []
    for name in names:
        m = MIX.search(name.lower())
        if m and m.group(2) == kind and name in database:
            layers = frozenset(int(re.match(r"\d+", part).group()) for part in m.group(1).split("_"))
            out.append((layers, database.textures(name)))
    return out


def is_packed(colour) -> bool:
    """
    Whether a colour map's mean (0..1) is no ground's colour: the map keeps something else in its channels. Some have
    a height or gloss in blue (asphalt 132, 104, 17; snow 174, 161, 38; asphalt 92, 87, 234), others in green or red
    (cliff 66, 145, 53; sand 160, 126, 169; a distant desert 140, 103, 104 or 136, 109, 97; a mountain 113, 128, 127).
    """
    r, g, b = colour
    return bool(b < 0.3 * min(r, g) or b > 1.8 * max(r, g)  # blue missing, or nothing but blue
                or g > 1.25 * r  # greener than any meadow
                or (b >= g and r > 1.15 * g) or (r > 1.24 * g and g - b < 0.5 * (r - g))  # purple, pink
                or (b > 0.95 * g and g > 1.1 * r))  # teal


def mean_colour(image: np.ndarray, maps=()) -> tuple[np.ndarray, bool]:
    """
    A colour map's mean (0..1), and whether it is one. A packed map's (`is_packed`, any asphalt's in a colour: 135, 132,
    67, and a sand's that is no sand's: `SAND`) gives its lightness in the colour of what `maps` are named for, else grey.
    """
    mean = image.reshape(-1, 3).mean(axis=0) / 255.0
    short = [t.rsplit("/", 1)[-1].lower() for t in maps]
    paved, sand = (any(which.search(t) for t in short) for which in (PAVED, SAND))
    r, g, b = mean
    if not (is_packed(mean) or paved and mean.max() - mean.min() > 0.25 * mean.max()
            or sand and (g > 1.01 * r or b > 1.01 * g)):
        return mean, True
    named = named_colour(maps)
    hue = np.array(named) if named is not None else np.ones(3)
    return np.clip(hue * (mean[0] + mean[1]) / (hue[0] + hue[1]), 0, 1), False


def scattered_layers(names, database) -> set[int]:
    """The layers with a colour map of something scattered (`SCATTER`)."""
    out = set()
    for layer, maps in layer_maps(terrain_mixes(names, database, "2d")).items():
        own = [t.rsplit("/", 1)[-1] for t in maps if COLOUR_MAP.search(t)]
        if own and any(SCATTER.search(t) for t in own):
            out.add(layer)
    return out


def cliff_layers(names, database) -> set[int]:
    """The layers whose colour map, or any map where they have none, is a cliff's (`CLIFF`)."""
    out = set()
    for layer, maps in layer_maps(terrain_mixes(names, database, "2d")).items():
        short = [t.rsplit("/", 1)[-1].lower() for t in maps]
        if any(CLIFF.search(t) for t in [t for t in short if COLOUR_MAP.search(t)] or short):
            out.add(layer)
    return out


def named_colour(maps: list[str]) -> tuple[float, float, float] | None:
    """The usual colour of what a layer's maps are named for (`NAMED`), or None."""
    short = [t.rsplit("/", 1)[-1].lower() for t in maps]
    return next((colour for pattern, colour in NAMED if any(pattern.search(t) for t in short)), None)


def steepness(heights, x0: float, z0: float, spacing: float):
    """How much of a cliff's layer shows (0..1) at each height sample, by the slope there."""
    dz, dx = np.gradient(np.nan_to_num(np.asarray(heights, np.float32)), spacing)
    much = np.clip((np.hypot(dx, dz) - STEEP[0]) / (STEEP[1] - STEEP[0]), 0, 1)
    return np.round(much * 255).astype(np.uint8), x0, z0, spacing


def under_snow(colour: np.ndarray, maps: list[str]) -> np.ndarray:
    """A layer's colour with the snow on it (`SNOW_LIES`) where its colour map is a mud's and
    another of its maps a snow's relief (some beaches borrow one)."""
    short = [t.rsplit("/", 1)[-1].lower() for t in maps]
    own = [t for t in short if COLOUR_MAP.search(t)]
    if not own or any("mud" not in t for t in own) or not any(SNOW_RELIEF.search(t) for t in short):
        return colour
    return colour + (np.array(SNOW[1]) - colour) * SNOW_LIES


def layer_colours(names, database, image) -> dict[int, tuple[float, float, float]]:
    """Each layer's mean colour (0..1), from its colour maps as seen from afar, else near by. `image(name)` gives a
    small picture of a texture (8-bit RGB) or None. Where every colour map is packed: their lightness in the colour
    they are named for. Without a colour map: the colour the layer's other maps are named for."""
    out: dict[int, tuple[float, float, float]] = {}
    packed: dict[int, tuple[float, float, float]] = {}
    named: dict[int, tuple[float, float, float]] = {}
    for kind in ("2d", "3d"):
        for layer, maps in layer_maps(terrain_mixes(names, database, kind)).items():
            if layer in out:
                continue
            found = [mean_colour(p, [t]) for t in maps
                     if COLOUR_MAP.search(t) and (p := image(t)) is not None]
            if true := [colour for colour, is_colour in found if is_colour]:
                out[layer] = tuple(float(v) for v in under_snow(np.mean(true, axis=0), maps))
            elif found:
                packed.setdefault(layer, tuple(float(v) for v in np.mean([c for c, _ in found], axis=0)))
            elif layer not in named and (colour := named_colour(maps)) is not None:
                named[layer] = colour
    return named | packed | out


def paint_layers(masks, colours: dict[int, tuple[float, float, float]], under, square, largest: int = LARGEST,
                 scattered=frozenset(), cliffs=frozenset(), steep=None):
    """
    The ground picture `(rgb, x0, z0, spacing)`, texel (r, c) centred on x0 + c x spacing, z0 + r x spacing. `under`
    is a picture of the same kind, drawn where no layer with a colour lies; `cliffs` are drawn as far as `steep`
    (`steepness`) says.
    """
    side = square[2] - square[0]
    finest = min((box[2] - box[0] for tiles in masks.tiles.values() for _d, box, _i in tiles), default=side) / 64
    spacing = finest
    while side / spacing > largest:
        spacing *= 2
    n = int(round(side / spacing))
    rgb = np.empty((n, n, 3), np.uint8)
    lower, ux, uz, us = under
    cols = np.round((square[0] + (np.arange(n) + 0.5) * spacing - ux) / us).astype(np.int64).clip(0, lower.shape[1] - 1)
    rows = np.round((square[1] + (np.arange(n) + 0.5) * spacing - uz) / us).astype(np.int64).clip(0, lower.shape[0] - 1)
    if steep is not None:
        slope, sx, sz, ss = steep
        at = (np.arange(n) + 0.5) * spacing
        slope_cols = np.round((square[0] + at - sx) / ss).astype(np.int64).clip(0, slope.shape[1] - 1)
        slope_rows = np.round((square[1] + at - sz) / ss).astype(np.int64).clip(0, slope.shape[0] - 1)
    for top in range(0, n, STRIP):
        here = min(STRIP, n - top)
        strip = lower[np.ix_(rows[top : top + here], cols)][..., :3].astype(np.float32) / 255.0
        for layer in sorted(colours):
            if layer not in masks.tiles:
                continue
            much = masks.raster(layer, (square[0], square[1] + top * spacing), spacing, (here, n))
            much = np.nan_to_num(much, nan=0.0)[..., None] * (SCATTERED if layer in scattered else 1.0)
            if layer in cliffs and steep is not None:
                much = much * (slope[np.ix_(slope_rows[top : top + here], slope_cols)][..., None] / np.float32(255))
            strip += (np.asarray(colours[layer], np.float32) - strip) * much
        rgb[top : top + here] = np.clip(np.round(strip * 255), 0, 255)
    return rgb, square[0] + spacing / 2, square[1] + spacing / 2, spacing


def lay_marks(picture, decals, layers) -> tuple:
    """The picture with the roads and marks on it."""
    from .frostbitedecals import bake

    rgb, x0, z0, spacing = picture
    out = rgb.copy()
    # `bake` works in floats: in strips, each with the marks that touch it, to keep a 4096 picture in memory.
    v = decals.vertices
    for top in range(0, rgb.shape[0], STRIP):
        strip = rgb[top : top + STRIP]
        low, high = z0 + (top - 1) * spacing, z0 + (top + len(strip)) * spacing
        some = [layer if layer is not None and batch.triangles and
                v["z"][batch.first : batch.first + 3 * batch.triangles].max() >= low and
                v["z"][batch.first : batch.first + 3 * batch.triangles].min() <= high else None
                for batch, layer in zip(decals.batches, layers)]
        if not any(layer is not None for layer in some):
            continue
        baked = bake(decals, some, strip.astype(np.float32) / 255.0,
                     (x0 - spacing / 2, z0 + (top - 0.5) * spacing), spacing)
        out[top : top + STRIP] = np.clip(np.round(baked * 255), 0, 255)
    return out, x0, z0, spacing


class Ground:
    """What a level's files say about the look of its ground: the layers' colours and masks, the marks."""

    def __init__(self, install, level: str, files):
        from . import legacydecals, legacymasks, shaderdb
        from .legacyterrain import _streaming_tree, chunk_table, read_tree
        from .legacytexture import texture_image

        self.notes: list[str] = []
        self.masks = None
        self.colours: dict[int, tuple[float, float, float]] = {}
        self.scattered: set[int] = set()
        self.cliffs: set[int] = set()
        self.decals = None
        self.mark_layers: list = []
        generation = install.generation
        databases = [e for e in files.res.values() if e.res_type == shaderdb.SHADER_DATABASE]
        if not databases:
            return
        database = shaderdb.ShaderDatabase(install.payload(databases[0]), generation)
        pictures: dict[tuple[str, int], np.ndarray | None] = {}

        def image(name: str, side: int = 64):
            if (name, side) not in pictures:
                try:
                    pictures[name, side] = texture_image(install, files.res, files.chunks, generation, name, side)[..., :3]
                except (UnsupportedFrostbite, ValueError, KeyError, OSError):
                    pictures[name, side] = None
            return pictures[name, side]

        res, own = _streaming_tree(install, level)
        tree = read_tree(res, level, generation)
        self.square = tree.square
        table = chunk_table(install)

        def chunk(guid: bytes):
            data = table.get(guid) if guid in table else None
            return install.payload(own[guid]) if data is None and guid in own else data

        try:
            self.masks = legacymasks.read_masks(tree, res, chunk, generation)
        except UnsupportedFrostbite as exc:
            self.notes.append(str(exc))
        if self.masks is not None:
            self.colours = layer_colours(files.ebx, database, image)
            self.scattered = scattered_layers(files.ebx, database)
            self.cliffs = cliff_layers(files.ebx, database)
        for entry in files.res.values():
            if entry.res_type != legacydecals.TERRAIN_DECALS:
                continue
            try:
                self.decals, graphs = legacydecals.read_decals(install.payload(entry), generation, entry.name)
            except UnsupportedFrostbite as exc:
                self.notes.append(str(exc))
                continue
            small = lambda name: image(name, legacydecals.MAP_SIDE)
            drawn = {g: legacydecals.graph_layer(g, database.textures(g), small) for g in dict.fromkeys(graphs)}
            self.mark_layers = [drawn[g] for g in graphs]
            break

    @property
    def layered(self) -> bool:
        return self.masks is not None and any(k in self.masks.tiles for k in self.colours)

    def picture(self, under, heights=None):
        """The layers over `under`; without layers `under` itself. `heights`: (grid, x0, z0, spacing), for the slopes."""
        if not self.layered:
            return under
        # Where only layers without a colour lie the game has left out the ones below: the ground is the lowest layer's.
        base = min(k for k in self.colours if k in self.masks.tiles)
        side = (self.square[2] - self.square[0]) / 64
        if np.nan_to_num(self.masks.raster(base, self.square[:2], side, (64, 64))).mean() >= BASE_SHARE:
            under = (np.full_like(under[0], np.round(np.array(self.colours[base]) * 255)), *under[1:])
        steep = steepness(*heights) if self.cliffs and heights is not None else None
        return paint_layers(self.masks, self.colours, under, self.square, scattered=self.scattered,
                            cliffs=self.cliffs, steep=steep)

    def with_marks(self, picture):
        if self.decals is None or not any(layer is not None for layer in self.mark_layers):
            return picture
        return lay_marks(picture, self.decals, self.mark_layers)
