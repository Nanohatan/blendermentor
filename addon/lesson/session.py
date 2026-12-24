# SPDX-License-Identifier: GPL-3.0-or-later
import secrets
from threading import RLock

from .checks import PASS, is_automatic
from .errors import InvalidTransition, LessonError, StaleRevision
from .loader import load_lesson

STATE_NAMES = {"idle": "教材なし", "ready": "開始前", "running": "実行中",
               "paused": "中断中", "completed": "完了"}
ACTION_NAMES = {"load": "教材の読み込み", "stop": "終了", "start": "開始", "resume": "再開",
                "pause": "中断", "hint": "ヒント", "complete-step": "完了", "select": "ステップ選択",
                "auto-complete": "自動完了"}
# Action -> states in which it is allowed. Loading is refused while a lesson is
# running or paused so progress is never discarded implicitly; stop first.
ALLOWED = {
    "load": ("idle", "ready", "completed"),
    "stop": tuple(STATE_NAMES),
    "start": ("ready", "completed"),
    "resume": ("paused",),
    "pause": ("running",),
    "hint": ("running",),
    "complete-step": ("running",),
    "select": ("running",),
    # Internal: only the main-thread monitor calls it (never HTTP or the panel).
    "auto-complete": ("running",),
}


class Session:
    def __init__(self):
        self.lock = RLock()
        # A new id per Session (i.e. per Blender run): revision numbers restart
        # at 0, so a view from an earlier run must not match a new session.
        self.generation = secrets.token_hex(4)
        self.revision = 0
        self.judgement = 0
        # visit: bumped whenever the learner arrives at a step afresh (another
        # step, lesson or state), not by hints or judgements. Views restart
        # per-step media on it, even if intermediate states were never seen.
        self.visit = 0
        self._reset(None)

    def _reset(self, lesson):
        self.lesson = lesson
        self.state = "ready" if lesson else "idle"
        self.index = 0
        self.done = set()
        self.auto = set()       # steps completed by a passing scene check, not by hand
        self.hints = {}
        self.feedback = None    # latest judgement of the current step, see set_feedback
        self.feedback_seq = getattr(self, "feedback_seq", 0) + 1

    def _snapshot(self):
        return (id(self.lesson), self.state, self.index, frozenset(self.done),
                frozenset(self.auto), frozenset(self.hints.items()))

    def status(self):
        with self.lock:
            info = dict(state=self.state, revision=self.revision, session=self.generation,
                        feedback_seq=self.feedback_seq, visit=self.visit)
            if not self.lesson:
                return info
            step = self.lesson.steps[self.index]
            shown = self.hints.get(self.index, 0)
            return dict(info, title=self.lesson.title, objectives=self.lesson.objectives,
                        steps=[s.title for s in self.lesson.steps], index=self.index,
                        done=sorted(self.done), auto=sorted(self.auto),
                        graded=is_automatic(step.validation),
                        feedback=({"result": self.feedback["result"],
                                   "messages": self.feedback["messages"]}
                                  if self._feedback_current(exact=False) else None),
                        video_id=self.lesson.source["video_id"] if self.lesson.source else None,
                        segment=([step.timestamp["start"], step.timestamp["end"]]
                                 if self.lesson.source and step.timestamp else None),
                        instruction=step.instruction,
                        explanation=step.explanation, shortcut=step.shortcut,
                        hints=step.hints[:shown], more=shown < len(step.hints))

    # A grading token names one judgement: this session, this revision (any
    # navigation, pause, restart or completion changes it), this step and a
    # judgement number issued by grading_target(). Results and
    # auto-completion are accepted only for the latest token, so a judgement
    # started before the learner moved, restarted or completed the step, or
    # overtaken by a newer judgement, can never complete it.
    def _token(self):
        return (self.generation, self.revision, self.index, self.judgement)

    def _open_for_grading(self):
        return (self.state == "running" and self.index not in self.done
                and is_automatic(self.lesson.steps[self.index].validation))

    def _feedback_current(self, exact=True):
        """Feedback recorded for the latest judgement (exact) or, for display,
        for any judgement of the current step that has not been superseded yet."""
        if self.feedback is None or not self._open_for_grading():
            return False
        token = self.feedback["token"]
        return token == self._token() if exact else token[:3] == self._token()[:3]

    def grading_target(self):
        """(token, validation) of a step waiting for a scene check, else None."""
        with self.lock:
            if not self._open_for_grading():
                return None
            self.judgement += 1
            return self._token(), self.lesson.steps[self.index].validation

    def set_feedback(self, token, result):
        """Record a judgement for ``token``; ignored once the token is outdated.

        Feedback is not part of the revision: it changes as the learner works
        and must not make their next click stale. feedback_seq tells views
        to redraw.
        """
        with self.lock:
            if token != self._token() or not self._open_for_grading():
                return False
            feedback = {"token": token, "result": result["result"],
                        "messages": list(result["messages"])}
            shown = self.feedback if self._feedback_current(exact=False) else None
            if shown is None or (shown["result"], shown["messages"]) != (
                    feedback["result"], feedback["messages"]):
                self.feedback_seq += 1  # only a visible change redraws the views
            self.feedback = feedback
            return True

    def current_step(self):
        """The step being worked on, or None when no lesson is running."""
        with self.lock:
            return self.lesson.steps[self.index] if self.state == "running" else None

    def tag(self):
        """Version tag for ETag / If-Match: generation and revision."""
        with self.lock:
            return f"{self.generation}.{self.revision}"

    def _check(self, action, revision, generation=None):
        if generation is not None and generation != self.generation:
            raise StaleRevision("Blenderが再起動されたため進捗が変わりました。表示を確認してください")
        if revision is not None and revision != self.revision:
            raise StaleRevision("進捗が変わりました。表示を確認してください")
        if self.state not in ALLOWED[action]:
            hint = "先にレッスンを終了してください" if action == "load" else "表示を確認してください"
            raise InvalidTransition(
                f"{STATE_NAMES[self.state]}のため{ACTION_NAMES[action]}はできません。{hint}")

    def apply(self, action, value=None, revision=None, generation=None):
        if action not in ALLOWED:
            raise LessonError("不明な操作です")
        lesson = None
        if action == "load":
            with self.lock:
                self._check(action, revision, generation)
            # Parse up to 1 MiB outside the lock so Blender's panel drawing,
            # which reads status() on the main thread, is not held up.
            lesson = load_lesson(value)
        with self.lock:
            self._check(action, revision, generation)
            before = self._snapshot()
            place = (id(self.lesson), self.state, self.index)
            if action == "load":
                self._reset(lesson)
            elif action == "stop":
                self._reset(None)
            elif action == "start":
                self._reset(self.lesson)
                self.state = "running"
            elif action == "resume":
                self.state = "running"
            else:
                self._navigate(action, value)
            # A request that changes nothing (last hint already shown, selecting
            # the current step, stop while idle) keeps the revision, so other
            # open views are not made stale for no reason.
            if self._snapshot() != before:
                self.revision += 1
            if (id(self.lesson), self.state, self.index) != place:
                self.visit += 1
            return self.status()

    def _navigate(self, action, value):
        steps = self.lesson.steps
        if action == "pause":
            self.state = "paused"
        elif action == "hint":
            count = self.hints.get(self.index, 0)
            self.hints[self.index] = min(count + 1, len(steps[self.index].hints))
            if not self.hints[self.index]:
                del self.hints[self.index]
        elif action in ("complete-step", "auto-complete"):
            if action == "auto-complete":
                # Only the current token, and only after a PASS was recorded
                # for it: a stale, repeated or never-passed judgement completes
                # nothing. The revision bump below then retires the token.
                if (value != self._token() or not self._feedback_current()
                        or self.feedback["result"] != PASS):
                    raise InvalidTransition("最新の判定で合格していないため自動完了しません")
                self.auto.add(self.index)
            else:
                self.auto.discard(self.index)
            self.done.add(self.index)
            if len(self.done) == len(steps):
                self.state = "completed"
            else:
                while self.index in self.done:
                    self.index = (self.index + 1) % len(steps)
        elif type(value) is int and 0 <= value < len(steps):  # select
            self.index = value
        else:
            raise LessonError("ステップを確認してください")
