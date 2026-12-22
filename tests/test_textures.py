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
    assert g["asset"]["extras"]["version"] == 3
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


def _detailed(name: str, colour: int, key: str) -> dict:
    rgb = np.full((64, 64, 3), colour, np.uint8)
    m = looks.textured(name, rgb, "paint", key=key)
    normal = looks.normal_map(np.full((1024, 1024, 2), 128, np.uint8), two_channel=True)
    mr = looks.mr_map(np.full((32, 32), 0.6, np.float32), np.zeros((32, 32), np.float32))
    return looks.with_maps(m, normal, mr, key=key)


def test_normal_and_roughness_maps_only_on_the_finest_level(tmp_path):
    materials = [_detailed("body", 120, "body"), looks.flat("lamp", "light")]
    levels = [(0, {"hull": textured_grid(12)}), (1, {"hull": textured_grid(6)}), (2, {"hull": textured_grid(4)})]
    pack = Pack(tmp_path, "battlefield-test", "b1", "test")
    e = pack.add("unit", levels, "ground", "mbt", materials=materials)
    g = _read_glb(tmp_path / e["file"])
    nodes = g["nodes"]
    for lod in (n for n in nodes if n["name"].startswith("lod")):
        prims = g["meshes"][nodes[lod["children"][0]]["mesh"]]["primitives"]
        body = [g["materials"][p["material"]] for p in prims if g["materials"][p["material"]]["name"] == "body"][0]
        pbr = body["pbrMetallicRoughness"]
        if lod["name"] == "lod0":
            assert "normalTexture" in body and "metallicRoughnessTexture" in pbr
            assert body["normalTexture"]["texCoord"] == 0 and pbr["roughnessFactor"] == 1.0
        else:
            # The coarse and far levels draw the same colour map without the maps.
            assert "normalTexture" not in body and "metallicRoughnessTexture" not in pbr
            assert "baseColorTexture" in pbr
    images = dict(enumerate(_images(tmp_path / e["file"], g)))
    sides = {k: max(im.size) for k, (_m, im) in images.items()}
    normal_src = g["textures"][[m for m in g["materials"] if "normalTexture" in m][0]["normalTexture"]["index"]]["source"]
    assert sides[normal_src] <= 512
    _mime, nim = images[normal_src]
    assert np.abs(np.asarray(nim.convert("RGB"), np.float32).mean((0, 1)) - [128, 128, 255]).max() < 4


def test_variants_are_written_as_glTF_material_variants(tmp_path):
    materials = [_detailed("body", 120, "body"), looks.flat("track", "track")]
    other = _detailed("body", 30, "body other")
    variants = [{"name": "default", "extras": {"default": True, "faction": "NATO", "team": "NATO"}, "materials": {}},
                {"name": "PAX", "extras": {"faction": "PAX", "team": "PAX", "source": "faction"},
                 "materials": {0: other}}]
    levels = [(0, {"hull": textured_grid(12)}), (1, {"hull": textured_grid(6)})]
    pack = Pack(tmp_path, "battlefield-test", "b1", "test")
    e = pack.add("unit", levels, "ground", "mbt", materials=materials, variants=variants)
    g = _read_glb(tmp_path / e["file"])
    assert g["extensionsUsed"] == ["KHR_materials_variants"] and "extensionsRequired" not in g
    vs = g["extensions"]["KHR_materials_variants"]["variants"]
    assert [v["name"] for v in vs] == ["default", "PAX"] and vs[0]["extras"]["default"] is True
    assert e["variants"][1] == {"name": "PAX", "faction": "PAX", "team": "PAX", "source": "faction"}
    nodes = g["nodes"]
    for lod in (n for n in nodes if n["name"].startswith("lod")):
        prims = g["meshes"][nodes[lod["children"][0]]["mesh"]]["primitives"]
        body = [p for p in prims if g["materials"][p["material"]]["name"] == "body"][0]
        (mapping,) = body["extensions"]["KHR_materials_variants"]["mappings"]
        assert mapping["variants"] == [1] and mapping["material"] != body["material"]
        swapped = g["materials"][mapping["material"]]
        # The variant's own material, with its maps only on the finest level.
        assert ("normalTexture" in swapped) == (lod["name"] == "lod0")
        track = [p for p in prims if g["materials"][p["material"]]["name"] == "track"][0]
        assert "extensions" not in track


