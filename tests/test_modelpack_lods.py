"""The model pack's levels of detail: the game's own levels (finest whole), the far-level rule (the game's coarsest level of 600-8,000 triangles, else one simplified), parts split for the
viewer's 16-bit packing, and the Battlefield 4/1 vehicle tree's tracks and unplaced parts. Synthetic data only."""

import json
import struct

import numpy as np
import pytest

from heat3d_ext_battlefield import legacygear as lg
from heat3d_ext_battlefield.legacyebx import Import, Instance, Ref
from heat3d_ext_battlefield.modelpack import (FAR_MAX, merge, FAR_MIN, VERT_CAP, Pack, far_target, fit_parts, lod_chain, lods_of,
                                             tris)


def grid(n: int, x0: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """A flat n x n vertex grid (2 (n-1)^2 triangles), every vertex distinct."""
    xs, zs = np.meshgrid(np.arange(n, dtype=float), np.arange(n, dtype=float), indexing="ij")
    v = np.stack([xs.ravel() * 0.01 + x0, np.zeros(n * n), zs.ravel() * 0.01], 1)
    i = np.arange(n * n).reshape(n, n)
    a, b, c, d = i[:-1, :-1].ravel(), i[1:, :-1].ravel(), i[:-1, 1:].ravel(), i[1:, 1:].ravel()
    return v, np.concatenate([np.stack([a, b, c], 1), np.stack([b, d, c], 1)])


def test_lod_chain_takes_the_games_levels_and_the_coarsest_far_level_of_600_to_8000():
    # finest, the next with fewer triangles, then the coarsest after it with FAR_MIN..FAR_MAX triangles.
    assert lod_chain([24000, 13000, 8300, 4000, 2000]) == [0, 1, 4]
    assert lod_chain([5000, 2000, 500, 700, 300]) == [0, 1, 3]
    assert lod_chain([24000, 13000, 7600, 3000, 760]) == [0, 1, 4]
    # No level after the coarse one within FAR_MIN..FAR_MAX: no far entry (one is simplified).
    assert lod_chain([5000, 2000, 500, 200]) == [0, 1]
    assert lod_chain([46000, 29000, 21000, 17000, 13000]) == [0, 1]
    # A level no smaller than the finest is not a coarser level.
    assert lod_chain([1000, 1000, 400]) == [0, 2]
    assert lod_chain([800]) == [0]
    assert (FAR_MIN, FAR_MAX) == (600, 8000)


def test_far_target_aims_at_8000_and_never_below_600():
    assert far_target(21000) == FAR_MAX
    assert far_target(5000) == 2500
    assert far_target(900) == FAR_MIN


def test_a_far_level_the_game_lacks_is_simplified_per_part_to_about_8000_keeping_the_joints():
    pytest.importorskip("fast_simplification")
    gun = grid(30, 3.0)
    levels = [(0, {"hull": grid(160), "gun": gun}), (1, {"hull": grid(140), "gun": gun}),
              (2, {"hull": grid(110), "gun": gun}), (3, {"hull": grid(80), "gun": gun})]
    out = lods_of(levels, "ground")
    assert [(src, simplified) for src, _p, simplified in out[:2]] == [(0, False), (1, False)]
    src, far, simplified = out[2]
    # From the smallest level over FAR_MAX after the coarse one (level 3: 12,482 + 1,682 triangles).
    assert src == 3 and simplified
    assert set(far) == {"hull", "gun"}
    assert FAR_MIN <= tris(far) <= FAR_MAX * 1.1


def test_simplifying_keeps_small_pieces_whole():
    pytest.importorskip("fast_simplification")
    from heat3d_ext_battlefield.modelpack import KEEP_PIECE, pieces, simplify

    big = grid(100)
    # Twenty struts of two triangles each, apart from the big piece and each other.
    struts = [(np.array([[0, 1, 0], [0.05, 1, 0], [0, 2, 0], [0.05, 2, 0]], float) + [k, 0, 0], np.array([[0, 1, 2], [1, 3, 2]]))
              for k in range(20)]
    v, f = merge([big] + struts)
    assert len(np.unique(pieces(f, len(v)))) == 21
    out = simplify({"hull": (v, f)}, 4000)["hull"]
    assert tris({"hull": out}) <= 4400
    # Every strut is still there: 21 pieces, the struts' 40 triangles among them.
    lab = pieces(out[1], len(out[0]))
    sizes = np.bincount(lab[out[1][:, 0]])
    assert len(sizes) == 21 and sorted(sizes)[:20] == [2] * 20 and KEEP_PIECE >= 2


def test_the_finest_level_is_kept_whole_and_lower_levels_are_the_games():
    fine, mid, far = grid(60), grid(20), grid(19)
    levels = [(0, {"hull": fine}), (1, {"hull": mid}), (2, {"hull": far})]
    out = lods_of(levels, "ground")
    assert [(src, simplified) for src, _p, simplified in out] == [(0, False), (1, False), (2, False)]
    assert tris(out[0][1]) == len(fine[1])
    assert out[0][1]["hull"][0] is fine[0]


def test_a_model_with_one_level_gets_lower_levels_from_it():
    v, f = grid(40)
    out = lods_of([(0, {"hull": (v, f)})], "ground")
    assert len(out) == 3 and out[0][0] == 0 and not out[0][2]
    assert tris(out[0][1]) == len(f)
    # The lower levels come from the finest (simplified where the simplifier is installed, else the same).
    assert all(tris(p) <= len(f) for _s, p, _x in out[1:])


def test_static_parts_over_the_vertex_cap_are_split_and_keep_every_triangle():
    v, f = grid(300)  # 90,000 vertices
    assert len(v) > VERT_CAP
    parts, cut = fit_parts({"hull": (v, f), "gear": grid(10)})
    assert not cut
    hulls = [n for n in parts if n.split(".")[0] == "hull"]
    assert hulls[:2] == ["hull", "hull.2"] and hulls == ["hull"] + [f"hull.{k}" for k in range(2, len(hulls) + 1)]
    assert all(len(parts[n][0]) <= VERT_CAP for n in parts)
    assert sum(len(parts[n][1]) for n in hulls) == len(f)
    # The pieces hold the same triangles, in place.
    area = lambda vv, ff: float(np.linalg.norm(np.cross(vv[ff[:, 1]] - vv[ff[:, 0]], vv[ff[:, 2]] - vv[ff[:, 0]]), axis=1).sum())
    assert abs(sum(area(*parts[n]) for n in hulls) - area(v, f)) < 1e-6


def test_a_jointed_part_over_the_cap_is_brought_under_it_not_split():
    v, f = grid(300)
    parts, cut = fit_parts({"turret": (v, f)})
    assert list(parts) == ["turret"] and cut
    assert len(parts["turret"][0]) <= VERT_CAP


def _read_glb(path):
    b = path.read_bytes()
    n = struct.unpack_from("<I", b, 12)[0]
    return json.loads(b[20 : 20 + n])


def test_pack_writes_the_games_levels_split_parts_and_joints(tmp_path):
    big = grid(300)
    levels = [(0, {"hull": big, "turret": grid(30, 5.0), "rotor": grid(10, 9.0)}),
              (1, {"hull": grid(80), "turret": grid(12, 5.0), "rotor": grid(6, 9.0)}),
              (2, {"hull": grid(25), "turret": grid(6, 5.0), "rotor": grid(4, 9.0)})]
    pack = Pack(tmp_path, "battlefield-test", "b1", "test")
    e = pack.add("unit", levels, "ground", "mbt", pivots={"turret": [5.0, 0.0, 0.0], "rotor": [9.04, 0.0, 0.04]})
    assert e["sourceLods"] == [0, 1, 2]
    assert e["tris"][0] == sum(len(x[1]) for x in levels[0][1].values())
    g = _read_glb(tmp_path / e["file"])
    nodes = g["nodes"]
    lod0 = next(nodes[i] for i in nodes[0]["children"] if nodes[i]["name"] == "lod0")
    assert lod0["extras"] == {"triangles": e["tris"][0], "sourceLod": 0, "simplified": False}
    names = [nodes[i]["name"] for i in lod0["children"]]
    # Unnumbered parts first, then the hull's further pieces in turn.
    assert names[:4] == ["hull", "turret", "rotor", "hull.2"] and all(n.startswith("hull.") for n in names[3:])
    for i in lod0["children"]:
        acc = g["accessors"][g["meshes"][nodes[i]["mesh"]]["primitives"][0]["attributes"]["POSITION"]]
        assert acc["count"] <= VERT_CAP
    ex = {nodes[i]["name"]: nodes[i].get("extras") for i in lod0["children"]}
    assert ex["turret"] == {"joint": "yaw", "pivot": [5.0, 0.0, 0.0]}
    assert ex["rotor"]["spin"] == "rotor" and ex["rotor"]["axis"] == [0.0, 1.0, 0.0] and ex["rotor"]["diameter"] > 0
    assert ex["hull.2"] is None


# ---- Battlefield 4/1: the vehicle tree ----


class _Part:
    def __init__(self, instances):
        self.instances = instances

    def resolve(self, value):
        return self.instances[value.index] if isinstance(value, Ref) else value

    def of_type(self, *names):
        return [i for i in self.instances if i.type in names]


class _Vehicles:
    """Two levels of a composite body (part 0 placed by a chassis, part 7 by nothing) and a skinned track loop."""

    def __init__(self):
        box = np.array([[x, y, z] for x in (-1, 1) for y in (0, 1) for z in (-2, 2)], float)
        quads = [[i for i in range(8) if (box[i, ax] > 0.5 * (box[:, ax].max() + box[:, ax].min())) == hi]
                 for ax in range(3) for hi in (False, True)]
        self.faces = np.array([t for q in quads for t in ([q[0], q[1], q[3]], [q[0], q[3], q[2]])])
        self.box = box

    def name_of(self, guid):
        return {b"body": "veh/body_mesh", b"trk": "veh/track_mesh"}[guid]

    def mesh_levels(self, name):
        return 2

    def mesh_geometry(self, name, lod_index=0):
        v, f = self.box, self.faces
        if name == "veh/body_mesh":
            # The body (part 0) and a loose piece in its own frame that no component places (part 7).
            pos = np.concatenate([v, v * 0.1])
            faces = np.concatenate([f, f + 8]) if lod_index == 0 else np.concatenate([f[:6], f[:6] + 8])
            pidx = np.array([0] * 8 + [7] * 8)
            return [(pos, faces, pidx, "M_Body")]
        return [(v * [0.2, 0.5, 1.0], f, np.zeros(8, np.int64), "M_Track")]


def test_tracks_are_posed_in_their_frame_and_unplaced_parts_left_out():
    t_track = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1.5, 0, 0, 1]  # a track 1.5 m to the side (game x)
    inst = [
        Instance("VehicleEntityData", None, {"Mesh": Import(b"body", b""), "Components": [Ref(1), Ref(3)]}),
        Instance("ChassisComponentData", None, {"HealthStates": [Ref(2)], "Components": []}),
        Instance("HealthStateData", None, {"PartIndex": 0, "Health": 100.0}),
        Instance("TrackComponentData", None, {"Mesh": Import(b"trk", b""), "Skeleton": Import(b"trk", b""),
                                              "Transform": t_track}),
    ]
    part = _Part(inst)
    vs = _Vehicles()
    vs.partition = lambda name: part
    levels, pivots, notes = lg.build_vehicle(vs, "veh/blueprint", "ground")
    assert [k for k, _p in levels] == [0, 1]
    full = levels[0][1]
    assert set(full) == {"hull", "gear"}
    # The loose piece (part 7) is gone: the hull is the body's 12 triangles.
    assert len(full["hull"][1]) == 12 and len(levels[1][1]["hull"][1]) == 6
    # The track loop is posed at its component: game x +1.5 is the figure's z -1.5 (x left -> z right).
    gv = full["gear"][0]
    assert np.allclose(gv[:, 2].mean(), -1.5)
