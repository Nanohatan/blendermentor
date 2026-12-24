# SPDX-License-Identifier: GPL-3.0-or-later
"""Lesson feature tests. Blender is not required (bpy/gpu are mocked).

    python3 -m unittest discover -s tests -p 'test_lesson*.py'

CompanionScript also runs `node --test tests/js` when node is installed.
"""
import copy
import importlib
import json
import math
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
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
FAKE_BLENDER = {name: MagicMock() for name in ("bpy", "gpu", "gpu_extras", "gpu_extras.batch")}
FAKE_BLENDER["bpy"].types.Operator = type("Operator", (), {})
with patch.dict(sys.modules, {package.__name__: package, **FAKE_BLENDER}):
    server = importlib.import_module(package.__name__ + ".server")
    highlight = importlib.import_module(package.__name__ + ".ui.highlight")
    targets = importlib.import_module(package.__name__ + ".ui.highlight_targets")
    loader = importlib.import_module(package.__name__ + ".lesson.loader")
    SERVER_LOADED_NAVIGATOR = package.__name__ + ".lesson.navigator" in sys.modules
    navigator = importlib.import_module(package.__name__ + ".lesson.navigator")
    session_module = importlib.import_module(package.__name__ + ".lesson.session")
    state_module = importlib.import_module(package.__name__ + ".lesson.state")
    errors = importlib.import_module(package.__name__ + ".lesson.errors")
    checks = importlib.import_module(package.__name__ + ".lesson.checks")
    video = importlib.import_module(package.__name__ + ".lesson.video")
    monitor_module = importlib.import_module(package.__name__ + ".lesson.monitor")
    scene_module = importlib.import_module(package.__name__ + ".lesson.scene")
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


def tag(status):
    return f'{status["session"]}.{status["revision"]}'


def revision():
    """The current version tag ("<session>.<revision>") as If-Match expects it."""
    return tag(http("GET", "/api/lesson/status")[2])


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
        # Invalid lessons are rejected by the loader; loading is only allowed
        # before starting or after completion, so test from a completed run.
        for _ in range(8):
            self.s.apply("complete-step")
        before = self.s.status()
        self.assertEqual("completed", before["state"])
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
                self.assertEqual(f'"{tag(state)}"', head["ETag"])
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
        for host in ("127.0.0.1:8765", "localhost:8765"):
            with self.subTest(host=host):
                self.assertEqual(200, self.post("hint", Host=host, Origin="http://" + host)[0])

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
        for value in ("*", '"1', "abc", "-1", '"١"', "", "1", '"1"', "zzzzzzzz.1", "abcdef01.x"):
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
        self.assertRejected(412, "stale_revision",
                            self.post("hint", If_Match=f'"{server.session.generation}.0"'))
        self.assertEqual(200, self.post("pause")[0])
        self.assertRejected(409, "invalid_transition", self.post("complete-step"))
        self.assertEqual(200, self.post("resume")[0])
        self.assertRejected(400, "invalid_request", self.post("select", b"99"))
        self.assertRejected(400, "invalid_request", self.post("select", b"{"))
        code, _, data = http("GET", "/api/lesson/status?t=1")
        self.assertEqual((200, "running"), (code, data["state"]))


def schema_valid(instance, schema, root=None):
    """Tiny JSON Schema 2020-12 subset: exactly the keywords lessons/schema.json uses.

    Kept in the test so the parity check needs no external dependency.
    """
    root = root or schema
    if isinstance(schema, dict) and "$ref" in schema:
        schema = root["$defs"][schema["$ref"].rsplit("/", 1)[1]]
    if isinstance(schema, bool):
        return schema
    kind = schema.get("type")
    checks = {
        "object": lambda v: isinstance(v, dict),
        "array": lambda v: isinstance(v, list),
        "string": lambda v: isinstance(v, str),
        "number": lambda v: type(v) in (int, float),
        "integer": lambda v: type(v) is int or (type(v) is float and v.is_integer()),
        "boolean": lambda v: isinstance(v, bool),
    }
    if kind and not checks[kind](instance):
        return False

    def same(a, b):  # JSON equality: booleans are not numbers, 1 == 1.0
        return isinstance(a, bool) == isinstance(b, bool) and a == b

    if "const" in schema and not same(instance, schema["const"]):
        return False
    if "enum" in schema and not any(same(instance, v) for v in schema["enum"]):
        return False
    if "pattern" in schema and isinstance(instance, str) and not re.search(schema["pattern"], instance):
        return False
    if isinstance(instance, str) and len(instance) > schema.get("maxLength", len(instance)):
        return False
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            return False
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            return False
        if "maximum" in schema and instance > schema["maximum"]:
            return False
    if isinstance(instance, dict):
        if any(key not in instance for key in schema.get("required", ())):
            return False
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False and any(k not in props for k in instance):
            return False
        if any(k in instance and not schema_valid(instance[k], sub, root) for k, sub in props.items()):
            return False
    if isinstance(instance, list):
        if not schema.get("minItems", 0) <= len(instance) <= schema.get("maxItems", len(instance)):
            return False
        if "items" in schema and not all(schema_valid(v, schema["items"], root) for v in instance):
            return False
    if "oneOf" in schema and sum(schema_valid(instance, sub, root) for sub in schema["oneOf"]) != 1:
        return False
    if "anyOf" in schema and not any(schema_valid(instance, sub, root) for sub in schema["anyOf"]):
        return False
    if "not" in schema and schema_valid(instance, schema["not"], root):
        return False
    if "if" in schema and schema_valid(instance, schema["if"], root) \
            and not schema_valid(instance, schema["then"], root):
        return False
    for sub in schema.get("allOf", ()):
        if "if" in sub:
            if schema_valid(instance, sub["if"], root) and not schema_valid(instance, sub["then"], root):
                return False
        elif not schema_valid(instance, sub, root):
            return False
    return True


def loader_valid(data):
    try:
        loader.load_lesson(json.dumps(data, ensure_ascii=False))
        return True
    except ValueError:
        return False


SCHEMA = json.loads((ROOT / "lessons/schema.json").read_text())
STEP_CHANGES = [
    {}, {"id": "flatten"}, {"shortcut": "E"}, {"hints": [1]}, {"hints": []}, {"hints": [" "]},
    {"hints": ["a\u0000b"]}, {"explanation": ""}, {"explanation": "ok"}, {"instruction": None},
    {"code": "pass"}, {"validation": {}}, {"validation": {"type": "x", "extra": 1}},
    {"validation": {"type": " "}}, {"validation": []},
    {"validation": {"type": "manual"}}, {"validation": {"type": "manual", "checks": []}},
    {"validation": {"type": "scene"}}, {"validation": {"type": "scene", "checks": []}},
    {"validation": {"type": "scene", "checks": [{"check": "nope"}]}},
    {"validation": {"type": "scene", "checks": [{}]}},
    *({"validation": {"type": "scene", "checks": [check]}} for check in (
        {"check": "objects", "match": {"type": "MESH"}, "count": 1},
        {"check": "objects", "match": {"type": "MESH"}, "count": -1},
        {"check": "objects", "match": {"type": "MESH"}, "count": True},
        {"check": "objects", "match": {"type": "BOGUS"}, "count": 1},
        {"check": "objects", "match": {"tolerance": 0.1}, "count": 1},
        {"check": "objects", "match": {}, "count": 1},
        {"check": "objects", "match": {"location": [0, 0]}, "count": 1},
        {"check": "objects", "match": {"location": [0, 0, "1"]}, "count": 1},
        {"check": "objects", "match": {"location": [0, 0, 2e6]}, "count": 1},
        {"check": "objects", "match": {"dimensions": [2, 2, 0.1], "tolerance": 0}, "count": 1},
        {"check": "objects", "match": {"dimensions": [2, 2, 0.1], "tolerance": 1e-7}, "count": 1},
        {"check": "objects", "match": {"dimensions": [2, 2, 0.1], "tolerance": 1e-6}, "count": 1},
        {"check": "objects", "match": {"rotation": [0, 0, 0], "angle_tolerance": 1e-13}, "count": 1},
        {"check": "objects", "match": {"rotation": [0, 0, 90], "angle_tolerance": 5}, "count": 1},
        {"check": "objects", "match": {"scale": [1, 1, 1], "name": "Cube"}, "count": 1},
        {"check": "objects", "match": {"type": "MESH"}},
        {"check": "objects", "match": {"type": "MESH"}, "count": 1, "message": "天板を1枚に"},
        {"check": "objects_at", "match": {"dimensions": [0.1, 0.1, 1]}, "locations": [[1, 1, 0]]},
        {"check": "objects_at", "match": {"dimensions": [0.1, 0.1, 1]}, "locations": []},
        {"check": "objects_at", "match": {"location": [0, 0, 0]}, "locations": [[1, 1, 0]]},
        {"check": "objects_at", "match": {"type": "MESH"}, "locations": [[1, 1, 0]], "exact": False},
        {"check": "objects_at", "match": {"type": "MESH"}, "locations": [[1, 1, 0]], "exact": 1},
        {"check": "objects_at", "match": {"type": "MESH"}, "locations": [[1, 1, 0]] * 21},
        {"check": "mode", "mode": "OBJECT"}, {"check": "mode", "mode": "object"},
        {"check": "mode"}, {"check": "mode", "mode": "OBJECT", "count": 1},
        {"check": "selection", "count": 1}, {"check": "selection"},
        {"check": "selection", "match": {"type": "MESH"}, "active": {"dimensions": [2, 2, 2]}},
        {"check": "selection", "active": {}}, {"check": "selection", "count": 1.5},
        {"check": "objects", "match": {"type": "MESH", "vertices": 8, "faces": 6}, "count": 1},
        {"check": "objects", "match": {"vertices": 8}, "count": 1},
        {"check": "objects", "match": {"type": "CAMERA", "faces": 6}, "count": 1},
        {"check": "objects", "match": {"type": "MESH", "faces": -1}, "count": 1},
        {"check": "objects", "match": {"type": "MESH", "edges": 12}, "count": 1},
    )),
    {"timestamp": {"start": 0, "end": 1}}, {"timestamp": {"start": -1, "end": 1}},
    {"timestamp": {"start": 0, "end": 0}}, {"timestamp": {"start": True, "end": 2}},
    {"timestamp": {"start": 0, "end": 1, "x": 2}}, {"timestamp": {"start": 0}},
    {"timestamp": {"start": 12.5, "end": 34.25}}, {"timestamp": {"start": 0, "end": 86400}},
    {"timestamp": {"start": 0, "end": 86401}}, {"timestamp": {"start": 0, "end": 10 ** 400}},
    {"timestamp": {"start": "0", "end": 3}}, {"timestamp": [0, 3]},
    {"highlight": None}, {"highlight": {}}, {"highlight": {"level": "area"}},
    {"highlight": {"level": "area", "space": "VIEW_3D", "target": "viewport"}},
    {"highlight": {"level": "area", "space": ["x"]}}, {"highlight": {"level": "area", "space": "view_3d"}},
    {"highlight": {"level": "area", "target": 5}}, {"highlight": {"level": "area", "target": " "}},
    {"highlight": {"level": "tab"}}, {"highlight": {"level": "TAB"}}, {"highlight": {"level": 1}},
    {"highlight": {"level": "region", "space": "VIEW_3D", "target": "sidebar"}},
    {"highlight": {"level": "region", "target": 5}}, {"highlight": {"level": "region"}},
    {"highlight": {"level": "region", "target": "Sidebar"}},
    {"highlight": {"level": "panel", "space": "PROPERTIES", "target": "transform_panel"}},
    {"highlight": {"level": "panel", "target": "DATA_PT_modifiers"}},
    {"highlight": {"level": "area", "color": "red"}},
    {"instruction": "あ" * 1000}, {"instruction": "あ" * 1001}, {"hints": ["h"] * 20},
    {"hints": ["h"] * 21}, {"shortcut": ["x" * 1001]},
]
LESSON_CHANGES = [
    {}, {"schema_version": True}, {"schema_version": 2}, {"schema_version": "1"}, {"steps": []},
    {"steps": {}}, {"title": " "}, {"title": "a\u0000"}, {"objectives": 5}, {"objectives": []},
    {"difficulty": "beginner"}, {"source": {}}, {"source": {"type": "youtube", "video_id": "abc"}},
    {"source": {"type": "vimeo", "video_id": "abc"}},
    {"source": {"type": "youtube", "video_id": "abc", "t": 1}}, {"extra": 1},
    {"source": {"type": "youtube", "video_id": "M3testVideo"}},
    {"source": {"type": "youtube", "video_id": "M3testVide"}},
    {"source": {"type": "youtube", "video_id": "M3testVideo1"}},
    {"source": {"type": "youtube", "video_id": "M3test/ideo"}},
    {"source": {"type": "youtube", "video_id": "https://youtu.be/M3testVideo"}},
    {"source": {"type": "youtube", "video_id": 12345678901}},
    {"title": "t" * 1001}, {"objectives": ["o"] * 21},
    {"steps": [{"id": str(i), "title": "t", "instruction": "i"} for i in range(200)]},
    {"steps": [{"id": str(i), "title": "t", "instruction": "i"} for i in range(201)]},
]


