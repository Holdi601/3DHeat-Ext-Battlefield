"""
Battlefield: Bad Company 2 (`frostbite15`) on files built to the layout the
module notes describe - the game's own, checked on its files. No game file
is used: every archive, partition, mesh and heightfield here is made up.
"""

from __future__ import annotations

import gzip
import json
import struct
from pathlib import Path

import numpy as np
import pytest

from heat3d_ext_battlefield import cli, games
from heat3d_ext_battlefield.frostbite import UnsupportedFrostbite
from heat3d_ext_battlefield.frostbite15 import (
    Bc2Install,
    FbrbArchive,
    ITEXTURE_HEADER,
    build_bc2_level,
    MATERIAL_COLOURS,
    material_colours,
    read_material_map,
    read_water_mesh,
    decode_itexture,
    extract_fbrb,
    heightfield_mesh,
    list_fbrb,
    read_dbx,
    read_heightfield,
    read_itexture,
    read_meshdata,
    split_ref,
    under_water,
)
from heat3d_ext_battlefield.legacy import open_install

# --- FbRB archives -----------------------------------------------------------------


def fbrb(files: list[tuple[str, str, bytes]], compressed: bool = True, deleted: tuple[str, ...] = ()) -> bytes:
    """An FbRB archive of (path, type, bytes), the inverse of what `FbrbArchive` reads; `deleted` are listed with
    flags 0 and no bytes, as the game lists what a level takes from another archive."""
    strings = bytearray()
    where = {}
    names = [p for p, _t, _d in files] + list(deleted)
    for text in names + [t for _p, t, _d in files] + ["*deleted*"]:
        if text not in where:
            where[text] = len(strings)
            strings += text.encode() + b"\x00"
    payload = bytearray()
    records = b""
    for path, kind, data in files:
        records += struct.pack(">6I", where[path], 0x10000, len(payload), len(data), len(data), where[kind])
        payload += data
    for path in deleted:
        records += struct.pack(">6I", where[path], 0, len(payload), 0, 0, where["*deleted*"])
    meta = struct.pack(">II", 2, len(strings)) + bytes(strings) + struct.pack(">I", len(files) + len(deleted)) + records
    meta += bytes([1 if compressed else 0]) + struct.pack(">I", len(payload))
    packed = gzip.compress(meta)
    body = gzip.compress(bytes(payload)) if compressed else bytes(payload)
    return b"FbRB" + struct.pack(">I", len(packed)) + packed + body


@pytest.mark.parametrize("compressed", [True, False])
def test_fbrb_round_trip(tmp_path, compressed):
    files = [("Levels/MP_001.dbx", "<non-resource>", b"A" * 100),
             ("Objects/x_lod0_data.res", "MeshData", bytes(range(256)) * 9)]
    path = tmp_path / "level-00.fbrb"
    path.write_bytes(fbrb(files, compressed, deleted=("Objects/gone.dbx",)))
    archive = FbrbArchive(path)
    assert archive.compressed is compressed and archive.version == 2
    assert len(archive.entries) == 3 and archive.entries[2].deleted
    assert list_fbrb(path) == [("Levels/MP_001.dbx", "<non-resource>", 100), ("Objects/x_lod0_data.res", "MeshData", 2304)]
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
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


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

    def ref(self, name: str, ref: str) -> "Dbx":
        return self.text("field", None, name=name, ref=ref)

    def bytes(self) -> bytes:
        table = b""
        offsets = []
        for text in self.strings:
            offsets.append(len(table))
            table += text.encode() + b"\x00"
        span = 4 * len(offsets) + len(table)
        head = b"{binary}" + struct.pack(">4I", 1, 2, span, len(offsets)) + struct.pack(f">{len(offsets)}I", *offsets)
        return head + table + bytes(self.body)


def guid(n: int) -> str:
    return f"{n:08X}-1584-11DF-BE34-CB90B801A0F9"


#: The game's uninitialised fourth number of each transform row (0xCDCDCDCD as a float).
UNSET = struct.unpack(">f", b"\xcd\xcd\xcd\xcd")[0]


def matrix(translation, yaw_degrees: float = 0.0) -> list[float]:
    """Right, up, forward and translation as rows, the fourth number of each uninitialised."""
    c, s = np.cos(np.radians(yaw_degrees)), np.sin(np.radians(yaw_degrees))
    return [c, 0, -s, UNSET, 0, 1, 0, UNSET, s, 0, c, UNSET, *translation, UNSET]


BOX_MESH = "objects/box/box_mesh"


