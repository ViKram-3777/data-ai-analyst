"""A local server that answers like Gemini's chat completions endpoint, from a script.

Like the real one, it rejects a history in which a tool call has lost its thought signature.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.providers import SERVICES, ChatService


def call(name: str, call_id: str, **args) -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
        "extra_content": {"google": {"thought_signature": f"signed-{call_id}"}},
    }


def reply(content: str | None = None, *calls: dict, stop: str | None = None) -> dict:
    message = {"role": "assistant", "content": content, **({"tool_calls": list(calls)} if calls else {})}
    return {"choices": [{"index": 0, "message": message, "finish_reason": stop or ("tool_calls" if calls else "stop")}]}


def failure(status: int, message: str, **headers) -> dict:
    return {"status": status, "message": message, "headers": headers}


class FakeChat:
    """Each script entry is a reply or a failure. `models` answers the connection check."""

    def __init__(self, *script, models: dict | None = None) -> None:
        self.script = list(script)
        self.models = models or {"data": [{"id": "models/gemini-3.8-flash"}]}
        self.requests: list[dict] = []
        self.headers: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send(self, step: dict) -> None:
                body = step
                if "status" in step:
                    body = [{"error": {"code": step["status"], "message": step["message"]}}]
                data = json.dumps(body).encode()
                self.send_response(step.get("status", 200))
                for name, value in step.get("headers", {}).items():
                    self.send_header(name.replace("_", "-"), value)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                outer.headers.append(dict(self.headers))
                self.send(outer.models)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                outer.requests.append(body)
                outer.headers.append(dict(self.headers))
                for message in body["messages"]:
                    for c in message.get("tool_calls", []):
                        if c.get("extra_content") != {"google": {"thought_signature": f"signed-{c['id']}"}}:
                            return self.send(failure(400, "Function call is missing a thought_signature."))
                self.send(outer.script.pop(0))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def connect(self, name: str = "gemini") -> ChatService:
        return ChatService(SERVICES[name], self.url)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
