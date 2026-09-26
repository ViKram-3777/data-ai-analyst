"""A local server that answers like the Claude API, from a script.

The app's real SDK talks to it, so the tests cover the actual requests without
a key, a network connection or a cost.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anthropic

from app.providers import Claude


def text(value: str) -> dict:
    return {"type": "text", "text": value}


def call(name: str, call_id: str, **args) -> dict:
    return {"type": "tool_use", "id": call_id, "name": name, "input": args}


def reply(*blocks: dict, stop: str | None = None) -> dict:
    uses_tool = any(b["type"] == "tool_use" for b in blocks)
    return {"stop_reason": stop or ("tool_use" if uses_tool else "end_turn"), "content": list(blocks)}


def failure(status: int, message: str) -> dict:
    return {"status": status, "message": message}


class FakeClaude:
    """Each script entry is a reply, or a function that takes the request and returns one."""

    def __init__(self, *script) -> None:
        self.script = list(script)
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.send(200, {"data": [], "has_more": False, "first_id": None, "last_id": None})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                outer.requests.append(body)
                step = outer.script.pop(0)
                step = step(body) if callable(step) else step
                if "status" in step:
                    error = {"type": "api_error", "message": step["message"]}
                    return self.send(step["status"], {"type": "error", "error": error})
                self.send(
                    200,
                    {
                        "id": f"msg_{len(outer.requests)}",
                        "type": "message",
                        "role": "assistant",
                        "model": body["model"],
                        "stop_sequence": None,
                        "usage": {"input_tokens": 1, "output_tokens": 1},
                        **step,
                    },
                )

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def client(self) -> anthropic.Anthropic:
        return anthropic.Anthropic(
            api_key="test", base_url=f"http://127.0.0.1:{self.server.server_port}", max_retries=0
        )

    def connect(self) -> Claude:
        return Claude(self.client)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def tool_results(request: dict) -> list[dict]:
    """The tool results in the last message of a request."""
    return [b for b in request["messages"][-1]["content"] if b["type"] == "tool_result"]