class Validation(unittest.TestCase):
    """R-02 / R-12: highlight validation and schema.json parity."""

    def variants(self):
        base = json.loads(SAMPLE)
        for change in LESSON_CHANGES:
            yield change, {**base, **change}
        for change in STEP_CHANGES:
            data = copy.deepcopy(base)
            data["steps"][1].update(change)
            yield {"steps[1]": change}, data

    def test_loader_and_schema_agree(self):
        for change, data in self.variants():
            with self.subTest(change=repr(change)[:80]):
                self.assertEqual(schema_valid(data, SCHEMA), loader_valid(data))

    def test_sample_is_valid(self):
        self.assertTrue(schema_valid(json.loads(SAMPLE), SCHEMA))
        self.assertTrue(loader_valid(json.loads(SAMPLE)))

    def test_documented_differences(self):
        # Constraints JSON Schema cannot express: the loader is stricter on exactly these.
        base = json.loads(SAMPLE)
        duplicate = copy.deepcopy(base)
        duplicate["steps"][1]["id"] = duplicate["steps"][0]["id"]
        reversed_time = copy.deepcopy(base)
        reversed_time["steps"][0]["timestamp"] = {"start": 2, "end": 1}
        integral_float = {**base, "schema_version": 1.0}
        for data in (duplicate, reversed_time, integral_float):
            self.assertTrue(schema_valid(data, SCHEMA))
            self.assertFalse(loader_valid(data))

    def test_schema_names_match_highlight_module(self):
        highlight_def = SCHEMA["$defs"]["highlight"]
        self.assertEqual(set(targets.SPACE_CLASS_MAP), set(highlight_def["properties"]["space"]["enum"]))
        by_level = {rule["if"]["properties"]["level"]["const"]: rule["then"]["properties"]["target"]["enum"]
                    for rule in highlight_def["allOf"]}
        self.assertEqual(set(targets.REGION_TARGET_MAP), set(by_level["region"]))
        self.assertEqual(set(targets.INJECTABLE_CLASS_MAP), set(by_level["panel"]))
        self.assertIs(highlight.SPACE_CLASS_MAP, targets.SPACE_CLASS_MAP)

    def test_every_accepted_highlight_can_be_drawn(self):
        for change in STEP_CHANGES:
            value = change.get("highlight")
            data = json.loads(SAMPLE)
            data["steps"][0]["highlight"] = value
            if "highlight" in change and loader_valid(data):
                with self.subTest(highlight=value):
                    highlight.trigger_highlight(value)

    def test_rejected_highlight_would_crash_drawing(self):
        # The pre-fix loader accepted these and trigger_highlight raised on them.
        for value in ({"level": "region", "target": 5}, {"level": "area", "space": ["x"]}):
            data = json.loads(SAMPLE)
            data["steps"][0]["highlight"] = value
            self.assertFalse(loader_valid(data))
            with self.assertRaises((AttributeError, TypeError)):
                highlight.trigger_highlight(value)


class SessionRules(unittest.TestCase):
    """R-03 / R-13 / R-15: state rules, messages, revisions and lock scope."""

    def setUp(self):
        self.s = Session()
        self.s.apply("load", SAMPLE)
        self.s.apply("start")
        self.s.apply("complete-step")

    def test_load_never_discards_running_or_paused_progress(self):
        for state in ("running", "paused"):
            if state == "paused":
                self.s.apply("pause")
            before = self.s.status()
            with self.subTest(state=state), self.assertRaises(errors.InvalidTransition) as error:
                self.s.apply("load", SAMPLE)
            self.assertIn("先にレッスンを終了してください", str(error.exception))
            self.assertEqual(before, self.s.status())
        self.s.apply("stop")
        self.assertEqual("ready", self.s.apply("load", SAMPLE)["state"])

    def test_load_over_http_while_running_is_409(self):
        with patch.object(server, "session", self.s):
            code, _, data = http("POST", "/api/lesson/load", SAMPLE, If_Match=f'"{revision()}"')
        self.assertEqual((409, "invalid_transition"), (code, data["code"]))
        self.assertEqual([0], self.s.status()["done"])

    def test_messages_name_the_state(self):
        with self.assertRaises(errors.InvalidTransition) as error:
            self.s.apply("start")
        self.assertIn("実行中", str(error.exception))
        with self.assertRaises(errors.LessonError):
            self.s.apply("explode")

    def test_noop_keeps_revision(self):
        self.s.apply("select", 2)  # "raise" has no hints
        rev = self.s.revision
        self.assertFalse(self.s.apply("hint")["more"])
        self.s.apply("select", 2)
        self.assertEqual(rev, self.s.revision)
        self.s.apply("select", 1)
        self.s.apply("hint")
        rev = self.s.revision
        self.s.apply("hint")  # step 1 has a single hint, already shown
        self.assertEqual(rev, self.s.revision)
        idle = Session()
        idle.apply("stop")
        self.assertEqual(0, idle.revision)

    def test_lesson_text_must_be_utf8(self):
        fresh = Session()
        text = SAMPLE.decode()
        self.assertEqual("ready", fresh.apply("load", b"\xef\xbb\xbf" + SAMPLE)["state"])
        for raw in (text.encode("utf-16"), text.encode("utf-32"), b"\xff{}", 0, None):
            with self.subTest(raw=raw[:8] if isinstance(raw, bytes) else raw):
                with self.assertRaises(errors.InvalidLesson):
                    Session().apply("load", raw)

    def test_parsing_does_not_hold_the_lock(self):
        fresh = Session()
        seen = []

        def parse(raw):
            other = threading.Thread(target=lambda: seen.append(fresh.lock.acquire(timeout=1)
                                                               and fresh.lock.release() is None))
            other.start()
            other.join()
            return loader.load_lesson(raw)

        with patch.object(session_module, "load_lesson", parse):
            fresh.apply("load", SAMPLE)
        self.assertEqual([True], seen)

    def test_stale_load_is_rejected_before_parsing(self):
        fresh = Session()
        with patch.object(session_module, "load_lesson") as parse:
            with self.assertRaises(errors.StaleRevision):
                fresh.apply("load", SAMPLE, revision=5)
        parse.assert_not_called()


class Boundaries(unittest.TestCase):
    """R-04 / R-18: the server is independent of the UI and never calls bpy timers."""

    def test_server_does_not_import_ui_navigator(self):
        self.assertFalse(SERVER_LOADED_NAVIGATOR)
        self.assertIs(state_module.session, server.session)
        self.assertIs(state_module.session, navigator.session)

    def test_state_and_session_import_without_bpy(self):
        fresh = ModuleType("lesson_nobpy_addon")
        fresh.__path__ = [str(ROOT / "addon")]
        with patch.dict(sys.modules, {fresh.__name__: fresh, "bpy": None}):
            state = importlib.import_module(fresh.__name__ + ".lesson.state")
            self.assertEqual("idle", state.session.status()["state"])

    def test_http_change_does_not_touch_bpy_timers(self):
        timers = server.bpy.app.timers
        timers.reset_mock()
        with patch.object(server, "session", Session()):
            call("load", SAMPLE)
            call("start")
        timers.register.assert_not_called()

    def test_watcher_refreshes_once_per_revision(self):
        fresh = Session()
        with patch.object(navigator, "session", fresh), patch.object(navigator, "refresh") as refresh, \
                patch.object(navigator, "monitor", monitor_module.Monitor(fresh, lambda: None)):
            navigator._shown_revision = fresh.revision
            navigator._shown_feedback = fresh.feedback_seq
            self.assertEqual(navigator.WATCH_INTERVAL, navigator._watch_session())
            refresh.assert_not_called()
            fresh.apply("load", SAMPLE)
            navigator._watch_session()
            refresh.assert_called_once()
            refresh.side_effect = RuntimeError("no window")
            navigator._shown_revision = -1
            with patch("builtins.print"):  # the timer must survive a failing refresh
                self.assertEqual(navigator.WATCH_INTERVAL, navigator._watch_session())

    def test_refresh_records_the_revision_it_showed(self):
        fresh = Session()
        fresh.apply("load", SAMPLE)
        with patch.object(navigator, "session", fresh), patch.dict(sys.modules, {
                package.__name__: package, package.__name__ + ".ui.highlight": highlight}):
            navigator.refresh()
        self.assertEqual(fresh.revision, navigator._shown_revision)

    def test_operator_refuses_load_and_reports_errors(self):
        fresh = Session()
        fresh.apply("load", SAMPLE)
        op = navigator.BLENDERMENTOR_OT_lesson()
        op.report = MagicMock()
        with patch.object(navigator, "session", fresh), patch.object(navigator, "refresh"):
            op.action, op.index, op.revision = "load", 0, fresh.revision
            self.assertEqual({'CANCELLED'}, op.execute(None))
            op.action = "pause"
            self.assertEqual({'CANCELLED'}, op.execute(None))
            op.action = "start"
            self.assertEqual({'FINISHED'}, op.execute(None))
        self.assertEqual("running", fresh.status()["state"])
        self.assertEqual(2, op.report.call_count)


class HighlightOwnership(unittest.TestCase):
    """R-10: lesson refreshes never clear a chat highlight and pulse once per step."""

    def setUp(self):
        self.s = Session()
        data = json.loads(SAMPLE)
        data["steps"][0].pop("highlight")      # step 0: none, step 1: lesson highlight
        data["steps"][1]["highlight"] = {"level": "area", "space": "VIEW_3D"}
        self.s.apply("load", json.dumps(data))
        self.s.apply("start")
        modules = patch.dict(sys.modules, {package.__name__: package,
                                           package.__name__ + ".ui.highlight": highlight})
        modules.start()
        self.addCleanup(modules.stop)
        for target in (patch.object(navigator, "session", self.s),
                       patch.object(navigator, "_highlighted", None)):
            target.start()
            self.addCleanup(target.stop)
        highlight.clear_all_highlights()

    def test_chat_highlight_survives_lesson_actions(self):
        highlight.trigger_highlight({"level": "area", "space": "OUTLINER"})  # chat step
        with patch.object(highlight, "clear_all_highlights") as clear:
            navigator.refresh()                  # step 0 has no lesson highlight
            self.s.apply("pause")
            navigator.refresh()
            self.s.apply("stop")
            navigator.refresh()
        clear.assert_not_called()

    def test_lesson_highlight_is_owned_and_cleared_by_the_lesson(self):
        self.s.apply("select", 0)
        self.s.apply("complete-step")            # now on step 1, which has a highlight
        with patch.object(highlight, "trigger_highlight", wraps=highlight.trigger_highlight) as start:
            navigator.refresh()
            self.assertEqual("lesson", highlight._highlight_owner)
            self.s.apply("pause")
            navigator.refresh()
        start.assert_called_once()
        self.assertIsNone(highlight._highlight_owner)

    def test_hint_does_not_restart_the_pulse(self):
        self.s.apply("select", 1)
        with patch.object(highlight, "trigger_highlight") as start:
            navigator.refresh()
            self.s.apply("hint")
            navigator.refresh()
            self.s.apply("select", 2)
            navigator.refresh()
            self.s.apply("select", 1)
            navigator.refresh()
        self.assertEqual(2, start.call_count)

    def test_existing_callers_keep_their_behaviour(self):
        highlight.trigger_highlight({"level": "area", "space": "OUTLINER"})
        self.assertIsNone(highlight._highlight_owner)
        highlight.clear_highlight_owned_by(None)  # never clears an unowned highlight by accident
        self.assertTrue(highlight._highlight_handlers)
        highlight.trigger_highlight(None)
        self.assertFalse(highlight._highlight_handlers)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CompanionScript(unittest.TestCase):
    """R-06 / R-14: runs tests/js (node --test, no npm packages)."""

    def test_lesson_js(self):
        result = subprocess.run(["node", "--test", str(ROOT / "tests/js")],
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)