def level_dbx(name: str = "MP_001", group: bool = False, enums=(3, 1), ambient: bool = False,
              object_set: bool = False, terrain: str = "terrains/mp_001/mp_001") -> bytes:
    """A level partition as the game writes one: references to a blueprint, a model group whose members, physics
    and Havok asset are instances of the same partition, a terrain entity, and entities that are not scenery."""
    d = Dbx().open("partition", guid="AAAA", primaryInstance=guid(1), exportMode="All")
    d.open("instance", guid=guid(1), type="GameSharedResources.LevelData", id=name)
    d.text("field", f"Levels/{name}", name="Name")
    d.open("array", name="Objects")
    for g in (2, 9, 20) + ((3,) if group else ()) + ((30,) if ambient else ()):
        d.text("item", None, ref=guid(g).lower())
    d.close().close()
    d.open("instance", guid=guid(2), type="Entity.ReferenceObjectData")
    d.numbers("field", [0], kind=">i4", name="Enumeration")
    d.numbers("complex", matrix((100.0, 5.0, -20.0)), name="Transform")
    d.ref("ReferencedObject", f"objects/box/box/{guid(40).lower()}")
    d.open("array", name="ObjectSets")
    if object_set:
        d.text("item", None, ref=guid(43).lower())
    d.close()
    d.ref("MeshShaderSet", "null").scalar("field", 0, name="IsInObjectSet").close()
    d.open("instance", guid=guid(9), type="GameSharedResources.TerrainEntityData")
    d.numbers("complex", matrix((0.0, -50.0, 0.0)), name="Transform")
    d.ref("TerrainAsset", f"{terrain}/{guid(50).lower()}").close()
    d.open("instance", guid=guid(20), type="GameSharedResources.SoldierSpawnEntityData")
    d.numbers("complex", matrix((1.0, 2.0, 3.0)), name="Transform").close()
    if ambient:
        d.open("instance", guid=guid(30), type="GameSharedResources.AmbientModelEntityData")
        d.numbers("complex", matrix((0.0, 300.0, 0.0)), name="Transform")
        d.ref("Mesh", f"{BOX_MESH}/{guid(60).lower()}").close()
    if group:
        d.open("instance", guid=guid(3), type="GameSharedResources.StaticModelGroupEntityData")
        d.numbers("complex", matrix((0.0, 0.0, 0.0)), name="Transform")
        d.ref("PhysicsData", guid(4).lower())
        d.open("array", name="MemberDatas").text("item", None, ref=guid(5).lower()).close().close()
        d.open("instance", guid=guid(5), type="GameSharedResources.StaticModelGroupMemberData")
        d.open("array", name="SpawnDatas")
        for e in enums:
            d.open("complex").numbers("field", [e], kind=">i4", name="Enumeration").ref("MeshShaderSet", "null").close()
        d.close()
        d.ref("MemberType", f"objects/box/box/{guid(40).lower()}")
        d.ref("MeshEntityType", guid(6).lower()).close()
        d.open("instance", guid=guid(6), type="WorldRender.RigidMeshEntityData")
        d.numbers("complex", matrix((0.0, 0.0, 0.0)), name="Transform")
        d.ref("Mesh", f"{BOX_MESH}/{guid(60).lower()}").close()
        d.open("instance", guid=guid(4), type="Physics.PhysicsEntityData").ref("Asset", guid(7).lower()).close()
        d.open("instance", guid=guid(7), type="Physics.HavokAsset")
        d.text("field", f"Levels/{name}/StaticModelGroupEntity_HavokAsset", name="Name").close()
    return d.close().bytes()


def blueprint_dbx() -> bytes:
    """An object blueprint: its static model entity (moved up 1 m) has the mesh; an object set adds a second copy."""
    d = Dbx().open("partition", guid="BBBB", primaryInstance=guid(40))
    d.open("instance", guid=guid(40), type="Entity.ObjectBlueprint")
    d.text("field", "Objects/Box/Box", name="Name").open("array", name="Objects").close()
    d.ref("Object", guid(41).lower()).close()
    d.open("instance", guid=guid(41), type="GameSharedResources.StaticModelEntityData")
    d.numbers("complex", matrix((0.0, 1.0, 0.0)), name="Transform")
    d.ref("Mesh", f"{BOX_MESH}/{guid(60).lower()}").ref("AnimatedMesh", "null").close()
    d.open("instance", guid=guid(43), type="Entity.ObjectSet")
    d.open("array", name="Components").text("item", None, ref=guid(44).lower()).close().close()
    d.open("instance", guid=guid(44), type="Entity.ReferenceObjectData")
    d.numbers("complex", matrix((0.0, 0.0, 10.0)), name="Transform")
    d.ref("ReferencedObject", f"objects/box/lid/{guid(70).lower()}").close()
    return d.close().bytes()


def lid_dbx() -> bytes:
    d = Dbx().open("partition", guid="DDDD", primaryInstance=guid(70))
    d.open("instance", guid=guid(70), type="Entity.ObjectBlueprint").ref("Object", guid(71).lower()).close()
    d.open("instance", guid=guid(71), type="GameSharedResources.StaticModelEntityData")
    d.ref("Mesh", f"{BOX_MESH}/{guid(60).lower()}").close()
    return d.close().bytes()


def havok_dbx(name: str = "MP_001", enums=(3, 1)) -> bytes:
    d = Dbx().open("partition", guid="CCCC", primaryInstance=guid(80))
    d.open("instance", guid=guid(80), type="Physics.CompositeHavokAsset")
    d.text("field", f"Levels/{name}/StaticModelGroupEntity_HavokAsset", name="Name")
    d.numbers("array", matrix((0.0, 0.0, 500.0)) + matrix((0.0, 0.0, 600.0), 90.0), name="Transforms")
    d.numbers("array", list(enums), kind=">i4", name="Enums")
    return d.close().close().bytes()


