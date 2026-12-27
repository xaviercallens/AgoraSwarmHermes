"""Scripted fake model for the open-weight autonomy tests (no GPU, no network).

It plugs a fake *transport* into the real ``LocalOllamaClient``, so the loopback
check, request logging and model-name checks are exercised exactly as at night.
The responses file is a JSON list of strings, returned in order (the last one repeats), or a JSON object that maps
a piece of text to a response: the first key the user prompt contains gives the answer (a command that calls the
model in several rounds, such as the mechanical attempts of the junior loop, reads the file once per round).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agora_control.ow_autonomy import LocalOllamaClient


def scripted_transport(responses: list[str] | dict[str, str], model: str, *, returned_model: str | None = None):
    state = {"i": 0, "urls": []}

    def transport(url: str, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        state["urls"].append(url)
        if url.endswith("/api/generate"):
            return {"model": model, "done": True}
        if isinstance(responses, dict):
            user = str(payload["messages"][-1]["content"])
            text = next((v for k, v in responses.items() if k in user), "")
        else:
            text = responses[min(state["i"], len(responses) - 1)]
        state["i"] += 1
        return {"model": returned_model or model, "message": {"role": "assistant", "content": text},
                "prompt_eval_count": len(json.dumps(payload)) // 4, "eval_count": len(text) // 4}

    transport.state = state  # type: ignore[attr-defined]
    return transport


def fake_client(responses_file: Path, model: str, *, request_log: Path | None = None) -> LocalOllamaClient:
    responses = json.loads(Path(responses_file).read_text())
    return LocalOllamaClient("http://127.0.0.1:11434", model, request_log=request_log,
                             transport=scripted_transport(responses, model))
