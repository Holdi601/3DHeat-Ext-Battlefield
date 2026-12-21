"""The soldiers of Battlefield 6, 4 and 1, on made-up data: animation banks, skeletons, skinning, looks, lists."""

from __future__ import annotations

import struct

import numpy as np
import pytest

from heat3d_ext_battlefield import frostbitepeople as people
from heat3d_ext_battlefield import frostbitepose as pose
from heat3d_ext_battlefield import legacyanim as anim
from heat3d_ext_battlefield import legacypeople as legacy
from heat3d_ext_battlefield.frostbite import UnsupportedFrostbite
from heat3d_ext_battlefield.frostbitemesh import Section

# --------------------------------------------------------------------------------------------- a made-up bank

SIZES = {0x3: (1, 1), 0x7: (4, 4), 0xA: (4, 4), 0x10: (16, 4), 0x11: (16, 8), 0x12: (8, 8), 0x6: (4, 4), 0x5: (2, 2)}
PACK = {0x3: ">B", 0x5: ">H", 0x6: ">i", 0x7: ">I", 0xA: ">f"}


class Bank:
    """Writes an animation bank: types first, then one record per asset."""

    def __init__(self):
        self.types: list[tuple[str, int, list]] = []
        self.records: list[bytes] = []

    def type(self, name: str, fields: list[tuple[str, int, bool]]) -> int:
        ident, at, out = 0x100 + len(self.types), 0, []
        for field, kind, many in fields:
            size, align = (16, 8) if many else SIZES.get(kind) or self.size(kind)
            at = -(-at // align) * align
            out.append((field, kind, at, many))
            at += size
        self.types.append((name, ident, out, at))
        return ident

    def size(self, ident: int) -> tuple[int, int]:
        t = next(t for t in self.types if t[1] == ident)
        return t[3], 8

    def _fields(self, ident: int, values: dict, heap: bytearray, base: int) -> bytes:
        _n, _i, fields, size = next(t for t in self.types if t[1] == ident)
        out = bytearray(size)

        def value(kind, v) -> bytes:
            if kind in PACK:
                return struct.pack(PACK[kind], v)
            if kind == 0x10:
                return v
            if kind == 0x11:
                at = base + len(heap)
                heap.extend(v.encode() + b"\0")
                return struct.pack(">IIQ", len(v) + 1, len(v) + 1, at)
            if kind == 0x12:
                return struct.pack(">Q", v)
            return self._fields(kind, v, heap, base)

        for field, kind, at, many in fields:
            v = values.get(field, [] if many else (bytes(16) if kind == 0x10 else "" if kind == 0x11 else {} if kind > 0xFF else 0))
            if many:
                size1, align = SIZES.get(kind) or self.size(kind)
                step = -(-size1 // align) * align
                items = [value(kind, x).ljust(step, b"\0") for x in v]
                while (base + len(heap)) % 8:
                    heap.append(0)
                raw = struct.pack(">IIQ", len(v), len(v), base + len(heap))
                heap.extend(b"".join(items))
            else:
                raw = value(kind, v)
            out[at : at + len(raw)] = raw
        return bytes(out)

    def add(self, ident: int, values: dict, base: tuple[int, dict] | None = None) -> None:
        """One asset; `base`: its base object, put behind it."""
        body = 0x20 + self.size(ident)[0]
        room = body + (0x20 + self.size(base[0])[0] if base else 0)
        heap = bytearray()
        if base:
            values = {**values, "__base": body}
        main = struct.pack(">20xI8x", ident) + self._fields(ident, values, heap, room)
        if base:
            main += struct.pack(">20xI8x", base[0]) + self._fields(base[0], base[1], heap, room)
        data = main + bytes(heap)
        self.records.append(b"GD.DATAb" + struct.pack(">II", 16 + len(data), 0) + data)

    def bytes(self) -> bytes:
        table, body = [], b""
        first = 12 + 8 * len(self.types)
        for name, ident, fields, size in self.types:
            text, at = b"\0" + name.encode() + b"\0", []
            for f in fields:
                at.append(len(text))
                text += f[0].encode() + b"\0"
            rec = struct.pack(">iiIIIIII", 0, len(fields) - 1, size, 8, 32 + 32 * len(fields), len(text), 0, ident)
            for (_f, kind, offset, many), n in zip(fields, at):
                rec += struct.pack(">IIIIHH12x", kind, 0, offset, n, 0, int(many))
            table.append(first + len(body))
            body += rec + text
            body += bytes(-len(body) % 8)
        refl = struct.pack(">II4x", 0, len(self.types)) + b"".join(struct.pack(">II", o, 0) for o in table)[: 8 * len(table)]
        return b"GD.STRMb" + bytes(8) + b"GD.REFLb" + bytes(8) + refl + body + b"".join(self.records)


G = [bytes([k]) * 16 for k in range(1, 12)]
HEAD = [("__guid", 0x10, False), ("__name", 0x11, False), ("__base", 0x12, False)]


def quat(axis: int, degrees: float) -> list[float]:
    q = [0.0, 0.0, 0.0, float(np.cos(np.radians(degrees / 2)))]
    q[axis] = float(np.sin(np.radians(degrees / 2)))
    return q


def bank4(quats: dict, vectors: dict, clip: str = "Rifle_StandIdle_Pose") -> bytes:
    """A Battlefield 4 bank holding one pose, its channels in two sets listed backwards."""
    b = Bank()
    slot = b.type("Slot", [("Name", 0x11, False)])
    layout = b.type("LayoutAsset", HEAD + [("Slots", slot, True)])
    tree = b.type("LayoutHierarchyAsset", HEAD + [("LayoutAssets", 0x10, True)])
    to = b.type("ChannelToDofAsset", HEAD + [("StorageType", 0x7, False), ("IndexData", 0x3, True)])
    base = b.type("AnimationAsset", HEAD + [("ChannelToDofAsset", 0x10, False)])
    raw = b.type("RawAnimationAsset", HEAD + [("Data", 0xA, True), ("QuatCount", 0x7, False), ("Vec3Count", 0x7, False),
                                              ("FloatCount", 0x7, False)])
    clips = b.type("ClipControllerData", HEAD + [("Anim", 0x10, False), ("Target", 0x10, False)])
    names = [*quats, *vectors]
    b.add(layout, {"__guid": G[0], "Slots": [{"Name": n} for n in reversed(names[1:])]})
    b.add(layout, {"__guid": G[1], "Slots": [{"Name": names[0]}]})
    b.add(tree, {"__guid": G[2], "LayoutAssets": [G[0], G[1]]})
    index = [len(names) - 1, *range(len(names) - 2, -1, -1)]
    b.add(to, {"__guid": G[3], "IndexData": index})
    data = [x for q in quats.values() for x in q] + [x for v in vectors.values() for x in (*v, 0.0)]
    b.add(raw, {"__guid": G[4], "Data": data, "QuatCount": len(quats), "Vec3Count": len(vectors)},
          (base, {"ChannelToDofAsset": G[3]}))
    b.add(clips, {"__guid": G[5], "__name": clip, "Anim": G[4], "Target": G[2]})
    return b.bytes()


def test_a_battlefield_4_pose_is_read_by_the_channels_its_sets_name():
    poses = anim.Poses([anim.AntBank(bank4({"Hips.q": quat(1, 90), "Head.q": quat(0, 10)}, {"Hips.t": [1, 2, 3]}))])
    assert poses.names() == ["rifle_standidle_pose"]
    p = poses.pose("Rifle_StandIdle_Pose")
    assert set(p) == {"Hips.q", "Head.q", "Hips.t"}
    np.testing.assert_allclose(p["Hips.q"], quat(1, 90), atol=1e-6)
    np.testing.assert_allclose(p["Hips.t"], [1, 2, 3])
    with pytest.raises(UnsupportedFrostbite):
        poses.pose("Rifle_CrouchIdle_Pose")


def test_not_a_bank():
    with pytest.raises(UnsupportedFrostbite):
        anim.AntBank(bytes(64))


def test_battlefield_1_keeps_channels_that_stand_still_apart():
    """The moving values come first; `MappingIndices` says which channel each is (`ChannelIndices` the other way)."""
    x = {"Data": np.array([7, 8, 9, 0], ">f4"), "QuatCount": 0, "Vec3Count": 1, "FloatCount": 0,
         "ConstData": np.array([0, 0, 0, 1, 1, 0, 0, 0, 4, 5, 6, 0], ">f4"), "ConstQuatCount": 2, "ConstVec3Count": 1,
         "ConstFloatCount": 0, "MappingIndices": np.array([3, 0, 1, 2]), "ChannelIndices": np.array([1, 2, 3, 0])}
    got = anim.first_key(x)
    assert [len(v) for v in got] == [4, 4, 3, 3]
    assert got[2].tolist() == [4, 5, 6] and got[3].tolist() == [7, 8, 9]


def test_a_packed_animation_is_not_read():
    assert anim.first_key({"Data": np.zeros(4, np.uint8), "QuatCount": 1}) is None


class FakePoses:
    """What `bank_skeleton` asks of `Poses`."""

    def __init__(self):
        rig = {"Skeleton": G[0], "DefaultVector4Values": [{"DofId": 1, "Value": dict(zip("xyzw", quat(1, 90)))}],
               "DefaultVector3Values": [{"DofId": 2, "Value": {"x": 0.0, "y": 0.0, "z": 2.0}}]}
        self._rigs = [(self, 0)]
        self.read = lambda _a: rig
        self.get = lambda _g: {"__name": "Man", "Joints": [{"JointName": "Hips", "ParentIndex": -1},
                                                          {"JointName": "Head", "ParentIndex": 0}]}
        self.ids = lambda: {1: "Hips.q", 2: "Head.t"}


def test_the_skeleton_of_a_bank_stands_as_its_rig_says():
    sk = legacy.Skeleton.of_bank(*anim.bank_skeleton(FakePoses(), "Man"))
    assert sk.names == ["Hips", "Head"]
    np.testing.assert_allclose(sk.bind[1][:3, 3], [2, 0, 0], atol=1e-6)  # turned about y: z goes to x
    with pytest.raises(UnsupportedFrostbite):
        anim.bank_skeleton(FakePoses(), "Horse")


def test_a_skeleton_asset_holds_its_axes_as_rows():
    turn = [[0, 0, -1], [0, 1, 0], [1, 0, 0], [0, 1, 0]]
    still = [[1, 0, 0], [0, 1, 0], [0, 0, 1], [0, 0, 2]]
    sk = legacy.Skeleton.of_asset({"BoneNames": ["Hips", "Head"], "Hierarchy": [-1, 0], "LocalPose": [turn, still]})
    np.testing.assert_allclose(sk.bind[1][:3, 3], [2, 1, 0])
    moved = sk.world({"Head.t": np.array([0, 0, 3.0])})
    np.testing.assert_allclose(moved[1][:3, 3], [3, 1, 0])


# ------------------------------------------------------------------------------------------------- the meshes


def section(elements, streams, count: int) -> Section:
    return Section("cloth", sum(streams), 0, 0, 0, count, elements, streams)


def test_a_vertex_names_its_joints_through_the_sections_palette():
    raw = np.zeros((2, 8), np.uint8)
    raw[0] = [0, 1, 0, 0, 200, 55, 0, 0]
    raw[1] = [1, 9, 0, 0, 255, 77, 0, 0]  # 9 is beyond the palette: that weight counts for nothing
    s = section([(2, 12, 0, 0), (4, 13, 4, 0)], [8], 2)
    joints, weights = legacy.influences(s, raw.tobytes(), np.array([40, 7]), "m")
    assert joints[0, :2].tolist() == [40, 7] and weights[0].tolist() == [200, 55, 0, 0]
    assert joints[1, 0] == 7 and weights[1].tolist() == [255, 0, 0, 0]
    assert legacy.influences(section([(33, 6, 0, 0)], [4], 2), bytes(8), np.array([1]), "m") is None


@pytest.mark.parametrize("generation", ["bf4", "bf1"])
def test_the_palettes_of_a_mesh(generation):
    lay, (at_list, at_count) = legacy.LAYOUTS[generation], legacy.PALETTE[generation]
    res = bytearray(4096)
    struct.pack_into("<q", res, lay["lods"], 512)
    struct.pack_into("<I", res, 512 + lay["count"], 2)
    struct.pack_into("<q", res, 512 + lay["sections_at"], 1024)
    for k, joints in enumerate(([3, 5, 300], [8])):
        at = 1024 + k * lay["section"]
        struct.pack_into("<q", res, at + at_list, 3000 + 16 * k)
        res[at + at_count] = len(joints)
        struct.pack_into(f"<{len(joints)}H", res, 3000 + 16 * k, *joints)
    assert [p.tolist() for p in legacy.palettes(bytes(res), generation)[0]] == [[3, 5, 300], [8]]


def test_skinning_mixes_the_joints_by_their_weights():
    m = np.tile(np.eye(4), (2, 1, 1))
    m[1, :3, 3] = [0, 2, 0]
    v = people.skin(np.zeros((3, 3)), np.array([[0, 1]] * 3), np.array([[255, 0], [128, 128], [0, 0]]), m)
    np.testing.assert_allclose(v[:, 1], [0, 1, 0])


def test_simulated_cloth_hangs_with_the_clothes_next_to_it():
    """Coat tails and capes name no joints: each vertex goes with what is skinned nearest to it."""
    m = np.tile(np.eye(4), (2, 1, 1))
    m[1, :3, 3] = [0, 0, 1]
    ys = np.linspace(0, 1, 40)
    left = np.stack([np.full(40, -0.5), ys, np.zeros(40)], 1)
    body = [(left, np.zeros((40, 1), int), np.full((40, 1), 255)),
            (left * [-1, 1, 1], np.tile([1, 0], (40, 1)), np.tile([255, 0], (40, 1)))]
    got = legacy.drape(np.array([[-0.52, 0.5, 0], [0.52, 0.5, 0], [0, 0.5, 0]]), body, m)
    np.testing.assert_allclose(got[0], [-0.52, 0.5, 0], atol=0.01)
    np.testing.assert_allclose(got[1], [0.52, 0.5, 1], atol=0.01)
    assert 0.3 < got[2][2] < 0.7  # between the two: half way


def test_a_cape_is_no_cap():
    assert legacy.ON_HEAD.search("uk_field_cap_mesh") and legacy.ON_HEAD.search("fr_headgear_mesh")
    assert not legacy.ON_HEAD.search("uk_support_capecloth_mesh")


def test_the_figure_faces_forward_with_its_left_on_the_left():
    """Frostbite's x is the left, z the front; the figure's x is the front, -z the left."""
    np.testing.assert_allclose(people.to_frame(np.array([[1.0, 2.0, 3.0]])), [[3, 2, -1]])


def test_the_parts_of_a_weapon_stand_where_its_own_bank_says():
    b = Bank()
    base = b.type("AnimationAsset", HEAD + [("Additive", 0x3, False)])
    raw = b.type("RawAnimationAsset", HEAD + [("Data", 0xA, True), ("QuatCount", 0x7, False), ("Vec3Count", 0x7, False),
                                              ("FloatCount", 0x7, False)])
    joints = legacy.WEAPON_JOINTS[21]
    data = [x for _j in joints for x in (0, 0, 0, 1)] + [x for k in range(21) for x in (0, 0, k / 10, 0)]
    values = {"Data": data, "QuatCount": 21, "Vec3Count": 21}
    b.add(raw, {**values, "__name": "IK_NoAddon_StandPose Anim", "Data": [9.0] * len(data)}, (base, {"Additive": 1}))
    b.add(raw, {**values, "__name": "IK_NoAddon_StandPose Anim"}, (base, {}))
    got = legacy.weapon_pose(anim.AntBank(b.bytes()))
    np.testing.assert_allclose(got["Wep_Mag.t"], [0, 0, joints.index("Mag") / 10], atol=1e-6)
    assert "Wep_Aim.t" not in got  # hangs on the chest
    assert len(legacy.WEAPON_JOINTS[33]) == 33 and len(set(legacy.WEAPON_JOINTS[33])) == 33


# --------------------------------------------------------------------------------------------------- the looks


def test_the_light_grey_pieces_of_a_weapons_map_are_its_wood():
    image = np.full((8, 8, 3), 60, np.uint8)
    image[:, 4:] = 130
    image[6:, 4:] = [180, 140, 20]  # brass: light, but no grey
    piece = np.zeros((8, 8), int)
    piece[:, 4:], piece[6:, 4:] = 1, 2
    wood = legacy.light_pieces(image, piece, 3)
    assert wood[:6, 4:].all() and not wood[:, :4].any() and not wood[6:, 4:].any()


def test_camouflage_goes_where_the_colour_mask_says():
    looks = object.__new__(legacy.PeopleLooks)
    mask = np.full((8, 8, 4), 128, np.uint8)
    mask[:, :4, 3], mask[:, 4:, 3] = 255, 0
    camo = np.zeros((4, 4, 3), np.uint8)
    camo[..., 1] = 200
    looks.image = lambda name, alpha=False, largest=None: {"mask": mask, "camo": camo}.get(name)
    m = looks._cloth({"name": "c", "texture": "mask", "camo": "camo", "repeat": 2.0, "normal": None, "key": ("k",)})
    assert m["image"][0, 0, 0] == 0 and m["image"][0, 0, 1] > 150
    assert m["image"][0, 7].tolist() == [128, 128, 128]


def test_eyes_tape_and_goggles_without_a_map_have_a_colour():
    assert legacy._lens("g", {"opacity": [0.95]})["alpha"] == "BLEND"
    assert legacy._lens("g", {"transp_mult": [0.1]})["opacity"] == pytest.approx(0.3)
    assert all(0 <= c <= 1 for c in legacy._tape("t", {"tapecolor": np.array([0, 0.02, 4])})["colour"])


# --------------------------------------------------------------------------------------------------- the lists


@pytest.mark.parametrize("name, army, role", [
    ("characters/soldier_appearance/uk/uk_assault_appearance", "uk", "assault"),
    ("xpack2/characters/soldier_appearance/bol/bol_medic_appearance", "bol", "medic"),
    ("xpack3/characters/soldier_appearance/fieldkits/infiltrator_ger_appearance", "ger", None),
])
def test_which_soldier_an_appearance_is(name, army, role):
    m = legacy.APPEARANCE1.search(name)
    assert m and m.groups() == (army, role)


def test_a_weapons_clip_goes_by_its_folder_or_its_own_name():
    names = {"mp18_ik_weaponassemblerpose_noaddon", "g98_noaddon_weaponassemblerpose",
             "la_barm1918_ik_bipod_weaponassemblerpose_bar"}
    assert legacy.weapon_clip(names, "mp18") == "mp18_ik_weaponassemblerpose_noaddon"
    assert legacy.weapon_clip(names, "gewehr98") == "g98_noaddon_weaponassemblerpose"
    assert legacy.weapon_clip(names, "barm1918") == "la_barm1918_ik_bipod_weaponassemblerpose_bar"
    assert legacy.weapon_clip(names, "obrez") is None


def test_every_class_of_every_army_carries_a_weapon():
    for role in legacy.CLASSES1:
        for army in legacy.ARMIES1:
            assert legacy.RIFLES1[role].get(army) or legacy.RIFLES1[role].get("") or role == "scout"
    assert all(len(v) == len(legacy.CLASSES4) for v in legacy.RIFLES4.values())


def test_what_a_weapon_is_put_together_from():
    good = ["w/mp18/mp18_mesh3p_mesh", "w/mp18/mp18_straightmag3p_mesh", "w/smle/smle_longhguard3p_mesh",
            "w/fq/fq_rearsight_3p_mesh"]
    bad = ["w/lewis/lewisbipod3p_mesh", "w/mp18/battlepacks_mp18_mesh3p_mesh", "w/bar/barm1918a2_mesh3p_mesh",
           "w/mp18/mp18_mesh1p_mesh"]
    use = [n for n in good + bad if legacy.PARTS1.search(n) and not legacy.NOT_PARTS1.search(n)]
    assert use == good


def test_first_person_pieces_and_gas_masks_are_left_out():
    hidden = ["characters/mp/uk/uk_base/unlocks/uk_base_1p", "sharedmodels/hands1p/gloves1p_visualunlock",
              "uk/uk_gasmask/uk_gasmask01_visualunlock"]
    assert all(legacy.HIDDEN1.search(n) for n in hidden)
    assert not legacy.HIDDEN1.search("characters/mp/uk/uk_assault/unlocks/uk_assault_torso_visualunlock")


# ------------------------------------------------------------------------------------------------ Battlefield 6


def test_a_joints_channels_place_it_against_its_parent():
    m = pose.world_matrices(["a", "b"], [-1, 0], {"a.q": quat(1, 90), "a.t": [0, 1, 0], "b.t": [0, 0, 2]})
    np.testing.assert_allclose(m[1][:3, 3], [2, 1, 0], atol=1e-9)


def test_the_channels_of_a_set():
    names = [b"Hips.q", b"Hips.t"]
    head = struct.pack("<8I", 0, 1, 0, 0, 96, 0, 0, 0)
    records = struct.pack("<4I", 0, 0, 0, 0) + bytes(16) + struct.pack("<4I", 0, 0, 0, 7) + bytes(16)
    assert pose.channel_names(head + records + b"\0".join(names) + b"\0") == ["Hips.q", "Hips.t"]


def test_a_render_bone_moves_with_the_joint_it_hangs_on():
    # joints 0..9; render bones 10 (on 4), 11 (on render bone 10), 12 (on itself)
    assert pose.render_bone_joints([4, 10, 12], 10) == [4, 4, 0]


def test_a_barrel_starts_at_the_magazine():
    assert people.barrel_length("barrel420mm") == pytest.approx(0.42)
    assert people.barrel_length("barrel26in") == pytest.approx(0.6604)
    assert people.barrel_shift(0.8, 0.42, 0.55) == pytest.approx(0.18)
    assert people.barrel_shift(0.8, 0.42, 0.38) == 0.0  # too small to matter
    assert people.barrel_shift(0.8, None, 0.4) == 0.0


def test_the_iris_lies_in_the_middle_of_the_white():
    white, iris = np.full((64, 64, 3), 200, np.uint8), np.zeros((64, 64, 3), np.uint8)
    iris[..., 0] = 90
    eye = people.eye_image(white, iris, 100)
    assert eye[50, 50].tolist() == [90, 0, 0] and eye[50, 62].tolist() == [90, 0, 0]
    assert eye[50, 75].tolist() == [200, 200, 200] and eye[5, 5].tolist() == [200, 200, 200]


def test_the_first_look_of_a_face_is_its_skin():
    f = "common/characters/sp/main/cha6004hawk"
    t = {f"{f}/face/face_{k}/textures/t_cha6004hawk_face_{k}_cs": 0 for k in ("004", "003")}
    assert people.skin_of(f, t).endswith("face_003_cs") and people.skin_of(f, t, "face_004").endswith("face_004_cs")
    assert people.skin_of(f, {}) is None


class FaceTable:
    """What `lent_faces` asks of a table: its partitions, the first four bytes of each its guid."""

    def __init__(self, files: dict[str, bytes]):
        self.ebx = {n: type("E", (), {"location": n})() for n in files}
        self.files = files

    def read(self, n):
        return self.files[n]


def test_an_operator_without_a_face_has_the_one_his_assets_name(monkeypatch):
    """Hawk's face is the campaign character's: his own folder holds none, and he stood there without a head."""
    from heat3d_ext_battlefield import frostbiteebx as ebx

    monkeypatch.setattr(ebx, "partition_guid", lambda b: b[:4])
    monkeypatch.setattr(ebx, "read_partition", lambda b, _n: type("P", (), {"imports": [(b[k : k + 4], b"") for k in range(4, len(b), 4)]}))
    sp = "common/characters/sp/main/cha6004hawk"
    level = FaceTable({f"{sp}/face/face_003/u_pf_cha6004hawk_face_003": b"AAAA",
                       "common/characters/mp/main/cha0045hawk/cd_cha0045hawk": b"CCCCZZZZAAAA",
                       "common/characters/mp/main/cha0059itch/cd_cha0059itch": b"EEEEZZZZ",
                       "common/characters/mp/main/cha0001a/cd_cha0001a": b"DDDDAAAA"})
    assert people.lent_faces(level, {"cha0045hawk", "cha0059itch"}) == {"cha0045hawk": (sp, "face_003")}


def soldiers6(side: dict, role: dict) -> people.Soldiers:
    s = object.__new__(people.Soldiers)
    s.ids, s.side, s.role = sorted({*side, "cha9z"}), side, role
    return s


def test_the_first_of_each_class_stands_for_it():
    got = soldiers6({"cha1a": "nato", "cha2b": "nato", "cha3c": "pax"},
                    {"cha1a": "assault", "cha2b": "assault", "cha3c": "recon"}).describe()
    by = {d["id"]: d for d in got}
    assert "battlefield-6-soldier:nato:assault" in by["cha1a"]["names"]
    assert "battlefield-6-soldier:nato:assault" not in by["cha2b"]["names"]
    assert "battlefield-6-soldier:pax:recon" in by["cha3c"]["names"]
    assert by["cha9z"]["name"] == "Battlefield 6 Operator (Z)" and by["cha9z"]["carries"][0] == "nato"
    assert all(d["carries"] in people.RIFLES for d in got)


# --------------------------------------------------------------------------------------- pack and catalogue


class Man:
    """What `write_soldiers` asks of `Soldiers*`: one soldier who builds, one who fails."""

    def __init__(self, bad: bool = False):
        self.bad = bad

    def describe(self):
        d = {"side": "us", "role": "assault", "faction": "US", "carries": ""}
        return [{**d, "id": "us_assault", "name": "US Assault", "names": ["battlefield-4-soldier:us:assault", "US Assault"]}]

    def fingerprint(self, _d):
        return "f1"

    def build(self, _d):
        if self.bad:
            raise UnsupportedFrostbite("no mesh")
        v = np.array([[0, 0, 0], [0.4, 0, 0], [0, 1.8, 0], [0, 0, 0.5]], np.float32)
        f = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
        return [(0, {"hull": (v, f)})], {"format": 1, "pose": "raised", "armed": True, "points": {}, "bones": {}}, None, []


def test_a_soldier_in_the_pack_keeps_his_names_class_and_rig(tmp_path):
    from argparse import Namespace

    from heat3d_ext_battlefield.gearcli import write_soldiers
    from heat3d_ext_battlefield.modelpack import Pack

    pack = Pack(tmp_path, "battlefield-4", "b", "test")
    args = Namespace(only=None, force=False)
    assert write_soldiers(Man(), pack, args) == (1, 0, 0)
    e = pack.index["units"]["us_assault"]
    assert e["domain"] == "person" and e["type"] == "soldier assault" and e["rig"]["pose"] == "raised"
    assert {"battlefield-4-soldier:us:assault", "US Assault"} <= {e["name"], *e["names"]}
    assert write_soldiers(Man(), pack, args) == (0, 1, 0)
    assert write_soldiers(Man(bad=True), pack, Namespace(only=["assault"], force=True)) == (0, 0, 1)
    assert write_soldiers(Man(), pack, Namespace(only=["recon"], force=True)) == (0, 0, 0)


def test_a_soldier_in_the_catalogue():
    from heat3d_ext_battlefield.gearcli import soldier_item

    assert soldier_item(Man().describe()[0]) == {
        "id": "us_assault", "kind": "man", "name": "US Assault", "class": "soldier", "key": "US Assault", "nation": "US",
        "side": "us", "role": "assault"}
