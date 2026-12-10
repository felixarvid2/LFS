"""Shared by the MCP servers: audit logging and the read-only tool marker."""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sys

from mcp.types import ToolAnnotations

# Tools that only read. goose runs them without asking in smart_approve mode.
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                            idempotentHint=True, openWorldHint=False)


def audit(log: logging.Logger, tool: str, **args) -> None:
    """Record a tool call with its arguments (journal and stderr)."""
    shown = {k: v for k, v in args.items() if v not in (None, False)}
    log.info("tool=%s args=%s", tool, json.dumps(shown, default=str))


def setup_logging(prefix: str, syslog_socket: str = "/dev/log") -> None:
    """Send the audit lines to stderr and, when available, to the journal.

    goose (verified with 1.62.0) reads an MCP server's stderr into memory and
    only shows it if the server dies, so stderr alone never reaches the
    journal. Lines written to the syslog socket do: journald files them under
    the unit the process runs in (`journalctl -u ai-goose`).
    """
    fmt = logging.Formatter(f"{prefix}: %(message)s")
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if os.path.exists(syslog_socket):  # absent in containers: stderr only
        try:
            handlers.append(logging.handlers.SysLogHandler(address=syslog_socket))
        except OSError:
            pass
    for handler in handlers:
        handler.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True)
