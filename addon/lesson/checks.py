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
    return type(value) in (int, float) and math.isfinite(value) and abs(value) <= MAX_COORD


def is_count(value):
    return type(value) is int and 0 <= value <= 1_000_000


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
    """FAIL with the lesson's own message (if any) in place of the generic header."""
    return outcome(FAIL, [check.get("message") or header, *details])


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


def evaluate(validation, snapshot):
    """Judge ``snapshot`` against an automatic validation.

    PASS only when every check explicitly passed. A FAIL from any check wins
    over UNKNOWN: the step is certainly not done. UNKNOWN never passes.
    """
    if snapshot is None:
        return outcome(UNKNOWN, ["シーンを読み取れませんでした"])
    if snapshot.get("busy"):
        return outcome(UNKNOWN, ["操作の途中は判定しません。操作を確定してください"])
    results = [_run(c, snapshot) for c in validation["checks"]]
    if results and all(r["result"] == PASS for r in results):
        return outcome(PASS)
    worst = FAIL if any(r["result"] == FAIL for r in results) else UNKNOWN
    messages = []
    for r in results:
        if r["result"] == worst:
            messages.extend(m for m in r["messages"] if isinstance(m, str) and m not in messages)
    return outcome(worst, messages or ["判定できませんでした"])
