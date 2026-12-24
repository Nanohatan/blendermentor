# SPDX-License-Identifier: GPL-3.0-or-later
"""python3 -m lessongen --url URL --subtitles FILE.srt|.vtt --out lessons/NAME.json"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from . import subtitles
from .addon_rules import video
from .build import build
from .codex import GenerationError, run
from .prompt import build_prompt


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="python3 -m lessongen",
        description="YouTube 動画の URL と時刻付き字幕から BlenderMentor の教材 JSON を作ります。")
    parser.add_argument("--url", required=True, help="YouTube 動画の URL")
    parser.add_argument("--subtitles", required=True, type=Path, help="字幕ファイル（.srt / .vtt、UTF-8）")
    parser.add_argument("--out", required=True, type=Path, help="書き出す教材 JSON のパス")
    parser.add_argument("--id", help="教材の id（既定: youtube-<動画ID>）")
    parser.add_argument("--title", help="教材の題名（既定: 生成結果の題名）")
    parser.add_argument("--replace", action="store_true", help="既存の教材を置き換える（成功時のみ）")
    parser.add_argument("--codex", default="codex", help="codex コマンド（既定: codex）")
    parser.add_argument("--model", help="codex exec に渡すモデル名")
    parser.add_argument("--timeout", type=int, default=600, help="codex exec の待ち時間（秒）")
    parser.add_argument("--chunk-seconds", type=float, default=90.0, help="字幕を区切る目安（秒）")
    parser.add_argument("--print-prompt", action="store_true", help="Codex に送る文面を表示して終了")
    return parser.parse_args(argv)


def write_atomically(path, text, replace=False):
    """Publish ``path`` only once the whole file is written.

    Without ``replace`` the file is published with a hard link, which fails
    if ``path`` appeared meanwhile (another run, another user), so an
    existing lesson is never overwritten.
    """
    try:
        handle, temp = tempfile.mkstemp(prefix=".lessongen-", suffix=".json", dir=path.parent)
    except OSError as exc:
        raise GenerationError(f"{path.parent} に書き込めません（{exc.strerror}）") from exc
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        if replace:
            os.replace(temp, path)
        else:
            try:
                os.link(temp, path)
            except FileExistsError as exc:
                raise GenerationError(f"{path} が生成中に作られたため書き出しませんでした") from exc
    except OSError as exc:
        # No fallback to os.replace: without --replace nothing may be overwritten.
        raise GenerationError(f"{path} に書き出せませんでした（{exc.strerror or exc}）") from exc
    finally:
        try:
            Path(temp).unlink(missing_ok=True)
        except OSError as exc:  # keep the original outcome; only report the leftover
            print(f"注意: 一時ファイル {temp} を削除できませんでした（{exc.strerror}）", file=sys.stderr)


def main(argv=None):
    args = parse_args(argv)
    try:
        video_id = video.video_id_from_url(args.url)
        if args.out.suffix != ".json" or not args.out.parent.is_dir():
            raise GenerationError("--out は既存のフォルダ内の .json ファイルを指定してください")
        if args.out.exists() and not args.replace:
            raise GenerationError(f"{args.out} はすでにあります。置き換えるときは --replace を付けてください")
        if not args.subtitles.is_file() or args.subtitles.stat().st_size > subtitles.MAX_BYTES:
            raise GenerationError("字幕ファイルがないか、大きすぎます（2MBまで）")
        cues = subtitles.parse(args.subtitles.read_bytes())
        prompt = build_prompt(subtitles.chunks(cues, target=args.chunk_seconds), video_id)
        if args.print_prompt:
            print(prompt)
            return 0
        answer = run(prompt, codex=args.codex, model=args.model, timeout=args.timeout)
        lesson, warnings = build(answer, video_id, args.id or f"youtube-{video_id}", cues, args.title)
        write_atomically(args.out, json.dumps(lesson, ensure_ascii=False, indent=2) + "\n", args.replace)
    except (ValueError, GenerationError) as exc:  # SubtitleError is a ValueError
        print(f"教材を作れませんでした: {exc}", file=sys.stderr)
        return 1
    for warning in warnings:
        print(f"注意: {warning}", file=sys.stderr)
    graded = sum(1 for s in lesson["steps"] if s["validation"]["type"] == "scene")
    print(f"{args.out} に {len(lesson['steps'])} ステップの教材を書き出しました"
          f"（自動判定 {graded} / 手動確認 {len(lesson['steps']) - graded}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
