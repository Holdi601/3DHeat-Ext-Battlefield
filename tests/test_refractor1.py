"""
The Refractor 1 readers (Battlefield 1942, Battlefield Vietnam): archives,
LZO1X, StandardMesh files and a level end to end, on a tiny mod built here to
the layouts the modules' docstrings describe. No game file is used.
"""

import json
import struct

import numpy as np
import pytest

from heat3d_ext_battlefield import cli, games
from heat3d_ext_battlefield.refractor1 import (
    Refractor1Error, Refractor1Install, SmError, Terrain, build_refractor1_level, height_at, read_rs, read_sm,
    tree_proxy)
from heat3d_ext_battlefield.rfa import (
    ArchiveSet, RfaError, build_archive, lzo1x_decompress, lzo1x_store, parse_directory, read_directory)

# --- LZO1X and archives ----------------------------------------------------------------


def test_lzo_hand_made_stream_with_every_match_kind():
    stream = bytes([21]) + b"abcd"  # four literals
    stream += bytes([108, 0])  # 4 bytes from 4 back
    stream += bytes([36, 2, 0]) + b"XY"  # 6 bytes from 1 back (overlapping), then 2 literals
    stream += bytes([4, 0])  # after 2 literals: 2 bytes from 2 back
    stream += bytes([17, 0, 0])  # the end
    assert lzo1x_decompress(stream, 18) == b"abcdabcd" + b"d" * 6 + b"XYXY"


def test_lzo_long_literal_run_and_wrong_size():
    data = bytes(range(256)) * 3
    assert lzo1x_decompress(lzo1x_store(data), len(data)) == data
    assert lzo1x_decompress(lzo1x_store(b""), 0) == b""
    with pytest.raises(RfaError):
        lzo1x_decompress(lzo1x_store(b"abc"), 4)
    with pytest.raises(RfaError, match="before the start"):
        lzo1x_decompress(bytes([21]) + b"abcd" + bytes([108, 9]) + bytes([17, 0, 0]), 8)


def test_archive_round_trip_stored_and_compressed(tmp_path):
    path = tmp_path / "a.rfa"
    path.write_bytes(build_archive({"Bf1942\\Levels\\X\\Init.con": b"rem hi\n", "b.bin": bytes(100)}))
    entries = read_directory(path)
    assert [e.name for e in entries] == ["Bf1942/Levels/X/Init.con", "b.bin"]
    assert entries[0].stored != entries[0].size
    files = ArchiveSet([path])
    assert "bf1942/levels/x/init.con" in files and "BF1942\\levels\\x\\INIT.con" in files
    assert files.read("bf1942/levels/x/init.con") == b"rem hi\n" and files.read("b.bin") == bytes(100)
    plain = tmp_path / "b.rfa"
    plain.write_bytes(build_archive({"c.txt": b"plain"}, compress=False))
    assert ArchiveSet([plain]).read("c.txt") == b"plain"
    with pytest.raises(RfaError, match="none of the archives"):
        files.read("absent")


def test_two_segments_decode_in_order_and_a_gap_is_refused(tmp_path):
    one, two = lzo1x_store(b"A" * 10), lzo1x_store(b"B" * 5)
    blob = struct.pack("<I", 2) + struct.pack("<3I", len(one), 10, 0) + struct.pack("<3I", len(two), 5, len(one))
    blob += one + two
    name = b"f.bin"
    body = b"\0\0\0\0" + blob
    directory = struct.pack("<I", 1) + struct.pack("<I", len(name)) + name + struct.pack("<6I", len(blob), 15, 4, 0, 0, 0)
    path = tmp_path / "s.rfa"
    path.write_bytes(struct.pack("<I", len(body)) + body[4:] + directory)
    assert ArchiveSet([path]).read("f.bin") == b"A" * 10 + b"B" * 5
    bad = bytearray(path.read_bytes())
    struct.pack_into("<I", bad, 4 + 4 + 12 + 8, len(one) + 1)  # the second segment starts one byte late
    path.write_bytes(bytes(bad))
    with pytest.raises(RfaError, match="does not start where"):
        ArchiveSet([path]).read("f.bin")


def test_a_later_archive_wins_and_a_broken_directory_is_refused(tmp_path):
    first, patch = tmp_path / "texture.rfa", tmp_path / "texture_001.rfa"
    first.write_bytes(build_archive({"texture/a.dds": b"old", "texture/b.dds": b"b"}))
    patch.write_bytes(build_archive({"texture/a.dds": b"new"}))
    files = ArchiveSet([first, patch])
    assert files.read("texture/a.dds") == b"new" and files.names("texture/") == ["texture/a.dds", "texture/b.dds"]
    with pytest.raises(RfaError, match="outside the file"):
        parse_directory(struct.pack("<II", 999, 0), tmp_path / "x.rfa")


