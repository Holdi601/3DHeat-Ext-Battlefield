"""Every level written gets 3DHeat-GameFiles' detail steps unless `--no-lod-steps` (lodsteps.py)."""

from __future__ import annotations

import heat3d_gamefiles.lodcells as lodcells

from heat3d_ext_battlefield import lodsteps


def test_a_written_level_gets_its_steps_and_the_switch_turns_them_off(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(lodcells, "add_lod_steps", lambda path, **kw: calls.append(path) or {"skipped": None})
    glb = tmp_path / "level.glb"
    glb.write_bytes(b"glTF")
    other = tmp_path / "level.json"
    other.write_text("{}")
    lodsteps.add(glb)
    lodsteps.add(other)
    lodsteps.add(tmp_path / "missing.glb")
    assert calls == [glb]
    monkeypatch.setattr(lodsteps, "ENABLED", False)
    lodsteps.add(glb)
    assert calls == [glb]


def test_the_level_command_has_the_switch(monkeypatch):
    from heat3d_ext_battlefield import cli

    monkeypatch.setattr(lodsteps, "ENABLED", True)
    monkeypatch.setattr(cli, "_run", lambda verb, args: 0)
    assert cli.main(["level", "mp_test", "--no-lod-steps"]) == 0
    assert lodsteps.ENABLED is False
