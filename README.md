# 3DHeat Battlefield: Battlefield levels as 3D levels

**What is it?** This tool turns a Battlefield 6 level, read from your own
install, into a 3D model you can fly over in the
[3DHeat](https://github.com/Holdi601/3DHeat) viewer: the terrain, every mesh
the level places, the backdrop round the map, and on request the surfaces'
colour maps, the roads and markings baked into the ground, and the surfaces
soldiers walk on.

**Why would I use it?** So heat from your Battlefield 6 matches has the ground
and the buildings under it, in the game's own coordinates.

**Example:** `heat3d-battlefield-maps level <level> -o level.glb --textures` ->
`level.glb`, a few hundred MB.

**The other Battlefield games:** every multiplayer level, from the game
folder you give: `heat3d-battlefield-maps level all --game "<folder>" -o <dir>`
writes `<Level>.glb` per level (terrain, placed meshes, with `--textures` their
colour maps). See [Battlefield V, 4, 1 and 3 levels](https://holdi601.github.io/3DHeat-Ext-Battlefield/level-battlefield-older.html)
and [Battlefield 1942, Vietnam, 2 and 2142 levels](https://holdi601.github.io/3DHeat-Ext-Battlefield/level-battlefield-refractor.html).

| Game | Levels | Tried on the game's own files |
|---|---|---|
| Battlefield 6 | terrain, placed meshes, colour maps, ground decals, walkable surfaces | yes |
| Battlefield 2042 | read as Battlefield 6 is | no: untested, needs the game installed |
| Battlefield V | terrain (with its colour map), placed meshes, colour maps | yes |
| Battlefield 1 | terrain (with its colour map), placed meshes, colour maps | yes |
| Battlefield 4 | terrain, placed meshes, colour maps | yes |
| Battlefield Hardline | read as Battlefield 4 is | no: untested, needs the game installed |
| Battlefield 3 | terrain (with its colour map where the level has one), placed meshes, colour maps | yes |
| Battlefield: Bad Company 2 | terrain (a texture of its slope tint), placed meshes (flat colours) | yes |
| Battlefield 2142 | terrain (with its colour map), placed meshes, colour maps, water | yes |
| Battlefield 2 | terrain (with its colour map), placed meshes, colour maps, water | yes |
| Battlefield Heroes | read as Battlefield 2 is | no: untested, needs the game installed |
| Battlefield Vietnam | terrain, placed meshes, colour maps, water, trees as cones | yes |
| Battlefield 1942 (and its expansions) | terrain, placed meshes, colour maps, water, trees as cones | yes |

An untested game's `levels` and `level` print `untested - needs the game
installed` beside its name.

**Documentation:** [holdi601.github.io/3DHeat-Ext-Battlefield](https://holdi601.github.io/3DHeat-Ext-Battlefield/), a page per
command with step-by-step use and example output. Part of
[3DHeat](https://github.com/Holdi601/3DHeat) ([documentation](https://holdi601.github.io/3DHeat/)).

Each game reader is its own small project with its own licence file, releases
and issue tracker, so it can be installed, updated, maintained - or withdrawn
on a rights holder's request - on its own, without affecting the viewer or the
other tools.

The levels it writes stay on your machine.

## In 3DHeat

Install it from the Games page of 3DHeat: 3DHeat installs it and runs it for you. The manifest
[`plugin.json`](plugin.json) in this repository, also beside the program in every release, tells 3DHeat
what the tool does, which games it is for and how to call it.

## The standalone program

No Python needed: download `heat3d-battlefield-<version>-windows-x64.zip`
from the [latest release](https://github.com/Holdi601/3DHeat-Ext-Battlefield/releases/latest),
check it against `SHA256SUMS`, unpack it and start `heat3d-battlefield`. Its
window finds your Battlefield 6, V, 4, 1, 2142, 2, Vietnam and 1942 installs, says what is missing, lists
the levels that are new or changed since the last extraction and extracts the
ones you pick into the 3DHeat levels folder, and asks before it updates
itself. `heat3d-battlefield --help` lists its commands (every command below
runs through it too). The 3DHeat app's Extractors panel can install and update
it for you. See
[The standalone program](https://holdi601.github.io/3DHeat-Ext-Battlefield/#the-standalone-program-no-python-needed).

The window walks through four steps (find the game, choose, work, done) in the 3DHeat look, dark or light. On Windows the program opens only its window, with no console window; in a terminal it prints as usual, and `heat3d-battlefield-cli.cmd` in the same folder makes the terminal wait for it and pass on its exit code.

## Quick start for new users (Python)

You need: Windows, [Python](https://www.python.org/downloads/) 3.10 or later
("Add python.exe to PATH" ticked in its installer), the game installed, and
about 130 MB of disk space per level. No Git is needed.

1. Install the tool (one line, in PowerShell or a command prompt):

   ```bash
   python -m pip install https://github.com/Holdi601/3DHeat-Ext-Battlefield/archive/refs/tags/v0.2.0.zip
   ```

2. List the levels and export one. Battlefield 4 and Battlefield 1 need their
   folder with `--game` (the EA app installs them under
   `C:\Program Files\EA Games\`; Steam under `...\steamapps\common\`):

   ```bash
   heat3d-battlefield-maps levels --game "C:\Program Files\EA Games\Battlefield 4"
   heat3d-battlefield-maps level MP_Prison --game "C:\Program Files\EA Games\Battlefield 4" -o levels
   heat3d-battlefield-maps level all --game "C:\Program Files\EA Games\Battlefield 1" -o levels\bf1
   ```

   Battlefield 6 is found by itself: `heat3d-battlefield-maps levels`, then
   `heat3d-battlefield-maps level <level> -o levels`.

3. The output is one `<Level>.glb` per level in the `-o` folder (here
   `levels\MP_Prison.glb`, about 130 MB). A Battlefield 4 or 1 level takes
   20 to 60 seconds (a large one a few minutes); `all` writes every
   multiplayer level, roughly 4 to 5 GB.
4. Open it in the [3DHeat viewer](https://github.com/Holdi601/3DHeat#quick-start):
   download the viewer (**Code -> Download ZIP**, unpack) and double-click
   `start.bat`; it offers to install [Node.js](https://nodejs.org/) when it is
   missing and opens Chrome or Edge at `http://127.0.0.1:5273`. There, **Background / level ->
   3D model...** and pick the `.glb`.

When a new release is out, the tool says so when it starts, shows its notes
and asks: update now, later, or skip this version. It updates without asking
only when you chose that: `--auto-update` (this run), the standalone window's
*Update automatically*, or `HEAT3D_AUTO_UPDATE=1`. `python -m heat3d_ext_battlefield.update`
updates on request; `HEAT3D_NO_UPDATE=1` switches the check off.

## Install from a checkout

New to the command line? Read [Before you start](https://holdi601.github.io/3DHeat-Ext-Battlefield/before-you-start.html) first.

1. Install Python 3.10 or later, and Battlefield 6 (Steam, the EA app or Epic).
2. `git clone https://github.com/Holdi601/3DHeat-Ext-Battlefield` (or download the
   ZIP) and open a terminal in that folder.
3. Install the command - it brings [3DHeat GameFiles](https://github.com/Holdi601/3DHeat-GameFiles),
   the library it reads with - and check that the game is found:

```bash
python -m pip install -e .        # installs heat3d-battlefield-maps and GameFiles
heat3d-battlefield-maps levels    # where the game is, and its levels
```

You should see `<n> levels in <the game's folder>` and a line per level.
Without pip, the tool finds GameFiles in `HEAT3D_GAMEFILES`, in `../../gamefiles`
(inside a 3DHeat checkout) or in `../3DHeat-GameFiles`.

## Commands

| Command | Does | Page |
|---|---|---|
| `levels [--install FOLDER]` | where the game is, and every level it ships | [levels and level](https://holdi601.github.io/3DHeat-Ext-Battlefield/level-battlefield.html) |
| `level <level> [-o FILE] [options]` | one level as a `.glb` | [levels and level](https://holdi601.github.io/3DHeat-Ext-Battlefield/level-battlefield.html) |
| `levels --game FOLDER`, `level <level>\|all --game FOLDER` | Battlefield V, 4, 1 and 3: their multiplayer levels | [Battlefield V, 4, 1 and 3](https://holdi601.github.io/3DHeat-Ext-Battlefield/level-battlefield-older.html) |
| `levels --game FOLDER`, `level <level>\|all --game FOLDER` | Battlefield 1942, Vietnam, 2 and 2142: their levels | [Battlefield 1942, Vietnam, 2 and 2142](https://holdi601.github.io/3DHeat-Ext-Battlefield/level-battlefield-refractor.html) |
| `layouts <level>\|all --game FOLDER` | Battlefield 6, 4 and 1: each game mode's capture points, objectives, combat areas and spawns (each linked to its flag) as `<Level>.layouts.json` | [layouts](https://holdi601.github.io/3DHeat-Ext-Battlefield/layouts.html) |
| `catalog [--game FOLDER]` | Battlefield 6, 4 and 1: every vehicle (name, class, side, the real vehicle), weapon, gadget and soldier as `<game>/catalog.json` | below |
| `models [--game FOLDER] [--soldiers] [--only WORD...] [--force] [--no-textures]` | Battlefield 6, 4 and 1: the vehicles' and soldiers' models as a local model pack, `model-packs/<game>/` | below |
| `identify <file>` | whether a file is a Frostbite table of contents, and what it holds | [identify](https://holdi601.github.io/3DHeat-Ext-Battlefield/identify.html) |

```bash
heat3d-battlefield-maps level <level> -o level.glb                                   # flat colours
heat3d-battlefield-maps level <level> -o level.glb --textures 512 --ground-texture 0.5 --navmesh
heat3d-battlefield-maps level <level> --textures 256 --detail-budget 3000000 --ground-spacing 8
```

| `level` option | Does |
|---|---|
| `-o`, `--out FILE` | the `.glb` to write (default `<level>.glb`, in `$HEAT3D_LEVELS/<game>/` when that is set) |
| `--install FOLDER` | the game's folder, when it is in no Steam library and not in the EA app's, Origin's or Epic's default folder |
| `--textures [PIXELS]` | each surface's colour map, at most PIXELS a side (512 without a size) |
| `--ground-texture [METRES]` | roads, aprons and markings baked into the ground's colour (0.5 m a pixel without a size) |
| `--navmesh` | the soldiers' walkable surfaces as `nav:walkable` |
| `--ground-spacing METRES` | the heightfield's finest spacing (default 4; 0 leaves it out) |
| `--detail-budget N` | a ceiling on triangles (default: every copy at its coarsest, plus a quarter, at least 1,500,000) |
| `--skip TEXT` | leave out static model groups whose partition name contains TEXT (repeatable) |
| `--by-mesh` | one part per source mesh and material, for finding what a part is |
| `--no-lod-steps` | the level as one mesh, without levels of detail |
| `--clamped-uvs` | for a renderer that cannot repeat a texture |

Exit status: 0 done; 1 reading failed; 2 the game, the file, GameFiles or an
Oodle library not found (the message says which, and what to do). Every
option, as the program prints it: [Command reference](https://holdi601.github.io/3DHeat-Ext-Battlefield/cli-reference.html).

3DHeat GameFiles' `levels`, `level` and `identify` run this tool with the same
arguments, so `python -m heat3d_gamefiles level <level>` does the same.

## What comes out, and loading it

One glTF binary in the game's own coordinates: `ground:terrain`,
`ground:terrain backdrop`, `ground:terrain blend`, `structure:<kind>` per kind
of mesh (per colour map with `--textures`), and `nav:walkable` with
`--navmesh`. Load it in the viewer's **Background / level** panel
([loading a level](https://holdi601.github.io/3DHeat/levels.html)).

## Vehicles, weapons, gadgets and soldiers: catalogue and models

`catalog` and `models` read the vehicles of every Battlefield 6, 4 and 1
installed (or the one `--game` names) and write under `$HEAT3D_LEVELS` (or
`--out`): `<game>/catalog.json` lists each vehicle with its name, class, side
and the real vehicle it stands for, and the soldiers' weapons and gadgets
(launchers, grenades, explosives, tools, drones, armour; `kind` `weapon` or
`gadget`, with a class); `model-packs/<game>/` holds one `.glb` per
vehicle at three levels of detail, split into the parts the viewer moves (hull,
antennas, running gear, turret, gun, rotor), with `model-pack.json`. The levels
are the game's own. Each surface carries its look (`--no-textures` leaves it
out): the game's colour map with its paint baked in (Battlefield 4 and 1 paint
a grey map in the shader: the paint mask says where, the base and camouflage
colours and the camouflage pattern what; Battlefield 1's aircraft paint schemes
part by part), on the full level its normal and roughness/metal maps, cut-outs
(nets, grilles) alpha-tested, glass transparent, lamps in their colour, and every
surface's colour as a vertex colour for a draw without textures. A vehicle's
faction or climate looks come as glTF material variants (`KHR_materials_variants`;
Battlefield 6 `NATO`/`PAX`, Battlefield 4 `US`/`RU`/`CN`, Battlefield 1 desert),
listed per unit in `model-pack.json`. The full level
is the vehicle's finest mesh level whole
(nothing simplified), the coarse level the game's next one, the far level the
game's coarsest one after that with 600 to 8,000 triangles; a vehicle whose game
files hold no such level gets one simplified part by part to about 8,000
triangles (never below 600). A part over
65,000 vertices is split in pieces (`hull`, `hull.2`, ...). Glass, lamps,
markings, Battlefield 4 and 1 tracks (posed as built around the wheels) and
antennas are kept; left out are interiors and cockpits behind the canopy,
damaged-state copies, shadow and water helpers, a rotor's blur disc, light
beams, and kits and loadouts the player unlocks or picks. Battlefield 4 and 1
place the parts by the vehicle's own component tree; Battlefield 6 by its mesh
(the turret's material, the barrel's bone). The viewer draws them in place of
its built-in figures; the rotor spins about its hub. Battlefield 4 and 1 vehicles also carry their hit
regions (a `dm` node): the surface of each moving part facing each of the
blueprint's direction zones (front, rear, left, right, top) with the zone's
health, and each destructible piece with its health. They are made from your own install for your own use and
are not meant to be shared.

`models` also writes the soldiers (`--soldiers`: only them), dressed as the game
dresses them, with a weapon of their class in their hands and their eyes on the
target:

| Game | Soldiers |
|---|---|
| Battlefield 6 | every operator of the install, in his faction's look; the first of each side and class also stands for it |
| Battlefield 4 | US, RU and CN, each as assault, engineer, support and recon |
| Battlefield 1 | every army the install has (with the expansions' nine), each as assault, medic, support, scout and the elite and vehicle classes |

A soldier is one body at three levels of detail with the game's cloth colours
and camouflage, and carries a `rig` (where his hips, knees, shoulders, elbows,
neck and head are), so the viewer makes him walk, crouch, lie down and aim.
Coat tails, capes and scarves the game moves by simulation hang with the
clothes next to them; gas masks are left off. In Battlefield 6 the operators' display names
are not in the tables this tool reads: they go by the game's own code names.

```bash
heat3d-battlefield-maps catalog
heat3d-battlefield-maps models
heat3d-battlefield-maps models --soldiers
```

## Terms

3DHeat Battlefield is not affiliated with or endorsed by Electronic Arts.
Battlefield and related names and trademarks belong to their owners. The tool
reads the files of your own install; nothing of the game is in this repository
or downloaded by it - no game assets, no game code, no DLLs - and nothing
encrypted is opened. Oodle is never bundled, but loaded from the copy the game
ships. The level comes out of your own install and stays on your machine
([Terms and licence](https://holdi601.github.io/3DHeat-Ext-Battlefield/terms.html)).

Rights holders: open an issue at
[github.com/Holdi601/3DHeat-Ext-Battlefield/issues](https://github.com/Holdi601/3DHeat-Ext-Battlefield/issues)
- we respond quickly and remove anything on request.

## Tests

```bash
python -m pip install -e .[test]
python -m pytest
```

On made-up data; the checks against a real install run when Battlefield 6 is
installed and skip otherwise, and never write into the repository.

## Licence

MIT ([`LICENSE`](LICENSE)). Third-party software it uses or loads: [`LICENSES.md`](LICENSES.md).