class LiveServer(unittest.TestCase):
    """R-07: the real threaded server on a loopback socket, not a mocked handler."""

    def setUp(self):
        self.session = Session()
        patcher = patch.object(server, "session", self.session)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.httpd = server.ThreadedHTTPServer(("127.0.0.1", 0), server.BlenderMentorHTTPHandler)
        thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def request(self, action, body=b"", revision=None, **headers):
        if action == "status":
            req = urllib.request.Request(self.base + "/api/lesson/status", headers=headers)
        else:
            headers.setdefault("Content-Type", "application/json")
            if revision is not None:
                headers["If-Match"] = f'"{revision}"'
            req = urllib.request.Request(self.base + "/api/lesson/" + action, data=body,
                                         headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read())

    def test_full_lesson_over_the_socket(self):
        code, status = self.request("status")
        self.assertEqual((200, "idle"), (code, status["state"]))
        code, status = self.request("load", SAMPLE, tag(status))
        self.assertEqual(200, code)
        _, status = self.request("start", revision=tag(status))
        for _ in range(8):
            code, status = self.request("complete-step", revision=tag(status))
            self.assertEqual(200, code)
        self.assertEqual("completed", status["state"])
        self.assertEqual(list(range(8)), status["done"])

    def test_concurrent_changes_with_one_revision_apply_once(self):
        _, status = self.request("load", SAMPLE, tag(self.request("status")[1]))
        _, status = self.request("start", revision=tag(status))
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda _: self.request("complete-step", revision=tag(status)),
                                    range(8)))
        codes = sorted(code for code, _ in results)
        self.assertEqual([200] + [412] * 7, codes)
        self.assertEqual([0], self.session.status()["done"])
        self.assertEqual(status["revision"] + 1, self.session.revision)

    def test_cross_site_requests_are_refused_on_the_socket(self):
        _, status = self.request("status")
        code, data = self.request("load", SAMPLE, tag(status), Origin="https://evil.example")
        self.assertEqual((403, "forbidden_origin"), (code, data["code"]))
        self.assertEqual("idle", self.session.status()["state"])


class ConcurrentSession(unittest.TestCase):
    """R-07: the session invariants hold when many threads change it at once."""

    def test_each_step_is_completed_once_under_contention(self):
        s = Session()
        s.apply("load", SAMPLE)
        s.apply("start")
        accepted, lock = [], threading.Lock()

        def worker():
            while True:
                status = s.status()
                if status["state"] != "running":
                    return
                try:
                    s.apply("complete-step", revision=status["revision"])
                except (errors.StaleRevision, errors.InvalidTransition):
                    continue
                with lock:
                    accepted.append((status["revision"], status["index"]))

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        # Exactly one change per step and per revision, never two from one view.
        self.assertEqual(8, len(accepted))
        self.assertEqual(8, len({rev for rev, _ in accepted}))
        self.assertEqual(list(range(8)), sorted(index for _, index in accepted))
        self.assertEqual("completed", s.status()["state"])


class FakeLayout:
    """Records labels and operator buttons drawn by navigator.draw_lesson."""

    def __init__(self, sink=None):
        self.sink = sink if sink is not None else {"labels": [], "buttons": []}

    def box(self):
        return FakeLayout(self.sink)

    row = box

    def label(self, text):
        self.sink["labels"].append(text)

    def operator(self, idname, text):
        op = MagicMock()
        self.sink["buttons"].append((text, op))
        return op


class Panel(unittest.TestCase):
    """R-07: the Blender panel draws every state with the current revision."""

    def draw(self, s):
        layout = FakeLayout()
        with patch.object(navigator, "session", s):
            navigator.draw_lesson(layout, 40)
        return layout.sink

    def test_each_state(self):
        s = Session()
        self.assertEqual({"labels": [], "buttons": []}, self.draw(s))
        s.apply("load", SAMPLE)
        expected = {"ready": ["開始", "レッスンを終了"]}
        self.assertEqual(expected["ready"], [t for t, _ in self.draw(s)["buttons"]])
        s.apply("start")
        drawn = self.draw(s)
        self.assertEqual(["次へ", "ヒント", "完了して次へ", "中断", "レッスンを終了"],
                         [t for t, _ in drawn["buttons"]])
        self.assertTrue(all(op.revision == s.revision for _, op in drawn["buttons"]))
        self.assertIn("1. 天板の準備", drawn["labels"])
        s.apply("pause")
        self.assertEqual(["再開", "レッスンを終了"], [t for t, _ in self.draw(s)["buttons"]])
        s.apply("resume")
        for _ in range(8):
            s.apply("complete-step")
        self.assertEqual(["再挑戦", "レッスンを終了"], [t for t, _ in self.draw(s)["buttons"]])

    def test_buttons_only_use_operator_actions(self):
        s = Session()
        s.apply("load", SAMPLE)
        s.apply("start")
        s.apply("select", 3)
        actions = {op.action for _, op in self.draw(s)["buttons"]}
        self.assertLessEqual(actions, navigator.OPERATOR_ACTIONS)


class ExistingEndpoints(unittest.TestCase):
    """Regression: endpoints outside /api/lesson keep their previous behaviour."""

    def test_step_and_chat_are_still_queued_without_lesson_checks(self):
        timers = server.bpy.app.timers
        for path, body in (("/api/step", b'{"action": "next"}'), ("/api/chat", b'{"message": "hi"}')):
            timers.reset_mock()
            with self.subTest(path=path):
                code, head, _ = http("POST", path, body, Host="example.invalid")
                self.assertEqual(200, code)
                self.assertEqual("*", head["Access-Control-Allow-Origin"])
                timers.register.assert_called_once()

    def test_unknown_get_is_404(self):
        self.assertEqual(404, http("GET", "/api/lesson/unknown")[0])


class PanelSize(unittest.TestCase):
    """Codex M1 re-review #4: a large but valid lesson draws a bounded number of labels."""

    def test_longest_valid_step_is_capped(self):
        data = json.loads(SAMPLE)
        data["steps"][0].update(instruction="あ" * 1000, explanation="い" * 1000, hints=["う" * 1000] * 20)
        s = Session()
        s.apply("load", json.dumps(data))
        s.apply("start")
        for _ in range(20):
            s.apply("hint")
        layout = FakeLayout()
        with patch.object(navigator, "session", s):
            navigator.draw_lesson(layout, 24)
        labels = layout.sink["labels"]
        self.assertLessEqual(len(labels), navigator.MAX_PANEL_LINES + 2)
        self.assertIn("続きはブラウザ", labels[-1])


class CodexM1Review(unittest.TestCase):
    """Codex review of custom..0036f8b: generation, body integrity, origin pairing."""

    def setUp(self):
        patcher = patch.object(server, "session", Session())
        patcher.start()
        self.addCleanup(patcher.stop)
        call("load", SAMPLE)
        call("start")

    def test_view_from_an_earlier_blender_run_is_stale(self):
        old = Session()                      # the previous run reached the same revision
        old.apply("load", SAMPLE)
        old.apply("start")
        self.assertEqual(old.revision, server.session.revision)
        code, _, data = http("POST", "/api/lesson/stop", If_Match=f'"{tag(old.status())}"')
        self.assertEqual((412, "stale_revision"), (code, data["code"]))
        self.assertIn("再起動", data["error"])
        self.assertEqual("running", server.session.status()["state"])

    def test_truncated_body_changes_nothing(self):
        before = server.session.status()
        code, _, data = http("POST", "/api/lesson/select", b"1", Content_Length="2",
                             If_Match=f'"{revision()}"')
        self.assertEqual((400, "invalid_request"), (code, data["code"]))
        self.assertEqual(before, server.session.status())

    def test_origin_must_pair_with_host(self):
        for host, origin in (("127.0.0.1:8765", "http://localhost:8765"),
                             ("localhost:8765", "http://127.0.0.1:8765")):
            with self.subTest(host=host):
                code, _, data = http("POST", "/api/lesson/stop", Host=host, Origin=origin,
                                     If_Match=f'"{revision()}"')
                self.assertEqual((403, "forbidden_origin"), (code, data["code"]))
        self.assertEqual("running", server.session.status()["state"])


class RequestFraming(unittest.TestCase):
    """Codex final M1 review: ambiguous body framing is refused before any change."""

    def setUp(self):
        patcher = patch.object(server, "session", Session())
        patcher.start()
        self.addCleanup(patcher.stop)
        call("load", SAMPLE)
        call("start")

    def raw(self, extra_headers, body=b""):
        lines = ["POST /api/lesson/stop HTTP/1.0", f"Host: {HOST}", "Content-Type: application/json",
                 f'If-Match: "{revision()}"', *extra_headers]
        sock = MagicMock()
        sock.makefile.return_value = BytesIO(("\r\n".join(lines) + "\r\n\r\n").encode() + body)
        server.BlenderMentorHTTPHandler(sock, ("127.0.0.1", 0), None)
        response = b"".join(c.args[0] for c in sock.sendall.call_args_list)
        return int(response.split()[1])

    def test_duplicate_or_odd_lengths_and_transfer_encoding(self):
        for headers in (["Content-Length: 0", "Content-Length: 10"],
                        ["Transfer-Encoding: chunked"],
                        ["Transfer-Encoding: chunked", "Content-Length: 0"],
                        ["Content-Length: +0"], ["Content-Length: 0x0"], ["Content-Length: ０"]):
            with self.subTest(headers=headers):
                self.assertEqual(400, self.raw(headers))
        self.assertEqual("running", server.session.status()["state"])
        self.assertEqual(200, self.raw(["Content-Length: 0"]))


class BodyTimeout(LiveServer):
    """A request whose body never arrives is answered with 408 and changes nothing."""

    def test_missing_body_times_out(self):
        import socket
        status = self.request("status")[1]
        port = self.httpd.server_address[1]
        with patch.object(server, "BODY_TIMEOUT", 0.3), \
                socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall((f"POST /api/lesson/load HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n"
                          f"Content-Type: application/json\r\nContent-Length: 10\r\n"
                          f'If-Match: "{tag(status)}"\r\n\r\n').encode())
            chunks = []
            while chunk := sock.recv(4096):
                chunks.append(chunk)
            reply = b"".join(chunks).decode("utf-8", "replace")
        self.assertIn(" 408 ", reply.splitlines()[0])
        self.assertIn("request_timeout", reply)
        self.assertEqual("idle", self.session.status()["state"])

    def test_trickled_body_hits_the_absolute_deadline(self):
        import socket
        import time as clock
        status = self.request("status")[1]
        port = self.httpd.server_address[1]
        with patch.object(server, "BODY_TIMEOUT", 0.5), \
                socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall((f"POST /api/lesson/load HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n"
                          f"Content-Type: application/json\r\nContent-Length: 20\r\n"
                          f'If-Match: "{tag(status)}"\r\n\r\n').encode())
            started = clock.monotonic()
            try:
                for byte in b'{"schema_version": 1':  # one byte every 0.1 s, never idle for long
                    sock.sendall(bytes([byte]))
                    clock.sleep(0.1)
            except OSError:
                pass  # the server answered and closed early, as intended
            chunks = []
            try:
                while chunk := sock.recv(4096):
                    chunks.append(chunk)
            except ConnectionResetError:
                # Closing with unread bytes may reset the connection and drop
                # the 408 reply; the early close itself shows the cut-off.
                pass
        reply = b"".join(chunks).decode("utf-8", "replace")
        if reply:
            self.assertIn(" 408 ", reply.splitlines()[0])
        self.assertLess(clock.monotonic() - started, 3)
        self.assertEqual("idle", self.session.status()["state"])

    # The inherited LiveServer tests are not repeated here.
    test_full_lesson_over_the_socket = None
    test_concurrent_changes_with_one_revision_apply_once = None
    test_cross_site_requests_are_refused_on_the_socket = None


def fake_kind(name="flag", result=None):
    """A check kind for framework tests: passes when snapshot[name] is True."""
    def parse(data, path):
        checks.require(set(data) <= {"check", "message"}, path)

    def evaluate(data, snapshot):
        if snapshot.get(name) is None:
            return checks.outcome(checks.UNKNOWN, [f"{name} unknown"])
        if snapshot[name]:
            return checks.outcome(checks.PASS)
        return checks.failure(data, f"{name} is off")

    return {name: (frozenset(), parse, evaluate)}


