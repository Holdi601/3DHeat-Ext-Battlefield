"""
The look of a vehicle's surfaces for its model pack: a material per surface - its colour map with the paint baked
in, or a flat colour - in the form `modelpack.Pack.add` writes (`materials`).

Shared by the three games' vehicle readers (`frostbitegear`, `legacygear`); what differs is how each finds a
section's colour map (`frostbitematerial`, `legacytexture`). Here: what kind a surface is by its material's name
(glass, lamp, track, decal, paint), the colours of glass and lamps, and a colour map's paint and average colour.

Beside the colour map a material may carry a normal map (`normal`: tangent space, +y up as glTF has it, RGB) and a
roughness/metal map (`mr`: glTF's channels - green roughness, blue metal, red 255), each at most `DETAIL_SIDE` a
side (`normal_map`, `mr_map`), and constant `roughness`/`metallic` where it has no map. Frostbite's normal maps were
checked on the files to be +y up already (their gradients are curl-free read that way, on vehicles of all three
games); two-channel ones (x, y only) get their z rebuilt.
"""

from __future__ import annotations

import re

import numpy as np

GLASS = re.compile(r"glass|window|canopy|windshield|windscreen|visor", re.I)
LIGHT = re.compile(r"headlight|taillight|light|lamp|emissive|beacon|glow|infraredeye|infraeye", re.I)
TRACK = re.compile(r"track|tread|tyre|tire|wheel", re.I)
DECAL = re.compile(r"decal|emblem|logo|letter|insignia|number|marking", re.I)

#: Lamp colours by a word of the material's name (sRGB); a lamp named for none is warm white.
LAMP_COLOURS = (
    (re.compile(r"red", re.I), (0.85, 0.12, 0.10)), (re.compile(r"green", re.I), (0.15, 0.80, 0.25)),
    (re.compile(r"blue", re.I), (0.20, 0.40, 0.95)), (re.compile(r"amber|orange|yellow", re.I), (0.95, 0.65, 0.15)),
    (re.compile(r"infra", re.I), (0.35, 0.08, 0.08)),
)
WARM_WHITE = (1.0, 0.93, 0.78)
#: Glass: a dark blue-grey, a third opaque, both sides drawn.
GLASS_COLOUR = (0.22, 0.27, 0.30)
GLASS_OPACITY = 0.35
#: Untextured surfaces by kind (sRGB).
FLAT = {"track": (0.22, 0.21, 0.20), "paint": (0.45, 0.45, 0.42), "decal": (0.45, 0.45, 0.42)}
#: A colour map whose average is darker than this (0-255) is no lamp's look: the lamp is drawn in its colour.
DARK = 24


def kind_of(*names: str) -> str:
    text = " ".join(n for n in names if n)
    if GLASS.search(text):
        return "glass"
    if DECAL.search(text):
        return "decal"
    if LIGHT.search(text):
        return "light"
    if TRACK.search(text):
        return "track"
    return "paint"


def lamp_colour(name: str) -> tuple[float, float, float]:
    for pattern, colour in LAMP_COLOURS:
        if pattern.search(name):
            return colour
    return WARM_WHITE


def glass(name: str, colour: tuple[float, float, float] | None = None) -> dict:
    """A pane of glass: tinted where the game gives it a tint, transparent, both sides drawn."""
    return {"name": name, "image": None, "colour": colour or GLASS_COLOUR, "alpha": "BLEND", "opacity": GLASS_OPACITY,
            "double": True, "kind": "glass"}


def flat(name: str, kind: str, colour: tuple[float, float, float] | None = None) -> dict:
    """A surface without a colour map: a lamp in its colour, anything else in the kind's colour."""
    if colour is None:
        colour = lamp_colour(name) if kind == "light" else FLAT.get(kind, FLAT["paint"])
    return {"name": name, "image": None, "colour": tuple(colour), "kind": kind}


def to_linear(srgb: np.ndarray) -> np.ndarray:
    return np.asarray(srgb, np.float32) ** 2.2


def to_srgb8(linear: np.ndarray) -> np.ndarray:
    return np.clip(np.clip(linear, 0, 1) ** (1 / 2.2) * 255 + 0.5, 0, 255).astype(np.uint8)


def average(image: np.ndarray, alpha: bool = False) -> tuple[float, float, float]:
    """A colour map's average colour (sRGB 0-1), over its opaque texels when its alpha cuts it out."""
    px = image[..., :3].reshape(-1, 3).astype(np.float32)
    if alpha and image.ndim == 3 and image.shape[2] == 4:
        keep = image[..., 3].reshape(-1) >= 128
        if keep.any():
            px = px[keep]
    return tuple(float(c) for c in (px.mean(0) / 255.0))


def tinted(image: np.ndarray, tint) -> np.ndarray:
    """A colour map times a linear tint, in linear light."""
    rgb = to_srgb8(to_linear(image[..., :3] / 255.0) * np.asarray(tint, np.float32))
    return np.concatenate([rgb, image[..., 3:]], axis=-1) if image.shape[-1] == 4 else rgb