def test_a_unit_with_only_its_default_look_has_no_variants(tmp_path):
    variants = [{"name": "default", "extras": {"default": True}, "materials": {}}]
    pack = Pack(tmp_path, "battlefield-test", "b1", "test")
    e = pack.add("unit", [(0, {"hull": textured_grid(6)})], "ground", "mbt",
                 materials=[looks.flat("a", "paint"), looks.flat("b", "track")], variants=variants)
    g = _read_glb(tmp_path / e["file"])
    assert "extensionsUsed" not in g and "variants" not in e


def test_normal_and_roughness_helpers():
    two = np.zeros((4, 4, 4), np.uint8)
    two[..., 0], two[..., 1] = 128, 255  # x 0, y +1: z rebuilt as 0
    n = looks.normal_map(two, two_channel=True)
    assert n.shape == (4, 4, 3) and abs(int(n[0, 0, 1]) - 255) <= 1 and abs(int(n[0, 0, 2]) - 128) <= 1
    assert abs(int(looks.normal_map(two, two_channel=True, flip_y=True)[0, 0, 1]) - 0) <= 1
    mr = looks.mr_map(np.full((8, 8), 0.25), np.ones((8, 8)))
    assert mr[0, 0].tolist() == [255, 64, 255]
    big = looks.mr_map(np.zeros((2048, 1024)))
    assert big.shape == (512, 256, 3)


def test_uv_bake_interpolates_values_over_the_triangles():
    from heat3d_ext_battlefield import uvbake

    # Two triangles filling the image; each vertex carries its own position as the value.
    uv = np.array([[[0, 0], [1, 0], [0, 1]], [[1, 0], [1, 1], [0, 1]]], np.float64)
    tid, bary = uvbake.raster(uv, 16, 16)
    assert (tid >= 0).mean() > 0.95
    val = uvbake.interpolate(tid, bary, uv.astype(np.float32))
    ys, xs = np.mgrid[0:16, 0:16]
    want = np.stack([(xs + 0.5) / 16, (ys + 0.5) / 16], -1)
    hit = tid >= 0
    assert np.abs(val[hit] - want[hit]).max() < 0.08
    # A triangle beyond 0..1 is drawn where it falls in its tile.
    tid2, _ = uvbake.raster(uv + 3.0, 16, 16)
    assert (tid2 == tid).all()
    flat = uvbake.flat(tid, np.array([7, 9]), -1)
    assert set(np.unique(flat[hit])) <= {7, 9}
    grown = uvbake.grow(np.where(hit[..., None], 1.0, 0.0), hit)
    assert grown.min() == 1.0


