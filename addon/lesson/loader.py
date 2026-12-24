# SPDX-License-Identifier: GPL-3.0-or-later
import json
from dataclasses import fields

from ..ui.highlight_targets import INJECTABLE_CLASS_MAP, REGION_TARGET_MAP, SPACE_CLASS_MAP
from .errors import InvalidLesson
from .models import Lesson, Step

# Size limits keep the Blender panel cheap to draw (every line is a widget
# built on the main thread); schema.json states the same numbers.
MAX_TEXT = 1000
MAX_LIST = 20
MAX_STEPS = 200

HIGHLIGHT_LEVELS = ("area", "tab", "region", "panel")
# Levels whose target selects what is drawn; the other levels ignore target.
HIGHLIGHT_TARGETS = {"region": REGION_TARGET_MAP, "panel": INJECTABLE_CLASS_MAP}


def _require(condition, path):
    if not condition:
        raise InvalidLesson(f"教材の項目を確認してください（{path}）")


def _text(value):
    return (isinstance(value, str) and value.strip() and "\0" not in value
            and len(value) <= MAX_TEXT)


def _highlight(value, path):
    """Accept only what ui.highlight.trigger_highlight can draw."""
    _require(isinstance(value, dict) and set(value) <= {"level", "space", "target"}, path)
    level = value.get("level")
    _require(level in HIGHLIGHT_LEVELS, path + ".level")
    if "space" in value:
        _require(isinstance(value["space"], str) and value["space"] in SPACE_CLASS_MAP,
                 path + ".space")
    if level in HIGHLIGHT_TARGETS:
        target = value.get("target")
        _require(isinstance(target, str) and target in HIGHLIGHT_TARGETS[level], path + ".target")
    elif "target" in value:
        _require(_text(value["target"]), path + ".target")


def _record(data, model, path):
    _require(isinstance(data, dict), path)
    allowed = {field.name for field in fields(model)}
    for key in data:
        _require(key in allowed, f"{path}.{key}")
    result = dict(data)
    for key in ("id", "title", "instruction", "difficulty", "explanation"):
        if key in allowed and (key in data or key in ("id", "title", "instruction")):
            _require(_text(data.get(key)), f"{path}.{key}")
    for key in ("shortcut", "hints", "objectives"):
        if key in data:
            values = data[key]
            _require(isinstance(values, list) and len(values) <= MAX_LIST
                     and all(map(_text, values)), f"{path}.{key}")
            result[key] = tuple(values)
    return result


def load_lesson(raw):
    try:
        if isinstance(raw, (bytes, bytearray)):
            raw = bytes(raw).decode("utf-8-sig")  # json.loads would also accept UTF-16/32
        if not isinstance(raw, str):
            raise ValueError("lesson must be text")
        data = json.loads(raw)
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, RecursionError) as exc:
        raise InvalidLesson("有効なUTF-8のJSON教材を選んでください") from exc
    lesson = _record(data, Lesson, "lesson")
    _require(type(data.get("schema_version")) is int and data["schema_version"] == 1,
             "schema_version = 1")
    if "source" in data:
        src = data["source"]
        _require(isinstance(src, dict) and set(src) == {"type", "video_id"}
                 and src["type"] == "youtube" and _text(src["video_id"]), "source")
    _require(isinstance(data.get("steps"), list) and 0 < len(data["steps"]) <= MAX_STEPS, "steps")
    steps, ids = [], set()
    for index, item in enumerate(data["steps"]):
        path = f"steps[{index}]"
        step = _record(item, Step, path)
        _require(step["id"] not in ids, path + ".id 重複")
        ids.add(step["id"])
        if "highlight" in step:
            _highlight(step["highlight"], path + ".highlight")
        if "validation" in step:
            # v1 stores validation unevaluated; its contents are defined in M2.
            _require(isinstance(step["validation"], dict), path + ".validation")
            _require(_text(step["validation"].get("type")), path + ".validation.type")
        if "timestamp" in step:
            ts = step["timestamp"]
            _require(isinstance(ts, dict) and set(ts) == {"start", "end"}
                     and all(type(v) in (float, int) for v in ts.values())
                     and 0 <= ts["start"] < ts["end"], path + ".timestamp")
        steps.append(Step(**step))
    lesson["steps"] = tuple(steps)
    return Lesson(**lesson)
