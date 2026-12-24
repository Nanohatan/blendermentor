# SPDX-License-Identifier: GPL-3.0-or-later
"""Timed subtitles (SRT / WebVTT) as plain data, and time-based chunks.

Subtitle text is data from a third party: it is only ever carried as
strings, never interpreted.
"""
import html
import re
from dataclasses import dataclass

MAX_BYTES = 2 * 1024 * 1024
MAX_CUES = 5000
MAX_CUE_TEXT = 500
MAX_SECONDS = 86400

TIME = re.compile(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")
ARROW = re.compile(r"^\s*(\S+)\s+-->\s+(\S+)")
TAG = re.compile(r"<[^<>]*>")  # never spans another "<": linear on unclosed tags


class SubtitleError(ValueError):
    pass


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


def _seconds(text):
    match = TIME.fullmatch(text)
    if not match:
        raise SubtitleError(f"時刻を読み取れません: {text[:40]}")
    hours, minutes, secs, millis = match.groups()
    if int(minutes) >= 60 or int(secs) >= 60:
        raise SubtitleError(f"時刻を読み取れません: {text[:40]}")
    return int(hours or 0) * 3600 + int(minutes) * 60 + int(secs) + int(millis.ljust(3, "0")) / 1000


def _clean(lines):
    text = " ".join(TAG.sub("", line).strip() for line in lines)
    text = html.unescape(re.sub(r"\s+", " ", text)).strip()
    return "".join(c for c in text if c.isprintable())[:MAX_CUE_TEXT]


def parse(raw):
    """Cues of an SRT or WebVTT file (bytes or str), sorted by start time.

    Cue numbers, VTT headers, NOTE/STYLE/REGION blocks, cue settings and
    markup are dropped; repeated rolling captions are merged.
    """
    if isinstance(raw, bytes):
        if len(raw) > MAX_BYTES:
            raise SubtitleError("字幕ファイルが大きすぎます（2MBまで）")
        try:
            raw = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise SubtitleError("字幕はUTF-8で保存してください") from exc
    if not isinstance(raw, str):
        raise SubtitleError("字幕を読み取れません")
    blocks = re.split(r"\n\s*\n", raw.replace("\r\n", "\n").replace("\r", "\n").strip())
    cues = []
    for block in blocks:
        lines = block.split("\n")
        if lines[0].startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue
        timing = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing is None:
            continue
        match = ARROW.match(lines[timing])
        if not match:
            raise SubtitleError(f"時刻の行を読み取れません: {lines[timing][:40]}")
        start, end = _seconds(match.group(1)), _seconds(match.group(2))
        if not 0 <= start < end <= MAX_SECONDS:
            raise SubtitleError(f"時刻の範囲が不正です: {lines[timing][:40]}")
        text = _clean(lines[timing + 1:])
        if not text:
            continue
        cues.append(Cue(start, end, text))
        if len(cues) > MAX_CUES:
            raise SubtitleError(f"字幕が多すぎます（{MAX_CUES}件まで）")
    if not cues:
        raise SubtitleError("字幕に時刻付きの文がありません")
    merged = []
    for cue in sorted(cues, key=lambda c: (c.start, c.end)):
        # Rolling captions repeat a line that overlaps or touches the last one.
        if merged and merged[-1].text == cue.text and cue.start <= merged[-1].end + 0.5:
            merged[-1] = Cue(merged[-1].start, max(cue.end, merged[-1].end), cue.text)
        else:
            merged.append(cue)
    return merged


def chunks(cues, target=90.0, gap=2.0):
    """Split cues into consecutive time ranges of about ``target`` seconds.

    A chunk closes at the first pause of at least ``gap`` seconds after the
    target length, or at twice the target, so a chunk boundary rarely cuts
    a sentence. Times are kept exactly.
    """
    result, current = [], []
    for cue in cues:
        if current:
            length = cue.start - current[0].start
            pause = cue.start - current[-1].end
            if (length >= target and pause >= gap) or length >= 2 * target:
                result.append(current)
                current = []
        current.append(cue)
    if current:
        result.append(current)
    return [{"start": c[0].start, "end": max(x.end for x in c),
             "text": [{"start": x.start, "end": x.end, "text": x.text} for x in c]} for c in result]
