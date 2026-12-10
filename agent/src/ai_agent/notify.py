"""Ask for a tool approval in a desktop notification, with buttons.

Uses `notify-send` from libnotify (BLFS) with --action, which waits for the
answer and prints the chosen action's name. The notification server shows
the buttons (COSMIC's cosmic-notifications, or any other that supports
actions). Turned off with AI_NOTIFY=0, and when there is no graphical
session.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
from html import escape

ANSWERS = ("allow", "always", "deny")


class Notifier:
    def __init__(self, exe: str):
        self.exe = exe

    @classmethod
    def from_env(cls) -> "Notifier | None":
        if os.environ.get("AI_NOTIFY", "1") == "0":
            return None
        if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
            return None
        # Without a session bus notify-send can hang instead of failing.
        if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            return None
        exe = shutil.which("notify-send")
        return cls(exe) if exe else None

    def argv(self, title: str, details: str, offer_always: bool) -> list[str]:
        actions = ["--action=allow=Allow once"]
        if offer_always:
            actions.append("--action=always=Always allow")
        actions.append("--action=deny=Deny")
        # The body may be read as markup by the notification server.
        return [self.exe, "--app-name=AI agent", "--icon=dialog-question",
                "--urgency=critical", "--wait", *actions,
                f"The agent wants to run: {title}", escape(details, quote=False)]

    async def ask(self, title: str, details: str, offer_always: bool) -> str | None:
        """'allow', 'always' or 'deny'; None when the notification was closed
        without an answer or could not be shown. Cancelling closes it."""
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.argv(title, details, offer_always),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                stdin=asyncio.subprocess.DEVNULL)
        except OSError:
            return None
        try:
            out, _ = await proc.communicate()
        except asyncio.CancelledError:
            # notify-send closes its notification on SIGINT.
            if proc.returncode is None:
                proc.send_signal(signal.SIGINT)
                try:
                    await asyncio.wait_for(proc.wait(), 2)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    proc.kill()
            raise
        words = out.decode("utf-8", "replace").split()
        return words[-1] if words and words[-1] in ANSWERS else None