def graded_sample(validation=None):
    data = json.loads(SAMPLE)
    for step in data["steps"][:2]:
        step["validation"] = validation or {"type": "scene", "checks": [{"check": "flag"}]}
    data["steps"][2]["validation"] = {"type": "manual"}
    return json.dumps(data, ensure_ascii=False)


class GradingInterface(unittest.TestCase):
    """M2-01: validation format, tri-state results, auto vs manual completion."""

    def setUp(self):
        kinds = patch.dict(checks.KINDS, fake_kind())
        kinds.start()
        self.addCleanup(kinds.stop)
        self.s = Session()
        self.s.apply("load", graded_sample())
        self.s.apply("start")

    def test_unknown_kinds_and_keys_are_rejected(self):
        for validation in ({"type": "scene", "checks": [{"check": "flag", "code": "x"}]},
                           {"type": "scene", "checks": [{"check": "exec"}]},
                           {"type": "scene", "checks": [{"check": "flag", "message": ""}]},
                           {"type": "scene", "checks": [{"check": "flag"}] * 21},
                           {"type": "python", "source": "import os"}):
            with self.subTest(validation=repr(validation)[:60]):
                with self.assertRaises(errors.InvalidLesson) as error:
                    Session().apply("load", graded_sample(validation))
                self.assertIn("validation", str(error.exception))

    def test_results_are_tri_state(self):
        scene = {"type": "scene", "checks": [{"check": "flag"}, {"check": "flag", "message": "旗を立てて"}]}
        self.assertEqual("pass", checks.evaluate(scene, {"flag": True})["result"])
        self.assertEqual({"result": "fail", "messages": ["flag is off", "旗を立てて"]},
                         checks.evaluate(scene, {"flag": False}))
        self.assertEqual("unknown", checks.evaluate(scene, {})["result"])
        self.assertEqual("unknown", checks.evaluate(scene, None)["result"])
        self.assertEqual("unknown", checks.evaluate(scene, {"flag": True, "busy": True})["result"])

    def test_fail_wins_over_unknown(self):
        kinds = patch.dict(checks.KINDS, fake_kind("other"))
        kinds.start()
        self.addCleanup(kinds.stop)
        scene = {"type": "scene", "checks": [{"check": "flag"}, {"check": "other"}]}
        self.assertEqual("fail", checks.evaluate(scene, {"flag": False})["result"])
        self.assertEqual("unknown", checks.evaluate(scene, {"flag": True})["result"])

    def passed(self):
        """Record a PASS for the current target and return its token."""
        token, _ = self.s.grading_target()
        self.assertTrue(self.s.set_feedback(token, checks.outcome(checks.PASS)))
        return token

    def test_grading_target_only_for_open_automatic_steps(self):
        token, validation = self.s.grading_target()
        self.assertEqual((0, "scene"), (token[2], validation["type"]))
        self.s.apply("pause")
        self.assertIsNone(self.s.grading_target())
        self.s.apply("resume")
        self.s.apply("select", 2)            # manual step
        self.assertIsNone(self.s.grading_target())
        self.s.apply("select", 0)
        self.s.apply("auto-complete", self.passed())
        self.s.apply("select", 0)            # back to a completed step
        self.assertIsNone(self.s.grading_target())

    def test_auto_complete_needs_a_recorded_pass_for_the_current_token(self):
        token, _ = self.s.grading_target()
        with self.assertRaises(errors.InvalidTransition):          # nothing recorded yet
            self.s.apply("auto-complete", token)
        self.s.set_feedback(token, checks.outcome(checks.FAIL, ["まだ"]))
        with self.assertRaises(errors.InvalidTransition):          # recorded, but a FAIL
            self.s.apply("auto-complete", token)
        self.s.set_feedback(token, checks.outcome(checks.UNKNOWN, ["?"]))
        with self.assertRaises(errors.InvalidTransition):
            self.s.apply("auto-complete", token)
        token = self.passed()
        status = self.s.apply("auto-complete", token)
        self.assertEqual(([0], [0], 1), (status["done"], status["auto"], status["index"]))
        with self.assertRaises(errors.InvalidTransition):          # the same token twice
            self.s.apply("auto-complete", token)
        self.assertEqual([0], self.s.status()["done"])

    def test_a_pass_from_before_moving_away_is_void(self):
        # Codex M2-01 #1: judge, move away, come back (and fail): the old PASS must not count.
        token = self.passed()
        self.s.apply("select", 1)
        self.s.apply("select", 0)
        with self.assertRaises(errors.InvalidTransition):
            self.s.apply("auto-complete", token)
        self.assertFalse(self.s.set_feedback(token, checks.outcome(checks.PASS)))

    def test_a_pass_from_before_a_restart_is_void(self):
        token = self.passed()
        self.s.apply("complete-step")
        for _ in range(7):
            self.s.apply("complete-step")
        self.s.apply("start")                 # same lesson object, progress cleared
        self.assertEqual(token[2], self.s.grading_target()[0][2])
        with self.assertRaises(errors.InvalidTransition):
            self.s.apply("auto-complete", token)

    def test_an_overtaken_judgement_is_void(self):
        # Codex M2-01 re-review: judgement A starts, B starts and fails, A's late PASS arrives.
        token_a, _ = self.s.grading_target()
        token_b, _ = self.s.grading_target()
        self.assertTrue(self.s.set_feedback(token_b, checks.outcome(checks.FAIL, ["脚が3本"])))
        self.assertFalse(self.s.set_feedback(token_a, checks.outcome(checks.PASS)))
        with self.assertRaises(errors.InvalidTransition):
            self.s.apply("auto-complete", token_a)
        self.assertEqual("fail", self.s.status()["feedback"]["result"])
        self.s.grading_target()                 # a newer judgement is running: keep showing B
        self.assertEqual("fail", self.s.status()["feedback"]["result"])
        # A PASS recorded by A, then a newer judgement C starts: A can no longer complete.
        token_c, _ = self.s.grading_target()
        self.s.set_feedback(token_c, checks.outcome(checks.PASS))
        self.s.grading_target()
        with self.assertRaises(errors.InvalidTransition):
            self.s.apply("auto-complete", token_c)
        self.assertEqual([], self.s.status()["done"])

    def test_pause_and_hint_retire_the_token(self):
        for action in (("pause", "resume"), ("hint",)):
            token = self.passed()
            for name in action:
                self.s.apply(name)
            with self.subTest(action=action), self.assertRaises(errors.InvalidTransition):
                self.s.apply("auto-complete", token)

    def test_manual_completion_is_recorded_as_manual(self):
        self.s.apply("complete-step")
        status = self.s.status()
        self.assertEqual(([0], []), (status["done"], status["auto"]))
        self.s.apply("auto-complete", self.passed())   # step 1
        self.assertEqual([1], self.s.status()["auto"])
        self.s.apply("select", 1)
        self.s.apply("complete-step")         # completing again by hand overrides "auto"
        self.assertEqual([], self.s.status()["auto"])

    def test_feedback_is_kept_out_of_the_revision(self):
        token, _ = self.s.grading_target()
        rev, seq = self.s.revision, self.s.feedback_seq
        result = checks.outcome(checks.FAIL, ["まだです"])
        self.assertTrue(self.s.set_feedback(token, result))
        self.assertTrue(self.s.set_feedback(token, result))
        status = self.s.status()
        self.assertEqual((rev, seq + 1), (status["revision"], status["feedback_seq"]))
        self.assertEqual({"result": "fail", "messages": ["まだです"]}, status["feedback"])
        self.assertTrue(status["graded"])
        self.s.apply("select", 1)
        self.assertIsNone(self.s.status()["feedback"])
        self.assertFalse(self.s.set_feedback(token, result))           # learner moved on

    def test_old_feedback_does_not_reappear_on_a_completed_step(self):
        # Codex M2-01 #4
        token, _ = self.s.grading_target()
        self.s.set_feedback(token, checks.outcome(checks.FAIL, ["まだです"]))
        self.s.apply("complete-step")
        self.s.apply("select", 0)
        self.assertIsNone(self.s.status()["feedback"])

    def test_malformed_check_results_never_pass(self):
        # Codex M2-01 #2: only explicit PASS from every check passes.
        def kind_returning(value):
            def evaluate(data, snapshot):
                if isinstance(value, Exception):
                    raise value
                return value
            return (frozenset(), lambda d, p: None, evaluate)

        scene_validation = {"type": "scene", "checks": [{"check": "odd"}]}
        for value in (checks.outcome(None), None, {"result": "PASS", "messages": []},
                      {"result": "pass"}, [], "pass", KeyError("location")):
            with self.subTest(value=repr(value)[:40]), patch.dict(checks.KINDS, odd=kind_returning(value)):
                self.assertEqual("unknown", checks.evaluate(scene_validation, {})["result"])
        both = {"type": "scene", "checks": [{"check": "odd"}, {"check": "flag"}]}
        with patch.dict(checks.KINDS, odd=kind_returning(None)):
            self.assertEqual("unknown", checks.evaluate(both, {"flag": True})["result"])
            self.assertEqual("fail", checks.evaluate(both, {"flag": False})["result"])

    def test_non_string_check_names_are_invalid_lessons(self):
        # Codex M2-01 #3
        for name in ([], {}, 1, None):
            with self.subTest(name=name), self.assertRaises(errors.InvalidLesson):
                Session().apply("load", graded_sample({"type": "scene", "checks": [{"check": name}]}))

    def test_auto_complete_is_not_reachable_from_outside(self):
        with patch.object(server, "session", self.s):
            code, _, data = http("POST", "/api/lesson/auto-complete", b"0", If_Match=f'"{revision()}"')
        self.assertEqual((404, "unknown_action"), (code, data["code"]))
        self.assertNotIn("auto-complete", navigator.OPERATOR_ACTIONS)


def obj(name="Cube", type="MESH", location=(0, 0, 0), rotation=(0, 0, 0), scale=(1, 1, 1),
        dimensions=(2, 2, 2), selected=False, **extra):
    return dict(name=name, type=type, location=list(location), rotation=list(rotation),
                scale=list(scale), dimensions=list(dimensions), selected=selected, **extra)


def scene(*objects, mode="OBJECT", **extra):
    return {"mode": mode, "objects": list(objects), **extra}


def judge(*check_list, snapshot):
    validation = {"type": "scene", "checks": list(check_list)}
    checks.parse_validation(validation)
    return checks.evaluate(validation, snapshot)


CORNERS = [[0.85, 0.85, 0.5], [-0.85, 0.85, 0.5], [-0.85, -0.85, 0.5], [0.85, -0.85, 0.5]]
LEG = {"type": "MESH", "dimensions": [0.1, 0.1, 1]}


def legs(points):
    return [obj(f"Leg{i}", location=p, dimensions=(0.1, 0.1, 1)) for i, p in enumerate(points)]


