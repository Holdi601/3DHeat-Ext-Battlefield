"""
Animation banks of Battlefield 4 and Battlefield 1 (`*_antstate`), as far as a standing figure needs them: single
poses (animations kept as plain floats) by the name of the clip that plays them.

A bank describes itself. After a table of its parts comes `GD.STRMb`, `GD.REFLb` - the types: name, size, alignment
and fields - and a run of `GD.DATAb` records, one asset each, big-endian throughout:

    type      i32 first field (-3: the names `__guid`, `__name`, `__base` count from there), i32 last field, u32 size,
              u32 alignment, u32 where its strings are (from the type), u32 their length, u32 0, u32 id, then 32 bytes
              a field: u32 type id, u32 size, u32 offset, u32 name (in the strings), u16 flags, u16 1 for an array,
              ... - offsets of types count from sixteen bytes after `GD.REFL`
    record    u32 length at 8, then from byte 16 (what its pointers count from) an object: u32 type id at 0x14, its
              fields from 0x20; an array is u32 count, u32 room, u64 pointer; `__base` a u64 pointer to an object

What a pose is made of: a clip (`ClipControllerData` in Battlefield 4, `ClipControllerAsset` in Battlefield 1) names
its animation and the channels it plays on; an animation holds its quaternions (four floats each), then its vectors
(four floats each, the last unused), then its single floats, key after key. `ChannelToDofAsset` says which channel
each belongs to:

    Battlefield 4  its place among the slots of the clip's channel sets (`Target`, a `LayoutHierarchyAsset` naming
                   `LayoutAsset`s in order; the trajectory's own set, which lists no slots, takes eight places)
    Battlefield 1  an id; the rigs give each of their channel sets' slots an id (`DofIds` from `DofSetIdIndices`)

A channel is `<joint>.q` (its turn) or `<joint>.t` (its place), both against the joint it hangs on.
"""

from __future__ import annotations

import re
import struct

import numpy as np

from .frostbite import UnsupportedFrostbite

_PLAIN = {0x1: "?", 0x2: "i1", 0x3: "u1", 0x4: ">i2", 0x5: ">u2", 0x6: ">i4", 0x7: ">u4", 0x8: ">i8", 0x9: ">u8",
          0xA: ">f4"}
GUID, TEXT, POINTER = 0x10, 0x11, 0x12
#: Channels the trajectory's set takes in a clip's channel list though it names none.
TRAJECTORY_SLOTS = 8
CLIPS = ("ClipControllerData", "ClipControllerAsset")


