"""What a health check found: how things stand, in plain words, and the next step."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any


class Status(StrEnum):
    OK = "ok"  # fine
    WARN = "warn"  # works, but needs a look
    FAIL = "fail"  # something is wrong
    SKIPPED = "skipped"  # not in use here, and that's fine


@dataclass(frozen=True)
class Finding:
    """What a check found.

    ``message`` says what the check sees now, ``fix`` the single next step (empty when there is nothing to do),
    ``link`` / ``link_text`` where that step is done.
    """

    status: Status
    message: str
    fix: str = ""
    link: str = ""
    link_text: str = ""

    @property
    def is_problem(self) -> bool:
        return self.status in {Status.FAIL, Status.WARN}

    def where(self, link: str, link_text: Any) -> Finding:
        """The same finding, with the page where it is fixed."""
        return replace(self, link=str(link), link_text=str(link_text))

    @classmethod
    def ok(cls, message: Any, fix: Any = "", **more: Any) -> Finding:
        return cls._make(Status.OK, message, fix, more)

    @classmethod
    def warn(cls, message: Any, fix: Any = "", **more: Any) -> Finding:
        return cls._make(Status.WARN, message, fix, more)

    @classmethod
    def fail(cls, message: Any, fix: Any = "", **more: Any) -> Finding:
        return cls._make(Status.FAIL, message, fix, more)

    @classmethod
    def skipped(cls, message: Any, fix: Any = "", **more: Any) -> Finding:
        return cls._make(Status.SKIPPED, message, fix, more)

    @classmethod
    def _make(cls, status: Status, message: Any, fix: Any, more: dict[str, Any]) -> Finding:
        # Lazy translations become text here, in the language active while the check runs.
        return cls(status, str(message), str(fix or ""), **{key: str(value) for key, value in more.items()})
