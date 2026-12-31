"""
Battlefield 3's forms, on synthetic bytes built to the layouts the readers'
docstrings describe: partitions, payloads, flat bundles, meshes, collision,
terrain and textures. No game file is used.
"""

import struct
import zlib
from types import SimpleNamespace

import numpy as np
import pytest

from heat3d_ext_battlefield import legacyterrain
from heat3d_ext_battlefield.frostbite import obfuscate
from heat3d_ext_battlefield.frostbite import decompress_payload
from heat3d_ext_battlefield.frostbitemesh import decode_sections
from heat3d_ext_battlefield.legacy import LegacyEntry, LegacyInstall, read_flat_bundle
from heat3d_ext_battlefield.legacyebx import Instance, Partition, Ref, name_hash, partition_guid, read_partition
from heat3d_ext_battlefield.legacyhavok import MAGIC, compounds, member_transforms
from heat3d_ext_battlefield.legacymesh import INLINE_ALIGN, inline_buffers, read_meshset
from heat3d_ext_battlefield.legacytexture import LegacyMaterials, read_header
from tests.test_frostbite_untested import KEY, tree

# --- partitions --------------------------------------------------------------------------


def bf3_partition() -> bytes:
    """Two instances of one type (a string and a pointer), unaligned; the second is the primary one."""
    names = [b"Thing", b"Name", b"Other"]
    keywords = b"".join(n + b"\x00" for n in names)
    fields = [(b"Name", 7, 8), (b"Other", 3, 12)]
    sections = b"I" * 16 + b"J" * 16  # one import
    sections += keywords
    sections += b"".join(struct.pack("<IHHII", name_hash(n), k << 4, 0, off, 0) for n, k, off in fields)
    sections += struct.pack("<IIBBHHH", name_hash(b"Thing"), 0, len(fields), 4, 3 << 4, 17, 0)  # an odd size
    sections += struct.pack("<III", 0, 2, 0)  # a run: two instances of type 0
    abs_str = (0x50 + len(sections) + 15) & ~15
    strings = b"hello\x00\x00\x00"
    # Each instance: its GUID, then its whole size (17 bytes: the object header, two fields, one more byte).
    payload = b"A" * 16 + bytes(8) + struct.pack("<II", 0, 2) + b"\x00"
    payload += b"B" * 16 + bytes(8) + struct.pack("<II", 0xFFFFFFFF, 0x80000000) + b"\x00"
    header = struct.pack("<I11I", 0x0FB2D1CE, abs_str, len(strings) + len(payload), 1, 0, 1, 1, len(fields),
                         len(keywords), len(strings), 0, len(payload))
    data = header + b"P" * 16 + b"B" * 16  # the partition's GUID, the primary instance's
    data += sections
    data += bytes(abs_str - len(data))
    return data + strings + payload


def test_partition_header_form_unaligned_instances_and_primary():
    data = bf3_partition()
    part = read_partition(data)
    assert partition_guid(data) == part.guid == b"P" * 16
    a, b = part.instances
    assert (a.guid, b.guid) == (b"A" * 16, b"B" * 16)
    assert a["Name"] == "hello" and a["Other"] == Ref(1)
    assert b["Name"] is None and b["Other"].partition == b"I" * 16
    assert part.primary is b


# --- payloads ----------------------------------------------------------------------------


def bf3_block(data: bytes) -> bytes:
    """Battlefield 3's block: two big-endian words, the size and the compressed size, then zlib."""
    packed = zlib.compress(data)
    return struct.pack(">II", len(data), len(packed)) + packed


def test_zlib_blocks_with_a_zero_method_word():
    assert decompress_payload(bf3_block(b"x" * 300) + bf3_block(b"yz")) == b"x" * 300 + b"yz"


class FakeStore(dict):
    patches: dict = {}

    def raw(self, sha1):
        return self[sha1]


def test_a_payload_stored_as_it_is():
    store = FakeStore({b"r" * 20: b"plain bytes", b"z" * 20: bf3_block(b"packed bytes")})
    install = SimpleNamespace(generation="bf3", store=store)
    plain = LegacyEntry("a", b"r" * 20, original=len(b"plain bytes"))
    packed = LegacyEntry("b", b"z" * 20, original=len(b"packed bytes"))
    assert LegacyInstall.payload(install, plain) == b"plain bytes"
    assert LegacyInstall.payload(install, packed) == b"packed bytes"


# --- bundles stored whole in a superbundle ---------------------------------------------


