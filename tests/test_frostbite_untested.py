"""
The readers for the Battlefield games no one has tried this package on -
Battlefield 3, Hardline, 2042 and Bad Company 2 - on files built to the
public format notes their modules describe. No game file is used.
"""

from __future__ import annotations

import gzip
import struct
import zlib
from pathlib import Path

import numpy as np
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
from heat3d_ext_battlefield.frostbite15 import (
    Bc2Install,
    FbrbArchive,
    build_bc2_level,
    extract_fbrb,
    heightfield_mesh,
    list_fbrb,
    read_dbx,
    read_heightfield,
    read_meshdata,
    split_ref,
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
    assert (install.title, install.folder, install.untested) == ("Battlefield 3", "battlefield-3", True)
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
    for key in ("bf3", "bfh"):
        assert LAYOUTS[key] is LAYOUTS["bf4"]
        assert FORMATS[key] is FORMATS["bf4"] and TEXTURE_RES[key] == TEXTURE_RES["bf4"]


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


# --- FbRB archives -----------------------------------------------------------------


def fbrb(files: list[tuple[str, str, bytes]], compressed: bool = True, deleted: tuple[str, ...] = ()) -> bytes:
    """An FbRB archive of (path, type, bytes), the inverse of what `FbrbArchive` reads."""
    strings = bytearray()
    where = {}
    for text in [p for p, _t, _d in files] + [t for _p, t, _d in files]:
        if text not in where:
            where[text] = len(strings)
            strings += text.encode() + b"\x00"
    payload = bytearray()
    records = b""
    for path, kind, data in files:
        flags = 0 if path in deleted else 0x10000
        records += struct.pack(">6I", where[path], flags, len(payload), len(data), len(data), where[kind])
        payload += data
    meta = struct.pack(">II", 2, len(strings)) + bytes(strings) + struct.pack(">I", len(files)) + records
    meta += bytes([1 if compressed else 0]) + struct.pack(">I", len(payload))
    packed = gzip.compress(meta)
    body = gzip.compress(bytes(payload)) if compressed else bytes(payload)
    return b"FbRB" + struct.pack(">I", len(packed)) + packed + body


@pytest.mark.parametrize("compressed", [True, False])
def test_fbrb_round_trip(tmp_path, compressed):
    files = [("Levels/MP_001", "dbx", b"A" * 100), ("Objects/x_lod0_data.res", "MeshData", bytes(range(256)) * 9),
             ("gone", "dbx", b"zz")]
    path = tmp_path / "level-00.fbrb"
    path.write_bytes(fbrb(files, compressed, deleted=("gone",)))
    archive = FbrbArchive(path)
    assert archive.compressed is compressed and archive.version == 2
    assert list_fbrb(path) == [("Levels/MP_001", "dbx", 100), ("Objects/x_lod0_data.res", "MeshData", 2304)]
    live = archive.files()
    assert archive.read_many(live[::-1]) == [files[1][2], files[0][2]]
    out = tmp_path / "out"
    assert extract_fbrb(path, out) == 2
    assert (out / "levels" / "mp_001.dbx").read_bytes() == b"A" * 100
    assert (out / "objects" / "x_lod0_data.res").read_bytes() == files[1][2]


def test_fbrb_entry_past_the_payload_is_refused(tmp_path):
    data = bytearray(fbrb([("a", "dbx", b"x" * 10)], compressed=False))
    packed_len = struct.unpack_from(">I", data, 4)[0]
    meta = bytearray(gzip.decompress(bytes(data[8 : 8 + packed_len])))
    struct.pack_into(">I", meta, len(meta) - 4 - 1 - 24 + 12, 50_000_000)  # the entry's size
    packed = gzip.compress(bytes(meta))
    path = tmp_path / "bad.fbrb"
    path.write_bytes(b"FbRB" + struct.pack(">I", len(packed)) + packed + bytes(data[8 + packed_len :]))
    with pytest.raises(UnsupportedFrostbite, match="past the payload"):
        FbrbArchive(path)


def test_not_an_fbrb(tmp_path):
    path = tmp_path / "x.fbrb"
    path.write_bytes(b"RIFF0000")
    with pytest.raises(UnsupportedFrostbite, match="not an FbRB"):
        FbrbArchive(path)


# --- binary DBX --------------------------------------------------------------------


def _uleb(value: int) -> bytes:
    return _varint(value)


class Dbx:
    """A binary DBX writer, the inverse of `read_dbx`."""

    def __init__(self):
        self.strings = [""]
        self.body = bytearray()

    def s(self, text: str) -> int:
        if text not in self.strings:
            self.strings.append(text)
        return self.strings.index(text)

    def _head(self, tag: str, kind: int, attrs: dict) -> None:
        self.body += _uleb(self.s(tag)) + bytes([kind << 4 | len(attrs)])
        for k, v in attrs.items():
            self.body += _uleb(self.s(k)) + _uleb(self.s(str(v)))

    def open(self, tag: str, **attrs) -> "Dbx":
        self._head(tag, 0xA, attrs)
        self.body += b"\x01"
        return self

    def close(self) -> "Dbx":
        self.body += b"\x00"
        return self

    def text(self, tag: str, value: str | None, **attrs) -> "Dbx":
        self._head(tag, 0x2, attrs)
        self.body += _uleb(self.s(value) if value else 0)
        return self

    def numbers(self, tag: str, values, width: int = 4, kind: str = ">f4", **attrs) -> "Dbx":
        self._head(tag, 0x7, attrs)
        raw = np.asarray(values).astype(kind).tobytes()
        self.body += _uleb(len(values)) + _uleb(width) + raw
        return self

    def scalar(self, tag: str, value: int, **attrs) -> "Dbx":
        self._head(tag, 0x5, attrs)
        self.body += b"\x00" + bytes([value])
        return self

    def bytes(self) -> bytes:
        table = b""
        offsets = []
        for text in self.strings:
            offsets.append(len(table))
            table += text.encode() + b"\x00"
        span = 4 * len(offsets) + len(table)
        head = b"{binary}" + struct.pack(">4I", 1, 2, span, len(offsets)) + struct.pack(f">{len(offsets)}I", *offsets)
        return head + table + bytes(self.body)


G_LEVEL = "11111111-1111-1111-1111-111111111111"
G_REF = "22222222-2222-2222-2222-222222222222"
G_BP = "33333333-3333-3333-3333-333333333333"
G_ENT = "44444444-4444-4444-4444-444444444444"
G_MESH = "55555555-5555-5555-5555-555555555555"
G_GROUP = "66666666-6666-6666-6666-666666666666"
G_PHYS = "77777777-7777-7777-7777-777777777777"
G_HAVOK = "88888888-8888-8888-8888-888888888888"


def _matrix(translation, scale: float = 1.0) -> list[float]:
    """Right, up, forward, translation; the fourth number of each a value the reader must ignore."""
    return [scale, 0, 0, 7.0, 0, scale, 0, 7.0, 0, 0, scale, 7.0, *translation, 9.0]


def level_dbx(group: bool = False) -> bytes:
    d = Dbx().open("partition", guid="aaaa", primaryInstance=G_LEVEL)
    d.open("instance", guid=G_LEVEL, type="GameSharedResources.LevelData").open("array", name="Objects")
    d.text("item", None, ref=G_REF)
    if group:
        d.text("item", None, ref=G_GROUP)
    d.close().close()
    d.open("instance", guid=G_REF, type="Entity.ReferenceObjectData")
    d.numbers("field", _matrix((100.0, 5.0, -20.0)), name="Transform")
    d.text("field", None, name="ReferencedObject", ref=f"Objects/Box/Box/{G_BP}")
    d.scalar("field", 1, name="Excluded")
    d.close()
    if group:
        d.open("instance", guid=G_GROUP, type="GameSharedResources.StaticModelGroupEntityData")
        d.text("field", None, name="PhysicsData", ref=G_PHYS)
        d.open("array", name="MemberDatas").open("complex", name="member")
        d.text("field", None, name="Mesh", ref=f"Objects/Box/Box_Mesh/{G_MESH}")
        d.open("array", name="SpawnDatas")
        for e in (3, 1):
            d.open("complex", name="spawn").numbers("field", [e], kind=">i4", name="Enumeration").close()
        d.close().close().close().close()
        d.open("instance", guid=G_PHYS, type="GameSharedResources.HavokPhysicsData")
        d.text("field", None, name="Asset", ref=f"Levels/MP_001/Havok/{G_HAVOK}")
        d.close()
    return d.close().bytes()


def blueprint_dbx() -> bytes:
    d = Dbx().open("partition", guid="bbbb", primaryInstance=G_BP)
    d.open("instance", guid=G_BP, type="Entity.ObjectBlueprint")
    d.text("field", None, name="Object", ref=G_ENT).close()
    d.open("instance", guid=G_ENT, type="GameSharedResources.StaticModelEntityData")
    d.text("field", None, name="Mesh", ref=f"Objects/Box/Box_Mesh/{G_MESH}").close()
    return d.close().bytes()


def havok_dbx() -> bytes:
    d = Dbx().open("partition", guid="cccc", primaryInstance=G_HAVOK)
    d.open("instance", guid=G_HAVOK, type="Physics.CompositeHavokAsset")
    d.numbers("field", _matrix((0.0, 0.0, 500.0)) + _matrix((0.0, 0.0, 600.0)), name="Transforms")
    d.numbers("field", [3, 1], kind=">i4", name="Enums")
    return d.close().close().bytes()


def test_dbx_reads_into_a_tree():
    part = read_dbx(level_dbx(), "levels/mp_001")
    assert part.primary is part.instances[G_LEVEL.lower()]
    items = part.primary.child("Objects").children
    assert [i.ref for i in items] == [G_REF]
    ref = part.instances[G_REF.lower()]
    assert ref.attributes["type"] == "Entity.ReferenceObjectData"
    numbers = ref.child("Transform").value
    assert len(numbers) == 16 and numbers.floats()[12:15].tolist() == [100.0, 5.0, -20.0]
    assert ref.child("ReferencedObject").value is None
    excluded = ref.child("Excluded")
    assert excluded.value == 1 and excluded.guessed and part.guessed == 1
    assert split_ref(ref.child("ReferencedObject").ref) == ("objects/box/box", G_BP.lower())
    assert split_ref(G_REF) == (None, G_REF.lower())


def test_dbx_with_an_unclosed_container_is_refused():
    data = Dbx().open("partition", guid="x").open("instance", guid="y").close().bytes()
    with pytest.raises(UnsupportedFrostbite, match="not closed"):
        read_dbx(data)
    with pytest.raises(UnsupportedFrostbite, match="binary"):
        read_dbx(b"<?xml version")


# --- MeshData and heightfields ----------------------------------------------------------


def meshdata(points: np.ndarray, faces: np.ndarray, half: bool = False, extra_subset: bool = True) -> bytes:
    stride = 8 if half else 16
    vb = bytearray()
    for p in points:
        vb += (np.asarray(p, "<f2").tobytes() + b"\x00\x00") if half else \
            (np.asarray(p, "<f4").tobytes() + b"\xff\xff\xff\xff")
    ib = np.asarray(faces, "<u2").ravel().tobytes()
    subsets = [("Box_Mat", len(faces), len(points), 0, 0, stride, 3)]
    if extra_subset:
        subsets.append(("ZOnly_Box", len(faces), len(points), 0, 0, stride, 3))
    out = struct.pack("<IHB", 0, 0, len(subsets))
    for name, prims, verts, first, voffset, s, ptype in subsets:
        out += name.encode() + b"\x00" + struct.pack("<4I4BH", prims, verts, first, voffset, s, ptype, 0, 1, 1)
        out += struct.pack("<H", 0)
    out += b"\x09" * 10  # what the notes leave undescribed
    out += struct.pack("<3I", len(vb), len(ib), 0) + bytes(vb) + ib
    return out


BOX = np.array([(0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0), (0, 0, 2), (4, 0, 2), (4, 3, 2), (0, 3, 2)], float)
BOX_FACES = np.array([(0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6), (0, 4, 5), (0, 5, 1),
                      (3, 2, 6), (3, 6, 7), (1, 5, 6), (1, 6, 2), (0, 3, 7), (0, 7, 4)])


def test_meshdata_floats_and_depth_only_subsets():
    subsets = read_meshdata(meshdata(BOX, BOX_FACES))
    assert [s.name for s in subsets] == ["Box_Mat"]
    assert np.allclose(subsets[0].positions, BOX) and subsets[0].faces.tolist() == BOX_FACES.tolist()


def test_meshdata_halves():
    subsets = read_meshdata(meshdata(BOX, BOX_FACES, half=True, extra_subset=False))
    assert np.allclose(subsets[0].positions, BOX)


def test_meshdata_without_buffers_is_refused():
    data = meshdata(BOX, BOX_FACES) + b"\x00"
    with pytest.raises(UnsupportedFrostbite, match="buffer sizes"):
        read_meshdata(data)


def heightfield(side: int, lo=(-64.0, 10.0, -64.0), hi=(64.0, 110.0, 64.0), raw=None) -> bytes:
    if raw is None:
        raw = (np.arange(side * side) % 65536).astype("<u2")
    head = struct.pack("<6f", *lo, *hi) + struct.pack("<I", side) + struct.pack("<5I", 1, 2, 3, 4, 5) + b"\x00"
    return head + np.asarray(raw, "<u2").tobytes() + b"\x01" * 9


def test_heightfield_samples_and_diagonal():
    raw = np.zeros((4, 4), "<u2")
    raw[1, 2] = 65535
    field_ = read_heightfield(heightfield(4, raw=raw.ravel()))
    assert field_.side == 4 and field_.spacing == 32.0
    assert field_.heights[1, 2] == pytest.approx(110.0) and field_.heights[0, 0] == pytest.approx(10.0)
    points, faces = heightfield_mesh(field_)
    peak = 1 * 4 + 2
    assert points[peak].tolist() == pytest.approx([-64 + 2 * 32, 110.0, -64 + 1 * 32])
    # Cells split from their low-x, low-z corner to the opposite one.
    assert [0, 4, 5] in faces.tolist() and [0, 5, 1] in faces.tolist()
    normals = np.cross(points[faces[:, 1]] - points[faces[:, 0]], points[faces[:, 2]] - points[faces[:, 0]])
    flat = np.ptp(points[faces][:, :, 1], axis=1) == 0
    assert (normals[flat][:, 1] > 0).all()


def test_heightfield_that_does_not_fit_is_refused():
    with pytest.raises(UnsupportedFrostbite, match="does not fit"):
        read_heightfield(heightfield(4)[:60])


# --- a Bad Company 2 level --------------------------------------------------------------


def bc2_install(root: Path, group: bool = False, terrain: bool = True, level: bool = True) -> Path:
    mp = root / "Levels" / "MP_001"
    mp.mkdir(parents=True)
    (root / "Levels" / "mp_common").mkdir()
    level_files = [("Objects/Box/Box_Mesh_lod0_data.res", "MeshData", meshdata(BOX, BOX_FACES))]
    if level:
        level_files.append(("Levels/MP_001.dbx", "dbx", level_dbx(group)))
        level_files.append(("Levels/MP_001/Havok.dbx", "dbx", havok_dbx()))
    (mp / "level-00.fbrb").write_bytes(fbrb(level_files))
    if terrain:
        (mp / "terrain-00.fbrb").write_bytes(fbrb([("MP_001.Heightfield-000", "TerrainHeightfield", heightfield(8))]))
    (root / "Levels" / "mp_common" / "level-00.fbrb").write_bytes(
        fbrb([("Objects/Box/Box.dbx", "dbx", blueprint_dbx())], compressed=False))
    return root


def test_bc2_install_and_levels(tmp_path):
    root = bc2_install(tmp_path / "Battlefield Bad Company 2")
    install = Bc2Install(root)
    assert (install.title, install.folder, install.untested) == (
        "Battlefield: Bad Company 2", "battlefield-bad-company-2", True)
    assert list(install.levels()) == ["mp_001"]
    assert games.describe_install(root) == ("Battlefield: Bad Company 2", "battlefield-bad-company-2", True)
    with pytest.raises(UnsupportedFrostbite, match="frostbite15"):
        open_install(root)


def test_bc2_level_places_its_mesh_on_its_terrain(tmp_path):
    model = build_bc2_level(bc2_install(tmp_path / "game"), "mp_001")
    assert model.name == "MP_001"
    assert "ground:terrain" in model.parts and len(model.parts) == 2
    assert model.report["placed copies"] == 1
    box = model.points[0]  # the meshes are added before the terrain
    assert box.min(0).tolist() == pytest.approx([100.0, 5.0, -20.0])
    assert box.max(0).tolist() == pytest.approx([104.0, 8.0, -18.0])
    heights, x0, z0, spacing = model.heightfield
    assert heights.shape == (8, 8) and (x0, z0, spacing) == (-64.0, -64.0, 16.0)


def test_bc2_model_group_pairs_spawns_with_havok_transforms(tmp_path):
    model = build_bc2_level(bc2_install(tmp_path / "game", group=True), "MP_001")
    assert model.report["placed copies"] == 3
    assert model.report["model groups"] == "1, 2 copies"
    points = np.concatenate(model.points)
    zs = sorted({round(float(z)) for z in points[:, 2] if z >= 400})
    assert zs == [500, 502, 600, 602]


def test_bc2_level_says_what_is_missing(tmp_path, capsys):
    root = bc2_install(tmp_path / "game", terrain=False, level=False)
    with pytest.raises(UnsupportedFrostbite) as caught:
        build_bc2_level(root, "MP_001")
    message = str(caught.value)
    assert "untested" in message
    assert "no levels/mp_001.dbx" in message.lower()
    assert "no TerrainHeightfield" in message
    assert "missing MP_001/terrain-00.fbrb" in message
    assert cli.main(["level", "MP_001", "--install", str(root), "-o", str(tmp_path / "x.glb")]) == 1
    captured = capsys.readouterr()
    assert captured.out.splitlines()[0] == f"Battlefield: Bad Company 2 ({games.UNTESTED_LABEL})"
    assert "missing MP_001/terrain-00.fbrb" in captured.err


def test_bc2_level_command_writes_a_glb(tmp_path, capsys):
    root = bc2_install(tmp_path / "game")
    out = tmp_path / "MP_001.glb"
    assert cli.main(["level", "MP_001", "--install", str(root), "-o", str(out)]) == 0
    assert out.is_file() and out.stat().st_size > 0
    assert "untested" in capsys.readouterr().out
    assert cli.main(["levels", "--install", str(root)]) == 0
    assert "MP_001" in capsys.readouterr().out
