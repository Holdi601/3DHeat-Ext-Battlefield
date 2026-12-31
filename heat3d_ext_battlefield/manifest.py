"""
Battlefield V: the superbundle manifest in place of `.toc` and `.sb` files.

Battlefield V ships no superbundle files. `Data/layout.toc` (the signed tree
`legacy.read_toc` reads) names the superbundles and the install packages, and
its `manifest` entry points into one `cas_NN.cas` blob where the table of every
bundle is kept::

    manifest        file word, offset, size (in layout.toc)
    file word       bits 12 and up: the install package (its index in
                    `installManifest.installChunks`), bits 0-7: the blob,
                    counted from 0 (`cas_01.cas` is 0); bits 8-11 unused

The table, little-endian::

    u32 file count, bundle count, chunk count
    files           16 bytes each: file word, offset, size, zero
    bundles         20 bytes each: the hash of the bundle's name, the index
                    of its first file, its file count, eight zero bytes
    chunks          20 bytes each: the chunk's GUID, the index of its file

A bundle's name hash is `legacyebx.name_hash` of the name in lower case
(`win32/levels/mp/mp_arras/mp_arras`). Its first file is the bundle itself in
the binary form `legacy.read_flat_bundle` reads (a big-endian header, a SHA-1
per entry, the ebx, res and chunk entries, then the chunks' metadata tree at
the header's metadata offset; the chunk GUIDs with their first three fields
big-endian, see `guid_le`); the files after it hold the entries' payloads,
each file a run of payloads that follow each other in one blob. Each entry's
SHA-1 is in the package's `cas.cat`, so the payloads are read the way the
other Battlefield 1 era games read them, by hash.

The partitions are the self-describing form `legacyebx` reads (magic
0x0FB2D1CE), and the payloads Zstandard blocks or stored ones.

The manifest does not say which bundles make up a level. A level is its own
bundle (named like its superbundle) and the sub-level bundles its partitions
name, found as the game finds them: by the bundle names (`BundleName`) in the
level's partitions, read in turn from each bundle found.
"""

from __future__ import annotations

import re
import struct
from pathlib import Path

import numpy as np

from .frostbite import UnsupportedFrostbite
from .legacy import LegacyEntry, LegacyInstall, LegacyLevel, read_toc, read_tree
from .legacyebx import name_hash

BFV = "bfv"

#: Superbundle folders whose levels are other cuts of a map listed already
#: (weekly modes, the other factions' copies).
VARIANT_FOLDERS = ("weeklyexperiences", "factionswap")

_STRING = re.compile(rb"[A-Za-z0-9_/\-\.]{4,200}\x00")


def parse_manifest(data: bytes):
    """(files as an (n, 4) u32 array, bundles {hash: (first, count)}, chunks {guid: file index})."""
    if len(data) < 12:
        raise UnsupportedFrostbite("the bundle manifest is too short")
    n_files, n_bundles, n_chunks = struct.unpack_from("<3I", data, 0)
    need = 12 + 16 * n_files + 20 * n_bundles + 20 * n_chunks
    if need != len(data):
        raise UnsupportedFrostbite(f"the bundle manifest holds {len(data)} bytes where its counts need {need}")
    files = np.frombuffer(data, "<u4", 4 * n_files, 12).reshape(n_files, 4)
    at = 12 + 16 * n_files
    rows = np.frombuffer(data, "<u4", 5 * n_bundles, at).reshape(n_bundles, 5)
    bundles: dict[int, tuple[int, int]] = {}
    for h, first, count, _a, _b in rows.tolist():
        if first + count > n_files:
            raise UnsupportedFrostbite("a bundle of the manifest points past its file list")
        bundles.setdefault(h, (first, count))
    at += 20 * n_bundles
    raw = np.frombuffer(data, np.uint8, 20 * n_chunks, at).reshape(n_chunks, 20)
    index = raw[:, 16:].copy().view("<u4").ravel()
    chunks = {bytes(raw[i, :16]): int(index[i]) for i in range(n_chunks)}
    return files, bundles, chunks


def guid_le(raw: bytes) -> bytes:
    """
    A GUID of a bundle's chunk list in the byte order the rest of the game
    stores GUIDs in: the list keeps the first three fields (4, 2 and 2 bytes)
    big-endian, a mesh or a terrain tree names the chunk with them
    little-endian.
    """
    return raw[3::-1] + raw[5:3:-1] + raw[7:5:-1] + raw[8:16]


