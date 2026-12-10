"""Approval in a desktop notification (notify-send --action), raced against
the terminal."""

import asyncio
import io
import os
import time

import pytest

from ai_agent import cli
from ai_agent.notify import Notifier

PARAMS = {
    "toolCall": {"toolCallId": "t1", "title": "actions: restart service",
                 "rawInput": {"unit": "bluetooth.service", "reason": "<b>x</b>"}},
    "options": [{"optionId": "yes", "kind": "allow_once"},
                {"optionId": "always", "kind": "allow_always"},
                {"optionId": "no", "kind": "reject_once"}],
}


def fake_notify_send(tmp_path, answer: str = "", delay: float = 0.0):
    """A notify-send that records its arguments, waits, prints `answer`, and
    records SIGINT (which the real one answers by closing the notification)."""
    log = tmp_path / "notify.log"
    exe = tmp_path / "notify-send"
    exe.write_text(f"""#!/bin/sh
printf '%s\\n' "$@" > {log}
trap 'echo SIGINT >> {log}; exit 130' INT
i=0
while [ $i -lt {int(delay * 10)} ]; do sleep 0.1; i=$((i+1)); done
[ -n "{answer}" ] && echo "{answer}"
exit 0
""")
    exe.chmod(0o755)
    return Notifier(str(exe)), log


def test_from_env(tmp_path, monkeypatch):
    notifier, _ = fake_notify_send(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
    assert Notifier.from_env().exe == notifier.exe
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS")
    assert Notifier.from_env() is None          # no session bus
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
    monkeypatch.setenv("AI_NOTIFY", "0")
    assert Notifier.from_env() is None
    monkeypatch.delenv("AI_NOTIFY")
    monkeypatch.delenv("WAYLAND_DISPLAY")
    monkeypatch.delenv("DISPLAY", raising=False)
    assert Notifier.from_env() is None          # no graphical session


def test_argv_escapes_markup_and_offers_always_only_when_possible():
    argv = Notifier("/usr/bin/notify-send").argv("actions: restart service", "<b>&</b>", True)
    assert "--action=always=Always allow" in argv and "--wait" in argv
    assert argv[-1] == "&lt;b&gt;&amp;&lt;/b&gt;"
    assert not any("always" in a for a in Notifier("x").argv("t", "", False))


@pytest.mark.anyio
@pytest.mark.parametrize("printed, expected", [("always", "always"), ("deny", "deny"),
                                               ("", None), ("bogus", None)])
async def test_ask(tmp_path, printed, expected):
    notifier, _ = fake_notify_send(tmp_path, printed)
    assert await notifier.ask("t", "d", True) == expected


def blocking_input():
    """A terminal nobody types into (until the test writes to it)."""
    r, w = os.pipe()
    return os.fdopen(r), os.fdopen(w, "w")


@pytest.mark.anyio
async def test_notification_answers_first(tmp_path):
    notifier, log = fake_notify_send(tmp_path, "allow", delay=0.2)
    inp, typing = blocking_input()
    term = cli.Terminal(out=io.StringIO(), inp=inp, interactive=True, notifier=notifier)
    assert await term.on_permission(PARAMS) == "yes"
    out = term.out.getvalue()
    assert "Allow? [y] once, [a] always, [N] no:" in out
    assert "(answered in the notification: allow)" in out
    assert "&lt;b&gt;" in log.read_text()      # arguments shown, markup escaped
    # The terminal read that lost the race is not lost: it is the next line.
    typing.write("next question\n")
    typing.flush()
    assert await term.read_line() == "next question\n"
    typing.close()


@pytest.mark.anyio
async def test_terminal_answers_first_and_closes_the_notification(tmp_path):
    notifier, log = fake_notify_send(tmp_path, "deny", delay=5)
    inp, typing = blocking_input()
    term = cli.Terminal(out=io.StringIO(), inp=inp, interactive=True, notifier=notifier)
    t0 = time.monotonic()
    task = asyncio.ensure_future(term.on_permission(PARAMS))
    await asyncio.sleep(0.5)               # the notification is showing
    typing.write("y\n")
    typing.flush()
    assert await task == "yes"
    await asyncio.sleep(0.3)
    typing.close()
    assert "SIGINT" in log.read_text()
    assert time.monotonic() - t0 < 3
    assert "answered in the notification" not in term.out.getvalue()


@pytest.mark.anyio
async def test_always_from_the_notification(tmp_path):
    notifier, _ = fake_notify_send(tmp_path, "always")
    inp, typing = blocking_input()
    term = cli.Terminal(out=io.StringIO(), inp=inp, interactive=True, notifier=notifier)
    assert await term.on_permission(PARAMS) == "always"
    assert "sudo ai-approvals ask actions__restart_service" in term.out.getvalue()
    typing.close()


@pytest.mark.anyio
async def test_closed_notification_leaves_the_terminal_to_answer(tmp_path):
    notifier, _ = fake_notify_send(tmp_path, "")        # closed without an answer
    inp, typing = blocking_input()
    term = cli.Terminal(out=io.StringIO(), inp=inp, interactive=True, notifier=notifier)
    task = asyncio.ensure_future(term.on_permission(PARAMS))
    await asyncio.sleep(0.5)
    assert not task.done()
    typing.write("a\n")
    typing.flush()
    assert await task == "always"
    typing.close()


@pytest.mark.anyio
@pytest.mark.parametrize("printed, expected, says", [
    ("allow", "yes", "answer in the notification"),
    ("", "no", "closed without an answer")])
async def test_without_terminal_the_notification_decides(tmp_path, printed, expected, says):
    notifier, _ = fake_notify_send(tmp_path, printed)
    term = cli.Terminal(out=io.StringIO(), inp=io.StringIO(""), interactive=False,
                        notifier=notifier)
    assert await term.on_permission(PARAMS) == expected
    assert says in term.out.getvalue()