class TransformChecks(unittest.TestCase):
    """M2-02: location, rotation, scale and dimensions within tolerances."""

    def test_tolerance_boundaries(self):
        check = {"check": "objects", "match": {"location": [0, 0, 1.05]}, "count": 1}
        self.assertEqual("pass", judge(check, snapshot=scene(obj(location=(0, 0, 1.0595))))["result"])
        self.assertEqual("fail", judge(check, snapshot=scene(obj(location=(0, 0, 1.0605))))["result"])
        loose = {"check": "objects", "match": {"location": [0, 0, 1.05], "tolerance": 0.1}, "count": 1}
        self.assertEqual("pass", judge(loose, snapshot=scene(obj(location=(0, 0, 1.12))))["result"])

    def test_rotation_wraps_around(self):
        check = {"check": "objects", "match": {"rotation": [0, 0, 0]}, "count": 1}
        for angle, result in ((359.5, "pass"), (-0.5, "pass"), (360.8, "pass"), (10, "fail"),
                              (180, "fail")):
            with self.subTest(angle=angle):
                got = judge(check, snapshot=scene(obj(rotation=(0, 0, angle))))
                self.assertEqual(result, got["result"])

    def test_scale_dimensions_and_type(self):
        top = {"type": "MESH", "dimensions": [2, 2, 0.1], "scale": [1, 1, 1]}
        check = {"check": "objects", "match": top, "count": 1}
        self.assertEqual("pass", judge(check, snapshot=scene(obj(dimensions=(2, 2, 0.1))))["result"])
        unapplied = scene(obj(dimensions=(2, 2, 0.1), scale=(1, 1, 0.05)))
        self.assertEqual("fail", judge(check, snapshot=unapplied)["result"])
        empty = scene(obj(type="EMPTY", dimensions=(2, 2, 0.1)))
        self.assertEqual("fail", judge(check, snapshot=empty)["result"])

    def test_count_is_exact(self):
        check = {"check": "objects", "match": {"dimensions": [2, 2, 2]}, "count": 1}
        result = judge(check, snapshot=scene(obj(), obj("Cube.001")))
        self.assertEqual("fail", result["result"])
        self.assertIn("2個", result["messages"][0])
        self.assertEqual("fail", judge(check, snapshot=scene())["result"])

    def test_four_legs_pass_and_three_legs_do_not(self):
        check = {"check": "objects_at", "match": LEG, "locations": CORNERS}
        self.assertEqual("pass", judge(check, snapshot=scene(*legs(CORNERS)))["result"])
        result = judge(check, snapshot=scene(*legs(CORNERS[:3])))
        self.assertEqual("fail", result["result"])
        self.assertIn("3個", result["messages"][0])
        self.assertTrue(any("(0.85, -0.85, 0.5)" in m for m in result["messages"]))

    def test_extra_or_misplaced_legs(self):
        check = {"check": "objects_at", "match": LEG, "locations": CORNERS}
        five = scene(*legs(CORNERS + [[0, 0, 0.5]]))
        self.assertEqual("fail", judge(check, snapshot=five)["result"])
        loose = dict(check, exact=False)
        self.assertEqual("pass", judge(loose, snapshot=five)["result"])
        stacked = scene(*legs(CORNERS[:3] + [CORNERS[0]]))   # two legs in one corner
        self.assertEqual("fail", judge(check, snapshot=stacked)["result"])

    def test_assignment_is_not_greedy(self):
        # Both objects fit the first spot, only one fits the second: a greedy
        # pairing would give the first spot away and fail.
        spots = [[0, 0, 0], [0.4, 0, 0]]
        match = {"type": "MESH", "tolerance": 0.25}
        pieces = [obj("A", location=(0.2, 0, 0)), obj("B", location=(0, 0, 0))]
        check = {"check": "objects_at", "match": match, "locations": spots}
        self.assertEqual("pass", judge(check, snapshot=scene(*pieces))["result"])

    def test_lesson_message_replaces_the_generic_header(self):
        check = {"check": "objects_at", "match": LEG, "locations": CORNERS,
                 "message": "脚を4本、四隅に置いてください"}
        result = judge(check, snapshot=scene(*legs(CORNERS[:3])))
        self.assertEqual("脚を4本、四隅に置いてください", result["messages"][0])


class SelectionAndModeChecks(unittest.TestCase):
    """M2-03: interaction mode, selected objects and the active object."""

    def test_mode(self):
        check = {"check": "mode", "mode": "OBJECT"}
        self.assertEqual("pass", judge(check, snapshot=scene())["result"])
        result = judge(check, snapshot=scene(mode="EDIT_MESH"))
        self.assertEqual("fail", result["result"])
        self.assertIn("オブジェクトモードに切り替えてください（現在: 編集モード）", result["messages"])
        self.assertEqual("fail", judge(check, snapshot=scene(mode="POSE"))["result"])

    def test_exactly_the_cube_is_selected(self):
        check = {"check": "selection", "count": 1, "match": {"type": "MESH", "dimensions": [2, 2, 2]}}
        cube, camera = obj(selected=True), obj("Camera", type="CAMERA", selected=False)
        self.assertEqual("pass", judge(check, snapshot=scene(cube, camera))["result"])
        both = scene(cube, dict(camera, selected=True))
        result = judge(check, snapshot=both)
        self.assertEqual("fail", result["result"])
        self.assertIn("2個", result["messages"][0])
        wrong = scene(obj(selected=False), dict(camera, selected=True))
        self.assertIn("Camera", judge(check, snapshot=wrong)["messages"][0])
        self.assertEqual("fail", judge({"check": "selection", "match": {"type": "MESH"}},
                                       snapshot=scene(obj()))["result"])

    def test_active_object(self):
        check = {"check": "selection", "active": {"type": "MESH"}}
        cube = obj(selected=True)
        self.assertEqual("pass", judge(check, snapshot=scene(cube, active="Cube"))["result"])
        self.assertEqual("fail", judge(check, snapshot=scene(cube, active=None))["result"])
        lamp = obj("Light", type="LIGHT")
        self.assertEqual("fail", judge(check, snapshot=scene(cube, lamp, active="Light"))["result"])


class MeshChecks(unittest.TestCase):
    """M2-04: vertex and face counts; Edit Mode makes them unknown, never a pass."""

    CUBE = {"check": "objects", "match": {"type": "MESH", "vertices": 8, "faces": 6}, "count": 1}

    def test_counts(self):
        cube = obj(mesh={"vertices": 8, "faces": 6})
        self.assertEqual("pass", judge(self.CUBE, snapshot=scene(cube))["result"])
        subdivided = obj(mesh={"vertices": 26, "faces": 24})
        result = judge(self.CUBE, snapshot=scene(subdivided))
        self.assertEqual("fail", result["result"])

    def test_edit_mode_is_unknown(self):
        editing = obj(mesh=None)
        result = judge(self.CUBE, snapshot=scene(editing, mode="EDIT_MESH"))
        self.assertEqual("unknown", result["result"])
        self.assertIn("編集モード中", result["messages"][0])
        selection = {"check": "selection", "count": 1, "match": {"type": "MESH", "faces": 6}}
        self.assertEqual("unknown", judge(selection, snapshot=scene(dict(editing, selected=True)))["result"])
        at = {"check": "objects_at", "match": {"type": "MESH", "faces": 6}, "locations": [[0, 0, 0]]}
        self.assertEqual("unknown", judge(at, snapshot=scene(editing))["result"])

    def test_unknown_does_not_hide_a_certain_failure(self):
        # One cube is being edited but two others already match: the count is wrong for sure.
        many = [obj(f"C{i}", mesh={"vertices": 8, "faces": 6}) for i in range(2)] + [obj("E", mesh=None)]
        self.assertEqual("fail", judge(self.CUBE, snapshot=scene(*many))["result"])

    def test_non_mesh_objects_never_match_counts(self):
        loose = {"check": "objects", "match": {"faces": 6}, "count": 1}
        self.assertEqual("fail", judge(loose, snapshot=scene(obj(type="EMPTY")))["result"])


class CodexM2TransformReview(unittest.TestCase):
    """Codex review of M2-02/03 (aa32f56)."""

    def test_overlapping_spots_are_judged_quickly(self):
        spots = [[i * 0.001, 0, 0] for i in range(20)]
        pieces = [obj(f"P{i}", location=(0.005, 0, 0)) for i in range(19)]
        check = {"check": "objects_at", "match": {"type": "MESH", "tolerance": 0.5},
                 "locations": spots, "exact": False}
        started = time.monotonic()
        self.assertEqual("fail", judge(check, snapshot=scene(*pieces))["result"])
        self.assertLess(time.monotonic() - started, 1.0)

    def test_missing_or_nan_readings_are_unknown(self):
        check = {"check": "objects", "match": {"location": [1, 0, 0]}, "count": 1}
        for location in ([], [float("nan"), 0, 0], None, [1, 0]):
            with self.subTest(location=location):
                bad = dict(obj(), location=location)
                self.assertEqual("unknown", judge(check, snapshot=scene(bad))["result"])
        at = {"check": "objects_at", "match": {"type": "MESH"}, "locations": [[0, 0, 0]]}
        self.assertEqual("unknown", judge(at, snapshot=scene(dict(obj(), location=[])))["result"])
        selected = {"check": "selection", "match": {"location": [1, 0, 0]}}
        bad = dict(obj(selected=True), location=[float("nan")] * 3)
        self.assertEqual("unknown", judge(selected, snapshot=scene(bad))["result"])

    def test_exact_boundary_passes(self):
        for target, actual in ((1, 1.01), (1, 0.99), (-1, -1.01), (0.85, 0.86), (1000.5, 1000.51)):
            check = {"check": "objects", "match": {"location": [target, 0, 0]}, "count": 1}
            with self.subTest(actual=actual):
                self.assertEqual("pass", judge(check, snapshot=scene(obj(location=(actual, 0, 0))))["result"])
        check = {"check": "objects", "match": {"location": [1, 0, 0]}, "count": 1}
        self.assertEqual("fail", judge(check, snapshot=scene(obj(location=(1.0101, 0, 0))))["result"])
        spin = {"check": "objects", "match": {"rotation": [0, 0, 90]}, "count": 1}
        self.assertEqual("pass", judge(spin, snapshot=scene(obj(rotation=(0, 0, 91))))["result"])
        at = {"check": "objects_at", "match": {"type": "MESH"}, "locations": [[1, 0, 0]]}
        self.assertEqual("pass", judge(at, snapshot=scene(obj(location=(1.01, 0, 0))))["result"])

    def test_only_unplaced_spots_are_reported(self):
        spots = [[0, 0, 0], [0.01, 0, 0], [2, 0, 0], [3, 0, 0]]
        pieces = [obj(f"L{x}", location=(x, 0, 0)) for x in (0, 2, 3)]
        check = {"check": "objects_at", "match": {"type": "MESH"}, "locations": spots}
        result = judge(check, snapshot=scene(*pieces))
        self.assertEqual("fail", result["result"])
        placed = [m for m in result["messages"] if m.startswith("次の位置")]
        self.assertEqual(1, len(placed))
        self.assertNotIn("(2, 0, 0)", placed[0])
        self.assertNotIn("(3, 0, 0)", placed[0])

    def test_bad_mode_values_are_invalid_lessons(self):
        for mode in ([], {}, None, 1):
            validation = {"type": "scene", "checks": [{"check": "mode", "mode": mode}]}
            with self.subTest(mode=mode), self.assertRaises(errors.InvalidLesson):
                Session().apply("load", graded_sample(validation))

    def test_huge_integers_are_invalid_lessons(self):
        for key in ("location", "scale", "rotation", "dimensions", "tolerance"):
            value = 10 ** 400 if key == "tolerance" else [10 ** 400, 1, 1]
            match = {"type": "MESH", key: value}
            validation = {"type": "scene", "checks": [{"check": "objects", "match": match, "count": 1}]}
            with self.subTest(key=key), self.assertRaises(errors.InvalidLesson):
                Session().apply("load", graded_sample(validation))


class CodexM2TransformReReview(unittest.TestCase):
    """Codex re-review of M2-02..04 (b1ff818)."""

    def test_rounding_allowance_is_not_a_share_of_the_coordinates(self):
        far = {"check": "objects", "match": {"location": [1000000, 0, 0], "tolerance": 0.00001}, "count": 1}
        self.assertEqual("fail", judge(far, snapshot=scene(obj(location=(999999.9995, 0, 0))))["result"])
        tiny = {"check": "objects", "match": {"location": [0, 0, 0], "tolerance": 1e-6}, "count": 1}
        self.assertEqual("fail", judge(tiny, snapshot=scene(obj(location=(1.5e-6, 0, 0))))["result"])
        self.assertEqual("pass", judge(tiny, snapshot=scene(obj(location=(1e-6, 0, 0))))["result"])
        spin = {"check": "objects", "match": {"rotation": [0, 0, 0], "angle_tolerance": 0.001}, "count": 1}
        self.assertEqual("fail", judge(spin, snapshot=scene(obj(rotation=(0, 0, 720.01))))["result"])
        self.assertEqual("pass", judge(spin, snapshot=scene(obj(rotation=(0, 0, 720.001))))["result"])

    def test_unreadable_mesh_counts_are_unknown(self):
        none = {"check": "objects", "match": {"type": "MESH", "faces": 6}, "count": 0}
        for mesh in ({"vertices": 8, "faces": None}, {"vertices": 8, "faces": float("nan")},
                     {"vertices": 8, "faces": True}, {"vertices": 8}, {"faces": -1}, [], "x"):
            with self.subTest(mesh=mesh):
                self.assertEqual("unknown", judge(none, snapshot=scene(obj(mesh=mesh)))["result"])
        # A certain mismatch on a readable key still fails.
        both = {"check": "objects", "match": {"type": "MESH", "vertices": 8, "faces": 6}, "count": 1}
        self.assertEqual("fail", judge(both, snapshot=scene(obj(mesh={"vertices": 9, "faces": None})))["result"])

    def test_objects_at_does_not_hide_certain_results(self):
        at = {"check": "objects_at", "match": {"type": "MESH", "faces": 6}, "locations": [[0, 0, 0]]}
        cubes = [obj(f"C{i}", mesh={"vertices": 8, "faces": 6}) for i in range(2)]
        editing = obj("E", mesh=None)
        self.assertEqual("fail", judge(at, snapshot=scene(*cubes, editing))["result"])     # already too many
        loose = dict(at, exact=False)
        self.assertEqual("pass", judge(loose, snapshot=scene(cubes[0], editing))["result"])
        self.assertEqual("unknown", judge(at, snapshot=scene(cubes[0], editing))["result"])
        far = obj("F", location=(5, 0, 0), mesh=None)          # cannot reach the spot even if it matched
        self.assertEqual("fail", judge(at, snapshot=scene(far))["result"])
        self.assertEqual("unknown", judge(at, snapshot=scene(obj("E", mesh=None)))["result"])

    def test_whole_floats_are_counts(self):
        for value in (1.0, 1e0):
            for check in ({"check": "objects", "match": {"type": "MESH", "faces": value * 6}, "count": value},
                          {"check": "selection", "count": value}):
                validation = {"type": "scene", "checks": [check]}
                with self.subTest(check=check):
                    lesson = Session().apply("load", graded_sample(validation))
                    self.assertEqual("ready", lesson["state"])
        with self.assertRaises(errors.InvalidLesson):
            Session().apply("load", graded_sample(
                {"type": "scene", "checks": [{"check": "selection", "count": 1.5}]}))
        check = {"check": "objects", "match": {"type": "MESH"}, "count": 2.0}
        self.assertIn("必要: 2個", judge(check, snapshot=scene(obj()))["messages"][0])

    def test_small_tolerances_are_readable(self):
        check = {"check": "selection", "match": {"location": [1, 0, 0], "tolerance": 0.0001}}
        message = judge(check, snapshot=scene(obj(selected=True, location=(1.0004, 0, 0))))["messages"][1]
        self.assertIn("1.0004", message)
        self.assertIn("±0.0001", message)


