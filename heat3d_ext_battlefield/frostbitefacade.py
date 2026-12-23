"""
Battlefield 6's palette buildings, coloured as the game's shader colours them.

The backdrop houses and city blocks of Battlefield 6 are drawn by one shader:
in every level checked (seven, among them a desert city, a rural Asian town
and an American suburb) the palette buildings' shader blocks carry the same
parameters, and the game's binding set for those parameters leads, through
the one permutation that names it, to one vertex and one pixel shader. The
pixel shader was read from its DXIL; what follows is its colour, transcribed.

A block names three textures and sixteen parameters, each by an eight-byte
hash of its name (`PARAMS`, `TEXTURES`); the binding set gives each its place
in the shader's constants, which is how they are told apart:

- a palette, 16 x 16 swatches (sRGB), and two 2D arrays (linear): facades and
  roofs. An array slice is not colour: red and green are a normal, blue a
  shade, and on a facade the alpha says which surface a texel is;
- `bands`, eight ints: a vertex's index (`frostbitemesh`, usage 0x33) picks
  one, and 1, 2 or 3 moves the palette lookup a quarter of its height that
  many times (another value, none);
- `columns`, two floats: the palette's columns for a roof's first byte (8 in
  the levels checked) and for a wall's (16);
- `tiling`, the arrays' texture coordinate scale; `facade_slices` and
  `roof_slices`, ints; `shift`, a float that moves every lookup of the block
  along the palette (a different value per house); `gradient`, how dark the
  top of a wall is drawn; `wall_dirt` and `roof_dirt`, how much darker their
  weathered colour is; `by_fourth`, an int that, set, takes the lookup's
  column from the vertex's fourth byte (not set in the levels checked).

A vertex's four palette bytes are x, y, z and w out of 255. A triangle is a
roof where y is above 0.01 (the shader weighs wall against roof by y x 100,
saturated); on a wall x picks the palette column, on a roof y the roof slice.
z runs up a wall and across a roof and weathers both.

Wall (`wall_colour`): the column's centre `c = (floor(x * 16) + 0.5) / 16`;
the facade slice `floor(c * facade_slices)`, clamped to the array (a one-slice
array, an atlas of windows and wall strips, is always its slice 0). With the
texel's alpha `a` and shade `b`:

- a in (5, 120)/255: `2 b P(c + shift + clamp((a - 0.02) / 0.46), q + 0.0625)`
- a in (120, 220)/255: `2 b P(c + shift + clamp((a - 0.48) * 2.5), q + 0.125)`
- else `b` (glass, frames: their shade alone)

where P is the palette, sampled with wrapping, and `q = band / 4 + 0.03`.
The first two are weathered (the colour's value less `wall_dirt`, its
saturation less 0.1) by z times the shader's breakup mask (a shared noise
texture not in the level: its mean, `BREAKUP`), and every colour is
multiplied by `gradient` + (1 - `gradient`)(1 - z).

Roof (`roof_colour`): the slice `floor(y * roof_slices)`, clamped; its colour
the palette at `((floor(x * 8) + 0.5) / 8 + shift, q)` times the slice's shade,
weathered towards a colour whose hue is 0.05 less, saturation 0.2 more and
value `roof_dirt` more by its alpha and an overlay of (1 - z)^2 on the
breakup mask, fully at z = 0.

The colours are baked per triangle group - a facade slice and its palette
lookup, a roof slice and its swatch - and z, which varies across a face, is
carried in the vertex tint (`wall_tints`, `roof_tints`): the gradient exactly,
the weathering as the change it makes to the image's mean. The sampler's
wrapping and the filtering between swatches are the game's states, not read;
wrapping is taken because the lookups run past 1 (c + shift up to 2).
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass

import numpy as np

#: Parameter name hash (eight bytes, before each parameter's tag) -> field.
PARAMS = {
    bytes.fromhex("0670b4c75128d6aa"): "bands",
    bytes.fromhex("da9552e4a6a32969"): "columns",
    bytes.fromhex("a25393345e97c4f2"): "tiling",
    bytes.fromhex("11f5afc29163f83a"): "gradient",
    bytes.fromhex("b78b379ae54cca89"): "roof_slices",
    bytes.fromhex("c813732692ecdac6"): "facade_slices",
    bytes.fromhex("997a949205c9067f"): "by_fourth",
    bytes.fromhex("58ea9ff0a7e49240"): "shift",
    bytes.fromhex("a0ea874759fc5ae2"): "wall_dirt",
    bytes.fromhex("8b122a1ef0074a58"): "roof_dirt",
}
#: Texture parameter name hash -> which texture.
TEXTURES = {
    bytes.fromhex("2ff2f01570220a37"): "facade",
    bytes.fromhex("7712ac845a6b1ab2"): "roof",
    bytes.fromhex("75561692f274a9ab"): "palette",
}
#: Parameter tags: float, float2, int (a bool is an int), and a texture.
_FLOAT, _FLOAT2, _INT, _BOOL, _TEXTURE = (
    bytes.fromhex(h) for h in ("c1b1a014", "4169ab39", "32117934", "4a4fc3a1", "3dd584cc")
)
_ENTRY = re.compile(b"(.{8})(" + b"|".join(re.escape(t) for t in (_FLOAT, _FLOAT2, _INT, _BOOL, _TEXTURE)) + b")", re.S)

#: The breakup mask's mean (its red channel, linear): the noise that spreads
#: the weathering, a texture of the game's shared packages.
BREAKUP = 0.47
#: The shader's thresholds on a facade texel's alpha, out of 255.
FIRST_SURFACE = (5.0, 120.0)
SECOND_SURFACE = (120.0, 220.0)
GLASS = (230.0, 256.0)
#: Lookups are grouped by where they fall in the palette, to this fraction of its width.
LOOKUP_STEP = 1 / 64


@dataclass
class FacadeBlock:
    """A palette building's shader block, as its shader reads it."""

    facade: str
    roof: str | None
    palette: str
    bands: tuple[int, ...] = (0,) * 8
    columns: tuple[float, float] = (8.0, 16.0)
    tiling: tuple[float, float] = (1.0, 1.0)
    gradient: float = 1.0
    roof_slices: int = 1
    facade_slices: int = 1
    by_fourth: bool = False
    shift: float = 0.0
    wall_dirt: float = 0.0
    roof_dirt: float = 0.0


