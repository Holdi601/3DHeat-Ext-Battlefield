"""Battlefield 6's palette buildings coloured by their shader's rule (`frostbitefacade`), and the vertex index byte.

Synthetic data only: shader blocks, textures and meshes made here.
"""

from __future__ import annotations

import struct

import numpy as np

from heat3d_ext_battlefield import frostbitefacade as ff
from heat3d_ext_battlefield.frostbitemesh import Lod, Section, decode_sections

_TAGS = {"float": "c1b1a014", "float2": "4169ab39", "int": "32117934", "bool": "4a4fc3a1", "texture": "3dd584cc"}
_HASH = {v: k for k, v in ff.PARAMS.items()}
_TEX = {v: k for k, v in ff.TEXTURES.items()}
_GUIDS = {"facade": b"F" * 16, "roof": b"R" * 16, "palette": b"P" * 16}
_NAMES = {b"F" * 16: "x/ta_facade_01", b"R" * 16: "x/ta_roof_01", b"P" * 16: "x/t_palette_01"}


def _entry(name_hash: bytes, tag: str, count: int, data: bytes) -> bytes:
    # name hash, tag, four bytes (flags, a short hash), the count, the data.
    return name_hash + bytes.fromhex(_TAGS[tag]) + b"\x00\x00\x11\x22" + struct.pack("<I", count) + data


def _ints(values) -> bytes:
    # The shader's constant layout: an int every sixteen bytes, the last four bytes alone.
    out = b"".join(struct.pack("<i", v) + bytes(12) for v in values)
    return out[:-12]


def _block(skip: str = "", roof: bool = True, **values) -> bytes:
    v = dict(bands=(0, 1, 2, 3, 4, 0, 0, 0), columns=(8.0, 16.0), tiling=(2.0, 0.5), gradient=0.6, roof_slices=2,
             facade_slices=5, by_fourth=0, shift=0.25, wall_dirt=-0.25, roof_dirt=-0.15)
    v.update(values)
    out = b"\x00" * 7
    for field in ff.PARAMS.values():
        if field == skip:
            continue
        value = v[field]
        if field in ("columns", "tiling"):
            out += _entry(_HASH[field], "float2", 1, struct.pack("<2f", *value))
        elif field in ("gradient", "shift", "wall_dirt", "roof_dirt"):
            out += _entry(_HASH[field], "float", 1, struct.pack("<f", value))
        elif field == "by_fourth":
            out += _entry(_HASH[field], "bool", 1, struct.pack("<i", value))
        elif isinstance(value, tuple):
            out += _entry(_HASH[field], "int", len(value), _ints(value))
        else:
            out += _entry(_HASH[field], "int", 1, struct.pack("<i", value))
        out += b"\x00" * 3
    for which in ("facade", "roof", "palette"):
        if which == "roof" and not roof:
            continue
        out += _entry(_TEX[which], "texture", 1, bytes(6) + _GUIDS[which] + bytes(8))
    return out


def test_a_block_gives_every_parameter_by_its_hash():
    block = ff.read_facade_block(_block(), _NAMES)
    assert block is not None
    assert (block.facade, block.roof, block.palette) == ("x/ta_facade_01", "x/ta_roof_01", "x/t_palette_01")
    # Eight ints laid out one every sixteen bytes.
    assert block.bands == (0, 1, 2, 3, 4, 0, 0, 0)
    assert block.columns == (8.0, 16.0) and block.tiling == (2.0, 0.5)
    assert (block.roof_slices, block.facade_slices, block.by_fourth) == (2, 5, False)
    assert np.isclose(block.shift, 0.25) and np.isclose(block.wall_dirt, -0.25) and np.isclose(block.gradient, 0.6)


def test_a_block_missing_a_parameter_or_its_facade_is_not_read():
    assert ff.read_facade_block(_block(skip="shift"), _NAMES) is None
    names = {k: v for k, v in _NAMES.items() if k != b"F" * 16}
    assert ff.read_facade_block(_block(), names) is None
    # No roof array: still read, its roofs drawn from the palette alone.
    block = ff.read_facade_block(_block(roof=False), _NAMES)
    assert block is not None and block.roof is None


def test_a_band_index_moves_the_lookup_a_quarter_a_step():
    block = ff.read_facade_block(_block(), _NAMES)
    assert [ff.band_offset(block, i) for i in range(6)] == [0.0, 0.25, 0.5, 0.75, 0.0, 0.0]
    # Past the eighth: the last.
    assert ff.band_offset(block, 12) == 0.0


def _faces_and_bytes():
    # Two wall triangles (y 0) and one roof (y above 0.01), the fourth byte 255 as on the rural houses.
    bytes4 = np.array([
        [200, 0, 0, 255], [200, 0, 255, 255], [200, 0, 128, 255],
        [40, 0, 0, 255], [40, 0, 255, 255], [40, 0, 128, 255],
        [0, 200, 0, 255], [0, 200, 255, 255], [0, 200, 128, 255],
    ], np.uint8)
    faces = np.arange(9).reshape(3, 3)
    return bytes4, faces


def test_walls_and_roofs_are_told_apart_by_the_second_byte():
    block = ff.read_facade_block(_block(), _NAMES)
    bytes4, faces = _faces_and_bytes()
    groups = dict(ff.facade_groups(block, bytes4, np.zeros(9, np.uint8), faces, 5, 2))
    keys = sorted(groups, key=str)
    walls = [k for k in keys if k[0] == "wall"]
    roofs = [k for k in keys if k[0] == "roof"]
    assert len(walls) == 2 and len(roofs) == 1
    # Column centre (floor(x * 16) + 0.5) / 16, the slice floor(centre * 5): x 200/255 -> column 12 -> slice 3.
    by_mask = {tuple(np.flatnonzero(m)): k for k, m in groups.items()}
    assert by_mask[(0,)][1] == 3 and by_mask[(1,)][1] == 0
    # The roof slice floor(y * roof_slices): 200/255 * 2 -> 1.
    assert by_mask[(2,)][:2] == ("roof", 1)


