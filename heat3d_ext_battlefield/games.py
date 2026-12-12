"""
Which Battlefield game a folder holds: its title, the folder its levels are
written to, and whether this package has read it on the game's own files.

    describe_install(folder) -> (title, level folder, untested) | None

The level folder is the name 3DHeat files the game's levels under
(`battlefield-4`), and every part a level writes carries it
(`ground:terrain @battlefield-4/MP_Prison`). A game marked untested was
written from public format notes only; a tool can print `UNTESTED_LABEL`
beside its name.

How a game is told
------------------
The recognisers in `RECOGNISERS` are asked in turn; the first that names a
game wins:

0. the Refractor games' archives (`by_refractor`);
1. the game's executable in the folder (`bf3.exe`, `bf4.exe`, ...; the names
   are the ones the games are known to ship, not checked for the untested
   ones);
2. the layout: Bad Company 2's `Dist/win32/levels/<level>/level-00.fbrb` archives;
   Battlefield V's `layout.toc` with a bundle manifest and no superbundle
   tables (`manifest.ManifestInstall`); Battlefield 1's `Patch` beside
   `Data/Win32/installation`; a `Data/cas.cat` (Battlefield 3, Hardline or 4,
   told apart by the folder's name, then by `layout.toc`'s magic: Battlefield
   3's tables are XOR-obfuscated, Battlefield 4's carry an empty key); any
   other `Data/layout.toc` is the binary table form of Battlefield 2042 (a
   folder named so) or Battlefield 6.

Adding a game
-------------
Put a `Game` in `GAMES` and a recogniser - a function taking the folder (a
`Path`) and returning a key of `GAMES` or None - in `RECOGNISERS`, before
any that would claim the folder wrongly, or call `register` from another
module (the Refractor games' recognisers go there).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

#: What a tool prints beside a game no one has tried this package on.
UNTESTED_LABEL = "untested - needs the game installed"


@dataclass(frozen=True)
class Game:
    key: str
    title: str
    #: The folder 3DHeat writes the game's levels to.
    folder: str
    untested: bool
    #: Which reader: "superbundle" (`legacy`), "manifest" (`manifest`),
    #: "binary" (`frostbitebundle`), "fbrb" (`frostbite15`).
    form: str
    #: Executables the game is known to ship, lower case.
    exes: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        return f"{self.title} ({UNTESTED_LABEL})" if self.untested else self.title


GAMES: dict[str, Game] = {
    g.key: g
    for g in (
        Game("bc2", "Battlefield: Bad Company 2", "battlefield-bad-company-2", False, "fbrb", ("bfbc2game.exe",)),
        Game("bf3", "Battlefield 3", "battlefield-3", False, "superbundle", ("bf3.exe",)),
        Game("bf4", "Battlefield 4", "battlefield-4", False, "superbundle", ("bf4.exe", "bf4_x86.exe")),
        Game("bfh", "Battlefield Hardline", "battlefield-hardline", True, "superbundle", ("bfh.exe", "bfh_x86.exe")),
        Game("bf1", "Battlefield 1", "battlefield-1", False, "superbundle", ("bf1.exe", "bf1_trial.exe")),
        Game("bfv", "Battlefield V", "battlefield-v", False, "manifest", ("bfv.exe", "bfv_trial.exe")),
        Game("bf2042", "Battlefield 2042", "battlefield-2042", True, "binary", ("bf2042.exe",)),
        Game("bf6", "Battlefield 6", "battlefield-6", False, "binary", ("bf6.exe", "bf6event.exe")),
        # Refractor: `.rfa` archives (`refractor1`), zip archives (`refractor2`).
        Game("bf1942", "Battlefield 1942", "battlefield-1942", False, "rfa"),
        Game("bfvietnam", "Battlefield Vietnam", "battlefield-vietnam", False, "rfa"),
        Game("bf2", "Battlefield 2", "battlefield-2", False, "zip"),
        Game("bf2142", "Battlefield 2142", "battlefield-2142", False, "zip"),
        Game("heroes", "Battlefield Heroes", "battlefield-heroes", True, "zip"),
    )
}


def _files(folder: Path) -> set[str]:
    try:
        return {p.name.lower() for p in folder.iterdir() if p.is_file()}
    except OSError:
        return set()


def by_executable(folder: Path) -> str | None:
    """The game whose executable is in the folder."""
    names = _files(folder)
    for game in GAMES.values():
        if any(exe in names for exe in game.exes):
            return game.key
    return None


def by_archives(folder: Path) -> str | None:
    """Bad Company 2: level folders of `.fbrb` archives under `Dist/win32/levels` or `Package/levels`."""
    from .frostbite15 import is_bc2_install

    return "bc2" if is_bc2_install(folder) else None


def by_layout(folder: Path) -> str | None:
    """The Frostbite games after Bad Company 2, by what `Data` holds."""
    data = folder / "Data"
    if not (data / "layout.toc").is_file():
        return None
    from .manifest import ManifestInstall

    if ManifestInstall.is_manifest_install(folder):
        try:
            from .legacy import read_toc

            if isinstance(read_toc(data / "layout.toc").get("manifest"), dict):
                return "bfv"
        except Exception:
            pass
    if (folder / "Patch").is_dir() and (data / "Win32" / "installation").is_dir():
        return "bf1"
    name = folder.name.lower()
    if (data / "cas.cat").is_file():
        if "hardline" in name:
            return "bfh"
        if "battlefield 3" in name or name in ("bf3", "battlefield3"):
            return "bf3"
        if "battlefield 4" in name or name in ("bf4", "battlefield4"):
            return "bf4"
        try:
            with open(data / "layout.toc", "rb") as handle:
                head = handle.read(4)
        except OSError:
            head = b""
        # Battlefield 3's tables are XOR-obfuscated; Battlefield 4's carry an
        # empty key (`frostbite`).
        return "bf3" if head in (b"\x00\xd1\xce\x00", b"\x00\xd1\xce\x01") else "bf4"
    if "2042" in name:
        return "bf2042"
    return "bf6"


def by_refractor(folder: Path) -> str | None:
    """The Refractor games: `Mods/<mod>/Archives/*.rfa` (1942, Vietnam) or `mods/<mod>/` with zip archives (2, 2142, Heroes)."""
    from .frostbite import UnsupportedFrostbite
    from .refractor1 import Refractor1Install
    from .refractor2 import Refractor2Install

    for reader in (Refractor1Install, Refractor2Install):
        try:
            return reader(folder).game
        except (UnsupportedFrostbite, OSError):
            continue
    return None


#: Asked in order; the first to name a game wins. See "Adding a game". The Refractor games are asked
#: first: their folders hold no Frostbite tables, and Battlefield 2's executable shares no name with the rest.
RECOGNISERS: list[Callable[[Path], str | None]] = [by_refractor, by_executable, by_archives, by_layout]


def register(recogniser: Callable[[Path], str | None], game: Game | None = None, first: bool = True) -> None:
    """Add a recogniser (and the game it names), asked before the others unless `first` is False."""
    if game is not None:
        GAMES[game.key] = game
    if recogniser not in RECOGNISERS:
        RECOGNISERS.insert(0, recogniser) if first else RECOGNISERS.append(recogniser)


def identify(folder: str | Path) -> Game | None:
    """The game in `folder` (the game's own folder, the one holding `Data` or `Levels`), or None."""
    folder = Path(folder)
    if not folder.is_dir():
        return None
    for recogniser in RECOGNISERS:
        key = recogniser(folder)
        if key is not None and key in GAMES:
            return GAMES[key]
    return None


def describe_install(folder: str | Path) -> tuple[str, str, bool] | None:
    """(title, level folder name, untested) of the game in `folder`, or None when it is none this package knows."""
    game = identify(folder)
    return None if game is None else (game.title, game.folder, game.untested)
