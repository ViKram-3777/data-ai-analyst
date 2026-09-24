"""The AI models the agent can use. ANALYST_PROVIDER in .env picks one.

Claude is called through its own SDK. Gemini, Groq, OpenRouter and Ollama all accept the
same "chat completions" format, so one class covers the four of them.

Each provider has the same four methods, and the agent uses nothing else:
    user(text)            a question, as a message for the history
    reply(...)            send the history, get a Turn back
    results(...)          tool results, as messages for the history
    check()               find out whether it can be reached, without using up any quota
"""

from __future__ import annotations

import http.client
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import anthropic

MAX_RETRIES = 2
MAX_WAIT_SECONDS = 40


class ModelError(Exception):
    """A problem with the model, in words for the person using the app."""


@dataclass
class Call:
    id: str
    name: str
    input: dict


@dataclass
class ToolResult:
    call: Call
    output: str
    failed: bool = False


@dataclass
class Turn:
    texts: list[str]
    calls: list[Call]
    message: dict  # goes back into the history unchanged
    stop: str | None = None  # "declined", "cut_off" or None


def _not_ready(reason: str, message: str) -> dict:
    return {"ready": False, "reason": reason, "message": message}


# Claude ---------------------------------------------------------------------


class Claude:
    label = "Claude"
    result_chars = 30_000

    def __init__(self, client_factory: Callable[[], Any] = anthropic.Anthropic) -> None:
        self.client_factory = client_factory
        self.model = os.environ.get("ANALYST_MODEL") or "claude-opus-5-5"

    def user(self, text: str) -> dict:
        return {"role": "user", "content": text}

    def reply(self, system: str, tools: list[dict], messages: list[dict], use_tools: bool) -> Turn:
        try:
            response = self.client_factory().beta.messages.create(
                model=self.model,
                max_tokens=16_000,
                system=system,
                tools=tools,
                tool_choice={"type": "auto" if use_tools else "none"},
                messages=messages,
                thinking={"type": "adaptive"},
                output_config={"effort": os.environ.get("ANALYST_EFFORT") or "medium"},
                cache_control={"type": "ephemeral"},
                # If a safety classifier declines, the API retries on a suitable model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError:
            raise ModelError("Claude did not accept the API key. Check it, then try again.") from None
        except anthropic.PermissionDeniedError:
            raise ModelError("This API key is not allowed to use the model. Check its workspace.") from None
        except anthropic.RateLimitError:
            raise ModelError("The API rate limit was reached. Wait a minute, then ask again.") from None
        except anthropic.APIStatusError as error:
            detail = _detail(error.body) or error.message
            raise ModelError(f"The Claude API returned an error ({error.status_code}): {detail}") from None
        except anthropic.APIConnectionError:
            raise ModelError("Could not reach the Claude API. Check your internet connection.") from None
        except TypeError as error:
            # The SDK raises TypeError when it finds no key and no sign-in.
            if "authentication" not in str(error):
                raise
            raise ModelError("No API key was found. Add one, then try again.") from None

        blocks = response.content
        return Turn(
            texts=[b.text for b in blocks if b.type == "text" and b.text.strip()],
            calls=[
                Call(b.id, b.name, b.input if isinstance(b.input, dict) else {})
                for b in blocks
                if b.type == "tool_use"
            ],
            message={"role": "assistant", "content": blocks},
            stop={"refusal": "declined", "max_tokens": "cut_off"}.get(response.stop_reason),
        )

    def results(self, results: list[ToolResult], note: str | None) -> list[dict]:
        content: list[dict] = []
        for r in results:
            block = {"type": "tool_result", "tool_use_id": r.call.id, "content": r.output}
            content.append({**block, "is_error": True} if r.failed else block)
        if note:
            content.append({"type": "text", "text": note})
        return [{"role": "user", "content": content}]

    def check(self) -> dict:
        try:
            self.client_factory().with_options(timeout=10, max_retries=1).models.list(limit=1)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            return _not_ready("rejected", "Claude did not accept your API key. Check it in the .env file.")
        except anthropic.APIConnectionError:
            return _not_ready("offline", "Could not reach Claude. Check your internet connection.")
        except anthropic.APIStatusError:
            return _not_ready("unavailable", "Claude is not available right now. Try again in a few minutes.")
        except (TypeError, anthropic.AnthropicError):
            return _not_ready("missing", NOT_CONNECTED)
        return {"ready": True, "reason": None, "message": ""}


# Gemini, Groq, OpenRouter and Ollama ----------------------------------------


@dataclass(frozen=True)
class Service:
    label: str
    url: str
    model: str
    key: str | None  # the name of its key in .env
    check_path: str = "/models"
    result_chars: int = 30_000  # the most text one tool result may send
    timeout: int = 120


SERVICES = {
    "gemini": Service(
        "Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "gemini-3.8-flash",
        "GEMINI_API_KEY",
    ),
    "groq": Service(
        "Groq",
        "https://api.groq.com/openai/v1",
        "openai/gpt-oss-120b",
        "GROQ_API_KEY",
        result_chars=6_000,  # the free plan allows few tokens a minute
    ),
    "openrouter": Service(
        "OpenRouter",
        "https://openrouter.ai/api/v1",
        "openrouter/free",
        "OPENROUTER_API_KEY",
        check_path="/key",  # its model list is public, so it would not test the key
    ),
    "ollama": Service(
        "Ollama",
        "http://127.0.0.1:11434/v1",
        "qwen3:4b",
        None,
        result_chars=6_000,  # local models have a short memory
        timeout=600,
    ),
}

NOT_CONNECTED = "No AI model is connected. The starter questions and SQL work without one."


class ChatService:
    def __init__(self, service: Service, url: str | None = None) -> None:
        self.service = service
        self.label = service.label
        self.url = url or service.url
        self.model = os.environ.get("ANALYST_MODEL") or service.model
        self.result_chars = service.result_chars

    def user(self, text: str) -> dict:
        return {"role": "user", "content": text}

    def reply(self, system: str, tools: list[dict], messages: list[dict], use_tools: bool) -> Turn:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, *messages],
            "tools": [_chat_tool(t) for t in tools],
            "tool_choice": "auto" if use_tools else "none",
        }
        if effort := os.environ.get("ANALYST_EFFORT"):
            body["reasoning_effort"] = effort

        choice = (self._ask(body).get("choices") or [{}])[0]
        # Kept whole: Gemini rejects the next request if its thought signature is missing.
        message = {k: v for k, v in (choice.get("message") or {}).items() if v is not None}
        message = {"content": None, **message, "role": "assistant"}

        calls = []
        for raw in message.get("tool_calls") or []:
            raw["id"] = raw.get("id") or f"call_{uuid.uuid4().hex[:12]}"
            args = _arguments(raw["function"].get("arguments"))
            raw["function"]["arguments"] = json.dumps(args, ensure_ascii=False)
            calls.append(Call(raw["id"], raw["function"].get("name") or "", args))

        text = message["content"] if isinstance(message["content"], str) else ""
        stop = {"length": "cut_off", "content_filter": "declined"}.get(choice.get("finish_reason"))
        if not (text.strip() or calls or stop):
            raise ModelError(f"{self.label} sent back an empty answer. Ask again, or reword the question.")
        return Turn([text] if text.strip() else [], calls, message, stop)

    def results(self, results: list[ToolResult], note: str | None) -> list[dict]:
        messages = [
            {
                "role": "tool",
                "tool_call_id": r.call.id,
                "name": r.call.name,
                "content": f"Error: {r.output}" if r.failed else r.output,
            }
            for r in results
        ]
        if note:
            messages[-1]["content"] += f"\n\n{note}"
        return messages

    def check(self) -> dict:
        if self.service.key and not self._key():
            return _not_ready("missing", NOT_CONNECTED)
        try:
            found = self._send(self.service.check_path, timeout=10)
        except urllib.error.HTTPError as error:
            # Gemini answers 400, not 401, when a key is wrong.
            if error.code in (400, 401, 403):
                return _not_ready("rejected", f"{self._refused_key()} Check it in the .env file.")
            return _not_ready("unavailable", f"{self.label} is not available right now. Try again in a few minutes.")
        except (OSError, http.client.HTTPException, ValueError):
            return _not_ready("offline", self._unreachable())
        if not self.service.key and self.model not in {m.get("id") for m in found.get("data") or []}:
            return _not_ready("no_model", self._no_model())
        return {"ready": True, "reason": None, "message": ""}

    # Sending ----------------------------------------------------------------

    def _key(self) -> str:
        return (os.environ.get(self.service.key) or "").strip() if self.service.key else ""

    def _send(self, path: str, body: dict | None = None, timeout: float | None = None) -> dict:
        # Some services block Python's default user agent.
        headers = {"Content-Type": "application/json", "User-Agent": "python-app/1.0"}
        if key := self._key():
            headers["Authorization"] = f"Bearer {key}"
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        request = urllib.request.Request(self.url + path, data, headers)
        with urllib.request.urlopen(request, timeout=timeout or self.service.timeout) as response:
            found = json.loads(response.read())
        if not isinstance(found, dict):
            raise ValueError("The answer was not a JSON object.")
        return found

    def _ask(self, body: dict) -> dict:
        if self.service.key and not self._key():
            raise ModelError("No API key was found. Add one, then try again.")
        for attempt in range(MAX_RETRIES + 1):
            try:
                return self._send("/chat/completions", body)
            except urllib.error.HTTPError as error:
                raw = error.read().decode(errors="replace")
                if error.code in (429, 500, 502, 503) and attempt < MAX_RETRIES:
                    wait = _wait_seconds(error.headers.get("Retry-After"), raw, attempt)
                    if wait <= MAX_WAIT_SECONDS:
                        time.sleep(wait)
                        continue
                raise ModelError(self._explain(error.code, raw)) from None
            except (OSError, http.client.HTTPException, ValueError):
                raise ModelError(self._unreachable()) from None
        raise AssertionError("unreachable")

    def _explain(self, status: int, raw: str) -> str:
        try:
            detail = _detail(json.loads(raw))
        except ValueError:
            detail = ""
        if status in (401, 403) or (status == 400 and "api key" in detail.lower()):
            return f"{self._refused_key()} Check it, then try again."
        if status == 404:
            return self._no_model()
        if status == 429:
            return (
                f"{self.label}'s limit was reached. Wait a minute, then ask again. If it keeps "
                "happening, you may have used up today's free requests."
            )
        return f"{self.label} returned an error ({status}): {detail[:300] or 'no details were given.'}"

    def _refused_key(self) -> str:
        return f"{self.label} did not accept your API key." if self.service.key else f"{self.label} refused the request."

    def _no_model(self) -> str:
        if not self.service.key:
            return f"Ollama does not have the model {self.model} yet. Run: ollama pull {self.model}"
        return f"{self.label} does not offer the model {self.model} to you. Check ANALYST_MODEL in the .env file."

    def _unreachable(self) -> str:
        if not self.service.key:
            return "Could not get an answer from Ollama. Check that it is running on this computer."
        return f"Could not reach {self.label}. Check your internet connection."


