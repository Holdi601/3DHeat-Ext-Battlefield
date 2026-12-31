"""The manager calls older outputs outdated (maps and the vehicle pack alone) and takes map ids in any case."""

from __future__ import annotations

import struct
from pathlib import Path

from heat3d_ext_battlefield.app import entry
from heat3d_ext_battlefield.app.manifest import Manifest, game_status
from heat3d_ext_battlefield.app.spec import GameSpec, MapSource, Spec
from heat3d_ext_battlefield.modelpack import UNIT_VERSION
from heat3d_ext_battlefield.standalone_spec import (
    BC2_OUTPUT_VERSION,
    BF6_LEVELS_OUTPUT_VERSION,
    BFV_LEVELS_OUTPUT_VERSION,
    LEVELS_OUTPUT_VERSION,
    MODELS_OUTPUT_FORMAT,
    MODELS_OUTPUT_VERSION,
    SPEC,
)


def glb_bytes(payload: bytes = b"") -> bytes:
    """A whole glTF 2.0 binary carrying `payload` (the app refuses an empty or broken .glb)."""
    js = b'{"asset":{"version":"2.0"}}' + b" " * 1
    b = payload + b"\0" * (-len(payload) % 4)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(b), 0x004E4942) + b
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def test_models_output_version_follows_the_unit_format():
    # A new unit file version must raise MODELS_OUTPUT_VERSION (to the version that brings it) and its format.
    assert MODELS_OUTPUT_FORMAT == UNIT_VERSION
    for g in SPEC.games:
        if g.contents is not None:
            assert g.content_output_versions["models"] == MODELS_OUTPUT_VERSION


def test_frostbite_levels_from_before_the_scenery_fixes_are_outdated():
    # 0.13.0 redid the Frostbite levels (cards, far scenery, backdrop terrain, Battlefield 4's ground): one extracted
    # by 0.12.0 or before must count as outdated.
    by_key = {g.key: g for g in SPEC.games}
    for key in ("bf4", "bf1"):
        assert by_key[key].output_version == LEVELS_OUTPUT_VERSION
    assert by_key["bfv"].output_version == BFV_LEVELS_OUTPUT_VERSION
    assert by_key["bf6"].output_version == BF6_LEVELS_OUTPUT_VERSION
    assert tuple(int(v) for v in LEVELS_OUTPUT_VERSION.split(".")) >= (0, 13, 0)
    assert tuple(int(v) for v in LEVELS_OUTPUT_VERSION.split(".")) <= tuple(int(v) for v in SPEC.version.split("."))


def test_battlefield_6_levels_from_before_the_palette_buildings_are_outdated():
    # 0.13.2 drew Battlefield 6's palette buildings through their facade and roof arrays and moved block tints into
    # the vertices: a level extracted by 0.13.1 or before must be outdated; the other games' levels are unchanged.
    by_key = {g.key: g for g in SPEC.games}
    assert tuple(int(v) for v in by_key["bf6"].output_version.split(".")) >= (0, 13, 2)
    assert tuple(int(v) for v in BF6_LEVELS_OUTPUT_VERSION.split(".")) <= tuple(int(v) for v in SPEC.version.split("."))
    assert by_key["bf4"].output_version == LEVELS_OUTPUT_VERSION


def test_levels_from_before_the_shader_drawn_buildings_are_outdated():
    # 0.13.4 coloured Battlefield 6's palette buildings by their shader and drew Battlefield V's house shells from
    # their texture arrays: those two games' levels from 0.13.3 or before are outdated.
    by_key = {g.key: g for g in SPEC.games}
    version = tuple(int(v) for v in SPEC.version.split("."))
    for key, value in (("bf6", BF6_LEVELS_OUTPUT_VERSION), ("bfv", BFV_LEVELS_OUTPUT_VERSION)):
        assert by_key[key].output_version == value
        assert (0, 13, 4) <= tuple(int(v) for v in value.split(".")) <= version


def test_older_games_levels_from_before_their_own_levels_of_detail_are_outdated():
    # 0.17.0 wrote the meshes of every game but Battlefield 6 (0.15.0) in the game's own levels of detail.
    for g in SPEC.games:
        least = (0, 15, 0) if g.key == "bf6" else (0, 16, 0)
        assert least <= tuple(int(v) for v in g.output_version.split(".")) <= tuple(int(v) for v in SPEC.version.split("."))


