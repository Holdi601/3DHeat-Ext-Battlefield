"""Battlefield 6 meshes kept as themselves, in the game's own levels of detail (`frostbitelevel.MeshKind`): made up."""

from __future__ import annotations

import struct
from types import SimpleNamespace

import numpy as np
import pytest

from heat3d_ext_battlefield import frostbitelevel as fl
from heat3d_ext_battlefield.frostbiteebx import read_partition
from heat3d_ext_battlefield.frostbitemesh import decode_sections, read_meshset

from . import frostbite_fixtures as fx

WALL = "env/architecture/seu_wall_01_mesh"
GROUP = b"G" * 16


def _strip(n: int) -> tuple[np.ndarray, np.ndarray]:
    """A wall 8 long and 4 high of 2 n triangles."""
    x = np.linspace(0, 8, n + 1)
    p = np.array([(a, b, 0.25 * i % 1) for i, a in enumerate(x) for b in (0.0, 4.0)])
    f = np.array([t for i in range(n) for t in ((2 * i, 2 * i + 1, 2 * i + 2), (2 * i + 2, 2 * i + 1, 2 * i + 3))])
    return p, f


def _group(distances) -> bytes:
    """A MeshLodGroup partition: the distances where the game's lie, the screen share between them."""
    data = bytearray(16 + 0x68)
    for at, d in zip(fl.LODGROUP_DISTANCES, distances):
        struct.pack_into("<f", data, 16 + at, d)
    struct.pack_into("<f", data, 16 + 0x58, 0.03)
    return fx.partition([(fl.LODGROUP, 1)], bytes(data), [16], [], [], [], [], guid=GROUP)


def _asset(group: bytes = GROUP) -> bytes:
    return fx.partition([(b"M" * 16, 1)], bytes(64), [16], [], [(group, b"I" * 16)], [], [])


def _level(shapes=(16, 6, 2), last: str = "M_Thing", mesh: str = WALL, distances=(7.0, 16.0, 28.0, 44.0, 65.0)):
    chunks, meshset = {}, None
    for i, n in enumerate(shapes):
        p, f = _strip(n)
        guid = bytes([65 + i]) * 16
        chunks[guid] = fx.buffers(p, f)
        one = read_meshset(fx.meshset(len(f), len(p), chunk=guid), mesh)
        if meshset is None:
            meshset = one
        else:
            meshset.lods += one.lods
    for s in meshset.lods[-1].sections:
        s.material = last
    files = {mesh: _asset(), "common/artsetup/lodgroups/world": _group(distances)}
    level = SimpleNamespace(
        res={mesh[: -len("_mesh")] + fl.DESTRUCTION_SUFFIX: 0, mesh: 0},
        ebx={n: SimpleNamespace(location=n) for n in files},
        read=lambda at: files[at],
        chunks=chunks,
        chunk=lambda guid: chunks[guid],
    )
    return level, meshset


def _rows() -> np.ndarray:
    turn = np.array([[0, 0, -1], [0, 1, 0], [1, 0, 0]], np.float32)
    out = np.zeros((3, 4, 4), np.float32)
    for m, r, at in zip(out, (np.eye(3), turn * 2, np.diag([-1, 1, 1])), ((10, 0, 5), (-30, 2, 40), (100, 1, 7))):
        m[:3, :3], m[3, :3] = r, at
    return fl.with_variations(out, np.zeros(3, np.uint32))


def _triangles(points: np.ndarray, faces: np.ndarray) -> set:
    # Each triangle from its lowest corner on, its winding kept.
    out = set()
    for t in np.round(points[faces], 2).tolist():
        k = t.index(min(t))
        out.add(str(t[k:] + t[:k]))
    return out


def _kind(level, meshset, first: int = 0, lods=None):
    model = fl.LevelModel()
    found = (meshset, meshset.lods if lods is None else lods)
    fl._add_kind(level, None, model, WALL, found, first, _rows(), 0, fl.lod_groups(level))
    return model


