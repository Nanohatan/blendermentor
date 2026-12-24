# SPDX-License-Identifier: GPL-3.0-or-later
"""Is a generated check backed by what the video says?

A check is kept only when each of its values is said in the subtitles of
its own step: numbers with a sign and a unit that fit the field (a length
in metres or without unit for a location, degrees for a rotation, "倍" for
a scale, a count word for counts), the mode by its name, an object type
other than a mesh by its name. Anything else is reported, and the caller
leaves the step to be checked by hand. No unit conversion is attempted:
"5 cm" never backs a dimension of 0.05 or 5.
"""
import re
import unicodedata

UNITS = {
    "length": ("メートル", "m"),
    "angle": ("度", "°", "deg"),
    "factor": ("倍",),
    "count": ("個", "つ", "本", "枚", "コ", "頂点", "面", "辺"),
    "foreign": ("センチ", "ミリ", "キロ", "パーセント", "インチ", "cm", "mm", "km", "%", "秒", "分",
                "fps", "px"),
}
_UNIT_OF = {word: cls for cls, words in UNITS.items() for word in words}
_UNIT_RE = "|".join(sorted(map(re.escape, _UNIT_OF), key=len, reverse=True))
TOKEN = re.compile(r"(?P<sign>マイナス|-)?\s*(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>" + _UNIT_RE + r")?")
FIELD_UNITS = {
    "location": {"none", "length"}, "dimensions": {"none", "length"},
    "rotation": {"none", "angle"}, "scale": {"none", "factor"}, "count": {"none", "count"},
}
FIELD_LABELS = {"location": "位置", "dimensions": "寸法", "rotation": "回転", "scale": "スケール",
                "count": "件数", "vertices": "頂点数", "faces": "面数"}
MODE_WORDS = {
    "OBJECT": ("オブジェクトモード", "object mode"),
    "EDIT_MESH": ("編集モード", "エディットモード", "edit mode"),
    "SCULPT": ("スカルプト", "sculpt"),
    "PAINT_VERTEX": ("頂点ペイント", "vertex paint"),
    "PAINT_WEIGHT": ("ウェイトペイント", "weight paint"),
    "PAINT_TEXTURE": ("テクスチャペイント", "texture paint"),
}
TYPE_WORDS = {
    "CAMERA": ("カメラ", "camera"), "LIGHT": ("ライト", "light"), "EMPTY": ("エンプティ", "empty"),
    "CURVE": ("カーブ", "curve"), "FONT": ("テキスト", "text"), "ARMATURE": ("アーマチュア", "armature"),
}


def normalize(text):
    return unicodedata.normalize("NFKC", text).replace("−", "-").lower()


def tokens(text):
    """{(signed value, unit class)} said in ``text``."""
    found = set()
    for m in TOKEN.finditer(normalize(text)):
        value = float(m.group("num")) * (-1 if m.group("sign") else 1)
        found.add((value, _UNIT_OF.get(m.group("unit"), "none")))
    return found


def _said(value, field, said):
    classes = FIELD_UNITS["count" if field in ("vertices", "faces") else field]
    return any(abs(v - value) < 1e-9 and cls in classes for v, cls in said)


def _number(value):
    return type(value) in (int, float)


# The value an axis keeps when the video only talks about another axis:
# "raise by 1.05" is location [0, 0, 1.05], "scale Z by 0.05" is [1, 1, 0.05].
NEUTRAL = {"location": 0, "rotation": 0, "scale": 1}


def _vector(values, field, said):
    """Unsaid components. A neutral component counts as said only next to a
    said component that is not neutral."""
    if not isinstance(values, list) or not all(map(_number, values)):
        return []  # the add-on's validation rejects the shape
    neutral = NEUTRAL.get(field)
    moved = [v for v in values if v != neutral]
    missing = [v for v in moved if not _said(v, field, said)]
    rest = [v for v in values if v == neutral]
    if rest and (not moved or len(missing) == len(moved)) and not _said(neutral, field, said):
        missing.append(neutral)
    return [f"{FIELD_LABELS[field]} {v:g}" for v in missing]


def unsupported(check, text):
    """What in ``check`` the subtitle ``text`` does not say (empty: all backed)."""
    said, low = tokens(text), normalize(text)
    problems = []
    if check.get("check") == "mode":
        if not any(word in low for word in MODE_WORDS.get(check.get("mode"), ())):
            problems.append(f"モード {check.get('mode')}")
    if "count" in check and _number(check["count"]) and not _said(check["count"], "count", said):
        problems.append(f"件数 {check['count']:g}")
    match = check.get("match") if isinstance(check.get("match"), dict) else {}
    kind = match.get("type")
    if kind not in (None, "MESH") and not any(w in low for w in TYPE_WORDS.get(kind, ())):
        problems.append(f"種類 {kind}")
    for field in ("location", "rotation", "scale", "dimensions"):
        if field in match:
            problems += _vector(match[field], field, said)
    for field in ("vertices", "faces"):
        if field in match and _number(match[field]) and not _said(match[field], field, said):
            problems.append(f"{FIELD_LABELS[field]} {match[field]:g}")
    for point in check.get("locations") or ():
        problems += _vector(point, "location", said)
    return problems
