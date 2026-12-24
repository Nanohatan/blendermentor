# SPDX-License-Identifier: GPL-3.0-or-later
"""Watch the current step and complete it automatically when it passes.

Pure Python: the Blender-specific parts (the snapshot function and the
main-thread timer that calls tick()) are injected, so the timing rules can
be tested without Blender.
"""
import time

from .checks import PASS, evaluate
from .errors import InvalidTransition

INTERVAL = 0.25  # seconds between judgements
SETTLE = 0.4     # a step must keep passing this long before it completes


class Monitor:
    def __init__(self, session, capture, clock=time.monotonic, interval=INTERVAL, settle=SETTLE):
        self.session = session
        self.capture = capture
        self.clock = clock
        self.interval = interval
        self.settle = settle
        self.last = None
        self.passing_since = None  # (step key, time of the first PASS in a row)

    def reset(self):
        """Forget the running wait (another file is being loaded)."""
        self.passing_since = None
        self.last = None

    def tick(self):
        """Judge the current step if due; returns the result or None.

        A step completes only after consecutive PASS judgements spanning
        ``settle`` seconds, so a value passing through the target while it
        is being dragged or typed does not complete the step. Any non-PASS
        judgement restarts the wait.
        """
        now = self.clock()
        if self.last is not None and now - self.last < self.interval:
            return None
        self.last = now
        target = self.session.grading_target()
        if target is None:
            self.passing_since = None
            return None
        token, validation = target
        try:
            snapshot = self.capture()
        except Exception:  # an unreadable scene is "cannot judge", never a pass
            snapshot = None
        result = evaluate(validation, snapshot)
        if not self.session.set_feedback(token, result):
            self.passing_since = None
            return result
        step = token[:3]  # session, revision, step: changes on any navigation
        if result["result"] != PASS:
            self.passing_since = None
            return result
        if self.passing_since is None or self.passing_since[0] != step:
            self.passing_since = (step, now)
        if now - self.passing_since[1] >= self.settle:
            self.passing_since = None
            try:
                self.session.apply("auto-complete", token)
            except InvalidTransition:
                pass  # the learner acted meanwhile; the next tick judges afresh
        return result