class CodexM2TransformFinalReview(unittest.TestCase):
    """Codex second re-review of M2-02..04 (3826308)."""

    def test_rotation_boundaries(self):
        exact = {"check": "objects", "match": {"rotation": [0, 0, 0.05], "angle_tolerance": 0.05}, "count": 1}
        self.assertEqual("pass", judge(exact, snapshot=scene(obj(rotation=(0, 0, 0))))["result"])
        self.assertEqual("pass", judge(exact, snapshot=scene(obj(rotation=(0, 0, 360.1))))["result"])
        self.assertEqual("fail", judge(exact, snapshot=scene(obj(rotation=(0, 0, 0.1001))))["result"])
        tight = {"check": "objects", "match": {"rotation": [0, 0, 0], "angle_tolerance": 1e-6}, "count": 1}
        self.assertEqual("fail", judge(tight, snapshot=scene(obj(rotation=(0, 0, 2e-6))))["result"])

    def test_certain_objects_off_their_spot_fail_despite_unknowns(self):
        at = {"check": "objects_at", "match": {"type": "MESH", "vertices": 8}, "locations": [[0, 0, 0]]}
        aside = obj("Certain", location=(1, 0, 0), mesh={"vertices": 8, "faces": 6})
        editing = obj("Editing", location=(0, 0, 0), mesh=None)
        result = judge(at, snapshot=scene(aside, editing))
        self.assertEqual("fail", result["result"])
        self.assertTrue(any("Certain" in m for m in result["messages"]))
        self.assertEqual("unknown", judge(at, snapshot=scene(editing))["result"])

    def test_allowance_never_dominates_the_tolerance(self):
        self.assertFalse(checks.within(1000000, 999999.9999999997, 1e-12))
        self.assertTrue(checks.within(1.01, 1, 0.01))
        self.assertTrue(checks.within(-0.86, -0.85, 0.01))

    def test_smallest_tolerance_is_readable(self):
        check = {"check": "selection", "match": {"location": [1, 0, 0], "tolerance": 1e-6}}
        message = judge(check, snapshot=scene(obj(selected=True, location=(1.000004, 0, 0))))["messages"][1]
        self.assertIn("1.000004", message)
        self.assertIn("±0.000001", message)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class MonitorRules(unittest.TestCase):
    """M2-05: judging on a timer, settling, auto-completion and its guards."""

    CHECK = {"check": "objects", "match": {"type": "MESH", "location": [0, 0, 1]}, "count": 1}

    def setUp(self):
        self.s = Session()
        self.s.apply("load", graded_sample({"type": "scene", "checks": [self.CHECK]}))
        self.s.apply("start")
        self.clock = Clock()
        self.snapshot = scene(obj(location=(0, 0, 0)))
        self.m = monitor_module.Monitor(self.s, lambda: self.snapshot, clock=self.clock)

    def run_for(self, seconds, step=0.1):
        results = []
        end = self.clock.now + seconds
        while self.clock.now < end - 1e-9:
            results.append(self.m.tick())
            self.clock.now += step
        return results

    def place(self, z):
        self.snapshot = scene(obj(location=(0, 0, z)))

    def test_completes_after_passing_for_the_settle_time(self):
        self.run_for(1)
        self.assertEqual("fail", self.s.status()["feedback"]["result"])
        self.place(1)
        self.clock.now += monitor_module.INTERVAL
        self.m.tick()
        self.assertEqual([], self.s.status()["done"])        # just reached: not yet
        self.assertEqual("pass", self.s.status()["feedback"]["result"])
        self.run_for(1)
        status = self.s.status()
        self.assertEqual(([0], [0], 1), (status["done"], status["auto"], status["index"]))

    def test_passing_through_the_target_does_not_complete(self):
        for z in (0.2, 0.6, 1.0, 1.4, 1.8, 1.0, 0.5):       # a drag that crosses z=1 twice
            self.place(z)
            self.run_for(0.3)
        self.assertEqual([], self.s.status()["done"])

    def test_busy_operator_or_unreadable_scene_is_unknown(self):
        self.snapshot = dict(scene(obj(location=(0, 0, 1))), busy=True)
        self.run_for(2)
        self.assertEqual("unknown", self.s.status()["feedback"]["result"])
        self.assertEqual([], self.s.status()["done"])

        def broken():
            raise RuntimeError("context is incomplete")
        self.m.capture = broken
        self.run_for(2)
        self.assertEqual("unknown", self.s.status()["feedback"]["result"])
        self.assertEqual([], self.s.status()["done"])

    def test_completes_once_and_then_watches_the_next_step(self):
        self.place(1)
        self.run_for(3)
        status = self.s.status()
        # Step 1 has the same condition and is already met: it completes too,
        # each step on its own settle time; manual step 2 is never auto-completed.
        self.assertEqual(([0, 1], [0, 1], 2), (status["done"], status["auto"], status["index"]))
        self.run_for(3)
        self.assertEqual([0, 1], self.s.status()["done"])

    def test_pause_stops_judging(self):
        self.place(1)
        self.m.tick()
        self.s.apply("pause")
        seq = self.s.feedback_seq
        self.assertEqual([None] * 10, self.run_for(1))
        self.assertEqual(seq, self.s.feedback_seq)
        self.s.apply("resume")
        self.m.tick()
        self.assertEqual([], self.s.status()["done"])         # the wait starts again after resuming
        self.run_for(1)
        self.assertEqual([0], self.s.status()["done"])

    def test_learner_moving_during_the_wait_restarts_it(self):
        self.place(1)
        self.m.tick()
        self.clock.now += 0.3
        self.s.apply("select", 1)
        self.s.apply("select", 0)
        self.m.tick()
        self.assertEqual([], self.s.status()["done"])
        self.clock.now += 0.3
        self.m.tick()
        self.assertEqual([], self.s.status()["done"])
        self.run_for(1)
        self.assertEqual([0], self.s.status()["done"])

    def test_undo_before_settling_cancels(self):
        self.place(1)
        self.run_for(0.3)
        self.place(0)                                          # Ctrl+Z
        self.run_for(0.3)
        self.place(1)
        self.run_for(0.3)
        self.assertEqual([], self.s.status()["done"])

    def test_manual_completion_while_passing(self):
        self.place(1)
        self.m.tick()
        self.s.apply("complete-step")
        self.run_for(0.2)
        self.assertEqual(([0], []), (self.s.status()["done"], self.s.status()["auto"]))

    def test_interval_limits_judgements(self):
        calls = []
        self.m.capture = lambda: calls.append(1) or self.snapshot
        for _ in range(10):
            self.m.tick()
            self.clock.now += 0.05
        self.assertEqual(2, len(calls))

    def test_three_legs_never_complete(self):
        legs_check = {"check": "objects_at", "match": LEG, "locations": CORNERS}
        self.s.apply("stop")
        self.s.apply("load", graded_sample({"type": "scene", "checks": [legs_check]}))
        self.s.apply("start")
        self.snapshot = scene(*legs(CORNERS[:3]))
        self.run_for(5)
        self.assertEqual([], self.s.status()["done"])
        self.snapshot = scene(*legs(CORNERS))
        self.run_for(1)
        self.assertEqual([0], self.s.status()["done"])


class WatchTimer(unittest.TestCase):
    """M2-05: the persistent main-thread timer judges, refreshes and survives errors."""

    def test_register_and_unregister_the_timer(self):
        timers = navigator.bpy.app.timers
        timers.reset_mock()
        timers.is_registered.return_value = False
        navigator.register()
        timers.register.assert_called_once()
        self.assertIs(navigator._watch_session, timers.register.call_args.args[0])
        timers.is_registered.return_value = True
        navigator.unregister()
        timers.unregister.assert_called_once_with(navigator._watch_session)

    def test_feedback_change_redraws_without_a_revision_change(self):
        fresh = Session()
        fresh.apply("load", graded_sample({"type": "scene", "checks": [MonitorRules.CHECK]}))
        fresh.apply("start")
        snapshot = scene(obj(location=(0, 0, 0)))
        with patch.object(navigator, "session", fresh), patch.object(navigator, "refresh") as refresh, \
                patch.object(navigator, "monitor", monitor_module.Monitor(fresh, lambda: snapshot)):
            navigator._shown_revision = fresh.revision
            navigator._shown_feedback = fresh.feedback_seq
            navigator._watch_session()
            refresh.assert_called_once()
            self.assertEqual(fresh.revision, fresh.status()["revision"])

    def test_a_failing_monitor_does_not_stop_the_timer(self):
        broken = MagicMock()
        broken.tick.side_effect = RuntimeError("boom")
        with patch.object(navigator, "monitor", broken), patch.object(navigator, "refresh"), \
                patch("builtins.print"):
            self.assertEqual(navigator.WATCH_INTERVAL, navigator._watch_session())


class FakeVec(list):
    pass


class FakeQuat:
    def __init__(self, euler):
        self.euler = euler

    def to_euler(self, order):
        assert order == "XYZ"
        return list(self.euler)


class FakeMatrix:
    def __init__(self, location, euler, scale):
        self.parts = (list(location), FakeQuat(euler), list(scale))

    def decompose(self):
        return self.parts


class FakeObject:
    def __init__(self, name, type="MESH", location=(0, 0, 0), euler=(0, 0, 0), scale=(1, 1, 1),
                 dimensions=(2, 2, 2), visible=True, selected=False, mode="OBJECT", counts=(8, 6)):
        self.name, self.type, self.mode = name, type, mode
        self.matrix_world = FakeMatrix(location, euler, scale)
        self.dimensions = list(dimensions)
        self.visible, self.selected = visible, selected
        self.data = MagicMock()
        self.data.vertices = [0] * counts[0]
        self.data.polygons = [0] * counts[1]

    def visible_get(self, view_layer=None):
        return self.visible

    def select_get(self, view_layer=None):
        return self.selected


class Collection(list):
    active = None


def fake_context(objects, mode="OBJECT", active=None, modal=()):
    context = MagicMock()
    context.view_layer.objects = Collection(objects)
    context.view_layer.objects.active = active
    context.mode = mode
    window = MagicMock()
    window.modal_operators = [MagicMock(bl_idname=name) for name in modal]
    context.window_manager.windows = [window]
    return context


