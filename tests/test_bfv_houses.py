"""Battlefield V's house shells drawn from their texture arrays (`legacyhouse`).

Synthetic data only: headers, arrays and materials made here.
"""

from __future__ import annotations

import struct

import numpy as np

from heat3d_ext_battlefield import legacyhouse as lh
from heat3d_ext_battlefield.frostbitemesh import SectionGeometry
from heat3d_ext_battlefield.legacytexture import Material, _arrays, read_header

LEVEL = [
    "live/x/ta_seu_houseexterior_01_cs", "live/x/ta_seu_houseexterior_01_n",
    "artassets/x/ta_seu_houseinterior_01_cs", "artassets/x/ta_seu_houseinterior_01_n",
    "live/x/ta_seu_houseroof_01_cs", "live/x/ta_seu_houseroof_01_n", "x/t_brick_01_cs",
]


def test_a_house_graph_draws_the_part_its_preset_is_named_for():
    assert lh.house_part("shaders/x/seu_housepreset_exterior") == "exterior"
    assert lh.house_part("shaders/x/seu_housedestructionpreset_exteriorstone") == "exterior"
    assert lh.house_part("x/nullhousepreset_housedestructionpreset_exteriortrims") == "exterior"
    assert lh.house_part("x/seu_housepreset_roofwtint") == "roof"
    assert lh.house_part("x/nullhousepreset_housedestructionpreset_lod") == "lod"
    assert lh.house_part("x/seu_housepreset_interior") == "interior"
    assert lh.house_part("x/ss_concrete") is None


def test_its_arrays_are_the_levels_pair_of_that_part():
    assert lh.house_arrays(LEVEL, "exterior") == ("live/x/ta_seu_houseexterior_01_cs", "live/x/ta_seu_houseexterior_01_n")
    assert lh.house_arrays(LEVEL, "interior")[0] == "artassets/x/ta_seu_houseinterior_01_cs"
    assert lh.house_arrays(LEVEL, "lod") is None
    # Two regions: the one the preset is named after, else none.
    two = LEVEL + ["x/ta_naf_houseexterior_01_cs"]
    assert lh.house_arrays(two, "exterior", "x/naf_housedestructionpreset_exterior")[0] == "x/ta_naf_houseexterior_01_cs"
    assert lh.house_arrays(two, "exterior", "x/nullhousepreset_exterior") is None
    # A colour array without its normal one still draws.
    assert lh.house_arrays(["x/ta_abc_houseroof_01_cs"], "roof") == ("x/ta_abc_houseroof_01_cs", None)


def test_a_slice_is_clamped_to_the_array_and_a_remapped_lod_slice_is_not_read():
    assert lh.entry_slice("interior", 7.0, 6) == 5
    assert lh.entry_slice("exterior", 2.0, 9) == 2
    assert lh.entry_slice("exterior", -1.0, 9) == 0
    assert lh.entry_slice("lod", 5.0, 26) == 5
    assert lh.entry_slice("lod", 103.0, 26) is None


def test_the_tile_breaker_slice_is_taken_where_the_overlay_is_mostly_bright():
    dark = np.zeros((4, 4, 4), np.uint8)
    bright = np.full((4, 4, 4), 230, np.uint8)
    assert not lh.uses_tilebreaker(dark) and lh.uses_tilebreaker(bright)
    assert not lh.uses_tilebreaker(None) and not lh.uses_tilebreaker(bright[..., :3])


def test_the_colour_is_twice_the_slice_times_the_tints_mixed_by_the_normal_maps_blue():
    colour = np.full((2, 2, 4), 128, np.uint8)
    normal = np.zeros((1, 1, 4), np.uint8)
    lin = (128 / 255) ** 2.2
    got = lh.house_colour(colour, normal, (0.5, 0.25, 0.5), (0.25, 0.5, 0.5))
    want = (np.clip(2 * lin * np.array([0.5, 0.25, 0.5]), 0, 1) ** (1 / 2.2) * 255 + 0.5).astype(np.uint8)
    assert got.shape == (2, 2, 3) and (got[0, 0] == want).all()
    normal[..., 2] = 255
    got = lh.house_colour(colour, normal, (0.5, 0.25, 0.5), (0.25, 0.5, 0.5))
    want = (np.clip(2 * lin * np.array([0.25, 0.5, 0.5]), 0, 1) ** (1 / 2.2) * 255 + 0.5).astype(np.uint8)
    assert (got[1, 1] == want).all()
    # A fixed mix (the roof's) halfway.
    half = lh.house_colour(colour, None, (0.5, 0.5, 0.5), (0.25, 0.25, 0.25), 0.5)
    assert (half == half[0, 0]).all()


def test_triangles_go_by_their_first_vertexs_index_byte():
    faces = np.array([[0, 1, 2], [3, 4, 5], [5, 4, 3]])
    index = np.array([0, 2, 2, 1, 1, 3], np.uint8)
    got = lh.entry_faces(faces, index)
    assert sorted(got) == [0, 1, 3]
    assert got[1].tolist() == [[3, 4, 5]] and got[3].tolist() == [[5, 4, 3]]
    assert list(lh.entry_faces(faces, None)) == [0]


