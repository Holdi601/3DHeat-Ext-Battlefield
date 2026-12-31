"""The older games' meshes kept as themselves, in the game's own levels of detail (`legacykinds`): made up."""

from __future__ import annotations

import struct
from types import SimpleNamespace

import numpy as np
import pytest

from heat3d_ext_battlefield import cli, legacykinds, lodsteps
from heat3d_ext_battlefield.legacylevel import LegacyLevelModel, write_legacy_level
from heat3d_ext_battlefield.legacykinds import GroupTable, KindPiece, LegacyKind, distances_of, fit_distances
from heat3d_ext_battlefield.refractor1 import Refractor1Install, build_refractor1_level, read_sm, read_sm_lods, script_distances
from heat3d_ext_battlefield.refractor2 import Refractor2Install, build_refractor2_level
from heat3d_ext_battlefield.frostbite15 import build_bc2_level
from heat3d_ext_battlefield.rfa import build_archive

from . import test_bc2 as bc2
from . import test_refractor1 as r1
from . import test_refractor2 as r2

placedkinds = pytest.importorskip("heat3d_gamefiles.placedkinds")


@pytest.fixture
def few_are_enough(monkeypatch):
    """The made-up meshes are boxes: keep them however few triangles they come to."""
    monkeypatch.setattr(placedkinds, "MIN_TRIANGLES", 1)


def _nodes(path) -> list[dict]:
    from heat3d_gamefiles.lodcells import read_glb

    doc, _ = read_glb(path)
    return [n for n in doc["nodes"] if "kind" in n.get("extras", {})]


# --- distances -------------------------------------------------------------------------


def test_a_groups_distances():
    world = {"Lod1Distance": 10.0, "Lod2Distance": 30.0, "Lod3Distance": 60.0, "Lod4Distance": 100.0, "Lod5Distance": 140.0}
    assert distances_of(world) == [10, 30, 60, 100, 140]
    # Numbers that do not rise are no distances, and neither is a group without any.
    assert distances_of({**world, "Lod3Distance": 20.0}) is None
    assert distances_of({**world, "Lod1Distance": 0.0}) is None
    assert distances_of({"Name": "LodGroups/World"}) is None


def test_a_mesh_takes_the_distances_of_the_levels_it_has():
    run = [10.0, 30.0, 60.0]
    assert fit_distances(run, [0, 1, 2]) == ([10, 30], 3)
    # The finest left out, or one between: drawn to where the next one that is there begins.
    assert fit_distances(run, [1, 2]) == ([30], 2)
    assert fit_distances(run, [0, 2]) == ([30], 2)
    # A level nobody gets far enough away for is left out, and all after it.
    assert fit_distances([10.0, 200_000.0, 300_000.0], [0, 1, 2]) == ([10], 2)
    assert fit_distances([200_000.0], [0, 1]) == ([], 1)
    # More levels than distances, or no group: the viewer goes by the size on the screen.
    assert fit_distances([10.0], [0, 1, 2]) == (None, 3)
    assert fit_distances(None, [0, 1]) == (None, 2)


def test_a_group_no_level_holds_is_looked_up_in_the_shared_superbundles_once(monkeypatch):
    groups = {"a": (b"A" * 16, 7.0), "b": (b"B" * 16, 9.0), "c": (b"C" * 16, 11.0)}

    def partition(data, name):
        guid, first = groups[data]
        return SimpleNamespace(guid=guid, primary={"Lod1Distance": first, "Lod2Distance": 40.0})

    from heat3d_ext_battlefield import legacyebx

    monkeypatch.setattr(legacyebx, "read_partition", partition)
    opened = []

    def shared(install):
        for name in "bc":
            opened.append(name)
            yield {f"common/lodgroups/{name}": name, "common/other": "none"}

    monkeypatch.setattr(legacykinds, "shared_ebx", shared)
    install = SimpleNamespace(payload=lambda entry: entry)
    table = GroupTable.of(install)
    table.add({"levels/x/lodgroups/a": "a"})
    table.find({b"A" * 16})
    assert opened == []
    table.find({b"A" * 16, b"B" * 16})
    assert opened == ["b"] and table.runs[b"B" * 16] == [9, 40]
    # Another level of the same install: what was read is known, a group that is nowhere is looked for once.
    assert GroupTable.of(install) is table
    table.find({b"X" * 16})
    table.find({b"X" * 16, b"C" * 16})
    assert opened == ["b", "c"] and table.runs[b"X" * 16] is None and table.runs[b"C" * 16] == [11, 40]


