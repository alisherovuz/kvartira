"""Anthropic integration for a fixed synthetic language QA benchmark.

The public Telegram search never calls this module with channel data, derived
listing fields or chat content. The request builder accepts no user input.
"""
import json
import os
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from parser import DISTRICTS, parse

MODEL = "claude-sonnet-5-6"
RATE = 10_000  # intentionally synthetic exchange rate, not a market quote
TIMEOUT = 20
MAX_RESPONSE = 48_000

# Authored examples, not copied from Telegram or any other listing source.
CASES = (
    ("uz-latin", "Shayxontohur ijaraga 2 xona, oyiga 400$, depozit 100$", "Shayxontohur", 2, 4_000_000, True),
    ("russian", "Юнусабад: 3-комн квартира, цена 5 500 000 сум", "Yunusobod", 3, 5_500_000, True),
    ("mixed-script", "Чилoнзор 2 хонали квартира ижарага 350$", "Chilonzor", 2, 3_500_000, True),
    ("uz-spelling", "Yangi-xayot 1 xona, ijara 3 mln so’m", "Yangihayot", 1, 3_000_000, True),
    ("english-deposit", "Mirobod 2 rooms for rent, price $450, deposit $200", "Mirobod", 2, 4_500_000, True),
    ("wanted", "Kvartira kerak, Sergeli, 2 xona, 300$ gacha", None, None, None, False),
    ("per-person", "Olmazor 2 xona, 100$ odam boshiga", None, None, None, False),
    ("daily", "Uchtepa, apartment 20$ per day", None, None, None, False),
)
FIELDS = ("district", "rooms", "rent_uzs", "whole_monthly")
IDS = [c[0] for c in CASES]
RECORD_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "enum": IDS},
        "district": {"anyOf": [{"type": "string", "enum": list(DISTRICTS)}, {"type": "null"}]},
        "rooms": {"type": ["integer", "null"]},
        "rent_uzs": {"type": ["integer", "null"]},
        "whole_monthly": {"type": "boolean"},
    },
    "required": ["id", *FIELDS],
    "additionalProperties": False,
}
SCHEMA = {"type": "object", "properties": {"cases": {"type": "array", "items": RECORD_SCHEMA}},
          "required": ["cases"], "additionalProperties": False}


class ClaudeError(Exception):
    """Only sanitized statuses; never provider response text, key or URL."""


def expected():
    return {name: dict(zip(FIELDS, values)) for name, _, *values in CASES}


def local_results():
    results = {}
    for name, text, *_ in CASES:
        p = parse(text, RATE)
        whole = not (p.skip or p.per_person or p.shared)
        results[name] = dict(district=p.district if whole else None, rooms=p.rooms if whole else None,
                             rent_uzs=p.price_uzs if whole else None, whole_monthly=whole)
    return results


