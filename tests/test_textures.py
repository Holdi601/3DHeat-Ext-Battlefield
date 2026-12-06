"""Textures and materials: the model pack's per-material primitives (UVs, COLOR_0, images, alpha modes), the
older games' texture headers, colour-map choice, cut-outs and paint, and the section's material index.
Synthetic data only."""

import io
import json
import struct

import numpy as np
from PIL import Image

from heat3d_ext_battlefield import looks
from heat3d_ext_battlefield.frostbitematerial import decode_texture
from heat3d_ext_battlefield.legacymesh import read_meshset
from heat3d_ext_battlefield.legacytexture import colour_param, cutout, read_header
from heat3d_ext_battlefield.modelpack import Pack, merge_geo, nearest_uv, simplify, weld_geo

from .test_legacy import bf4_mesh
from .test_modelpack_lods import _read_glb, grid


def textured_grid(n: int, x0: float = 0.0, split: bool = True):
    """A grid part with UVs (its x and z) and two materials: the first half of the triangles 0, the rest 1."""
    v, f = grid(n, x0)
    uv = (v[:, [0, 2]] * 10).astype(np.float32)
    mat = np.zeros(len(f), np.int64)
    if split:
        mat[len(f) // 2:] = 1
    return (v, f, uv, mat)


def _images(path, g):
    data = path.read_bytes()
    (jl,) = struct.unpack_from("<I", data, 12)
    binat = 20 + jl + 8
    out = []
    for im in g.get("images", []):
        view = g["bufferViews"][im["bufferView"]]
        at = binat + view.get("byteOffset", 0)
        out.append((im["mimeType"], Image.open(io.BytesIO(data[at : at + view["byteLength"]]))))
    return out


def test_pack_writes_one_primitive_per_material_with_uvs_colours_and_images(tmp_path):
    rgb = np.zeros((64, 32, 3), np.uint8)
    rgb[..., 0] = 200
    rgba = np.zeros((16, 16, 4), np.uint8)
    rgba[..., 1] = 180
    rgba[:8, :, 3] = 255
    materials = [
        looks.textured("body", rgb, "paint"),
        looks.textured("net", rgba, "paint", cutout=True),
        looks.glass("glass"),
    ]
    hull = textured_grid(20)
    hull[3][:10] = 2
    levels = [(0, {"hull": hull}), (1, {"hull": textured_grid(8)}), (2, {"hull": textured_grid(5)})]
    pack = Pack(tmp_path, "battlefield-test", "b1", "test")
    e = pack.add("unit", levels, "ground", "mbt", materials=materials)
    assert e["textured"] is True
    g = _read_glb(tmp_path / e["file"])
    assert g["asset"]["extras"]["version"] == 2
    mats = g["materials"]
    assert mats[1]["alphaMode"] == "MASK" and mats[1]["doubleSided"] and mats[1]["alphaCutoff"] == 0.5
    assert mats[2]["alphaMode"] == "BLEND" and mats[2]["extras"] == {"kind": "glass"}
    assert "baseColorTexture" not in mats[2]["pbrMetallicRoughness"]
    images = _images(tmp_path / e["file"], g)
    assert [m for m, _ in images] == ["image/jpeg", "image/png"]
    # One image per texture, shared by every level of detail.
    assert len(g["textures"]) == 2 and g["samplers"][0]["wrapS"] == 10497
    nodes = g["nodes"]
    for lod in (n for n in nodes if n["name"].startswith("lod")):
        hull_node = nodes[lod["children"][0]]
        prims = g["meshes"][hull_node["mesh"]]["primitives"]
        tri = [g["accessors"][p["indices"]]["count"] // 3 for p in prims]
        # The material with most triangles first; every primitive has COLOR_0; textured ones their UVs.
        assert tri == sorted(tri, reverse=True)
        for p in prims:
            col = g["accessors"][p["attributes"]["COLOR_0"]]
            assert col["componentType"] == 5121 and col["normalized"] and col["type"] == "VEC4"
            has_tex = "baseColorTexture" in mats[p["material"]]["pbrMetallicRoughness"]
            assert ("TEXCOORD_0" in p["attributes"]) == has_tex


def test_untextured_packs_are_written_as_before(tmp_path):
    pack = Pack(tmp_path, "battlefield-test", "b1", "test")
    e = pack.add("unit", [(0, {"hull": grid(6)})], "ground", "mbt")
    g = _read_glb(tmp_path / e["file"])
    assert "materials" not in g and e["textured"] is False
    (prim,) = g["meshes"][0]["primitives"]
    assert list(prim["attributes"]) == ["POSITION"]


def test_welding_keeps_texture_seams_and_merge_fills_the_missing():
    v = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 0], [1, 0, 0], [0, 0, 1]], float)
    f = np.array([[0, 1, 2], [3, 4, 5]])
    uv = np.array([[0, 0], [1, 0], [0, 1], [0.5, 0.5], [1, 0], [0, 1]], np.float32)
    wv, wf, wuv, wm = weld_geo((v, f, uv, np.array([0, 1])))
    # (0,0,0) has two texture coordinates: it stays two vertices; (1,0,0) has one: it is joined.
    assert len(wv) == 5 and wm.tolist() == [0, 1]
    mv, mf, muv, mm = merge_geo([(v[:3], f[:1]), (v, f, uv, np.array([0, 1]))])
    assert len(mv) == 9 and mm.tolist() == [-1, 0, 1] and np.allclose(muv[:3], 0)