# --- Battlefield 1942 and Vietnam ------------------------------------------------------


@pytest.mark.parametrize("stride, blocks", [(40, False), (64, True)])
def test_every_level_of_a_standard_mesh(stride, blocks):
    data = r1.sm_bytes(stride, blocks, materials=("a", "bb"), lods=3)
    lods = read_sm_lods(data)
    assert [[len(m.faces) for m in lod] for lod in lods] == [[12, 12], [10, 10], [8, 8]]
    np.testing.assert_allclose(lods[2][1].positions, r1.BOX)
    assert len(read_sm(data)) == 2 and len(read_sm_lods(data, most=2)) == 2
    # A file that breaks off keeps the levels that are whole.
    assert len(read_sm_lods(data[:-10])) == 2


def test_the_distances_a_script_says():
    def said(**distances):
        return script_distances(SimpleNamespace(lod_distances={int(k[1:]): v for k, v in distances.items()}))

    assert said(_0=0.0, _1=15.0, _2=30.0, _3=40.0) == [15, 30, 40]
    # Up to the first that is not said or does not rise.
    assert said(_1=15.0, _3=40.0) == [15] and said(_1=15.0, _2=10.0) == [15]
    assert said(_0=0.0) is None and script_distances(None) is None


def test_a_level_far_off_the_finest_shape_comes_in_later():
    from heat3d_ext_battlefield.legacykinds import FOCAL_PX, OFF_PX, KindPiece, off_by, seen_alike

    def box(height, corners=8):
        points = np.array([[x, y, z] for x in (0, 10) for y in (0, height) for z in (0, 10)], np.float32)[:corners]
        faces = [[a, b, c] for a in range(corners) for b in range(a) for c in range(b)
                 if any(len({points[i][k] for i in (a, b, c)}) == 1 for k in range(3))]
        return [KindPiece(points, np.array(faces), (0.5, 0.5, 0.5))]

    house, same, low = box(20.0), box(20.0), box(14.0)
    assert off_by(house, same) < 0.01
    assert off_by(house, low) == pytest.approx(6, abs=0.5)
    # The same shape keeps the script's distance; a house with its roof fallen in comes in where that is hardly seen.
    near, far = seen_alike([house, same, low], [15.0, 60.0])
    assert near == 15 and far == pytest.approx(6 * FOCAL_PX / OFF_PX, rel=0.1)
    assert seen_alike([house, low, same], [15.0, 60.0])[1] > seen_alike([house, low, same], [15.0, 60.0])[0]
    assert seen_alike([house], None) is None and seen_alike([house], []) == []


def _install_1942(root, distances=True, second=True):
    r1.make_install(root)
    archives = root / "Mods" / "bf1942" / "Archives"
    (archives / "standardMesh_001.rfa").write_bytes(build_archive({"standardmesh/hut_m1.sm": r1.sm_bytes(lods=3)}))
    if distances:
        geometries = r1.GEOMETRIES.replace(
            "GeometryTemplate.file hut_m1\n",
            "GeometryTemplate.file hut_m1\nGeometryTemplate.setLodDistance 0 0\n"
            "GeometryTemplate.setLodDistance 1 25\n" + "GeometryTemplate.setLodDistance 2 70\n" * second)
        (archives / "objects_001.rfa").write_bytes(build_archive({
            "objects/buildings/tiny/geometries.con": geometries.encode()}))
    return root