def parse_bundle(sb: bytes, bundle: str = "") -> list[LegacyEntry]:
    """
    A binary bundle's entries, with their SHA-1s: ebx (`res_type` -1), res,
    and chunks named `chunk:<guid>` (with `first_mip` from the metadata tree).
    """
    size, _magic = struct.unpack_from(">II", sb, 0)
    if size + 4 > len(sb):
        raise UnsupportedFrostbite(f"bundle {bundle}: its header says {size} bytes, the file has {len(sb)}")
    head = 4
    total, n_ebx, n_res, n_chunks, names, meta, meta_size = struct.unpack_from(">7I", sb, head + 4)
    if total != n_ebx + n_res + n_chunks:
        raise UnsupportedFrostbite(f"bundle {bundle}: {total} hashes for {n_ebx + n_res + n_chunks} entries")
    hashes = [sb[head + 32 + 20 * i : head + 52 + 20 * i] for i in range(total)]
    p = head + 32 + 20 * total

    def name(offset: int) -> str:
        start = head + names + offset
        return sb[start : sb.index(b"\x00", start)].decode("utf-8", "replace").lower()

    entries: list[LegacyEntry] = []
    for i in range(n_ebx + n_res):
        offset, original = struct.unpack_from(">II", sb, p)
        entries.append(LegacyEntry(name(offset), hashes[i], original=original,
                                   res_type=-1 if i < n_ebx else 0, bundle=bundle))
        p += 8
    for entry in entries[n_ebx:]:
        entry.res_type = struct.unpack_from(">I", sb, p)[0]
        p += 4
    for entry in entries[n_ebx:]:
        entry.res_meta = sb[p : p + 16]
        p += 16
    p += 8 * n_res
    metas = []
    if n_chunks and meta_size:
        try:
            tree = read_tree(sb, head + meta, f"bundle {bundle} chunk metadata")
            metas = tree if isinstance(tree, list) else []
        except (UnsupportedFrostbite, struct.error, IndexError):
            metas = []
    for k in range(n_chunks):
        guid = guid_le(sb[p : p + 16])
        logical_offset, logical_size = struct.unpack_from(">II", sb, p + 16)
        entry = LegacyEntry("chunk:" + guid.hex(), hashes[n_ebx + n_res + k], original=logical_size,
                            logical_offset=logical_offset, logical_size=logical_size, bundle=bundle)
        item = metas[k].get("meta") if k < len(metas) and isinstance(metas[k], dict) else None
        if isinstance(item, dict) and "firstMip" in item:
            entry.first_mip = int(item["firstMip"])
        entries.append(entry)
        p += 24
    return entries


