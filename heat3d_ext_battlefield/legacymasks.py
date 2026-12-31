"""
Which surface lies where on the ground of Battlefield 3, 4, 1 and V.

These games mix a terrain's ground from its surface layers by painted masks, as Battlefield 6 does; the layout is an
older step of the one `frostbiteterrain.read_masks` reads. The masks' tree is one of the raster trees in the
terrain's streaming resource. From the terrain's square on (four floats)::

    u32 groups, u32 records, u32 pages kept in the resource
    [u32 levels of the coverage pyramid]     Battlefield 1 and V; the two before have four levels
    per group    u16, u16 count, u32 pages; without records the group ends after seven bytes, else
      per record u8 layer, 4 floats box, u8 the layer goes on in the group below, u8 it covers the box whole,
                 [u16 11, Battlefield 3 and 4], the coverage pyramid, one bit a cell
                 u8 has pages here [u32 size, the pages, Battlefield 3]

A group lists the four quadrants of one node of the quadtree, layer by layer, and has a page of 66 x 66 bytes (64 and
a border of one; in five levels of Battlefield 1 and V 72 x 72, a border of four) for every record that does not cover
its box whole.

Where the pages lie: Battlefield 4 keeps a node's own group in the node's chunk, after the height page, its min/max
pyramid and one more raster (`RASTER`; Battlefield 3 has none), or from the chunk's start where it has no height page;
and the groups of its four quadrants, where these are not nodes themselves, in the node's second chunk after the same
for all four. Battlefield 1 and V keep the groups of the four quadrants in the node's chunk, but for some levels that
are laid out as Battlefield 4's (`read_masks` tries both). Four quadrants follow each other in the colour map's
order.

Checked on one level of each game: the groups and records run out exactly at the next raster tree and are as many as
announced; as many records are not whole as there are pages; and of the neighbouring pages of a layer that are not
both flat every one carries the other's edge in its border (103, 5,572 and 3,088 borders; any other place for the
pages agrees on a fiftieth at most). In the larger Battlefield 4 levels the pages of the coarsest steps, a quadrant
of 512 m and more, differ a little along some edges, as they were made from the finer ones one by one: 95 to 97 of a
hundred borders agree there, and all of them below.
"""

from __future__ import annotations

import struct

import numpy as np

from .frostbite import UnsupportedFrostbite
from .frostbiteterrain import (CELL_ORDER, COLOUR_QUADRANTS, LayerMasks, LayerRecord, MaskGroup,
                               _borders_agree)
from .legacyterrain import BF3_COLOUR_BYTES, COLOUR_BYTES

#: Cells a side of a mask page, and the border around them: one, in some levels of Battlefield 1 and V four.
CELLS = 64
BORDERS = (1, 4)
OLD_PYRAMID = 11
#: The sizes of a colour map page, which may be all that is beside a node's masks.
COLOURS = (BF3_COLOUR_BYTES, COLOUR_BYTES)
#: The share of neighbouring pages' borders that must agree for the masks to be used.
BORDERS_AGREE = 0.9
#: The bytes of the raster between a node's heights and its masks, by the cells a side of its height page.
RASTER = {64: 359, 128: 1225, 256: 4491}


def mask_groups(res: bytes, square: tuple[float, float, float, float], generation: str):
    """The groups of the masks' tree by their node's box, and the pages kept in the resource; ({}, {}) without one."""
    pattern = struct.pack("<4f", *square)
    at = -1
    while (at := res.find(pattern, at + 1)) >= 0:
        try:
            return _read_groups(res, at + 16, square, generation in ("bf3", "bf4"))
        except (ValueError, IndexError, struct.error):
            continue
    return {}, {}