def read_facade_block(block: bytes, by_guid: dict) -> FacadeBlock | None:
    """
    A shader block's facade parameters (`PARAMS`, `TEXTURES`), or None unless
    it carries every one of them and names its facade and palette. An int
    array is laid out as the shader's constants hold it, one value every
    sixteen bytes.
    """
    values: dict[str, object] = {}
    names: dict[str, str] = {}
    for m in _ENTRY.finditer(block):
        name, tag, at = m.group(1), m.group(2), m.end()
        if tag == _TEXTURE:
            if name in TEXTURES:
                for p in range(at + 4, min(len(block) - 15, at + 45)):
                    if block[p : p + 16] in by_guid:
                        names[TEXTURES[name]] = by_guid[block[p : p + 16]]
                        break
            continue
        if name not in PARAMS or at + 8 > len(block):
            continue
        (count,) = struct.unpack_from("<I", block, at + 4)
        data = at + 8
        if tag == _FLOAT and data + 4 <= len(block):
            values[PARAMS[name]] = struct.unpack_from("<f", block, data)[0]
        elif tag == _FLOAT2 and data + 8 <= len(block):
            values[PARAMS[name]] = struct.unpack_from("<2f", block, data)
        elif tag in (_INT, _BOOL) and 0 < count <= 64 and data + 16 * (count - 1) + 4 <= len(block):
            ints = tuple(struct.unpack_from("<i", block, data + 16 * i)[0] for i in range(count))
            values[PARAMS[name]] = ints if count > 1 else ints[0]
    if set(values) != set(PARAMS.values()) or "facade" not in names or "palette" not in names:
        return None
    bands = tuple(values["bands"]) if isinstance(values["bands"], tuple) else (values["bands"],)
    return FacadeBlock(
        facade=names["facade"],
        roof=names.get("roof"),
        palette=names["palette"],
        bands=(bands + (0,) * 8)[:8],
        columns=tuple(float(v) for v in values["columns"]),
        tiling=tuple(float(v) for v in values["tiling"]),
        gradient=float(values["gradient"]),
        roof_slices=int(values["roof_slices"]),
        facade_slices=int(values["facade_slices"]),
        by_fourth=bool(values["by_fourth"]),
        shift=float(values["shift"]),
        wall_dirt=float(values["wall_dirt"]),
        roof_dirt=float(values["roof_dirt"]),
    )


