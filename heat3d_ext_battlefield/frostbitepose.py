"""
Battlefield 6's soldier skeleton and the poses its animations hold, from the user's own install (`globals` table).

- `soldier_3p.ske`: the joints - a 24-byte record each (name offset, name hash, parent, ...) and their names.
- `soldier_3p.rig`: every joint's channels (rotation `.q`, offset `.t`, scale `.s`, all relative to the parent) with
  their values in the bind pose, keyed by a 32-bit channel hash. The hashes' names are in the rig's 36 channel sets
  (`.ds` partitions): a set's channels are the next ones of the rig's hash list, in order.
- a pose clip (`p_3p_rifle_stand_idle_01`): one 4-float value per channel, the channels being those of the
  `toolchanneltodofassetdata` partition the clip's own partition refers to.

The frame is the meshes': x left, y up, z forward, metres.
"""

from __future__ import annotations

import re
import struct

import numpy as np

from .frostbite import UnsupportedFrostbite

RIGGING = "animations/glacier/global/rigging/soldier_3p"
CLIPS = "animations/glacier/assets/3p/common/rifle/loco/p_3p_rifle_{}_idle_01"
STANCES = ("stand", "crouch", "prone")


def quat_matrix(q) -> np.ndarray:
    """The 3x3 rotation of a quaternion (x, y, z, w), for column vectors."""
    x, y, z, w = (float(c) for c in q)
    n = x * x + y * y + z * z + w * w
    s = 2.0 / n if n > 1e-12 else 0.0
    return np.array([[1 - s * (y * y + z * z), s * (x * y - z * w), s * (x * z + y * w)],
                     [s * (x * y + z * w), 1 - s * (x * x + z * z), s * (y * z - x * w)],
                     [s * (x * z - y * w), s * (y * z + x * w), 1 - s * (x * x + y * y)]])


def world_matrices(names: list[str], parents, channels: dict) -> np.ndarray:
    """Each joint's matrix in the model frame (n, 4, 4) from its channels (`<joint>.q`, `.t`, `.s`)."""
    out: list[np.ndarray] = []
    for i, n in enumerate(names):
        m = np.eye(4)
        if n + ".q" in channels:
            m[:3, :3] = quat_matrix(channels[n + ".q"])
        if n + ".s" in channels:
            m[:3, :3] = m[:3, :3] * np.asarray(channels[n + ".s"], float)[None, :3]
        if n + ".t" in channels:
            m[:3, 3] = np.asarray(channels[n + ".t"], float)[:3]
        p = int(parents[i])
        out.append(out[p] @ m if 0 <= p < i else m)
    return np.array(out)


def channel_names(blob: bytes) -> list[str]:
    """The channels of a set (`.ds`): a header of eight u32 (.., last index, .., string offset, ..), then 32-byte
    records whose fourth u32 is the name's place in the strings."""
    head = struct.unpack_from("<8I", blob, 0)
    last, strings = head[1], head[4]
    if 32 * (last + 2) > len(blob) or strings >= len(blob):
        raise UnsupportedFrostbite("a channel set does not have the layout known")
    out = []
    for i in range(last + 1):
        (at,) = struct.unpack_from("<I", blob, 32 + 32 * i + 12)
        end = blob.find(b"\0", strings + at)
        out.append(blob[strings + at : end].decode("ascii", "replace"))
    return out


def read_joints(partition) -> tuple[list[str], np.ndarray]:
    """(names, parents) of a skeleton partition."""
    joints, text = partition.arrays[0], partition.arrays[1]
    rec = np.frombuffer(partition.data, "<i4", joints.count * 6, joints.offset).reshape(-1, 6)
    strings = partition.data[text.offset : text.offset + text.count]
    names = [strings[o : strings.index(b"\0", o)].decode("ascii") for o in rec[:, 0].tolist()]
    parents = rec[:, 2].copy()
    if any(p >= i for i, p in enumerate(parents.tolist())):
        raise UnsupportedFrostbite("a joint comes before its parent")
    return names, parents


def rig_values(partition) -> tuple[np.ndarray, list[int], dict[int, np.ndarray]]:
    """(channel hashes, first channel of each set, {hash: value}) of a rig partition: its values are pairs of arrays
    of the same count, the values and then their hashes (single floats, 4-float vectors, quaternions)."""
    d, arrays = partition.data, partition.arrays
    hashes = np.frombuffer(d, "<u4", arrays[1].count, arrays[1].offset)
    starts = np.frombuffer(d, "<u4", arrays[2].count, arrays[2].offset).tolist()
    known = set(hashes.tolist())
    values: dict[int, np.ndarray] = {}
    for a, b in zip(arrays[3:], arrays[4:]):
        if a.count != b.count or not a.count or b.offset + 4 * b.count > len(d):
            continue
        keys = np.frombuffer(d, "<u4", b.count, b.offset)
        width = 4 if b.offset - a.offset >= 16 * a.count else 1
        if a.count < 32 or sum(int(k) in known for k in keys[:32]) < 32:
            continue
        v = np.frombuffer(d, "<f4", a.count * width, a.offset).reshape(-1, width)
        values.update(zip(keys.tolist(), v))
    return hashes, starts, values