def test_simplifying_keeps_materials_and_takes_uvs_from_the_surface():
    part = textured_grid(40)
    out = simplify({"hull": part}, 400)["hull"]
    v, f, uv, mat = out
    assert len(f) < len(part[1]) and set(np.unique(mat)) == {0, 1}
    # Every simplified vertex's coordinates are those of an original vertex close by.
    near = nearest_uv(part[0], part[2], v)
    assert np.allclose(near, uv)
    assert np.abs(uv - (v[:, [0, 2]] * 10)).max() < 0.2


def test_painting_keeps_the_maps_light_and_dark_where_the_mask_is_on():
    img = np.zeros((4, 4, 3), np.uint8)
    img[:, :2] = 100
    img[:, 2:] = 200
    mask = np.zeros((4, 4), np.float32)
    mask[:2] = 1
    out = looks.painted(img, mask, (0.5, 0.1, 0.1))
    assert (out[2:] == img[2:]).all()  # unmasked: as it was
    assert out[0, 0, 0] > out[0, 0, 1] and out[0, 3, 0] > out[0, 0, 0]  # red, brighter where the map is


def test_lamps_glass_and_kinds_by_name():
    assert looks.kind_of("M_GlassWhite") == "glass" and looks.kind_of("M_Emissive_Red") == "light"
    assert looks.kind_of("M_M1A2_Tracks") == "track" and looks.kind_of("GBR_MarkV_Emblem") == "decal"
    assert looks.flat("M_Emissive_Red", "light")["colour"] == (0.85, 0.12, 0.10)
    assert looks.glass("x")["alpha"] == "BLEND"


def test_legacy_texture_header_and_bc1_decode():
    res = bytearray(128)
    struct.pack_into("<II", res, 8, 0, 0)  # 2D, Battlefield 4's BC1
    struct.pack_into("<HHHH", res, 18, 8, 8, 1, 1)
    res[26], res[27] = 2, 0
    res[28:44] = b"G" * 16
    struct.pack_into("<2I", res, 44, 32, 8)
    info = read_header(bytes(res), "bf4", "t_test_d")
    assert (info.width, info.height, info.format, info.chunk, info.sizes) == (8, 8, 57, b"G" * 16, (32, 8))
    # A red BC1 block: colour 0 and 1 pure red (565), every index 0.
    block = struct.pack("<HHI", 0xF800, 0xF800, 0)
    chunk = block * 4 + block
    img = decode_texture(info, chunk, 8)
    assert img.shape == (8, 8, 3) and (img[..., 0] > 240).all() and (img[..., 1] < 10).all()
    assert read_header(bytes(res), "bf1", "t").format == 0  # not a format the later numbering gives 0 to


def test_colour_map_choice_and_cutouts():
    assert colour_param([("Normal", "a/t_x_n"), ("Diffuse", "a/t_x_d")]) == "a/t_x_d"
    # A preset's BaseColor can be another vehicle's leftover: its own CS_Texture wins.
    assert colour_param([("BaseColor", "other/t_y_cs"), ("CS_Texture", "own/t_x_cs")]) == "own/t_x_cs"
    assert colour_param([("Masks", "a/t_x_masks"), ("Tex", "a/t_x_cs")]) == "a/t_x_cs"
    rgba = np.zeros((8, 8, 4), np.uint8)
    rgba[:4, :, 3] = 255
    assert cutout("a/fence_d", "", rgba)
    assert not cutout("a/t_body_cs", "shaders/vehicle", rgba)  # alpha is smoothness there
    assert cutout("a/t_body_cs", "shaders/objectalphapreset", rgba)


def test_section_material_index_is_read():
    res, _ = bf4_mesh()
    res = bytearray(res)
    struct.pack_into("<I", res, 0x110 + 0x10, 3)
    mesh = read_meshset(bytes(res), "bf4")
    assert mesh.lods[0].sections[0].material_index == 3
