"""
The roads and marks laid on the ground of Battlefield 3, 4, 1 and V.

A terrain's `.decals` res (type 0x15E1F32E, the type Battlefield 6 uses for a later layout, `frostbitedecals`) holds
them as triangles from above::

    f32, u32 0, u32 version, u8, u32 records
    per record   shader graph names, each ending in a zero byte (two in Battlefield 3, three in 4, four in 1 and V;
                 the first draws the colour, the rest are empty, depth or scatter graphs)
                 u32 first index, u32 triangles, two boxes of six floats, f32,
                 Battlefield 3: u32 first vertex, u32 the vertex after the last
                 the later ones: u32 where the vertices begin in bytes, u32 their bytes, then one flag byte in
                 Battlefield 4 and three in 1 and V, the second of which says whether the vertices have tangents
    u32 bytes of vertices, u32 bytes of indices, the vertices, the indices (u32; counted from the record's first
    vertex, in Battlefield 3 from the first of all)

A vertex is x and z, [16 bytes of tangents in 1 and V], u and v, and four half floats; the first of them is how much
of the mark is there (it falls to nothing at a track's end, and runs a little over 1 or under 0). Read on one level
of each game: every record's first index follows the one before, and no index points past its record's vertices.

What a mark looks like is its graph's (`shaderdb`): the colour map, and in Battlefield 1 and V the road's shape
across its width, the blue channel of the graph's normal map (`_nah`, `_nrh`, `_nx`). A graph whose only map is a set
of masks is drawn white where it is named for lines and not at all otherwise.
"""

from __future__ import annotations

import re
import struct

import numpy as np

from .frostbite import UnsupportedFrostbite
from .frostbitedecals import TERRAIN_DECALS, VERTEX, Batch, Decals, Layer
from .groundcheck import mask_colours

#: Per game: the graph names a record has, the flag bytes that end it, the size of a vertex and where its u, v and
#: its four half floats lie.
FORMS = {"bf3": (2, 0, 24, 8, 16), "bf4": (3, 1, 24, 8, 16), "bf1": (4, 3, 40, 24, 32), "bfv": (4, 3, 40, 24, 32)}
#: The last three for a record of Battlefield 1 and V whose vertices have no tangents.
BARE = (24, 8, 16)
COLOUR = re.compile(r"_(d|c|cs|ca|cu|color)(_\d+|_skipmipconsole)*$")
SHAPE = re.compile(r"_(nah|nrh|nx|na|nma)(_\d+|_skipmipconsole)*$")
LINES = re.compile(r"line|crossing|marking")
#: What several graphs carry for the ash and snow laid on everything, not the mark's own.
WEATHER = re.compile(r"(^|/)(light|heavy)?(ash|snow)(light|heavy)?_")
#: Texels a side of the maps the marks are drawn with: roads are a few texels of the ground picture wide.
MAP_SIDE = 32


def read_decals(res: bytes, generation: str, name: str = "decals") -> tuple[Decals, list[str]]:
    """The marks as `frostbitedecals.bake` draws them, one batch a record, and each batch's shader graph."""
    if generation not in FORMS:
        raise UnsupportedFrostbite(f"{name}: no decal form is known for {generation}")
    names, flags, stride, uv_at, rgba_at = FORMS[generation]
    try:
        (count,) = struct.unpack_from("<I", res, 13)
        at = 17
        rows = []
        for _ in range(count):
            graph = ""
            for k in range(names):
                end = res.index(b"\0", at)
                if k == 0:
                    graph = res[at:end].decode("ascii")
                at = end + 1
            first, triangles = struct.unpack_from("<II", res, at)
            a, b = struct.unpack_from("<II", res, at + 60)
            form = BARE if flags == 3 and not res[at + 69] else (stride, uv_at, rgba_at)
            at += 68 + flags
            rows.append((graph, first, triangles, a, b, form))
        vertex_bytes, index_bytes = struct.unpack_from("<II", res, at)
        raw = res[at + 8 : at + 8 + vertex_bytes]
        index = np.frombuffer(res, "<u4", index_bytes // 4, at + 8 + vertex_bytes).astype(np.int64)
    except (struct.error, ValueError, IndexError, UnicodeDecodeError) as exc:
        raise UnsupportedFrostbite(f"{name}: not the decal layout this reads ({exc})") from None

    out, batches, graphs, total = [], [], [], 0
    for graph, first, triangles, a, b, form in rows:
        here = index[first : first + 3 * triangles]
        low, high = (a * stride, b * stride) if generation == "bf3" else (a, a + b)
        if generation == "bf3":
            here = here - a
        vertices = _vertices(raw[low:high], *form)
        if len(here) != 3 * triangles or (len(here) and (here.min() < 0 or here.max() >= len(vertices))):
            raise UnsupportedFrostbite(f"{name}: a mark's triangles name vertices of another")
        here = here.reshape(-1, 3)
        # A few marks have triangles at no place (Battlefield V's roads of stone in Provence).
        here = here[(np.isfinite(vertices["x"][here]) & np.isfinite(vertices["z"][here])).all(axis=1)].ravel()
        triangles = len(here) // 3
        out.append(vertices[here])
        batches.append(Batch(total, triangles, 1.0))
        graphs.append(graph)
        total += 3 * triangles
    return Decals(np.concatenate(out) if out else np.zeros(0, VERTEX), batches), graphs


def _vertices(data: bytes, stride: int, uv_at: int, rgba_at: int) -> np.ndarray:
    raw = np.frombuffer(data, np.uint8, len(data) // stride * stride).reshape(-1, stride)

    def column(offset: int, kind: str, n: int) -> np.ndarray:
        size = np.dtype(kind).itemsize * n
        return np.ascontiguousarray(raw[:, offset : offset + size]).view(kind).reshape(-1, n)

    vertices = np.zeros(len(raw), VERTEX)
    place, uv, much = column(0, "<f4", 2), column(uv_at, "<f4", 2), column(rgba_at, "<f2", 4)
    vertices["x"], vertices["z"], vertices["u"], vertices["v"] = place[:, 0], place[:, 1], uv[:, 0], uv[:, 1]
    vertices["rgba"] = np.clip(np.nan_to_num(much[:, :1]), 0, 1)
    return vertices


def graph_layer(graph: str, textures: list[str], image) -> Layer | None:
    """
    What a graph paints, from the maps it samples; None when that is not known. `image(name)` gives a small picture
    of a texture (8-bit RGB) or None.
    """
    own = [t for t in textures if not WEATHER.search(t)]
    shape = next((t for t in own if SHAPE.search(t)), None)
    colour = next((p for t in own if COLOUR.search(t) and (p := image(t)) is not None), None)
    if colour is None:
        colour = next((p for t in own if t != shape and not re.search(r"_n$", t) and (p := image(t)) is not None), None)
    if colour is None:
        return None
    if mask_colours(colour.astype(np.int16)).mean() > 0.1 or colour.astype(np.int16).std(axis=2).mean() > 25:
        if not LINES.search(graph.lower()):
            return None
        return Layer(None, (0.9, 0.9, 0.88), colour[..., 0], False, 1.0)
    opacity = image(shape) if shape is not None else None
    return Layer(colour, None, None if opacity is None else opacity[..., 2], False, 1.0)
