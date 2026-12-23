"""Palette buildings drawn through their facade and roof arrays, and block tints carried in the vertices.

Synthetic data only: tiny textures, palettes and meshes made here.
"""

from __future__ import annotations

import json
import struct

import numpy as np

from heat3d_ext_battlefield.frostbitelevel import (
    FACADE_ROW_STEP,
    FACADE_STEPS,
    PALETTE_CELLS,
    ROOF_FLAG,
    ROOF_FLOOR,
    TINT_GAMMA,
    TINTED,
    TINTED_BRIGHT,
    LevelModel,
    Piece,
    _tint_suffix,
    brighten_tints,
    facade_image,
    facade_slice,
    palette_building,
    roof_image,
    roof_tints,
    untile,
    used_slices,
    write_level,
)
from heat3d_ext_battlefield.frostbitematerial import (
    TEXTURE_ARRAY,
    MaterialLinks,
    TextureInfo,
    decode_texture_array,
    read_texture_header,
)


def _bc4(value: int, blocks: int) -> bytes:
    """`blocks` BC4 blocks of one grey value (both endpoints the value, every index 0)."""
    return (bytes([value, value]) + bytes(6)) * blocks


def _array_info(slices: int = 2) -> TextureInfo:
    # 8 x 8, two mips: 4 blocks then 1 block of 8 bytes, a slice.
    return TextureInfo("t/ta_facade", TEXTURE_ARRAY, 62, 8, 8, 2, b"", (32, 8), slices=slices)


def test_an_array_holds_each_mip_of_every_slice_in_turn():
    info = _array_info()
    chunk = _bc4(10, 4) + _bc4(200, 4) + _bc4(11, 1) + _bc4(201, 1)
    largest = decode_texture_array(info, chunk, 8)
    assert [s.shape for s in largest] == [(8, 8, 4), (8, 8, 4)]
    assert (largest[0][..., 0] == 10).all() and (largest[1][..., 0] == 200).all()
    smaller = decode_texture_array(info, chunk, 4)
    assert [int(s[0, 0, 0]) for s in smaller] == [11, 201]
    # A chunk without the largest mips starts at the next one.
    tail = decode_texture_array(info, _bc4(12, 1) + _bc4(202, 1), 8)
    assert [s.shape[:2] for s in tail] == [(4, 4), (4, 4)] and [int(s[0, 0, 0]) for s in tail] == [12, 202]


def test_a_texture_header_gives_its_slices():
    res = bytearray(180)
    struct.pack_into("<II", res, 8, TEXTURE_ARRAY, 66)
    struct.pack_into("<HHHHBB", res, 22, 512, 512, 5, 5, 10, 0)
    struct.pack_into("<I", res, 56, 262144)
    info = read_texture_header(bytes(res))
    assert info.kind == TEXTURE_ARRAY and info.slices == 5
    struct.pack_into("<HH", res, 26, 1, 1)
    assert read_texture_header(bytes(res)).slices == 1


def test_a_palette_block_names_its_facade_and_roof_arrays():
    links = MaterialLinks()
    names = ["x/bd_town_palette", "x/ta_bd_roof_01", "x/ta_bd_facade_01", "x/t_concrete_cs"]
    links.headers = {
        n: TextureInfo(n, TEXTURE_ARRAY if "/ta_" in n else 0, 66, 64, 64, 1, b"", (4096,)) for n in names
    }
    links.blocks[b"P" * 8] = names
    links.blocks[b"Q" * 8] = [names[0], names[3]]
    assert links.palette_arrays(b"P" * 8) == ("x/ta_bd_facade_01", "x/ta_bd_roof_01")
    assert links.palette_arrays(b"Q" * 8) is None


def test_walls_go_by_palette_column_and_roofs_by_roof_slice():
    # Four triangles: walls of columns 0, 4 and 15 (first byte 0, 70, 255) and two roofs.
    bytes4 = np.array(
        [[0, 0, 0, 0]] * 3 + [[70, 0, 255, 0]] * 3 + [[255, 0, 0, 0]] * 3
        + [[10, 200, 0, ROOF_FLAG]] * 3 + [[200, 140, 255, ROOF_FLAG]] * 3,
        np.uint8,
    )
    faces = np.arange(15).reshape(5, 3)
    groups = palette_building(bytes4, faces, 4, 2)
    found = {(what, index): mask.nonzero()[0].tolist() for what, index, mask in groups}
    assert found == {("facade", 0): [0], ("facade", 4): [1], ("facade", 15): [2], ("roof", 0): [3], ("roof", 1): [4]}
    # Without a roof array the roofs are one group.
    assert {(w, i) for w, i, _ in palette_building(bytes4, faces, 4, 0)} >= {("roof", 0)}


