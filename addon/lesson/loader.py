# SPDX-License-Identifier: GPL-3.0-or-later
import json
from dataclasses import fields

from .errors import InvalidLesson
from .models import Lesson, Step


def _require(condition, path):
    if not condition:
        raise InvalidLesson(f"教材の項目を確認してください（{path}）")


def _text(value):
    return isinstance(value, str) and value.strip() and "\0" not in value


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
            _require(isinstance(values, list) and all(map(_text, values)), f"{path}.{key}")
            result[key] = tuple(values)
    return result


def load_lesson(raw):
    try:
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
    _require(isinstance(data.get("steps"), list) and data["steps"], "steps")
    steps, ids = [], set()
    for index, item in enumerate(data["steps"]):
        path = f"steps[{index}]"
        step = _record(item, Step, path)
        _require(step["id"] not in ids, path + ".id 重複")
        ids.add(step["id"])
        for key in ("validation", "highlight"):
            if key in step:
                _require(isinstance(step[key], dict), path + "." + key)
        if "validation" in step:
            _require(_text(step["validation"].get("type")), path + ".validation.type")
        if "timestamp" in step:
            ts = step["timestamp"]
            _require(isinstance(ts, dict) and set(ts) == {"start", "end"}
                     and all(type(v) in (float, int) for v in ts.values())
                     and 0 <= ts["start"] < ts["end"], path + ".timestamp")
        steps.append(Step(**step))
    lesson["steps"] = tuple(steps)
    return Lesson(**lesson)
