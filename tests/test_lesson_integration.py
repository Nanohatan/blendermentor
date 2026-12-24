# SPDX-License-Identifier: GPL-3.0-or-later
"""End-to-end without Blender: generate, load over HTTP, practise, finish.

Blender is replaced by scene snapshots (what lesson/scene.py would copy
from bpy) and Codex by a recorded answer. What this does not cover, and
must be checked in Blender itself, is listed in lessons/README.ja.md.
"""
import json
import unittest
from unittest.mock import patch

from test_lesson import (CORNERS, SAMPLE, TABLETOP, Clock, Session, call, http, monitor_module, obj,
                         scene, server, table_legs, table_scene)
from test_lessongen import GOOD, SRT, step

from lessongen import subtitles
from lessongen.build import build


def generated_lesson():
    """A lesson as `python3 -m lessongen` writes it for the synthetic subtitles."""
    answer = json.loads(json.dumps(GOOD))
    answer["steps"].append(step(4, 20, 24, []))      # a step with nothing to check: manual
    lesson, warnings = build(answer, "M4testVideo", "youtube-M4testVideo", subtitles.parse(SRT.read_bytes()))
    return json.dumps(lesson, ensure_ascii=False).encode(), warnings


class Practice:
    """The learner's Blender, judged by the monitor as the timer would."""

    def __init__(self, session):
        self.clock = Clock()
        self.snapshot = scene()
        self.monitor = monitor_module.Monitor(session, lambda: self.snapshot, clock=self.clock)

    def work(self, snapshot, seconds=1.5):
        self.snapshot = snapshot
        end = self.clock.now + seconds
        while self.clock.now < end:
            self.monitor.tick()
            self.clock.now += 0.1


def status():
    return http("GET", "/api/lesson/status")[2]


class GeneratedLessonEndToEnd(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        patcher = patch.object(server, "session", self.session)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.blender = Practice(self.session)

    def test_generate_load_practise_pause_resume_finish(self):
        raw, warnings = generated_lesson()
        self.assertEqual([], warnings)
        call("load", raw)
        call("start")
        now = status()
        self.assertEqual(("running", "M4testVideo", [5, 9]), (now["state"], now["video_id"], now["segment"]))
        self.assertTrue(now["graded"])

        # A mistake: scaled along Y instead of Z. Explained, and the step stays.
        cube = {"scale": (1, 0.05, 1), "dimensions": (2, 0.1, 2)}
        self.blender.work(scene(obj("Cube", **cube)))
        now = status()
        self.assertEqual(("fail", 0, []), (now["feedback"]["result"], now["index"], now["done"]))
        self.assertTrue(any("スケール Y が 0.05" in m for m in now["feedback"]["messages"]))

        # Fixed: completes by itself, marked automatic, and the next segment is offered.
        flat = {"scale": (1, 1, 0.05), "dimensions": (2, 2, 0.1)}
        self.blender.work(scene(obj("Cube", **flat)))
        now = status()
        self.assertEqual(([0], [0], 1, [10, 14]), (now["done"], now["auto"], now["index"], now["segment"]))
        # Step 2 (dimensions 2 x 2 x 0.1) is met by the same scene and completes too.
        self.blender.work(scene(obj("Cube", **flat)))
        self.assertEqual(2, status()["index"])

        # Paused from the browser: nothing is judged, even if the scene is right.
        call("pause")
        self.blender.work(scene(obj("Cube", location=(0, 0, 1.05), **flat)), 3)
        now = status()
        self.assertEqual(("paused", [0, 1]), (now["state"], now["done"]))
        call("resume")
        self.blender.work(scene(obj("Cube", location=(0, 0, 1.05), **flat)))
        now = status()
        self.assertEqual(([0, 1, 2], 3), (now["done"], now["index"]))

        # The last step has nothing to check: the learner completes it by hand.
        self.assertFalse(status()["graded"])
        self.blender.work(scene(obj("Cube", location=(0, 0, 1.05), **flat)), 3)
        self.assertEqual(3, status()["index"])
        call("complete-step")
        now = status()
        self.assertEqual(("completed", [0, 1, 2, 3], [0, 1, 2]), (now["state"], now["done"], now["auto"]))

    def test_hand_written_table_lesson_runs_over_http(self):
        call("load", SAMPLE)
        call("start")
        self.blender.work(table_scene())
        self.assertEqual([0], status()["done"])
        for _ in range(5):
            call("complete-step")                       # the learner may also complete by hand
        self.blender.work(table_scene(*table_legs(CORNERS[:3]), top=TABLETOP), 3)
        now = status()
        self.assertEqual((6, "fail"), (now["index"], now["feedback"]["result"]))
        self.blender.work(table_scene(*table_legs(CORNERS), top=TABLETOP))
        now = status()
        self.assertEqual((7, [0]), (now["index"], now["auto"][:1]))
        self.assertIn(6, now["auto"])

    def test_a_generated_check_that_ignores_the_operation_never_advances_an_untouched_scene(self):
        # Codex integration review: "one mesh exists" for a step that says to scale.
        answer = json.loads(json.dumps(GOOD))
        answer["steps"][0]["checks"] = [{"check": "objects", "count": 1, "match": {"type": "MESH"}}]
        lesson, warnings = build(answer, "M4testVideo", "gen", subtitles.parse(SRT.read_bytes()))
        self.assertEqual({"type": "manual"}, lesson["steps"][0]["validation"])
        self.assertTrue(any("スケール" in w for w in warnings))
        call("load", json.dumps(lesson, ensure_ascii=False).encode())
        call("start")
        self.blender.work(scene(), 3)                     # the untouched default cube
        self.assertEqual((0, []), (status()["index"], status()["done"]))

    def test_existing_chat_endpoint_still_answers(self):
        code, _, _ = http("POST", "/api/chat", b'{"message": "hi"}')
        self.assertEqual(200, code)


if __name__ == "__main__":
    unittest.main()