def test_a_one_slice_facade_atlas_is_always_its_first_slice():
    block = ff.read_facade_block(_block(), _NAMES)
    bytes4, faces = _faces_and_bytes()
    groups = ff.facade_groups(block, bytes4, None, faces, 1, 1)
    assert {k[1] for k, _m in groups} == {0}


def test_a_wall_colour_follows_the_texel_surface():
    # A palette of one colour; texels: first surface, second surface and glass.
    palette = np.full((16, 16, 3), 0.25, np.float32)
    facade = np.array([[[0, 0, 128, 60], [0, 0, 64, 170], [0, 0, 200, 250]]], np.uint8)
    clean, dirty = ff.wall_colour(facade, palette, 0.5, 0.0, -0.25)
    b = 128 / 255
    assert np.allclose(clean[0, 0], 2 * b * 0.25, atol=1e-4)
    # The second surface multiplies the first's colour (here the shade alone) by twice the palette.
    assert np.allclose(clean[0, 1], 2 * (64 / 255) * 0.25, atol=1e-4)
    assert np.allclose(clean[0, 2], 200 / 255, atol=1e-4)
    # Weathering darkens the plaster, not the glass.
    assert (dirty[0, 0] < clean[0, 0]).all() and np.allclose(dirty[0, 2], clean[0, 2])


def test_a_roof_colour_is_the_swatch_times_the_shade_weathered_by_alpha():
    roof = np.array([[[0, 0, 255, 0], [0, 0, 128, 255]]], np.uint8)
    worn, plain = ff.roof_colour(roof, np.array([0.5, 0.25, 0.1], np.float32), -0.15)
    assert np.allclose(worn[0, 0], [0.5, 0.25, 0.1], atol=1e-4)
    assert np.allclose(plain[0, 1], np.array([0.5, 0.25, 0.1]) * 128 / 255, atol=1e-4)
    assert not np.allclose(worn[0, 1], plain[0, 1])


def test_a_wall_is_darker_at_its_top_by_the_gradient():
    block = ff.read_facade_block(_block(), _NAMES)
    tints = ff.wall_tints(block, np.array([0.0, 1.0]), np.ones(3))
    assert np.allclose(tints[0], 1.0) and np.allclose(tints[1], 0.6)


def test_the_index_byte_is_read_per_vertex():
    # One section of three vertices: position (float3) and the four-byte index element (usage 0x33).
    stride = 16
    vertices = b"".join(struct.pack("<3f", *p) + bytes([k, 9, 9, 9]) for k, p in
                        enumerate([(0, 0, 0), (1, 0, 0), (0, 1, 0)]))
    indices = struct.pack("<3H", 0, 1, 2)
    section = Section("mat", stride, 1, 0, 0, 3, [(1, 3, 0, 0), (0x33, 12, 12, 0)], [stride])
    lod = Lod(b"C" * 16, 0x21, len(indices), len(vertices), [section], {0})
    (geometry,) = decode_sections(lod, vertices + indices)
    assert geometry.bands.tolist() == [0, 1, 2]


def test_a_section_is_drawn_per_slice_and_lookup_with_its_tints():
    from heat3d_ext_battlefield.frostbitelevel import LevelModel, _facade_drawings
    from heat3d_ext_battlefield.frostbitemesh import SectionGeometry
    from heat3d_ext_battlefield.frostbitematerial import MaterialLinks

    block = ff.read_facade_block(_block(), _NAMES)
    links = MaterialLinks()
    links.facades[b"k" * 8] = block
    model = LevelModel()
    # The textures already read: a palette (sRGB), five facade slices and two roof slices (linear RGBA).
    model.images[block.palette] = np.full((16, 16, 3), 128, np.uint8)
    model.arrays[block.facade] = [np.full((4, 4, 4), (0, 0, 128, 60), np.uint8) for _ in range(5)]
    model.arrays[block.roof] = [np.full((4, 4, 4), (0, 0, 200, 0), np.uint8) for _ in range(2)]
    bytes4, faces = _faces_and_bytes()
    section = SectionGeometry(0, "m", np.zeros((9, 3), np.float32), faces, np.ones((9, 2), np.float32),
                              palette=bytes4, bands=np.zeros(9, np.uint8))
    drawings = _facade_drawings(None, links, model, b"k" * 8, section, 64)
    assert len(drawings) == 3
    names = [d[0] for d in drawings]
    assert sum(" slice " in n and n.startswith(block.facade) for n in names) == 2
    assert sum(n.startswith(block.roof) for n in names) == 1
    # The texture coordinates are the block's tiling over the first set; every triangle drawn once.
    assert np.allclose(drawings[0][1][0], [2.0, 0.5])
    assert sorted(int(np.flatnonzero(d[2])[0]) for d in drawings) == [0, 1, 2]
    # The walls' tints darken their tops (z = 1) by the gradient.
    wall = next(d for d in drawings if d[0].startswith(block.facade))
    assert wall[3] is not None and wall[3][1].max() < wall[3][0].max()
    # A block not linked: nothing drawn this way.
    assert _facade_drawings(None, links, model, b"j" * 8, section, 64) == []
