"""Xiaomi MiMo-backed ReAct + Reflexion research agent for Quant Lab.

The agent researches five independent families plus separate EO/OU Bubble strategies. It cannot place orders,
read Deriv credentials, or change the scanner execution settings.
"""
from __future__ import annotations

import json
import math
import os
import random
import secrets
import threading
import time
import urllib.error
import urllib.request
from bisect import bisect_left
from typing import Any, Callable

from quantlab_research import build_family_sweep, verify_group, TIMEFRAMES as FAMILY_TIMEFRAMES

MIMO_URL = "https://api.xiaomimimo.com/v1/chat/completions"
MIMO_MODEL = "mimo-v2.6-pro"
MIN_LIVE_SPAN_SECONDS = 20 * 60
MIN_MARKET_TICKS = 100
MIN_SIGNALS = 80
MIN_EDGE_PP = 1.5
TIMEFRAMES = (("1m", 60), ("5m", 300), ("15m", 900))
WINDOWS = (60, 120, 300)
FEATURES = ("rolling_frequency", "current_digit_transition")
SIDES = {
    "UNDER6": {"digits": (0, 1, 2, 3, 4, 5), "baseline": 0.60},
    "OVER4": {"digits": (5, 6, 7, 8, 9), "baseline": 0.50},
}
PRIOR_STRENGTH = {"rolling_frequency": 20.0, "current_digit_transition": 15.0}
EDGE_TRIGGER = 0.015
MONTE_CARLO_RUNS = 1000
MAX_MARKETS = 13
MAX_TICKS_PER_MARKET = 3600
MAX_AGENT_STEPS = 8
MAX_LIVE_TICK_AGE_SECONDS = 60
MAX_FUTURE_CLOCK_SKEW_SECONDS = 5
ALLOWED_MARKETS = frozenset({
    "R_10", "R_25", "R_50", "R_75", "R_100",
    "1HZ10V", "1HZ15V", "1HZ25V", "1HZ30V", "1HZ50V",
    "1HZ75V", "1HZ90V", "1HZ100V",
})

_shared_memory: list[dict[str, Any]] = []
_reports: list[dict[str, Any]] = []
_agent_lock = threading.Lock()
_memory_lock = threading.Lock()
_runs: dict[str, dict[str, Any]] = {}
_runs_lock = threading.Lock()
_last_start_time = 0.0