def _read_groups(res: bytes, at: int, square, old: bool):
    count, records, _kept = struct.unpack_from("<3I", res, at)
    if not 0 < count <= 1_000_000 or not 0 < records <= 10_000_000:
        raise ValueError("not the masks' tree")
    at += 11
    pyramid = OLD_PYRAMID + 2
    if not old:
        (levels,) = struct.unpack_from("<I", res, at + 1)
        if not 0 < levels < 9:
            raise ValueError("not the masks' tree")
        pyramid = ((4**levels - 1) // 3 + 7) // 8
        at += 4
    groups: dict[tuple, MaskGroup] = {}
    kept: dict[tuple, bytes] = {}
    seen = 0
    for _ in range(count):
        _first, here, pages = struct.unpack_from("<HHI", res, at)
        if here == 0:
            at += 7
            continue
        at += 8
        rows = []
        for _ in range(here):
            layer = res[at]
            box = struct.unpack_from("<4f", res, at + 1)
            deeper, whole = res[at + 17], res[at + 18]
            if deeper > 1 or whole > 1 or (old and struct.unpack_from("<H", res, at + 19)[0] != OLD_PYRAMID):
                raise ValueError("not a record of a mask group")
            rows.append(LayerRecord(layer, box, whole == 1, deeper == 0, 0))
            at += 19 + pyramid
        seen += here
        pages = sum(not r.full for r in rows)
        side = 2 * (rows[0].box[2] - rows[0].box[0])
        if not side > 0:
            raise ValueError("a mask record without a size")
        x = square[0] + np.floor((rows[0].box[0] - square[0]) / side + 1e-6) * side
        z = square[1] + np.floor((rows[0].box[1] - square[1]) / side + 1e-6) * side
        key = (float(x), float(z), float(x + side), float(z + side))
        if key in groups:
            raise ValueError("two mask groups describe one node")
        groups[key] = MaskGroup(pages, rows)
        if res[at]:
            (size,) = struct.unpack_from("<I", res, at + 1)
            if size != pages * (CELLS + 2) ** 2:
                raise ValueError("a mask group's pages are not as large as their count says")
            kept[key] = res[at + 5 : at + 5 + size]
            at += 4 + size
        at += 1
    if seen != records:
        raise ValueError("the mask groups do not hold as many records as announced")
    return groups, kept


def _box(tree, node) -> tuple[float, float, float, float]:
    x0, z0, x1, _z1 = tree.square
    span = (x1 - x0) / 2**node.depth
    return (x0 + node.ix * span, z0 + node.iz * span, x0 + (node.ix + 1) * span, z0 + (node.iz + 1) * span)


def read_masks(tree, res: bytes, read_chunk, generation: str) -> LayerMasks | None:
    """
    Every painted layer's mask, placed; None for a terrain without. `read_chunk(guid)` gives a chunk or None. Refused
    (`UnsupportedFrostbite`) when neighbouring pages do not carry each other's edges.
    """
    groups, kept = mask_groups(res, tree.square, generation)
    if not groups:
        return None
    cells = tree.samples - 2 * tree.border - 1
    if cells not in RASTER:
        raise UnsupportedFrostbite(f"where the ground masks lie beside height pages of {cells} cells is not known")
    before = tree.samples**2 * 2 + (cells // 8 + 1) ** 2 * 4 + (0 if generation == "bf3" else RASTER[cells])
    # Some levels of Battlefield 1 and V are laid out as Battlefield 4's; the borders tell.
    ways = [(True, 1)] if generation in ("bf3", "bf4") else [(own, border) for border in BORDERS for own in (False, True)]
    best = None
    for own, border in ways:
        tiles, pages, agree, compared = _place(tree, groups, kept, read_chunk, before, own, border)
        if best is None or (agree, pages) > best[:2]:
            best = agree, pages, compared, tiles
        if compared and agree >= BORDERS_AGREE * compared:
            break
    agree, _pages, compared, tiles = best
    if compared and agree < BORDERS_AGREE * compared:
        raise UnsupportedFrostbite(
            f"the ground masks' pages do not fit together ({agree:,} of {compared:,} borders agree)")
    return LayerMasks(tiles) if tiles else None


def _place(tree, groups: dict, kept: dict, read_chunk, before: int, own: bool, border: int = 1):
    """The masks' tiles by layer, how many pages they have, how many borders of these agree and how many were compared.
    `before` bytes of a chunk come before its masks; `own`: a node's chunk holds the node's own group, its second one
    those of its quadrants."""
    tiles: dict[int, list] = {}
    edges: dict[tuple, np.ndarray] = {}
    page_side = CELLS + 2 * border
    page_bytes = page_side**2
    x_origin, z_origin = tree.square[:2]
    depth_of = lambda box: int(round(np.log2((tree.square[2] - x_origin) / (box[2] - box[0]))))
    placed = set()

    def place(box, data: bytes | None, at: int) -> int:
        group = groups[box]
        placed.add(box)
        depth = depth_of(box)
        x0, z0, x1, _z1 = box
        half = (x1 - x0) / 2
        named: dict[int, set] = {}
        for record in group.records:
            named.setdefault(record.layer, set()).add(
                (int(round((record.box[0] - x0) / half)), int(round((record.box[1] - z0) / half))))
            if record.full:
                tiles.setdefault(record.layer, []).append((depth, record.box, 255))
                continue
            page = np.frombuffer(data, np.uint8, page_bytes, at).reshape(page_side, page_side)
            at += page_bytes
            side = record.box[2] - record.box[0]
            edges[(side, record.layer, round((record.box[0] - x_origin) / side), round((record.box[1] - z_origin) / side))] = page
            tiles.setdefault(record.layer, []).append((depth, record.box, page[border:-border, border:-border]))
        for layer, present in named.items():
            for qx, qz in CELL_ORDER:
                if (qx, qz) not in present:
                    quad = (x0 + qx * half, z0 + qz * half, x0 + (qx + 1) * half, z0 + (qz + 1) * half)
                    tiles.setdefault(layer, []).append((depth, quad, 0))
        return at

    for box, data in kept.items():
        place(box, data, 0)
    for node in tree.nodes:
        box = _box(tree, node)
        half = (box[2] - box[0]) / 2
        quadrants = [(box[0] + qx * half, box[1] + qz * half, box[0] + (qx + 1) * half, box[1] + (qz + 1) * half)
                     for qx, qz in COLOUR_QUADRANTS]
        for guid, boxes in ((node.chunk, [box] if own else quadrants), (node.second, quadrants if own else [])):
            boxes = [b for b in boxes if b in groups and b not in placed]
            need = sum(groups[b].pages for b in boxes) * page_bytes
            data = read_chunk(guid) if need and guid is not None and any(guid) else None
            if data is None or len(data) < need:
                continue
            heights = before * (4 if guid is node.second else 1)
            # Without a height page the masks come first, alone or with the node's colour map behind them.
            at = heights if len(data) >= heights + need and len(data) - need not in COLOURS else 0
            for b in boxes:
                at = place(b, data, at)
    for box, group in groups.items():
        # Groups without a page need no chunk; one whose chunk is missing leaves the coarser masks standing.
        if box not in placed and group.pages == 0:
            place(box, None, 0)
    return (tiles, len(edges), *_borders_agree(edges, 2 * border))