class AntBank:
    """The assets of one bank, read on demand."""

    def __init__(self, data: bytes):
        self.data = data
        at = data.find(b"GD.REFL")
        if at < 0:
            raise UnsupportedFrostbite("not an animation bank")
        self.types = self._types(at + 16)
        self.assets: list[int] = []
        at = data.find(b"GD.DATA", at)
        while at >= 0 and data[at : at + 7] == b"GD.DATA":
            self.assets.append(at)
            at = data.find(b"GD.DATA", at + max(8, struct.unpack_from(">I", data, at + 8)[0] - 8))

    def _types(self, base: int) -> dict[int, tuple[str, int, int, list]]:
        d = self.data
        out = {}
        for k in range(struct.unpack_from(">I", d, base + 4)[0]):
            at = base + struct.unpack_from(">I", d, base + 12 + 8 * k)[0]
            first, last, size, align, strings, _length, _z, ident = struct.unpack_from(">iiIIIIII", d, at)

            def text(o: int) -> str:
                return d[at + strings + o : d.index(b"\0", at + strings + o)].decode("latin1")

            fields = []
            for i in range(last - first + 1):
                kind, _size, offset, name, _flags, array = struct.unpack_from(">IIIIHH", d, at + 32 + 32 * i)
                fields.append((text(name), kind, offset, array == 1))
            out[ident] = (text(1), size, max(1, align), fields)
        return out

    def kind(self, asset: int) -> str:
        t = self.types.get(struct.unpack_from(">I", self.data, asset + 0x24)[0])
        return t[0] if t else ""

    def guid(self, asset: int) -> bytes | None:
        t = self.types.get(struct.unpack_from(">I", self.data, asset + 0x24)[0])
        at = next((asset + 0x30 + o for n, _k, o, _a in t[3] if n == "__guid"), None) if t else None
        return self.data[at : at + 16] if at is not None else None

    def read(self, asset: int) -> dict:
        """An asset's fields by name; its base object's under `base`."""
        out = self._object(asset, asset + 0x10)
        if out.get("__base"):
            out["base"] = self._object(asset, asset + 0x10 + out["__base"])
        return out

    def _object(self, asset: int, at: int) -> dict:
        t = self.types.get(struct.unpack_from(">I", self.data, at + 0x14)[0])
        return self._struct(asset, t, at + 0x20) if t else {}

    def _struct(self, asset: int, t: tuple, at: int) -> dict:
        return {n: self._array(asset, k, at + o) if many else self._value(asset, k, at + o) for n, k, o, many in t[3]}

    def _value(self, asset: int, kind: int, at: int):
        d = self.data
        if kind in _PLAIN:
            return np.frombuffer(d, _PLAIN[kind], 1, at)[0].item()
        if kind == GUID:
            return d[at : at + 16]
        if kind == TEXT:
            n, _room, to = struct.unpack_from(">IIQ", d, at)
            return d[asset + 16 + to : asset + 16 + to + n].split(b"\0")[0].decode("latin1")
        if kind == POINTER:
            return struct.unpack_from(">Q", d, at)[0]
        t = self.types.get(kind)
        return self._struct(asset, t, at) if t else None

    def _array(self, asset: int, kind: int, at: int):
        n, _room, to = struct.unpack_from(">IIQ", self.data, at)
        to += asset + 16
        if kind in _PLAIN:
            return np.frombuffer(self.data, _PLAIN[kind], n, to)
        size, align = {GUID: (16, 4), TEXT: (16, 8), POINTER: (8, 8)}.get(kind) or self.types[kind][1:3]
        step = -(-size // align) * align
        return [self._value(asset, kind, to + k * step) for k in range(n)]


class Poses:
    """The clips of a level's banks, and the pose each holds in its first key."""

    def __init__(self, banks: list[AntBank]):
        self._where: dict[bytes, tuple[AntBank, int]] = {}
        self._clips: dict[str, list[tuple[AntBank, int]]] = {}
        self._rigs: list[tuple[AntBank, int]] = []
        for bank in banks:
            for a in bank.assets:
                kind = bank.kind(a)
                g = bank.guid(a)
                if g is not None:
                    self._where.setdefault(g, (bank, a))
                if kind in CLIPS:
                    self._clips.setdefault(bank.read(a)["__name"].lower(), []).append((bank, a))
                elif kind == "RigAsset":
                    self._rigs.append((bank, a))
        self._ids: dict[int, str] | None = None

    def names(self) -> list[str]:
        return sorted(self._clips)

    def get(self, guid: bytes) -> dict | None:
        found = self._where.get(guid)
        return found[0].read(found[1]) if found else None

    def slots(self, guid: bytes) -> list[str]:
        """The channels of a channel set in order, the sets it is made of one after the other."""
        a = self.get(guid)
        if a is None:
            return []
        if "Slots" in a:
            return [s["Name"] for s in a["Slots"]]
        if "LayoutAssets" in a:
            return [n for g in a["LayoutAssets"] for n in self.slots(g)]
        return [""] * TRAJECTORY_SLOTS

    def ids(self) -> dict[int, str]:
        """Battlefield 1: {channel id: name}, from every rig's channel sets."""
        if self._ids is None:
            self._ids = {}
            for bank, a in self._rigs:
                r = bank.read(a)
                if "DofIds" not in r or "RigDofSets" not in r:
                    continue
                for g, start in zip(r["RigDofSets"], r["DofSetIdIndices"].tolist()):
                    if start == 0xFFFF:
                        continue
                    for k, name in enumerate(self.slots(g)):
                        if name and start + k < len(r["DofIds"]):
                            self._ids.setdefault(int(r["DofIds"][start + k]), name)
        return self._ids

    def pose(self, clip: str) -> dict[str, np.ndarray]:
        """{channel: value} of a clip's first key; an animation in a packed form is not read."""
        why = "no such clip"
        for bank, a in self._clips.get(clip.lower(), []):
            c = bank.read(a)
            for g in c.get("Anims") or [c.get("Anim")]:
                x = self.get(g) if g else None
                if x is None:
                    continue
                values = first_key(x)
                if values is None:
                    why = f"kept as {x['_type'] if '_type' in x else 'a packed animation'}"
                    continue
                to = self.get(c.get("ChannelToDofAsset") or x.get("base", {}).get("ChannelToDofAsset") or b"")
                if to is None:
                    continue
                if "DofIds" in to:
                    ids = self.ids()
                    names = [ids.get(int(i), "") for i in to["DofIds"]]
                else:
                    slots = self.slots(c["Target"])
                    names = [slots[i] if i < len(slots) else "" for i in channel_indices(to)]
                return {n: v for n, v in zip(names, values) if n}
        raise UnsupportedFrostbite(f"animation {clip}: {why}")


def bank_skeleton(poses: Poses, name: str) -> tuple[list[str], list[int], dict[str, np.ndarray]]:
    """(joint names, parents, {channel: value} of the rest pose) of the skeleton called `name` (Battlefield 1 keeps
    its soldiers' only here): the joints from its `SkeletonAsset`, the rest pose from the defaults of the rig on it."""
    for bank, a in poses._rigs:
        r = bank.read(a)
        sk = poses.get(r["Skeleton"]) if r.get("Skeleton") else None
        if sk is None or str(sk.get("__name")) != name or not r.get("DefaultVector4Values"):
            continue
        ids = poses.ids()
        rest = {}
        for d in r["DefaultVector4Values"]:
            v = d["Value"]
            rest[ids.get(int(d["DofId"]), "")] = np.array([v["x"], v["y"], v["z"], v["w"]], np.float64)
        for d in r["DefaultVector3Values"]:
            v = d["Value"]
            rest[ids.get(int(d["DofId"]), "")] = np.array([v["x"], v["y"], v["z"]], np.float64)
        rest.pop("", None)
        return [j["JointName"] for j in sk["Joints"]], [int(j["ParentIndex"]) for j in sk["Joints"]], rest
    raise UnsupportedFrostbite(f"no skeleton {name} in the animation banks")


def channel_indices(asset: dict) -> list[int]:
    """The places a Battlefield 4 `ChannelToDofAsset` names: bytes, or two bytes each (`StorageType` 2)."""
    raw = asset["IndexData"]
    if asset.get("StorageType") == 2:
        return np.frombuffer(raw.tobytes(), ">u2").tolist()
    return raw.tolist()


def first_key(x: dict) -> list[np.ndarray] | None:
    """The channel values of an animation's first key, in its channels' order; None for a packed form."""
    if "Data" not in x or "QuatCount" not in x or getattr(x["Data"], "dtype", None) != np.dtype(">f4"):
        return None
    keyed = split(x["Data"], x["QuatCount"], x["Vec3Count"], x["FloatCount"])
    if "ConstData" not in x:
        return keyed
    # Battlefield 1 keeps channels that do not move apart; `MappingIndices` says which channel each value is, the
    # moving ones first (`ChannelIndices` is the same the other way round).
    fixed = split(x["ConstData"], x["ConstQuatCount"], x["ConstVec3Count"], x["ConstFloatCount"])
    if keyed is None or fixed is None:
        return None
    order = x["MappingIndices"].tolist()
    if len(order) != len(keyed) + len(fixed):
        return None
    out: list = [None] * (max(order) + 1 if order else 0)
    for at, v in zip(order, keyed + fixed):
        out[at] = v
    return None if any(v is None for v in out) else out


def split(data: np.ndarray, quats: int, vectors: int, floats: int) -> list[np.ndarray] | None:
    """The first key's quaternions (x, y, z, w), vectors (x, y, z) and floats."""
    if len(data) < 4 * (quats + vectors) + floats:
        return None
    d = data.astype(np.float64)
    four = d[: 4 * (quats + vectors)].reshape(-1, 4)
    tail = d[4 * (quats + vectors) : 4 * (quats + vectors) + floats]
    return [*four[:quats], *four[quats:, :3], *tail.reshape(-1, 1)]


def level_banks(install, level) -> list[AntBank]:
    """The animation banks of an open level that hold anything."""
    out = []
    for name, e in level.res.items():
        if re.search(r"_antstate$", name) and max(e.size, e.original) > 100_000:
            try:
                out.append(AntBank(install.payload(e)))
            except (UnsupportedFrostbite, struct.error, ValueError):
                continue
    return out
