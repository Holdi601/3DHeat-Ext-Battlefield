"""The look at a written level's ground: what is a fault, what is none, and what the log says."""

import numpy as np
import pytest

from heat3d_ext_battlefield import groundcheck
from heat3d_gamefiles.glb import Part, write_glb

pytest.importorskip("PIL")


def _picture(*patches, size=64):
    """A made-up ground picture: strips of colours, each with its share, a little uneven as a real one is."""
    rows = []
    for colour, share in patches:
        rows.append(np.full((round(size * share), size, 3), colour, float))
    noise = np.random.default_rng(2).normal(0, 1, (sum(map(len, rows)), size, 1)) * 12
    return np.clip(np.concatenate(rows) + noise, 0, 255).astype(np.uint8)


def _level(path, texture=None, colour=None, uneven=None):
    """A square kilometre of ground under a high red tower, which is not ground."""
    points = np.array([[0, 0, 0], [1000, 0, 0], [1000, 0, 1000], [0, 0, 1000],
                       [0, 9, 0], [900, 9, 0], [900, 9, 900]], np.float32)
    uvs = np.array([[0, 0], [1, 0], [1, 1], [0, 1], [0, 0], [0, 0], [0, 0]], np.float32)
    parts = [Part("ground:terrain", np.array([[0, 2, 1], [0, 3, 2]]), colour, texture),
             Part("structure:tower", np.array([[4, 6, 5]]), (1.0, 0.0, 0.0))]
    return write_glb(path, points, parts=parts, uvs=uvs, colours=uneven)


GOOD = {
    "meadow": _picture(((96, 104, 60), 0.75), ((150, 132, 98), 0.25)),
    "snow": _picture(((236, 240, 247), 0.75), ((120, 118, 112), 0.25)),
    "desert": _picture(((205, 160, 92), 1)),
    "wood at night": _picture(((30, 34, 22), 1)),
    "sea bed": _picture(((20, 90, 110), 0.5), ((150, 140, 100), 0.5)),
    "airfield": _picture(((52, 52, 54), 0.5), ((90, 100, 60), 0.5)),
}
BAD = {
    "black": _picture(((0, 0, 0), 0.75), ((96, 104, 60), 0.25)) // 14 * 14,
    "white": np.full((64, 64, 3), 255, np.uint8),
    "mask colours": np.repeat(np.array([[[255, 0, 0]], [[255, 255, 0]], [[255, 0, 255]], [[0, 0, 255]]], np.uint8), 64, 1),
}


@pytest.mark.parametrize("name", GOOD)
def test_real_grounds_are_no_fault(tmp_path, name):
    ground = groundcheck.check(_level(tmp_path / "a.glb", GOOD[name]))
    assert ground.faults == [] and not ground.plain
    assert np.allclose(ground.average, GOOD[name].reshape(-1, 3).mean(0), atol=4)  # the tower's red is not in it


@pytest.mark.parametrize("name", BAD)
def test_a_ground_no_ground_has_is_said_aloud(tmp_path, capsys, name):
    path = _level(tmp_path / "a.glb", BAD[name])
    assert groundcheck.check(path).faults == [name]
    groundcheck.tell(path)
    said = capsys.readouterr()
    assert said.err.startswith("Warning: the ground looks wrong") and name in said.err and not said.out


def test_vertex_colours_count_and_one_plain_colour_is_said(tmp_path, capsys):
    path = _level(tmp_path / "a.glb", colour=(0.42, 0.38, 0.30))
    ground = groundcheck.check(path)
    assert ground.faults == [] and ground.plain and ground.average == pytest.approx((174, 166, 149), abs=2)
    groundcheck.tell(path)
    assert "one plain colour" in capsys.readouterr().out
    assert groundcheck.check(_level(tmp_path / "b.glb", colour=(0.0, 0.0, 0.0))).faults == ["black"]


def test_a_level_without_ground_or_a_broken_file_does_not_stop_the_extraction(tmp_path, capsys):
    path = write_glb(tmp_path / "a.glb", np.eye(3, dtype=np.float32), parts=[Part("structure:a", np.array([[0, 1, 2]]))])
    assert groundcheck.check(path) is None
    groundcheck.tell(path)
    assert capsys.readouterr() == ("", "")
    (tmp_path / "b.glb").write_bytes(b"nothing of the kind")
    groundcheck.tell(tmp_path / "b.glb")
    assert "could not be checked" in capsys.readouterr().err