def test_a_facade_column_shares_its_slice_with_its_neighbours():
    used = [0, 1, 2, 3]
    assert [facade_slice(c, used) for c in range(PALETTE_CELLS)] == [0] * 4 + [1] * 4 + [2] * 4 + [3] * 4
    # A blank slice (one surface throughout) is not a facade.
    blank = np.zeros((4, 4, 4), np.uint8)
    blank[..., 3] = 102
    busy = blank.copy()
    busy[0, 0, 3] = 255
    assert used_slices([busy, busy, blank]) == [0, 1]


def _palette() -> np.ndarray:
    """A 64 x 64 palette: the swatch row a facade surface names holds (surface, column, 0) in red and green."""
    palette = np.zeros((64, 64, 3), np.uint8)
    for surface in range(FACADE_STEPS + 1):
        row = min(int(surface * FACADE_ROW_STEP * 64), 31)
        for column in range(PALETTE_CELLS):
            palette[row, column * 4 : column * 4 + 4] = (40 * surface + 10, 10 * column + 5, 0)
    palette[32:] = np.linspace(0, 255, 64).astype(np.uint8)[None, :, None]  # a ramp below, black to white
    return palette


def test_each_facade_texel_takes_the_swatch_its_surface_names():
    facade = np.zeros((2, 3, 4), np.uint8)
    facade[..., 2] = 128  # detail at its median: the swatch as it is
    facade[..., 3] = np.array([[0, 51, 102], [153, 204, 255]])
    image = facade_image(facade, _palette(), 7)
    assert image.shape == (2, 3, 3)
    surfaces = np.array([[0, 1, 2], [3, 4, 5]])
    assert (image[..., 0] == 40 * surfaces + 10).all() and (image[..., 1] == 75).all()
    # Darker detail darkens the swatch.
    facade[0, 0, 2] = 32
    assert facade_image(facade, _palette(), 7)[0, 0, 0] < image[0, 0, 0]


def test_a_roof_is_its_grey_and_its_swatch_only_varies_its_brightness():
    roof = np.zeros((2, 2, 4), np.uint8)
    roof[..., 2] = 128
    grey = roof_image(roof)
    assert grey.shape == (2, 2, 3) and (grey == grey[0, 0, 0]).all() and grey[0, 0, 0] > 128
    # The black end of the ramp draws the roof at the floor, the white end as it is.
    tints = roof_tints(_palette(), np.array([[0, 200, 0, ROOF_FLAG], [255, 200, 0, ROOF_FLAG]], np.uint8))
    assert np.allclose(tints[0], ROOF_FLOOR, atol=0.01) and np.allclose(tints[1], 1.0, atol=0.02)


def test_a_tint_above_1_is_one_brightened_copy_and_the_rest_in_the_vertices():
    model = LevelModel()
    model.images["t/grey_cs"] = np.full((2, 2, 3), 100, np.uint8)
    triangle = (np.zeros((3, 3), np.float32), np.array([[0, 1, 2]]), np.zeros((3, 2), np.float32))
    for name, tint in (("a" + TINTED_BRIGHT, (1.6, 1.0, 0.5)), ("b" + TINTED_BRIGHT, (1.2, 1.2, 1.2)),
                       ("c" + TINTED, (0.5, 0.5, 0.5))):
        piece = model.parts.setdefault(name, Piece(texture="t/grey_cs", tinted=True))
        piece.add(*triangle, np.tile(tint, (3, 1)))
    assert brighten_tints(model) == 1
    bright = "t/grey_cs brightened 1.600"
    assert model.parts["a" + TINTED_BRIGHT].texture == model.parts["b" + TINTED_BRIGHT].texture == bright
    assert model.parts["c" + TINTED].texture == "t/grey_cs"
    assert np.allclose(model.parts["a" + TINTED_BRIGHT].colours[0][0], (1.0, 0.625, 0.3125))
    assert np.allclose(model.parts["b" + TINTED_BRIGHT].colours[0][0], 0.75)
    expected = ((100 / 255) ** 2.2 * 1.6) ** (1 / 2.2) * 255
    assert abs(int(model.images[bright][0, 0, 0]) - expected) <= 1
    assert _tint_suffix(None) == "" and _tint_suffix(np.array([[1.0, 0.5, 1.0]])) == TINTED
    assert _tint_suffix(np.array([[1.01, 0.5, 1.0]])) == TINTED_BRIGHT