# --- StandardMesh ---------------------------------------------------------------------

#: A box 2 m wide (x), 1 m high (y) and 0.5 m deep (z), standing on y = 0: 8 corners, 12 triangles.
BOX = np.array([[x, y, z] for x in (-1.0, 1.0) for y in (0.0, 1.0) for z in (-0.25, 0.25)], np.float32)
BOX_FACES = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1],
                      [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])


def sm_bytes(stride=40, blocks=False, materials=("hut_Material0",), version=10, index_past=False, lods=1) -> bytes:
    """A StandardMesh file: header and box, a decoy collision block, then the box once per material; every coarser
    level of detail leaves two of its triangles out."""
    out = struct.pack("<II", version, 0) + struct.pack("<6f", *BOX.min(0), *BOX.max(0))
    out += struct.pack("<4I", 2, 0, 7, 0) + b"collision" + bytes(12)
    out += struct.pack("<I", lods)
    for lod in range(lods):
        out += _sm_level(stride, blocks, materials, index_past, len(BOX_FACES) - 2 * lod)
    return out


def _sm_level(stride, blocks, materials, index_past, triangles) -> bytes:
    out = struct.pack("<I", len(materials))
    for name in materials:
        out += struct.pack("<I", len(name)) + name.encode() + struct.pack("<9I", 0, 0, 0, 4, 0x411, stride,
                                                                          len(BOX), 3 * triangles, 0)
    for _ in materials:
        heads = [struct.pack("<3f3f2f", *p, 0, 1, 0, p[0] / 2 + 0.5, p[2] * 2 + 0.5) for p in BOX]
        rest = [b"\xff" * (stride - 32)] * len(BOX)  # not-a-number: read interleaved, a two-block file fails
        out += b"".join(heads) + b"".join(rest) if blocks else b"".join(h + r for h, r in zip(heads, rest))
        faces = BOX_FACES[:triangles].copy()
        if index_past:
            faces[0, 0] = len(BOX)
        out += faces.astype("<u2").tobytes()
    return out


@pytest.mark.parametrize("stride, blocks", [(40, False), (64, True), (32, False)])
def test_standard_mesh_layouts(stride, blocks):
    (material,) = read_sm(sm_bytes(stride, blocks), "hut")
    assert material.name == "hut_Material0"
    np.testing.assert_allclose(material.positions, BOX)
    np.testing.assert_array_equal(material.faces, BOX_FACES)
    np.testing.assert_allclose(material.normals[:, 1], 1)
    np.testing.assert_allclose(material.uvs[:, 0], BOX[:, 0] / 2 + 0.5)


def test_standard_mesh_two_materials_and_refusals():
    first, second = read_sm(sm_bytes(materials=("a", "bb")))
    assert (first.name, second.name) == ("a", "bb") and len(second.faces) == 12
    with pytest.raises(SmError, match="version"):
        read_sm(sm_bytes(version=3))
    with pytest.raises(SmError, match="no visible mesh"):
        read_sm(sm_bytes(index_past=True))
    with pytest.raises(SmError, match="no visible mesh"):
        read_sm(sm_bytes()[:-10])


def test_shader_file_colour_maps():
    text = ('subshader "Hut_Material0" "StandardMesh/Default"\n{\n\ttexture "texture\\Hut_Wall";\n}\n'
            'subshader "Leaves" "StandardMesh/Default"\n{\n\ttransparent true;\n\ttexture "texture/leaf";\n}\n'
            'subshader "NoMap" "StandardMesh/Default"\n{\n\tlighting true;\n}\n')
    assert read_rs(text) == {"hut_material0": ("texture/Hut_Wall", False), "leaves": ("texture/leaf", True)}


def test_tree_proxy_spans_the_trees_box():
    data = struct.pack("<3I", 3, 0, 1) + struct.pack("<6f", -2, 0, -3, 2, 9, 3) + bytes(16)
    (cone,) = tree_proxy(data)
    np.testing.assert_allclose(cone.positions.max(0)[1], 9)
    np.testing.assert_allclose(cone.positions.min(0)[1], 0)
    assert cone.positions[:, 0].max() == pytest.approx(2) and cone.faces.max() < len(cone.positions)
    assert tree_proxy(None) is None and tree_proxy(struct.pack("<3I", 4, 0, 1) + bytes(40)) is None


