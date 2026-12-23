"""
Battlefield V's house shells: shader graphs that draw from texture arrays.

A house's walls, roofs and rooms are drawn with shader graph presets (`..._housepreset_exterior`,
`..._housedestructionpreset_roof`, `..._interior`, `..._lod`, ...). The material names no colour map: the graph
keeps its own, a pair of texture arrays (`ta_<region>_house<part>_01_cs` colour and `_n` normal), and the material
gives four vector arrays of up to sixteen entries each:

    _ExteriorSlice              the colour array's slice (x)
    _ExteriorTilebreakerSlice   the slice where the overlay breaks the tiling up (exterior and LOD graphs)
    _ExteriorTint1, _ExteriorTint2   two tints (rgb)

The entry is chosen per triangle by a vertex byte: the first byte of usage 0x33, a constant (not interpolated)
input of the pixel shader, so the triangle's first vertex gives it.

Read from the level's shader database (the `shaderdb` res) and the pixel shaders in it:

* which arrays a graph draws: each graph's shader records name exactly one `_cs`/`_n` pair, the part its preset is
  named for (exterior, interior, roof, LOD); a level holds one pair per part and region.
* the colour: ``2 * cs.rgb * lerp(Tint1[i], Tint2[i], m)`` (linear light), sampled with the first texture
  coordinates (the tiling set; the second set is the overlay's 0..1 unwrap). `m` is the normal array's blue channel
  on walls, rooms and LODs; the roof graph takes it from a world-space mask instead, whose mean this draws (0.5).
* the slice: ``cs[slice]`` with the slice an integer; the hardware clamps it to the array. The exterior graph takes
  `_ExteriorSlice` where the overlay texture's alpha is at most 0.7 and `_ExteriorTilebreakerSlice` elsewhere; this
  draws the one that covers more of the overlay. The LOD graph's array holds blocks of slices: a slice below 100
  is drawn as it is, one of 100 or more is remapped into a later block by constants of that shader, which this does
  not read; those are left flat.
* the overlay itself (it darkens and lightens by `_TileBreakerOverlayIntensity`) and the roof's wet and ash mask
  are not drawn.
"""

from __future__ import annotations

import re

import numpy as np

#: The part a house graph draws, from its preset's name; the first that matches wins.
PARTS = (("lod", re.compile(r"lod")), ("roof", re.compile(r"roof")), ("interior", re.compile(r"interior")),
         ("exterior", re.compile(r"exterior")))
#: A house array: `ta_<region>_house<part>_<n>_<cs|n>`.
ARRAY = re.compile(r"(?:^|/)ta_([a-z0-9]+)_house(exterior|interior|roof|lod)_(\d+)_(cs|n)$")
#: Above this overlay alpha the exterior graph takes the tile breaker's slice.
TILEBREAKER_ALPHA = 0.7
#: The roof's tint mix, the mean of the world-space mask it is drawn with.
ROOF_MIX = 0.5
#: LOD slices from here on are remapped by the LOD shader's own constants (see the module's notes).
LOD_REMAP = 100


def house_part(shader: str) -> str | None:
    """The part a house shader graph draws (`exterior`, `interior`, `roof`, `lod`), or None for another shader."""
    tail = shader.rsplit("/", 1)[-1].lower()
    if "house" not in tail:
        return None
    for part, pattern in PARTS:
        if pattern.search(tail):
            return part
    return None


def house_arrays(names, part: str, shader: str = "") -> tuple[str, str | None] | None:
    """
    The (colour, normal) arrays a house graph of `part` draws, among the level's texture names: the only region's
    pair of that part, or the pair of the region the preset is named after. None when the level holds none, or
    several and the preset names none of their regions.
    """
    found: dict[str, dict[str, str]] = {}
    for name in names:
        m = ARRAY.search(name.lower())
        if m and m.group(2) == part:
            found.setdefault(m.group(1), {}).setdefault(m.group(4), name)
    found = {region: pair for region, pair in found.items() if "cs" in pair}
    if not found:
        return None
    if len(found) > 1:
        tail = shader.rsplit("/", 1)[-1].lower()
        own = [region for region in found if re.search(rf"(^|_){re.escape(region)}_", tail)]
        if len(own) != 1:
            return None
        found = {own[0]: found[own[0]]}
    pair = next(iter(found.values()))
    return pair["cs"], pair.get("n")


def entry_slice(part: str, value: float, slices: int) -> int | None:
    """The array slice a graph samples for one `_ExteriorSlice` value: clamped to the array, as the hardware does;
    None for a LOD slice from `LOD_REMAP` on (see the module's notes)."""
    k = int(value)
    if part == "lod" and k >= LOD_REMAP:
        return None
    return int(min(max(k, 0), max(slices - 1, 0)))


def uses_tilebreaker(overlay: np.ndarray | None) -> bool:
    """Whether the exterior graph samples its tile breaker's slice over most of a surface: where the overlay's
    alpha is above `TILEBREAKER_ALPHA`. False without an overlay."""
    if overlay is None or overlay.ndim != 3 or overlay.shape[2] < 4:
        return False
    return bool((overlay[..., 3].astype(np.float32) / 255.0 > TILEBREAKER_ALPHA).mean() > 0.5)


def house_colour(colour: np.ndarray, normal: np.ndarray | None, tint1, tint2, mix: float | None = None) -> np.ndarray:
    """One entry's colour map: ``2 * cs.rgb * lerp(tint1, tint2, m)`` in linear light, back as 8-bit sRGB. `m` is
    the normal map's blue channel (resampled to the colour's size), or `mix` where given or without one."""
    lin = (np.asarray(colour[..., :3], np.float32) / 255.0) ** 2.2
    if mix is None and normal is not None and normal.ndim == 3 and normal.shape[2] >= 3:
        rows = (np.arange(lin.shape[0]) * normal.shape[0]) // lin.shape[0]
        cols = (np.arange(lin.shape[1]) * normal.shape[1]) // lin.shape[1]
        m = normal[rows][:, cols, 2].astype(np.float32)[..., None] / 255.0
    else:
        m = np.float32(0.5 if mix is None else mix)
    t1 = np.asarray(tint1, np.float32).reshape(-1)[:3]
    t2 = np.asarray(tint2, np.float32).reshape(-1)[:3]
    out = 2.0 * lin * (t1 + (t2 - t1) * m)
    return (np.clip(out, 0.0, 1.0) ** (1 / 2.2) * 255.0 + 0.5).astype(np.uint8)


def entry_faces(faces: np.ndarray, index: np.ndarray | None) -> dict[int, np.ndarray]:
    """A section's triangles by the vector-array entry they are drawn with: the vertex byte of each triangle's
    first vertex (0 for every triangle without one)."""
    if index is None or not len(faces):
        return {0: faces}
    first = np.asarray(index)[faces[:, 0]]
    return {int(k): faces[first == k] for k in np.unique(first)}
