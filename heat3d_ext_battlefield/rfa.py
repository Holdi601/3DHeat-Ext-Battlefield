"""
Refractor 1 archives (`.rfa`): Battlefield 1942 and Battlefield Vietnam.

The layout, little-endian, as read off Battlefield Vietnam's archives and as
the public format notes of the Battlefield 1942 modding community describe it::

    u32             where the directory starts
    ...             the files' data
    directory       u32 count, then per file:
                        u32 name length, the name (`bf1942/levels/Wake/Init.con`)
                        u32 stored size, u32 size, u32 offset,
                        u32 0, u32 0, u32 (a stamp; not read)

A file whose stored size equals its size is stored as it is. Any other is in
LZO1X segments at its offset: u32 segment count, then per segment u32 stored
size, u32 size, u32 where its stored bytes start (counted from the end of
the headers), and after those headers the segments' bytes, one after the
other. The segments decode to the file in order (32 KiB each but the last).
The stored size of the file counts the headers too, and each segment starts
where the one before it ends: the checks that the layout is right.

Patches ship as further archives of the same folder (`Hue_001.rfa`); a file
in a later one replaces the same file in the earlier ones. Names compare
without case, with `/` between folders.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

from .frostbite import UnsupportedFrostbite


class RfaError(UnsupportedFrostbite):
    pass


# ---------------------------------------------------------------------------
# LZO1X


def lzo1x_decompress(src: bytes, size: int) -> bytes:
    """
    An LZO1X stream decoded to `size` bytes.

    The stream is a series of instructions, each a byte whose top bits say
    what it is; `state` is the number of literals the last instruction
    copied (4 standing for "four or more"):

        0-15    state 0: a literal run of 3 + n bytes (n = 0: 18 + a zero-extended count)
                state 1-3: a 2-byte match, distance (next << 2) + (b >> 2 & 3) + 1
                state 4: a 3-byte match, distance (next << 2) + (b >> 2 & 3) + 2049
        16-31   a match of 2 + (b & 7) (0: 9 + extended), distance
                16384 + ((b & 8) << 11) + (word >> 2); distance 16384 ends the stream
        32-63   a match of 2 + (b & 31) (0: 33 + extended), distance (word >> 2) + 1
        64-127  a match of 3 + (b >> 5 & 1), distance (next << 3) + (b >> 2 & 7) + 1
        128-255 a match of 5 + (b >> 5 & 3), distance (next << 3) + (b >> 2 & 7) + 1

    Every match ends with 0 to 3 literals: the low two bits of its last
    distance byte (`word & 3`) or of the instruction (`b & 3`). A first byte
    over 17 is a literal run of `b - 17` bytes.
    """
    out = bytearray()
    ip = 0
    n = len(src)
    state = 0

    def extended(base: int) -> int:
        nonlocal ip
        zeros = 0
        while src[ip] == 0:
            zeros += 1
            ip += 1
        value = base + 255 * zeros + src[ip]
        ip += 1
        return value

    def copy_match(distance: int, length: int) -> None:
        start = len(out) - distance
        if start < 0:
            raise RfaError("an LZO1X match reaches before the start of the output")
        if distance >= length:
            out.extend(out[start : start + length])
        else:
            for k in range(length):
                out.append(out[start + k])

    if n and src[0] > 17:
        t = src[0] - 17
        out += src[1 : 1 + t]
        ip = 1 + t
        state = 4 if t >= 4 else t
    while ip < n:
        b = src[ip]
        ip += 1
        if b < 16:
            if state == 0:
                length = extended(18) if b == 0 else 3 + b
                out += src[ip : ip + length]
                ip += length
                state = 4
                continue
            nxt = src[ip]
            ip += 1
            if state == 4:
                copy_match((nxt << 2) + (b >> 2) + 2049, 3)
            else:
                copy_match((nxt << 2) + (b >> 2) + 1, 2)
            trail = b & 3
        elif b < 32:
            length = extended(9) if b & 7 == 0 else 2 + (b & 7)
            word = src[ip] | src[ip + 1] << 8
            ip += 2
            distance = 16384 + ((b & 8) << 11) + (word >> 2)
            if distance == 16384:
                break
            copy_match(distance, length)
            trail = word & 3
        elif b < 64:
            length = extended(33) if b & 31 == 0 else 2 + (b & 31)
            word = src[ip] | src[ip + 1] << 8
            ip += 2
            copy_match((word >> 2) + 1, length)
            trail = word & 3
        else:
            nxt = src[ip]
            ip += 1
            length = 3 + (b >> 5 & 1) if b < 128 else 5 + (b >> 5 & 3)
            copy_match((nxt << 3) + (b >> 2 & 7) + 1, length)
            trail = b & 3
        if trail:
            out += src[ip : ip + trail]
            ip += trail
        state = trail
    if len(out) != size:
        raise RfaError(f"LZO1X stream gave {len(out)} bytes, not {size}")
    return bytes(out)


def lzo1x_store(data: bytes) -> bytes:
    """`data` as an LZO1X stream of literals only (one run, then the end marker): what tests build archives with."""
    out = bytearray()
    if not data:
        return bytes([17, 0, 0])
    if len(data) <= 238:
        out.append(17 + len(data))
    else:
        rest = len(data) - 18
        out.append(0)
        while rest > 255:
            out.append(0)
            rest -= 255
        out.append(rest)
    out += data
    out += bytes([17, 0, 0])
    return bytes(out)


# ---------------------------------------------------------------------------
# Archives


@dataclass
class RfaEntry:
    name: str
    stored: int
    size: int
    offset: int
    archive: Path


def read_directory(path: Path) -> list[RfaEntry]:
    data = Path(path).read_bytes()
    return parse_directory(data, Path(path))


def parse_directory(data: bytes, path: Path) -> list[RfaEntry]:
    if len(data) < 8:
        raise RfaError(f"{path.name}: too short for an archive")
    (at,) = struct.unpack_from("<I", data, 0)
    if not 4 <= at <= len(data) - 4:
        raise RfaError(f"{path.name}: the directory offset {at} is outside the file")
    (count,) = struct.unpack_from("<I", data, at)
    p = at + 4
    entries = []
    for _ in range(count):
        (length,) = struct.unpack_from("<I", data, p)
        if length > 1024 or p + 4 + length + 24 > len(data):
            raise RfaError(f"{path.name}: a directory entry runs past the file")
        name = data[p + 4 : p + 4 + length].decode("latin-1").replace("\\", "/")
        p += 4 + length
        stored, size, offset, _a, _b, _stamp = struct.unpack_from("<6I", data, p)
        p += 24
        if offset + stored > at:
            raise RfaError(f"{path.name}: {name} runs into the directory")
        entries.append(RfaEntry(name, stored, size, offset, path))
    return entries


def read_entry(entry: RfaEntry, handle=None) -> bytes:
    own = handle is None
    if own:
        handle = open(entry.archive, "rb")
    try:
        handle.seek(entry.offset)
        raw = handle.read(entry.stored)
    finally:
        if own:
            handle.close()
    if len(raw) != entry.stored:
        raise RfaError(f"{entry.archive.name}: {entry.name} ends early")
    if entry.stored == entry.size:
        return raw
    (segments,) = struct.unpack_from("<I", raw, 0)
    heads = [struct.unpack_from("<3I", raw, 4 + 12 * i) for i in range(segments)]
    at = 4 + 12 * segments
    if at + sum(h[0] for h in heads) != entry.stored:
        raise RfaError(f"{entry.archive.name}: {entry.name}: the segments do not fill its stored size")
    out = bytearray()
    start = at
    for stored, size, offset in heads:
        if start + offset != at:
            raise RfaError(f"{entry.archive.name}: {entry.name}: a segment does not start where the last one ends")
        out += lzo1x_decompress(raw[at : at + stored], size)
        at += stored
    if len(out) != entry.size:
        raise RfaError(f"{entry.archive.name}: {entry.name}: the segments give {len(out)} bytes, not {entry.size}")
    return bytes(out)


def build_archive(files: dict[str, bytes], compress: bool = True) -> bytes:
    """An archive of `files` (name -> bytes), each one LZO1X segment of literals, or stored: for tests."""
    body = bytearray(b"\0\0\0\0")
    rows = []
    for name, data in files.items():
        offset = len(body)
        if compress and data:
            stream = lzo1x_store(data)
            blob = struct.pack("<4I", 1, len(stream), len(data), 0) + stream
        else:
            blob = data
        body += blob
        rows.append((name, len(blob), len(data), offset))
    directory = bytearray(struct.pack("<I", len(rows)))
    for name, stored, size, offset in rows:
        raw = name.encode("latin-1")
        directory += struct.pack("<I", len(raw)) + raw + struct.pack("<6I", stored, size, offset, 0, 0, 0)
    struct.pack_into("<I", body, 0, len(body))
    return bytes(body + directory)


class ArchiveSet:
    """
    The files of several archives as one tree: later archives win (patches
    `_001` after their base), names without case. `prefix` is cut from the
    front of every name (`bfvietnam/`), so a mod's files are addressed as the
    game's scripts address them.
    """

    def __init__(self, archives: list[Path] | None = None):
        self.files: dict[str, RfaEntry | tuple[Path, str]] = {}
        for archive in archives or []:
            self.add(archive)

    def add(self, archive: Path) -> None:
        for entry in read_directory(archive):
            self.files[entry.name.lower()] = entry

    def add_loose(self, root: Path) -> None:
        """Files on disk under `root` (an unpacked mod), by their path below it."""
        for path in root.rglob("*"):
            if path.is_file():
                self.files[path.relative_to(root).as_posix().lower()] = (path, "")

    def __contains__(self, name: str) -> bool:
        return name.lower().replace("\\", "/") in self.files

    def read(self, name: str) -> bytes:
        item = self.files.get(name.lower().replace("\\", "/"))
        if item is None:
            raise RfaError(f"{name} is in none of the archives")
        if isinstance(item, tuple):
            return item[0].read_bytes()
        return read_entry(item)

    def names(self, prefix: str = "") -> list[str]:
        prefix = prefix.lower()
        return sorted(n for n in self.files if n.startswith(prefix))