def flat_bundle() -> tuple[bytes, dict]:
    """A Battlefield 3 flat bundle: one ebx stored as it is, one res in blocks, a raw chunk and a chunk in blocks."""
    ebx, res, raw_chunk, chunk = b"E" * 21, b"R" * 300, b"\x48\x00\x00\x0c" + b"c" * 40, b"C" * 500
    res_stored, chunk_stored = bf3_block(res), bf3_block(chunk)
    names = b"lv/thing\x00lv/res\x00"
    total, n_ebx, n_res, n_chunks = 4, 1, 1, 2
    tables = b"#" * 20 * total
    tables += struct.pack(">III", 0, len(ebx), len(ebx)) + struct.pack(">III", 9, len(res_stored), len(res))
    tables += struct.pack(">I", 0x1234) + b"M" * 16
    tables += bytes(range(16)) + struct.pack(">III", 0, len(raw_chunk), 0)
    tables += b"H" * 16 + struct.pack(">III", 7, 7 + len(chunk_stored), 0x40)
    head = 32 + len(tables)
    body = struct.pack(">II7I", 0, 0x970D1C13, total, n_ebx, n_res, n_chunks, head, 0, 0)[4:] + tables + names
    data = bytearray(struct.pack(">I", len(body)) + body)
    for payload in (ebx, res_stored, raw_chunk, chunk_stored):
        data += bytes(-len(data) % 16)  # every payload starts on sixteen bytes
        data += payload
    return bytes(data), {"ebx": ebx, "res": res, "raw": raw_chunk, "chunk": chunk}


def test_flat_bundle_form(tmp_path):
    data, want = flat_bundle()
    path = tmp_path / "level.sb"
    path.write_bytes(b"\x00" * 32 + data)
    entries = read_flat_bundle(path, 32, "lv/b")
    ebx, res, raw, chunk = entries
    assert (ebx.name, ebx.res_type, res.name, res.res_type, res.res_meta) == ("lv/thing", -1, "lv/res", 0x1234, b"M" * 16)
    # The GUID as meshes name it: its first three fields turned little-endian.
    assert raw.name == "chunk:" + bytes([3, 2, 1, 0, 5, 4, 7, 6, *range(8, 16)]).hex() and chunk.logical_offset == 0x40
    assert (ebx.raw, res.raw, raw.raw, chunk.raw) == (True, False, True, False)
    payloads = [LegacyInstall.payload(SimpleNamespace(generation="bf3"), e) for e in entries]
    assert payloads == [want["ebx"], want["res"], want["raw"], want["chunk"]]


def test_chunks_a_table_lists_outside_its_bundles(tmp_path):
    """`Chunks0.toc` lists chunks by SHA-1 (cas mode), `Xp1Chunks.toc` by offset and size in its `.sb`."""
    root = tmp_path / "game"
    data = root / "Data"
    (data / "Win32").mkdir(parents=True)
    (root / "bf3.exe").write_bytes(b"MZ")
    (data / "layout.toc").write_bytes(obfuscate(tree({"superBundles": []}), KEY))
    in_cas = bf3_block(b"chunk in a cas file")
    sha = b"\x5a" * 20
    (data / "cas_01.cas").write_bytes(b"\x00" * 4 + in_cas)
    (data / "cas.cat").write_bytes(b"Nyan" * 4 + sha + struct.pack("<III", 4, len(in_cas), 1))
    (data / "Win32" / "Chunks0.toc").write_bytes(obfuscate(tree({"cas": True, "bundles": [],
                                                                 "chunks": [{"id": b"a" * 16, "sha1": sha}]}), KEY))
    raw, packed = b"\x01\x02 a chunk stored as it is", bf3_block(b"a chunk in blocks")
    (data / "Win32" / "Xp1Chunks.sb").write_bytes(raw + packed)
    chunks = [{"id": b"b" * 16, "offset": 0, "size": len(raw)}, {"id": b"c" * 16, "offset": len(raw), "size": len(packed)}]
    (data / "Win32" / "Xp1Chunks.toc").write_bytes(obfuscate(tree({"bundles": [], "chunks": chunks}), KEY))
    install = LegacyInstall(root)
    assert install.generation == "bf3"
    got = [install.payload(install.any_chunk(guid * 16)) for guid in (b"a", b"b", b"c")]
    assert got == [b"chunk in a cas file", raw, b"a chunk in blocks"]
    assert install.any_chunk(b"d" * 16) is None
    install.store.close()