def pose_values(res: bytes, channels: int) -> np.ndarray:
    """(n, 4) values of a one-frame pose clip: the fourth u32 is its channel count, the eleventh where they start."""
    head = struct.unpack_from("<12I", res, 0)
    count, at = head[3], head[10]
    if count != channels or at + 16 * count > len(res):
        raise UnsupportedFrostbite(f"a pose clip of {count} channels, {channels} expected")
    return np.frombuffer(res, "<f4", count * 4, at).reshape(-1, 4)


def render_bone_parents(partition) -> list[int]:
    """Each render bone's parent (a joint, or `joints + k` for render bone k), in order: the records of 144 bytes
    (local matrix, model matrix, parent) a mesh's `_renderbonesdata` lists."""
    d = partition.data
    for a in partition.arrays:
        end = a.offset + 144 * a.count
        if not a.count or end > len(d):
            continue
        rec = np.frombuffer(d, "<f4", 36 * a.count, a.offset).reshape(-1, 36)
        rot = rec[:, [16, 17, 18, 20, 21, 22, 24, 25, 26]].reshape(-1, 3, 3)
        with np.errstate(all="ignore"):
            turned = np.abs(rot @ rot.transpose(0, 2, 1) - np.eye(3)).max() < 0.01
        if turned and (rec[:, [3, 7, 11, 15, 19, 23, 27, 31]] == 0).all():
            return np.frombuffer(d, "<u4", 36 * a.count, a.offset).reshape(-1, 36)[:, 32].tolist()
    return []


def render_bone_joints(parents: list[int], joints: int) -> list[int]:
    """Each render bone's joint of the skeleton: up its parents to the first that is one."""
    out = []
    for p in parents:
        steps = 0
        while p >= joints and steps <= len(parents):
            p = parents[p - joints] if p - joints < len(parents) else 0
            steps += 1
        out.append(p if p < joints else 0)
    return out


class Skeleton:
    """The soldier's joints, their bind pose and the game's own rifle poses."""

    def __init__(self, cat):
        from .frostbiteebx import partition_guid, read_partition

        self.cat = cat
        self._read = lambda n: read_partition(cat.read(cat.ebx[n].location), n)
        self._guid = lambda n: partition_guid(cat.read(cat.ebx[n].location))
        self.names, self.parents = read_joints(self._read(RIGGING + ".ske"))
        self.at = {n: i for i, n in enumerate(self.names)}
        rig = self._read(RIGGING + ".rig")
        hashes, starts, values = rig_values(rig)
        sets = {self._guid(n): n for n in cat.ebx if n.endswith(".ds")}
        ends = starts[1:] + [len(hashes)]
        self.channels: dict[int, str] = {}
        first = rig.arrays[0]
        for k, (a, b) in enumerate(zip(starts, ends)):
            kind, i = rig.pointer(first.offset + 8 * k)
            name = sets.get(rig.imports[i][0]) if kind == "import" else None
            if name is None:
                continue
            q = self._read(name)
            chans = channel_names(q.data[q.arrays[0].offset :])
            if len(chans) != b - a:
                raise UnsupportedFrostbite(f"{name}: {len(chans)} channels, {b - a} in the rig")
            for h, c in zip(hashes[a:b].tolist(), chans):
                self.channels.setdefault(h, c)
        self.bind = {}
        for h in hashes.tolist():
            if h in values and h in self.channels:
                self.bind.setdefault(self.channels[h], values[h])
        self.bind_world = world_matrices(self.names, self.parents, self.bind)
        self._tools: dict[bytes, str] | None = None

    def pose(self, clip: str) -> np.ndarray:
        """The joints' matrices in a one-frame pose clip; a joint it does not move keeps its bind pose."""
        q = self._read(clip)
        if self._tools is None:
            self._tools = {self._guid(n): n for n in self.cat.ebx if n.endswith("/toolchanneltodofassetdata")}
        tool = next((self._tools[g] for g, _i in q.imports if g in self._tools), None)
        if tool is None:
            raise UnsupportedFrostbite(f"{clip}: its channel list was not found")
        t = self._read(tool)
        keys = np.frombuffer(t.data, "<u4", t.arrays[0].count, t.arrays[0].offset)
        values = pose_values(self.cat.read(self.cat.res[clip].location), len(keys))
        ch = dict(self.bind)
        ch.update({self.channels[int(k)]: v for k, v in zip(keys, values) if int(k) in self.channels})
        return world_matrices(self.names, self.parents, ch)

    def stance(self, name: str) -> np.ndarray:
        return self.pose(CLIPS.format(name))