def _glb(path):
    raw = path.read_bytes()
    (length,) = struct.unpack_from("<I", raw, 12)
    return json.loads(raw[20 : 20 + length]), raw[20 + length + 8 :]


def _tinted_model() -> LevelModel:
    model = LevelModel()
    model.images["t/grey_cs"] = np.full((4, 4, 3), 128, np.uint8)
    square = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], np.float32)
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    plain = model.parts.setdefault("structure:buildings grey_cs", Piece(texture="t/grey_cs"))
    plain.add(square, faces, square[:, :2] * 1.5)  # repeats: cut when clamped
    tinted = model.parts.setdefault("structure:buildings grey_cs" + TINTED, Piece(texture="t/grey_cs", tinted=True))
    tinted.add(square + 5, faces, square[:, :2] * 1.5, np.tile((0.25, 0.5, 1.0), (4, 1)))
    return model


def test_a_tinted_part_carries_its_tint_and_the_flag_and_the_rest_do_not(tmp_path):
    for clamped in (False, True):
        out = write_level(_tinted_model(), tmp_path / f"t{clamped}.glb", clamped=clamped)
        doc, binary = _glb(out)
        by_name = {m["name"]: m for m in doc["meshes"]}
        materials = {m["name"]: m for m in doc["materials"]}
        plain, tinted = by_name["structure:buildings grey_cs"], by_name["structure:buildings grey_cs" + TINTED]
        assert "COLOR_0" not in plain["primitives"][0]["attributes"]
        assert "extras" not in materials["structure:buildings grey_cs"]
        assert materials["structure:buildings grey_cs" + TINTED]["extras"] == {"tintByVertexColor": True}
        # One image for both, drawn in the tint.
        assert len(doc["images"]) == 1
        accessor = doc["accessors"][tinted["primitives"][0]["attributes"]["COLOR_0"]]
        view = doc["bufferViews"][accessor["bufferView"]]
        assert accessor["count"] == doc["accessors"][tinted["primitives"][0]["attributes"]["POSITION"]]["count"]
        rows = np.frombuffer(binary, np.uint8, accessor["count"] * 4, view["byteOffset"]).reshape(-1, 4)[:, :3]
        expected = np.round(np.array([0.25, 0.5, 1.0]) ** TINT_GAMMA * 255)
        assert (np.abs(rows.astype(int) - expected) <= 1).all()
        assert doc["buffers"][0]["byteLength"] == len(binary)


def test_untiling_carries_columns_beside_the_position():
    points = np.array([[0, 0, 0, 0.2], [2, 0, 0, 0.2], [0, 2, 0, 0.2]], np.float32)
    out_points, out_faces, out_uvs = untile(points, np.array([[0, 1, 2]]), points[:, :2].copy())
    assert out_points.shape[1] == 4 and np.allclose(out_points[:, 3], 0.2)
    assert (out_uvs >= 0).all() and (out_uvs <= 1).all() and len(out_faces) > 1


def test_only_a_facade_array_with_its_surfaces_in_fifths_is_read_as_one():
    from heat3d_ext_battlefield.frostbitelevel import surfaces_in_fifths

    steps = np.zeros((4, 4, 4), np.uint8)
    steps[..., 3] = np.array([0, 51, 102, 255] * 4).reshape(4, 4)
    ramp = steps.copy()
    ramp[..., 3] = np.arange(16).reshape(4, 4) * 16 + 7
    assert surfaces_in_fifths([steps])
    assert not surfaces_in_fifths([ramp])