def test_terrain_chunk_table_keeps_a_chunk_stored_as_it_is(tmp_path):
    raw, packed = b"\x01\x02 terrain page as it is", bf3_block(b"terrain page in blocks")
    sb = tmp_path / "Xp1Chunks.sb"
    sb.write_bytes(raw + packed)
    table = legacyterrain.ChunkTable.__new__(legacyterrain.ChunkTable)
    table.install = SimpleNamespace(generation="bf3")
    table.rows = {b"r" * 16: [("sb", sb, 0, len(raw))], b"p" * 16: [("sb", sb, len(raw), len(packed))]}
    assert table.get(b"r" * 16) == raw and table.get(b"p" * 16) == b"terrain page in blocks"


# --- meshes ------------------------------------------------------------------------------


def bf3_mesh(inline: bool = False) -> tuple[bytes, bytes, bytes]:
    """A one-triangle mesh in Battlefield 3's layout (two sections, the second shadow-only), its buffers, its
    metadata. `inline`: the buffers in the res itself, after the header, then a pointer table."""
    res = bytearray(0x300)
    struct.pack_into("<4I", res, 0, 0, 1, 1, 9)
    struct.pack_into("<8f", res, 0x10, 0, 0, 0, 0, 1, 1, 0, 0)
    struct.pack_into("<q", res, 0x30, 0x70)  # the one level of detail
    lod = 0x70
    struct.pack_into("<I", res, lod + 0x04, 2)
    struct.pack_into("<q", res, lod + 0x08, 0x120)
    struct.pack_into("<iq", res, lod + 0x10, 1, 0x2F0)  # opaque: section 0
    struct.pack_into("<iq", res, lod + 0x10 + 36, 1, 0x2F1)  # the fourth list: section 1, shadow only
    res[0x2F0], res[0x2F1] = 0, 1
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], "<f2")
    vertex = np.zeros((3, 8), np.uint8)
    vertex[:, :6] = positions.view(np.uint8).reshape(3, 6)
    vertices = vertex.tobytes() * 2
    indices = struct.pack("<6H", 0, 1, 2, 0, 1, 2)
    struct.pack_into("<II", res, lod + 0x48, len(indices), len(vertices))
    res[lod + 0x54 : lod + 0x64] = bytes(16) if inline else b"C" * 16
    for k in range(2):
        s = 0x120 + k * 0x94  # packed 148 bytes apart
        struct.pack_into("<q", res, s + 0x08, 0x2E0)
        struct.pack_into("<I", res, s + 0x10, k)
        struct.pack_into("<4I", res, s + 0x14, 1, 3 * k, 24 * k, 3)
        res[s + 0x24], res[s + 0x25] = 8, 3
        res[s + 0x30 : s + 0x34] = bytes([1, 7, 0, 0])  # position, three halves, offset 0
        res[s + 0x70] = 8
        res[s + 0x78], res[s + 0x79] = 1, 1
    res[0x2E0:0x2E4] = b"mat\x00"
    buffers = vertices + indices
    meta = b""
    if inline:
        start = len(res)
        padded = buffers + bytes(-len(buffers) % 16)
        res += padded + b"T" * 12  # the pointer table after the buffers
        meta = struct.pack("<III", start, len(padded), 12)
    return bytes(res), buffers, meta


def test_mesh_layout_bf3():
    res, buffers, _ = bf3_mesh()
    mesh = read_meshset(res, "bf3")
    assert np.allclose(mesh.high, [1, 1, 0])
    lod = mesh.lods[0]
    assert lod.chunk == b"C" * 16 and lod.drawn == {0} and len(lod.sections) == 2
    assert [s.material_index for s in lod.sections] == [0, 1] and lod.sections[1].first_index == 3
    (section,) = decode_sections(lod, buffers)
    assert section.faces.tolist() == [[0, 1, 2]] and np.allclose(section.positions[2], [0, 1, 0])


def test_inline_buffers_start_on_sixteen_bytes():
    res, buffers, meta = bf3_mesh(inline=True)
    mesh = read_meshset(res, "bf3")
    got = inline_buffers(mesh, res, meta, INLINE_ALIGN["bf3"])[0]
    assert got == buffers
    (section,) = decode_sections(mesh.lods[0], got, inline=True)
    assert section.faces.tolist() == [[0, 1, 2]]


# --- static model group copies from collision --------------------------------------------