def test_camouflage_pattern_picks_its_colours():
    from heat3d_ext_battlefield.legacygear import _camo

    pattern = np.zeros((2, 2, 3), np.uint8)
    pattern[0, 1, 0] = 255  # red: the first colour
    pattern[1, 0, 1] = 255  # green: the second
    pattern[1, 1, 2] = 255  # blue: the third; black (0, 0): the background
    uv = np.array([[[0.25, 0.25], [0.75, 0.25]], [[0.25, 0.75], [0.75, 0.75]]], np.float32)
    out = _camo(pattern, uv, (0.1, 0.1, 0.1), ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
    assert np.allclose(out[0, 0], 0.1) and np.allclose(out[0, 1], (1, 0, 0))
    assert np.allclose(out[1, 0], (0, 1, 0)) and np.allclose(out[1, 1], (0, 0, 1))
    # Tiled: the same at the next repeat.
    assert np.allclose(_camo(pattern, uv + 1.0, (0.1, 0.1, 0.1), ((1, 0, 0), (0, 1, 0), (0, 0, 1))), out)


def test_paint_index_scheme_is_baked_per_texel():
    from heat3d_ext_battlefield.legacygear import VehicleLooks
    from heat3d_ext_battlefield.legacytexture import Material

    lk = VehicleLooks.__new__(VehicleLooks)
    lk.gen = "bf1"
    mat = Material("0", "t_x_cs", {"cs_texture": "t_x_cs"}, {
        "index0": np.array([1.0, 0, 0, 1]), "index1": np.array([0, 0, 1.0, 1]),
        "index0camo": np.zeros(4), "index1camo": np.zeros(4)}, "", {"usepaintmask": True})
    model = lk._paint(mat, [mat])
    assert model[0] == "index"
    # The left half's triangle is painted with index 0, the right half's with index 1.
    faces = np.array([[0, 1, 2], [3, 4, 5]])
    uv = np.array([[0, 0], [0.5, 0], [0, 1], [0.5, 0], [1, 0], [1, 1]], np.float32)
    geo = {"faces": faces, "uv": uv, "uv2": None, "paint": np.array([0, 0, 0, 1, 1, 1])}
    field = lk._paint_field(model, (8, 8), [geo], False)
    assert np.allclose(field[4, 0], (1, 0, 0)) and np.allclose(field[1, 7], (0, 0, 1))


def test_a_normal_map_is_turned_into_the_other_coordinates_frame():
    from heat3d_ext_battlefield.legacygear import _cross_normal

    # The colour map's coordinates are the first set turned a quarter: u2 = v1, v2 = 1 - u1.
    uv1 = np.array([[0, 0], [1, 0], [0, 1], [1, 0], [1, 1], [0, 1]], np.float32)
    uv2 = np.stack([uv1[:, 1], 1 - uv1[:, 0]], 1)
    geo = {"faces": np.array([[0, 1, 2], [3, 4, 5]]), "uv": uv1, "uv2": uv2}
    normal = np.zeros((8, 8, 3), np.uint8)
    normal[...] = (255, 128, 128)  # tilted towards +u of the first set
    out = _cross_normal(normal, [geo], (8, 8)).astype(np.float32) / 127.5 - 1
    # +u1 is -v2 there: in glTF's +y-up storage that is +y.
    assert out[4, 4, 1] > 0.6 and abs(out[4, 4, 0]) < 0.2


def test_faction_copies_of_a_vehicle_are_paired():
    from heat3d_ext_battlefield.legacygear import faction_siblings

    class Stub:
        bundles = {"a/z-11w": "vehicle_heli_scout_ru_z-11w", "a/spec/z-11w_ch": "vehicle_heli_scout_ch_z-11w",
                   "a/m1abrams": "vehicle_tank_mbt_us_m1abrams", "a/spec/m1abrams_night": "vehicle_tank_mbt_us_m1abrams_night"}

        def bundle_of(self, bp):
            return self.bundles[bp]

    sib = faction_siblings(Stub(), list(Stub.bundles))
    assert sib == {"a/z-11w": [("CN", "a/spec/z-11w_ch")], "a/spec/z-11w_ch": [("RU", "a/z-11w")]}


def test_shrinking_keeps_colour_where_alpha_is_zero():
    # Alpha here is data (spec or a mask), not opacity: Pillow alone would weight the colour by it and turn it black.
    from heat3d_ext_battlefield import modelpack
    from heat3d_ext_battlefield.refractor2 import decode_dds

    rgba = np.zeros((64, 64, 4), np.uint8)
    rgba[..., 0], rgba[..., 1], rgba[..., 2] = 200, 120, 40
    dds = io.BytesIO()
    Image.fromarray(rgba).save(dds, format="DDS")
    packed, _ = modelpack._encode(rgba, True, 16)
    for small in (looks.resized(rgba, 16), decode_dds(dds.getvalue(), 16, alpha=True),
                  np.asarray(Image.open(io.BytesIO(packed)).convert("RGBA"))):
        assert small.shape == (16, 16, 4) and small[..., 3].max() == 0
        assert np.abs(small[..., :3].astype(int) - [200, 120, 40]).max() <= 1