def test_dbx_reads_into_a_tree():
    part = read_dbx(level_dbx(), "levels/mp_001")
    assert part.primary is part.instances[guid(1).lower()]
    items = part.primary.child("Objects").children
    assert [i.ref for i in items] == [guid(n).lower() for n in (2, 9, 20)]
    ref = part.instances[guid(2).lower()]
    assert ref.attributes["type"] == "Entity.ReferenceObjectData"
    numbers = ref.child("Transform").value
    assert len(numbers) == 16 and numbers.floats()[12:15].tolist() == [100.0, 5.0, -20.0]
    assert ref.child("ReferencedObject").value is None
    flag = ref.child("IsInObjectSet")
    assert flag.value == 0 and flag.guessed and part.guessed == 1
    assert split_ref(ref.child("ReferencedObject").ref) == ("objects/box/box", guid(40).lower())
    assert split_ref(guid(2)) == (None, guid(2).lower())


def test_dbx_with_an_unclosed_container_is_refused():
    data = Dbx().open("partition", guid="x").open("instance", guid="y").close().bytes()
    with pytest.raises(UnsupportedFrostbite, match="not closed"):
        read_dbx(data)
    with pytest.raises(UnsupportedFrostbite, match="binary"):
        read_dbx(b"<?xml version")


# --- MeshData and heightfields ----------------------------------------------------------


def meshdata(points: np.ndarray, faces: np.ndarray, half: bool = True, extra_subset: bool = True,
             stride: int | None = None) -> bytes:
    """MeshData of one box subset (and a depth-only one). Half positions as the game compresses them: x, y, z
    and a fourth half of +1 or -1, then the rest of the vertex; float positions: three floats, then the rest."""
    stride = stride or (24 if half else 32)
    vb = bytearray()
    for i, p in enumerate(points):
        head = np.array([*p, 1.0 if i % 2 else -1.0], "<f2").tobytes() if half else np.asarray(p, "<f4").tobytes()
        vb += head + bytes((i * 7 + k) & 0xFF for k in range(stride - len(head)))
    ib = np.asarray(faces, "<u2").ravel().tobytes()
    subsets = [("lod0|Box_Mat", len(faces), len(points), 0, 0, stride, 3)]
    if extra_subset:
        subsets.append(("lod0|Box_Mat_ZOnly", len(faces), len(points), 0, 0, stride, 3))
    out = struct.pack("<IHB", 0, 0, len(subsets))
    for name, prims, verts, first, voffset, s, ptype in subsets:
        out += name.encode() + b"\x00" + struct.pack("<4I4BH", prims, verts, first, voffset, s, ptype, 0, 0, 0)
    out += b"\x02\x00\x00\x00\x00\x01\x00\x00\x00\x00"  # what the notes leave undescribed
    out += struct.pack("<3I", len(vb), len(ib), 0) + bytes(vb) + ib
    return out


BOX = np.array([(0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0), (0, 0, 2), (4, 0, 2), (4, 3, 2), (0, 3, 2)], float)
BOX_FACES = np.array([(0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6), (0, 4, 5), (0, 5, 1),
                      (3, 2, 6), (3, 6, 7), (1, 5, 6), (1, 6, 2), (0, 3, 7), (0, 7, 4)])


def test_meshdata_halves_with_their_sign_half():
    subsets = read_meshdata(meshdata(BOX, BOX_FACES))
    assert [s.name for s in subsets] == ["lod0|Box_Mat"]
    assert np.allclose(subsets[0].positions, BOX) and subsets[0].faces.tolist() == BOX_FACES.tolist()


def test_meshdata_floats():
    subsets = read_meshdata(meshdata(BOX, BOX_FACES, half=False, extra_subset=False))
    assert np.allclose(subsets[0].positions, BOX)


def test_meshdata_subsets_sharing_their_vertices():
    """A subset of a composite mesh may index past its own vertex count into the range it starts."""
    data = bytearray(meshdata(BOX, BOX_FACES, extra_subset=False))
    at = 7 + len(b"lod0|Box_Mat\x00")
    struct.pack_into("<I", data, at + 4, 3)  # three vertices of its own, indices up to 7
    subsets = read_meshdata(bytes(data))
    assert len(subsets[0].positions) == 8 and np.allclose(subsets[0].positions, BOX)


def test_meshdata_without_buffers_is_refused():
    data = meshdata(BOX, BOX_FACES) + b"\x00"
    with pytest.raises(UnsupportedFrostbite, match="buffer sizes"):
        read_meshdata(data)


def heightfield(side: int, lo=(-64.0, 10.0, -64.0), hi=(64.0, 110.0, 64.0), raw=None) -> bytes:
    if raw is None:
        raw = np.full(side * side, 0, "<u2")
    head = struct.pack("<6f", *lo, *hi) + struct.pack("<I", side) + struct.pack("<5I", 7, 8, 0, 0, 0) + b"\x00"
    return head + np.asarray(raw, "<u2").tobytes() + b"\x01" * 9


