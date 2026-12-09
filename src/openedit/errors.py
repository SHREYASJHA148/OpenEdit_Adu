from enum import IntEnum
from typing import Any


class Exit(IntEnum):
    SUCCESS = 0
    USAGE = 2
    VALIDATION = 3
    ENVIRONMENT = 4
    PROCESS = 5
    STATE = 6
    QA = 7
    SOURCE = 8
    INTERRUPTED = 130


class OpenEditError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status: Exit,
        *,
        hint: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.hint = hint
        self.details = details or {}