def test_a_bfv_array_header_gives_its_slices():
    res = bytearray(136)
    struct.pack_into("<II", res, 8, 3, 67)
    struct.pack_into("<HHHH", res, 22, 512, 512, 1, 9)
    res[30] = 10
    info = read_header(bytes(res), "bfv")
    assert info.kind == 3 and info.slices == 9 and info.width == 512
    struct.pack_into("<I", res, 8, 0)
    assert read_header(bytes(res), "bfv").slices == 1


def test_a_materials_vector_arrays_are_kept_by_name():
    values = [{"ParameterName": "_ExteriorSlice", "Values": [[2, 0, 0, 0], [5, 0, 0, 0]]},
              {"ParameterName": "_Broken", "Values": None}, "not a parameter"]
    got = _arrays(values)
    assert list(got) == ["_exteriorslice"] and got["_exteriorslice"][:, 0].tolist() == [2, 5]


class _Looks:
    """`LevelLooks` with its arrays and materials given, nothing read from an install."""

    def __new__(cls, material, arrays, overlay=None):
        from heat3d_ext_battlefield.legacylevel import LevelLooks

        looks = object.__new__(LevelLooks)
        looks.gen, looks.largest = "bfv", 64
        looks.res = {n: None for n in LEVEL}
        looks.images, looks._arrays, looks._read, looks._pairs = {}, dict(arrays), {}, {}
        looks._materials = {"x/house_mesh": [material]}
        looks.textured = looks.flat = 0
        if overlay is not None:
            looks._read["x/t_house_overlay"] = overlay
        return looks


class _Section:
    material_index = 0


def _house_material(shader: str, slices, breaker=None) -> Material:
    arrays = {"_exteriorslice": np.array([[s, 0, 0, 0] for s in slices], np.float64),
              "_exteriortint1": np.full((len(slices), 4), 0.5), "_exteriortint2": np.full((len(slices), 4), 0.25)}
    if breaker is not None:
        arrays["_exteriortilebreakerslice"] = np.array([[s, 0, 0, 0] for s in breaker], np.float64)
    return Material("0", textures={"_overlaytexture": "x/t_house_overlay"}, shader=shader, arrays=arrays)


def _geometry():
    faces = np.array([[0, 1, 2], [3, 4, 5]])
    return SectionGeometry(0, "m", np.zeros((6, 3), np.float32), faces, np.zeros((6, 2), np.float32),
                           bands=np.array([0, 0, 0, 1, 1, 1], np.uint8))


def _slices(n: int):
    return [np.full((2, 2, 4), 10 * (k + 1), np.uint8) for k in range(n)]


def test_a_house_section_is_drawn_per_entry_from_its_slice():
    mat = _house_material("x/seu_housepreset_exterior", [3, 1], breaker=[0, 0])
    arrays = {"live/x/ta_seu_houseexterior_01_cs": _slices(4), "live/x/ta_seu_houseexterior_01_n": _slices(4)}
    looks = _Looks(mat, arrays, overlay=np.zeros((2, 2, 4), np.uint8))
    got = looks.house("x/house_mesh", _Section(), _geometry())
    assert [faces.tolist() for _n, faces in got] == [[[0, 1, 2]], [[3, 4, 5]]]
    assert "slice 3 " in got[0][0] and "slice 1 " in got[1][0]
    assert looks.images[got[0][0]].shape == (2, 2, 3) and looks.textured == 2
    # A bright overlay: the tile breaker's slices.
    looks = _Looks(mat, arrays, overlay=np.full((2, 2, 4), 255, np.uint8))
    assert {n.split(" slice ")[1].split()[0] for n, _f in looks.house("x/house_mesh", _Section(), _geometry())} == {"0"}


def test_a_lod_slice_past_100_is_left_flat_and_other_materials_are_not_house_drawn():
    arrays = {"live/x/ta_seu_houselod_01_cs": _slices(3)}
    looks = _Looks(_house_material("x/seu_housedestructionpreset_lod", [2, 104]), arrays)
    looks.res["live/x/ta_seu_houselod_01_cs"] = None
    got = looks.house("x/house_mesh", _Section(), _geometry())
    assert got[0][0] is not None and got[1][0] is None and looks.flat == 1
    plain = Material("0", texture="x/t_brick_01_cs", shader="x/ss_brick")
    assert _Looks(plain, {}).house("x/house_mesh", _Section(), _geometry()) is None
    # A house graph whose arrays the level does not hold: not drawn this way.
    looks = _Looks(_house_material("x/seu_housepreset_exterior", [1]), {})
    looks.res = {"x/t_brick_01_cs": None}
    assert looks.house("x/house_mesh", _Section(), _geometry()) is None
