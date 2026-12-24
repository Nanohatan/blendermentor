# SPDX-License-Identifier: GPL-3.0-or-later
"""Declarative scene checks for lesson steps (M2). Pure Python, no bpy.

A step's ``validation`` is one of::

    {"type": "manual"}                         # the learner completes it by hand
    {"type": "scene", "checks": [CHECK, ...]}  # completed automatically

Only the check kinds registered below exist; a lesson can choose among
them but never supply code. Checks run against a *snapshot*: plain data
captured on Blender's main thread (lesson/scene.py), never live bpy
objects, so they can be tested without Blender.

Every evaluation answers PASS, FAIL or UNKNOWN (cannot be judged right now,
e.g. while a transform is still being dragged) with learner-facing messages.
"""
import math

PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"

MAX_CHECKS = 20
MAX_COORD = 1e6
MAX_MESSAGE = 1000


class CheckError(ValueError):
    """Malformed validation data; ``path`` names the offending item."""

    def __init__(self, path):
        super().__init__(path)
        self.path = path


# kind -> (allowed keys besides "check" and "message", parse(data, path), evaluate(data, snapshot))
KINDS = {}


def kind(name, keys):
    """Register a check kind: decorate its evaluator, pass its parser as .parser."""
    def register(evaluate):
        KINDS[name] = (frozenset(keys), evaluate.parser, evaluate)
        return evaluate
    return register


# ---------------------------------------------------------------------------
# Parsing helpers (used by the lesson loader; unknown keys and kinds fail)
# ---------------------------------------------------------------------------

def require(condition, path):
    if not condition:
        raise CheckError(path)


def is_number(value):
    """A finite JSON number within ±MAX_COORD (huge integers never reach float())."""
    if type(value) is int:
        return abs(value) <= MAX_COORD
    return type(value) is float and math.isfinite(value) and abs(value) <= MAX_COORD


def is_reading(value):
    """A measured vector from the snapshot: three finite floats."""
    return (isinstance(value, (list, tuple)) and len(value) == 3
            and all(type(v) in (int, float) and math.isfinite(v) for v in value))


def within(actual, wanted, limit, gap=None):
    """|actual - wanted| <= limit, forgiving only the rounding of the
    subtraction itself (1.01 vs 1 with tolerance 0.01 is a pass), a few ULPs
    of the operands, never a share of the tolerance."""
    gap = abs(actual - wanted) if gap is None else gap
    allowance = min(4 * math.ulp(max(abs(actual), abs(wanted), limit)), limit * 1e-6)
    return gap <= limit + allowance


def is_count(value):
    """A non-negative whole number; 8.0 and 8e0 count too, as in JSON Schema's "integer"."""
    if type(value) is float:
        return value.is_integer() and 0 <= value <= 1_000_000
    return type(value) is int and 0 <= value <= 1_000_000


def count_of(data, key, path):
    """Validate a count field and store it as int (so messages read 8, not 8.0)."""
    require(is_count(data.get(key)), f"{path}.{key}")
    data[key] = int(data[key])


def parse_validation(data, path="validation"):
    """Raise CheckError unless ``data`` is a well-formed validation."""
    require(isinstance(data, dict), path)
    if data.get("type") == "manual":
        require(set(data) == {"type"}, path)
        return
    require(data.get("type") == "scene", path + ".type")
    require(set(data) == {"type", "checks"}, path)
    checks = data["checks"]
    require(isinstance(checks, list) and 0 < len(checks) <= MAX_CHECKS, path + ".checks")
    for index, check in enumerate(checks):
        item = f"{path}.checks[{index}]"
        require(isinstance(check, dict) and isinstance(check.get("check"), str)
                and check["check"] in KINDS, item + ".check")
        keys, parse, _ = KINDS[check["check"]]
        require(set(check) <= keys | {"check", "message"}, item)
        if "message" in check:
            text = check["message"]
            require(isinstance(text, str) and text.strip() and "\0" not in text
                    and len(text) <= MAX_MESSAGE, item + ".message")
        parse(check, item)


def is_automatic(validation):
    return isinstance(validation, dict) and validation.get("type") == "scene"


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------

def outcome(result, messages=()):
    return {"result": result, "messages": [m for m in messages if m]}


