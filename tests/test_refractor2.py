"""
The Refractor 2 level reader (Battlefield 2, Battlefield 2142), on a tiny mod
built here to the layouts the modules' docstrings describe: zip archives, a
3 x 3 heightmap, one static mesh written by `mesh_bytes`, scripts placing it.
No game file is used.
"""

import json
import struct
import zipfile

import numpy as np
import pytest

from heat3d_ext_battlefield import refractorcon as rc
from heat3d_ext_battlefield.refractor2 import (
    ArchiveFS, Refractor2Error, Refractor2Install, build_refractor2_level, find_mod, read_heights,
    terrain_colour_map)
from heat3d_ext_battlefield.staticmesh import MeshError, read_mesh

# --- builders ------------------------------------------------------------------


def _string(s: str) -> bytes:
    return struct.pack("<I", len(s)) + s.encode("latin-1")


#: A box 2 m wide (x), 1 m high (y) and 0.5 m deep (z), standing on y = 0: 8 corners, 12 triangles.
BOX = np.array([[x, y, z] for x in (-1.0, 1.0) for y in (0.0, 1.0) for z in (-0.25, 0.25)], np.float32)
BOX_FACES = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1],
                      [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])


def mesh_bytes(kind="staticmesh", version=11, technique="BaseDetail", maps=("base.dds", "detail.dds"),
               lods=1, alpha=0, thinner=0) -> bytes:
    """A mesh file of one geom: the box at every LOD, each LOD's material using all of it, or `thinner` triangles
    fewer than the one before."""
    attributes = [(0, 0, 2, 0), (0, 12, 2, 3), (0, 24, 4, 2), (0, 28, 1, 5), (0, 36, 1, 5 + 256), (255, 0, 17, 0)]
    stride = 44
    vertices = b""
    for k, p in enumerate(BOX):
        vertices += struct.pack("<3f3f4B2f2f", *p, 0, 1, 0, 0, 0, 0, 0, p[0], p[1], 10 * p[0], 10 * p[2])
    indices = BOX_FACES.ravel().astype("<u2").tobytes()
    out = struct.pack("<5I", 0, version, 0, 0, 0) + b"\x00"
    out += struct.pack("<I", 1) + struct.pack("<I", lods)
    out += struct.pack("<I", len(attributes)) + b"".join(struct.pack("<4H", *a) for a in attributes)
    out += struct.pack("<III", 4, stride, len(BOX)) + vertices
    out += struct.pack("<I", len(BOX_FACES) * 3) + indices + struct.pack("<I", 8)
    for _ in range(lods):
        out += struct.pack("<6f", *BOX.min(0), *BOX.max(0))
        if version <= 6:
            out += struct.pack("<3f", 0, 0, 0)
        out += struct.pack("<I", 1)
        if kind == "staticmesh":
            out += np.eye(4, dtype="<f4").tobytes()
    for lod in range(lods):
        out += struct.pack("<I", 1) + struct.pack("<I", alpha)
        out += _string(f"{'Static' if kind == 'staticmesh' else 'Bundled'}Mesh.fx") + _string(technique)
        out += struct.pack("<I", len(maps)) + b"".join(_string(m) for m in maps)
        out += struct.pack("<4I", 0, 0, (len(BOX_FACES) - thinner * lod) * 3, len(BOX)) + struct.pack("<2I", 0, 0)
        if version == 11:
            out += struct.pack("<6f", *BOX.min(0), *BOX.max(0))
    return out