def test_terrain_rows_run_along_z():
    terrain = Terrain(np.array([[0, 1], [2, 3]], np.float32), 4.0, None)
    assert height_at(terrain, np.array([4.0]), np.array([0.0]))[0] == 1
    assert height_at(terrain, np.array([0.0]), np.array([4.0]))[0] == 2


# --- a tiny mod, end to end --------------------------------------------------------------


def dds_bytes(rgba: np.ndarray) -> bytes:
    """An uncompressed 32-bit DDS (A8R8G8B8)."""
    h, w = rgba.shape[:2]
    header = struct.pack("<4s7I44x", b"DDS ", 124, 0x100F, h, w, w * 4, 0, 1)
    pixel = struct.pack("<8I", 32, 0x41, 0, 32, 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    caps = struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    return header + pixel + caps + rgba[..., [2, 1, 0, 3]].astype(np.uint8).tobytes()


GEOMETRIES = """GeometryTemplate.create StandardMesh hut_m1
GeometryTemplate.file hut_m1
GeometryTemplate.create TreeMesh palm_m1
GeometryTemplate.file palm_m1
"""
OBJECTS = """ObjectTemplate.create Bundle hut
ObjectTemplate.addTemplate lodhut
ObjectTemplate.create LodObject lodhut
ObjectTemplate.addTemplate hutfine
ObjectTemplate.addTemplate hutcoarse
ObjectTemplate.create Bundle hutfine
ObjectTemplate.geometry hut_m1
ObjectTemplate.create Bundle hutcoarse
ObjectTemplate.geometry hut_m2
ObjectTemplate.create SimpleObject palm
ObjectTemplate.geometry palm_m1
ObjectTemplate.create SoundObject birds
ObjectTemplate.geometry hut_m1
"""
TERRAIN = """GeometryTemplate.create patchTerrain terrainGeometry
GeometryTemplate.file bf1942\\levels\\Tiny\\Heightmap
GeometryTemplate.worldSize 12
GeometryTemplate.yScale 0.5
GeometryTemplate.waterLevel 1
"""
STATIC = """if v_arg1 == BF1942
Object.create hut
Object.absolutePosition 10/4/0
endIf
Object.create hut
Object.absolutePosition -10/4/0
Object.rotation 90/0/0
Object.create palm
Object.absolutePosition 0/4/8
Object.create birds
Object.absolutePosition 0/4/8
"""


def make_install(root, rs=True):
    """`root/Mods/bf1942`: objects, meshes, a texture and the level `Tiny` (a 3 x 3 heightmap, 4 m apart)."""
    archives = root / "Mods" / "bf1942" / "Archives"
    (archives / "bf1942" / "levels").mkdir(parents=True)
    (archives / "objects.rfa").write_bytes(build_archive({
        "objects/buildings/tiny/geometries.con": GEOMETRIES.encode(),
        "objects/buildings/tiny/objects.con": OBJECTS.encode()}))
    meshes = {"standardmesh/hut_m1.sm": sm_bytes()}
    if rs:
        meshes["standardmesh/hut_m1.rs"] = b'subshader "hut_Material0" "x"\n{\n texture "texture/wall";\n}\n'
    (archives / "standardMesh.rfa").write_bytes(build_archive(meshes))
    (archives / "treeMesh.rfa").write_bytes(build_archive({
        "treemesh/palm_m1.tm": struct.pack("<3I", 3, 0, 1) + struct.pack("<6f", -1, 0, -1, 1, 6, 1) + bytes(8)}))
    red = np.zeros((4, 4, 4), np.uint8)
    red[..., 0] = red[..., 3] = 255
    (archives / "texture.rfa").write_bytes(build_archive({"texture/wall.dds": dds_bytes(red)}))
    heights = (np.arange(9, dtype="<u2") * 512).tobytes()  # 0..8 x 512 x 0.5 / 256: 0 to 8 m
    (archives / "bf1942" / "levels" / "Tiny.rfa").write_bytes(build_archive({
        "bf1942/levels/tiny/init.con": b"rem\n",
        "bf1942/levels/tiny/init/terrain.con": TERRAIN.encode(),
        "bf1942/levels/tiny/staticobjects.con": STATIC.encode(),
        "bf1942/levels/tiny/heightmap.raw": heights}))
    (archives / "bf1942" / "levels" / "Tiny_001.rfa").write_bytes(build_archive({"bf1942/levels/tiny/x.con": b""}))
    (archives / "bf1942" / "levels" / "Gone_001.rfa").write_bytes(build_archive({"bf1942/levels/gone/x.con": b""}))
    return root


def test_install_levels_and_mod_chain(tmp_path):
    root = make_install(tmp_path / "game")
    (root / "Mods" / "XPack1" / "Archives" / "bf1942" / "levels").mkdir(parents=True)
    game = Refractor1Install(root)
    assert (game.game, game.title, game.folder, game.untested) == (
        "bf1942", "Battlefield 1942", "battlefield-1942", False)
    levels = game.levels()
    assert list(levels) == ["Tiny"] and [p.name for p in levels["Tiny"].archives] == ["Tiny.rfa", "Tiny_001.rfa"]
    assert game.chain("xpack1") == ["bf1942", "xpack1"]
    assert Refractor1Install(root / "Mods" / "bf1942").mods_folder == root / "Mods"
    with pytest.raises(Refractor1Error, match="no level"):
        game.level("Wake")
    with pytest.raises(Refractor1Error):
        Refractor1Install(tmp_path / "empty")


def test_level_end_to_end(tmp_path):
    from heat3d_ext_battlefield.legacylevel import write_legacy_level

    game = Refractor1Install(make_install(tmp_path / "game"))
    model = build_refractor1_level(game, "tiny", log=lambda *a: None)
    r = model.report
    # The if-block is skipped (the script is run without arguments): one hut, one palm, a sound.
    assert r["placed objects"] == 3
    assert r["placed meshes"] == 2 and r["meshes missing"] == 0
    assert r["trees (drawn as a cone the size of the tree)"] == 1
    assert r["terrain"] == "3x3 at 4 m" and r["water"] == "at 1 m"
    points = np.concatenate(model.points)
    buildings = points[np.unique(np.concatenate(model.parts["structure:buildings"]))]
    # The hut at -10, turned 90 degrees, spans z -1..1.
    assert buildings[:, 2].min() == pytest.approx(-1) and buildings[:, 2].max() == pytest.approx(1)
    assert "structure:trees" in model.parts
    np.testing.assert_allclose(model.heightfield[0], np.arange(9).reshape(3, 3) * 1.0)
    out = write_legacy_level(model, tmp_path / "Tiny.glb", game.folder)
    raw = out.read_bytes()
    doc = json.loads(raw[20 : 20 + struct.unpack_from("<I", raw, 12)[0]])
    names = {m["name"] for m in doc["meshes"]}
    assert "ground:terrain @battlefield-1942/Tiny" in names


def test_level_with_textures(tmp_path):
    game = Refractor1Install(make_install(tmp_path / "game"))
    model = build_refractor1_level(game, "Tiny", textures=64, log=lambda *a: None)
    # The hut's one material has its colour map; the tree's cone has none.
    assert model.report["textured sections"] == "1 of 2" and model.report["colour maps"] == 1
    image = model.textures["structure:buildings t_wall"]
    assert (image[..., 0] == 255).all()


def test_ground_picture_from_its_tiles(tmp_path):
    root = make_install(tmp_path / "game")
    levels = root / "Mods" / "bf1942" / "Archives" / "bf1942" / "levels"

    def tile(*rgb):
        t = np.full((8, 8, 4), 255, np.uint8)
        t[..., :3] = rgb
        return t

    # 4 x 4 tiles of 256 m; the first lies one in along x and three along z, counted round.
    first = tile(200, 0, 0)
    first[:, 4:, 2] = 90  # its half towards +x
    files = {"bf1942/levels/tiny/textures/tx00x00.dds": dds_bytes(first),
             "bf1942/levels/tiny/textures/tx01x01.dds": dds_bytes(tile(0, 200, 0)),
             "bf1942/levels/tiny/textures/detail.dds": dds_bytes(tile(1, 2, 3))}
    con = (TERRAIN.replace("worldSize 12", "worldSize 1024") + "GeometryTemplate.texBaseName bf1942\\levels\\Tiny\\Textures\\Tx\n"
           "GeometryTemplate.texOffsetX 1\nGeometryTemplate.texOffsetY -1\n")
    (levels / "Tiny_002.rfa").write_bytes(build_archive({
        "bf1942/levels/tiny/init/terrain.con": con.encode(),
        "bf1942/levels/tiny/heightmap.raw": np.zeros(16 * 16, "<u2").tobytes(), **files}))
    model = build_refractor1_level(Refractor1Install(root), "Tiny", textures=64, log=lambda *a: None)
    image = model.textures["ground:terrain"]
    side = image.shape[0] // 4
    assert image.shape[:2] == (4 * side, 4 * side) and model.report["terrain"].endswith("colour map")
    assert tuple(image[3 * side + side // 2, side + side // 8]) == (200, 0, 0)
    assert tuple(image[3 * side + side // 2, 2 * side - side // 8]) == (200, 0, 90)
    assert tuple(image[side // 2, 2 * side + side // 2]) == (0, 200, 0)
    # No tile: a colour of the picture's rim, neither black nor white.
    assert image[2 * side, 0].max() <= 200 and image[2 * side, 0].sum() > 60


def test_the_ground_beyond_the_tiles_has_not_the_colour_of_their_outline(tmp_path):
    # Berlin's one tile is drawn round in red: the whole ground outside it was dark red.
    root = make_install(tmp_path / "game")
    levels = root / "Mods" / "bf1942" / "Archives" / "bf1942" / "levels"
    tile = np.full((256, 256, 4), 255, np.uint8)
    tile[..., :3] = (255, 0, 0)
    tile[1:-1, 1:-1, :3] = (88, 80, 64)
    con = TERRAIN.replace("worldSize 12", "worldSize 1024") + "GeometryTemplate.texBaseName bf1942\\levels\\Tiny\\Textures\\Tx\n"
    (levels / "Tiny_002.rfa").write_bytes(build_archive({
        "bf1942/levels/tiny/init/terrain.con": con.encode(),
        "bf1942/levels/tiny/heightmap.raw": np.zeros(16 * 16, "<u2").tobytes(),
        "bf1942/levels/tiny/textures/tx01x01.dds": dds_bytes(tile)}))
    model = build_refractor1_level(Refractor1Install(root), "Tiny", textures=64, log=lambda *a: None)
    assert np.abs(model.textures["ground:terrain"].astype(int) - (88, 80, 64)).max() <= 8


def test_ground_without_tiles_is_no_white_one(tmp_path):
    model = build_refractor1_level(Refractor1Install(make_install(tmp_path / "game")), "Tiny", textures=64, log=lambda *a: None)
    image = model.textures["ground:terrain"]
    assert 20 < image.mean() < 200


def test_unreadable_mesh_is_counted(tmp_path):
    root = make_install(tmp_path / "game", rs=False)
    archives = root / "Mods" / "bf1942" / "Archives"
    (archives / "standardMesh_001.rfa").write_bytes(build_archive({"standardmesh/hut_m1.sm": b"\x01" * 64}))
    model = build_refractor1_level(Refractor1Install(root), "Tiny", log=lambda *a: None)
    assert model.report["meshes unread"] == 1


def test_vietnam_mod_and_game_detection(tmp_path):
    root = make_install(tmp_path / "game")
    (root / "Mods" / "bf1942").rename(root / "Mods" / "BfVietnam")
    game = Refractor1Install(root)
    assert (game.game, game.folder) == ("bfvietnam", "battlefield-vietnam")
    assert games.describe_install(root) == ("Battlefield Vietnam", "battlefield-vietnam", False)
    assert games.describe_install(make_install(tmp_path / "other")) == ("Battlefield 1942", "battlefield-1942", False)


def test_cli_lists_and_writes_every_level(tmp_path, capsys):
    root = make_install(tmp_path / "game")
    assert cli.main(["levels", "--game", str(root)]) == 0
    out = capsys.readouterr().out
    assert "Tiny" in out and "Battlefield 1942" in out and "untested" not in out
    target = tmp_path / "out"
    assert cli.main(["level", "all", "--game", str(root), "-o", str(target)]) == 0
    assert (target / "Tiny.glb").is_file()


def test_app_finds_the_game_and_its_maps(tmp_path):
    from heat3d_ext_battlefield import standalone_spec

    root = make_install(tmp_path / "game")
    by_key = {g.key: g for g in standalone_spec.SPEC.games}
    assert by_key["bf1942"].find(str(root)) == root and by_key["bfvietnam"].find(str(root)) is None
    (m,) = by_key["bf1942"].maps(root)
    assert (m.id, m.title, [p.name for p in m.sources]) == ("Tiny", "Tiny", ["Tiny.rfa", "Tiny_001.rfa"])
    out = tmp_path / "levels" / "battlefield-1942"
    assert [p.name for p in by_key["bf1942"].extract(root, m, out, print)] == ["Tiny.glb"]