def failure(check, header, *details):
    """FAIL led by the lesson's own message (if any), then what was found."""
    lead = [check["message"]] if check.get("message") else []
    return outcome(FAIL, [*lead, header, *details])


def _run(check, snapshot):
    """One check's outcome; anything but a well-formed result counts as UNKNOWN."""
    try:
        result = KINDS[check["check"]][2](check, snapshot)
    except Exception as exc:  # a checker bug must never pass a learner
        return outcome(UNKNOWN, [f"判定中にエラーが起きました（{type(exc).__name__}）"])
    if (not isinstance(result, dict) or result.get("result") not in (PASS, FAIL, UNKNOWN)
            or not isinstance(result.get("messages"), list)):
        return outcome(UNKNOWN, ["判定結果を読み取れませんでした"])
    return result


CLAIMING_KINDS = ("objects", "objects_at")


def _claimed(check_list, current, snapshot):
    """Names of objects that already satisfy another check of the step.

    They are the other part (a finished tabletop while a leg cube is
    missing), so explanations must not offer them as near misses.
    """
    names = set()
    for other in check_list:
        if other is not current and other.get("check") in CLAIMING_KINDS:
            found, _ = matching(snapshot.get("objects", ()), other["match"])
            names.update(o.get("name") for o in found)
    return names


def evaluate(validation, snapshot):
    """Judge ``snapshot`` against an automatic validation.

    PASS only when every check explicitly passed. A FAIL from any check wins
    over UNKNOWN: the step is certainly not done. UNKNOWN never passes.
    """
    if snapshot is None:
        return outcome(UNKNOWN, ["シーンを読み取れませんでした"])
    if snapshot.get("busy"):
        return outcome(UNKNOWN, ["操作の途中は判定しません。操作を確定してください"])
    results = [_run(c, dict(snapshot, claimed=_claimed(validation["checks"], c, snapshot)))
               for c in validation["checks"]]
    if results and all(r["result"] == PASS for r in results):
        return outcome(PASS)
    worst = FAIL if any(r["result"] == FAIL for r in results) else UNKNOWN
    messages = []
    for r in results:
        if r["result"] == worst:
            messages.extend(m for m in r["messages"] if isinstance(m, str) and m not in messages)
    return outcome(worst, messages or ["判定できませんでした"])


# ---------------------------------------------------------------------------
# M2-02 Transform: objects matched by type, location, rotation, scale and
# dimensions, each within a tolerance.
#
# Snapshot objects (built by scene.py) look like:
#   {"name": str, "type": "MESH", "selected": bool,
#    "location": [x, y, z], "rotation": [deg, deg, deg],   # world space, XYZ Euler
#    "scale": [x, y, z], "dimensions": [x, y, z]}
# Hidden objects are not part of the snapshot.
# ---------------------------------------------------------------------------

DEFAULT_TOLERANCE = 0.01       # Blender units for location, dimensions and scale
DEFAULT_ANGLE_TOLERANCE = 1.0  # degrees
MIN_TOLERANCE = 1e-6
MAX_LOCATIONS = 20
OBJECT_TYPES = ("MESH", "CURVE", "SURFACE", "META", "FONT", "EMPTY", "LIGHT", "CAMERA",
                "ARMATURE", "LATTICE", "GREASEPENCIL", "GPENCIL", "CURVES", "POINTCLOUD",
                "VOLUME", "SPEAKER", "LIGHT_PROBE")
VECTOR_LABELS = {"location": "位置", "rotation": "回転", "scale": "スケール", "dimensions": "寸法"}
AXES = "XYZ"
# Matcher keys; other units add their own (see MATCH_PARSERS / MATCH_TESTS).
MATCH_KEYS = {"type", "tolerance", "angle_tolerance", *VECTOR_LABELS}
MATCH_PARSERS = []   # extra per-key validation: f(data, path)
MATCH_TESTS = []     # extra comparisons: f(obj, match) -> (differences, unknown)


def is_vector(value):
    return isinstance(value, list) and len(value) == 3 and all(map(is_number, value))


