# SPDX-License-Identifier: GPL-3.0-or-later
"""Is a generated check backed by what the video says?

The checks come from a language model; the subtitles are the only facts.
A check is kept only when the subtitles of its own step say each part of
it, read conservatively:

- Numbers keep their sign and unit, and the unit must fit the field: a
  length (m or none) for locations and sizes, degrees for rotations, none
  or "倍" for scales, a counter word for counts ("個", "つ", "本" ...),
  "頂点" for vertex counts and "面" for face counts. No conversion: "5 cm"
  backs nothing.
- Each value is used at most as often as it is said ("2 × 2 × 0.1" backs
  [2, 2, 0.1], not [2, 2, 2]).
- Moves, rotations and scales also need their operation (G / 移動,
  R / 回転, S / 拡大・縮小 ...) and every changed axis named (X / Y / Z),
  except a uniform change of all three axes said as such ("全体", "均等").
  Unchanged axes (location/rotation 0, scale 1) need no words.
- Several locations need their number said as a count.
- Modes and object types other than meshes need their name, as a word
  (not inside another word) and in a sentence that does not negate it.

Anything else is reported and the caller leaves the step to be checked by
hand. This is a filter against invention, not an understanding of the
video: it may reject correct checks, which then become manual.
"""
import re
import unicodedata
from collections import Counter

UNITS = {
    "length": ("メートル", "m"),
    "angle": ("度", "°", "deg"),
    "factor": ("倍",),
    "objects": ("個", "つ", "本", "枚", "コ", "体", "箇所", "か所"),
    "vertex": ("頂点",),
    "face": ("面",),
    "foreign": ("センチ", "ミリ", "キロ", "パーセント", "インチ", "cm", "mm", "km", "%", "秒", "分",
                "fps", "px", "辺"),
}
_UNIT_OF = {word: cls for cls, words in UNITS.items() for word in words}
_UNIT_RE = "|".join(sorted(map(re.escape, _UNIT_OF), key=len, reverse=True))
# A number is read whole: never from the middle of "0.5", ".5" or "1.2.3".
TOKEN = re.compile(r"(?P<sign>マイナス|-)?\s*(?<![\d.])(?P<num>\d+(?:\.\d+)?)(?![\d.])\s*(?P<unit>"
                   + _UNIT_RE + r")?")
FIELD_UNITS = {
    "location": {"none", "length"}, "dimensions": {"none", "length"}, "rotation": {"angle"},
    "scale": {"none", "factor"}, "count": {"objects"}, "vertices": {"vertex"}, "faces": {"face"},
}
FIELD_LABELS = {"location": "位置", "dimensions": "寸法", "rotation": "回転", "scale": "スケール",
                "count": "件数", "vertices": "頂点数", "faces": "面数"}
OPERATION_WORDS = {
    "location": ("移動", "動か", "位置", "置", "key:g"),
    "rotation": ("回転", "傾け", "key:r"),
    "scale": ("スケール", "拡大", "縮小", "倍", "key:s"),
    "dimensions": ("寸法", "大きさ", "サイズ", "厚さ", "厚み", "幅", "高さ", "奥行", "×"),
}
NEUTRAL = {"location": 0, "rotation": 0, "scale": 1}
# A reset said as the destination: "原点に戻す", not "原点から上に".
RESET_WORDS = {"location": re.compile(r"原点\s*(?:に|へ|まで)"),
               "rotation": re.compile(r"リセット|元に戻|初期の?(?:状態|値)に"),
               "scale": re.compile(r"リセット|元に戻|初期の?(?:状態|値)に")}
SIZE_ROW = re.compile(r"(\d+(?:\.\d+)?)\s*[×x*]\s*(\d+(?:\.\d+)?)\s*[×x*]\s*(\d+(?:\.\d+)?)")
UNIFORM_WORDS = ("全体", "均等", "全方向", "すべての軸", "全ての軸", "uniform")
# Lines that negate or forbid something back nothing at all ("移動しないで",
# "入らずに"); "まず" (first) is not a negation.
NEGATION = re.compile(r"ない|ません|なし|せず|ずに|ずと|ぬ|ないで|禁止|don't|do not|never|without"
                      # "動かさず、" / "入らず。" but not "まず、" or "必ず、"
                      r"|(?<!ま)(?<!必)(?<!かなら)ず(?=[、。,，\s]|$)")
SENTENCE = re.compile(r"[。!?！？\n]+")
CLAUSE = re.compile(r"[、，]|,(?!\d)")
AXIS_MENTION = re.compile(r"(?<![a-z0-9])([xyz])(?![a-z0-9])|([xyz])軸")
MODE_WORDS = {
    "OBJECT": ("オブジェクトモード", "object mode"),
    "EDIT_MESH": ("編集モード", "エディットモード", "edit mode"),
    "SCULPT": ("スカルプトモード", "sculpt mode"),
    "PAINT_VERTEX": ("頂点ペイント", "vertex paint"),
    "PAINT_WEIGHT": ("ウェイトペイント", "weight paint"),
    "PAINT_TEXTURE": ("テクスチャペイント", "texture paint"),
}
TYPE_WORDS = {
    "CAMERA": ("カメラ", "camera"), "LIGHT": ("ライト", "light"), "EMPTY": ("エンプティ", "empty"),
    "CURVE": ("カーブ", "curve"), "FONT": ("テキストオブジェクト", "text object"),
    "ARMATURE": ("アーマチュア", "armature"),
}
AXES = "xyz"


