# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn Codex's answer into a lesson the add-on accepts, without inventing anything.

- Steps keep their text; ids are made safe and unique.
- A step's time range is kept only if it lies within the subtitles.
- Scene checks are kept only if every number in them is said in the
  subtitles of that step's time range (0 and 1 aside) and the add-on's
  own validation accepts them; otherwise the step is checked by hand.
- The result is validated with the add-on's loader before it is returned.
"""
import json
import re
import unicodedata

from .addon_rules import checks, errors, loader
from .codex import GenerationError

MAX_TEXT = loader.MAX_TEXT
MAX_LIST = loader.MAX_LIST
MAX_STEPS = loader.MAX_STEPS
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
IMPLICIT = {0.0, 1.0}  # "only this one", "back to zero": not numbers a subtitle must say
MARGIN = 3.0           # seconds of subtitles around a step that may ground its numbers
MATCH_KEYS = ("type", "location", "rotation", "scale", "dimensions", "vertices", "faces")
CHECK_KEYS = {"mode": ("mode",), "objects": ("match", "count"),
              "objects_at": ("match", "locations"), "selection": ("count", "match")}


def _text(value, limit=MAX_TEXT):
    if not isinstance(value, str):
        return ""
    value = "".join(c for c in value if c.isprintable() or c == "\n").strip()
    return value[:limit]


def _texts(values):
    return [t for t in (_text(v) for v in (values if isinstance(values, list) else [])) if t][:MAX_LIST]


def spoken_numbers(text):
    text = unicodedata.normalize("NFKC", text).replace("−", "-")
    return {float(n) for n in NUMBER.findall(text)}


def numbers_in(value):
    if type(value) in (int, float):
        yield float(value)
    elif isinstance(value, list):
        for item in value:
            yield from numbers_in(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from numbers_in(item)


def _check(raw):
    """One check from the answer with its nulls removed (shape only)."""
    if not isinstance(raw, dict) or raw.get("check") not in CHECK_KEYS:
        return None
    check = {"check": raw["check"]}
    for key in CHECK_KEYS[raw["check"]]:
        value = raw.get(key)
        if key == "match" and isinstance(value, dict):
            value = {k: value[k] for k in MATCH_KEYS if value.get(k) is not None}
        if value is not None:
            check[key] = value
    message = _text(raw.get("message"))
    if message:
        check["message"] = message
    return check


def _validation(raw_checks, said, where, warnings):
    """A scene validation grounded in ``said`` (numbers spoken), else manual."""
    manual = {"type": "manual"}
    if not isinstance(raw_checks, list) or not raw_checks:
        return manual
    built = [_check(c) for c in raw_checks]
    if None in built:
        warnings.append(f"{where}: 対応していない判定があるため手動確認にしました")
        return manual
    if said is None:
        warnings.append(f"{where}: 字幕の時刻がないため判定の根拠を確かめられず、手動確認にしました")
        return manual
    unsaid = sorted({n for c in built for n in numbers_in(c) if n not in IMPLICIT and n not in said})
    if unsaid:
        shown = "、".join(f"{n:g}" for n in unsaid[:5])
        warnings.append(f"{where}: 字幕にない数値（{shown}）を含むため手動確認にしました")
        return manual
    validation = {"type": "scene", "checks": built}
    try:
        checks.parse_validation(json.loads(json.dumps(validation)))
    except checks.CheckError as exc:
        warnings.append(f"{where}: 判定の形式が正しくないため手動確認にしました（{exc.path}）")
        return manual
    return validation


def build(answer, video_id, lesson_id, cues, title=None):
    """(lesson dict, warnings) or GenerationError."""
    if not isinstance(answer, dict) or not isinstance(answer.get("steps"), list):
        raise GenerationError("回答に steps がありません")
    if not answer["steps"]:
        raise GenerationError("回答に手順がありません")
    if len(answer["steps"]) > MAX_STEPS:
        raise GenerationError(f"手順が多すぎます（{MAX_STEPS}まで）")
    first, last = cues[0].start, max(c.end for c in cues)
    warnings, steps, ids = [], [], set()
    for i, raw in enumerate(answer["steps"]):
        where = f"ステップ{i + 1}"
        if not isinstance(raw, dict):
            raise GenerationError(f"{where} が読み取れません")
        step_title, instruction = _text(raw.get("title")), _text(raw.get("instruction"))
        if not step_title or not instruction:
            raise GenerationError(f"{where} に title か instruction がありません")
        step_id = raw.get("id") if isinstance(raw.get("id"), str) and ID.fullmatch(raw["id"]) else None
        if step_id is None or step_id in ids:
            step_id = f"step-{i + 1}"
            while step_id in ids:
                step_id += "-x"
        ids.add(step_id)
        step = {"id": step_id, "title": step_title, "instruction": instruction}
        explanation = _text(raw.get("explanation"))
        if explanation:
            step["explanation"] = explanation
        for key in ("shortcut", "hints"):
            values = _texts(raw.get(key))
            if values:
                step[key] = values
        start, end = raw.get("start"), raw.get("end")
        said = None
        if (type(start) in (int, float) and type(end) in (int, float)
                and first - MARGIN <= start < end <= last + MARGIN):
            step["timestamp"] = {"start": max(0, start), "end": end}
            said = set()
            for cue in cues:
                if cue.end >= start - MARGIN and cue.start <= end + MARGIN:
                    said |= spoken_numbers(cue.text)
        else:
            warnings.append(f"{where}: 字幕の範囲にない時刻のため、動画の区間を付けませんでした")
        step["validation"] = _validation(raw.get("checks"), said, where, warnings)
        steps.append(step)
    lesson = {"schema_version": 1, "id": lesson_id,
              "title": _text(title) or _text(answer.get("title")) or "生成した教材",
              "source": {"type": "youtube", "video_id": video_id},
              "steps": steps}
    objectives = _texts(answer.get("objectives"))
    if objectives:
        lesson["objectives"] = objectives
    try:
        loader.load_lesson(json.dumps(lesson, ensure_ascii=False))
    except errors.InvalidLesson as exc:
        raise GenerationError(f"生成した教材が検証を通りませんでした: {exc}") from exc
    return lesson, warnings