def test_1942_meshes_keep_their_levels_and_the_scripts_distances(tmp_path, few_are_enough, monkeypatch):
    # The made-up levels lack whole walls: only the script's own distances here.
    monkeypatch.setattr("heat3d_ext_battlefield.legacykinds.OFF_PX", 1e9)
    game = Refractor1Install(_install_1942(tmp_path / "game"))
    melted = build_refractor1_level(game, "Tiny", log=lambda *a: None)
    model = build_refractor1_level(game, "Tiny", log=lambda *a: None, kinds=True)
    assert melted.kinds == [] and "structure:buildings" in melted.parts
    hut = next(k for k in model.kinds if k.part == "structure:buildings")
    assert "structure:buildings" not in model.parts
    assert [hut.triangles(i) for i in range(3)] == [12, 10, 8] and hut.distances == [25, 70]
    # Placed, it stands where it stood melted.
    points = np.concatenate(melted.points)
    was = points[np.unique(np.concatenate(melted.parts["structure:buildings"]))]
    piece = hut.levels[0][0]
    now = piece.points @ hut.rows[0][:3, :3] + hut.rows[0][3, :3]
    np.testing.assert_allclose(sorted(now.round(3).tolist()), sorted(was.round(3).tolist()), atol=1e-3)
    out = write_legacy_level(model, tmp_path / "Tiny.glb", game.folder)
    (node,) = [n for n in _nodes(out) if n["extras"]["kind"] == "hut_m1"]
    assert node["extras"]["lodDistances"] == [25, 70] and len(node["extras"]["lods"]) == 2


def test_a_1942_level_of_detail_without_a_distance_is_left_out(tmp_path, few_are_enough, monkeypatch):
    # The made-up levels lack whole walls: only the script's own distances here.
    monkeypatch.setattr("heat3d_ext_battlefield.legacykinds.OFF_PX", 1e9)
    game = Refractor1Install(_install_1942(tmp_path / "game", second=False))
    model = build_refractor1_level(game, "Tiny", log=lambda *a: None, kinds=True)
    hut = next(k for k in model.kinds if k.part == "structure:buildings")
    assert [hut.triangles(i) for i in range(len(hut.levels))] == [12, 10] and hut.distances == [25]


def test_1942_meshes_without_distances_leave_them_to_the_viewer(tmp_path, few_are_enough):
    game = Refractor1Install(_install_1942(tmp_path / "game", distances=False))
    model = build_refractor1_level(game, "Tiny", textures=64, log=lambda *a: None, kinds=True)
    hut = next(k for k in model.kinds if k.part == "structure:buildings")
    assert len(hut.levels) == 3 and hut.distances is None
    # In the game's colour map, every level of it.
    assert {p.texture for level in hut.levels for p in level} == {"structure:buildings t_wall"}
    out = write_legacy_level(model, tmp_path / "Tiny.glb", game.folder)
    assert any(n["extras"]["kind"] == "hut_m1" for n in _nodes(out))


# --- Battlefield 2, 2142 and Heroes ----------------------------------------------------


def _mod(tmp_path, **more):
    root = r2.make_mod(tmp_path)
    maps = ("objects/staticobjects/test/textures/base.dds", "Objects\\StaticObjects\\Test\\Textures\\Detail.dds")
    r2._zip(root / "mods" / "bf2" / "Objects_client_patch.zip", {
        "staticobjects/test/crate/meshes/crate.staticmesh": r2.mesh_bytes(maps=maps, **more)})
    return Refractor2Install(root)


def test_battlefield_2_meshes_keep_their_levels(tmp_path, few_are_enough):
    game = _mod(tmp_path, lods=3, thinner=2)
    melted = build_refractor2_level(game, "TestLevel", textures=64, log=lambda *a: None)
    model = build_refractor2_level(game, "TestLevel", textures=64, log=lambda *a: None, kinds=True)
    (crate,) = model.kinds
    assert [crate.triangles(i) for i in range(3)] == [12, 10, 8] and crate.distances is None
    assert len(crate.rows) == 3 and not any(p.startswith("structure") for p in model.parts)
    looks = {p.texture for level in crate.levels for p in level}
    assert looks == {p for p in melted.parts if p.startswith("structure")} and looks <= set(model.textures)
    out = write_legacy_level(model, tmp_path / "TestLevel.glb", game.folder)
    nodes = _nodes(out)
    # The one twice the size is a node of its own: it keeps its shape further out.
    assert sorted(n["extras"]["count"] for n in nodes) == [1, 2]
    assert all(len(n["extras"]["lods"]) == 2 for n in nodes)