class SceneSnapshot(unittest.TestCase):
    """M2-05: the snapshot copies plain values from bpy objects."""

    def test_visible_objects_in_world_space_and_degrees(self):
        cube = FakeObject("Cube", location=(1, 2, 3), euler=(0, 0, math.pi / 2), selected=True)
        hidden = FakeObject("Hidden", visible=False)
        snap = scene_module.capture(fake_context([cube, hidden], active=cube))
        self.assertEqual(["Cube"], [o["name"] for o in snap["objects"]])
        entry = snap["objects"][0]
        self.assertEqual([1.0, 2.0, 3.0], entry["location"])
        self.assertAlmostEqual(90.0, entry["rotation"][2])
        self.assertEqual({"vertices": 8, "faces": 6}, entry["mesh"])
        self.assertTrue(entry["selected"] and entry["active"])
        self.assertEqual(("OBJECT", "Cube", False), (snap["mode"], snap["active"], snap["busy"]))
        json.dumps(snap)  # plain data only

    def test_edit_mode_mesh_is_not_read(self):
        editing = FakeObject("Cube", mode="EDIT")
        snap = scene_module.capture(fake_context([editing], mode="EDIT_MESH", active=editing))
        self.assertIsNone(snap["objects"][0]["mesh"])
        self.assertNotIn("mesh", scene_module.capture(fake_context([FakeObject("L", type="LIGHT")]))["objects"][0])

    def test_modal_transform_marks_busy(self):
        for name, busy in (("TRANSFORM_OT_translate", True), ("transform.rotate", True),
                           ("MESH_OT_extrude_region", True), ("VIEW3D_OT_rotate", False),
                           ("SOME_OT_timer", False)):
            with self.subTest(name=name):
                snap = scene_module.capture(fake_context([], modal=[name]))
                self.assertEqual(busy, snap["busy"])

    def test_no_view_layer_or_too_many_objects(self):
        context = MagicMock(view_layer=None)
        self.assertIsNone(scene_module.capture(context))
        many = [FakeObject(f"O{i}", counts=(0, 0)) for i in range(scene_module.MAX_OBJECTS + 1)]
        self.assertIsNone(scene_module.capture(fake_context(many)))


class PanelFeedback(unittest.TestCase):
    """M2-05: the Blender panel shows the check of the current step."""

    BASE = {"index": 0, "done": [], "auto": [], "graded": True, "feedback": None}

    def test_lines(self):
        cases = [
            ({}, ["Blenderの操作を確認しています…"]),
            ({"graded": False}, []),
            ({"feedback": {"result": "pass", "messages": []}},
             ["✓ 条件を満たしました。確認が終わると次へ進みます"]),
            ({"feedback": {"result": "fail", "messages": ["脚が3本です"]}},
             ["まだ条件を満たしていません", "脚が3本です"]),
            ({"feedback": {"result": "unknown", "messages": ["操作の途中"]}}, ["今は確認できません", "操作の途中"]),
            ({"done": [0], "auto": [0]}, ["✓ 自動で確認済み"]),
            ({"done": [0], "graded": False}, ["✓ 完了済み（手動）"]),
        ]
        for change, lines in cases:
            with self.subTest(change=change):
                self.assertEqual(lines, navigator.check_lines({**self.BASE, **change}))

    def test_panel_draws_feedback_of_a_running_lesson(self):
        fresh = Session()
        fresh.apply("load", graded_sample({"type": "scene", "checks": [MonitorRules.CHECK]}))
        fresh.apply("start")
        token, _ = fresh.grading_target()
        fresh.set_feedback(token, checks.outcome(checks.FAIL, ["脚が3本です"]))
        layout = FakeLayout()
        with patch.object(navigator, "session", fresh):
            navigator.draw_lesson(layout, 400)
        self.assertIn("脚が3本です", layout.sink["labels"])


class CodexM205Review(unittest.TestCase):
    """Codex review of M2-05 (91ef662)."""

    def test_loading_another_file_pauses_the_lesson(self):
        fresh = Session()
        fresh.apply("load", graded_sample({"type": "scene", "checks": [MonitorRules.CHECK]}))
        fresh.apply("start")
        watcher = monitor_module.Monitor(fresh, lambda: None)
        watcher.passing_since = ((None,), 0)
        with patch.object(navigator, "session", fresh), patch.object(navigator, "monitor", watcher):
            navigator._on_load_pre(None)
            self.assertEqual("paused", fresh.status()["state"])
            self.assertIsNone(watcher.passing_since)
            self.assertIsNone(fresh.grading_target())
            with patch("builtins.print"):
                navigator._on_load_pre(None)          # already paused: nothing happens
        self.assertTrue(navigator._on_load_pre._bpy_persistent)

    def test_load_handler_is_registered_and_removed(self):
        handlers = navigator.bpy.app.handlers
        handlers.load_pre = []
        navigator.bpy.app.timers.is_registered.return_value = False
        navigator.register()
        navigator.register()
        self.assertEqual([navigator._on_load_pre], handlers.load_pre)
        navigator.bpy.app.timers.is_registered.return_value = True
        navigator.unregister()
        self.assertEqual([], handlers.load_pre)

    def test_mesh_shared_with_an_edited_object_is_not_read(self):
        shared = FakeObject("Linked")
        shared.data.is_editmode = True                 # Alt+D duplicate edited through another object
        snap = scene_module.capture(fake_context([shared]))
        self.assertIsNone(snap["objects"][0]["mesh"])

    def test_busy_skips_reading_the_scene(self):
        cube = FakeObject("Cube")
        cube.visible_get = MagicMock(return_value=True)
        snap = scene_module.capture(fake_context([cube], modal=["TRANSFORM_OT_translate"]))
        self.assertTrue(snap["busy"])
        cube.visible_get.assert_not_called()

    def test_scanning_stops_early(self):
        calls = []

        class Counted(FakeObject):
            def visible_get(self, view_layer=None):
                calls.append(1)
                return self.visible
        shown = [Counted(f"V{i}", counts=(0, 0)) for i in range(scene_module.MAX_OBJECTS + 50)]
        self.assertIsNone(scene_module.capture(fake_context(shown)))
        self.assertEqual(scene_module.MAX_OBJECTS + 1, len(calls))
        calls.clear()
        hidden = [Counted(f"H{i}", visible=False) for i in range(scene_module.MAX_SCANNED + 50)]
        self.assertIsNone(scene_module.capture(fake_context(hidden)))
        self.assertEqual(scene_module.MAX_SCANNED, len(calls))

    def test_same_judgement_does_not_bump_feedback_seq(self):
        fresh = Session()
        fresh.apply("load", graded_sample({"type": "scene", "checks": [MonitorRules.CHECK]}))
        fresh.apply("start")
        clock = Clock()
        snapshot = scene(obj(location=(0, 0, 0)))
        watcher = monitor_module.Monitor(fresh, lambda: snapshot, clock=clock)
        watcher.tick()
        seq = fresh.feedback_seq
        for _ in range(20):
            clock.now += 0.3
            watcher.tick()
        self.assertEqual(seq, fresh.feedback_seq)
        snapshot = scene(obj("A", location=(0, 0, 1)), obj("B", location=(0, 0, 1)))  # "2個": a new message
        clock.now += 0.3
        watcher.tick()
        self.assertEqual(seq + 1, fresh.feedback_seq)


def table_scene(*extra, top=None, mode="OBJECT", selected="Cube"):
    """The default startup scene with the cube changed into ``top`` (a dict of fields)."""
    camera = obj("Camera", type="CAMERA", location=(7.36, -6.93, 4.96), dimensions=(0, 0, 0))
    light = obj("Light", type="LIGHT", location=(4.08, 1.0, 5.9), dimensions=(0, 0, 0))
    cube = obj("Cube", **{"mesh": {"vertices": 8, "faces": 6}, **(top or {})})
    objects = [cube, camera, light, *extra]
    for o in objects:
        o["selected"] = o["name"] == selected
    return scene(*objects, mode=mode, active=selected)


TABLETOP = {"dimensions": (2, 2, 0.1), "location": (0, 0, 1.05)}


def table_legs(points):
    return [obj(f"Leg{i}", location=p, dimensions=(0.1, 0.1, 1), scale=(0.05, 0.05, 0.5),
                mesh={"vertices": 8, "faces": 6}) for i, p in enumerate(points)]


class TableLesson(unittest.TestCase):
    """M2-06: the table lesson advances on correct work only."""

    def setUp(self):
        self.s = Session()
        self.s.apply("load", SAMPLE)
        self.s.apply("start")
        self.clock = Clock()
        self.snapshot = None
        self.m = monitor_module.Monitor(self.s, lambda: self.snapshot, clock=self.clock)

    def settle(self, snapshot, seconds=1.5):
        self.snapshot = snapshot
        end = self.clock.now + seconds
        while self.clock.now < end:
            self.m.tick()
            self.clock.now += 0.1
        return self.s.status()

    def test_lesson_file_matches_the_schema_and_grades_seven_steps(self):
        schema = json.loads((ROOT / "lessons" / "schema.json").read_text())
        data = json.loads(SAMPLE)
        self.assertTrue(schema_valid(data, schema, schema))
        graded = [s["id"] for s in data["steps"] if s["validation"]["type"] == "scene"]
        self.assertEqual(["select", "flatten", "raise", "apply", "add", "leg", "duplicate"], graded)

    def test_correct_work_advances_through_every_graded_step(self):
        flat = {"dimensions": (2, 2, 0.1), "scale": (1, 1, 0.05)}
        new_cube = obj("Cube.001", mesh={"vertices": 8, "faces": 6})
        steps = [
            table_scene(),                                                      # select
            table_scene(top=flat),                                              # flatten
            table_scene(top={**flat, "location": (0, 0, 1.05)}),                # raise
            table_scene(top=TABLETOP),                                          # apply
            table_scene(new_cube, top=TABLETOP, selected="Cube.001"),          # add
            table_scene(*table_legs(CORNERS[:1]), top=TABLETOP, selected="Leg0"),  # leg
            table_scene(*table_legs(CORNERS), top=TABLETOP),                    # duplicate
        ]
        for i, snapshot in enumerate(steps):
            with self.subTest(step=i):
                status = self.settle(snapshot)
                self.assertEqual(list(range(i + 1)), status["done"], status["feedback"])
                self.assertEqual(list(range(i + 1)), status["auto"])
        status = self.settle(steps[-1], 5)
        self.assertEqual(7, status["index"])              # the last check is the learner's own
        self.assertEqual("running", status["state"])
        self.assertEqual(list(range(7)), status["done"])

    def go_to(self, step_id):
        ids = [s["id"] for s in json.loads(SAMPLE)["steps"]]
        self.s.apply("select", ids.index(step_id))

    def test_three_legs_do_not_advance_and_say_where(self):
        self.go_to("duplicate")
        status = self.settle(table_scene(*table_legs(CORNERS[:3]), top=TABLETOP), 5)
        self.assertNotIn(6, status["done"])
        feedback = status["feedback"]
        self.assertEqual("fail", feedback["result"])
        self.assertEqual("脚は天板の四隅に1本ずつ、合わせて4本必要です", feedback["messages"][0])
        self.assertTrue(any("3個" in m for m in feedback["messages"]))
        self.assertTrue(any("(0.85, -0.85, 0.5)" in m for m in feedback["messages"]))

    def test_mistakes_are_explained(self):
        cases = [
            ("flatten", table_scene(top={"dimensions": (2, 2, 0.1), "scale": (1, 0.05, 1)}), "スケール"),
            ("raise", table_scene(top={"dimensions": (2, 2, 0.1), "scale": (1, 1, 0.05),
                                       "location": (0, 0, 1.5)}), "位置 Z が 1.5（目標: 1.05"),
            ("apply", table_scene(top={**TABLETOP, "scale": (1, 1, 0.05)}), "スケール Z が 0.05"),
            ("duplicate", table_scene(*table_legs(CORNERS[:3]),
                                      obj("Leg3", location=CORNERS[3], dimensions=(0.1, 0.1, 2)),
                                      top=TABLETOP), "いちばん近い「Leg3」: 寸法 Z が 2"),
            ("select", table_scene(selected="Camera"), "選択中の「Camera」"),
        ]
        for step_id, snapshot, expected in cases:
            with self.subTest(step=step_id):
                self.go_to(step_id)
                status = self.settle(snapshot, 1)
                messages = " / ".join(status["feedback"]["messages"])
                self.assertEqual("fail", status["feedback"]["result"])
                self.assertIn(expected, messages)
                self.assertEqual([], status["done"])

    def test_edit_mode_and_unfinished_operations_do_not_advance(self):
        self.go_to("add")
        editing = obj("Cube.001", mesh=None)
        status = self.settle(table_scene(editing, top=TABLETOP, mode="EDIT_MESH", selected="Cube.001"), 3)
        self.assertEqual("fail", status["feedback"]["result"])        # told to leave Edit Mode
        self.assertIn("Tabキーでオブジェクトモードに戻ってください", status["feedback"]["messages"])
        self.assertEqual([], status["done"])
        new_cube = obj("Cube.001", mesh={"vertices": 8, "faces": 6})
        dragging = dict(table_scene(new_cube, top=TABLETOP, selected="Cube.001"), busy=True)
        status = self.settle(dragging, 3)
        self.assertEqual("unknown", status["feedback"]["result"])     # mid-operation: cannot judge
        self.assertEqual([], status["done"])
        # A linked duplicate edited elsewhere: the mesh cannot be read, so not judged as done.
        unread = obj("Cube.001", mesh=None)
        status = self.settle(table_scene(unread, top=TABLETOP, selected="Cube.001"), 3)
        self.assertEqual("unknown", status["feedback"]["result"])
        self.assertEqual([], status["done"])

    def test_wrong_target_does_not_pass(self):
        # The default cube itself moved to the leg spot: no tabletop any more.
        self.go_to("leg")
        cube_as_leg = {"dimensions": (0.1, 0.1, 1), "location": tuple(CORNERS[0])}
        status = self.settle(table_scene(top=cube_as_leg), 3)
        self.assertEqual("fail", status["feedback"]["result"])
        self.assertIn("天板", status["feedback"]["messages"][0])
        self.assertEqual([], status["done"])

    def test_manual_completion_still_works_and_is_marked_manual(self):
        self.s.apply("complete-step")
        status = self.s.status()
        self.assertEqual(([0], []), (status["done"], status["auto"]))


