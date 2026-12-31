"""
Refractor scripts (`.con`, `.inc`, `.tweak`): what places a level's objects.

Battlefield 1942, Battlefield Vietnam, Battlefield 2, Battlefield 2142 and
Battlefield Heroes describe their content in the same small command
language: one command a line, `Object.method arguments`, vectors written
`x/y/z`. What a level reader needs of it:

    ObjectTemplate.create <type> <name>     a template (Bundle, SimpleObject, LodObject, ...)
    ObjectTemplate.activeSafe <type> <name> select one to change (Refractor 2)
    ObjectTemplate.geometry <geometry>      the mesh it draws
    ObjectTemplate.addTemplate <name>       a child, placed by the next
    ObjectTemplate.setPosition x/y/z        ... setPosition and
    ObjectTemplate.setRotation y/p/r        ... setRotation (degrees)
    GeometryTemplate.create <type> <name>   a mesh (StandardMesh in Refractor 1,
                                            StaticMesh / BundledMesh in Refractor 2)
    GeometryTemplate.file <file>            the mesh's file (Refractor 1)
    GeometryTemplate.setLodDistance <n> <m> where its level of detail n starts (Refractor 1)
    Object.create <template>                a placed copy, at
    Object.absolutePosition x/y/z           ... its position and
    Object.rotation y/p/r                   ... yaw, pitch and roll (degrees),
    Object.absoluteTransformation [..]..    ... or its whole transform (Refractor 2:
                                            four rows `[a/b/c/d]`, axes then position)
    run / include <script> [args]           another script, relative to this one
    rem ..., beginRem ... endRem            comments
    if / elseIf / else / endIf              conditions on `v_arg<n>` and variables
    var / const <name> = <value>            variables (`v_<name>`)

Unknown commands are ignored; a level script is mostly commands this reader
has no use for (sound, AI, spawns).

Positions are the game's own: x east, y up, z north, metres. Rotations are
yaw about y, pitch about x, roll about z, applied roll first, then pitch,
then yaw (`rotation_matrix`). Checked on the Battlefield 2 and 2142 levels
(`tools/probe_refractor2_ground.py`): walls and fences placed in rows lie
along their rotated long axis (median 0 degrees off; mirrored yaw 20 to 90);
of 24 orders and signs of the three angles, this one fits the bases of the
tilted copies best to the terrain under them, and their up axes best to its
normals - by small margins, as most tilts are a few degrees.
"""

from __future__ import annotations

import math
import re
import shlex
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

#: Template types that are not scenery: vehicles, soldiers, effects, sound, spawns and logic.
NOT_SCENERY = re.compile(
    r"^(sound|emitter|particle|spawnpoint|objectspawner|controlpoint|flag|soldier|kit|playercontrolobject|"
    r"camera|light|lightsource|ladder|wing|engine|projectile|weapon|genericfirearm|supplyobject|"
    r"animatedbundle|rotationalbundle|trigger|areaobject|mine|parachute|hud|ai|spring|"
    r"sprite|spritesystem|beam|explosion|debris|decal|wreck|grenade|soldierbody|bubble|"
    r"emitterspawner|particlesystem|meshparticlesystem|tracer|missile|camerashake|ragdoll|dropvehicle|"
    r"spawngrouptemplate|zipline|grapplinghook|ammobox)",
    re.I,
)


def vector(text: str, n: int = 3) -> tuple[float, ...]:
    """`x/y/z` as floats (missing parts 0)."""
    parts = [p for p in str(text).split("/")]
    out = []
    for p in parts[:n]:
        try:
            out.append(float(p))
        except ValueError:
            out.append(0.0)
    return tuple(out + [0.0] * (n - len(out)))


def rotation_matrix(yaw: float, pitch: float, roll: float) -> np.ndarray:
    """
    A 3x3 rotation (rows are the rotated x, y, z axes, so a point `p` of the
    mesh lands at `p @ R`): roll about z, then pitch about x, then yaw about y,
    degrees. Yaw turns +z towards +x.
    """
    y, p, r = (math.radians(v) for v in (yaw, pitch, roll))
    cy, sy, cp, sp, cr, sr = math.cos(y), math.sin(y), math.cos(p), math.sin(p), math.cos(r), math.sin(r)
    ry = np.array([[cy, 0, -sy], [0, 1, 0], [sy, 0, cy]])
    rx = np.array([[1, 0, 0], [0, cp, sp], [0, -sp, cp]])
    rz = np.array([[cr, sr, 0], [-sr, cr, 0], [0, 0, 1]])
    return rz @ rx @ ry


def transform(position, rotation) -> np.ndarray:
    """A 4x4 row-vector transform (rows 0-2 the axes, row 3 the position)."""
    m = np.eye(4)
    m[:3, :3] = rotation_matrix(*rotation)
    m[3, :3] = position
    return m


@dataclass
class Child:
    name: str
    position: tuple = (0.0, 0.0, 0.0)
    rotation: tuple = (0.0, 0.0, 0.0)