def parse_match(data, path, location=True):
    keys = MATCH_KEYS - (set() if location else {"location"})
    require(isinstance(data, dict) and set(data) <= keys, path)
    # A matcher must constrain something besides its tolerances.
    require(bool(set(data) - {"tolerance", "angle_tolerance"}), path)
    if "type" in data:
        require(data["type"] in OBJECT_TYPES, path + ".type")
    for key in VECTOR_LABELS:
        if key in data:
            require(is_vector(data[key]), f"{path}.{key}")
    for key in ("tolerance", "angle_tolerance"):
        if key in data:
            # Below MIN_TOLERANCE a tolerance is finer than Blender's float precision.
            require(is_number(data[key]) and MIN_TOLERANCE <= data[key] <= 1000, f"{path}.{key}")
    for extra in MATCH_PARSERS:
        extra(data, path)


def fmt(value, limit=DEFAULT_TOLERANCE):
    """Number for messages, with enough decimals to show differences of ``limit``."""
    digits = 3 if limit >= 0.001 else min(12, math.ceil(-math.log10(limit)) + 1)
    text = f"{value:.{digits}f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def angle_gap(a, b):
    """Smallest difference between two angles in degrees (350° vs 10° → 20°)."""
    return abs(math.remainder(a - b, 360.0))


def differences(obj, match):
    """(learner-facing differences, unknown) for one object against a matcher."""
    diffs, unknown = [], False
    tol = match.get("tolerance", DEFAULT_TOLERANCE)
    angle_tol = match.get("angle_tolerance", DEFAULT_ANGLE_TOLERANCE)
    if "type" in match and obj["type"] != match["type"]:
        diffs.append(f"種類が {obj['type']}（目標: {match['type']}）")
    for key, label in VECTOR_LABELS.items():
        if key not in match:
            continue
        rotation = key == "rotation"
        limit = angle_tol if rotation else tol
        unit = "°" if rotation else ""
        if not is_reading(obj.get(key)):
            unknown = True  # a missing or NaN reading is "cannot judge", never a match
            continue
        for axis, actual, wanted in zip(AXES, obj[key], match[key]):
            gap = angle_gap(actual, wanted) if rotation else None
            if not within(actual, wanted, limit, gap):
                diffs.append(f"{label} {axis} が {fmt(actual, limit)}{unit}"
                             f"（目標: {fmt(wanted, limit)}{unit} ±{fmt(limit, limit)}{unit}）")
    for extra in MATCH_TESTS:
        more, missing = extra(obj, match)
        diffs.extend(more)
        unknown = unknown or missing
    return diffs, unknown


def matching(objects, match):
    """(objects that match, objects that might match but cannot be judged now)."""
    found, unknown = [], []
    for obj in objects:
        diffs, missing = differences(obj, match)
        if not diffs:
            (unknown if missing else found).append(obj)
    return found, unknown


def _parse_objects(data, path):
    parse_match(data.get("match"), path + ".match")
    count_of(data, "count", path)



def _parse_objects_at(data, path):
    parse_match(data.get("match"), path + ".match", location=False)
    locations = data.get("locations")
    require(isinstance(locations, list) and 0 < len(locations) <= MAX_LOCATIONS
            and all(map(is_vector, locations)), path + ".locations")
    if "exact" in data:
        require(type(data["exact"]) is bool, path + ".exact")


UNKNOWN_SHAPE = "今は判定できません（編集モード中か、読み取れない値があります）"


def objects_check(data, snapshot):
    """Exactly ``count`` visible objects satisfy ``match``."""
    found, unknown = matching(snapshot["objects"], data["match"])
    wanted = data["count"]
    if len(found) == wanted and not unknown:
        return outcome(PASS)
    if unknown and len(found) <= wanted <= len(found) + len(unknown):
        return outcome(UNKNOWN, [UNKNOWN_SHAPE])
    return failure(data, f"条件に合うオブジェクトが{len(found)}個です（必要: {wanted}個）",
                   *explain_miss(snapshot["objects"], data["match"], len(found) < wanted,
                                 snapshot.get("claimed", ())))


objects_check.parser = _parse_objects
kind("objects", {"match", "count"})(objects_check)


def _near(obj, point, tol):
    location = obj.get("location")   # unreadable: may stand anywhere
    return not is_reading(location) or all(within(a, b, tol) for a, b in zip(location, point))