def test_heightfield_rows_along_z_and_diagonal():
    raw = np.zeros((4, 4), "<u2")
    raw[1, 2] = 65535  # row 1 (z), column 2 (x)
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


def test_heightfields_beside_each_other_meet():
    # The last sample lies a step short of the far edge: from above, gaps 8 m wide ran between a level's fields.
    west = read_heightfield(heightfield(8))
    raw = np.full((4, 4), 13107, "<u2")  # 30 m
    east = read_heightfield(heightfield(4, lo=(64.0, 10.0, -64.0), hi=(192.0, 110.0, 64.0), raw=raw.ravel()))
    points, faces = heightfield_mesh(west, others=[east])
    edge = points[points[:, 0] == 64.0]
    assert len(edge) == 9 and np.allclose(edge[:-1, 1], 30.0)
    assert np.unique(faces).size == len(points) == 81
    # Nothing beyond the other field: its own last heights to the edge.
    far, _faces = heightfield_mesh(east, others=[west])
    assert far[:, 0].max() == 192.0 and np.allclose(far[:, 1], 30.0)


def test_the_sea_bed_is_one_colour_in_and_round_the_play_area():
    field_ = read_heightfield(heightfield(4, raw=np.r_[np.zeros(8), np.full(8, 65535)]))
    names, colours = ["defaultmaterial", "Grass", "SeaBed"], np.array([(0.5, 0.5, 0.5), (0.3, 0.4, 0.2), (0.8, 0.7, 0.6)], np.float32)
    water = [(np.array([(0, 50, 0), (9, 50, 0), (9, 52, 9)], np.float32), np.array([[0, 2, 1]]))]
    seen, cells = under_water(names, colours, water, 1, [field_])
    assert cells[0].tolist() == [[2] * 4] * 2 + [[1] * 4] * 2
    assert seen[2].max() < 0.5 and np.allclose(seen[:2], colours[:2])
    dry, cells = under_water(names, colours, [], 1, [field_])
    assert np.allclose(dry, colours) and cells == [None]


def test_heightfield_that_does_not_fit_is_refused():
    with pytest.raises(UnsupportedFrostbite, match="does not fit"):
        read_heightfield(heightfield(4)[:60])


# --- a Bad Company 2 install ------------------------------------------------------------


def _write(folder: Path, name: str, data: bytes) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(data)


def bc2_install(root: Path, group: bool = False, terrain: bool = True, level: bool = True, enums=(3, 1),
                ambient: bool = False, object_set: bool = False, terrain_files=()) -> Path:
    """
    The game's layout: `Dist/win32/levels/<level>` and the newer `Package/levels/<level>`. MP_001 lists the
    blueprint and mesh it takes from `mp_common` with flags 0; a campaign level and the common folder are not
    multiplayer levels.
    """
    dist = root / "Dist" / "win32" / "levels"
    files = []
    if level:
        files.append(("Levels/MP_001.dbx", "<non-resource>", level_dbx(group=group, enums=enums, ambient=ambient,
                                                                       object_set=object_set)))
        files.append(("Levels/MP_001/StaticModelGroupEntity_HavokAsset.dbx", "<non-resource>", havok_dbx(enums=enums)))
    _write(dist / "mp_001", "level-00.fbrb", fbrb(files, deleted=("Objects/Box/Box.dbx", "Objects/Box/Box_Mesh_lod0_data.res")))
    _write(dist / "mp_001", "ingame-00.fbrb", fbrb([("Levels/MP_001/UI/minimapTexture.res", "ITexture", b"x")]))
    if terrain:
        _write(dist / "mp_001", "terrain-00.fbrb", fbrb([
            ("Terrains/mp_001/MP_001.Heightfield-000.res", "TerrainHeightfield", heightfield(8)),
            ("Terrains/mp_001/MP_001.Heightfield-001.res", "TerrainHeightfield",
             heightfield(4, lo=(64.0, 10.0, -64.0), hi=(192.0, 110.0, 64.0))),
            # Another level's terrain in the same archive is not this level's.
            ("Terrains/mp_009/MP_009.Heightfield-000.res", "TerrainHeightfield", heightfield(16)),
            *terrain_files,
        ]))
    _write(dist / "mp_common", "level-00.fbrb", fbrb([
        ("Objects/Box/Box.dbx", "<non-resource>", blueprint_dbx()),
        ("Objects/Box/Lid.dbx", "<non-resource>", lid_dbx()),
        ("Objects/Box/Box_Mesh_lod0_data.res", "MeshData", meshdata(BOX, BOX_FACES)),
    ], compressed=False))
    _write(dist / "sp_01", "level-00.fbrb", fbrb([("Levels/SP_01.dbx", "<non-resource>", level_dbx("SP_01"))]))
    return root


def test_bc2_install_and_levels(tmp_path):
    root = bc2_install(tmp_path / "Battlefield Bad Company 2")
    install = Bc2Install(root)
    assert (install.title, install.folder, install.untested) == (
        "Battlefield: Bad Company 2", "battlefield-bad-company-2", False)
    # The game's own spelling, from the level's partition; the campaign and the common folder are not listed.
    assert list(install.levels()) == ["MP_001"]
    assert sorted(install.all_levels()) == ["MP_001", "SP_01"]
    assert install.level("mp_001").name == "MP_001"
    assert games.describe_install(root) == ("Battlefield: Bad Company 2", "battlefield-bad-company-2", False)
    with pytest.raises(UnsupportedFrostbite, match="frostbite15"):
        open_install(root)


