"""The ground of Battlefield 3, 4, 1 and V from its layers, masks and roads. Every file here is made up."""

import struct
from types import SimpleNamespace

import numpy as np
import pytest

from heat3d_ext_battlefield import legacydecals, legacyground, legacymasks, legacyterrain, shaderdb
from heat3d_ext_battlefield.frostbite import UnsupportedFrostbite
from heat3d_ext_battlefield.frostbitedecals import Layer
from heat3d_ext_battlefield.legacyebx import name_hash

GAMES = ("bf3", "bf4", "bf1", "bfv")


def database(generation: str, graphs: list[tuple[str, list[str]]]) -> bytes:
    """A shader database with one constant block and one solution a graph."""
    count_at, record, pixel = shaderdb.FORMS[generation]
    section = b"\1" * count_at + struct.pack("<I", len(graphs))
    for _graph, textures in graphs:
        body = bytes(40) + b"".join(t.encode().ljust(128, b"\0") + struct.pack("<II", 7, 1) for t in textures)
        section += struct.pack("<Q", 8 + len(body)) + body
    shader = b"DXBC" + bytes(20) + struct.pack("<I", 40) + bytes(12)
    section += b"\3" * 9 + shader + b"\5" * 21
    section += struct.pack("<I", len(graphs))
    for k in range(len(graphs)):
        row = bytearray(record)
        row[pixel : pixel + 4] = struct.pack("<I", k)
        section += bytes(row)
    section += struct.pack("<I", len(graphs))
    for graph, _ in graphs:
        section += struct.pack("<I", name_hash(graph.lower().encode())) + bytes(28)
    return struct.pack("<III", 1, 1, len(section)) + section


@pytest.mark.parametrize("generation", GAMES)
def test_a_graphs_textures_come_from_the_shader_database(generation):
    data = database(generation, [("Levels/A/Road", ["Art/Road_CS", "Art/Road_NAH"]), ("Levels/A/Empty", []),
                                 ("Levels/A/Road", ["Art/Road_CS"])])
    db = shaderdb.ShaderDatabase(data, generation)
    assert db.textures("levels/a/ROAD") == ["art/road_cs", "art/road_nah"]
    assert db.textures("levels/a/empty") == [] and "levels/a/empty" in db
    assert "levels/a/other" not in db and db.textures("levels/a/other") == []


def test_a_file_that_is_no_shader_database_is_refused():
    with pytest.raises(UnsupportedFrostbite):
        shaderdb.ShaderDatabase(struct.pack("<III", 1, 1, 200) + bytes(200), "bf4")


def _wave(x: np.ndarray, z: np.ndarray) -> np.ndarray:
    return ((np.sin(x / 9.0) + np.cos(z / 7.0)) * 50 + 128).astype(np.uint8)


def _page(box, border: int = 1) -> bytes:
    """The mask page of a quadrant: the wave at its texels and `border` more on each side."""
    step = (box[2] - box[0]) / 64
    xs = box[0] + (np.arange(64 + 2 * border) - border + 0.5) * step
    zs = box[1] + (np.arange(64 + 2 * border) - border + 0.5) * step
    return _wave(xs[None, :], zs[:, None]).tobytes()


QUADRANTS = [(-64.0, -64.0, 0.0, 0.0), (0.0, -64.0, 64.0, 0.0), (0.0, 0.0, 64.0, 64.0), (-64.0, 0.0, 0.0, 64.0)]
SQUARE = (-64.0, -64.0, 64.0, 64.0)


def mask_tree(generation: str, inside: bool, border: int = 1) -> tuple[bytes, bytes]:
    """The masks of one node: layer 0 everywhere, layer 2 by the wave. (resource, pages)"""
    old = generation in ("bf3", "bf4")
    rows = b"".join(struct.pack("<B4fBB", layer, *q, 1, layer == 0) + (struct.pack("<H", 11) if old else b"") + b"\xff" * 11
                    for layer in (0, 2) for q in QUADRANTS)
    pages = b"".join(_page(q, border) for q in QUADRANTS)
    out = b"\7" * 40 + struct.pack("<4f", *SQUARE) + struct.pack("<3I", 1, 8, 0)
    # The first group's first word begins with the last byte before it.
    out += (b"" if old else struct.pack("<I", 4)) + b"\0" + struct.pack("<HI", 8, 4) + rows
    out += (b"\1" + struct.pack("<I", len(pages)) + pages) if inside else b"\0"
    return out + b"\0" * 8, pages


