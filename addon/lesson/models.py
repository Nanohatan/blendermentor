# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    instruction: str
    explanation: str = ""
    shortcut: tuple = ()
    hints: tuple = ()
    timestamp: Optional[dict] = None
    validation: Optional[dict] = None
    highlight: Optional[dict] = None


@dataclass(frozen=True)
class Lesson:
    schema_version: int
    id: str
    title: str
    steps: tuple
    objectives: tuple = ()
    difficulty: str = ""
    source: Optional[dict] = None
