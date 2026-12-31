"""
Scenery round the play area, on synthetic data: pictures on cards (skyline planes, matte paintings, smoke plumes)
left out, backdrop terrain drawn as ground with the colour map beside it, far geometry kept within reach of the play
area, and a terrain without a colour map drawn through a texture of its slope tint.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from heat3d_ext_battlefield import legacylevel, legacyterrain
from heat3d_ext_battlefield.frostbitelevel import (
    BACKDROP_PART,
    CARD_AREA,
    CARD_NAME,
    REACH,
    Piece,
    _mesh_card,
    card_faces,
    is_card,
    play_rect,
    reach_rect,
    within,
)
from heat3d_ext_battlefield.legacylevel import (
    ROCK,
    LegacyLevelModel,
    LevelLooks,
    baked_colour_map,
    legacy_category,
)


def _quad(x0, z0, x1, z1, y=0.0, upright=False, height=0.0):
    """Two triangles: a flat square on y, or an upright wall from (x0, z0) to (x1, z1), `height` tall."""
    if upright:
        pts = np.array([[x0, y, z0], [x1, y, z1], [x1, y + height, z1], [x0, y + height, z0]], np.float64)
    else:
        pts = np.array([[x0, y, z0], [x1, y, z0], [x1, y, z1], [x0, y, z1]], np.float64)
    return pts, np.array([[0, 1, 2], [0, 2, 3]])


def _join(*quads):
    points, faces, base = [], [], 0
    for p, f in quads:
        points.append(p)
        faces.append(f + base)
        base += len(p)
    return np.concatenate(points), np.concatenate(faces)


def test_skyline_cards_are_cards_and_buildings_and_ground_are_not():
    # Three skyline planes, 2 km wide and 300 m tall, round the play area.
    cards = _join(*(_quad(-1000, z, 1000, z, upright=True, height=300) for z in (-3000, 3000, 3500)))
    assert is_card(*cards)
    # A low-poly backdrop building: walls of 40 x 120 m.
    building = _join(*(_quad(0, 0, 40, 0, upright=True, height=120), _quad(40, 0, 40, 40, upright=True, height=120)))
    assert not is_card(*building)
    # A backdrop ground of a few huge flat triangles.
    ground = _join(_quad(-8000, -8000, 8000, 8000))
    assert not is_card(*ground)


def test_card_names():
    for name in ("backdrop_planes_part09_mesh", "lv_backdropsmokeplume_09_mesh", "lv_backdropmattepainting_09_mesh"):
        assert CARD_NAME.search(name), name
    for name in ("backdrop_buildings_part09_mesh", "backdrop_ground_part09_mesh", "flowerpot_09_mesh"):
        assert not CARD_NAME.search(name), name


def test_a_backdrop_loses_its_upright_skirts_only():
    points, faces = _join(_quad(-5000, -5000, 5000, 5000), _quad(-5000, -5000, 5000, -5000, upright=True, height=200),
                          _quad(0, 0, 10, 0, upright=True, height=10))
    skirts = card_faces(points, faces)
    assert skirts.tolist() == [False, False, True, True, False, False]
    assert (200 * 10_000 / 2) > CARD_AREA


def test_a_mesh_is_a_card_at_its_largest_copy():
    p, f = _quad(-1000, 0, 1000, 0, upright=True, height=300)
    sections = [SimpleNamespace(positions=p.astype(np.float32), faces=f)]
    rows = np.repeat(np.eye(4)[None], 2, axis=0)
    rows[0, :3, :3] *= 0.01
    assert _mesh_card(sections, rows)
    rows[1, :3, :3] *= 0.01
    assert not _mesh_card(sections, rows)


def test_reach_grows_the_play_area_on_every_side():
    assert reach_rect((0, 0, 1000, 500)) == (-REACH, -REACH, 1000 + REACH, 500 + REACH)
    assert reach_rect((0, 0, 8000, 100), 50) == (-50, -50, 8050, 150)


def test_the_play_area_ignores_a_stray_copy():
    origins = np.zeros((200, 3))
    origins[:, 0] = np.linspace(-500, 500, 200)
    origins[:, 2] = np.linspace(-300, 300, 200)
    origins[0] = (-15_000, 0, 0)
    x0, z0, x1, z1 = play_rect(origins, margin=0)
    assert -600 < x0 < -400 and 400 < x1 < 600 and -400 < z0 < -200


def test_a_triangle_stays_only_with_all_corners_within_reach():
    points = np.array([[0, 0, 0], [10, 0, 0], [0, 0, 10], [20_000, 0, 0]], np.float64)
    faces = np.array([[0, 1, 2], [0, 1, 3]])
    assert within(points, faces, (-100, -100, 100, 100)).tolist() == [True, False]


def test_a_piece_keeps_its_points_and_uvs_in_step_when_clipped():
    piece = Piece(texture="t")
    near, nf = _quad(0, 0, 10, 10)
    far, ff = _quad(15_000, 0, 15_010, 10)
    piece.add(near, nf, np.array([[0, 0], [1, 0], [1, 1], [0, 1]], np.float32))
    piece.add(far, ff, np.array([[5, 5], [6, 5], [6, 6], [5, 6]], np.float32))
    assert piece.keep_within(reach_rect((0, 0, 10, 10))) == 2
    points, faces, uvs = np.concatenate(piece.points), np.concatenate(piece.faces), np.concatenate(piece.uvs)
    assert len(points) == len(uvs) == 4 and points[:, 0].max() == 10
    assert uvs.max() == 1 and faces.max() == 3


def test_a_legacy_level_drops_far_parts_and_renumbers_its_points():
    model = LegacyLevelModel("test level")
    model.add("structure:props", *_quad(15_000, 15_000, 15_010, 15_010), (0.5, 0.5, 0.5))
    model.add("ground:terrain", *_quad(0, 0, 100, 100), (0.2, 0.3, 0.1), np.zeros((4, 2), np.float32))
    model.textures["structure:props"] = np.zeros((4, 4, 3), np.uint8)
    assert model.keep_within(reach_rect((0, 0, 100, 100))) == 2
    assert list(model.parts) == ["ground:terrain"] and "structure:props" not in model.textures
    points, colours = np.concatenate(model.points), np.concatenate(model.colours)
    faces = np.concatenate(model.parts["ground:terrain"])
    assert len(points) == len(colours) == 4 and faces.max() == 3
    assert np.allclose(colours, (0.2, 0.3, 0.1)) and points[:, 0].max() == 100


def test_backdrop_terrain_is_ground_and_backdrop_buildings_are_not():
    assert legacy_category("lv/meshes/terrainxbackdrop_09/terrainxbackdrop_09_mesh", ["m"]) == BACKDROP_PART
    assert legacy_category("lv/scenery/backdrop_ground_part09_mesh", ["m"]) == BACKDROP_PART
    assert legacy_category("lv/scenery/backdroplandscape_09/backdroplandscape_09_mesh", ["m"]) == BACKDROP_PART
    assert legacy_category("lv/scenery/backdrop_buildings_part09_mesh", ["m"]) == "structure:buildings"
    assert legacy_category("lv/props/groundslab_09_mesh", ["m"]) == "structure:props"


def _looks(names):
    looks = object.__new__(LevelLooks)
    looks.res = {n: None for n in names}
    looks._folders = None
    return looks


def test_a_material_without_a_colour_map_takes_the_one_named_after_its_mesh_or_shader():
    looks = _looks([
        "lv/meshes/terrainbd_01/t_terrainbd_01_cs", "lv/meshes/terrainbd_01/t_terrainbd_01_n",
        "lv/props/t_sign_02_d", "lv/props/t_other_d",
    ])
    assert looks.named_map("lv/meshes/terrainbd_01/terrainbd_01_mesh") == "lv/meshes/terrainbd_01/t_terrainbd_01_cs"
    assert looks.named_map("lv/props/sign_mesh", "lv/shaders/ss_sign_02") == "lv/props/t_sign_02_d"
    # Two maps beside it and neither named for it: none (a prop is not given a stranger's map).
    assert looks.named_map("lv/props/crate_mesh", "lv/shaders/ss_crate") is None


def test_backdrop_scenery_takes_the_only_colour_map_in_its_folder():
    looks = _looks(["lv/scenery/backdropridge_09/t_ridgefar_09_d", "lv/scenery/backdropridge_09/t_sanddetailmap_09_d",
                    "lv/scenery/backdropridge_09/t_ridgefar_09_n", "lv/props/t_only_d"])
    assert looks.named_map("lv/scenery/backdropridge_09/backdropridge_09_mesh") == \
        "lv/scenery/backdropridge_09/t_ridgefar_09_d"
    # Not backdrop scenery: the only map in the folder is not taken for it.
    assert looks.named_map("lv/props/crate_mesh") is None


def _heightfield():
    """A 300 x 200 m heightfield at 2 m: flat on the left half, a 60 degree slope on the right, NaN in a corner."""
    cols, rows = 151, 101
    x = np.arange(cols) * 2.0
    heights = np.where(x < 150, 10.0, 10.0 + (x - 150) * np.tan(np.radians(60)))[None, :].repeat(rows, 0)
    heights[:10, :10] = np.nan
    return heights.astype(np.float32)


def test_a_terrain_without_a_colour_map_gets_its_slope_tint_baked():
    heights = _heightfield()
    base = (0.30, 0.40, 0.20)
    rgb, x0, z0, s = baked_colour_map(heights, -100.0, 50.0, 2.0, base, largest=64)
    assert max(rgb.shape[:2]) <= 64 and (x0, z0) == (-100.0, 50.0)
    flat, steep = rgb[rgb.shape[0] // 2, 5], rgb[rgb.shape[0] // 2, -3]
    assert np.abs(flat.astype(int) - np.round(np.array(base) * 255)).max() <= 1
    assert np.abs(steep.astype(int) - np.round(np.array(ROCK) * 255)).max() <= 1


def test_the_fine_play_area_and_the_coarse_ground_round_it_close(monkeypatch):
    # Along one side of the play area every other triangle was missing, a row of black teeth.
    monkeypatch.setattr(legacylevel, "COARSE", 40)
    monkeypatch.setattr(legacylevel, "FINE", 100)
    monkeypatch.setattr(legacyterrain, "read_heightfield", lambda *a, **k: (np.zeros((161, 161), np.float32), 0.0, 0.0, 1.0))
    monkeypatch.setattr(legacyterrain, "ground_map", lambda *a, **k: None)
    points, faces, *_ = legacylevel.terrain(None, "test level", (40.0, 48.0, 100.0, 90.0), {})
    a, b, c = points[faces][:, :, [0, 2]].transpose(1, 0, 2).astype(float)
    area = np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])) / 2
    assert set(area) == {0.5, 12.5}
    assert area.sum() == 160 * 160
    # No place is covered twice either: each cell's middle quarter points lie in one triangle of the fine or the coarse.
    fine = area == 0.5
    middle = (a + b + c)[~fine] / 3
    lo, hi = np.min([a[fine], b[fine], c[fine]], (0, 1)), np.max([a[fine], b[fine], c[fine]], (0, 1))
    assert not ((middle > lo) & (middle < hi)).all(1).any()


def test_the_baked_ground_is_drawn_whole_through_its_texture(monkeypatch):
    # The viewer draws untextured ground white: every triangle of a terrain without a colour map must be painted.
    heights = _heightfield()
    monkeypatch.setattr(legacyterrain, "read_heightfield", lambda *a, **k: (heights, -100.0, 50.0, 2.0))
    monkeypatch.setattr(legacyterrain, "ground_map", lambda *a, **k: None)
    report = {}
    points, faces, _colours, _hf, painted = legacylevel.terrain(None, "test level", None, report, textured=True,
                                                                flat_colour=(0.3, 0.4, 0.2))
    assert painted is not None, report
    image, uvs, inside = painted
    assert inside.all() and len(faces) == len(inside)
    assert uvs.min() > 0 and uvs.max() < 1
    assert "baked" in report["terrain"]
    # Untextured, nothing is baked: the flat colours stay as they were.
    _p, _f, _c, _h, painted = legacylevel.terrain(None, "test level", None, {}, textured=False)
    assert painted is None
