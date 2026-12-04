"""Claude calls for the investigation loop, with recording so CI and the demo replay runs without an API key.

ClaudeLLM makes live calls (Opus 5.5, adaptive thinking, the system prompt, schema and tools cached, the
growing conversation cached turn to turn) and records every turn with its token use, cost and latency.
ReplayLLM serves a recorded run turn by turn.
"""

from __future__ import annotations

import hashlib
import json
import os
import time

MODEL = os.environ.get("FUNNEL_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("FUNNEL_EFFORT", "medium")
# USD per token: input, output, cache write (5 min), cache read
PRICE = {"in": 4.0e-6, "out": 20.0e-6, "cw": 5.0e-6, "cr": 0.2e-6}


def msg_key(messages: list) -> str:
    return hashlib.sha256(json.dumps(messages, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _block(b) -> dict:
    return b.model_dump(exclude_none=True)


class ClaudeLLM:
    def __init__(self):
        import anthropic

        self.client = anthropic.Anthropic()
        self.turns: list = []

    def turn(self, system: str, tools: list, messages: list) -> dict:
        t0 = time.time()
        with self.client.beta.messages.stream(
            model=MODEL, max_tokens=32000,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            tools=tools, messages=messages,
            cache_control={"type": "ephemeral"},
            thinking={"type": "adaptive"},
            output_config={"effort": EFFORT},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        ) as stream:
            msg = stream.get_final_message()
        if msg.stop_reason == "refusal":
            raise RuntimeError("model declined")
        if msg.stop_reason == "max_tokens":
            raise RuntimeError("hit max_tokens")
        u = msg.usage
        cw = getattr(u, "cache_creation_input_tokens", 0) or 0
        cr = getattr(u, "cache_read_input_tokens", 0) or 0
        cost = u.input_tokens * PRICE["in"] + u.output_tokens * PRICE["out"] + cw * PRICE["cw"] + cr * PRICE["cr"]
        rec = {"key": msg_key(messages), "model": msg.model, "content": [_block(b) for b in msg.content],
               "usage": {"input": u.input_tokens, "output": u.output_tokens, "cache_write": cw, "cache_read": cr},
               "cost_usd": round(cost, 5), "latency_s": round(time.time() - t0, 2)}
        self.turns.append(rec)
        return rec


class ReplayLLM:
    def __init__(self, turns: list):
        self.turns = turns
        self.i = 0

    def turn(self, system: str, tools: list, messages: list) -> dict:
        if self.i >= len(self.turns):
            raise KeyError("recording ran out of turns; re-record this run")
        rec = self.turns[self.i]
        self.i += 1
        return rec


def usage(turns: list) -> dict:
    return {"turns": len(turns), "cost_usd": round(sum(t["cost_usd"] for t in turns), 4),
            "latency_s": round(sum(t["latency_s"] for t in turns), 1),
            "input_tokens": sum(t["usage"]["input"] for t in turns),
            "cache_read_tokens": sum(t["usage"]["cache_read"] for t in turns),
            "output_tokens": sum(t["usage"]["output"] for t in turns),
            "model": turns[0]["model"] if turns else None}