@dataclass
class ObjectTemplate:
    kind: str
    name: str
    geometry: str | None = None
    children: list[Child] = field(default_factory=list)
    #: Folder of the script that created it (Refractor 2 finds meshes from there).
    folder: str = ""


@dataclass
class GeometryTemplate:
    kind: str
    name: str
    file: str | None = None
    folder: str = ""
    #: Level of detail -> how far away it starts, metres (`setLodDistance`, Refractor 1).
    lod_distances: dict[int, float] = field(default_factory=dict)


@dataclass
class Placed:
    template: str
    position: tuple = (0.0, 0.0, 0.0)
    rotation: tuple = (0.0, 0.0, 0.0)
    script: str = ""
    #: A 4x4 row-vector transform, where the script gives one (`absoluteTransformation`); it wins over the two above.
    matrix: np.ndarray | None = None
    #: The `Object.layer` it is on (1 unless a script says otherwise).
    layer: int = 1


@dataclass
class Scripts:
    """Everything the scripts that were run define and place, plus the other commands, by name."""

    objects: dict[str, ObjectTemplate] = field(default_factory=dict)
    geometries: dict[str, GeometryTemplate] = field(default_factory=dict)
    placed: list[Placed] = field(default_factory=list)
    #: Other commands (lower case) -> list of (arguments, script), for settings such as terrain.
    settings: dict[str, list[tuple[list[str], str]]] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)

    def setting(self, command: str, default=None):
        rows = self.settings.get(command.lower())
        return rows[-1][0] if rows else default


Reader = Callable[[str], bytes | None]

_CONDITION = re.compile(r"^\s*(\S+)\s*(==|!=|<=|>=|<|>)\s*(\S+)\s*$")