def test_the_notes_flat_levels_folder_is_not_an_install(tmp_path):
    _write(tmp_path / "Levels" / "MP_001", "level-00.fbrb", fbrb([("Levels/MP_001.dbx", "<non-resource>", b"")]))
    with pytest.raises(UnsupportedFrostbite, match="not a Bad Company 2 install"):
        Bc2Install(tmp_path)


def test_bc2_level_places_its_mesh_on_its_terrain(tmp_path):
    model = build_bc2_level(bc2_install(tmp_path / "game"), "mp_001")
    assert model.name == "MP_001"
    assert "ground:terrain" in model.parts and len(model.parts) == 2
    assert model.report["placed copies"] == 1
    assert model.report["entities that are not scenery"] == "1 of 1 kinds"
    box = model.points[0]  # the meshes are added before the terrain
    # The reference's transform, then the blueprint entity's 1 m up; the rows' fourth numbers ignored.
    assert box.min(0).tolist() == pytest.approx([100.0, 6.0, -20.0])
    assert box.max(0).tolist() == pytest.approx([104.0, 9.0, -18.0])
    # This level's two heightfields (not MP_009's), as stored: the terrain entity's transform is not applied.
    assert model.report["terrain"] == "2 heightfields, the finest 8x8 at 16 m"
    heights, x0, z0, spacing = model.heightfield
    assert heights.shape == (8, 8) and (x0, z0, spacing) == (-64.0, -64.0, 16.0)
    assert float(heights.min()) == pytest.approx(10.0)
    ground = np.concatenate(model.points[1:])
    assert ground[:, 1].min() == pytest.approx(10.0) and ground[:, 0].max() == pytest.approx(192.0)


def test_package_layer_overrides_dist(tmp_path):
    """A name live in `Package/levels/<level>` wins over the shipped one in `Dist`."""
    root = bc2_install(tmp_path / "game")
    moved = level_dbx().replace(struct.pack(">f", 100.0), struct.pack(">f", 300.0))
    _write(root / "Package" / "levels" / "mp_001", "level-00.fbrb", fbrb([("Levels/MP_001.dbx", "<non-resource>", moved)]))
    model = build_bc2_level(root, "MP_001")
    assert model.points[0].min(0)[0] == pytest.approx(300.0)


def test_a_mode_added_later_reads_its_base_level(tmp_path):
    """`Package/levels/mp_001sdm` holds its own partition only; the rest is in `mp_001`'s and the common archives."""
    root = bc2_install(tmp_path / "game", group=True)
    _write(root / "Package" / "levels" / "mp_001sdm", "level-00.fbrb", fbrb(
        [("Levels/MP_001SDM.dbx", "<non-resource>", level_dbx("MP_001SDM"))],
        deleted=("Levels/MP_001/StaticModelGroupEntity_HavokAsset.dbx", "Objects/Box/Box.dbx")))
    install = Bc2Install(root)
    assert list(install.levels()) == ["MP_001", "MP_001SDM"]
    paths, missing = install.archives("MP_001SDM")
    assert missing == ["mp_001sdm/terrain-00.fbrb"]
    rel = [p.relative_to(root).as_posix() for p in paths]
    assert rel[0] == "Package/levels/mp_001sdm/level-00.fbrb"
    assert rel.index("Dist/win32/levels/mp_common/level-00.fbrb") < rel.index("Dist/win32/levels/mp_001/level-00.fbrb")
    model = build_bc2_level(install, "MP_001SDM")
    assert model.name == "MP_001SDM" and model.report["placed copies"] == 1
    assert model.report["missing mp_001sdm/terrain-00.fbrb"] == "its content is left out"
    assert model.report["terrain"] == "2 heightfields, the finest 8x8 at 16 m"  # MP_001's, named by the level


def test_bc2_model_group_pairs_spawns_with_havok_transforms(tmp_path):
    model = build_bc2_level(bc2_install(tmp_path / "game", group=True), "MP_001")
    assert model.report["placed copies"] == 3
    assert model.report["model groups"] == "1, 2 copies"
    points = np.concatenate(model.points)
    far = points[points[:, 2] >= 400]
    first, second = far[far[:, 2] < 550], far[far[:, 2] >= 550]
    assert first.min(0).tolist() == pytest.approx([0, 0, 500]) and first.max(0).tolist() == pytest.approx([4, 3, 502])
    # The second spawn turned 90 degrees: the box's 4 m along x now lies along z.
    assert np.ptp(second[:, 2]) == pytest.approx(4.0) and np.ptp(second[:, 0]) == pytest.approx(2.0)