def normalize(text):
    return unicodedata.normalize("NFKC", text).replace("−", "-").lower()


def _word(word):
    """A pattern for ``word`` as a whole word: a key letter, a katakana or a Latin word."""
    if word.startswith("key:"):
        return re.compile(rf"(?<![a-z0-9]){word[4:]}(?![a-z0-9])")
    if word.isascii():
        return re.compile(rf"(?<![a-z]){re.escape(word)}(?![a-z])")
    return re.compile(rf"(?<![ァ-ヶー]){re.escape(word)}(?![ァ-ヶー])")


def _mentions(text, words):
    return any(_word(w).search(text) for w in words)


def axis_values(text):
    """{(axis, value, unit class)}: numbers paired with the one axis named
    around them. A sentence naming a single axis pairs all its numbers with
    it ("Z キーで、板を 1.05 上に"); a sentence naming several is split at
    its commas and only clauses naming a single axis pair ("X に 2、Y に 3").
    Anything less clear pairs nothing."""
    pairs = set()
    for sentence in SENTENCE.split(text):
        for part in [sentence] if len(_axes(sentence)) == 1 else CLAUSE.split(sentence):
            axes = _axes(part)
            if len(axes) == 1:
                axis = axes.pop()
                pairs |= {(axis, value, cls) for value, cls in tokens(part)}
    return pairs


def _axes(text):
    return {m.group(1) or m.group(2) for m in AXIS_MENTION.finditer(text)}


def tokens(text):
    """Counter of (signed value, unit class) said in ``text``."""
    found = Counter()
    for m in TOKEN.finditer(text):
        value = float(m.group("num")) * (-1 if m.group("sign") else 1)
        found[(value, _UNIT_OF.get(m.group("unit"), "none"))] += 1
    return found


def _times_said(value, field, said):
    return sum(n for (v, cls), n in said.items() if abs(v - value) < 1e-9 and cls in FIELD_UNITS[field])


def about(text, field):
    """The sentences of ``text`` that talk about ``field``'s operation and no
    other one: in "寸法は X に 2。位置は X に 3 移動" the 3 is a move, not a
    size, and a sentence naming both backs neither."""
    others = [words for op, words in OPERATION_WORDS.items() if op != field]
    return "\n".join(sentence for sentence in SENTENCE.split(text)
                     if _mentions(sentence, OPERATION_WORDS[field])
                     and not any(_mentions(sentence, words) for words in others))


def _paired(pairs, axis, value, field):
    return any(a == axis and abs(v - value) < 1e-9 and cls in FIELD_UNITS[field] for a, v, cls in pairs)


def _in_order(values, text):
    """The three sizes said as a row in this order: "2 × 2 × 0.1"."""
    return any(all(abs(float(n) - v) < 1e-9 for n, v in zip(m.groups(), values))
               for m in SIZE_ROW.finditer(text))


def _vector(values, field, text, needed, single=True):
    """Problems of one vector; the values it needs are added to ``needed``
    (a Counter of (field, value)) so uses across vectors are counted together."""
    label = FIELD_LABELS[field]
    text = about(text, field)   # a size is never backed by what is said about a move
    pairs = axis_values(text)
    problems = []
    if field in OPERATION_WORDS and not _mentions(text, OPERATION_WORDS[field]):
        problems.append(f"{label}の操作")
    if field == "dimensions":
        # Sizes keep their axes: "X 2、Y 3" or "2 × 3 × 1" backs [2, 3, 1], not [3, 2, 1].
        if not (_in_order(values, text) or all(_paired(pairs, a, v, field) for a, v in zip(AXES, values))):
            problems.append(f"{label}の軸と値")
        needed.update((field, v) for v in values)
        return problems
    neutral = NEUTRAL[field]
    changed = [(axis, v) for axis, v in zip(AXES, values) if v != neutral]
    # An axis left unchanged must not be one the video changes:
    # "X に 2、Z に 1" does not back [2, 0, 0].
    for axis, v in zip(AXES, values):
        if v == neutral and any(a == axis and abs(said - neutral) > 1e-9 and cls in FIELD_UNITS[field]
                                for a, said, cls in pairs):
            problems.append(f"{label}の{axis.upper()}軸")
    # Two different values for one axis ("Z に 2。さらに Z に 3") leave the
    # final state unknown: the first would pass halfway through.
    for axis in AXES if single else ():   # several locations legitimately differ
        if len({said for a, said, cls in pairs if a == axis and cls in FIELD_UNITS[field]}) > 1:
            problems.append(f"{label}の{axis.upper()}軸の最終値")
    if not changed:
        # All axes unchanged: only a reset said as such ("原点に", "回転をリセット",
        # or each axis with its neutral value) backs it, not one axis "は0のまま",
        # and only when nothing else is said about this operation afterwards.
        sentences = [sentence for sentence in text.split("\n") if sentence]
        if not (all(_paired(pairs, a, neutral, field) for a in AXES)
                or (len(sentences) == 1 and RESET_WORDS[field].search(text))):
            problems.append(f"{label} {neutral:g}（すべての軸）")
        return problems
    uniform = len(changed) == 3 and len({v for _, v in changed}) == 1 and _mentions(text, UNIFORM_WORDS)
    if not uniform:
        # Each changed value must be said for its own axis:
        # "X に 2、Y に 3" backs [2, 3, 0], not [3, 2, 0].
        for axis, value in changed:
            if not _paired(pairs, axis, value, field):
                problems.append(f"{label}の{axis.upper()}軸と値 {value:g}")
    for _, value in ([changed[0]] if uniform else changed):
        needed[(field, value)] += 1
    return problems


