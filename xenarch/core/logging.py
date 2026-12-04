"""Structured logging with secret redaction."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime

_PATTERNS = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-~+/=]{8,}"),
    re.compile(r"(?i)((?:api[_-]?key|token|secret|password|authorization)\"?\s*[:=]\s*\"?)[^\s\",}]{4,}"),
    re.compile(r"\b(sk-|hf_|ghp_|gho_|xna_|xnm_)[A-Za-z0-9_\-]{8,}"),
]


def redact(text: str) -> str:
    out = text
    out = _PATTERNS[0].sub(r"\1<redacted>", out)
    out = _PATTERNS[1].sub(r"\1<redacted>", out)
    out = _PATTERNS[2].sub(r"\1<redacted>", out)
    return out


class JsonRedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonRedactingFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # httpx logs full URLs at INFO; keep it at WARNING.
    logging.getLogger("httpx").setLevel(logging.WARNING)
