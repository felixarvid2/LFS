"""The `ai` client and the launcher plugin, against a fake `goose serve`.

The fake speaks ACP v1 over a WebSocket like goose 1.62.0 does (see
tools/provning/resultat-agent.txt): it checks X-Secret-Key, answers
initialize/session/new, and on session/prompt streams text, announces a tool
call, asks session/request_permission and reports what the client chose.
"""

import asyncio
import io
import json

import pytest
from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.http11 import Response

from ai_agent import acp_client, cli, launcher_plugin

SECRET = "s3cret"


# Async tests run through anyio's pytest plugin (anyio comes with mcp).
@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeGoose:
    def __init__(self, ask_permission=True):
        self.ask_permission = ask_permission
        self.received = []
        self.cancelled = asyncio.Event()
        self.tasks = []

    def check_secret(self, conn, request):
        if request.headers.get("X-Secret-Key") != SECRET:
            return Response(401, "Unauthorized", Headers(), b"bad secret\n")
        return None

    async def handler(self, ws):
        async def send(msg):
            await ws.send(json.dumps({"jsonrpc": "2.0", **msg}))

        async def update(sid, upd):
            await send({"method": "session/update",
                        "params": {"sessionId": sid, "update": upd}})

        async for raw in ws:
            msg = json.loads(raw)
            self.received.append(msg)
            method, rid = msg.get("method"), msg.get("id")
            if method == "initialize":
                await send({"id": rid, "result": {"protocolVersion": 1,
                                                  "agentCapabilities": {}}})
            elif method == "session/new":
                assert msg["params"]["mcpServers"] == []
                await send({"id": rid, "result": {"sessionId": "s1"}})
            elif method == "session/cancel":
                self.cancelled.set()
            elif method == "session/prompt":
                sid = msg["params"]["sessionId"]
                text = msg["params"]["prompt"][0]["text"]
                if text == "hang":  # answer only once session/cancel arrives
                    async def finish(rid=rid):
                        await self.cancelled.wait()
                        await send({"id": rid, "result": {"stopReason": "cancelled"}})
                    self.tasks.append(asyncio.create_task(finish()))
                    continue
                await update(sid, {"sessionUpdate": "agent_message_chunk",
                                   "content": {"type": "text", "text": f"Q: {text}. "}})
                await update(sid, {"sessionUpdate": "tool_call", "toolCallId": "t1",
                                   "title": "failed_units", "status": "pending"})
                if self.ask_permission:
                    await send({"id": 99, "method": "session/request_permission", "params": {
                        "sessionId": sid,
                        "toolCall": {"toolCallId": "t1", "title": "failed_units",
                                     "rawInput": {"limit": 5}},
                        "options": [
                            {"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                            {"optionId": "always", "name": "Always", "kind": "allow_always"},
                            {"optionId": "no", "name": "Deny", "kind": "reject_once"}]}})
                    answer = json.loads(await ws.recv())
                    self.received.append(answer)
                    outcome = answer["result"]["outcome"]
                    verdict = outcome.get("optionId", outcome["outcome"])
                else:
                    verdict = "none"
                await update(sid, {"sessionUpdate": "agent_message_chunk",
                                   "content": {"type": "text", "text": f"tool: {verdict}"}})
                await send({"id": rid, "result": {"stopReason": "end_turn"}})


@pytest.fixture
async def goose():
    fake = FakeGoose()
    async with serve(fake.handler, "127.0.0.1", 0,
                     process_request=fake.check_secret) as server:
        port = server.sockets[0].getsockname()[1]
        fake.url = f"ws://127.0.0.1:{port}/acp"
        yield fake


def terminal(answers=""):
    return cli.Terminal(out=io.StringIO(), inp=io.StringIO(answers), interactive=True)


@pytest.mark.anyio
async def test_question_streams_answer_and_asks_permission(goose):
    term = terminal("y\n")
    assert await cli.run("why?", False, goose.url, SECRET, term) == 0
    out = term.out.getvalue()
    assert "Q: why?." in out
    assert "⚙ failed_units" in out
    assert 'arguments: {"limit": 5}' in out
    assert "tool: yes" in out          # allow_once was chosen


@pytest.mark.anyio
async def test_permission_refused_by_default(goose):
    term = terminal("\n")              # just Enter
    await cli.run("why?", False, goose.url, SECRET, term)
    assert "tool: no" in term.out.getvalue()


@pytest.mark.anyio
@pytest.mark.parametrize("answer", ["a", "always", "alltid"])
async def test_always_gives_standing_approval(goose, answer):
    term = terminal(answer + "\n")
    await cli.run("why?", False, goose.url, SECRET, term)
    out = term.out.getvalue()
    assert "[a] always" in out
    assert "tool: always" in out       # goose saves it in permission.yaml
    assert "sudo ai-approvals ask failed_units" in out


def test_tool_name_from_title():
    assert cli.tool_name("actions: restart service") == "actions__restart_service"
    assert cli.tool_name("load skill") == "load_skill"
    assert cli.tool_name("changes: edit config · /etc/locale.conf") == "changes__edit_config"


@pytest.mark.anyio
async def test_non_interactive_refuses_without_asking(goose):
    term = cli.Terminal(out=io.StringIO(), inp=io.StringIO("y\n"), interactive=False)
    await cli.run("why?", False, goose.url, SECRET, term)
    out = term.out.getvalue()
    assert "refused: no terminal" in out
    assert "tool: no" in out


@pytest.mark.anyio
async def test_conversation_until_eof(goose):
    goose.ask_permission = False
    term = terminal("second\n\nthird\n")
    assert await cli.run("first", True, goose.url, SECRET, term) == 0
    prompts = [m["params"]["prompt"][0]["text"].strip()
               for m in goose.received if m.get("method") == "session/prompt"]
    assert prompts == ["first", "second", "third"]
    news = [m for m in goose.received if m.get("method") == "session/new"]
    assert len(news) == 1              # one session for the whole conversation


@pytest.mark.anyio
async def test_client_announces_no_fs_or_terminal(goose):
    goose.ask_permission = False
    await cli.run("x", False, goose.url, SECRET, terminal())
    init = next(m for m in goose.received if m.get("method") == "initialize")
    caps = init["params"]["clientCapabilities"]
    assert caps["terminal"] is False
    assert caps["fs"] == {"readTextFile": False, "writeTextFile": False}


@pytest.mark.anyio
async def test_cancel(goose):
    term = terminal()
    async with await acp_client.AcpClient.connect(
            goose.url, SECRET, term.on_update, term.on_permission) as client:
        await client.initialize()
        session = cli.Session(client, await client.new_session(), term)
        main = asyncio.current_task()
        task = asyncio.create_task(session.ask("hang"))
        while not session.answering:
            await asyncio.sleep(0.01)
        session.on_sigint(main)        # Ctrl-C while answering: cancel, keep going
        assert await task == "cancelled"
    assert "(cancelling)" in term.out.getvalue()


@pytest.mark.anyio
async def test_wrong_secret(goose):
    with pytest.raises(acp_client.AcpError, match="refused"):
        await cli.run("x", False, goose.url, "wrong", terminal())


@pytest.mark.anyio
async def test_goose_not_running():
    with pytest.raises(acp_client.AcpError, match="systemctl status ai-goose"):
        await cli.run("x", False, "ws://127.0.0.1:9/acp", SECRET, terminal())


def test_secret_from_env_and_file(tmp_path, monkeypatch):
    path = tmp_path / "goose-secret"
    path.write_text("from-file\n")
    monkeypatch.delenv("AI_ACP_SECRET", raising=False)
    assert acp_client.read_client_secret(path) == "from-file"
    monkeypatch.setenv("AI_ACP_SECRET", "from-env")
    assert acp_client.read_client_secret(path) == "from-env"


def test_secret_missing_explains(tmp_path, monkeypatch):
    monkeypatch.delenv("AI_ACP_SECRET", raising=False)
    with pytest.raises(acp_client.SecretError, match="install-agent.sh"):
        acp_client.read_client_secret(tmp_path / "nope")


# -- launcher plugin -------------------------------------------------------

def run_plugin(requests, terminal=lambda: ["cosmic-term", "-e"]):
    started = []
    out = io.StringIO()
    plugin = launcher_plugin.Plugin(out, run=started.append, terminal=terminal)
    for req in requests:
        if not plugin.handle(req):
            break
    return [json.loads(line) for line in out.getvalue().splitlines()], started


def test_plugin_search_answers_without_contacting_agent():
    msgs, started = run_plugin([{"Search": "ai varför är det långsamt?"}])
    assert msgs[0]["Append"]["description"] == "varför är det långsamt?"
    assert msgs[-1] == "Finished"
    assert started == []


def test_plugin_activate_opens_terminal():
    msgs, started = run_plugin([{"Search": "ai -rm hej"}, {"Activate": 0}])
    assert started == [["cosmic-term", "-e", "ai", "-i", "--", "-rm hej"]]
    assert msgs[-1] == "Close"


def test_plugin_empty_question_does_nothing():
    msgs, started = run_plugin([{"Search": "ai "}, {"Activate": 0}])
    assert started == []
    assert "Close" not in msgs


def test_plugin_without_terminal():
    msgs, started = run_plugin([{"Search": "ai x"}, {"Activate": 0}], terminal=lambda: None)
    assert started == []
    assert msgs[-2]["Append"]["name"] == "No terminal found"


def test_plugin_exit_stops_reading():
    out = io.StringIO()
    inp = io.StringIO('{"Search": "ai a"}\n"Exit"\n{"Search": "ai b"}\n')
    assert launcher_plugin.main(inp, out) == 0
    assert out.getvalue().count("Finished") == 1


def test_plugin_ron_points_at_installed_entry_point():
    from pathlib import Path
    ron = Path(__file__).resolve().parents[2] / "system/pop-launcher/ai/plugin.ron"
    assert 'bin: (path: "/opt/ai/venv/bin/ai-launcher-plugin")' in ron.read_text()


def test_offline_hint(tmp_path, monkeypatch):
    from ai_agent import cli, local
    from ai_agent.config import AgentConfig, parse_config
    assert "sudo ai-local on" in cli.offline_hint(AgentConfig())
    assert "journalctl -u ai-llm" in cli.offline_hint(parse_config({"provider": {"type": "local"}}))
    flag = tmp_path / "active"
    flag.write_text("qwen3.5-9b\n")
    monkeypatch.setattr(local, "FLAG", flag)
    assert "ai-local status" in cli.offline_hint(AgentConfig())