def _unmatched(left, right, linked):
    """Indexes of ``left`` a maximum bipartite matching leaves unmatched.

    Augmenting paths (Kuhn): polynomial even with 20 overlapping spots.
    """
    edges = [[j for j, r in enumerate(right) if linked(l, r)] for l in left]
    owner = {}  # right index -> left index

    def augment(i, seen):
        for j in edges[i]:
            if j not in seen:
                seen.add(j)
                if j not in owner or augment(owner[j], seen):
                    owner[j] = i
                    return True
        return False

    return [i for i in range(len(left)) if not augment(i, set())]


def assign(locations, objects, tol):
    """Locations left without an object of their own (empty: every spot is taken).

    When objects are too few, only the spots a maximum matching leaves free
    are reported, not the correctly placed ones.
    """
    free = _unmatched(locations, objects, lambda p, o: _near(o, p, tol))
    return [locations[i] for i in free]


def strays(objects, locations, tol):
    """Objects that cannot each get a spot of their own."""
    return [objects[i] for i in _unmatched(objects, locations, lambda o, p: _near(o, p, tol))]


def objects_at_check(data, snapshot):
    """Objects matching ``match`` stand at every listed location (one each).

    With "exact" (default) no further matching objects may exist, so a
    fifth leg or a leg left at the origin is a failure.

    Objects that cannot be judged now (Edit Mode, unreadable values) are
    counted both ways: FAIL when even the most favourable reading fails,
    PASS when even the least favourable passes, UNKNOWN otherwise.
    """
    match = data["match"]
    locations = data["locations"]
    exact = data.get("exact", True)
    tol = match.get("tolerance", DEFAULT_TOLERANCE)
    found, unsure = matching(snapshot["objects"], match)
    placed = [o for o in found if is_reading(o.get("location"))]
    messages = []
    if exact and not len(found) <= len(locations) <= len(found) + len(unsure):
        messages.append(f"条件に合うオブジェクトが{len(found)}個です（必要: {len(locations)}個）")
        messages.extend(explain_miss(snapshot["objects"], match, len(found) < len(locations),
                                     snapshot.get("claimed", ())))
    missing = assign(locations, found + unsure, tol)   # most favourable placement
    if missing:
        spots = "、".join("(" + ", ".join(fmt(v, tol) for v in p) + ")" for p in missing[:4])
        messages.append(f"次の位置に置かれていません: {spots}")
    # With exact, every certain match needs a spot of its own as well. A
    # matching that covers all certain objects and one that covers all spots
    # imply one covering both (Mendelsohn-Dulmage), so the two checks suffice.
    extra = strays(found, locations, tol) if exact and not messages else []
    if extra:
        names = "、".join(o["name"] for o in extra[:4])
        messages.append(f"決められた位置にない余分なオブジェクトがあります: {names}")
    if messages:
        return failure(data, messages[0], *messages[1:])
    certain = not assign(locations, placed, tol) and (
        not exact or (not unsure and len(found) == len(locations)))
    if certain:
        return outcome(PASS)
    return outcome(UNKNOWN, [UNKNOWN_SHAPE])


objects_at_check.parser = _parse_objects_at
kind("objects_at", {"match", "locations", "exact"})(objects_at_check)


MAX_MISS_DIFFERENCES = 2


def explain_miss(objects, match, short, claimed=()):
    """Why the count is off: the closest object and what differs on it when
    too few match, the matching objects when too many do."""
    if not short:
        found, _ = matching(objects, match)
        return ["条件に合っているもの: " + "、".join(o["name"] for o in found[:6])] if found else []
    misses = []
    for obj in objects:
        if obj.get("name") in claimed:
            continue
        diffs, _ = differences(obj, match)
        # Differing in more than two respects, it is most likely another part
        # (the tabletop is not a misplaced leg): naming it would mislead.
        if 0 < len(diffs) <= MAX_MISS_DIFFERENCES:
            wrong_type = "type" in match and obj.get("type") != match["type"]
            misses.append((wrong_type, len(diffs), obj["name"], diffs))
    if not misses:
        return []
    _, _, name, diffs = min(misses, key=lambda m: m[:3])
    return [f"いちばん近い「{name}」: " + "、".join(diffs[:3])]


# ---------------------------------------------------------------------------
# M2-03 Selection and mode. Snapshot: {"mode": context.mode string,
# "active": name of the active object or None, "objects": [... "selected"]}
# ---------------------------------------------------------------------------