def tree(chunk: bytes = bytes(16)):
    node = SimpleNamespace(depth=0, ix=0, iz=0, size=0, chunk=chunk, flags=1, second=None)
    return SimpleNamespace(square=SQUARE, samples=133, border=2, nodes=[node])


def test_battlefield_3_masks_lie_in_the_resource():
    res, _ = mask_tree("bf3", True)
    masks = legacymasks.read_masks(tree(), res, lambda guid: None, "bf3")
    got = masks.raster(2, (-64.0, -64.0), 1.0, (128, 128))
    at = np.arange(128) - 63.5
    assert np.abs(got * 255 - _wave(at[None, :], at[:, None])).max() <= 1
    assert (masks.raster(0, (-64.0, -64.0), 1.0, (128, 128)) == 1).all()


def test_battlefield_4_masks_lie_behind_the_nodes_heights():
    res, pages = mask_tree("bf4", False)
    chunk = b"\x11" * (133 * 133 * 2 + 17 * 17 * 4 + 1225) + pages
    masks = legacymasks.read_masks(tree(b"\2" * 16), res, lambda guid: chunk, "bf4")
    got = masks.raster(2, (-64.0, -64.0), 1.0, (128, 128))
    at = np.arange(128) - 63.5
    assert np.abs(got * 255 - _wave(at[None, :], at[:, None])).max() <= 1


@pytest.mark.parametrize("generation", ["bf1", "bfv"])
def test_battlefield_1_masks_lie_with_the_node_above(generation):
    # The group's node is a quadrant of the terrain, whose own node holds its pages.
    res, pages = mask_tree(generation, False)
    whole = tree(b"\2" * 16)
    whole.square = (-64.0, -64.0, 192.0, 192.0)
    res = res.replace(struct.pack("<4f", *SQUARE), struct.pack("<4f", *whole.square), 1)
    masks = legacymasks.read_masks(whole, res, lambda guid: pages, generation)
    got = masks.raster(2, (-64.0, -64.0), 1.0, (128, 128))
    at = np.arange(128) - 63.5
    assert np.abs(got * 255 - _wave(at[None, :], at[:, None])).max() <= 1


@pytest.mark.parametrize("border", [1, 4])
@pytest.mark.parametrize("before", [133 * 133 * 2 + 17 * 17 * 4 + 1225, 0])
def test_some_levels_of_battlefield_1_and_v_keep_a_nodes_own_masks_or_wider_borders(border, before):
    # `before` 0: a node without a height page keeps its masks first and its colour map behind them.
    res, pages = mask_tree("bfv", False, border)
    chunk = b"\x11" * before + pages + b"\x77" * legacyterrain.COLOUR_BYTES
    masks = legacymasks.read_masks(tree(b"\2" * 16), res, lambda guid: chunk, "bfv")
    got = masks.raster(2, (-64.0, -64.0), 1.0, (128, 128))
    at = np.arange(128) - 63.5
    assert np.abs(got * 255 - _wave(at[None, :], at[:, None])).max() <= 1


def test_masks_whose_edges_do_not_meet_are_refused():
    res, pages = mask_tree("bf4", False)
    chunk = np.random.default_rng(1).integers(0, 255, 133 * 133 * 2 + 17 * 17 * 4 + 1225 + len(pages), np.uint8).tobytes()
    with pytest.raises(UnsupportedFrostbite, match="do not fit together"):
        legacymasks.read_masks(tree(b"\2" * 16), res, lambda guid: chunk, "bf4")


def test_a_terrain_without_masks_has_none():
    assert legacymasks.read_masks(tree(), bytes(500), lambda guid: None, "bf1") is None


def test_a_map_belongs_to_the_layers_no_mix_has_it_without():
    mixes = [(frozenset({0, 1}), ["base_d", "sand_d"]), (frozenset({0, 2}), ["base_d", "sand_d"]),
             (frozenset({0, 3}), ["base_d", "rock_d"]), (frozenset({0}), ["base_d"]), (frozenset({0, 4}), ["base_d"])]
    maps = legacyground.layer_maps(mixes)
    assert maps == {0: ["base_d"], 1: ["sand_d"], 2: ["sand_d"], 3: ["rock_d"]}


def flat(*rgb):
    return np.zeros((4, 4, 3), np.uint8) + np.array(rgb, np.uint8)