class ManifestInstall(LegacyInstall):
    """A Battlefield V install: `Data/layout.toc`, its manifest and the packages' blobs."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        data = self.root / "Data"
        layout_path = data / "layout.toc"
        if not layout_path.is_file():
            raise UnsupportedFrostbite(f"no Data\\layout.toc in {self.root}")
        layout = read_toc(layout_path)
        manifest = layout.get("manifest") if isinstance(layout, dict) else None
        if not isinstance(manifest, dict) or "file" not in manifest:
            raise UnsupportedFrostbite(f"{self.root}: layout.toc has no bundle manifest")
        self.generation = BFV
        self.layers = [data]
        chunks = (layout.get("installManifest") or {}).get("installChunks") or []
        self.packages = [str(c.get("name", "")) for c in chunks]
        self.superbundles = [str(s.get("name", "")) for s in layout.get("superBundles") or []]
        raw = self._read(int(manifest["file"]) & 0xFFFFFFFF, int(manifest["offset"]), int(manifest["size"]))
        self.files, self.bundles, self.chunk_files = parse_manifest(raw)
        self._store = None
        self._all_chunks = None
        self._bundle_cache: dict[int, list[LegacyEntry]] = {}
        self._terrain_chunk_table = ManifestChunks(self)

    @staticmethod
    def is_manifest_install(root: str | Path) -> bool:
        data = Path(root) / "Data"
        return (data / "layout.toc").is_file() and not any((data / "Win32").glob("*.toc")) \
            and (data / "Win32" / "installation").is_dir() and not (Path(root) / "Patch").is_dir()

    # -- blobs ---------------------------------------------------------------

    def cas_file(self, word: int) -> Path:
        package, blob = word >> 12, word & 0xFF
        if word & 0xF00:
            raise UnsupportedFrostbite(f"file word 0x{word:X}: bits 8-11 are set, which no install seen uses")
        if package >= len(self.packages):
            raise UnsupportedFrostbite(f"file word 0x{word:X} names install package {package}, of {len(self.packages)}")
        return self.root / "Data" / "Win32" / self.packages[package] / f"cas_{blob + 1:02d}.cas"

    def _read(self, word: int, offset: int, size: int) -> bytes:
        path = self.cas_file(word)
        with open(path, "rb") as handle:
            handle.seek(offset)
            data = handle.read(size)
        if len(data) != size:
            raise UnsupportedFrostbite(f"{path.name} ends before {offset + size}")
        return data

    def file_entry(self, index: int, name: str = "") -> LegacyEntry:
        """A manifest file as an entry read by its byte range."""
        word, offset, size, _zero = (int(v) for v in self.files[index])
        return LegacyEntry(name, None, size=size, span=(self.cas_file(word), offset, offset + size))

    # -- bundles -------------------------------------------------------------

    def has_bundle(self, name: str) -> bool:
        return name_hash(name.lower().encode()) in self.bundles

    def bundle_entries(self, name: str) -> list[LegacyEntry]:
        h = name_hash(name.lower().encode())
        if h not in self._bundle_cache:
            first, _count = self.bundles[h]
            word, offset, size, _zero = (int(v) for v in self.files[first])
            self._bundle_cache[h] = parse_bundle(self._read(word, offset, size), name.lower())
        return self._bundle_cache[h]

    def bundles_by_size(self):
        """Each bundle's entries, the largest bundle first, as a call that reads them (not kept)."""
        def entries(first: int) -> list[LegacyEntry]:
            word, offset, size, _zero = (int(v) for v in self.files[first])
            return parse_bundle(self._read(word, offset, size), "shared")

        for first in sorted((f for f, _count in self.bundles.values()), key=lambda f: -int(self.files[f][2])):
            yield lambda first=first: entries(first)

    # -- levels --------------------------------------------------------------

    def level_tocs(self) -> dict[str, list[Path]]:
        """Every level superbundle, by level name; the paths are where a `.toc` would be (none is on disk)."""
        found: dict[str, list[Path]] = {}
        for sb in self.superbundles:
            parts = [p.lower() for p in sb.split("/")]
            if "levels" not in parts[:-1] and not any(f in parts for f in VARIANT_FOLDERS):
                continue
            if not self.has_bundle(sb):
                continue
            found.setdefault(parts[-1], []).append(self.root / "Data" / (sb + ".toc"))
        return found

    def multiplayer_levels(self) -> dict[str, list[Path]]:
        """Levels under an `mp` folder or named `mp_`, and Firestorm's `dk_`; weekly and faction copies left out."""
        out = {}
        for name, tocs in self.level_tocs().items():
            parts = [p.lower() for p in tocs[0].parts]
            if any(f in parts for f in VARIANT_FOLDERS) or "sp" in parts or "coop" in parts:
                continue
            if name.startswith(("sp_", "coop_", "frontend", "onboard")):
                continue
            if "mp" in parts or name.startswith(("mp_", "dk_")):
                out[name] = tocs
        return out

    def _superbundle(self, name: str) -> str:
        tocs = self.level_tocs().get(name.lower())
        if not tocs:
            raise UnsupportedFrostbite(f"no level called {name!r}")
        rel = tocs[0].relative_to(self.root / "Data")
        return "/".join(rel.with_suffix("").parts)

    def open_level(self, name: str) -> LegacyLevel:
        sb = self._superbundle(name)
        level = LegacyLevel(sb.rsplit("/", 1)[-1], self.root / "Data" / (sb + ".toc"))
        folder = sb.lower().rsplit("/", 1)[0] + "/"
        queue = [sb.lower()]
        seen: set[str] = set()
        while queue:
            bundle = queue.pop(0)
            if bundle in seen or not self.has_bundle(bundle):
                continue
            seen.add(bundle)
            entries = self.bundle_entries(bundle)
            level.bundles.append(bundle)
            for entry in entries:
                if entry.res_type == -1:
                    level.ebx.setdefault(entry.name, entry)
                elif entry.name.startswith("chunk:"):
                    level.chunks.setdefault(bytes.fromhex(entry.name[6:]), entry)
                else:
                    level.res.setdefault(entry.name, entry)
            # Sub-level bundles: names in this bundle's partitions under the level's folder.
            stem = folder[len("win32/"):] if folder.startswith("win32/") else folder
            for entry in entries:
                if entry.res_type != -1 or not entry.name.startswith(stem):
                    continue
                try:
                    payload = self.payload(entry)
                except (UnsupportedFrostbite, OSError, ValueError, struct.error):
                    continue
                for match in _STRING.findall(payload):
                    text = match[:-1].decode("ascii", "replace").lower()
                    if text.startswith(stem):
                        candidate = "win32/" + text
                        if candidate not in seen and self.has_bundle(candidate):
                            queue.append(candidate)
        return level

    # -- chunks ----------------------------------------------------------------

    def any_chunk(self, guid: bytes) -> LegacyEntry | None:
        """A chunk the manifest lists (the install's shared chunks), read by its byte range."""
        index = self.chunk_files.get(guid)
        if index is None:
            return None
        return self.file_entry(index, "chunk:" + guid.hex())


class ManifestChunks:
    """The terrain reader's chunk table (`legacyterrain.ChunkTable`'s two calls), from the manifest."""

    def __init__(self, install: ManifestInstall):
        self.install = install

    def __contains__(self, guid: bytes) -> bool:
        return guid in self.install.chunk_files

    def get(self, guid: bytes) -> bytes | None:
        entry = self.install.any_chunk(guid)
        return self.install.payload(entry) if entry is not None else None