def dds_bytes(rgba: np.ndarray) -> bytes:
    """An uncompressed 32-bit DDS (A8R8G8B8)."""
    h, w = rgba.shape[:2]
    header = struct.pack("<4s7I44x", b"DDS ", 124, 0x100F, h, w, w * 4, 0, 1)
    pixel = struct.pack("<8I", 32, 0x41, 0, 32, 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    caps = struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    bgra = rgba[..., [2, 1, 0, 3]].astype(np.uint8)
    return header + pixel + caps + bgra.tobytes()


def _zip(path, files: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data if isinstance(data, bytes) else data.encode("latin-1"))


#: The 3 x 3 heightmap: words row by row (rows along +z), heights word x 0.01 m.
WORDS = np.array([[0, 100, 200], [300, 400, 500], [600, 700, 800]], np.uint16)

HEIGHTDATA = """heightmapcluster.create HeighmapCluster
heightmapcluster.setClusterSize 1
heightmapcluster.setHeightmapSize 8
rem --- primary ---
heightmapcluster.addHeightmap Heightmap 0 0
heightmap.setSize 3 3
heightmap.setScale 4/0.01/4
heightmap.setBitResolution 16
heightmap.loadHeightData Levels/TestLevel/HeightmapPrimary.raw
heightmapcluster.addHeightmap Heightmap 1 0
heightmap.setSize 3 3
heightmap.setScale 4/1/4
heightmap.setBitResolution 8
heightmap.loadHeightData Levels\\TestLevel\\HeightmapSecondary_R1.raw
heightmapcluster.setSeaWaterLevel 2.5
"""

STATICOBJECTS = """if v_arg1 == BF2Editor
run /objects/staticobjects/test/crate/crate.con
endIf
rem *** crate ***
Object.create crate
Object.absolutePosition 10/4/0
Object.layer 1

Object.create crate
Object.absolutePosition -10/4/0
Object.rotation 90/0/0
"""

CRATE = """GeometryTemplate.create StaticMesh crate
ObjectTemplate.create SimpleObject crate
ObjectTemplate.geometry crate
include crate.tweak
"""


def make_mod(tmp_path, game="bf2", patch=True):
    """A game folder `<tmp>/game/mods/<game>` with one level, `TestLevel`; returns the game folder."""
    root = tmp_path / "game"
    mod = root / "mods" / game
    two = game == "bf2"
    objects_server = {"staticobjects/test/crate/crate.con": CRATE,
                      "staticobjects/test/crate/crate.tweak": "ObjectTemplate.hasCollisionPhysics 1\n",
                      "staticobjects/test/fx/smoke.con": "ObjectTemplate.create Emitter smoke\n"}
    objects_client = {"staticobjects/test/crate/meshes/crate.staticmesh": mesh_bytes(maps=(
        "objects/staticobjects/test/textures/base.dds", "Objects\\StaticObjects\\Test\\Textures\\Detail.dds"))}
    red = np.zeros((4, 4, 4), np.uint8)
    red[..., 0] = red[..., 3] = 255
    objects_client["staticobjects/test/textures/detail.dds"] = dds_bytes(red)
    if two:
        _zip(mod / "Objects_server.zip", objects_server)
        _zip(mod / "Objects_client.zip", objects_client)
    else:
        _zip(mod / "Objects" / "StaticObjects_server.zip", {k.split("/", 1)[1]: v for k, v in objects_server.items()})
        _zip(mod / "Objects" / "StaticObjects_client.zip", {k.split("/", 1)[1]: v for k, v in objects_client.items()})
    _zip(mod / "Common_client.zip", {"Textures/readme.txt": "x"})
    level = mod / "Levels" / "TestLevel"
    _zip(level / "server.zip", {
        "Heightdata.con": HEIGHTDATA,
        "HeightmapPrimary.raw": WORDS.astype("<u2").tobytes(),
        "HeightmapSecondary_R1.raw": bytes([1, 2, 3] * 3),
        "StaticObjects.con": STATICOBJECTS,
        "Overgrowth/OvergrowthCollision.con": "Object.create crate\n"
                                              "Object.absoluteTransformation [2/0/0/0][0/2/0/0][0/0/2/0][0/4/8/1]\n",
    })
    green = np.zeros((2, 2, 4), np.uint8)
    green[..., 1] = green[..., 3] = 255
    _zip(level / "client.zip", {f"Colormaps/tx{a:02d}x{b:02d}.dds": dds_bytes(green) for a in range(2) for b in range(2)})
    if patch and two:
        # A patch archive mounts after the base one and replaces its file.
        _zip(mod / "Objects_server_patch.zip", {"staticobjects/test/crate/crate.tweak": "rem patched\n"})
    return root


# --- archives ------------------------------------------------------------------


def test_archive_paths_ignore_case_and_slashes(tmp_path):
    _zip(tmp_path / "a.zip", {"Some/Folder/File.CON": "one"})
    fs = ArchiveFS()
    fs.mount(tmp_path / "a.zip", "Objects")
    assert fs.read("objects/some/folder/file.con") == b"one"
    assert fs.read("\\OBJECTS\\Some\\Folder\\..\\Folder\\file.con") == b"one"
    assert fs.read("objects/some/file.con") is None
    assert fs.under("Objects/Some") == ["objects/some/folder/file.con"]


def test_a_later_archive_wins(tmp_path):
    root = make_mod(tmp_path)
    game = Refractor2Install(root)
    assert game.game == "bf2" and game.folder == "battlefield-2" and not game.untested
    assert game.fs.read("objects/staticobjects/test/crate/crate.tweak") == b"rem patched\n"
    assert game.fs.read("Common/Textures/readme.txt") == b"x"


def test_an_archives_script_says_what_mounts_where_and_the_first_listed_wins(tmp_path):
    root = make_mod(tmp_path, patch=False)
    mod = root / "mods" / "bf2"
    _zip(mod / "Own_server.zip", {"crate/crate.tweak": "rem own\n"})
    (mod / "ServerArchives.con").write_text(
        "fileManager.mountArchive Own_server.zip Objects/staticobjects/test\n"
        "fileManager.mountArchive Objects_server.zip Objects\n"
        "fileManager.mountArchive Objects_client.zip Objects\n"
        "fileManager.mountArchive Missing.zip Objects\n")
    game = Refractor2Install(root)
    assert game.fs.read("objects/staticobjects/test/crate/crate.tweak") == b"rem own\n"
    assert game.fs.exists("objects/staticobjects/test/crate/crate.con")
    # Common_client.zip is not listed, so not mounted.
    assert not game.fs.exists("common/textures/readme.txt")


def test_the_mod_folder_itself_and_the_2142_layout(tmp_path):
    root = make_mod(tmp_path, game="bf2142")
    mod = root / "mods" / "bf2142"
    assert find_mod(root) == mod
    game = Refractor2Install(mod)
    assert game.game == "bf2142" and game.folder == "battlefield-2142"
    # Objects/StaticObjects_server.zip mounts at objects/staticobjects.
    assert game.fs.exists("objects/staticobjects/test/crate/crate.con")
    assert list(game.levels()) == ["TestLevel"]


def test_another_mod_is_taken_as_heroes_and_marked_untested(tmp_path):
    root = make_mod(tmp_path, game="heroes_mod")
    game = Refractor2Install(root)
    assert game.game == "heroes" and game.untested


def test_a_folder_without_a_mod_is_refused(tmp_path):
    (tmp_path / "empty").mkdir()
    with pytest.raises(Refractor2Error):
        Refractor2Install(tmp_path / "empty")


def test_levels_and_their_mount(tmp_path):
    game = Refractor2Install(make_mod(tmp_path))
    assert list(game.levels()) == ["TestLevel"]
    info = game.mount_level("testlevel")
    assert info.name == "TestLevel"
    assert game.fs.exists("levels/testlevel/heightmapprimary.raw")
    assert game.fs.exists("Levels/TestLevel/Colormaps/tx01x01.dds")
    with pytest.raises(Refractor2Error):
        game.level("nowhere")


# --- the heightmap ---------------------------------------------------------------


def test_heightmap_scale_and_layout(tmp_path):
    game = Refractor2Install(make_mod(tmp_path))
    game.mount_level("TestLevel")
    cluster = read_heights(game, "TestLevel")
    p = cluster.primary
    assert p.size == (3, 3) and p.scale == (4.0, 0.01, 4.0) and cluster.extent == 8.0
    assert cluster.water == 2.5
    np.testing.assert_allclose(p.heights, WORDS * 0.01, rtol=1e-6)
    # Centred on the origin, columns along +x, rows along +z.
    assert p.origin(cluster.extent) == (-4.0, -4.0)
    np.testing.assert_allclose(cluster.height_at([-4, 4, -4, 0], [-4, -4, 4, 0]), [0, 2, 6, 4], atol=1e-5)
    np.testing.assert_allclose(cluster.height_at([2], [0]), [4.5], atol=1e-5)
    # The 8-bit secondary in cell (1, 0) lies one extent along +x; backslashes in its path are read as folders.
    (far,) = cluster.secondary
    assert far.cell == (1, 0) and far.origin(cluster.extent) == (4.0, -4.0)
    np.testing.assert_allclose(far.heights[0], [1, 2, 3])


def test_terrain_colour_map_tiles(tmp_path):
    game = Refractor2Install(make_mod(tmp_path))
    game.mount_level("TestLevel")
    cluster = read_heights(game, "TestLevel")
    image, x0, z0, texel = terrain_colour_map(game, "TestLevel", cluster, 64)
    # Two tiles a side cover the 8 m square edge to edge.
    assert image.shape[0] == image.shape[1] and image.shape[2] == 3
    assert (x0, z0) == (-4.0, -4.0) and texel * image.shape[1] == pytest.approx(8.0)
    assert (image[..., 1] == 255).all() and (image[..., 0] == 0).all()


# --- the mesh ----------------------------------------------------------------------


@pytest.mark.parametrize("kind,version", [("staticmesh", 11), ("staticmesh", 10), ("staticmesh", 4),
                                          ("bundledmesh", 10), ("bundledmesh", 6)])
def test_mesh_layouts(kind, version):
    mesh = read_mesh(mesh_bytes(kind, version, lods=2), kind, "box")
    assert mesh.version == version and len(mesh.geoms) == 1 and len(mesh.geoms[0]) == 2
    np.testing.assert_allclose(mesh.positions(), BOX)
    ((material, used, faces),) = mesh.sections(0, 0)
    np.testing.assert_array_equal(used[faces], BOX_FACES)
    assert mesh.geoms[0][0].triangles == 12
    np.testing.assert_allclose(mesh.geoms[0][0].low, BOX.min(0))
    assert material.technique == "BaseDetail" and material.maps == ["base.dds", "detail.dds"]
    np.testing.assert_allclose(mesh.uvs(1)[:, 0], 10 * BOX[:, 0])
    assert (mesh.parts() == 0).all()


def test_mesh_damage_is_refused():
    data = mesh_bytes()
    with pytest.raises(MeshError):
        read_mesh(data[:-3], "staticmesh")
    with pytest.raises(MeshError):
        read_mesh(data + b"\x00", "staticmesh")
    with pytest.raises(MeshError):
        read_mesh(data, "skinnedmesh")


@pytest.mark.parametrize("technique,maps,bundled,want", [
    ("BaseDetailDirtNDetail", ["b", "de", "di", "deb", "lut"], False, ("de", 1)),
    ("Base", ["b", "lut"], False, ("b", 0)),
    ("BaseDetailCrackNDetailNCrack", ["b", "de", "cr", "deb", "crb", "lut"], False, ("de", 1)),
    ("ColormapGloss", ["c", "n", "w"], True, ("c", 0)),
])
def test_the_colour_map_of_a_material(technique, maps, bundled, want):
    mesh = read_mesh(mesh_bytes(technique=technique, maps=tuple(maps)), "staticmesh")
    assert mesh.geoms[0][0].materials[0].colour_map(bundled) == want


# --- placement -----------------------------------------------------------------------


def test_yaw_turns_z_towards_x_and_absolute_transformations_are_kept():
    scripts = rc.Scripts()
    run = rc.Interpreter(lambda path: None, scripts)
    run.run_text("GeometryTemplate.create StaticMesh g\nObjectTemplate.create SimpleObject t\nObjectTemplate.geometry g\n"
                 "Object.create t\nObject.absolutePosition 1/2/3\nObject.rotation 90/0/0\nObject.layer 2\n"
                 "Object.create t\nObject.absoluteTransformation [0/0/-2/0][0/2/0/0][2/0/0/0][5/6/7/1]\n")
    assert scripts.placed[0].layer == 2
    (a, b) = rc.placed_geometries(scripts)["g"]
    np.testing.assert_allclose(np.array([1.0, 0, 0, 1]) @ a, [1, 2, 2, 1], atol=1e-9)
    np.testing.assert_allclose(np.array([0.0, 0, 1, 1]) @ a, [2, 2, 3, 1], atol=1e-9)
    np.testing.assert_allclose(np.array([1.0, 0, 0, 1]) @ b, [5, 6, 5, 1], atol=1e-9)
    assert scripts.placed[1].position == (5.0, 6.0, 7.0)


def test_backslash_paths_in_scripts_run():
    files = {"levels/a/main.con": b"run sub\\other.con\n", "levels/a/sub/other.con": b"Object.create t\n"}
    scripts = rc.Scripts()
    rc.Interpreter(lambda p: files.get(p.lower()), scripts).run("levels/a/main.con")
    assert [p.template for p in scripts.placed] == ["t"] and not scripts.missing


# --- the level, end to end -------------------------------------------------------------


def _glb(path):
    raw = path.read_bytes()
    assert raw[:4] == b"glTF"
    length = struct.unpack_from("<I", raw, 12)[0]
    return json.loads(raw[20 : 20 + length])


def test_level_end_to_end(tmp_path):
    from heat3d_ext_battlefield.legacylevel import write_legacy_level

    game = Refractor2Install(make_mod(tmp_path))
    model = build_refractor2_level(game, "testlevel", log=lambda *a: None)
    assert model.name == "TestLevel"
    r = model.report
    # Two copies from StaticObjects.con, one from the overgrowth's collision script; the template comes from
    # objects/.../crate.con, found by its name.
    assert r["placed objects"] == 3 and r["placed meshes"] == 1 and r["placed copies"] == 3 and r["meshes missing"] == 0
    assert r["terrain"].startswith("3x3 at 4 m") and r["water"] == "at 2.5 m"
    assert set(model.parts) == {"structure:props", "ground:terrain", "ground:terrain far", "water:water"}
    points = np.concatenate(model.points)
    props = points[np.unique(np.concatenate(model.parts["structure:props"]))]
    # The unrotated copy at (10, 4, 0) spans x 9..11; the one turned 90 degrees spans z -1..1 at x -10;
    # the overgrowth one is twice the size at (0, 4, 8).
    near = props[np.abs(props[:, 0] - 10) <= 1.01]
    assert near[:, 0].min() == pytest.approx(9) and near[:, 2].max() == pytest.approx(0.25)
    turned = props[np.abs(props[:, 0] + 10) <= 0.26]
    assert turned[:, 2].min() == pytest.approx(-1) and turned[:, 2].max() == pytest.approx(1)
    big = props[props[:, 2] > 5]
    assert big[:, 0].min() == pytest.approx(-2) and big[:, 1].max() == pytest.approx(6)
    # The terrain: 8 triangles; the secondary, drawn every second sample: 2; the water: 2.
    assert r["triangles"] == 3 * 12 + 8 + 2 + 2
    out = write_legacy_level(model, tmp_path / "TestLevel.glb", game.folder)
    doc = _glb(out)
    names = {m["name"] for m in doc["meshes"]} | {n.get("name") for n in doc["nodes"]}
    assert "structure:props @battlefield-2/TestLevel" in names and "ground:terrain @battlefield-2/TestLevel" in names
    assert doc["asset"]["extras"]["level"] == "TestLevel"


def test_level_with_textures(tmp_path):
    from heat3d_ext_battlefield.legacylevel import write_legacy_level

    game = Refractor2Install(make_mod(tmp_path))
    model = build_refractor2_level(game, "TestLevel", textures=64, log=lambda *a: None)
    # The material's Detail map (its second, on the second texture coordinates) is red.
    assert "structure:props t_detail" in model.textures
    assert (model.textures["structure:props t_detail"][..., 0] == 255).all()
    assert model.textures["ground:terrain"].shape[2] == 3
    assert model.report["textured sections"] == "1 of 1"
    doc = _glb(write_legacy_level(model, tmp_path / "t.glb", game.folder))
    assert len(doc["images"]) == 2
