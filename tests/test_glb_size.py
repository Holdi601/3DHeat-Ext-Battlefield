"""A level is fitted to what a .glb can hold (4 GiB): synthetic meshes and parts only."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from heat3d_ext_battlefield import frostbitelevel as fl
from heat3d_ext_battlefield.frostbite import UnsupportedFrostbite


def _lod(vertices: int, triangles: int):
    section = SimpleNamespace(vertex_count=vertices, triangles=triangles)
    return SimpleNamespace(sections=[section], drawn={0}, triangles=triangles)


def _level(copies: int):
    # Two meshes with three levels of detail each; `copies` of each placed.
    sets = {m: (None, [_lod(1000, 2000), _lod(100, 200), _lod(10, 20)]) for m in ("a", "b")}
    costs = {m: (copies, [2000, 200, 20]) for m in sets}
    return sets, costs


def test_levels_that_fit_the_bytes_are_kept():
    sets, costs = _level(10)
    model = SimpleNamespace(budget=10**9, byte_fit=None)
    chosen = fl.fit_bytes(sets, costs, {"a": 0, "b": 0}, set(), model, fl.GLB_RESERVE + 10**9)
    assert chosen == {"a": 0, "b": 0} and model.byte_fit is None and model.budget == 10**9


def test_a_level_too_large_for_a_glb_steps_its_costliest_meshes_down():
    sets, costs = _level(1000)
    full = 1000 * 2 * (fl.VERTEX_BYTES * 1000 + fl.TRIANGLE_BYTES * 2000)
    model = SimpleNamespace(budget=10**9, byte_fit=None)
    chosen = fl.fit_bytes(sets, costs, {"a": 0, "b": 0}, set(), model, fl.GLB_RESERVE + full * 6 // 10)
    assert sorted(chosen.values()) == [0, 1]
    before, after, coarser = model.byte_fit
    assert before == full and after <= full * 6 // 10 and coarser == 1
    # The triangle budget follows, so the summary and `_fit` agree with what is drawn.
    assert model.budget == 1000 * (2000 + 200)


def test_a_level_too_large_even_at_its_coarsest_lowers_the_triangle_budget():
    sets, costs = _level(1000)
    model = SimpleNamespace(budget=10**9, byte_fit=None)
    coarsest = 1000 * 2 * (fl.VERTEX_BYTES * 10 + fl.TRIANGLE_BYTES * 20)
    chosen = fl.fit_bytes(sets, costs, {"a": 0, "b": 0}, set(), model, fl.GLB_RESERVE + coarsest // 4)
    assert chosen == {"a": 2, "b": 2}
    assert model.budget == 1000 * 2 * 20 // 4


def test_pinned_terrain_keeps_its_finest_level():
    sets, costs = _level(1000)
    model = SimpleNamespace(budget=10**9, byte_fit=None)
    chosen = fl.fit_bytes(sets, costs, {"a": 0, "b": 0}, {"a"}, model, fl.GLB_RESERVE + 1)
    assert chosen["a"] == 0 and chosen["b"] == 2


def test_a_level_over_4_gib_is_refused_before_writing(tmp_path, monkeypatch):
    model = fl.LevelModel()
    piece = fl.Piece()
    piece.add(np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32), np.array([[0, 1, 2]]))
    model.parts["structure:buildings"] = piece
    monkeypatch.setattr(fl, "GLB_LIMIT", fl.GLB_MARGIN + 100)
    with pytest.raises(UnsupportedFrostbite, match="4 GiB"):
        fl.write_level(model, tmp_path / "big.glb")
    assert not (tmp_path / "big.glb").exists()