def test_bc2_levels_from_before_the_textured_ground_are_outdated():
    # 0.13.1 drew Bad Company 2's ground through a texture: a level extracted by 0.13.0 or before must be outdated.
    bc2 = {g.key: g for g in SPEC.games}["bc2"]
    assert bc2.output_version == BC2_OUTPUT_VERSION
    assert tuple(int(v) for v in BC2_OUTPUT_VERSION.split(".")) >= (0, 13, 1)
    assert tuple(int(v) for v in BC2_OUTPUT_VERSION.split(".")) <= tuple(int(v) for v in SPEC.version.split("."))


def _install(tmp_path: Path):
    game = tmp_path / "game"
    (game / "mp").mkdir(parents=True)
    src = game / "mp" / "alps.toc"
    src.write_bytes(b"synthetic level")
    tab = game / "vehicles.toc"
    tab.write_bytes(b"synthetic table")
    levels = tmp_path / "levels"
    out = levels / "bf1"
    out.mkdir(parents=True)
    (out / "mp_alps.glb").write_bytes(glb_bytes(b"x"))
    (out / "catalog.json").write_bytes(b"x")

    g = GameSpec(
        "bf1", "Battlefield 1", lambda given: game, subdir="bf1",
        maps=lambda root: [MapSource("mp_alps", "Alps", [src])],
        extract=lambda *a: [], existing_outputs=lambda o, m: [o / f"{m.id}.glb"], output_version="0.9.0",
        contents=lambda root: [MapSource("models", "Vehicle models", [tab], kind="models"),
                               MapSource("catalog", "Catalogue", [tab], kind="catalog")],
        extract_content=lambda *a: [], content_output_versions={"models": "0.10.0"},
    )
    return g, game, levels, out, src, tab


def _record(man, game, m, outs, version, levels):
    man.record(game, m, outs, version, "1", levels)
    man.entries[next(k for k in man.entries if k.lower().endswith(m.id.lower()))]["extracted_at"] = "2001-01-01T00:00:00Z"


def test_content_and_map_versions(tmp_path):
    g, game, levels, out, src, tab = _install(tmp_path)
    man = Manifest(out, "heat3d-battlefield")
    # the map recorded under another case (`MP_Alps`), by 0.9.0: current, not missing
    _record(man, game, MapSource("MP_Alps", "Alps", [src]), [out / "mp_alps.glb"], "0.9.0", levels)
    _record(man, game, MapSource("models", "m", [tab], kind="models"), [out / "catalog.json"], "0.9.0", levels)
    _record(man, game, MapSource("catalog", "c", [tab], kind="catalog"), [out / "catalog.json"], "0.9.0", levels)
    man.save()
    st = game_status(g, game, levels, "heat3d-battlefield")
    assert [(m.id, m.state) for m in st["_states"]] == [("mp_alps", "current")]
    assert {c.id: c.state for c in st["_content_states"]} == {"models": "outdated", "catalog": "current"}

    # a map extracted by an older version than the game's output version is outdated
    man = Manifest(out, "heat3d-battlefield")
    _record(man, game, MapSource("mp_alps", "Alps", [src]), [out / "mp_alps.glb"], "0.8.0", levels)
    man.save()
    assert list(Manifest(out, "heat3d-battlefield").entries).count("MP_Alps") == 0  # one record per map
    st = game_status(g, game, levels, "heat3d-battlefield")
    assert [(m.id, m.state) for m in st["_states"]] == [("mp_alps", "outdated")]


def test_extract_takes_map_ids_in_any_case(tmp_path):
    g, game, levels, out, src, tab = _install(tmp_path)
    spec = Spec("heat3d-battlefield", "BF", "x/y", "0.10.0", tools={}, default_tool="", games=[g], module="x")
    jobs = entry._jobs(spec, levels, {"bf1": game}, game_key=None, ids=["MP_Alps", "CONTENT:Models"], states=set(),
                       content=False, say=lambda *_: None)
    assert sorted(j[2].id for j in jobs) == ["models", "mp_alps"]