def test_a_map_that_keeps_its_height_in_blue_gives_a_grey():
    assert np.allclose(legacyground.mean_colour(flat(174, 162, 38))[0] * 255, 168)
    assert np.allclose(legacyground.mean_colour(flat(82, 89, 37))[0] * 255, [82, 89, 37])


@pytest.mark.parametrize("packed", [(160, 126, 169), (140, 103, 104), (113, 128, 127), (66, 145, 53), (63, 86, 0),
                                    (136, 109, 97)])
def test_a_map_of_no_grounds_colour_gives_what_it_is_named_for(packed):
    colour, own = legacyground.mean_colour(flat(*packed), ["a/sand_03_d"])
    assert not own and colour[0] > colour[1] > colour[2]
    assert np.isclose((colour[0] + colour[1]) * 255, packed[0] + packed[1])


@pytest.mark.parametrize("ground", [(206, 150, 107), (71, 71, 45), (209, 206, 204), (168, 165, 170), (63, 66, 68),
                                    (66, 73, 43), (120, 131, 121), (136, 112, 97)])
def test_sand_grass_snow_and_rock_keep_their_own_colours(ground):
    colour, own = legacyground.mean_colour(flat(*ground), ["a/ground_03_d"])
    assert own and np.allclose(colour * 255, ground)


@pytest.mark.parametrize("packed", [(149, 151, 168), (168, 176, 97)])
def test_a_sand_map_that_is_blue_or_green_gives_sand(packed):
    colour, own = legacyground.mean_colour(flat(*packed), ["a/xp2_002_sand_d"])
    assert not own and colour[0] > colour[1] > colour[2]
    assert legacyground.mean_colour(flat(157, 151, 143), ["a/t_sand_01_d"])[1]


def test_mud_with_a_snows_relief_over_it_is_a_snowfield():
    mud = np.array([97, 85, 74]) / 255
    maps = ["a/t_gen_mudpile_05_cs", "a/t_gen_mudpile_05_nrh_nrh", "a/t_arctic_snowrough_01_nrh"]
    assert legacyground.under_snow(mud, maps).min() > 0.65
    assert (legacyground.under_snow(mud, maps[:2]) == mud).all()
    trees = ["a/t_neu_backdropbushesfoxhunt_01_d", "a/t_foresttreesarctic_distance_nrh"]
    assert (legacyground.under_snow(mud, trees) == mud).all()
    beach = ["a/beach_pebbles_and_sand_wet_01_cs", "a/t_snow_base_02_n"]
    assert (legacyground.under_snow(mud, beach) == mud).all()
    rocky = ["a/t_arctic_snowrocky_01_cs", "a/t_arctic_snowrocky_01_nrh"]
    assert (legacyground.under_snow(mud, rocky) == mud).all()


def test_asphalt_is_grey_whatever_its_map_keeps_in_blue():
    colour, own = legacyground.mean_colour(flat(135, 132, 67), ["a/asphalt_03_d"])
    assert not own and np.ptp(colour) < 0.02 and 0.5 < colour.mean() < 0.55
    assert legacyground.mean_colour(flat(115, 110, 100), ["a/asphalt_01_d"])[1]


def test_layers_are_painted_over_each_other_by_their_masks():
    from heat3d_ext_battlefield.frostbiteterrain import LayerMasks

    west = (-64.0, -64.0, 0.0, 0.0)
    masks = LayerMasks({0: [(0, SQUARE, 255)], 1: [(1, west, 255)], 5: [(1, west, 255)]})
    under = (np.full((2, 2, 3), 200, np.uint8), -64.0, -64.0, 128.0)
    rgb, x0, z0, step = legacyground.paint_layers(masks, {1: (1.0, 0.0, 0.0), 5: (0.0, 0.0, 1.0)}, under, SQUARE,
                                                  scattered={5})
    assert (x0 - step / 2, z0 - step / 2) == (-64.0, -64.0)
    n = rgb.shape[0]
    assert rgb[2, 2].tolist() == [128, 0, 128]
    assert rgb[n - 3, 2].tolist() == [200, 200, 200]


def test_a_layer_without_a_colour_map_has_the_colour_its_maps_are_named_for():
    snow, grass = (legacyground.named_colour([m]) for m in ("a/t_arctic_snowwind_04_nrh", "a/t_grassbigtile_01_nrh"))
    assert min(snow) > 0.7 and grass[1] > grass[2]
    assert legacyground.named_colour(["a/t_variation_03_rgb"]) is None


