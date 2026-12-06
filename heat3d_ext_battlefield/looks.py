"""
The look of a vehicle's surfaces for its model pack: a material per surface - its colour map with the paint baked
in, or a flat colour - in the form `modelpack.Pack.add` writes (`materials`).

Shared by the three games' vehicle readers (`frostbitegear`, `legacygear`); what differs is how each finds a
section's colour map (`frostbitematerial`, `legacytexture`). Here: what kind a surface is by its material's name
(glass, lamp, track, decal, paint), the colours of glass and lamps, and a colour map's paint and average colour.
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
    (linear RGB) with the map's own light and dark kept - its brightness relative to the masked area's average
    scales the paint. Without a mask, the whole map is painted."""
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