MODE_NAMES = {"OBJECT": "オブジェクトモード", "EDIT_MESH": "編集モード", "SCULPT": "スカルプトモード",
              "PAINT_VERTEX": "頂点ペイントモード", "PAINT_WEIGHT": "ウェイトペイントモード",
              "PAINT_TEXTURE": "テクスチャペイントモード"}


def _parse_mode(data, path):
    require(isinstance(data.get("mode"), str) and data["mode"] in MODE_NAMES, path + ".mode")


def mode_check(data, snapshot):
    mode = snapshot.get("mode")
    if mode == data["mode"]:
        return outcome(PASS)
    current = MODE_NAMES.get(mode, mode or "不明")
    return failure(data, f"{MODE_NAMES[data['mode']]}に切り替えてください（現在: {current}）")


mode_check.parser = _parse_mode
kind("mode", {"mode"})(mode_check)


def _parse_selection(data, path):
    require(bool({"count", "match", "active"} & set(data)), path)
    if "count" in data:
        count_of(data, "count", path)
    for key in ("match", "active"):
        if key in data:
            parse_match(data[key], f"{path}.{key}")


def selection_check(data, snapshot):
    """Exactly ``count`` objects selected; every selected one (and the active one) matches."""
    selected = [o for o in snapshot["objects"] if o["selected"]]
    if "count" in data and len(selected) != data["count"]:
        return failure(data, f"選択中のオブジェクトが{len(selected)}個です（必要: {data['count']}個）")
    unknown = False
    if "match" in data:
        if not selected:
            return failure(data, "オブジェクトが選択されていません")
        for obj in selected:
            diffs, missing = differences(obj, data["match"])
            if diffs and obj["name"] in snapshot.get("claimed", ()):
                # Another check of the step already accepts it as a different
                # part: do not suggest reshaping a finished part.
                return failure(data, f"選択中の「{obj['name']}」は別の部品です")
            if diffs:
                return failure(data, f"選択中の「{obj['name']}」が条件と違います", "、".join(diffs[:3]))
            unknown = unknown or missing
    if "active" in data:
        active = next((o for o in snapshot["objects"] if o["name"] == snapshot.get("active")), None)
        if active is None:
            return failure(data, "アクティブなオブジェクトがありません")
        diffs, missing = differences(active, data["active"])
        if diffs:
            return failure(data, f"アクティブな「{active['name']}」が条件と違います", "、".join(diffs[:3]))
        unknown = unknown or missing
    if unknown:
        return outcome(UNKNOWN, [UNKNOWN_SHAPE])
    return outcome(PASS)


selection_check.parser = _parse_selection
kind("selection", {"count", "match", "active"})(selection_check)


# ---------------------------------------------------------------------------
# M2-04 Mesh: vertex and face counts in a matcher. Snapshot objects of type
# MESH carry "mesh": {"vertices": n, "faces": n}, or "mesh": None while the
# object is in Edit Mode (its mesh data is stale until Edit Mode is left), so
# such conditions are UNKNOWN there, never PASS.
# ---------------------------------------------------------------------------

COUNT_LABELS = {"vertices": "頂点数", "faces": "面数"}
MATCH_KEYS.update(COUNT_LABELS)


def _parse_mesh_counts(data, path):
    for key in COUNT_LABELS:
        if key in data:
            count_of(data, key, path)
    if COUNT_LABELS.keys() & data.keys() and "type" in data:
        require(data["type"] == "MESH", path + ".type")


def _compare_mesh_counts(obj, match):
    wanted = [key for key in COUNT_LABELS if key in match]
    if not wanted:
        return [], False
    if obj["type"] != "MESH":
        return ["メッシュではありません"], False
    mesh = obj.get("mesh")
    readings = {key: mesh.get(key) if isinstance(mesh, dict) else None for key in wanted}
    readable = {k: v for k, v in readings.items() if type(v) is int and v >= 0}
    # Edit Mode or an unreadable count cannot be judged and is never a match;
    # a readable count that differs is still a certain difference.
    return ([f"{COUNT_LABELS[key]}が {value}（目標: {match[key]}）"
             for key, value in readable.items() if value != match[key]],
            len(readable) < len(wanted))


MATCH_PARSERS.append(_parse_mesh_counts)
MATCH_TESTS.append(_compare_mesh_counts)
