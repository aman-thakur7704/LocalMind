"""Structured logging configuration with automatic credential redaction."""

import logging

from app.core.security import redact_sensitive_text


class SensitiveDataFilter(logging.Filter):
    """Filter that scrubs API keys and auth headers from all log records."""

    def __init__(self, extra_secrets: tuple[str, ...] = ()) -> None:
        super().__init__()
        self._extra_secrets = extra_secrets

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_sensitive_text(record.msg, self._extra_secrets)

        # Preserve tuple/dict shapes required by specialized formatters such as
        # uvicorn.access.AccessFormatter while redacting string values in-place.
        if isinstance(record.args, tuple):
            record.args = tuple(
                redact_sensitive_text(arg, self._extra_secrets)
                if isinstance(arg, str)
                else arg
                for arg in record.args
            )
        elif isinstance(record.args, dict):
            record.args = {
                key: (
                    redact_sensitive_text(val, self._extra_secrets)
                    if isinstance(val, str)
                    else val
                )
                for key, val in record.args.items()
            }
        return True


def configure_logging(log_level: str = "INFO", extra_secrets: tuple[str, ...] = ()) -> None:
    """Configure root, LocalMind, and Uvicorn loggers with secret redaction."""
    level = getattr(logging, log_level.upper(), logging.INFO)
    redactor = SensitiveDataFilter(extra_secrets=extra_secrets)

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    if not root_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        handler.addFilter(redactor)
        root_logger.addHandler(handler)
    else:
        for handler in root_logger.handlers:
            if not any(isinstance(f, SensitiveDataFilter) for f in handler.filters):
                handler.addFilter(redactor)

    for logger_name in ("localmind", "uvicorn", "uvicorn.error", "uvicorn.access"):
        target = logging.getLogger(logger_name)
        target.setLevel(level)
        if not any(isinstance(f, SensitiveDataFilter) for f in target.filters):
            target.addFilter(redactor)