def public_status() -> dict[str, Any]:
    with _memory_lock:
        memory_count = len(_shared_memory)
        report_count = len(_reports)
        latest = _reports[-1] if _reports else None
    return {
        "configured": bool(os.getenv("MIMO_API_KEY", "").strip()),
        "provider": "Xiaomi MiMo",
        "model": MIMO_MODEL,
        "agent": "ReAct + Reflexion",
        "memory_count": memory_count,
        "report_count": report_count,
        "latest_report": latest,
        "minimum_live_minutes": 20,
        "scope": "five independent families; separate EO/OU Bubble research",
    }


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _mimo_call(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
    api_key = os.getenv("MIMO_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Xiaomi MiMo is not connected. The site owner must set MIMO_API_KEY in Render Environment.")
    body = {
        "model": MIMO_MODEL,
        "messages": messages,
        "thinking": {"type": "enabled"},
        "max_completion_tokens": 4096,
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    request = urllib.request.Request(
        MIMO_URL,
        data=_json_bytes(body),
        headers={
            "api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "DerivQuantLabResearchAgent/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=75) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8", "replace"))
            error = detail.get("error", {})
            message = error.get("message", "Xiaomi MiMo rejected the request.") if isinstance(error, dict) else str(error or "Xiaomi MiMo rejected the request.")
        except Exception:
            message = "Xiaomi MiMo API request failed."
        raise RuntimeError(f"Xiaomi MiMo API error ({exc.code}): {str(message)[:280]}") from None
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError("Could not reach Xiaomi MiMo. Check the server's outbound connection and try again.") from exc
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise RuntimeError("Xiaomi MiMo returned an incomplete agent response.")
    return choices[0].get("message") or {}


def _normalise_payload(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("markets"), list):
        raise ValueError("The Quant Lab request did not contain live market samples.")
    raw_markets = payload["markets"][:MAX_MARKETS]
    clean: list[dict[str, Any]] = []
    seen_symbols: set[str] = set()
    now = int(time.time())
    for market in raw_markets:
        if not isinstance(market, dict):
            continue
        symbol = str(market.get("symbol", "")).strip()
        if symbol not in ALLOWED_MARKETS or symbol in seen_symbols:
            continue
        raw_ticks = market.get("ticks")
        if not isinstance(raw_ticks, list):
            continue
        ticks: list[tuple[int, int, float | None]] = []
        for row in raw_ticks[-MAX_TICKS_PER_MARKET:]:
            if not isinstance(row, (list, tuple)) or len(row) not in (2, 3):
                continue
            try:
                timestamp = int(row[0])
                digit = int(row[1])
                price = float(row[2]) if len(row) == 3 and row[2] is not None else None
            except (TypeError, ValueError, OverflowError):
                continue
            if timestamp <= 0 or digit < 0 or digit > 9:
                continue
            if price is not None and not math.isfinite(price):
                continue
            if timestamp > now + MAX_FUTURE_CLOCK_SKEW_SECONDS:
                continue
            if ticks and timestamp < ticks[-1][0]:
                continue
            ticks.append((timestamp, digit, price))
        if len(ticks) >= MIN_MARKET_TICKS:
            if now - ticks[-1][0] > MAX_LIVE_TICK_AGE_SECONDS:
                continue
            seen_symbols.add(symbol)
            clean.append({"symbol": symbol, "ticks": ticks})
    if not clean:
        raise ValueError("No supported market has enough valid, recent live ticks and digits. Keep the public scanner running and try again.")
    return clean


def _profile(markets: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    ready = []
    for market in markets:
        ticks = market["ticks"]
        span = max(0, ticks[-1][0] - ticks[0][0])
        row = {
            "symbol": market["symbol"],
            "live_ticks": len(ticks),
            "live_minutes": round(span / 60.0, 2),
            "first_tick_utc": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(ticks[0][0])),
            "last_tick_utc": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(ticks[-1][0])),
            "twenty_minute_gate": span >= MIN_LIVE_SPAN_SECONDS,
        }
        rows.append(row)
        if span >= MIN_LIVE_SPAN_SECONDS and len(ticks) >= MIN_MARKET_TICKS:
            ready.append(market)
    return {
        "markets_received": len(markets),
        "markets_passing_20m_gate": len(ready),
        "minimum_live_minutes": 20,
        "markets": rows,
        "sweep_ready": bool(ready),
    }


def _prefixes(digits: list[int]) -> tuple[list[list[int]], list[list[list[int]]]]:
    n = len(digits)
    freq = [[0] * (n + 1) for _ in range(10)]
    trans = [[[0] * (n + 1) for _ in range(10)] for _ in range(10)]
    for end in range(1, n + 1):
        for d in range(10):
            freq[d][end] = freq[d][end - 1]
        value = digits[end - 1]
        freq[value][end] += 1
        for a in range(10):
            for b in range(10):
                trans[a][b][end] = trans[a][b][end - 1]
        if end >= 2:
            previous = digits[end - 2]
            trans[previous][value][end] += 1
    return freq, trans


def _candidate_series(
    symbol: str,
    ticks: list[tuple[int, int]],
    timeframe_label: str,
    timeframe_seconds: int,
    window_ticks: int,
    side_name: str,
    feature: str,
    freq_prefix: list[list[int]],
    trans_prefix: list[list[list[int]]],
) -> dict[str, Any]:
    digits = [row[1] for row in ticks]
    timestamps = [row[0] for row in ticks]
    side = SIDES[side_name]
    winning_digits = side["digits"]
    baseline = float(side["baseline"])
    prior = PRIOR_STRENGTH[feature]
    outcomes: list[int] = []
    signals = 0
    wins = 0
    total_predictions = 0
    for i in range(1, len(ticks)):
        start_time = bisect_left(timestamps, timestamps[i] - timeframe_seconds, 0, i)
        start = max(start_time, i - window_ticks)
        history_n = i - start
        if history_n < 25:
            continue
        total_predictions += 1
        if feature == "rolling_frequency":
            observed_wins = sum(freq_prefix[d][i] - freq_prefix[d][start] for d in winning_digits)
            sample_n = history_n
        else:
            current = digits[i - 1]
            row = trans_prefix[current]
            transition_n = sum(row[d][i] - row[d][start + 1] for d in range(10))
            observed_wins = sum(row[d][i] - row[d][start + 1] for d in winning_digits)
            sample_n = transition_n
            if sample_n < 12:
                continue
        adjusted_probability = (observed_wins + prior * baseline) / (sample_n + prior)
        if adjusted_probability < baseline + EDGE_TRIGGER:
            continue
        signals += 1
        won = int(digits[i] in winning_digits)
        wins += won
        outcomes.append(won)
    win_rate = (wins / signals) if signals else None
    edge_pp = (win_rate - baseline) * 100 if win_rate is not None else None
    candidate_id = f"{symbol}|{side_name}|{timeframe_label}|{window_ticks}|{feature}"
    return {
        "id": candidate_id,
        "symbol": symbol,
        "side": side_name,
        "feature": feature,
        "timeframe": timeframe_label,
        "timeframe_seconds": timeframe_seconds,
        "window_ticks": window_ticks,
        "signals": signals,
        "wins": wins,
        "losses": signals - wins,
        "win_rate": round(win_rate * 100, 3) if win_rate is not None else None,
        "baseline": baseline,
        "edge_pp": round(edge_pp, 3) if edge_pp is not None else None,
        "prediction_observations": total_predictions,
        "_outcomes": outcomes,
    }


def _sweep_timeframe(
    markets: list[dict[str, Any]],
    timeframe_label: str,
    timeframe_seconds: int,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Evaluate one timeframe in isolation; never mix its candidate rows with another timeframe."""
    timeframe_candidates: list[dict[str, Any]] = []
    timeframe_by_id: dict[str, dict[str, Any]] = {}
    for market in markets:
        ticks = market["ticks"]
        span = ticks[-1][0] - ticks[0][0]
        if span < MIN_LIVE_SPAN_SECONDS or len(ticks) < MIN_MARKET_TICKS:
            continue
        digits = [row[1] for row in ticks]
        freq, trans = _prefixes(digits)
        for window_ticks in WINDOWS:
            for side_name in SIDES:
                for feature in FEATURES:
                    candidate = _candidate_series(
                        market["symbol"], ticks, timeframe_label, timeframe_seconds,
                        window_ticks, side_name, feature, freq, trans,
                    )
                    timeframe_by_id[candidate["id"]] = candidate
                    timeframe_candidates.append(candidate)
    timeframe_candidates.sort(
        key=lambda row: (
            row["edge_pp"] if row["edge_pp"] is not None else -999,
            row["signals"],
        ),
        reverse=True,
    )
    return timeframe_candidates, timeframe_by_id


def _sweep(markets: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Run isolated 1m, 5m and 15m sweeps, then combine only their finished outputs."""
    all_candidates: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for timeframe_label, timeframe_seconds in TIMEFRAMES:
        timeframe_candidates, timeframe_by_id = _sweep_timeframe(
            markets, timeframe_label, timeframe_seconds,
        )
        all_candidates.extend(timeframe_candidates)
        by_id.update(timeframe_by_id)
    all_candidates.sort(
        key=lambda row: (
            row["edge_pp"] if row["edge_pp"] is not None else -999,
            row["signals"],
        ),
        reverse=True,
    )
    return all_candidates, by_id

def _quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    lower = int(position)
    upper = min(len(ordered) - 1, lower + 1)
    fraction = position - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction


def _monte_carlo(candidate: dict[str, Any], simulations: int = MONTE_CARLO_RUNS) -> dict[str, Any]:
    outcomes = candidate.get("_outcomes", [])
    n = len(outcomes)
    baseline = float(candidate["baseline"])
    wins = sum(outcomes)
    if n < MIN_SIGNALS:
        return {
            "candidate_id": candidate["id"],
            "signals": n,
            "baseline_pct": round(baseline * 100, 2),
            "status": "INSUFFICIENT_SAMPLE",
            "required_signals": MIN_SIGNALS,
        }

    seed = sum(ord(char) for char in candidate["id"]) + wins * 7919 + n * 104729
    rng = random.Random(seed)
    block_size = 5
    boot_rates: list[float] = []
    null_exceed = 0
    observed = wins / n
    for _ in range(simulations):
        sampled: list[int] = []
        while len(sampled) < n:
            start = rng.randrange(n)
            for offset in range(block_size):
                sampled.append(outcomes[(start + offset) % n])
                if len(sampled) >= n:
                    break
        boot_rates.append(sum(sampled) / n)
        null_wins = sum(1 for _ in range(n) if rng.random() < baseline)
        if null_wins >= wins:
            null_exceed += 1
    lower = _quantile(boot_rates, 0.025)
    upper = _quantile(boot_rates, 0.975)
    probability_above = sum(value > baseline for value in boot_rates) / simulations
    p_value = (null_exceed + 1) / (simulations + 1)
    edge_pp = (observed - baseline) * 100
    passed = (
        edge_pp >= MIN_EDGE_PP
        and lower > baseline
        and probability_above >= 0.95
        and p_value <= 0.05
    )
    return {
        "candidate_id": candidate["id"],
        "symbol": candidate["symbol"],
        "side": candidate["side"],
        "feature": candidate["feature"],
        "timeframe": candidate["timeframe"],
        "window_ticks": candidate["window_ticks"],
        "signals": n,
        "win_rate_pct": round(observed * 100, 3),
        "baseline_pct": round(baseline * 100, 3),
        "edge_pp": round(edge_pp, 3),
        "block_bootstrap_95_ci_pct": [round(lower * 100, 3), round(upper * 100, 3)],
        "bootstrap_probability_above_baseline": round(probability_above, 4),
        "null_monte_carlo_p_value": round(p_value, 4),
        "simulations": simulations,
        "block_size": block_size,
        "validated": passed,
    }


def _agent_tools() -> list[dict[str, Any]]:
    def tool(name: str, description: str, properties: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": properties or {},
                    "required": required or [],
                    "additionalProperties": False,
                },
            },
        }

    return [
        tool("profile_live_deriv_data", "Inspect selected live Deriv market data, coverage and the strict 20-minute fresh-capture gate."),
        tool("read_shared_research_memory", "Read previous validated notes across five independent family engines and separate EO/OU Bubble variants."),
        tool("run_family_sweep", "Run deterministic backward-looking walk-forward calculations for RF, EO, OU, MT and DF independently, plus distinct EO/OU Bubble variants, using the market, period, timeframe and direction settings supplied in this run. The newest tick is T0; every historical prediction input ends before its target tick."),
        tool(
            "verify_family_hypotheses",
            "Run server-side 1,000-simulation block-bootstrap and null Monte Carlo checks for one to five hypothesis IDs selected from the sweep. Never alter a family baseline or gate.",
            {"hypothesis_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 5}},
            ["hypothesis_ids"],
        ),
        tool(
            "save_validated_research",
            "Save research notes only when a hypothesis passes the server-side independent-timeframe and statistical-validation gates.",
            {"hypothesis_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 5}},
            ["hypothesis_ids"],
        ),
    ]


class QuantLabAgent:
    def start(self, payload: Any) -> str:
        global _last_start_time
        markets = _normalise_payload(payload)
        profile = _profile(markets)
        if not profile["sweep_ready"]:
            raise ValueError("Quant Lab needs at least 20 minutes of live-only tick capture before it can run a research sweep.")
        now = time.time()
        with _runs_lock:
            if self._has_running_job():
                raise RuntimeError("A Quant Lab agent run is already active.")
            if now - _last_start_time < 300:
                raise RuntimeError("Quant Lab research has a 5-minute safety cooldown. Please retry after it expires.")
            _last_start_time = now
            run_id = secrets.token_urlsafe(18)
            _runs[run_id] = {"status": "queued", "created_at": int(now), "result": None, "error": None}
        thread = threading.Thread(target=self._run_background, args=(run_id, markets), daemon=True)
        thread.start()
        return run_id

    @staticmethod
    def _has_running_job() -> bool:
        return any(row.get("status") in {"queued", "running"} for row in _runs.values())

    def _run_background(self, run_id: str, markets: list[dict[str, Any]]) -> None:
        with _runs_lock:
            if run_id in _runs:
                _runs[run_id]["status"] = "running"
        try:
            result = self.run({"markets": [
                {"symbol": market["symbol"], "ticks": market["ticks"]} for market in markets
            ]})
            with _runs_lock:
                if run_id in _runs:
                    _runs[run_id].update({"status": "complete", "result": result, "finished_at": int(time.time())})
        except Exception as exc:
            with _runs_lock:
                if run_id in _runs:
                    _runs[run_id].update({"status": "failed", "error": str(exc)[:700], "finished_at": int(time.time())})

    @staticmethod
    def get_run(run_id: str) -> dict[str, Any]:
        with _runs_lock:
            row = _runs.get(run_id)
            if not row:
                return {"ok": False, "status": "not_found", "error": "Quant Lab run was not found or has expired."}
            return dict(row)

    def run(self, payload: Any) -> dict[str, Any]:
        if not _agent_lock.acquire(blocking=False):
            raise RuntimeError("A Quant Lab agent run is already active. Wait for that run to finish.")
        try:
            markets = _normalise_payload(payload)
            profile = _profile(markets)
            context: dict[str, Any] = {
                "markets": markets,
                "profile": profile,
                "candidates": {},
                "groups": {},
                "sweep_done": False,
                "verification": {},
                "saved": [],
                "steps": [],
            }
            system = (
                "You are the Quant Lab autonomous research agent for Deriv last-digit Over/Under only. "
                "Use ReAct: call tools, inspect observations, revise hypotheses (Reflexion), and verify. "
                "You are a research agent, NOT a trading agent. Never issue orders, claim guaranteed profit, "
                "change strategy code, or treat model intuition as evidence. The only source of numeric truth "
                "is the deterministic tool output. Do not reveal private chain-of-thought; provide concise "
                "research summaries and tool actions. Required sequence: profile live data; read shared memory; "
                "run the fixed sweep if the strict 20-minute gate passes; Monte Carlo verify up to three groups; "
                "try to save only server-validated reports. If data is insufficient, stop and explain exactly "
                "what sample is still needed. Under 6 baseline is 60% (digits 0-5); Over 4 baseline is 50% "
                "(digits 5-9). A report is accepted only when the same market/side/feature validates in at least "
                "two timeframes and at least two tick windows within each passing timeframe. Do not relax gates."
            )
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": (
                        "Run a Quant Lab Over/Under research sweep on the supplied live-only Deriv tick sample. "
                        "Start with data profiling and shared-memory review. Use the research tools; do not trade. "
                        "Finish with tested findings, failed gates and whether anything was saved. "
                        "Live sample profile: " + json.dumps(profile, ensure_ascii=False)
                    ),
                },
            ]
            tools = _agent_tools()
            final_text = ""
            for _ in range(MAX_AGENT_STEPS):
                message = _mimo_call(messages, tools)
                calls = message.get("tool_calls") if isinstance(message, dict) else None
                if not calls:
                    final_text = str(message.get("content") or "").strip()
                    break
                assistant_turn = {
                    "role": "assistant",
                    "content": message.get("content"),
                    "tool_calls": calls,
                }
                 # Xiaomi MiMo thinking-mode tool calls require reasoning_content to
                # be preserved in the next request's assistant message.
                if message.get("reasoning_content") is not None:
                    assistant_turn["reasoning_content"] = message.get("reasoning_content")
                messages.append(assistant_turn)
                for call in calls:
                    fn = call.get("function", {}) if isinstance(call, dict) else {}
                    name = str(fn.get("name", ""))
                    try:
                        arguments = json.loads(fn.get("arguments") or "{}")
                        if not isinstance(arguments, dict):
                            raise ValueError("Tool arguments must be an object.")
                        result = self._execute_tool(name, arguments, context)
                        context["steps"].append({
                            "tool": name,
                            "observation": self._step_summary(name, result),
                            "ok": bool(result.get("ok", True)) if isinstance(result, dict) else True,
                        })
                    except Exception as exc:
                        result = {"ok": False, "error": str(exc)[:350]}
                        context["steps"].append({"tool": name or "unknown_tool", "observation": str(exc)[:350], "ok": False})
                    messages.append({
                        "role": "tool",
                        "tool_call_id": str(call.get("id", "")),
                        "content": json.dumps(result, ensure_ascii=False)[:18000],
                    })
            if not final_text:
                message = _mimo_call(messages, [])
                final_text = str(message.get("content") or "").strip()
            if not final_text:
                final_text = self._fallback_summary(context)
            return {
                "ok": True,
                "provider": "Xiaomi MiMo",
                "model": MIMO_MODEL,
                "agent": "ReAct + Reflexion",
                "profile": profile,
                "steps": context["steps"],
                "sweep": self._public_sweep(context),
                "verification": list(context["verification"].values()),
                "verified_hypotheses": list(context.get("verified_groups", {}).values()),
                "saved_reports": context["saved"],
                "shared_memory_count": public_status()["memory_count"],
                "summary": final_text[:7000],
                "research_only": True,
                "execution_touched": False,
            }
        finally:
            _agent_lock.release()

    def _execute_tool(self, name: str, arguments: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        if name == "profile_live_deriv_data":
            return {"ok": True, **context["profile"]}
        if name == "read_shared_research_memory":
            with _memory_lock:
                notes = list(_shared_memory[-8:])
            return {"ok": True, "memory_count": len(_shared_memory), "notes": notes}
        if name == "run_over_under_sweep":
            if not context["profile"]["sweep_ready"]:
                return {
                    "ok": False,
                    "status": "WAITING_FOR_20_MINUTES",
                    "markets_passing_20m_gate": context["profile"]["markets_passing_20m_gate"],
                    "minimum_live_minutes": MIN_LIVE_SPAN_SECONDS // 60,
                }
            candidates, by_id = _sweep(context["markets"])
            context["candidates"] = by_id
            context["sweep_done"] = True
            groups: dict[str, list[dict[str, Any]]] = {}
            for candidate in candidates:
                gid = "|".join((candidate["symbol"], candidate["side"], candidate["feature"]))
                groups.setdefault(gid, []).append(candidate)
            context["groups"] = groups
            summaries = []
            for gid, rows in groups.items():
                sample_rows = [row for row in rows if row["signals"] >= 10 and row["edge_pp"] is not None]
                if not sample_rows:
                    continue
                summaries.append({
                    "hypothesis_id": gid,
                    "symbol": rows[0]["symbol"],
                    "side": rows[0]["side"],
                    "feature": rows[0]["feature"],
                    "window_timeframe_results": [
                        {
                            "timeframe": row["timeframe"],
                            "window_ticks": row["window_ticks"],
                            "signals": row["signals"],
                            "win_rate_pct": row["win_rate"],
                            "baseline_pct": round(row["baseline"] * 100, 2),
                            "edge_pp": row["edge_pp"],
                        }
                        for row in sample_rows
                    ],
                    "best_edge_pp": max((row["edge_pp"] for row in sample_rows), default=None),
                    "total_signals": sum(row["signals"] for row in sample_rows),
                })
            summaries.sort(key=lambda row: (row["best_edge_pp"] or -999, row["total_signals"]), reverse=True)
            context["group_summaries"] = summaries
            timeframe_results: dict[str, list[dict[str, Any]]] = {}
            for timeframe_label, _timeframe_seconds in TIMEFRAMES:
                rows = [
                    row for row in candidates
                    if row["timeframe"] == timeframe_label
                    and row["signals"] >= 10
                    and row["edge_pp"] is not None
                ]
                timeframe_results[timeframe_label] = [
                    {
                        "symbol": row["symbol"],
                        "side": row["side"],
                        "feature": row["feature"],
                        "window_ticks": row["window_ticks"],
                        "signals": row["signals"],
                        "wins": row["wins"],
                        "losses": row["losses"],
                        "win_rate_pct": row["win_rate"],
                        "baseline_pct": round(row["baseline"] * 100, 2),
                        "edge_pp": row["edge_pp"],
                    }
                    for row in rows[:18]
                ]
            context["timeframe_results"] = timeframe_results
            return {
                "ok": True,
                "hypothesis_groups": len(summaries),
                "candidate_count": len(candidates),
                "tested_timeframes": [x[0] for x in TIMEFRAMES],
                "tested_tick_windows": list(WINDOWS),
                "tested_features": list(FEATURES),
                "timeframe_results": timeframe_results,
                "top_hypotheses": summaries[:12],
                "note": "Each timeframe is swept independently; its 60/120/300 tick windows are ranked separately. Walk-forward one-tick outcomes; no signal is sent to Deriv.",
            }
        if name == "monte_carlo_verify":
            if not context["sweep_done"]:
                return {"ok": False, "error": "Run the fixed Over/Under sweep before Monte Carlo verification."}
            ids = arguments.get("hypothesis_ids", [])
            if not isinstance(ids, list) or not 1 <= len(ids) <= 3:
                raise ValueError("Select one to three hypothesis IDs from the sweep results.")
            verified_groups = []
            for gid in ids:
                if gid not in context["groups"]:
                    raise ValueError("The hypothesis ID is not part of this run's sweep results.")
                rows = context["groups"][gid]
                results = []
                for row in rows:
                    result = _monte_carlo(row)
                    context["verification"][row["id"]] = result
                    results.append(result)
                passed_by_timeframe = {}
                for label, _seconds in TIMEFRAMES:
                    passed_by_timeframe[label] = sum(
                        1 for result in results
                        if result.get("timeframe") == label and result.get("validated")
                    )
                validated_timeframes = [
                    label for label, passed_count in passed_by_timeframe.items() if passed_count >= 2
                ]
                group_pass = len(validated_timeframes) >= 2
                verified_groups.append({
                    "hypothesis_id": gid,
                    "validated": group_pass,
                    "validated_timeframes": validated_timeframes,
                    "passing_windows_by_timeframe": passed_by_timeframe,
                    "window_results": results,
                    "acceptance_rule": "At least 2 passing tick windows in each of at least 2 timeframes; each window also needs ≥80 signals, ≥1.5pp edge, block-bootstrap 95% lower bound above baseline and null Monte Carlo p≤0.05.",
                })
            context.setdefault("verified_groups", {}).update({row["hypothesis_id"]: row for row in verified_groups})
            return {"ok": True, "groups": verified_groups}
        if name == "save_validated_research":
            ids = arguments.get("hypothesis_ids", [])
            if not isinstance(ids, list) or not ids:
                raise ValueError("Supply hypothesis IDs that have passed verification.")
            saved = []
            for gid in ids[:3]:
                result = context.get("verified_groups", {}).get(gid)
                if not result or not result.get("validated"):
                    continue
                report = {
                    "created_at": int(time.time()),
                    "hypothesis_id": gid,
                    "validated_timeframes": result["validated_timeframes"],
                    "passing_windows_by_timeframe": result["passing_windows_by_timeframe"],
                    "research_only": True,
                }
                with _memory_lock:
                    _reports.append(report)
                    del _reports[:-20]
                    _shared_memory.append({
                        "created_at": report["created_at"],
                        "hypothesis_id": gid,
                        "validated_timeframes": result["validated_timeframes"],
                        "passing_windows_by_timeframe": result["passing_windows_by_timeframe"],
                    })
                    del _shared_memory[:-40]
                saved.append(report)
            context["saved"] = saved
            return {
                "ok": True,
                "saved_count": len(saved),
                "saved_reports": saved,
                "rejected_count": len(ids[:3]) - len(saved),
                "note": "Only server-validated findings are saved. The memory is shared by this running service process and clears on a service restart/redeploy.",
            }
        return {"ok": False, "error": "Unknown research tool. No action was performed."}

    @staticmethod
    def _step_summary(name: str, result: dict[str, Any]) -> str:
        if name == "profile_live_deriv_data":
            return f"{result.get('markets_passing_20m_gate', 0)} markets passed the 20-minute live-data gate."
        if name == "read_shared_research_memory":
            return f"Read {result.get('memory_count', 0)} validated shared-memory notes."
        if name == "run_over_under_sweep":
            return f"Tested {result.get('candidate_count', 0)} candidates across {result.get('tested_timeframes', [])} and tick windows {result.get('tested_tick_windows', [])}."
        if name == "monte_carlo_verify":
            groups = result.get("groups", [])
            return f"Monte Carlo checked {len(groups)} hypothesis groups; {sum(1 for row in groups if row.get('validated'))} passed multi-window/multi-timeframe gates."
        if name == "save_validated_research":
            return f"Saved {result.get('saved_count', 0)} validated reports to shared research memory."
        return str(result)[:300]

    @staticmethod
    def _public_sweep(context: dict[str, Any]) -> dict[str, Any] | None:
        if not context.get("sweep_done"):
            return None
        return {
            "hypothesis_groups": len(context.get("group_summaries", [])),
            "timeframe_results": context.get("timeframe_results", {}),
            "top_hypotheses": context.get("group_summaries", [])[:12],
        }

    @staticmethod
    def _fallback_summary(context: dict[str, Any]) -> str:
        if not context["profile"]["sweep_ready"]:
            return "The research sweep is waiting for at least 20 minutes of live-only tick capture. No report was saved."
        groups = context.get("verified_groups", {})
        passed = [key for key, value in groups.items() if value.get("validated")]
        return (
            f"Completed the deterministic research tools. {len(context.get('candidates', {}))} candidate rows were tested. "
            f"{len(passed)} hypothesis groups passed the multi-window and multi-timeframe Monte Carlo gates. "
            "No result has been promoted to a trading signal; this Quant Lab run is research-only."
        )
