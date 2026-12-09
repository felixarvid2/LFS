"""Fake OpenAI-compatible model for testing goose: records what goose sends
(tools offered, API key) and answers with one tool call, then plain text.
usage: fake_llm.py <logfile> [tool-suffix] [json-args]"""
import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = sys.argv[1]
TOOL = sys.argv[2] if len(sys.argv) > 2 else "system_state"
ARGS = sys.argv[3] if len(sys.argv) > 3 else "{}"


def log(obj):
    with open(LOG, "a") as f:
        f.write(json.dumps(obj) + "\n")


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        log({"GET": self.path})
        body = json.dumps({"object": "list", "data": [{"id": "fake-model", "object": "model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        tools = [t.get("function", {}).get("name") or t.get("name") for t in req.get("tools", [])]
        msgs = req.get("messages") or []
        last_role = msgs[-1].get("role") if msgs and isinstance(msgs[-1], dict) else None
        log({"POST": self.path, "tools": tools, "last_role": last_role,
             "authorization": self.headers.get("Authorization")})
        target = next((t for t in tools if t and t.endswith(TOOL)), None)
        base = {"id": "chatcmpl-1", "object": "chat.completion.chunk", "created": int(time.time()),
                "model": "fake-model"}
        if tools and last_role == "user" and target:
            delta = {"role": "assistant", "content": None, "tool_calls": [
                {"index": 0, "id": "call_1", "type": "function",
                 "function": {"name": target, "arguments": ARGS}}]}
            finish = "tool_calls"
        else:
            delta = {"role": "assistant", "content": "done"}
            finish = "stop"
        if req.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for ch in ({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                       {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}):
                self.wfile.write(b"data: " + json.dumps(ch).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            body = json.dumps({**base, "object": "chat.completion", "choices": [
                {"index": 0, "message": delta, "finish_reason": finish}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


ThreadingHTTPServer(("127.0.0.1", 18080), H).serve_forever()