def test_a_mesh_too_small_to_be_worth_it_is_melted(tmp_path):
    model = build_refractor2_level(_mod(tmp_path, lods=3, thinner=2), "TestLevel", log=lambda *a: None, kinds=True)
    assert model.kinds == [] and "structure:props" in model.parts


# --- Bad Company 2 ---------------------------------------------------------------------


SETTINGS = "systems/mesh/boxlodsettings"


def _box_asset() -> bytes:
    d = bc2.Dbx().open("partition", guid="EEEE", primaryInstance=bc2.guid(60))
    d.open("instance", guid=bc2.guid(60), type="WorldRender.RigidMeshAsset")
    return d.ref("LodSettings", f"{SETTINGS}/{bc2.guid(61).lower()}").close().close().bytes()


def _settings(ends, off=()) -> bytes:
    d = bc2.Dbx().open("partition", guid="FFFF", primaryInstance=bc2.guid(61))
    d.open("instance", guid=bc2.guid(61), type="WorldRender.MeshLodSettings").scalar("field", 1, name="Enable")
    for n, end in enumerate(ends):
        d.numbers("field", [end], name=f"LodDistance{n}")
    for n in range(len(ends)):
        d.scalar("field", int(n not in off), name=f"Lod{n}Enabled")
    return d.close().close().bytes()


@pytest.mark.parametrize("ends, off, triangles, distances", [
    (None, (), [12, 10, 8], None),  # no settings: by the size on the screen
    ((40.0, 70.0, 100.0, 150.0, 200.0), (), [12, 10, 8], [40, 70]),
    ((40.0, 70.0, 100.0, 150.0, 200.0), (2, 3, 4), [12, 10], [40]),  # the third switched off
])
def test_bad_company_2_meshes_keep_their_levels(tmp_path, few_are_enough, ends, off, triangles, distances):
    root = bc2.bc2_install(tmp_path / "game", group=True)
    boxes = [("Objects/Box/Box.dbx", "<non-resource>", bc2.blueprint_dbx()), ("Objects/Box/Lid.dbx", "<non-resource>", bc2.lid_dbx())]
    boxes += [(f"Objects/Box/Box_Mesh_lod{i}_data.res", "MeshData", bc2.meshdata(bc2.BOX, bc2.BOX_FACES[: 12 - 2 * i])) for i in range(3)]
    if ends:
        boxes += [("Objects/Box/Box_Mesh.dbx", "<non-resource>", _box_asset()),
                  (SETTINGS + ".dbx", "<non-resource>", _settings(ends, off))]
    bc2._write(root / "Dist" / "win32" / "levels" / "mp_common", "level-00.fbrb", bc2.fbrb(boxes, compressed=False))
    melted = build_bc2_level(root, "mp_001")
    model = build_bc2_level(root, "mp_001", kinds=True)
    (box,) = model.kinds
    assert [box.triangles(i) for i in range(len(box.levels))] == triangles and box.distances == distances
    assert len(box.rows) == melted.report["placed copies"] and not any(p.startswith("structure") for p in model.parts)
    placed = np.concatenate([p.points @ m[:3, :3] + m[3, :3] for m in box.rows for p in box.levels[0]])
    was = np.concatenate(melted.points)[np.unique(np.concatenate([f for n, fs in melted.parts.items() if n.startswith("structure") for f in fs]))]
    np.testing.assert_allclose([placed.min(0), placed.max(0)], [was.min(0), was.max(0)], atol=1e-3)