def sample(palette: np.ndarray, u, v) -> np.ndarray:
    """A linear-light palette (H, W, 3) sampled bilinearly at u, v (any shape), wrapping."""
    height, width = palette.shape[:2]
    x = np.asarray(u, np.float64) * width - 0.5
    y = np.asarray(v, np.float64) * height - 0.5
    x0, y0 = np.floor(x), np.floor(y)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]
    x0, y0 = x0.astype(np.int64) % width, y0.astype(np.int64) % height
    x1, y1 = (x0 + 1) % width, (y0 + 1) % height
    top = palette[y0, x0] * (1 - fx) + palette[y0, x1] * fx
    bottom = palette[y1, x0] * (1 - fx) + palette[y1, x1] * fx
    return (top * (1 - fy) + bottom * fy).astype(np.float32)


def rgb_to_hsv(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Hue, saturation and value as the shader computes them (no wrapping of the hue)."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    swap = g < b
    px, py = np.where(swap, b, g), np.where(swap, g, b)
    pz, pw = np.where(swap, -1.0, 0.0), np.where(swap, 2 / 3, -1 / 3)
    first = r < px
    qx, qz, qw = np.where(first, px, r), np.where(first, pw, pz), np.where(first, r, px)
    d = qx - np.minimum(qw, py)
    hue = np.abs((qw - py) / (6 * d + 1e-10) + qz)
    return hue, d / (qx + 1e-10), qx


def hsv_to_rgb(hue, saturation, value) -> np.ndarray:
    """The shader's hue, saturation and value back to colour."""
    h6 = np.asarray(hue)[..., None] * 6.0
    base = np.concatenate(
        [np.clip(np.abs(h6 - 3) - 1, 0, 1), np.clip(2 - np.abs(h6 - 2), 0, 1), np.clip(2 - np.abs(h6 - 4), 0, 1)],
        axis=-1,
    )
    return ((base - 1) * np.asarray(saturation)[..., None] + 1) * np.asarray(value)[..., None]


def band_offset(block: FacadeBlock, index: int) -> float:
    """
    How far down the palette a vertex's band index moves its lookups: 4 over
    the wall columns (a quarter, at 16) a step, for a band of 1 to 3; another
    band, none.
    """
    band = block.bands[min(max(int(index), 0), 7)]
    return band * 4.0 / block.columns[1] if band in (1, 2, 3) else 0.0


def wall_colour(facade: np.ndarray, palette: np.ndarray, lookup: float, band: float, dirt: float,
                fourth: float | None = None):
    """
    A wall's colour over a facade slice (RGBA, 8-bit, linear), with the
    palette (linear RGB, float): `lookup` is the column's centre plus the
    block's shift, `band` the band's offset (`band_offset`), `dirt` the
    block's `wall_dirt`, `fourth` the vertex's fourth byte out of 1 where the
    block takes the column from it. Linear RGB: the colour, and the colour
    weathered (at z = 1 and the breakup's mean).
    """
    a = facade[..., 3].astype(np.float32) / 255.0
    shade = facade[..., 2].astype(np.float32)[..., None] / 255.0
    alpha = a * 255.0
    first = ((alpha > FIRST_SURFACE[0]) & (alpha < FIRST_SURFACE[1]))[..., None]
    second = ((alpha > SECOND_SURFACE[0]) & (alpha < SECOND_SURFACE[1]))[..., None]
    glass = ((alpha > GLASS[0]) & (alpha < GLASS[1]))[..., None]
    if fourth is None:
        u1 = np.clip((first[..., 0] * a - 0.02) * (1 / 0.46), 0.0, 1.0) + lookup
        v1 = band + 0.03 + 0.0625
    else:
        u1, v1 = np.full(a.shape, fourth), band + 0.09375
    one = np.where(first, 2.0 * shade * sample(palette, u1, np.full(a.shape, v1)), shade)
    u2 = np.clip((second[..., 0] * a - 0.48) * 2.5, 0.0, 1.0) + lookup
    two = sample(palette, u2, np.full(a.shape, band + 0.03 + 0.125))
    hue, saturation, value = rgb_to_hsv(one)
    weathered = one + (hsv_to_rgb(hue, saturation - 0.1, value + dirt) - one) * (1 - (second | glass)) * BREAKUP
    clean = np.where(second, 2.0 * one * two, one)
    dirty = np.where(second, 2.0 * weathered * two, weathered)
    return np.clip(clean, 0.0, 1.0), np.clip(dirty, 0.0, 1.0)


def roof_colour(roof: np.ndarray, swatch: np.ndarray, dirt: float):
    """
    A roof's colour over a roof slice (RGBA, 8-bit, linear): the swatch
    (linear RGB) times the slice's shade, and that weathered by the slice's
    alpha (the shader's weathering at z = 0, its fullest). Returns the
    weathered colour and the colour unweathered, linear RGB.
    """
    shade = roof[..., 2].astype(np.float32)[..., None] / 255.0
    weight = roof[..., 3].astype(np.float32)[..., None] / 255.0
    plain = shade * np.asarray(swatch, np.float32)
    hue, saturation, value = rgb_to_hsv(plain)
    worn = hsv_to_rgb(hue - 0.05, saturation + 0.2, value + dirt)
    return np.clip(plain + (worn - plain) * weight, 0.0, 1.0), np.clip(plain, 0.0, 1.0)


def overlay(base, blend):
    """The shader's overlay of `blend` on `base`."""
    base = np.asarray(base, np.float32)
    return np.where(base < 0.5, 2 * base * blend, 1 - 2 * (1 - base) * (1 - blend))


def wall_tints(block: FacadeBlock, z: np.ndarray, ratio: np.ndarray) -> np.ndarray:
    """
    Per vertex, its wall's tint: the gradient (`gradient` at the top, z = 1)
    times the weathering, z of the way to `ratio` (the weathered image's mean
    over the clean one's, per channel).
    """
    z = np.asarray(z, np.float32)[:, None]
    gradient = block.gradient + (1 - block.gradient) * np.clip(1 - z, 0, 1)
    return (gradient * (1 + (np.asarray(ratio, np.float32) - 1) * z)).astype(np.float32)


def roof_tints(z: np.ndarray, worn: np.ndarray, plain: np.ndarray) -> np.ndarray:
    """
    Per vertex, its roof's tint over the image baked at z = 0 (`roof_colour`'s
    first): the weathering's weight is an overlay of (1 - z)^2 on the breakup
    mask, 1 at z = 0; `worn` and `plain` are the two images' means, per channel.
    """
    z = np.asarray(z, np.float32)[:, None]
    weight = overlay((1 - z) ** 2, BREAKUP)
    worn, plain = np.asarray(worn, np.float32), np.asarray(plain, np.float32)
    return ((plain + (worn - plain) * weight) / np.maximum(worn, 1e-6)).astype(np.float32)


def facade_groups(block: FacadeBlock, bytes4: np.ndarray, index: np.ndarray | None, faces: np.ndarray,
                  facade_count: int, roof_count: int) -> list:
    """
    How a section's triangles are coloured: a list of (key, triangle mask),
    a key ("wall", facade slice, lookup, band, fourth) or ("roof", roof
    slice, palette u, band). Each triangle by its first vertex: the shader
    takes x, y and w at each corner, which agree on the triangles checked.
    `index` is the vertices' band index (None: all 0).
    """
    first = bytes4[faces[:, 0]].astype(np.float64) / 255.0
    x, y, w = first[:, 0], first[:, 1], first[:, 3]
    roofness = np.clip(y * 100.0, 0.0, 1.0)
    roof = roofness >= 0.5
    bands = np.zeros(len(faces)) if index is None else np.array(
        [band_offset(block, i) for i in np.asarray(index)[faces[:, 0]]]
    )
    wall_columns, roof_columns = block.columns[1], block.columns[0]
    centre = (np.floor(x * (1 - roofness) * wall_columns) + 0.5) / wall_columns
    slices = np.minimum(np.floor(centre * block.facade_slices), max(1, facade_count) - 1)
    lookup = np.round(((centre + block.shift) % 1.0) / LOOKUP_STEP) * LOOKUP_STEP
    fourth = np.round(w * 255) / 255 if block.by_fourth else np.full(len(faces), -1.0)
    roof_u = (np.floor(roofness * x * roof_columns) + 0.5) / roof_columns + block.shift
    roof_u = np.round((roof_u % 1.0) * 256) / 256
    roof_slices = np.minimum(np.floor(y * block.roof_slices), max(1, roof_count) - 1)
    table = np.where(
        roof[:, None],
        np.stack([np.ones(len(faces)), roof_slices, roof_u, bands, np.full(len(faces), -1.0)], axis=1),
        np.stack([np.zeros(len(faces)), slices, lookup, bands, fourth], axis=1),
    )
    if not len(faces):
        return []
    unique, inverse = np.unique(table, axis=0, return_inverse=True)
    inverse = inverse.reshape(-1)
    groups = []
    for n, row in enumerate(unique):
        if row[0]:
            key = ("roof", int(row[1]), float(row[2]), float(row[3]))
        else:
            key = ("wall", int(row[1]), float(row[2]), float(row[3]), float(row[4]))
        groups.append((key, inverse == n))
    return groups
