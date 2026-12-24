# SPDX-License-Identifier: GPL-3.0-or-later
"""Lesson errors with an HTTP status and a machine-readable code.

All of them subclass ValueError so callers that only catch ValueError
(the Blender operator, older tests) keep working.
"""


class LessonError(ValueError):
    status = 400
    code = "invalid_request"


class InvalidLesson(LessonError):
    code = "invalid_lesson"


class InvalidTransition(LessonError):
    status = 409
    code = "invalid_transition"


class StaleRevision(LessonError):
    status = 412
    code = "stale_revision"


class Forbidden(LessonError):
    status = 403
    code = "forbidden_origin"


class NotFound(LessonError):
    status = 404
    code = "unknown_action"


class PayloadTooLarge(LessonError):
    status = 413
    code = "payload_too_large"


class UnsupportedMediaType(LessonError):
    status = 415
    code = "unsupported_media_type"


class PreconditionRequired(LessonError):
    status = 428
    code = "precondition_required"


class RequestTimeout(LessonError):
    status = 408
    code = "request_timeout"
