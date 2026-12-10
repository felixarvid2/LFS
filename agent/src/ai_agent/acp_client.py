"""A small ACP (Agent Client Protocol) client for `goose serve`.

goose serve speaks ACP as JSON-RPC 2.0 over a WebSocket at
ws://<host>:<port>/acp and requires the shared secret in the X-Secret-Key
header. Message names follow the ACP v1 schema (agent-client-protocol-schema),
the same crate goose uses:

  client -> agent  initialize, session/new, session/prompt (requests),
                   session/cancel (notification)
  agent -> client  session/update (notification),
                   session/request_permission (request)
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from websockets.asyncio.client import connect

PROTOCOL_VERSION = 1
CLIENT_INFO = {"name": "ai-native-lfs", "version": "0.1.0"}
# Where install-agent.sh puts the ACP secret for members of group ai-users.
CLIENT_SECRET_PATH = Path("/etc/ai/client/goose-secret")
# goose's working directory for sessions: the agent's own home.
AGENT_CWD = "/var/lib/ai"

UpdateHandler = Callable[[dict[str, Any]], None]
# Gets the session/request_permission params, returns an optionId, or None to
# cancel (which goose treats as a refusal).
PermissionHandler = Callable[[dict[str, Any]], Awaitable[str | None]]


class AcpError(Exception):
    pass


class SecretError(AcpError):
    pass


def read_client_secret(path: Path = CLIENT_SECRET_PATH) -> str:
    """The ACP secret: $AI_ACP_SECRET, or the file readable by ai-users."""
    env = os.environ.get("AI_ACP_SECRET")
    if env:
        return env.strip()
    try:
        return path.read_text().strip()
    except PermissionError:
        raise SecretError(
            f"cannot read {path}: you are not in the group 'ai-users'.\n"
            f"  sudo usermod -aG ai-users $USER   (then log out and in again)") from None
    except FileNotFoundError:
        raise SecretError(
            f"{path} is missing: run system/install-agent.sh as root") from None


def option_id(options: list[dict[str, Any]], kind: str) -> str | None:
    """The optionId of the first permission option of the given kind."""
    return next((o["optionId"] for o in options if o.get("kind") == kind), None)


class AcpClient:
    def __init__(self, ws, on_update: UpdateHandler, on_permission: PermissionHandler):
        self._ws = ws
        self._on_update = on_update
        self._on_permission = on_permission
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self._tasks: set[asyncio.Task] = set()
        self._reader = asyncio.create_task(self._read_loop())

    @classmethod
    async def connect(cls, url: str, secret: str, on_update: UpdateHandler,
                      on_permission: PermissionHandler) -> "AcpClient":
        try:
            ws = await connect(url, additional_headers={"X-Secret-Key": secret},
                               max_size=None, open_timeout=10)
        except OSError as exc:
            raise AcpError(f"cannot reach goose at {url} ({exc}).\n"
                           f"  Is the agent running? systemctl status ai-goose") from None
        except Exception as exc:  # handshake rejected, e.g. wrong secret
            raise AcpError(f"goose refused the connection: {exc}") from None
        return cls(ws, on_update, on_permission)

    async def close(self) -> None:
        await self._ws.close()
        self._reader.cancel()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()

    # -- JSON-RPC ---------------------------------------------------------

    async def _send(self, msg: dict[str, Any]) -> None:
        await self._ws.send(json.dumps({"jsonrpc": "2.0", **msg}))

    async def request(self, method: str, params: dict[str, Any]) -> Any:
        rid = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        await self._send({"id": rid, "method": method, "params": params})
        try:
            return await fut
        finally:
            self._pending.pop(rid, None)

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        await self._send({"method": method, "params": params})

    async def _read_loop(self) -> None:
        try:
            async for raw in self._ws:
                self._dispatch(json.loads(raw))
            err = AcpError("goose closed the connection")
        except Exception as exc:  # connection lost
            err = AcpError(f"connection to goose lost: {exc}")
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(err)

    def _dispatch(self, msg: dict[str, Any]) -> None:
        if "method" not in msg:  # response to one of our requests
            fut = self._pending.get(msg.get("id"))
            if fut is None or fut.done():
                return
            if "error" in msg:
                e = msg["error"]
                detail = f": {e['data']}" if e.get("data") else ""
                fut.set_exception(AcpError(f"{e.get('message')}{detail} (code {e.get('code')})"))
            else:
                fut.set_result(msg.get("result"))
        elif "id" in msg:  # request from goose
            task = asyncio.create_task(self._answer(msg))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        elif msg["method"] == "session/update":
            self._on_update(msg.get("params", {}).get("update", {}))

    async def _answer(self, msg: dict[str, Any]) -> None:
        if msg["method"] == "session/request_permission":
            choice = await self._on_permission(msg.get("params", {}))
            outcome = ({"outcome": "selected", "optionId": choice} if choice
                       else {"outcome": "cancelled"})
            await self._send({"id": msg["id"], "result": {"outcome": outcome}})
        else:  # fs/*, terminal/*: we announce no such capabilities
            await self._send({"id": msg["id"], "error": {
                "code": -32601, "message": f"method not supported: {msg['method']}"}})

    # -- ACP --------------------------------------------------------------

    async def initialize(self) -> dict[str, Any]:
        return await self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            # No file system or terminal access for the agent through us.
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False},
            "clientInfo": CLIENT_INFO,
        })

    async def new_session(self, cwd: str = AGENT_CWD) -> str:
        # An empty mcpServers list keeps the extensions from goose's config.yaml.
        result = await self.request("session/new", {"cwd": cwd, "mcpServers": []})
        return result["sessionId"]

    async def prompt(self, session_id: str, text: str) -> str:
        result = await self.request("session/prompt", {
            "sessionId": session_id, "prompt": [{"type": "text", "text": text}]})
        return result.get("stopReason", "")

    async def cancel(self, session_id: str) -> None:
        await self.notify("session/cancel", {"sessionId": session_id})
