---
title: Home
nav_order: 1
---

# 3DHeat Battlefield

**What is it?** This tool turns a Battlefield 6 level, read from **your own
install**, into a 3D level - a model of the map you can fly over - for the
[3DHeat](https://github.com/Holdi601/3DHeat) viewer
([documentation](https://holdi601.github.io/3DHeat/)): the ground, every
building, rock, tree and fence the level places, on request with their colours
and the surfaces soldiers can walk on.

**Why would I use it?** So heat from your Battlefield 6 matches has the ground
and the buildings under it, in the game's own coordinates: no placing or
scaling in the viewer.

**Example:** `heat3d-battlefield-maps level <level> -o level.glb` -> `level.glb`,
a few hundred MB for a whole level. (*Frostbite* is the engine Battlefield is
made with.)

## The standalone program (no Python needed)

Each [release](https://github.com/Holdi601/3DHeat-Ext-Battlefield/releases/latest)
has a ready-to-run program for Windows
(`heat3d-battlefield-<version>-windows-x64.zip`), with a `SHA256SUMS` file to
check the download. Unpack it anywhere and start `heat3d-battlefield`.

Started without arguments it opens a window that:

- finds your Battlefield 6, Battlefield 4 and Battlefield 1 installs (the
  Steam libraries and the EA app's, Origin's and Epic's folders), or lets you
  choose each one's folder;
- says what is missing: a game, the Oodle library Battlefield 6 levels need
  (it comes from your own Battlefield 6 install), free disk space;
- lists each game's levels as new, changed by a game update, extracted by an
  older version, or up to date, and extracts the ones you pick, one at a
  time, into the 3DHeat levels folder (`HEAT3D_LEVELS`, by default
  `%LOCALAPPDATA%\3DHeat\levels`), under `battlefield-6/`, `battlefield-4/`
  and `battlefield-1/`, where the viewer finds them: each level's `.glb` and
  its game modes' layouts (flat colours; for colour maps use `level` with
  `--textures`);
- checks for updates and asks before installing one, unless you tick
  *Update automatically*.

A level a game update adds or changes is found the next time: each extracted
level is recorded in `<levels>/<game>/.heat3d-extract.json` with the version
that extracted it, the game's build and the size and SHA-256 of the tables it
was read from.

The same program runs every command below:
`heat3d-battlefield heat3d-battlefield-maps levels`,
`heat3d-battlefield heat3d-battlefield-maps level <level> -o <file>`. For
scripts: `heat3d-battlefield status --json` reports the levels' state,
`heat3d-battlefield extract --new` (or `--game bf4 --new`) extracts only the
new ones and `heat3d-battlefield --check --json` says what is found and
missing. The 3DHeat app's Extractors panel installs, updates and starts it
for you. `python -m heat3d_ext_battlefield.standalone_spec` opens the same
window from the source.

The window walks through four steps (find the game, choose, work, done) in the 3DHeat look, dark or light. On Windows the program opens only its window, with no console window; in a terminal it prints as usual, and `heat3d-battlefield-cli.cmd` in the same folder makes the terminal wait for it and pass on its exit code.

## Quick start (Python)

You need Windows, Python 3.10 or later ("Add python.exe to PATH" ticked in its
installer), the game installed and about 130 MB of disk space a level; no Git.
New to the command line? Read [Before you start](before-you-start.md) first.

```bash
python -m pip install https://github.com/Holdi601/3DHeat-Ext-Battlefield/archive/refs/tags/v0.2.0.zip
heat3d-battlefield-maps levels --game "C:\Program Files\EA Games\Battlefield 4"                 # its levels
heat3d-battlefield-maps level MP_Prison --game "C:\Program Files\EA Games\Battlefield 4" -o levels
heat3d-battlefield-maps level all --game "C:\Program Files\EA Games\Battlefield 1" -o levels\bf1
heat3d-battlefield-maps levels                                                                   # Battlefield 6, found by itself
heat3d-battlefield-maps level <level> -o levels --textures --ground-texture                       # a Battlefield 6 level, with colour
```

Battlefield 4 and 1 need their folder with `--game` (the EA app installs them
under `C:\Program Files\EA Games\`, Steam under `...\steamapps\common\`).
`levels` starts with a line like `34 multiplayer levels in <folder>` and lists
one level per line; `level` ends with `-> levels\MP_Prison.glb (133 MB, 37 s)`.
A Battlefield 4 or 1 level takes 20 to 60 seconds, a large one a few minutes;
`all` writes every multiplayer level, roughly 4 to 5 GB.

Then open the `.glb` in the [3DHeat viewer](https://github.com/Holdi601/3DHeat#quick-start):
download it (**Code -> Download ZIP**, unpack), double-click `start.bat` (it
offers to install Node.js when it is missing and opens `http://127.0.0.1:5273`),
then **Background / level -> 3D model...** and pick the file
([loading a level](https://holdi601.github.io/3DHeat/levels.html)). The level
stays on your machine.

When a new release is out, the tool says so when it starts, shows its notes
and asks: update now, later, or skip this version. It updates without asking
only when you chose that: `--auto-update` (this run), the standalone window's
*Update automatically*, or `HEAT3D_AUTO_UPDATE=1`.

Each game reader is its own small project with its own licence file, releases
and issue tracker, so it can be installed, updated, maintained - or withdrawn
on a rights holder's request - on its own, without affecting the viewer or the
other tools.

## Pages

| Page | What it covers |
|---|---|
| [Before you start](before-you-start.md) | Python, GameFiles, a terminal, a first run |
| [Battlefield 6 levels: levels and level](level-battlefield.md) | listing the levels, every option of an export, its parts, the sizes to expect |
| [Battlefield V, 4 and 1 levels](level-battlefield-older.md) | the multiplayer levels of the older Frostbite games, from a folder you give: options, parts, how the viewer matches them, how they are read; Battlefield 3, Hardline, 2042 and Bad Company 2 (untested) |
| [Battlefield 1942, Vietnam, 2 and 2142 levels](level-battlefield-refractor.md) | the Refractor games' levels: options, parts, how they are read; Battlefield Heroes (untested) |
| [Game-mode layouts: layouts](layouts.md) | each game mode's capture points, objectives, combat areas and spawns of a Battlefield 6, 4 or 1 level, for the viewer to draw on the level |
| [Identifying a file: identify](identify.md) | whether a file is a Frostbite table of contents, and what it holds |
| [Frostbite](reader-frostbite.md) | how the tables, bundles, meshes, terrain and textures are read, and how each was checked |
| [Terms and licence](terms.md) | EA's game, Oodle, the sources, a project of its own |
| [Command reference](cli-reference.md) | every option, generated from the code |
| [Maintaining these docs](maintaining.md) | the release checklist |

## Related

- The 3DHeat viewer: [github.com/Holdi601/3DHeat](https://github.com/Holdi601/3DHeat),
  documentation at [holdi601.github.io/3DHeat](https://holdi601.github.io/3DHeat/).
- [3DHeat GameFiles](https://holdi601.github.io/3DHeat-GameFiles/): the engine
  readers and the glTF writer this tool builds on; its `levels`, `level` and
  `identify` run this tool when it is installed.

## The 3DHeat tools

| Tool | What it does | Code | Docs |
|---|---|---|---|
| 3DHeat viewer | shows the data: heatmaps, race analysis, match review | [3DHeat](https://github.com/Holdi601/3DHeat) | [docs](https://holdi601.github.io/3DHeat/) |
| GameFiles | levels and courses from a game's own files | [3DHeat-GameFiles](https://github.com/Holdi601/3DHeat-GameFiles) | [docs](https://holdi601.github.io/3DHeat-GameFiles/) |
| GameCapture | lap telemetry, and levels rebuilt from gameplay video | [3DHeat-GameCapture](https://github.com/Holdi601/3DHeat-GameCapture) | [docs](https://holdi601.github.io/3DHeat-GameCapture/) |
| Unreal Exporter | an Unreal Editor plugin: a level as one `.glb` | [3DHeat-UnrealExporter](https://github.com/Holdi601/3DHeat-UnrealExporter) | [docs](https://holdi601.github.io/3DHeat-UnrealExporter/) |
| CS2 | Counter-Strike 2 demos and maps | [3DHeat-CS2](https://github.com/Holdi601/3DHeat-CS2) | [docs](https://holdi601.github.io/3DHeat-CS2/) |
| Watcher | records what games publish while you play | [3DHeat-Watcher](https://github.com/Holdi601/3DHeat-Watcher) | [docs](https://holdi601.github.io/3DHeat-Watcher/) |
| Ext-WarThunder | War Thunder replays | [3DHeat-Ext-WarThunder](https://github.com/Holdi601/3DHeat-Ext-WarThunder) | [docs](https://holdi601.github.io/3DHeat-Ext-WarThunder/) |
| Ext-WoT | World of Tanks replays | [3DHeat-Ext-WoT](https://github.com/Holdi601/3DHeat-Ext-WoT) | [docs](https://holdi601.github.io/3DHeat-Ext-WoT/) |
| Ext-WoWs | World of Warships replays | [3DHeat-Ext-WoWs](https://github.com/Holdi601/3DHeat-Ext-WoWs) | [docs](https://holdi601.github.io/3DHeat-Ext-WoWs/) |
| Ext-Squad | Squad server demos | [3DHeat-Ext-Squad](https://github.com/Holdi601/3DHeat-Ext-Squad) | [docs](https://holdi601.github.io/3DHeat-Ext-Squad/) |
| Ext-DCS | DCS World maps as 3D levels | [3DHeat-Ext-DCS](https://github.com/Holdi601/3DHeat-Ext-DCS) | [docs](https://holdi601.github.io/3DHeat-Ext-DCS/) |
| Ext-IL2 | IL-2 Sturmovik maps as 3D levels | [3DHeat-Ext-IL2](https://github.com/Holdi601/3DHeat-Ext-IL2) | [docs](https://holdi601.github.io/3DHeat-Ext-IL2/) |
| Ext-Dota | the Dota 2 map as a 3D level | [3DHeat-Ext-Dota](https://github.com/Holdi601/3DHeat-Ext-Dota) | [docs](https://holdi601.github.io/3DHeat-Ext-Dota/) |
| Ext-DotaReplay | Dota 2 replays as tables | [3DHeat-Ext-DotaReplay](https://github.com/Holdi601/3DHeat-Ext-DotaReplay) | [docs](https://holdi601.github.io/3DHeat-Ext-DotaReplay/) |
| Ext-Riot | League of Legends and VALORANT replays | [3DHeat-Ext-Riot](https://github.com/Holdi601/3DHeat-Ext-Riot) | [docs](https://holdi601.github.io/3DHeat-Ext-Riot/) |
| Ext-Forza | Forza Horizon courses and cars | [3DHeat-Ext-Forza](https://github.com/Holdi601/3DHeat-Ext-Forza) | [docs](https://holdi601.github.io/3DHeat-Ext-Forza/) |
| Ext-Battlefield | Battlefield 6 levels as 3D levels | [3DHeat-Ext-Battlefield](https://github.com/Holdi601/3DHeat-Ext-Battlefield) | [docs](https://holdi601.github.io/3DHeat-Ext-Battlefield/) |
| Ext-BeamNG | BeamNG.drive courses around your laps | [3DHeat-Ext-BeamNG](https://github.com/Holdi601/3DHeat-Ext-BeamNG) | [docs](https://holdi601.github.io/3DHeat-Ext-BeamNG/) |
| Ext-ACRally | Assetto Corsa Rally stages around your laps | [3DHeat-Ext-ACRally](https://github.com/Holdi601/3DHeat-Ext-ACRally) | [docs](https://holdi601.github.io/3DHeat-Ext-ACRally/) |
| Ext-Reforger | Arma Reforger worlds as 3D levels | [3DHeat-Ext-Reforger](https://github.com/Holdi601/3DHeat-Ext-Reforger) | [docs](https://holdi601.github.io/3DHeat-Ext-Reforger/) |
| Ext-R6 | Rainbow Six Siege match replays | [3DHeat-Ext-R6](https://github.com/Holdi601/3DHeat-Ext-R6) | [docs](https://holdi601.github.io/3DHeat-Ext-R6/) |