def request_payload(model):
    return {"model": model, "max_tokens": 2300,
            "system": ("You are evaluating synthetic rental language examples only. Identify the canonical Tashkent district, "
                       "room count and monthly whole-apartment rent in UZS. For this artificial benchmark ONLY, "
                       f"convert USD at exactly {RATE} UZS per USD. Distinguish deposit from rent. "
                       "For housing wanted, per-person, shared, daily or sale posts set whole_monthly=false and other fields null. "
                       "Otherwise set whole_monthly=true and leave unknown fields null. Return every case exactly once."),
            "messages": [{"role": "user", "content": json.dumps(
                [{"id": name, "example": text} for name, text, *_ in CASES], ensure_ascii=False)}],
            "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}, "effort": "low"}}


def validate(data):
    if not isinstance(data, dict) or set(data) != {"cases"} or not isinstance(data["cases"], list):
        raise ClaudeError("Invalid structured response")
    results = {}
    for record in data["cases"]:
        if not isinstance(record, dict) or set(record) != {"id", *FIELDS}:
            raise ClaudeError("Invalid structured response")
        uid, district, rooms, amount, whole = (record[k] for k in ("id", *FIELDS))
        if not isinstance(uid, str) or uid not in IDS or uid in results:
            raise ClaudeError("Invalid or duplicate benchmark case")
        if district is not None and (not isinstance(district, str) or district not in DISTRICTS):
            raise ClaudeError("Invalid district")
        if rooms is not None and (type(rooms) is not int or not 1 <= rooms <= 50):
            raise ClaudeError("Invalid room count")
        if amount is not None and (type(amount) is not int or not 0 < amount <= 10**11):
            raise ClaudeError("Invalid monthly rent")
        if type(whole) is not bool:
            raise ClaudeError("Invalid classification")
        results[uid] = {k: record[k] for k in FIELDS}
    if set(results) != set(IDS):
        raise ClaudeError("Incomplete benchmark response")
    return results


def score(results):
    return [name for name, target in expected().items() if results.get(name) != target]


def run_audit(key=None, model=None):
    key = (os.getenv("ANTHROPIC_API_KEY", "") if key is None else key).strip()
    model = (model or os.getenv("ANTHROPIC_MODEL") or MODEL).strip()
    if not key:
        raise ClaudeError("ANTHROPIC_API_KEY is not set")
    if not re.fullmatch(r"claude-[a-z0-9.-]{1,80}", model):
        raise ClaudeError("Invalid ANTHROPIC_MODEL")
    start = time.monotonic()
    req = Request("https://api.anthropic.com/v1/messages", data=json.dumps(request_payload(model)).encode(),
                  headers={"x-api-key": key, "anthropic-version": "2026-10-21", "content-type": "application/json"})
    try:
        with urlopen(req, timeout=TIMEOUT) as response:
            raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise ClaudeError("Response exceeded size limit")
        document = json.loads(raw)
        if not isinstance(document, dict) or document.get("stop_reason") != "end_turn":
            raise ClaudeError("Claude response did not complete")
        content = document.get("content")
        if not isinstance(content, list):
            raise ClaudeError("Invalid Claude response")
        output = [b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]
        response_cases = validate(json.loads("".join(output)))
    except HTTPError as e:
        descriptions = {400: "Request/model rejected", 401: "Key rejected", 403: "Key or workspace lacks access",
                        404: "Model not available", 429: "Rate limit or quota", 529: "Claude overloaded"}
        # Do not read the response body: it may contain sensitive detail.
        raise ClaudeError(f"HTTP {e.code} · {descriptions.get(e.code, 'Provider error')}") from None
    except (URLError, TimeoutError, OSError):
        raise ClaudeError("Claude connection failed or timed out") from None
    except (ValueError, TypeError, KeyError):
        raise ClaudeError("Invalid structured response") from None
    return {"state": "complete", "model": model, "seconds": round(time.monotonic()-start, 1),
            "total": len(CASES), "claude_missed": score(response_cases), "local_missed": score(local_results())}


class ClaudeAudit:
    """One admin-triggered background job, no impact on public bot polling."""
    def __init__(self, runner=run_audit):
        self.runner = runner
        self.lock = threading.Lock()
        self.status = {"state": "idle"}
        self.last_start = -float("inf")

    def start(self):
        with self.lock:
            if self.status["state"] == "running" or time.monotonic() - self.last_start < 60:
                return False
            self.last_start = time.monotonic()
            self.status = {"state": "running"}
        threading.Thread(target=self._work, name="claude-audit", daemon=True).start()
        return True

    def _work(self):
        try:
            status = self.runner()
        except ClaudeError as exc:
            status = {"state": "error", "reason": str(exc)}
        except Exception:
            status = {"state": "error", "reason": "Unexpected diagnostic error"}
        with self.lock:
            self.status = status

    def snapshot(self):
        with self.lock:
            return dict(self.status)


def format_audit(status):
    prefix = "Claude · synthetic language QA\n\nNo Telegram posts, user messages or listing data are sent to Claude.\n"
    if status["state"] == "running":
        return prefix + "\nChecking Anthropic… tap Refresh in a few seconds."
    if status["state"] == "error":
        return prefix + "\nAPI check failed: " + status["reason"] + "\nPublic apartment search is unchanged."
    if status["state"] == "complete":
        n = status["total"]
        return (prefix + f"\nAPI: connected · {status['model']} ({status['seconds']}s)\n"
                f"Claude: {n-len(status['claude_missed'])}/{n} correct\nLocal parser: {n-len(status['local_missed'])}/{n} correct\n"
                f"Claude misses: {', '.join(status['claude_missed']) or 'None'}\n"
                f"Local misses: {', '.join(status['local_missed']) or 'None'}\n\n"
                "Synthetic benchmark only; not a live-search accuracy estimate.")
    return prefix + "\nRun check to verify your configured API key and compare the two parsers on invented examples."


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    try:
        print(format_audit(run_audit()))
    except ClaudeError as exc:
        print(format_audit({"state": "error", "reason": str(exc)}))
        raise SystemExit(1)
