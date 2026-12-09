"""Minimal ACP-over-WebSocket client: one prompt against `goose serve`.
The secret comes from the environment variable ACP_SECRET."""
import asyncio, json, os, sys
import websockets

URL = "ws://127.0.0.1:%s/acp" % os.environ.get("ACP_PORT", "3284")


async def main():
    async with websockets.connect(URL, additional_headers={"X-Secret-Key": os.environ["ACP_SECRET"]}) as ws:
        nid = 0

        async def call(method, params, timeout=90):
            nonlocal nid
            nid += 1
            my = nid
            await ws.send(json.dumps({"jsonrpc": "2.0", "id": my, "method": method, "params": params}))
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout))
                if "method" in msg and "id" in msg:
                    print("PERMISSION REQUEST", json.dumps(msg["params"].get("toolCall", {}))[:200])
                    opts = msg["params"].get("options", [])
                    opt = next((o for o in opts if o.get("kind") == "allow_once"), opts[0])
                    await ws.send(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {
                        "outcome": {"outcome": "selected", "optionId": opt["optionId"]}}}))
                elif "method" in msg:
                    u = msg.get("params", {}).get("update", {})
                    if u.get("sessionUpdate") in ("tool_call", "tool_call_update"):
                        print("TOOL", u.get("sessionUpdate"), u.get("status", ""), json.dumps(u.get("content", u.get("title")))[:1500])
                elif msg.get("id") == my:
                    print("RESPONSE", method, json.dumps(msg)[:300])
                    return msg

        await call("initialize", {"protocolVersion": 1, "clientCapabilities": {},
                                  "clientInfo": {"name": "t", "version": "1"}})
        r = await call("session/new", {"cwd": sys.argv[1], "mcpServers": []})
        await call("session/prompt", {"sessionId": r["result"]["sessionId"],
                                      "prompt": [{"type": "text", "text": "check the journal"}]})


asyncio.run(main())
