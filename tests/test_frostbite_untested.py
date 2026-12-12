"""
The readers for the Battlefield games no one has tried this package on -
Hardline and 2042 - and Battlefield 3's tables, on files built to the public
format notes their modules describe. No game file is used. Battlefield 3's
own forms: `test_bf3.py`; Bad Company 2: `test_bc2.py`.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from heat3d_ext_battlefield import cli, games
from heat3d_ext_battlefield.frostbite import (
    MAGIC_OBFUSCATED,
    MAGIC_SIGNED,
    SIGNED_HEADER,
    UnsupportedFrostbite,
    clear_body,
    obfuscate,
    parse_toc,
)
from heat3d_ext_battlefield.legacy import LegacyInstall, open_install, read_cat, read_toc
from heat3d_ext_battlefield.legacymesh import LAYOUTS
from heat3d_ext_battlefield.legacytexture import FORMATS, TEXTURE_RES

KEY = bytes((i * 37 + 11) & 0xFF for i in range(260))


# --- DbObject trees ------------------------------------------------------------


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _field(name, value) -> bytes:
    if isinstance(value, dict):
        type_id, body = 0x02, b"".join(_field(k, v) for k, v in value.items()) + b"\x00"
        raw = _varint(len(body)) + body
    elif isinstance(value, list):
        type_id, body = 0x01, b"".join(_field(None, v) for v in value) + b"\x00"
        raw = _varint(len(body)) + body
    elif isinstance(value, bool):
        type_id, raw = 0x06, bytes([value])
    elif isinstance(value, str):
        text = value.encode() + b"\x00"
        type_id, raw = 0x07, _varint(len(text)) + text
    elif isinstance(value, bytes):
        type_id, raw = (0x10, value) if len(value) == 20 else (0x13, _varint(len(value)) + value)
    else:
        type_id, raw = 0x08, struct.pack("<i", value)
    if name is None:
        return bytes([type_id | 0x80]) + raw
    return bytes([type_id]) + name.encode() + b"\x00" + raw


def tree(value: dict) -> bytes:
    return _field(None, value)


# --- the obfuscated form ---------------------------------------------------------


def test_obfuscated_toc_round_trip(tmp_path):
    body = tree({"superBundles": [{"name": "Win32/Levels/MP_001/MP_001"}], "cas": True})
    data = obfuscate(body, KEY)
    assert data[:4] == b"\x00\xd1\xce\x00" and len(data) == SIGNED_HEADER + len(body)
    assert data[SIGNED_HEADER:] != body
    assert clear_body(data) == body
    path = tmp_path / "layout.toc"
    path.write_bytes(data)
    info, parsed = parse_toc(path)
    assert info.kind == "obfuscated" and parsed["superBundles"][0]["name"] == "Win32/Levels/MP_001/MP_001"
    assert read_toc(path)["cas"] is True


def test_key_uses_257_bytes_and_the_constant():
    data = obfuscate(b"\x00" * 600, KEY)
    body = data[SIGNED_HEADER:]
    expected = bytes(KEY[i % 257] ^ 0x7B for i in range(600))
    assert body == expected


def test_signed_magic_xored_only_when_the_clear_reading_fails():
    body = tree({"bundles": []})
    # Battlefield 1 and 6: signed, in the clear, whatever the key area holds.
    clear = struct.pack("<I", MAGIC_SIGNED).ljust(296, b"\x00") + KEY + body
    assert clear_body(clear) == body
    # Battlefield 3 under the same magic: XORed.
    assert clear_body(obfuscate(body, KEY, MAGIC_SIGNED)) == body
    # A key of 0x7B bytes XORs to nothing.
    assert clear_body(obfuscate(body, b"\x7b" * 260)) == body


def test_obfuscated_catalogue(tmp_path):
    rows = [(bytes([i]) * 20, 10 * i, 5, 1) for i in range(1, 3)]
    body = b"Nyan" * 4 + b"".join(h + struct.pack("<III", o, s, c) for h, o, s, c in rows)
    path = tmp_path / "cas.cat"
    path.write_bytes(obfuscate(body, KEY, MAGIC_SIGNED))
    table, patches = read_cat(path)
    assert table["offset"].tolist() == [10, 20] and not patches


# --- detection -------------------------------------------------------------------


def _superbundle_install(root: Path, magic: int, exe: str | None = None) -> Path:
    """A Battlefield 3/4 style install with one level whose ebx is stored in cas_01.cas."""
    data = root / "Data"
    level = data / "Win32" / "Levels" / "MP_001"
    level.mkdir(parents=True)
    if exe:
        (root / exe).write_bytes(b"MZ")

    def table(body: bytes) -> bytes:
        if magic == MAGIC_OBFUSCATED:
            return obfuscate(body, KEY)
        return struct.pack("<I", magic).ljust(SIGNED_HEADER, b"\x00") + body

    (data / "layout.toc").write_bytes(table(tree({"superBundles": [{"name": "Win32/Levels/MP_001/MP_001"}]})))
    payload = b"partition bytes"
    stored = struct.pack(">IHH", len(payload), 0x0070, len(payload)) + payload
    sha = b"\x5a" * 20
    (data / "cas_01.cas").write_bytes(b"\x00" * 4 + stored)
    (data / "cas.cat").write_bytes(b"Nyan" * 4 + sha + struct.pack("<III", 4, len(stored), 1))
    sb = tree({"ebx": [{"name": "Levels/MP_001/MP_001", "sha1": sha, "size": len(stored),
                        "originalSize": len(payload)}], "res": [], "chunks": []})
    (level / "MP_001.sb").write_bytes(sb)
    (level / "MP_001.toc").write_bytes(table(tree({"bundles": [{"id": "Levels/MP_001/MP_001", "offset": 0,
                                                                "size": len(sb)}], "cas": True})))
    return root


def test_battlefield_3_reads_through_its_obfuscated_tables(tmp_path):
    root = _superbundle_install(tmp_path / "game", MAGIC_OBFUSCATED)
    install = open_install(root)
    assert isinstance(install, LegacyInstall) and install.generation == "bf3"
    assert (install.title, install.folder, install.untested) == ("Battlefield 3", "battlefield-3", False)
    assert list(install.multiplayer_levels()) == ["mp_001"]
    level = install.open_level("mp_001")
    entry = level.ebx["levels/mp_001/mp_001"]
    assert install.payload(entry) == b"partition bytes"
    install.store.close()


def test_battlefield_4_by_its_empty_key(tmp_path):
    root = _superbundle_install(tmp_path / "game", 0x03CED100)
    install = open_install(root)
    assert install.generation == "bf4" and not install.untested and install.folder == "battlefield-4"
    install.store.close()


@pytest.mark.parametrize("exe, key", [("bf3.exe", "bf3"), ("bfh.exe", "bfh"), ("bf4.exe", "bf4")])
def test_superbundle_games_by_executable(tmp_path, exe, key):
    root = _superbundle_install(tmp_path / "game", 0x03CED100, exe)
    assert open_install(root).generation == key


def test_hardline_by_folder_name(tmp_path):
    root = _superbundle_install(tmp_path / "Battlefield Hardline", 0x03CED100)
    install = open_install(root)
    assert install.generation == "bfh"
    assert games.describe_install(root) == ("Battlefield Hardline", "battlefield-hardline", True)
    install.store.close()


def test_untested_generations_take_battlefield_4s_tables():
    assert LAYOUTS["bfh"] is LAYOUTS["bf4"]
    assert FORMATS["bfh"] is FORMATS["bf4"] and TEXTURE_RES["bfh"] == TEXTURE_RES["bf4"]
    # Battlefield 3's were read from its files.
    assert LAYOUTS["bf3"] is not LAYOUTS["bf4"] and FORMATS["bf3"] is not FORMATS["bf4"]


def _binary_install(root: Path, exe: str | None = None) -> Path:
    (root / "Data").mkdir(parents=True)
    signed = struct.pack("<I", MAGIC_SIGNED).ljust(SIGNED_HEADER, b"\x00")
    (root / "Data" / "layout.toc").write_bytes(signed + tree({"installManifest": {"installChunks": []}}))
    if exe:
        (root / exe).write_bytes(b"MZ")
    return root


def test_battlefield_2042_by_name_and_executable(tmp_path):
    named = _binary_install(tmp_path / "Battlefield 2042")
    by_exe = _binary_install(tmp_path / "other", "BF2042.exe")
    for root in (named, by_exe):
        assert games.describe_install(root) == ("Battlefield 2042", "battlefield-2042", True)
        with pytest.raises(UnsupportedFrostbite, match="frostbitebundle"):
            open_install(root)
    assert games.describe_install(_binary_install(tmp_path / "Battlefield 6")) == (
        "Battlefield 6", "battlefield-6", False)


def test_2042_levels_say_untested(tmp_path, capsys):
    root = _binary_install(tmp_path / "Battlefield 2042")
    assert cli.main(["levels", "--install", str(root)]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == f"Battlefield 2042 ({games.UNTESTED_LABEL})"
    assert "0 levels in" in out


def test_battlefield_1_and_v_layouts(tmp_path):
    bf1 = _binary_install(tmp_path / "one")
    (bf1 / "Patch").mkdir()
    (bf1 / "Data" / "Win32" / "installation").mkdir(parents=True)
    (bf1 / "Data" / "Win32" / "x.toc").write_bytes(b"")
    assert games.describe_install(bf1) == ("Battlefield 1", "battlefield-1", False)
    bfv = tmp_path / "five"
    (bfv / "Data" / "Win32" / "installation").mkdir(parents=True)
    signed = struct.pack("<I", MAGIC_SIGNED).ljust(SIGNED_HEADER, b"\x00")
    (bfv / "Data" / "layout.toc").write_bytes(signed + tree({"manifest": {"file": 0, "offset": 0, "size": 12}}))
    assert games.describe_install(bfv) == ("Battlefield V", "battlefield-v", False)


def test_unknown_folder_is_none(tmp_path):
    assert games.describe_install(tmp_path) is None
    assert games.describe_install(tmp_path / "absent") is None


def test_a_registered_recogniser_comes_first(tmp_path, monkeypatch):
    monkeypatch.setattr(games, "RECOGNISERS", list(games.RECOGNISERS))
    monkeypatch.setattr(games, "GAMES", dict(games.GAMES))
    extra = games.Game("bf1942", "Battlefield 1942", "battlefield-1942", False, "refractor")
    games.register(lambda folder: "bf1942" if (folder / "Mods").is_dir() else None, extra)
    (tmp_path / "Mods").mkdir()
    assert games.describe_install(tmp_path) == ("Battlefield 1942", "battlefield-1942", False)