def extended_mesh_packfile(records: list[tuple[int, tuple, tuple]]) -> bytes:
    """A 32-bit Havok 2010 packfile whose one object is an `hkpExtendedMeshShape` with shape subparts
    (part index, quaternion, translation)."""
    names = b"\x00" * 5 + b"hkpExtendedMeshShape\x00"
    obj = bytearray(0xF0)
    struct.pack_into("<I", obj, 0xBC, 0)
    struct.pack_into("<I", obj, 0xC8, len(records))
    for part, q, t in records:
        sub = bytearray(64)
        sub[0] = 1
        struct.pack_into("<I", sub, 0x10, part)
        struct.pack_into("<4f", sub, 0x20, *q)
        struct.pack_into("<4f", sub, 0x30, *t, 0.5)
        obj += sub
    fixups = struct.pack("<iii", 0, 0, 5) + struct.pack("<iii", -1, -1, -1)
    data_section = bytes(obj) + fixups
    head = bytearray(64)
    head[0:8] = MAGIC
    struct.pack_into("<i", head, 12, 8)  # file version 8: 48-byte section headers
    head[16] = 4  # pointer size
    struct.pack_into("<i", head, 20, 2)
    classes_at = 64 + 2 * 48
    data_at = classes_at + len(names)

    def section(tag: bytes, start: int, virtual: int = 0, exports: int = 0, end: int = 0) -> bytes:
        return tag.ljust(19, b"\x00") + b"\xff" + struct.pack("<7i", start, virtual, virtual, virtual, exports,
                                                               exports, end)

    sections = section(b"__classnames__", classes_at, end=len(names))
    sections += section(b"__data__", data_at, len(obj), len(obj) + len(fixups), len(data_section))
    return b"\x00" * 16 + bytes(head) + sections + names + data_section


def test_extended_mesh_shape_subparts_are_copies():
    half = float(np.sqrt(0.5))
    res = extended_mesh_packfile([(0, (0, 0, 0, 1), (5, 1, 2)), (2, (0, half, 0, half), (-3, 0, 7))])
    (found,) = compounds(res)
    assert found.parts.tolist() == [0, 2]
    assert np.allclose(found.transforms[1][3, :3], [-3, 0, 7])
    assert np.allclose(found.transforms[1][:3, :3], [[0, 0, -1], [0, 1, 0], [1, 0, 0]], atol=1e-6)
    members = [{"InstanceCount": 2, "PhysicsPartCountPerInstance": 1, "PhysicsPartRange": {"First": 0}},
               {"InstanceCount": 1, "PhysicsPartCountPerInstance": 3, "PhysicsPartRange": {"First": 2}}]
    first, second = member_transforms(members, compounds(res))
    assert len(first) == 1 and np.allclose(first[0][3, :3], [5, 1, 2])  # the second copy has no collision
    assert len(second) == 1 and np.allclose(second[0][3, :3], [-3, 0, 7])


# --- terrain -----------------------------------------------------------------------------