def test_the_copies_of_a_kept_mesh_are_the_triangles_a_melted_one_gives():
    level, meshset = _level()
    model = _kind(level, meshset)
    (kind,) = model.kinds
    assert [kind.triangles(i) for i in range(3)] == [32, 12, 4] and kind.destructible
    for lod, pieces in zip(meshset.lods, kind.levels):
        melted: dict = {}
        sections = decode_sections(lod, level.chunk(lod.chunk), WALL)
        fl._draw(level, None, fl.LevelModel(), WALL, lod, sections, _rows(), kind.kind, True, 0, False, melted, [])
        assert sorted(melted) == sorted(pieces)
        for name, piece in pieces.items():
            whole = _triangles(np.concatenate(melted[name].points), np.concatenate(melted[name].faces))
            p, f = np.concatenate(piece.points), np.concatenate(piece.faces)
            # A mirrored copy is wound the other way round, as the viewer does with one.
            own = [_triangles(p @ m[:3, :3] + m[3, :3], f if np.linalg.det(m[:3, :3]) > 0 else f[:, ::-1]) for m in kind.rows]
            assert set.union(*own) == whole and len(whole) == 3 * len(f)


def test_a_mesh_is_drawn_as_far_as_its_group_says():
    level, meshset = _level()
    assert fl.lod_groups(level) == {GROUP: [7.0, 16.0, 28.0, 44.0, 65.0]}
    assert _kind(level, meshset).kinds[0].distances == [7.0, 16.0]
    # Its finest level left out: the second is drawn from the start to where the third begins.
    assert _kind(level, meshset, first=1).kinds[0].distances == [16.0]
    # A level between two left out: the one before it is drawn on, to where the next one begins.
    assert _kind(level, meshset, lods=[meshset.lods[0], meshset.lods[2]]).kinds[0].distances == [16.0]


def test_numbers_that_are_no_distances_are_not_taken():
    level, meshset = _level(distances=(7.0, 5.0, 28.0, 44.0, 65.0))
    assert fl.lod_groups(level) == {}
    assert _kind(level, meshset).kinds[0].distances is None
    assert fl.lod_distances(level, "env/other_mesh", {GROUP: [1.0]}) is None
    assert read_partition(_asset()).imports == [(GROUP, b"I" * 16)]


def test_the_pictures_a_tree_ends_in_are_its_last_level():
    level, meshset = _level(last="M_Billboard")
    kept = [lod for lod in meshset.lods if not fl._proxy(lod, meshset.lods[0])]
    assert len(kept) == 2  # no melted copy is drawn as cards
    (kind,) = _kind(level, meshset, lods=kept).kinds
    assert len(kind.levels) == 3 and kind.distances == [7.0, 16.0]