def test_bc2_model_group_whose_enumerations_disagree_is_reported(tmp_path):
    root = bc2_install(tmp_path / "game", group=True)
    havok = root / "Dist" / "win32" / "levels" / "mp_001" / "level-00.fbrb"
    archive = FbrbArchive(havok)
    entries = archive.files()
    data = dict(zip([e.path for e in entries], archive.read_many(entries)))
    data["Levels/MP_001/StaticModelGroupEntity_HavokAsset.dbx"] = havok_dbx(enums=(1, 3))
    havok.write_bytes(fbrb([(p, "<non-resource>", d) for p, d in data.items()]))
    model = build_bc2_level(root, "MP_001")
    assert model.report["placed copies"] == 1
    assert model.report["StaticModelGroupEntityData: spawn enumerations do not match the Havok Enums, 2 copies left out"] == 1


def test_object_sets_and_ambient_models(tmp_path):
    """A reference's object sets add their components (relative to it); ambient models, which fly, are left out."""
    model = build_bc2_level(bc2_install(tmp_path / "game", ambient=True, object_set=True), "MP_001")
    assert model.report["placed copies"] == 2
    assert model.report["AmbientModelEntityData (moving, left out)"] == 1
    lid = np.concatenate(model.points[:1])
    assert sorted({round(float(z)) for z in lid[:, 2]}) == [-20, -18, -10, -8]
    assert lid[:, 1].max() < 100


def test_bc2_level_says_what_is_missing(tmp_path, capsys):
    root = bc2_install(tmp_path / "game", terrain=False, level=False)
    with pytest.raises(UnsupportedFrostbite, match="no level called"):
        build_bc2_level(root, "MP_001")
    # A level whose partition is there but whose terrain and meshes are not.
    root = bc2_install(tmp_path / "other", terrain=False)
    (root / "Dist" / "win32" / "levels" / "mp_common" / "level-00.fbrb").write_bytes(fbrb([]))
    with pytest.raises(UnsupportedFrostbite) as caught:
        build_bc2_level(root, "MP_001")
    message = str(caught.value)
    assert "no TerrainHeightfield" in message and "missing mp_001/terrain-00.fbrb" in message
    assert cli.main(["level", "MP_001", "--install", str(root), "-o", str(tmp_path / "x.glb")]) == 1
    captured = capsys.readouterr()
    assert captured.out.splitlines()[0] == "== MP_001"  # a tested game: no label first
    assert "missing mp_001/terrain-00.fbrb" in captured.err


def test_bc2_level_command_writes_a_glb(tmp_path, capsys):
    root = bc2_install(tmp_path / "game")
    out = tmp_path / "MP_001.glb"
    assert cli.main(["level", "mp_001", "--install", str(root), "-o", str(out)]) == 0
    assert out.is_file() and out.stat().st_size > 0
    assert "untested" not in capsys.readouterr().out
    assert cli.main(["levels", "--install", str(root)]) == 0
    listed = capsys.readouterr().out
    assert "  MP_001\n" in listed and "SP_01" not in listed


def test_effect_cards_outside_fx_are_left_out(tmp_path):
    """Smoke pillars and distant fires are flat cards placed as scenery (`terrains/<level>/props/...`)."""
    root = bc2_install(tmp_path / "game")
    common = root / "Dist" / "win32" / "levels" / "mp_common" / "level-00.fbrb"
    card = "terrains/mp_001/props/mp01_smokepillar_mesh"
    blueprint = blueprint_dbx().replace(BOX_MESH.encode(), card.encode())
    common.write_bytes(fbrb([("Objects/Box/Box.dbx", "<non-resource>", blueprint),
                             (card + "_lod0_data.res", "MeshData", meshdata(BOX, BOX_FACES))]))
    model = build_bc2_level(root, "MP_001")
    assert model.report["placed meshes"] == 0 and list(model.parts) == ["ground:terrain"]


# --- textures ---------------------------------------------------------------------------


def itexture(fmt: int, width: int, height: int, mips: list[bytes], kind: int = 0) -> bytes:
    """An ITexture resource: the 92-byte header, then its mips, largest first."""
    sizes = [len(m) for m in mips] + [0] * (15 - len(mips))
    head = struct.pack("<8I", 3, kind, fmt, 0, width, height, 1, len(mips)) + struct.pack("<15I", *sizes)
    assert len(head) == ITEXTURE_HEADER
    return head + b"".join(mips)