class MissExplanation(unittest.TestCase):
    """M2-06: explanations name the closest object and what differs."""

    def test_closest_object_prefers_the_right_type_and_fewest_differences(self):
        match = {"type": "MESH", "dimensions": [0.1, 0.1, 1], "location": [0, 0, 0.5]}
        objects = [obj("Camera", type="CAMERA", dimensions=(0, 0, 0)),
                   obj("Far", dimensions=(2, 2, 2), location=(5, 5, 5)),
                   obj("Close", dimensions=(0.1, 0.1, 1), location=(0, 0, 0.7))]
        self.assertEqual(["いちばん近い「Close」: 位置 Z が 0.7（目標: 0.5 ±0.01）"],
                         checks.explain_miss(objects, match, True))

    def test_too_many_lists_the_matches(self):
        check = {"check": "objects", "match": {"type": "MESH"}, "count": 1}
        result = judge(check, snapshot=scene(obj("A"), obj("B")))
        self.assertIn("条件に合っているもの: A、B", result["messages"])

    def test_nothing_to_compare(self):
        self.assertEqual([], checks.explain_miss([], {"type": "MESH"}, True))


class CodexM206Review(unittest.TestCase):
    """Codex review of M2-06 (fd74df0): the table lesson's own conditions."""

    def setUp(self):
        self.steps = {s["id"]: s["validation"] for s in json.loads(SAMPLE)["steps"]}

    def judge_step(self, step_id, snapshot):
        return checks.evaluate(self.steps[step_id], snapshot)

    def test_a_leg_on_its_side_or_a_tilted_top_fails(self):
        fallen = table_legs(CORNERS)
        fallen[2]["rotation"] = [90, 0, 0]
        self.assertEqual("fail", self.judge_step("duplicate", table_scene(*fallen, top=TABLETOP))["result"])
        tilted = {**TABLETOP, "rotation": (5, 0, 0)}
        self.assertEqual("fail", self.judge_step("duplicate", table_scene(*table_legs(CORNERS), top=tilted))["result"])
        self.assertEqual("pass", self.judge_step("duplicate", table_scene(*table_legs(CORNERS), top=TABLETOP))["result"])

    def test_selecting_another_cube_fails(self):
        moved = obj("Cube.001", location=(3, 0, 0), mesh={"vertices": 8, "faces": 6})
        result = self.judge_step("select", table_scene(moved, selected="Cube.001"))
        self.assertEqual("fail", result["result"])
        beveled = table_scene(top={"mesh": {"vertices": 24, "faces": 26}})
        self.assertEqual("fail", self.judge_step("select", beveled)["result"])

    def test_edit_mode_never_passes_a_leg_step(self):
        editing = table_legs(CORNERS)
        editing[0]["mesh"] = None
        snapshot = table_scene(*editing, top=TABLETOP, mode="EDIT_MESH")
        self.assertEqual("fail", self.judge_step("duplicate", snapshot)["result"])
        self.assertEqual("unknown", self.judge_step("duplicate", dict(snapshot, mode="OBJECT"))["result"])

    def test_a_finished_tabletop_is_not_offered_as_the_missing_cube(self):
        result = self.judge_step("add", table_scene(top=TABLETOP))
        self.assertEqual("fail", result["result"])
        # Nothing suggests reshaping the finished tabletop "Cube" towards the cube's values.
        self.assertFalse(any("目標" in m for m in result["messages"]), result["messages"])
        self.assertIn("選択中の「Cube」は別の部品です", result["messages"])

    def test_too_many_cubes_does_not_ask_for_another(self):
        extra = [obj(f"Cube.00{i}", mesh={"vertices": 8, "faces": 6}) for i in (1, 2)]
        result = self.judge_step("add", table_scene(*extra, top=TABLETOP))
        text = " / ".join(result["messages"])
        self.assertNotIn("追加してください", text)
        self.assertNotIn("Shift+A", text)
        self.assertIn("ちょうど1個", text)
        self.assertIn("条件に合っているもの: Cube.001、Cube.002", text)


VIDEO_ID = "M3testVideo"


def video_lesson(**segments):
    data = json.loads(SAMPLE)
    data["source"] = {"type": "youtube", "video_id": VIDEO_ID}
    for i, segment in segments.items():
        data["steps"][int(i[1:])]["timestamp"] = segment
    return json.dumps(data, ensure_ascii=False)


class VideoReferences(unittest.TestCase):
    """M3-01: YouTube URLs, video IDs and second ranges."""

    def test_urls_that_name_a_video(self):
        for url in ("https://www.youtube.com/watch?v=M3testVideo",
                    "https://youtube.com/watch?v=M3testVideo&t=42s&list=PL1",
                    "http://m.youtube.com/watch?v=M3testVideo",
                    "https://youtu.be/M3testVideo?t=10",
                    "https://www.youtube.com/embed/M3testVideo",
                    "https://www.youtube-nocookie.com/embed/M3testVideo?start=3",
                    "https://www.youtube.com/shorts/M3testVideo/",
                    "https://www.youtube.com/live/M3testVideo",
                    "  https://youtu.be/M3testVideo  "):
            with self.subTest(url=url):
                self.assertEqual(VIDEO_ID, video.video_id_from_url(url))

    def test_urls_that_do_not(self):
        for url in ("https://www.youtube.com/watch?v=short", "https://www.youtube.com/watch",
                    "https://www.youtube.com/watch?v=M3testVideo&v=Otherrrrrrr",
                    "https://evil.example/watch?v=M3testVideo",
                    "https://www.youtube.com.evil.example/watch?v=M3testVideo",
                    "https://user@www.youtube.com/watch?v=M3testVideo",
                    "https://www.youtube.com:8443/watch?v=M3testVideo",
                    "javascript:alert(1)//youtu.be/M3testVideo",
                    "ftp://youtu.be/M3testVideo", "https://youtu.be/M3testVideo/extra",
                    "https://www.youtube.com/channel/UCxxxxxxxxxx", "M3testVideo", "",
                    "https://youtu.be/M3test Video", None, 42, "https://youtu.be/" + "a" * 3000):
            with self.subTest(url=url if not isinstance(url, str) else url[:60]), self.assertRaises(ValueError):
                video.video_id_from_url(url)

    def test_segments_and_clock(self):
        self.assertTrue(video.is_segment({"start": 0, "end": 0.5}))
        for bad in ({"start": 1, "end": 1}, {"start": -1, "end": 2}, {"start": 0, "end": float("inf")},
                    {"start": True, "end": 2}, {"start": 0, "end": 86400.5}, {"start": 0}):
            self.assertFalse(video.is_segment(bad), bad)
        self.assertEqual(["0:00", "0:12", "1:02", "1:02:05"],
                         [video.clock(v) for v in (0, 12.9, 62, 3725)])

    def test_status_names_the_video_and_the_segment_of_the_step(self):
        s = Session()
        s.apply("load", video_lesson(s0={"start": 12, "end": 34.5}))
        s.apply("start")
        status = s.status()
        self.assertEqual((VIDEO_ID, [12, 34.5]), (status["video_id"], status["segment"]))
        s.apply("select", 1)                      # a step without a segment
        self.assertEqual((VIDEO_ID, None), (s.status()["video_id"], s.status()["segment"]))
        plain = Session()
        plain.apply("load", SAMPLE)
        plain.apply("start")
        self.assertEqual((None, None), (plain.status()["video_id"], plain.status()["segment"]))

    def test_a_segment_without_a_video_is_not_offered(self):
        data = json.loads(SAMPLE)
        data["steps"][0]["timestamp"] = {"start": 1, "end": 2}
        s = Session()
        s.apply("load", json.dumps(data))
        s.apply("start")
        self.assertIsNone(s.status()["segment"])


class CodexM206FinalReview(unittest.TestCase):
    """Codex second re-review of M2-05/06 (5ce49b1)."""

    def setUp(self):
        self.steps = {s["id"]: s["validation"] for s in json.loads(SAMPLE)["steps"]}

    def test_a_tabletop_without_faces_fails(self):
        hollow = {**TABLETOP, "mesh": {"vertices": 8, "faces": 0}}
        snapshot = table_scene(*table_legs(CORNERS), top=hollow)
        self.assertEqual("fail", checks.evaluate(self.steps["duplicate"], snapshot)["result"])
        for step in ("flatten", "raise"):
            flat = {"dimensions": (2, 2, 0.1), "scale": (1, 1, 0.05), "mesh": {"vertices": 8, "faces": 0},
                    "location": (0, 0, 1.05) if step == "raise" else (0, 0, 0)}
            self.assertEqual("fail", checks.evaluate(self.steps[step], table_scene(top=flat))["result"])

    def test_the_part_used_next_must_be_selected(self):
        leg_scene = table_scene(*table_legs(CORNERS[:1]), top=TABLETOP, selected="Cube")
        result = checks.evaluate(self.steps["leg"], leg_scene)
        self.assertEqual("fail", result["result"])
        self.assertIn("作った脚だけを選択した状態にしてください（次の手順で複製します）", result["messages"])
        new_cube = obj("Cube.001", mesh={"vertices": 8, "faces": 6})
        add_scene = table_scene(new_cube, top=TABLETOP, selected="Cube")
        self.assertEqual("fail", checks.evaluate(self.steps["add"], add_scene)["result"])


class PanelVideo(unittest.TestCase):
    """M3: the panel names the segment; playback is in the browser."""

    def test_lines(self):
        self.assertEqual(["動画 0:12〜0:35（ブラウザのレッスン画面で再生できます）"],
                         navigator.video_lines({"segment": [12.4, 34.2]}))
        self.assertEqual([], navigator.video_lines({"segment": None}))

    def test_panel_shows_the_segment(self):
        s = Session()
        s.apply("load", video_lesson(s0={"start": 3, "end": 9}))
        s.apply("start")
        layout = FakeLayout()
        with patch.object(navigator, "session", s):
            navigator.draw_lesson(layout, 400)
        self.assertIn("動画 0:03〜0:09（ブラウザのレッスン画面で再生できます）", layout.sink["labels"])


class VisitCounter(unittest.TestCase):
    """Codex M3 review: views restart per-step media when the learner arrives afresh."""

    def test_visit_changes_on_arrival_only(self):
        s = Session()
        s.apply("load", video_lesson(s0={"start": 1, "end": 2}))
        s.apply("start")
        first = s.status()["visit"]
        s.apply("hint")
        self.assertEqual(first, s.status()["visit"])           # a hint is not a new visit
        s.apply("select", 1)
        s.apply("select", 0)
        self.assertEqual(first + 2, s.status()["visit"])        # A -> B -> A
        s.apply("pause")
        s.apply("resume")
        self.assertEqual(first + 4, s.status()["visit"])
        s.apply("select", 0)                                    # no change
        self.assertEqual(first + 4, s.status()["visit"])