S = 69  # 64 samples a node, a border of two and one more
EXTRA = (64 // 8 + 1) ** 2 * 4


def _page(depth: int, ix: int, iz: int, field) -> np.ndarray:
    """A node's page of words from a height function of world (x, z), on a 256 m square from -128."""
    span = 256.0 / (1 << depth)
    k = np.arange(S) - 2
    x = -128 + ix * span + k * span / 64
    z = -128 + iz * span + k * span / 64
    return field(x[None, :], z[:, None]).astype("<u2")


def bf3_terrain(field, colour_chunks: dict | None = None) -> bytes:
    """A streaming tree: the header, a raster tree whose root and four children carry pages (one child empty, one
    without a page), then the streaming quadtree: a root and four children naming `colour_chunks`' GUIDs."""

    def node(depth, ix, iz, kind, children=()):
        span = 256.0 / (1 << depth)
        out = struct.pack("<6f", -128 + ix * span, 0, -128 + iz * span, -128 + (ix + 1) * span, 100,
                          -128 + (iz + 1) * span)
        if kind == "empty":
            return out + b"\x01"
        out += bytes([0, 0, 1, 1 if kind == "page" else 0])
        if kind == "page":
            out += _page(depth, ix, iz, field).tobytes() + bytes(EXTRA)
        out += bytes([1 if children else 0])
        for c in children:
            out += c
        return out

    raster = node(0, 0, 0, "page", [node(1, 0, 0, "page"), node(1, 1, 0, "page"), node(1, 1, 1, "empty"),
                                    node(1, 0, 1, "none")])
    head = bytearray(84)
    guids = list(colour_chunks or {})

    def qnode(guid, children=()):
        out = struct.pack("<I", len((colour_chunks or {}).get(guid, b""))) + guid + b"\x00" + bytes([0, 1 if children else 0])
        for c in children:
            out += c
        return out

    kids = [qnode(guids[i] if i < len(guids) else bytes(16)) for i in range(4)]
    quad = qnode(bytes(16), kids)
    struct.pack_into("<I", head, 17, 5)
    struct.pack_into("<I", head, 27, S)
    struct.pack_into("<f", head, 43, 655.35)  # a word is a centimetre
    return bytes(head) + raster + b"\x01\xff" + quad


class FakeTable:
    def __init__(self, chunks):
        self.chunks = chunks

    def __contains__(self, guid):
        return guid in self.chunks

    def get(self, guid):
        return self.chunks.get(guid)


def fake_install(tree: bytes, chunks: dict | None = None):
    entry = LegacyEntry("levels/t/terrain.streamingtree", None, res_type=legacyterrain.STREAMING_TREE)
    level = SimpleNamespace(res={entry.name: entry}, chunks={})
    install = SimpleNamespace(generation="bf3", open_level=lambda name: level, payload=lambda e: tree)
    install._terrain_chunk_table = FakeTable(chunks or {})
    return install


def test_terrain_header_and_inline_pages():
    res = bf3_terrain(lambda x, z: 1000 + 0 * x + z * 0)
    tree = legacyterrain.read_tree(res, "t", "bf3")
    assert (tree.samples, tree.border, tree.square, len(tree.nodes)) == (S, 2, (-128.0, -128.0, 128.0, 128.0), 5)
    assert sorted(legacyterrain.inline_pages(res, tree)) == [(0, 0, 0), (1, 0, 0), (1, 1, 0)]


def test_terrain_heights_from_inline_pages():
    def ramp(x, z):
        return 1000 + (x + 128) * 10 + 0 * z

    install = fake_install(bf3_terrain(ramp))
    grid, x0, z0, spacing = legacyterrain.read_heightfield(install, "t")
    assert (x0, z0, spacing) == (-128.0, -128.0, 2.0)
    # The finer pages hold the low corner's quadrants; the root page the rest. Word w is w / 100 m.
    col = 30
    assert np.allclose(grid[5, col], (1000 + 2 * col * 10) / 100.0, atol=1e-3)
    assert np.allclose(grid[100, 100], (1000 + 200 * 10) / 100.0, atol=1e-3)


def _bc1(colour: tuple) -> bytes:
    """A BC1 image of 260 x 260 in one colour."""
    r, g, b = colour
    c = (r >> 3) << 11 | (g >> 2) << 5 | b >> 3
    return struct.pack("<HHI", c, 0, 0) * (65 * 65)


def test_terrain_colour_map_after_the_masks():
    page = bytes(S * S * 2 + EXTRA)
    mask = 34 * 34  # half the node's samples and a border of one
    chunks = {
        b"a" * 16: page + bytes(2 * mask) + _bc1((200, 100, 40)),  # two masks, then the colours
        b"b" * 16: page + bytes(2 * mask) + _bc1((200, 100, 40)),
        # Masks alone, ending in bytes that would read as blue: no whole number of masks before a colour page.
        b"c" * 16: page + bytes(40 * mask - legacyterrain.BF3_COLOUR_BYTES) + _bc1((0, 0, 255)),
    }
    assert len(chunks[b"c" * 16]) >= len(page) + legacyterrain.BF3_COLOUR_BYTES
    install = fake_install(bf3_terrain(lambda x, z: 1000 + 0 * x * z, chunks), chunks)
    rgb, x0, z0, spacing = legacyterrain.read_colormap(install, "t")
    assert (x0, z0, spacing) == (-128.0, -128.0, 0.5)
    n = rgb.shape[0]
    want = (205, 101, 41)  # 200, 100, 40 in five, six and five bits
    assert tuple(rgb[n // 4, n // 4]) == want and tuple(rgb[n // 4, 3 * n // 4]) == want
    # The quadrants no chunk colours (the masks-only chunk's among them) take the painted ground's mean, not black.
    assert tuple(rgb[3 * n // 4, 3 * n // 4]) == want and tuple(rgb[3 * n // 4, n // 4]) == want


def test_a_map_of_paints_or_of_nothing_is_no_colour_map():
    page = bytes(S * S * 2 + EXTRA)

    def read(colour):
        chunks = {b"a" * 16: page + _bc1(colour), b"b" * 16: page + _bc1(colour)}
        return legacyterrain.read_colormap(fake_install(bf3_terrain(lambda x, z: 1000 + 0 * x * z, chunks), chunks), "t")

    assert read((200, 100, 40)) is not None
    # Which paint lies where, a channel each: the ground was drawn in them. Then it is tinted by its slope.
    for paint in ((255, 0, 0), (255, 0, 255), (128, 128, 0), (0, 0, 255), (0, 0, 0)):
        assert read(paint) is None, paint
    seen = legacyterrain.is_ground_colour
    snow, sea, sand, wood = (np.full((64, 64, 3), c, np.uint8) for c in ((225, 235, 250), (0, 150, 160), (200, 150, 60), (30, 34, 12)))
    assert all(map(seen, (snow, sea, sand, wood)))


def test_flat_ground_takes_the_climate_the_level_loads_most_of(monkeypatch):
    from heat3d_ext_battlefield import legacytexture
    from heat3d_ext_battlefield.legacylevel import LevelLooks

    snow, sand = "art/arctic/terraintextures/", "art/middleeast/terraintextures/"
    looks = object.__new__(LevelLooks)
    looks.world, looks.gen = SimpleNamespace(install=None, level=SimpleNamespace(chunks={})), "bfv"

    def drawn(_install, _res, _chunks, _gen, name, _largest):
        return np.full((4, 4, 3), (240, 240, 250) if "arctic" in name else (200, 150, 60), np.uint8)

    monkeypatch.setattr(legacytexture, "texture_image", drawn)
    names = [snow + n for n in ("a_cs", "b_cs", "c_cs", "a_nrh", "far_distance_cs")] + [sand + "d_cs"]
    looks.res = dict.fromkeys(names)
    assert looks.ground_colour("levels/mp/x/x") == pytest.approx((240 / 255, 240 / 255, 250 / 255))
    # The level's own folder goes first; nothing to go by leaves the ground its tint.
    looks.res = dict.fromkeys([*names, "levels/mp/x/terrain/e_cs"])
    assert looks.ground_colour("levels/mp/x/x") == pytest.approx((200 / 255, 150 / 255, 60 / 255))
    looks.res = {}
    assert looks.ground_colour("levels/mp/x/x") is None


# --- textures ----------------------------------------------------------------------------


def test_texture_header_bf3():
    res = bytearray(128)
    struct.pack_into("<4I", res, 0, 10, 0, 2, 1)  # version, a 2D texture, BC3
    struct.pack_into("<HHHH", res, 16, 256, 128, 1, 1)
    res[26], res[27] = 3, 0
    res[28:44] = b"K" * 16
    struct.pack_into("<3I", res, 44, 32768, 8192, 2048)
    info = read_header(bytes(res), "bf3")
    assert (info.kind, info.format, info.width, info.height, info.mips) == (0, 61, 256, 128, 3)
    assert info.chunk == b"K" * 16 and info.sizes == (32768, 8192, 2048)
    struct.pack_into("<I", res, 8, 17)  # a normal map's format: not read as colours
    assert read_header(bytes(res), "bf3").format == 0


def test_variation_database_entries_as_instances():
    from heat3d_ext_battlefield.legacyebx import Import

    mesh = Import(b"m" * 16, b"0" * 16)
    texture = Import(b"t" * 16, b"0" * 16)
    entry = Instance("MeshVariationDatabaseEntry", None, {
        "Mesh": mesh, "VariationAssetNameHash": 0,
        "Materials": [{"TextureParameters": [{"ParameterName": "Diffuse", "Value": texture}]}]})
    db = Instance("MeshVariationDatabase", None, {"Entries": [Ref(1)]})
    part = Partition(b"d" * 16, [], [db, entry])
    names = {b"m" * 16: "props/box_mesh", b"t" * 16: "props/box_d"}
    source = SimpleNamespace(partition=lambda name: part if name == "db" else None, name_of=names.get)
    mats = LegacyMaterials(source, "bf3")
    mats.read_variation_db("db")
    assert mats.variations["props/box_mesh"][0] == [[("Diffuse", "props/box_d")]]


def test_unknown_mesh_layout_is_refused():
    res, _, _ = bf3_mesh()
    res = bytearray(res)
    res[0x120 + 0x70] = 12  # streams no longer add up to the stride
    with pytest.raises(Exception):
        read_meshset(bytes(res), "bf3")
