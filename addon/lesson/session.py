# SPDX-License-Identifier: GPL-3.0-or-later
from threading import RLock

from .errors import InvalidTransition, LessonError, StaleRevision
from .loader import load_lesson


class Session:
    def __init__(self):
        self.lock = RLock()
        self.revision = 0
        self._reset(None)

    def _reset(self, lesson):
        self.lesson = lesson
        self.state = "ready" if lesson else "idle"
        self.index = 0
        self.done = set()
        self.hints = {}

    def status(self):
        with self.lock:
            info = dict(state=self.state, revision=self.revision)
            if not self.lesson:
                return info
            step = self.lesson.steps[self.index]
            shown = self.hints.get(self.index, 0)
            return dict(info, title=self.lesson.title, objectives=self.lesson.objectives,
                        steps=[s.title for s in self.lesson.steps], index=self.index,
                        done=sorted(self.done), instruction=step.instruction,
                        explanation=step.explanation, shortcut=step.shortcut,
                        hints=step.hints[:shown], more=shown < len(step.hints))

    def apply(self, action, value=None, revision=None):
        with self.lock:
            if revision is not None and revision != self.revision:
                raise StaleRevision("進捗が変わりました。表示を確認してください")
            if action == "load":
                self._reset(load_lesson(value))
            elif action == "stop":
                self._reset(None)
            elif action == "start" and self.state in ("ready", "completed"):
                self._reset(self.lesson)
                self.state = "running"
            elif action == "resume" and self.state == "paused":
                self.state = "running"
            elif self.state == "running":
                self._navigate(action, value)
            else:
                raise InvalidTransition("現在の状態では操作できません")
            self.revision += 1
            return self.status()

    def _navigate(self, action, value):
        steps = self.lesson.steps
        if action == "pause":
            self.state = "paused"
        elif action == "hint":
            count = self.hints.get(self.index, 0)
            self.hints[self.index] = min(count + 1, len(steps[self.index].hints))
        elif action == "complete-step":
            self.done.add(self.index)
            if len(self.done) == len(steps):
                self.state = "completed"
            else:
                while self.index in self.done:
                    self.index = (self.index + 1) % len(steps)
        elif action == "select" and type(value) is int and 0 <= value < len(steps):
            self.index = value
        else:
            raise LessonError("ステップを確認してください")
