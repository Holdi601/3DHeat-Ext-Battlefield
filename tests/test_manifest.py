"""
The Battlefield V install reader (`manifest`): the bundle manifest, binary
bundles, chunk GUIDs and the level list, on a tiny install built here to the
layouts the module's docstring describes. No game file is used.
"""

import struct

import pytest

from heat3d_ext_battlefield.frostbite import MAGIC_SIGNED, SIGNED_HEADER, UnsupportedFrostbite
from heat3d_ext_battlefield.legacy import open_install
from heat3d_ext_battlefield.legacyebx import name_hash
from heat3d_ext_battlefield.legacytexture import read_header
from heat3d_ext_battlefield.manifest import ManifestInstall, guid_le, parse_bundle, parse_manifest

from .test_frostbite_untested import tree

GUID_LE = bytes(range(16))
#: The same GUID as a bundle's chunk list stores it: the first three fields big-endian.
GUID_BE = bytes([3, 2, 1, 0, 5, 4, 7, 6]) + bytes(range(8, 16))


def manifest_bytes(files, bundles, chunks) -> bytes:
    out = struct.pack("<3I", len(files), len(bundles), len(chunks))
    out += b"".join(struct.pack("<4I", *f, 0) for f in files)
    out += b"".join(struct.pack("<5I", h, first, count, 0, 0) for h, first, count in bundles)
    out += b"".join(guid + struct.pack("<I", index) for guid, index in chunks)
    return out


def bundle_bytes(ebx: list[str], res: list[tuple[str, int]], chunks: list[tuple[bytes, int, int]]) -> bytes:
    """A binary bundle (big-endian): ebx and res names, res types, and chunks (big-endian GUID, offset, size)."""
    total = len(ebx) + len(res) + len(chunks)
    hashes = b"".join(bytes([i + 1]) * 20 for i in range(total))
    names = b""
    offsets = []
    for name in ebx + [r[0] for r in res]:
        offsets.append(len(names))
        names += name.encode() + b"\x00"
    entries = b"".join(struct.pack(">II", o, 100 + i) for i, o in enumerate(offsets))
    types = b"".join(struct.pack(">I", t) for _, t in res)
    metas = bytes(16 * len(res)) + bytes(8 * len(res))
    chunk_rows = b"".join(g + struct.pack(">II", off, size) for g, off, size in chunks)
    body_before_names = 32 + len(hashes) + len(entries) + len(types) + len(metas) + len(chunk_rows)
    head = struct.pack(">7I", total, len(ebx), len(res), len(chunks), body_before_names, 0, 0)
    body = struct.pack(">I", 0x9D798ED5) + head
    body += hashes + entries + types + metas + chunk_rows + names
    return struct.pack(">I", len(body)) + body


def stored(data: bytes) -> bytes:
    return struct.pack(">IHH", len(data), 0x0070, len(data)) + data


def test_guid_le_turns_the_first_three_fields():
    assert guid_le(GUID_BE) == GUID_LE and guid_le(guid_le(GUID_LE)) == GUID_LE


def test_manifest_counts_must_fill_it():
    raw = manifest_bytes([(1 << 12, 16, 32)], [(7, 0, 1)], [(GUID_LE, 0)])
    files, bundles, chunks = parse_manifest(raw)
    assert files.tolist() == [[4096, 16, 32, 0]] and bundles == {7: (0, 1)} and chunks == {GUID_LE: 0}
    with pytest.raises(UnsupportedFrostbite, match="counts need"):
        parse_manifest(raw + b"\0")
    with pytest.raises(UnsupportedFrostbite, match="past its file list"):
        parse_manifest(manifest_bytes([], [(7, 0, 1)], []))


