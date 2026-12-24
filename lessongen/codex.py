# SPDX-License-Identifier: GPL-3.0-or-later
"""Run an authenticated `codex exec` non-interactively.

No shell is involved: the command is an argument list and the prompt goes
through stdin, so nothing in the subtitles can be expanded or executed by
a shell. Codex runs in a read-only sandbox inside an empty temporary
directory, without persisting a session.
"""
import json
import subprocess
import tempfile
from pathlib import Path

from .prompt import ANSWER_SCHEMA


class GenerationError(RuntimeError):
    pass


def run(prompt, codex="codex", model=None, timeout=600):
    """Codex's final answer, parsed as JSON."""
    with tempfile.TemporaryDirectory(prefix="lessongen-") as work:
        work = Path(work)
        schema = work / "answer.schema.json"
        schema.write_text(json.dumps(ANSWER_SCHEMA), encoding="utf-8")
        answer = work / "answer.json"
        empty = work / "workspace"
        empty.mkdir()
        command = [codex, "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral",
                   "--cd", str(empty), "--output-schema", str(schema),
                   "--output-last-message", str(answer), "--color", "never"]
        if model:
            command += ["--model", model]
        command.append("-")  # read the prompt from stdin
        try:
            done = subprocess.run(command, input=prompt, text=True, encoding="utf-8",
                                  capture_output=True, timeout=timeout, shell=False, cwd=empty)
        except FileNotFoundError as exc:
            raise GenerationError(f"codex コマンドが見つかりません: {codex}") from exc
        except subprocess.TimeoutExpired as exc:
            raise GenerationError(f"codex exec が {timeout} 秒以内に終わりませんでした") from exc
        if done.returncode != 0:
            tail = (done.stderr or "").strip().splitlines()[-3:]
            raise GenerationError("codex exec が失敗しました（終了コード "
                                  f"{done.returncode}）: " + " / ".join(tail))
        try:
            text = answer.read_text(encoding="utf-8")
        except OSError as exc:
            raise GenerationError("codex exec の回答がありません") from exc
    try:
        return json.loads(text)
    except ValueError as exc:
        raise GenerationError("codex exec の回答が JSON ではありません") from exc