def _chat_tool(tool: dict) -> dict:
    function = {"name": tool["name"], "description": tool["description"]}
    return {"type": "function", "function": {**function, "parameters": _simpler(tool["input_schema"])}}


def _simpler(schema: dict) -> dict:
    """The same schema without the parts that not every service accepts.

    A value that may be null becomes one that may be left out.
    """
    out = {k: v for k, v in schema.items() if k != "additionalProperties"}
    if isinstance(out.get("type"), list):
        out["type"] = next(t for t in out["type"] if t != "null")
    if "properties" in out:
        optional = {k for k, v in out["properties"].items() if isinstance(v.get("type"), list)}
        out["properties"] = {k: _simpler(v) for k, v in out["properties"].items()}
        out["required"] = [k for k in out["required"] if k not in optional]
    if "items" in out:
        out["items"] = _simpler(out["items"])
    return out


def _arguments(raw: Any) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _wait_seconds(header: str | None, raw: str, attempt: int) -> float:
    """How long to wait before trying again. Gemini says so in the body, others in a header."""
    try:
        return float(header or "")
    except ValueError:
        delay = re.search(r'"retryDelay":\s*"([\d.]+)s"', raw)
        return float(delay.group(1)) if delay else 2.0 * 2**attempt


def _detail(body: Any) -> str:
    if isinstance(body, list) and body:  # Gemini wraps its errors in a list
        body = body[0]
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        return str(error.get("message") or "")
    return error if isinstance(error, str) else ""


# Choosing one ---------------------------------------------------------------


def from_env() -> Claude | ChatService:
    name = (os.environ.get("ANALYST_PROVIDER") or "claude").strip().lower()
    if name == "claude":
        return Claude()
    if name in SERVICES:
        return ChatService(SERVICES[name])
    choices = ", ".join(["claude", *SERVICES])
    raise ModelError(f"ANALYST_PROVIDER in the .env file is “{name}”. It must be one of: {choices}.")


def check_connection(connect: Callable[[], Claude | ChatService] = from_env) -> dict:
    try:
        provider = connect()
    except ModelError as error:
        return _not_ready("setting", str(error))
    return {**provider.check(), "provider": provider.label, "model": provider.model}
