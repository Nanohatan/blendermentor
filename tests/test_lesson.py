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


HOST = "127.0.0.1:8765"

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = (ROOT / "lessons/table_basics.json").read_bytes()
package = ModuleType("lesson_test_addon")
package.__path__ = [str(ROOT / "addon")]
with patch.dict(sys.modules, {package.__name__: package, "bpy": MagicMock()}):
    server = importlib.import_module(package.__name__ + ".server")
    Session = type(server.session)


def http(method, path, body=b"", **headers):
    """Run one request through the real handler without opening a socket.

    Header names use underscores (If_Match); a value of None drops a default.
    Returns (status, response headers, decoded JSON body or None).
    """
    sent = {"Host": HOST, "Content-Type": "application/json", "Content-Length": str(len(body))}
    sent.update({key.replace("_", "-"): value for key, value in headers.items()})
    lines = [f"{method} {path} HTTP/1.0"]
    lines.extend(f"{key}: {value}" for key, value in sent.items() if value is not None)
    raw = ("\r\n".join(lines) + "\r\n\r\n").encode() + body
    sock = MagicMock()
    sock.makefile.return_value = BytesIO(raw)
    server.BlenderMentorHTTPHandler(sock, ("127.0.0.1", 0), None)
    response = b"".join(c.args[0] for c in sock.sendall.call_args_list)
    head, payload = response.split(b"\r\n\r\n", 1)
    status_line, *header_lines = head.decode("latin-1").split("\r\n")
    received = dict(line.split(": ", 1) for line in header_lines)
    return int(status_line.split()[1]), received, json.loads(payload) if payload else None


def revision():
    return http("GET", "/api/lesson/status")[2]["revision"]


def call(action, body=b"", **headers):
    """POST a lesson action based on the current revision unless If_Match is given."""
    headers.setdefault("If_Match", f'"{revision()}"')
    code, _, data = http("POST", "/api/lesson/" + action, body, **headers)
    if code != 200:
        raise HTTPError(code, data)
    return data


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
        with patch.object(server, "session", Session()):
            self.assertEqual("ready", call("load", SAMPLE)["state"])
            call("start")
            with self.assertRaises(HTTPError) as error:
                call("load", b"{")
            self.assertIn(error.exception.args[0], (400, 409))
            self.assertEqual(1, call("select", b"1")["index"])
            call("select", b"0")
            call("hint")
            call("pause")
            call("resume")
            for i in range(8):
                code, head, state = http("GET", "/api/lesson/status")
                self.assertEqual(i, state["index"])
                self.assertEqual(f'"{state["revision"]}"', head["ETag"])
                result = call("complete-step", If_Match=head["ETag"])
                with self.assertRaises(HTTPError) as error:
                    call("complete-step", If_Match=head["ETag"])
                self.assertEqual(412, error.exception.args[0])
                self.assertEqual("stale_revision", error.exception.args[1]["code"])
            self.assertEqual("completed", result["state"])
            self.assertEqual("idle", call("stop")["state"])


class HTTPProtection(unittest.TestCase):
    """R-01 / R-09: same-origin only, mandatory If-Match, typed status codes."""

    def setUp(self):
        patcher = patch.object(server, "session", Session())
        patcher.start()
        self.addCleanup(patcher.stop)
        call("load", SAMPLE)
        call("start")

    def post(self, action, body=b"", **headers):
        headers.setdefault("If_Match", f'"{revision()}"')
        return http("POST", "/api/lesson/" + action, body, **headers)

    def assertRejected(self, status, code, result):
        self.assertEqual(status, result[0], result[2])
        self.assertEqual(code, result[2]["code"])
        self.assertNotIn("Access-Control-Allow-Origin", result[1])

    def test_cross_site_post_is_rejected_and_state_kept(self):
        before = http("GET", "/api/lesson/status")[2]
        for origin in ("https://evil.example", "null", "http://127.0.0.1:9999",
                       "http://127.0.0.1:8765.evil.example"):
            with self.subTest(origin=origin):
                self.assertRejected(403, "forbidden_origin", self.post("stop", Origin=origin))
        self.assertEqual(before, http("GET", "/api/lesson/status")[2])

    def test_same_origin_post_is_accepted(self):
        for origin in ("http://127.0.0.1:8765", "http://localhost:8765"):
            with self.subTest(origin=origin):
                self.assertEqual(200, self.post("hint", Origin=origin)[0])

    def test_dns_rebinding_host_is_rejected(self):
        for host in ("evil.example:8765", "127.0.0.1:9999", None):
            with self.subTest(host=host):
                self.assertRejected(403, "forbidden_origin", http("GET", "/api/lesson/status", Host=host))
                self.assertRejected(403, "forbidden_origin", self.post("stop", Host=host))
        self.assertEqual(200, http("GET", "/api/lesson/status", Host="localhost:8765")[0])

    def test_preflight_is_not_granted_for_lesson_api(self):
        result = http("OPTIONS", "/api/lesson/load", Origin="https://evil.example",
                      Access_Control_Request_Method="POST",
                      Access_Control_Request_Headers="content-type")
        self.assertRejected(403, "forbidden_origin", result)
        # Other endpoints keep their existing CORS behaviour.
        self.assertEqual("*", http("OPTIONS", "/api/state")[1]["Access-Control-Allow-Origin"])

    def test_if_match_is_required_and_parsed_strictly(self):
        self.assertRejected(428, "precondition_required", self.post("stop", If_Match=None))
        for value in ("*", '"1', "abc", "-1", '"١"', ""):
            with self.subTest(value=value):
                self.assertRejected(400, "invalid_request", self.post("stop", If_Match=value))
        self.assertEqual("running", http("GET", "/api/lesson/status")[2]["state"])
        self.assertEqual(200, self.post("hint", If_Match=str(revision()))[0])

    def test_status_codes(self):
        self.assertRejected(404, "unknown_action", self.post("status"))
        self.assertRejected(404, "unknown_action", self.post("hint/extra"))
        self.assertRejected(413, "payload_too_large", self.post("load", Content_Length="1048577"))
        self.assertRejected(400, "invalid_request", self.post("load", Content_Length="-1"))
        self.assertRejected(400, "invalid_request", self.post("load", Content_Length="x"))
        self.assertRejected(415, "unsupported_media_type", self.post("hint", Content_Type="text/plain"))
        self.assertRejected(412, "stale_revision", self.post("hint", If_Match='"0"'))
        self.assertEqual(200, self.post("pause")[0])
        self.assertRejected(409, "invalid_transition", self.post("complete-step"))
        self.assertEqual(200, self.post("resume")[0])
        self.assertRejected(400, "invalid_request", self.post("select", b"99"))
        self.assertRejected(400, "invalid_request", self.post("select", b"{"))
        code, _, data = http("GET", "/api/lesson/status?t=1")
        self.assertEqual((200, "running"), (code, data["state"]))