class Interpreter:
    """
    Runs scripts as the game reads them, for what they define and place.
    `read(path)` returns a script's bytes or None; paths are as the scripts
    write them, `/` or `\\` between folders, without case.
    """

    def __init__(self, read: Reader, scripts: Scripts | None = None, keep: tuple[str, ...] = ()):
        self.read = read
        self.out = scripts or Scripts()
        self.keep = tuple(k.lower() for k in keep)
        self._template: ObjectTemplate | None = None
        self._geometry: GeometryTemplate | None = None
        self._object: Placed | None = None
        self.variables: dict[str, str] = {}
        self.depth = 0

    # -- entry points ----------------------------------------------------------

    def run(self, path: str, args: list[str] | None = None) -> bool:
        """Run one script; False when it is not there."""
        name = path.replace("\\", "/")
        data = self.read(name)
        if data is None and not name.lower().endswith((".con", ".inc", ".tweak", ".ai")):
            name = name + ".con"
            data = self.read(name)
        if data is None:
            self.out.missing.append(path)
            return False
        self.run_text(data.decode("latin-1"), name, args or [])
        return True

    def run_text(self, text: str, path: str = "", args: list[str] | None = None) -> None:
        if self.depth > 40:
            return
        self.depth += 1
        try:
            self._lines(text, path, args or [])
        finally:
            self.depth -= 1

    # -- the interpreter -------------------------------------------------------

    def _value(self, token: str, args: list[str]) -> str:
        low = token.lower()
        m = re.fullmatch(r"v_arg(\d+)", low)
        if m:
            i = int(m.group(1)) - 1
            return args[i] if 0 <= i < len(args) else ""
        if low in self.variables:
            return self.variables[low]
        return token

    def _true(self, condition: str, args: list[str]) -> bool:
        m = _CONDITION.match(condition)
        if not m:
            return bool(self._value(condition.strip(), args))
        a, op, b = self._value(m.group(1), args), m.group(2), self._value(m.group(3), args)
        try:
            x, y = float(a), float(b)
        except ValueError:
            x, y = a.lower(), b.lower()
        return {"==": x == y, "!=": x != y, "<": x < y, ">": x > y, "<=": x <= y, ">=": x >= y}[op]

    def _lines(self, text: str, path: str, args: list[str]) -> None:
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        # A stack of (taking lines now, a branch was taken already, the enclosing block takes lines).
        stack: list[list[bool]] = []
        in_rem = False
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            low = line.lower()
            if in_rem:
                if low.startswith("endrem"):
                    in_rem = False
                continue
            if low.startswith("beginrem"):
                in_rem = True
                continue
            if low.startswith("rem") and (len(low) == 3 or not low[3].isalnum()):
                continue
            word = low.split(None, 1)[0]
            rest = line[len(word):].strip()
            live = all(s[0] for s in stack)
            if word == "if":
                taking = live and self._true(rest, args)
                stack.append([taking, taking, live])
                continue
            if word in ("elseif", "else if"):
                if stack:
                    top = stack[-1]
                    taking = top[2] and not top[1] and self._true(rest, args)
                    top[0] = taking
                    top[1] = top[1] or taking
                continue
            if word == "else":
                if stack:
                    top = stack[-1]
                    top[0] = top[2] and not top[1]
                    top[1] = True
                continue
            if word == "endif":
                if stack:
                    stack.pop()
                continue
            if not live:
                continue
            try:
                # Paths are written with `\\` too, which shlex would take as escapes.
                tokens = shlex.split(line.replace("\\", "/"), posix=True)
            except ValueError:
                tokens = line.split()
            if not tokens:
                continue
            self._command(tokens[0], tokens[1:], folder, path, args)

    def _resolve(self, target: str, folder: str) -> str:
        target = target.replace("\\", "/")
        return f"{folder}/{target}" if folder and not target.startswith("/") else target.lstrip("/")

    def _command(self, command: str, argv: list[str], folder: str, path: str, args: list[str]) -> None:
        low = command.lower()
        argv = [self._value(a, args) for a in argv]
        if low in ("run", "include"):
            if argv:
                target = self._resolve(argv[0], folder)
                if not self.run(target, argv[1:]) and folder:
                    # Some scripts name the file from the mod's root.
                    self.out.missing.pop()
                    self.run(argv[0], argv[1:])
            return
        if low in ("var", "const"):
            # var v_name = value  /  const C = value
            joined = " ".join(argv)
            if "=" in joined:
                name, value = (s.strip() for s in joined.split("=", 1))
                self.variables[name.lower()] = value.strip('"')
            elif argv:
                self.variables.setdefault(argv[0].lower(), "")
            return
        if low in ("objecttemplate.create", "objecttemplate.activesafe"):
            if len(argv) >= 2:
                key = argv[1].lower()
                current = self.out.objects.get(key)
                if low.endswith("create") or current is None:
                    current = ObjectTemplate(argv[0], argv[1], folder=folder)
                    self.out.objects[key] = current
                self._template = current
            return
        if low == "objecttemplate.geometry" and self._template is not None and argv:
            self._template.geometry = argv[0]
            return
        if low == "objecttemplate.addtemplate" and self._template is not None and argv:
            self._template.children.append(Child(argv[0]))
            return
        if low == "objecttemplate.setposition" and self._template is not None and self._template.children and argv:
            self._template.children[-1].position = vector(argv[0])
            return
        if low == "objecttemplate.setrotation" and self._template is not None and self._template.children and argv:
            self._template.children[-1].rotation = vector(argv[0])
            return
        if low in ("geometrytemplate.create", "geometrytemplate.activesafe"):
            if len(argv) >= 2:
                key = argv[1].lower()
                current = self.out.geometries.get(key)
                if low.endswith("create") or current is None:
                    current = GeometryTemplate(argv[0], argv[1], folder=folder)
                    self.out.geometries[key] = current
                self._geometry = current
            return
        if low == "geometrytemplate.file" and self._geometry is not None and argv:
            self._geometry.file = argv[0]
            # Terrain and the like keep their other settings too.
        if low == "geometrytemplate.setloddistance" and self._geometry is not None and len(argv) >= 2:
            try:
                self._geometry.lod_distances[int(argv[0])] = float(argv[1])
            except ValueError:
                pass
        if low == "object.create":
            if argv:
                self._object = Placed(argv[0], script=path)
                self.out.placed.append(self._object)
            return
        if low == "object.absoluteposition" and self._object is not None and argv:
            self._object.position = vector(argv[0])
            return
        if low == "object.rotation" and self._object is not None and argv:
            self._object.rotation = vector(argv[0])
            return
        if low == "object.absolutetransformation" and self._object is not None and argv:
            rows = re.findall(r"\[([^\]]*)\]", " ".join(argv))
            if len(rows) == 4:
                m = np.array([vector(r, 4) for r in rows], np.float64)
                m[:, 3] = (0, 0, 0, 1)
                self._object.matrix = m
                self._object.position = tuple(m[3, :3])
            return
        if low == "object.layer" and self._object is not None and argv:
            try:
                self._object.layer = int(float(argv[0]))
            except ValueError:
                pass
            return
        if not self.keep or low.startswith(self.keep):
            self.out.settings.setdefault(low, []).append((argv, path))


# ---------------------------------------------------------------------------
# What a placed object draws


def is_scenery(template: ObjectTemplate) -> bool:
    return not NOT_SCENERY.match(template.kind)


def expand(scripts: Scripts, name: str, at: np.ndarray, out: dict[str, list[np.ndarray]], depth: int = 0,
           seen: set | None = None) -> None:
    """
    Add the geometries `name` draws at the 4x4 transform `at` to `out`
    (geometry name, lower case -> transforms). A LodObject draws its first
    child (the finest level); other templates their geometry and every child.
    """
    template = scripts.objects.get(name.lower())
    if template is None or depth > 12 or not is_scenery(template):
        return
    if template.geometry:
        out.setdefault(template.geometry.lower(), []).append(at)
    children = template.children
    if template.kind.lower() == "lodobject" and children:
        children = children[:1]
    for child in children:
        local = transform(child.position, child.rotation)
        expand(scripts, child.name, local @ at, out, depth + 1)


def placed_geometries(scripts: Scripts) -> dict[str, list[np.ndarray]]:
    """Every geometry the placed objects draw, with each copy's transform."""
    out: dict[str, list[np.ndarray]] = {}
    for obj in scripts.placed:
        at = obj.matrix if obj.matrix is not None else transform(obj.position, obj.rotation)
        expand(scripts, obj.template, at, out)
    return out