def bc1(width: int, height: int, rgb565: int) -> bytes:
    """BC1 blocks of one colour: both end points that colour, every index 0."""
    return struct.pack("<HHI", rgb565, rgb565, 0) * ((width // 4) * (height // 4))


def test_itexture_bc1_picks_the_largest_mip_that_fits():
    tex = read_itexture(itexture(0, 8, 8, [bc1(8, 8, 0x07E0), bc1(4, 4, 0xF800)]), "t")
    assert (tex.width, tex.height, tex.sizes) == (8, 8, (32, 8))
    full = decode_itexture(tex)
    assert full.shape == (8, 8, 4) and full[0, 0].tolist() == [0, 255, 0, 255]
    small = decode_itexture(tex, largest=4)
    assert small.shape == (4, 4, 4) and small[0, 0].tolist() == [255, 0, 0, 255]


def test_itexture_bgra_and_grey():
    bgra = decode_itexture(read_itexture(itexture(9, 4, 4, [bytes([10, 20, 30, 40]) * 16])))
    assert bgra[3, 3].tolist() == [30, 20, 10, 40]
    grey = decode_itexture(read_itexture(itexture(10, 4, 4, [bytes([77]) * 16])))
    assert grey[0, 0].tolist() == [77, 77, 77, 255]


def test_itexture_that_does_not_add_up_is_refused():
    data = itexture(0, 8, 8, [bc1(8, 8, 0x07E0)])
    with pytest.raises(UnsupportedFrostbite, match="do not end the resource"):
        read_itexture(data + b"\0", "t")
    with pytest.raises(UnsupportedFrostbite, match="not decoded"):
        decode_itexture(read_itexture(itexture(18, 4, 4, [bytes(8)])))  # a normal map
    with pytest.raises(UnsupportedFrostbite, match="holds 8 bytes"):
        decode_itexture(read_itexture(itexture(2, 4, 4, [bytes(8)])))  # BC3 takes 16 bytes a block


#: The level's terrain layers: two colour maps (green, named `_c`, and blue, not), and red maps that are no layer's
#: colour: a normal map by its name, one by its format, the packed occlusion map, the sky, and a prop's map in a
#: folder below.
RED = itexture(0, 8, 8, [bc1(8, 8, 0xF800)])
LAYERS = (
    ("Terrains/mp_001/textures/mp01_layera_c.res", "ITexture", itexture(0, 8, 8, [bc1(8, 8, 0x07E0)])),
    ("Terrains/mp_001/textures/mp01_layerb.res", "ITexture", itexture(0, 8, 8, [bc1(8, 8, 0x001F)])),
    ("Terrains/mp_001/textures/mp01_layera_n.res", "ITexture", RED),
    ("Terrains/mp_001/textures/mp01_layerb_bump.res", "ITexture", itexture(18, 8, 8, [bc1(8, 8, 0xF800)])),
    ("Terrains/mp_001/textures/mp01_ambientocclusion.res", "ITexture", RED),
    ("Terrains/mp_001/textures/mp01_sky.res", "ITexture", RED),
    ("Terrains/mp_001/textures/props/mp01_crate_c.res", "ITexture", RED),
)


def test_bc2_ground_is_a_texture_in_its_layers_colour(tmp_path):
    """The viewer draws untextured ground white: with textures, every heightfield is a texture over its whole mesh."""
    root = bc2_install(tmp_path / "game", terrain_files=LAYERS)
    plain = build_bc2_level(root, "MP_001")
    assert not plain.textures and "ground:terrain 2" not in plain.parts
    model = build_bc2_level(root, "MP_001", textures=512)
    assert sorted(model.textures) == ["ground:terrain", "ground:terrain 2"]
    assert "in the colour of the level's terrain layers" in model.report["terrain"]
    points = np.concatenate(model.points)
    uvs = np.concatenate(model.uvs)
    for part in model.textures:
        used = np.unique(np.concatenate(model.parts[part]))
        assert (uvs[used] > 0).all() and (uvs[used] < 1).all()
        # Flat ground in the median of the two colour maps (normal maps and the packed map left out).
        image = model.textures[part]
        assert image[..., 1].min() >= 126 and image[..., 2].min() >= 126 and image[..., 0].max() == 0
    # The finest field's texel under a point is the one baked for that point.
    first = np.unique(np.concatenate(model.parts["ground:terrain"]))
    image = model.textures["ground:terrain"]
    h, w = image.shape[:2]
    cols = np.floor(uvs[first, 0] * w).astype(int)
    rows = np.floor(uvs[first, 1] * h).astype(int)
    assert (cols == np.minimum(np.round((points[first, 0] + 64) / 16), 7)).all()
    assert (rows == np.minimum(np.round((points[first, 2] + 64) / 16), 7)).all()


def test_bc2_ground_without_layer_maps_is_still_a_texture(tmp_path):
    model = build_bc2_level(bc2_install(tmp_path / "game"), "MP_001", textures=512)
    assert sorted(model.textures) == ["ground:terrain", "ground:terrain 2"]
    assert "no terrain layer's colour map read" in model.report["terrain"]


def material_map(cells: np.ndarray, names: list[str]) -> bytes:
    """A TerrainMaterialMap resource: blocks of 512 x 256 cells, each row packed, then the names."""
    side = cells.shape[0]
    out = bytearray(struct.pack("<IH", side, side // 512 * (side // 256)))
    for z in range(0, side, 256):
        for x in range(0, side, 512):
            rows = []
            for row in cells[z : z + 256, x : x + 512].astype(np.uint8):
                two, packed, i = (row[::2] | row[1::2] << 4).tolist(), bytearray(), 0
                while i < len(two):
                    run = 1
                    while i + run < len(two) and run < 256 and two[i + run] == two[i]:
                        run += 1
                    packed += bytes([two[i]]) if run == 1 else bytes([two[i], two[i], run - 1])
                    i += run
                rows.append(bytes(packed))
            data = b"".join(rows)
            out += struct.pack("<I", len(data)) + data + struct.pack("<256H", *map(len, rows))
    named = b"".join(n.encode() + b"\0" for n in names)
    return bytes(out + struct.pack("<I", len(named)) + named)


def test_material_map_cell_by_cell():
    rng = np.random.default_rng(3)
    cells = np.zeros((1024, 1024), np.uint8)
    cells[300:700, 100:900] = 1
    cells[512:520] = rng.integers(0, 3, (8, 1024))  # rows that do not pack
    names, read = read_material_map(material_map(cells, ["defaultmaterial", "Grass", "Tarmac"]))
    assert names == ["defaultmaterial", "Grass", "Tarmac"] and (read == cells).all()
    data = material_map(cells, ["defaultmaterial", "Grass"])
    with pytest.raises(UnsupportedFrostbite, match="2 names"):
        read_material_map(data)
    with pytest.raises(UnsupportedFrostbite, match="do not make a side"):
        read_material_map(struct.pack("<IH", 1024, 7) + data[6:])


def test_a_material_has_the_colour_of_the_maps_named_after_it():
    grass, dirt, road = np.array((0.3, 0.4, 0.2)), np.array((0.4, 0.3, 0.2)), np.array((0.3, 0.3, 0.3))
    means = {"mp01_grasscloseup_c": grass, "mp01_soil_c": dirt, "mp01_asphaltroad": road,
             "mp01_asphalt01": np.array((0.2, 0.27, 0.48)),  # a packed map, blue: no asphalt
             "mp01_burnedground_dirt": np.array((0.1, 0.1, 0.1))}
    colours = material_colours(["defaultmaterial", "Grass", "Dirt", "Tarmac", "Water_Solid", "Snow"], means, (0.5, 0.4, 0.3))
    assert np.allclose(colours[:4], [(0.5, 0.4, 0.3), grass, dirt, road])
    assert colours[4][2] > colours[4][0] and colours[5].min() > 0.8  # their own where no map goes by the name


def test_bc2_ground_shows_what_it_is_made_of_and_its_water(tmp_path):
    cells = np.ones((512, 512), np.uint8)
    cells[:, 256:320] = 2  # a road along z, from x = 0 to 16
    water = struct.pack("<II", 1, 4) + np.array(
        [(0, 12, 0), (9, 12, 0), (9, 12, 9), (0, 12, 9)], "<f4").tobytes() + struct.pack("<I6I", 6, 0, 2, 1, 0, 2, 3)
    root = bc2_install(tmp_path / "game", terrain_files=(
        ("Terrains/mp_001/MP_001-MaterialMap.res", "TerrainMaterialMap",
         material_map(cells, ["defaultmaterial", "Grass", "Tarmac"])),
        ("Terrains/mp_001/MP_001.Water.Mesh.res", "WaterMesh", water)))
    model = build_bc2_level(root, "MP_001", textures=512)
    assert "Grass, Tarmac" in model.report["terrain"] and model.report["water"] == "2 triangles"
    image = model.textures["ground:terrain"]
    assert image.shape == (512, 512, 3)
    grass, road = (np.round(np.array(MATERIAL_COLOURS[m]) * 255) for m in ("grass", "tarmac"))
    points, uvs = np.concatenate(model.points), np.concatenate(model.uvs)
    for part, wanted in (("ground:terrain", None), ("ground:terrain 2", grass)):
        for i in np.unique(np.concatenate(model.parts[part])):
            texel = model.textures[part]
            h, w = texel.shape[:2]
            seen = texel[int(uvs[i, 1] * h), int(uvs[i, 0] * w)]
            here = wanted if wanted is not None else road if points[i, 0] == 0 else grass
            assert np.abs(seen - here).max() <= 1, (part, points[i])
    # Both triangles are seen from above, whichever way the file winds them.
    a, b, c = points[np.concatenate(model.parts["water:water"])].transpose(1, 0, 2)
    assert (np.cross(b - a, c - a)[:, 1] > 0).all()
    with pytest.raises(UnsupportedFrostbite, match="do not end"):
        read_water_mesh(water + b"\0")


def test_bc2_level_glb_has_its_ground_textured(tmp_path):
    root = bc2_install(tmp_path / "game", terrain_files=LAYERS)
    out = tmp_path / "MP_001.glb"
    assert cli.main(["level", "mp_001", "--install", str(root), "-o", str(out), "--textures"]) == 0
    raw = out.read_bytes()
    doc = json.loads(raw[20 : 20 + struct.unpack_from("<I", raw, 12)[0]])
    assert len(doc["images"]) == 2
    # The two heightfields' parts carry texture coordinates; the box has no colour map.
    textured = [p for m in doc["meshes"] for p in m["primitives"] if "TEXCOORD_0" in p["attributes"]]
    assert len(textured) == 2


def test_app_extracts_bc2_levels_with_textures(tmp_path, monkeypatch):
    from heat3d_ext_battlefield import standalone_spec
    from heat3d_ext_battlefield.app.spec import MapSource

    calls = []
    monkeypatch.setattr(cli, "main", lambda argv: calls.append(argv) or 0)
    standalone_spec._extract_bc2(tmp_path, MapSource("MP_001", "MP_001", []), tmp_path, print)
    assert "--textures" in calls[0]