def painted(image: np.ndarray, mask: np.ndarray | None, paint) -> np.ndarray:
    """A grey colour map painted: where `mask` (0-1, the image's size) is on, the texels take the paint's colour
    (linear RGB: one colour, or one per texel, (h, w, 3), for a camouflage pattern or paint scheme) with the map's own
    light and dark kept - its brightness relative to the masked area's average scales the paint. Without a mask, the
    whole map is painted."""
    lin = to_linear(image[..., :3] / 255.0)
    lum = lin @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    m = np.ones(lum.shape, np.float32) if mask is None else np.clip(np.asarray(mask, np.float32), 0, 1)
    if not (m > 0.5).any():
        return image
    ref = float(lum[m > 0.5].mean()) or 1e-3
    shade = np.clip(lum / ref, 0, 2.5)[..., None]
    out = lin * (1 - m[..., None]) + np.asarray(paint, np.float32) * shade * m[..., None]
    rgb = to_srgb8(out)
    return np.concatenate([rgb, image[..., 3:]], axis=-1) if image.shape[-1] == 4 else rgb


#: Normal and roughness/metal maps: their longest side (a colour map's is up to 1,024).
DETAIL_SIDE = 512


def resize_bands(im, size: tuple[int, int], resample):
    """An image resized channel by channel. Pillow weights an RGBA image's colour by its alpha when it resizes,
    so where alpha is 0 the colour came out black: wrong where alpha is data (spec, gloss, masks)."""
    from PIL import Image

    if im.mode != "RGBA":
        return im.resize(size, resample)
    return Image.merge("RGBA", [band.resize(size, resample) for band in im.split()])


def resized(image: np.ndarray, side: int) -> np.ndarray:
    """An image no wider or taller than `side` (as it is when it already fits)."""
    from PIL import Image

    h, w = image.shape[:2]
    if max(h, w) <= side:
        return image
    k = side / max(h, w)
    size = (max(1, round(w * k)), max(1, round(h * k)))
    if image.dtype == np.uint8:
        return np.asarray(resize_bands(Image.fromarray(image), size, Image.BILINEAR))
    chans = image[..., None] if image.ndim == 2 else image
    out = np.stack([np.asarray(Image.fromarray(np.ascontiguousarray(chans[..., c], np.float32)).resize(size, Image.BILINEAR))
                    for c in range(chans.shape[2])], -1)
    return out[..., 0] if image.ndim == 2 else out


def normal_map(image: np.ndarray, two_channel: bool, flip_y: bool = False, side: int = DETAIL_SIDE) -> np.ndarray:
    """A tangent-space normal map as glTF reads it (RGB bytes, +y up) from a game's map: x, y in its first two
    channels (`two_channel`: z rebuilt as sqrt(1 - x^2 - y^2)), else x, y, z in three; `flip_y` for a map with y down."""
    im = resized(np.asarray(image)[..., :3], side).astype(np.float32) / 127.5 - 1.0
    x, y = im[..., 0], im[..., 1]
    if flip_y:
        y = -y
    if two_channel:
        z = np.sqrt(np.clip(1.0 - x * x - y * y, 0.0, 1.0))
    else:
        z = np.clip(im[..., 2], 0.0, 1.0)
    n = np.stack([x, y, z], -1)
    n /= np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-6)
    return np.clip((n + 1.0) * 127.5 + 0.5, 0, 255).astype(np.uint8)


def mr_map(roughness: np.ndarray, metal: np.ndarray | None = None, side: int = DETAIL_SIDE) -> np.ndarray:
    """glTF's roughness/metal map (RGB bytes: R 255, G roughness, B metal) from per-texel roughness and metal (0-1)."""
    r = resized(np.clip(np.asarray(roughness, np.float32), 0, 1), side)
    m = np.zeros_like(r) if metal is None else resized(np.clip(np.asarray(metal, np.float32), 0, 1), side)
    if m.shape != r.shape:
        from PIL import Image

        m = np.asarray(Image.fromarray(m).resize((r.shape[1], r.shape[0]), Image.BILINEAR))
    return np.stack([np.full(r.shape, 255, np.uint8), (r * 255 + 0.5).astype(np.uint8),
                     (np.clip(m, 0, 1) * 255 + 0.5).astype(np.uint8)], -1)


def with_maps(m: dict, normal: np.ndarray | None = None, mr: np.ndarray | None = None, key: str = "") -> dict:
    """A material with its normal and roughness/metal maps (each keyed by `key` so equal maps are written once)."""
    if normal is not None:
        m.update(normal=normal, normal_key=f"{key} n")
    if mr is not None:
        m.update(mr=mr, mr_key=f"{key} mr")
    return m


def textured(name: str, image: np.ndarray, kind: str, cutout: bool = False, key: str | None = None) -> dict:
    """A surface drawn with its colour map; `cutout`: its alpha cuts it out (MASK, both sides)."""
    m = {"name": name, "image": image, "image_key": key or name, "colour": average(image, cutout), "kind": kind}
    if cutout:
        m.update(alpha="MASK", cutoff=0.5, double=True)
    return m


class Looks:
    """A unit's materials, each made once by its key: `index(key, make)` is the material's place in `items`."""

    def __init__(self):
        self.items: list[dict] = []
        self._at: dict = {}
        #: How the surfaces were resolved: textured, flat (no map), failed (a map that did not decode).
        self.counts = {"textured": 0, "flat": 0, "failed": 0}

    def index(self, key, make) -> int:
        if key not in self._at:
            m = make()
            self._at[key] = len(self.items)
            self.items.append(m)
            self.counts["textured" if m.get("image") is not None else "flat"] += 1
        return self._at[key]