def test_a_cliffs_layer_shows_on_steep_ground_only():
    from heat3d_ext_battlefield.frostbiteterrain import LayerMasks

    names = [f"a/terrain__{mix}__2d__0" for mix in ("0mv", "0mv_1mv")]
    db = shaderdb.ShaderDatabase(database("bfv", [(names[0], ["a/t_snow_nrh"]), (names[1], ["a/t_snow_nrh", "a/t_cliffwall_02_c"])]), "bfv")
    assert legacyground.cliff_layers(names, db) == {1}
    # Flat in the west, a metre up a metre in the east.
    heights = np.maximum(np.arange(128) - 64, 0) + np.zeros((128, 1))
    steep = legacyground.steepness(heights, -64.0, -64.0, 1.0)
    masks = LayerMasks({1: [(0, SQUARE, 255)]})
    under = (np.full((2, 2, 3), 200, np.uint8), -64.0, -64.0, 128.0)
    rgb = legacyground.paint_layers(masks, {1: (0.0, 0.0, 0.0)}, under, SQUARE, cliffs={1}, steep=steep)[0]
    n = rgb.shape[0]
    assert rgb[n // 2, n // 4].tolist() == [200] * 3 and rgb[n // 2, 3 * n // 4].tolist() == [0] * 3


def decals(generation: str, bare: bool = False) -> bytes:
    names, flags, wide, wide_uv, wide_rgba = legacydecals.FORMS[generation]
    rows, vertices, index = b"", b"", b""
    for k, x in enumerate((0.0, 40.0)):
        # Battlefield 1 and V mix marks whose vertices have tangents with marks whose have not.
        plain = bare and k == 0
        stride, uv_at, rgba_at = legacydecals.BARE if plain else (wide, wide_uv, wide_rgba)
        head = b"Levels/A/Road_2D\0" + b"\0" * (names - 1)
        where = (4 * k, 4 * k + 4) if generation == "bf3" else (len(vertices), 4 * stride)
        rows += head + struct.pack("<II", 6 * k, 2) + bytes(48) + struct.pack("<fII", 0.01, *where) + (b"\1\0\1" if plain else b"\1" * flags)
        for dx, dz in ((0, 0), (8, 0), (0, 30), (8, 30)):
            v = bytearray(stride)
            v[0:8] = struct.pack("<2f", x + dx, dz)
            v[uv_at : uv_at + 8] = struct.pack("<2f", dx / 8, dz / 8)
            v[rgba_at : rgba_at + 8] = struct.pack("<4e", 1.2, 0, 0, 0)
            vertices += bytes(v)
        index += struct.pack("<6I", *(i + (4 * k if generation == "bf3" else 0) for i in (0, 1, 2, 2, 1, 3)))
    return struct.pack("<fIIBI", 60.0, 0, 1, 0, 2) + rows + struct.pack("<II", len(vertices), len(index)) + vertices + index


@pytest.mark.parametrize("generation, bare", [*((g, False) for g in GAMES), ("bf1", True), ("bfv", True)])
def test_roads_are_laid_on_the_ground(generation, bare):
    read, graphs = legacydecals.read_decals(decals(generation, bare), generation)
    assert graphs == ["Levels/A/Road_2D"] * 2 and [b.triangles for b in read.batches] == [2, 2]
    road = Layer(None, (1.0, 0.0, 0.0), None, False, 1.0)
    ground = (np.zeros((64, 64, 3), np.uint8), 0.5, 0.5, 1.0)
    rgb = legacyground.lay_marks(ground, read, [None, road])[0]
    assert rgb[10, 44].tolist() == [255, 0, 0] and rgb[10, 4].tolist() == [0, 0, 0] and rgb[40, 44].tolist() == [0, 0, 0]


def test_a_file_that_is_no_decal_list_is_refused():
    with pytest.raises(UnsupportedFrostbite):
        legacydecals.read_decals(bytes(12) + b"\0" + struct.pack("<I", 3) + b"\xff" * 40, "bf4")


def test_what_a_road_looks_like_comes_from_its_graphs_maps():
    grey = np.full((8, 8, 3), 90, np.uint8)
    shape = np.zeros((8, 8, 3), np.uint8)
    shape[:, 2:6, 2] = 255
    masks = np.zeros((8, 8, 3), np.uint8)
    masks[:4, :, 0] = 255
    pictures = {"a/road_cs": grey, "a/road_nah": shape, "a/lines_rgb": masks}
    layer = legacydecals.graph_layer("A/Road", ["ash/lightash_rgb", "a/road_nah", "a/road_cs"], pictures.get)
    assert (layer.colour == 90).all() and layer.opacity[0].tolist() == [0, 0, 255, 255, 255, 255, 0, 0]
    lines = legacydecals.graph_layer("A/RoadLinesWhite", ["a/lines_rgb"], pictures.get)
    assert lines.colour is None and lines.opacity[0, 0] == 255 and lines.opacity[7, 0] == 0
    assert legacydecals.graph_layer("A/Cables", ["a/lines_rgb"], pictures.get) is None
    assert legacydecals.graph_layer("A/Cables", [], pictures.get) is None


def test_a_battlefield_4_colour_map_tints_the_ground():
    ground = (np.full((4, 4, 3), 100, np.uint8), 0.5, 0.5, 1.0)
    tint = np.full((8, 8, 3), legacyterrain.NEUTRAL, np.uint8)
    tint[:4] = 32
    rgb, x0, _z0, step = legacyterrain.tinted(ground, (tint, 0.0, 0.0, 0.5))
    assert rgb.shape == (8, 8, 3) and (x0, step) == (0.25, 0.5)
    assert rgb[0, 0].tolist() == [53] * 3 and rgb[7, 7].tolist() == [100] * 3


def test_the_layers_fill_an_unpainted_edge_in_the_colour_maps_shade():
    covered = np.ones((8, 8), bool)
    covered[:2] = False
    layers = np.full((8, 8, 3), 100, np.uint8)
    assert (legacyterrain._filling(layers, covered, np.array([60.0, 80.0, 100.0])) == [60, 80, 100]).all()
    # A map that paints little says nothing about the rest.
    assert (legacyterrain._filling(layers, ~covered, np.array([60.0, 80.0, 100.0])) == 100).all()


def test_paints_inside_a_picture_from_the_air_give_way_to_the_layers():
    rgb = np.zeros((512, 512, 3), np.uint8) + np.array([110, 120, 70], np.uint8)
    rgb[224:288, 224:288] = (0, 255, 0)
    rgb[:, 496:] = 0
    rgb[20:30, 20:30] = (200, 150, 0)  # a yellow field
    layers = (np.full((8, 8, 3), 90, np.uint8), 32.0, 32.0, 64.0)
    out = legacyterrain.without_paints((rgb, 0.0, 0.0, 1.0), layers)[0]
    assert out[256, 256].tolist() == [90] * 3 and out[256, 505].tolist() == [90] * 3
    assert out[100, 100].tolist() == [110, 120, 70] and out[24, 24].tolist() == [200, 150, 0]
    assert (out[..., 1] < 200).all()


def test_a_colour_map_with_much_grey_is_a_tint():
    rgb = np.zeros((64, 64, 3), np.uint8) + np.array([110, 120, 70], np.uint8)
    assert not legacyterrain.is_tint(rgb)
    rgb[:32] = 177
    assert legacyterrain.is_tint(rgb)


def bf3_map(monkeypatch, painted):
    from types import SimpleNamespace

    covered = painted.max(2) > 0
    monkeypatch.setattr(legacyterrain, "_painted", lambda *a: (painted.copy(), covered, 0.0, 0.0, 1.0))
    layers = (np.full((8, 8, 3), 90, np.uint8), 4.0, 4.0, 8.0)
    (rgb, *_), tint = legacyterrain.ground_map(SimpleNamespace(generation="bf3"), "t", layers)
    return rgb, tint


def test_a_battlefield_3_map_of_middle_grey_is_a_tint_and_leaves_the_sea_bed_alone(monkeypatch):
    # Drawn as the ground's colour it made four levels plain grey, and one's sea bed violet.
    painted = np.full((64, 64, 3), 127, np.uint8)
    painted[:32] = (60, 150, 160)
    painted[:8] = (40, 0, 50)
    painted[60:] = 0
    rgb, tint = bf3_map(monkeypatch, painted)
    assert tint and (rgb[:32] == legacyterrain.NEUTRAL).all() and (rgb[60:] == legacyterrain.NEUTRAL).all()
    assert (rgb[40] == 127).all()


def test_a_battlefield_3_picture_from_the_air_with_black_rock_is_the_grounds_colour(monkeypatch):
    painted = np.zeros((64, 64, 3), np.uint8) + np.array([120, 110, 90], np.uint8)
    painted[:20] = 30
    painted[60:] = 0
    rgb, tint = bf3_map(monkeypatch, painted)
    assert not tint and rgb[40, 0].tolist() == [120, 110, 90] and rgb[61].min() > 40