# --- what they share -------------------------------------------------------------------


def _kind(n=1, part="structure:props", at=(0.0,)) -> LegacyKind:
    points = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32)
    rows = np.tile(np.eye(4, dtype=np.float32), (len(at), 1, 1))
    rows[:, 3, 0] = at
    return LegacyKind("objects/a_mesh", part, [[KindPiece(points, np.array([[0, 1, 2]]), (0.5, 0.4, 0.3))]] * n, rows)


def test_what_a_far_graph_draws_looks_as_it_does_close_on():
    def box(texture, is_far=False, size=1.0, faces=r1.BOX_FACES):
        points = np.array(r1.BOX, np.float32) * size
        return KindPiece(points, np.array(faces), (0.5, 0.5, 0.5), texture, points[:, :2] * 7, is_far)

    top = [i for i, f in enumerate(r1.BOX_FACES) if (r1.BOX[f][:, 1] == 1).all()]
    walls = [i for i in range(len(r1.BOX_FACES)) if i not in top]
    assert len(top) == 2
    # Brick walls under a slate roof, and a papered room inside whose walls face the other way.
    room = box("paper", size=0.98)
    room.faces = np.concatenate([room.faces[:, ::-1]] * 5)
    levels = [[box("brick", faces=r1.BOX_FACES[walls]), box("slate", faces=r1.BOX_FACES[top]), room],
              [box("plain")], [box("plain", True), box("wood")]]
    legacykinds.match_far(levels)
    assert [p.texture for p in levels[1]] == ["plain"]
    far = {p.texture: p for p in levels[2]}
    assert {t: len(p.faces) for t, p in far.items()} == {"brick": 10, "slate": 2, "wood": 12}
    assert len(far["slate"].points) == 4  # no vertices it does not use
    # With the texture coordinates it has itself.
    np.testing.assert_allclose(far["brick"].uvs, far["brick"].points[:, :2] * 7)
    # A mesh that is drawn by that graph from close on keeps it as it is.
    alone = [[box("plain", True)], [box("plain", True)]]
    legacykinds.match_far(alone)
    assert [level[0].texture for level in alone] == ["plain", "plain"]


def test_the_costliest_go_without_their_finest_level_where_there_is_no_room():
    costs = {"house": (4, [40_000, 5_000, 900]), "crate": (100, [2_000, 300]), "once": (1, [500]), "empty": (9, [0])}
    assert legacykinds.own_meshes(costs, 10**6) == {"house": 0, "crate": 0}
    assert legacykinds.own_meshes(costs, 20_000) == {"house": 1, "crate": 0}
    assert legacykinds.may_be_kept("structure:trees") and not legacykinds.may_be_kept("ground:rocks")


def test_copies_out_of_reach_are_left_out():
    kinds = [_kind(at=(0.0, 5.0, 900.0)), _kind(at=(900.0,))]
    assert legacykinds.keep_kinds_within(kinds, (-10, -10, 10, 10)) == 2
    assert [len(k.rows) for k in kinds] == [2]


def test_two_meshes_of_one_name_are_two_kinds(tmp_path):
    model = LegacyLevelModel("Tiny")
    model.add("ground:terrain", np.array([[-5, 0, -5], [5, 0, -5], [0, 0, 5]], np.float32), np.array([[0, 2, 1]]), (0.3, 0.3, 0.3))
    # A transform's fourth numbers are not always set in the files.
    first = _kind(at=(1.0, 2.0))
    first.rows[:, :, 3] = -4.3e8
    model.kinds += [first, _kind(part="structure:trees")]
    out = write_legacy_level(model, tmp_path / "Tiny.glb", "battlefield-4")
    assert sorted(n["extras"]["kind"] for n in _nodes(out)) == ["a_mesh", "a_mesh 2"]


def test_no_lod_steps_melts_everything(monkeypatch):
    args = SimpleNamespace(out=None)
    assert cli._kinds(args)
    monkeypatch.setattr(lodsteps, "ENABLED", False)
    assert not cli._kinds(args)
