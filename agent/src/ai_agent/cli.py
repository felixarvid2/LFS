"""`ai`: talk to the system agent (goose serve) from a terminal.

    ai varför startar inte bluetooth?     one question, then exit
    ai                                     conversation until Ctrl-D
    ai -i varför är det långsamt?          question, then keep talking

The answer is streamed as it arrives. When goose wants to run a tool that
needs approval, ai shows the tool and its arguments and asks, in the
terminal and in a desktop notification with buttons (AI_NOTIFY=0 turns that
off); the first answer counts. With neither a terminal nor a notification
to ask in, the request is refused. Ctrl-C stops the current answer.

Needs membership in the group ai-users (for the ACP secret), see docs/agent.md.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import sys
import threading
from typing import Any, TextIO

from . import local
from .acp_client import AcpClient, AcpError, option_id, read_client_secret
from .config import AgentConfig, ConfigError, load_config
from .notify import Notifier

MAX_ARGS_SHOWN = 600


def _short(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return text if len(text) <= MAX_ARGS_SHOWN else text[:MAX_ARGS_SHOWN] + " …"


class Terminal:
    """Renders session updates and asks permission questions."""

    def __init__(self, out: TextIO = sys.stdout, inp: TextIO = sys.stdin,
                 interactive: bool | None = None, notifier: Notifier | None = None):
        self.out = out
        self.inp = inp
        self.interactive = inp.isatty() if interactive is None else interactive
        self.notifier = notifier
        self._tools: dict[str, str] = {}
        self._at_line_start = True
        self._pending: asyncio.Future | None = None   # a line being read

    def _line_future(self) -> asyncio.Future:
        """The line being read from the terminal. A read cannot be taken back,
        so one left over (the notification answered first) is reused."""
        if self._pending is None:
            self._pending = start_readline(self.inp)
        return self._pending

    async def read_line(self) -> str | None:
        fut = self._line_future()
        try:
            return await fut
        finally:
            if fut.done():
                self._pending = None

    def _write(self, text: str) -> None:
        if text:
            self.out.write(text)
            self.out.flush()
            self._at_line_start = text.endswith("\n")

    def _line(self, text: str) -> None:
        self._write(("" if self._at_line_start else "\n") + text + "\n")

    def end_answer(self) -> None:
        if not self._at_line_start:
            self._write("\n")

    def on_update(self, update: dict[str, Any]) -> None:
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            content = update.get("content", {})
            if content.get("type") == "text":
                self._write(content.get("text", ""))
        elif kind == "tool_call":
            title = update.get("title") or "tool"
            self._tools[update.get("toolCallId", "")] = title
            self._line(f"  ⚙ {title}")
        elif kind == "tool_call_update" and update.get("status") == "failed":
            title = self._tools.get(update.get("toolCallId", ""), "tool")
            self._line(f"  ✗ {title} failed")

    async def on_permission(self, params: dict[str, Any]) -> str | None:
        call = params.get("toolCall", {})
        options = params.get("options", [])
        title = call.get("title") or self._tools.get(call.get("toolCallId", ""), "tool")
        self._line(f"\nThe agent wants to run: {title}")
        if call.get("rawInput") not in (None, {}):
            self._line(f"  arguments: {_short(call['rawInput'])}")
        allow = option_id(options, "allow_once")
        always = option_id(options, "allow_always")
        reject = option_id(options, "reject_once")
        chosen = {"allow": allow, "always": always, "deny": reject}
        asking = None
        if self.notifier:
            details = _short(call["rawInput"]) if call.get("rawInput") not in (None, {}) else ""
            asking = asyncio.ensure_future(self.notifier.ask(title, details, always is not None))
        if not self.interactive:
            if asking is None:
                self._line("  refused: no terminal or notification to ask in")
                return reject
            self._line("  answer in the notification")
            key = await asking
            if key is None:
                self._line("  refused: the notification was closed without an answer")
                return reject
            return self._decided(key, title, chosen)
        self._write("  Allow? [y] once, [a] always, [N] no: " if always
                    else "  Allow once? [y/N] ")
        line = self._line_future()
        waiting = {line} | ({asking} if asking else set())
        while True:
            done, _ = await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
            if line in done:
                self._pending = None
                if asking:
                    asking.cancel()          # closes the notification
                answer = (line.result() or "").strip().lower()
                self._at_line_start = True
                key = ("always" if always and answer in ("a", "always", "alltid") else
                       "allow" if answer in ("y", "yes", "j", "ja") else "deny")
                return self._decided(key, title, chosen, echo=False)
            waiting.discard(asking)
            if asking.result() is not None:   # else closed: keep waiting for the terminal
                return self._decided(asking.result(), title, chosen)

    def _decided(self, key: str, title: str, chosen: dict, echo: bool = True) -> str | None:
        if echo:
            self._line(f"(answered in the notification: {key})")
        if key == "always" and chosen["always"]:
            self._line(f"  standing approval: {title} now runs without asking.\n"
                       f"  Undo: sudo ai-approvals ask {tool_name(title)}")
            return chosen["always"]
        return chosen["allow"] if key == "allow" else chosen["deny"]


def tool_name(title: str) -> str:
    """goose's tool name from the title it shows ('actions: restart service'
    -> 'actions__restart_service'). goose may add the main argument after
    ' · ' ('changes: edit config · /etc/x'); that part is not the name."""
    ext, sep, rest = title.split(" · ")[0].partition(": ")
    return f"{ext}__{rest.replace(' ', '_')}" if sep else title.replace(" ", "_")


async def readline(inp: TextIO) -> str:
    return await start_readline(inp)


def start_readline(inp: TextIO) -> asyncio.Future:
    """Read a line without blocking the event loop. A daemon thread, so that
    exiting never waits for a pending read (asyncio.to_thread would)."""
    loop = asyncio.get_running_loop()
    fut = loop.create_future()

    def worker():
        try:
            value, exc = inp.readline(), None
        except Exception as e:  # e.g. closed stdin
            value, exc = None, e
        try:
            loop.call_soon_threadsafe(_set, fut, value, exc)
        except RuntimeError:     # the loop is gone (ai is exiting): nobody waits
            pass

    threading.Thread(target=worker, daemon=True).start()
    return fut


def _set(fut: asyncio.Future, value, exc) -> None:
    if not fut.done():
        fut.set_exception(exc) if exc else fut.set_result(value)


class Session:
    """One goose session. Ctrl-C cancels the running answer, or quits while
    waiting for a question."""

    def __init__(self, client: AcpClient, session_id: str, term: Terminal,
                 cfg: AgentConfig | None = None):
        self.client, self.id, self.term = client, session_id, term
        self.cfg = cfg or AgentConfig()
        self.answering = False

    async def ask(self, text: str) -> str | None:
        """The stop reason; None when the model could not answer (said why)."""
        self.answering = True
        try:
            return await self.client.prompt(self.id, text)
        except AcpError as exc:
            self.term.end_answer()
            self.term._line(f"ai: no answer: {exc}")
            self.term._line(offline_hint(self.cfg))
            return None
        finally:
            self.answering = False
            self.term.end_answer()

    def on_sigint(self, main: asyncio.Task) -> None:
        if self.answering:
            self.term._line("  (cancelling)")
            asyncio.ensure_future(self.client.cancel(self.id))
        else:
            main.cancel()


def offline_hint(cfg: AgentConfig) -> str:
    if cfg.provider.type == "local" or local.active():
        return "   (the local model: sudo ai-local status, journalctl -u ai-llm)"
    return ("   (is the network or the provider down? The local model takes over "
            "with: sudo ai-local on)")


async def run(question: str | None, keep_talking: bool, url: str, secret: str,
              term: Terminal, cfg: AgentConfig | None = None) -> int:
    client = await AcpClient.connect(url, secret, term.on_update, term.on_permission)
    async with client:
        await client.initialize()
        session = Session(client, await client.new_session(), term, cfg)
        loop = asyncio.get_running_loop()
        try:
            loop.add_signal_handler(signal.SIGINT, session.on_sigint, asyncio.current_task())
        except (NotImplementedError, RuntimeError, ValueError):
            pass  # not the main thread (tests)
        try:
            if question:
                answered = await session.ask(question)
                if not keep_talking:
                    return 0 if answered is not None else 1
            while True:
                term._write("\nai> ")
                line = await term.read_line()
                term._at_line_start = True
                if not line:  # Ctrl-D
                    term._write("\n")
                    return 0
                if line.strip():
                    await session.ask(line)
        except asyncio.CancelledError:
            term._write("\n")
            return 130
        finally:
            try:
                loop.remove_signal_handler(signal.SIGINT)
            except (NotImplementedError, RuntimeError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ai", description="Ask the system AI agent.")
    parser.add_argument("-i", "--interactive", action="store_true",
                        help="keep the conversation going after the question")
    parser.add_argument("question", nargs="*", help="the question (none: conversation)")
    args = parser.parse_args(argv)
    try:
        cfg = load_config()
        secret = read_client_secret()
    except (ConfigError, AcpError) as exc:
        print(f"ai: {exc}", file=sys.stderr)
        return 1
    url = f"ws://{cfg.goose.host}:{cfg.goose.port}/acp"
    question = " ".join(args.question) or None
    term = Terminal(notifier=Notifier.from_env())
    try:
        return asyncio.run(run(question, args.interactive, url, secret, term, cfg))
    except AcpError as exc:
        print(f"ai: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:  # before the session was set up
        return 130


if __name__ == "__main__":
    sys.exit(main())