# What a check must look at when the step's lines name an operation or a mode.
COVERS = {"location": {"location", "locations"}, "rotation": {"rotation"},
          "scale": {"scale", "dimensions"}, "dimensions": {"dimensions", "scale"}}


def uncovered(checks, cues):
    """What the step's lines ask for that its ``checks`` do not look at.

    A check that only asks "is there one mesh" passes before the learner
    has done anything; when the video says to move, rotate, scale or size
    something, or names a mode, the checks must include it."""
    every = [normalize(c) for c in cues]
    lines = [line for line in every if not NEGATION.search(line)]
    text = "\n".join(lines)
    problems = []
    # A negating line that names an operation or a mode may hide an instruction
    # ("削除しないで Z に 2 移動"): its words are not read, so the step is manual.
    if any(NEGATION.search(line) and (any(_mentions(line, w) for w in OPERATION_WORDS.values())
                                       or any(_mentions(line, w) for w in MODE_WORDS.values()))
           for line in every):
        problems.append("打ち消しを含む指示")
    looked = set()
    for check in checks:
        for key in ("match", "active"):
            looked |= set(check.get(key) or {})
        if check.get("locations"):
            looked.add("locations")
        if check["check"] == "mode":
            looked.add("mode")
    problems += [f"{FIELD_LABELS[op]}の操作" for op, words in OPERATION_WORDS.items()
                 if _mentions(text, words) and not looked & COVERS[op]]
    # Sizes stand for a scaling only when said after it, as its result
    # ("S、Z で 0.05。…寸法は 2 × 2 × 0.1"), not the size before it.
    if _mentions(text, OPERATION_WORDS["scale"]) and "scale" not in looked and "dimensions" in looked:
        sentences = SENTENCE.split(text)
        last = max(i for i, sentence in enumerate(sentences) if _mentions(sentence, OPERATION_WORDS["scale"]))
        after = "\n".join(sentences[last + 1:])
        for check in checks:
            for key in ("match", "active"):
                size = (check.get(key) or {}).get("dimensions")
                if size and _vector(size, "dimensions", after, Counter()):
                    problems.append("拡大縮小の結果")
    if "mode" not in looked and any(_named(lines, words) for words in MODE_WORDS.values()):
        problems.append("モード")
    return problems


def _named(lines, words):
    """Some (non-negating) subtitle line names one of ``words``."""
    return any(_mentions(line, words) for line in lines)


def unsupported(check, cues):
    """What in a well-formed ``check`` the step's subtitle lines do not say."""
    lines = [line for line in map(normalize, cues) if not NEGATION.search(line)]
    text = "\n".join(lines)
    said = tokens(text)
    needed = Counter()
    problems = []
    kind = check["check"]
    if kind == "mode" and not _named(lines, MODE_WORDS.get(check["mode"], ())):
        problems.append(f"モード {check['mode']}")
    if "count" in check and _times_said(check["count"], "count", said) < 1:
        problems.append(f"件数 {check['count']:g}")
    for key in ("match", "active"):
        match = check.get(key) or {}
        if match.get("type") not in (None, "MESH") and not _named(lines, TYPE_WORDS.get(match["type"], ())):
            problems.append(f"種類 {match['type']}")
        for field in ("location", "rotation", "scale", "dimensions"):
            if field in match:
                problems += _vector(match[field], field, text, needed)
        for field in ("vertices", "faces"):
            if field in match and _times_said(match[field], field, said) < 1:
                problems.append(f"{FIELD_LABELS[field]} {match[field]:g}")
        for field in ("tolerance", "angle_tolerance"):
            if field in match:
                problems.append("許容誤差")  # never from a video
    points = check.get("locations") or []
    if len(points) > 1 and _times_said(len(points), "count", said) < 1:
        problems.append(f"位置の数 {len(points)}")
    for point in points:
        problems += _vector(point, "location", text, needed, single=False)
    problems += [f"{FIELD_LABELS[field]} {value:g}" for (field, value), n in needed.items()
                 if _times_said(value, field, tokens(about(text, field))) < n]
    return problems