def test_bundle_entries_and_chunks():
    sb = bundle_bytes(["Levels/MP_Test/Logic"], [("Levels/MP_Test/Terrain", 0x6BDE20BA)], [(GUID_BE, 0, 64)])
    ebx, res, chunk = parse_bundle(sb, "b")
    assert (ebx.name, ebx.res_type, ebx.sha1) == ("levels/mp_test/logic", -1, b"\x01" * 20)
    assert (res.name, res.res_type, res.original) == ("levels/mp_test/terrain", 0x6BDE20BA, 101)
    assert chunk.name == "chunk:" + GUID_LE.hex() and chunk.logical_size == 64 and chunk.sha1 == b"\x03" * 20
    with pytest.raises(UnsupportedFrostbite, match="header says"):
        parse_bundle(struct.pack(">I", 999) + sb[4:], "b")


def make_install(root):
    """`Data/layout.toc`, one package with one cas file: the manifest, two level bundles, a chunk."""
    data = root / "Data"
    (data / "Win32" / "installation").mkdir(parents=True)
    (data / "Win32" / "pkg").mkdir()
    level = "win32/levels/mp_test/mp_test"
    weekly = "win32/levels/weeklyexperiences/mp_test_w/mp_test_w"
    sp = "win32/levels/sp/sp_story/sp_story"
    blobs = [bundle_bytes(["other/thing"], [], [(GUID_BE, 0, 5)]), bundle_bytes([], [], []), bundle_bytes([], [], []),
             stored(b"hello")]
    cas = bytearray()
    files = []
    for blob in blobs:
        files.append((0 << 12 | 0, len(cas), len(blob)))
        cas += blob
    bundles = [(name_hash(n.encode()), i, 1) for i, n in enumerate([level, weekly, sp])]
    raw = manifest_bytes(files, bundles, [(GUID_LE, 3)])
    at = len(cas)
    cas += raw
    (data / "Win32" / "pkg" / "cas_01.cas").write_bytes(bytes(cas))
    toc = tree({"manifest": {"file": 0, "offset": at, "size": len(raw)},
                "installManifest": {"installChunks": [{"name": "pkg"}]},
                "superBundles": [{"name": level}, {"name": weekly}, {"name": sp}, {"name": "win32/levels/gone/gone"}]})
    (data / "layout.toc").write_bytes(struct.pack("<I", MAGIC_SIGNED).ljust(SIGNED_HEADER, b"\x00") + toc)
    return root


def test_install_levels_and_chunks(tmp_path):
    root = make_install(tmp_path)
    assert ManifestInstall.is_manifest_install(root)
    game = open_install(root)
    assert isinstance(game, ManifestInstall) and game.generation == "bfv"
    assert sorted(game.level_tocs()) == ["mp_test", "mp_test_w", "sp_story"]
    assert list(game.multiplayer_levels()) == ["mp_test"]
    level = game.open_level("MP_Test")
    assert level.bundles == ["win32/levels/mp_test/mp_test"] and GUID_LE in level.chunks
    assert "other/thing" in level.ebx
    assert GUID_LE in game._terrain_chunk_table and game._terrain_chunk_table.get(GUID_LE) == b"hello"
    assert game._terrain_chunk_table.get(bytes(16)) is None
    with pytest.raises(UnsupportedFrostbite, match="no level"):
        game.open_level("absent")
    with pytest.raises(UnsupportedFrostbite, match="package 3"):
        game.cas_file(3 << 12)
    (root / "Patch").mkdir()
    assert not ManifestInstall.is_manifest_install(root)


def test_bfv_texture_header_is_four_bytes_later():
    res = bytearray(136)
    struct.pack_into("<II", res, 8, 0, 0)
    struct.pack_into("<HH", res, 22, 512, 256)
    res[30] = 3
    res[32:48] = GUID_LE
    struct.pack_into("<3I", res, 48, 1000, 250, 60)
    info = read_header(bytes(res), "bfv")
    assert (info.width, info.height, info.mips) == (512, 256, 3)
    assert info.chunk == GUID_LE and info.sizes == (1000, 250, 60)
    assert read_header(bytes(res), "bf1").width != 512
