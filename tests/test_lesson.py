# SPDX-License-Identifier: GPL-3.0-or-later
"""python3 -m unittest discover -s tests -p 'test_lesson*.py'"""
import importlib
import json
from pathlib import Path
import sys
from io import BytesIO
from types import ModuleType
import unittest
from unittest.mock import MagicMock, patch


class HTTPError(Exception):
    pass

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = (ROOT / "lessons/table_basics.json").read_bytes()
package = ModuleType("lesson_test_addon")
package.__path__ = [str(ROOT / "addon")]
with patch.dict(sys.modules, {package.__name__: package, "bpy": MagicMock()}):
    server = importlib.import_module(package.__name__ + ".server")
    Session = type(server.session)


class Lessons(unittest.TestCase):
    def setUp(self):
        self.s = Session()
        self.s.apply("load", SAMPLE)
        self.s.apply("start")

    def test_reject_invalid_without_reset(self):
        before = self.s.apply("complete-step")
        for change in ({"schema_version": True}, {"schema_version": 2}, {"steps": []},
                       {"title": " "}, {"source": {}}, {"objectives": 5}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.s.apply("load", json.dumps({**json.loads(SAMPLE), **change}))
        for change in ({"id": "flatten"}, {"shortcut": "E"}, {"hints": [1]},
                       {"timestamp": {"start": 2, "end": 1}}, {"validation": {}},
                       {"instruction": None}, {"code": "pass"}):
            data = json.loads(SAMPLE)
            data["steps"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.s.apply("load", json.dumps(data))
        self.assertEqual(before, self.s.status())

    def test_pause_resume(self):
        self.s.apply("hint")
        self.s.apply("pause")
        with self.assertRaises(ValueError):
            self.s.apply("complete-step")
        self.assertTrue(self.s.apply("resume")["hints"])
        self.assertFalse(self.s.apply("select", 1)["hints"])
        self.assertTrue(self.s.apply("select", 0)["hints"])
        self.assertEqual("idle", self.s.apply("stop")["state"])

    def test_skip_and_replay(self):
        self.s.apply("select", 7)
        self.assertEqual(0, self.s.apply("complete-step")["index"])
        self.s.apply("select", 7)
        self.assertEqual([7], self.s.apply("complete-step")["done"])
        for _ in range(7):
            self.s.apply("complete-step")
        self.assertEqual("completed", self.s.status()["state"])
        self.assertEqual([], self.s.apply("start")["done"])

    def test_stale_and_out_of_range(self):
        for index in (-1, 8, True, "0"):
            with self.assertRaises(ValueError):
                self.s.apply("select", index)
        with self.assertRaises(ValueError):
            self.s.apply("complete-step", revision=0)

    def test_http_flow(self):
        # Exercise HTTP parsing and serialization without opening a listening socket.
        def call(action, body=b"", **headers):
            method = "GET" if body is None else "POST"
            body = body or b""
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(body))
            lines = [f"{method} /api/lesson/{action} HTTP/1.0"]
            lines.extend(f"{key}: {value}" for key, value in headers.items())
            raw = ("\r\n".join(lines) + "\r\n\r\n").encode() + body
            sock = MagicMock()
            sock.makefile.return_value = BytesIO(raw)
            server.BlenderMentorHTTPHandler(sock, ("127.0.0.1", 0), None)
            response = b"".join(c.args[0] for c in sock.sendall.call_args_list)
            head, payload = response.split(b"\r\n\r\n", 1)
            code = int(head.split()[1])
            if code != 200:
                raise HTTPError(code)
            return json.loads(payload)

        with patch.object(server, "session", Session()):
            self.assertEqual("ready", call("load", SAMPLE)["state"])
            call("start")
            with self.assertRaises(HTTPError) as error:
                call("load", b"{")
            self.assertEqual(400, error.exception.args[0])
            self.assertEqual(1, call("select", b"1")["index"])
            call("select", b"0")
            call("hint")
            call("pause")
            call("resume")
            for i in range(8):
                state = call("status", None)
                self.assertEqual(i, state["index"])
                headers = {"If-Match": f'"{state["revision"]}"'}
                result = call("complete-step", **headers)
                with self.assertRaises(HTTPError):
                    call("complete-step", **headers)
            self.assertEqual("completed", result["state"])
            self.assertEqual("idle", call("stop")["state"])
            server.bpy.app.timers.register.assert_called()