def test_which_meshes_are_kept_and_from_which_level():
    def lod(n):
        return SimpleNamespace(sections=[SimpleNamespace(material="M_Thing", vertex_count=n, triangles=n)], drawn={0}, triangles=n)

    def sets(*meshes):
        return {m: (None, [lod(n) for n in run]) for m, _, run in meshes}, {m: (c, run) for m, c, run in meshes}

    found, costs = sets(
        ("env/props/crate_mesh", 100, [4000, 900]),
        ("env/props/once_mesh", 1, [2000]),
        ("env/props/big_mesh", 1, [50000, 9000]),
        ("env/props/ground_mesh", 1, [90000, 100]),
        ("env/water/lake_mesh", 9, [90000, 100]),
    )
    room = 10**9
    own, taken = fl._own_levels(found, costs, {"env/props/ground_mesh"}, 10**6, room)
    assert "env/props/crate_mesh" in own and "env/props/big_mesh" in own
    assert not {"env/props/once_mesh", "env/props/ground_mesh", "env/water/lake_mesh"} & set(own)
    assert set(own.values()) == {0}
    assert taken == sum(fl.VERTEX_BYTES * n + fl.TRIANGLE_BYTES * n for n in (4900, 59000))
    # Too little room: the costliest go without their finest level.
    own, less = fl._own_levels(found, costs, {"env/props/ground_mesh"}, 10**6, taken // 2)
    assert own["env/props/big_mesh"] == 1 and less <= taken // 2 * 3 // 4


def test_a_level_is_written_with_its_kinds(tmp_path):
    lodcells = pytest.importorskip("heat3d_gamefiles.lodcells")
    level, meshset = _level()
    model = _kind(level, meshset)
    ground = fl.Piece()
    ground.add(np.array([[-50, 0, -50], [50, 0, -50], [0, 0, 50]], np.float32), np.array([[0, 2, 1]]))
    model.parts["terrain"] = ground
    # A second mesh of one level, in a tint of its own over an image.
    image = np.zeros((8, 8, 4), np.uint8)
    image[:, :4] = 255
    piece = fl.Piece(texture="t_a_cu", tinted=True)
    piece.add(np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32), np.array([[0, 1, 2]]), np.array([[0, 0], [1, 0], [0, 1]], np.float32), np.full((3, 3), 0.5, np.float32))
    model.images["t_a_cu"] = image
    model.kinds.append(fl.MeshKind("env/props/sign_mesh", "structure:props", [{"structure:props t_a_cu": piece}], _rows()))
    assert fl.kinds_estimate(model) > 0
    out = fl.write_level(model, tmp_path / "level.glb")
    doc, _ = lodcells.read_glb(out)
    walls = [n for n in doc["nodes"] if n.get("extras", {}).get("kind") == "seu_wall_01_mesh"]
    # The copy of size 2 is a node of its own and is drawn twice as far.
    assert sorted((n["extras"]["count"], tuple(n["extras"]["lodDistances"])) for n in walls) == [(1, (14.0, 32.0)), (2, (7.0, 16.0))]
    for n in walls:
        assert n["extras"]["destructible"] is True and n["extras"]["drawAs"] == "structure" and len(n["extras"]["lods"]) == 2
    (sign,) = {n["mesh"] for n in doc["nodes"] if n.get("extras", {}).get("kind") == "sign_mesh"}
    (primitive,) = doc["meshes"][sign]["primitives"]
    look = doc["materials"][primitive["material"]]
    assert look["extras"]["tintByVertexColor"] and look["alphaMode"] == "MASK" and "COLOR_0" in primitive["attributes"]


def test_leaves_are_cut_out_by_the_opacity_map_beside_them(monkeypatch):
    leaf = np.zeros((4, 4, 4), np.uint8)
    leaf[:, :, 1] = 200
    leaf[:, :2, 3] = 255  # leaf or wood, not the leaf's outline
    outline = np.zeros((8, 8, 3), np.uint8)
    outline[4:] = 140
    images = {"v/t_oak_leaves_cu": leaf, "v/t_oak_leaves_a": outline, "v/t_fern_cu": leaf, "v/t_wall_cs": leaf, "v/t_wall_a": outline}
    monkeypatch.setattr(fl, "_image", lambda level, links, name, largest, alpha=False: images[name] if alpha else images[name][:, :, :3])
    links = SimpleNamespace(headers=images)
    cut = fl._colour_map(None, links, "v/t_oak_leaves_cu", 512)
    assert cut.shape == (4, 4, 4) and (cut[0, :, 3] < 128).all() and (cut[3, :, 3] >= 128).all()
    # Without such a map its own alpha, and never for a map whose alpha is smoothness.
    assert (fl._colour_map(None, links, "v/t_fern_cu", 512) == leaf).all()
    assert fl._colour_map(None, links, "v/t_wall_cs", 512).shape == (4, 4, 3)
    # An opacity map with nothing left of the surface is none.
    images["v/t_oak_leaves_a"] = np.zeros((8, 8, 3), np.uint8)
    assert (fl._colour_map(None, links, "v/t_oak_leaves_cu", 512) == leaf).all()
