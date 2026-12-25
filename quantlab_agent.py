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
MAX_TICKS_PER_MARKET = 1_300_000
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
    with _runs_lock:
        active_run = any(row.get("status") in {"queued", "running"} for row in _runs.values())
    cooldown_seconds = max(0, int(math.ceil(300 - (time.time() - _last_start_time))))
    return {
        "configured": bool(os.getenv("MIMO_API_KEY", "").strip()),
        "provider": "Xiaomi MiMo",
        "model": MIMO_MODEL,
        "agent": "ReAct + Reflexion",
        "memory_count": memory_count,
        "report_count": report_count,
        "latest_report": latest,
        "minimum_live_minutes": 20,
        "cooldown_seconds_remaining": cooldown_seconds,
        "run_active": active_run,
        "max_ticks_per_market": MAX_TICKS_PER_MARKET,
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
        config = payload.get("config", {}) if isinstance(payload, dict) else {}
        requested_market = str(config.get("market", "ALL") or "ALL")
        selected = markets if requested_market in {"ALL", "all", ""} else [
            market for market in markets if market["symbol"] == requested_market
        ]
        if not selected:
            raise ValueError("The selected research market has no fresh live tick sample.")
        profile = _profile(selected)
        if not profile["sweep_ready"]:
            raise ValueError("Quant Lab needs at least 20 minutes of fresh live tick capture for the selected market scope.")
        now = time.time()
        with _runs_lock:
            if self._has_running_job():
                raise RuntimeError("A Quant Lab agent run is already active.")
            if now - _last_start_time < 300:
                raise RuntimeError("Quant Lab research has a 5-minute safety cooldown. Please retry after it expires.")
            _last_start_time = now
            run_id = secrets.token_urlsafe(18)
            _runs[run_id] = {
                "status": "queued", "created_at": int(now), "result": None,
                "error": None, "events": [], "progress": "Agent queued.",
            }
        self._append_event(run_id, {
            "kind": "agent", "phase": "queued", "title": "PIPBOX::AGENT queued",
            "detail": "Waiting for Xiaomi MiMo to begin the research run.",
        })
        threading.Thread(
            target=self._run_background,
            args=(run_id, selected, config),
            daemon=True,
        ).start()
        return run_id

    @staticmethod
    def _has_running_job() -> bool:
        return any(row.get("status") in {"queued", "running"} for row in _runs.values())

    @staticmethod
    def _append_event(run_id: str, event: dict[str, Any]) -> None:
        with _runs_lock:
            row = _runs.get(run_id)
            if not row:
                return
            events = row.setdefault("events", [])
            events.append({
                "seq": len(events) + 1,
                "timestamp": int(time.time() * 1000),
                **event,
            })
            del events[:-180]
            row["progress"] = str(event.get("detail") or event.get("title") or row.get("progress", ""))[:500]

    def _run_background(
        self,
        run_id: str,
        markets: list[dict[str, Any]],
        config: dict[str, Any],
    ) -> None:
        with _runs_lock:
            if run_id in _runs:
                _runs[run_id]["status"] = "running"
        self._append_event(run_id, {
            "kind": "agent", "phase": "running", "title": "PIPBOX::AGENT running",
            "detail": "MiMo is profiling live Deriv data and reading shared research memory.",
        })
        try:
            result = self.run({
                "markets": [
                    {"symbol": market["symbol"], "ticks": market["ticks"]}
                    for market in markets
                ],
                "config": config,
            }, event_sink=lambda event: self._append_event(run_id, event))
            with _runs_lock:
                if run_id in _runs:
                    _runs[run_id].update({
                        "status": "complete", "result": result,
                        "finished_at": int(time.time()),
                        "progress": "The research run is complete.",
                    })
        except Exception as exc:
            with _runs_lock:
                if run_id in _runs:
                    _runs[run_id].update({
                        "status": "failed", "error": str(exc)[:700],
                        "finished_at": int(time.time()),
                    })
            self._append_event(run_id, {
                "kind": "agent", "phase": "failed", "title": "Research run failed",
                "detail": str(exc)[:500],
            })

    @staticmethod
    def get_run(run_id: str) -> dict[str, Any]:
        with _runs_lock:
            row = _runs.get(run_id)
            if not row:
                return {"ok": False, "status": "not_found", "error": "Quant Lab run was not found or has expired."}
            result = dict(row)
            result["events"] = list(row.get("events", []))
            return result

    def run(
        self,
        payload: Any,
        event_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        if not _agent_lock.acquire(blocking=False):
            raise RuntimeError("A Quant Lab agent run is already active. Wait for that run to finish.")
        try:
            markets = _normalise_payload(payload)
            config = payload.get("config", {}) if isinstance(payload, dict) else {}
            selected_market = str(config.get("market", "ALL") or "ALL")
            selected = markets if selected_market in {"ALL", "all", ""} else [
                market for market in markets if market["symbol"] == selected_market
            ]
            if not selected:
                raise ValueError("No live market data was received for the selected market.")
            profile = _profile(selected)
            run_config = {
                "market": selected_market,
                "period": str(config.get("period", "1w") or "1w"),
                "timeframe": str(config.get("timeframe", "1d") or "1d"),
                "multi_timeframe": config.get("multi_timeframe", True) is not False,
                "direction": str(config.get("direction", "DOWN") or "DOWN").upper(),
            }
            context: dict[str, Any] = {
                "markets": selected,
                "profile": profile,
                "config": run_config,
                "candidates": {},
                "groups": {},
                "sweep": None,
                "sweep_done": False,
                "verification": {},
                "verified_groups": {},
                "saved": [],
                "steps": [],
                "events": [],
                "client_memory": [row for row in (payload.get("shared_memory") or []) if isinstance(row, dict)][-100:],
                "memory_updates": [],
            }

            def emit(event: dict[str, Any]) -> None:
                safe_event = dict(event)
                context["events"].append(safe_event)
                del context["events"][:-180]
                if event_sink:
                    event_sink(safe_event)

            emit({
                "kind": "agent", "phase": "initializing",
                "title": "MiMo · research session initialized",
                "detail": "Reading market, research period, timeframe and direction settings.",
                "config": run_config,
                "coverage": {
                    "markets": profile["markets_received"],
                    "markets_passing_20m_gate": profile["markets_passing_20m_gate"],
                },
            })
            system = (
                "You are the Xiaomi MiMo autonomous quantitative research agent for a Deriv Volatility scanner. "
                "You are a research agent, NOT a trading agent. Never place orders, ask for account credentials, "
                "change strategy code, arm execution, claim guaranteed profit, or invent measurements. "
                "The deterministic research tools are the only source of numeric truth. Use ReAct: observe, "
                "choose a tool, inspect its observation, reflect on weak or contradictory evidence, verify, "
                "and save only validated findings. RF, EO, OU, MT and DF are five independent families. "
                "Bubble is a separate optional strategy only within EO and OU; never merge it with native logic. "
                "RF uses price momentum and price context; EO uses conditional digit parity transitions; OU uses "
                "300-digit MOST/LEAST frequency leaders plus its exact three-tick cascade; MT uses only the "
                "five-window Digit Transition Mesh and MUST NOT use price zones, price touch or technical-price "
                "confluence; DF uses the least-likely next digit as a non-match barrier. "
                "Each historical prediction is anchored at its decision tick and uses only earlier ticks. "
                "Future ticks are used only to verify already-created predictions. Respect per-timeframe data "
                "coverage and explicitly mark insufficient history or sample sizes. When multi-timeframe mode is OFF, "
                "calculate only the selected focus timeframe and never claim independent multi-timeframe validation. "
                "Scores are research heuristics, "
                "not calibrated probabilities. Do not relax family, sample, bootstrap or Monte Carlo gates. "
                "Compare evidence within each family, not by mixing incomparable score scales. "
                "Do not reveal private chain-of-thought; give concise summaries of tool actions and evidence."
            )
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": (
                        "Run a five-family research sweep using the supplied public live Deriv sample. "
                        "Profile the sample, read shared memory, run the deterministic family sweep, review "
                        "its separate family/timeframe results, choose up to five evidence-backed hypotheses "
                        "for statistical verification, and save only validated findings. "
                        "The current tick is T0; all input calculations must look backward from it. "
                        "Research settings: " + json.dumps(run_config, ensure_ascii=False) +
                        ". Live sample profile: " + json.dumps(profile, ensure_ascii=False)
                    ),
                },
            ]
            # Run the numeric preflight deterministically before calling the language model.
            # This guarantees that the Chalkboard receives real family calculations even
            # when MiMo is still considering which hypotheses should be verified.
            preflight_results = {}
            for preflight_tool in (
                "profile_live_deriv_data",
                "read_shared_research_memory",
                "run_family_sweep",
            ):
                emit({
                    "kind": "agent", "phase": "tool_start",
                    "title": "PIPBOX::AGENT · " + preflight_tool,
                    "detail": "Running the deterministic research preflight.",
                    "tool": preflight_tool,
                })
                observation = self._execute_tool(preflight_tool, {}, context, emit)
                preflight_results[preflight_tool] = observation
                context["steps"].append({
                    "tool": preflight_tool,
                    "observation": self._step_summary(preflight_tool, observation),
                    "ok": bool(observation.get("ok", True)),
                })
                emit({
                    "kind": "agent", "phase": "tool_complete",
                    "title": "Preflight observation · " + preflight_tool,
                    "detail": self._step_summary(preflight_tool, observation),
                    "tool": preflight_tool,
                    "ok": bool(observation.get("ok", True)),
                })
            sweep_observation = preflight_results.get("run_family_sweep", {})
            messages[1]["content"] += (
                "\nDeterministic preflight observations (numeric source of truth): "
                + json.dumps({
                    "data_profile": preflight_results.get("profile_live_deriv_data", {}),
                    "shared_memory": preflight_results.get("read_shared_research_memory", {}),
                    "family_sweep": {
                        key: sweep_observation.get(key)
                        for key in (
                            "selected_market", "selected_period", "selected_timeframe",
                            "direction", "anchor_timestamp", "coverage_days",
                            "timeframe_coverage", "hypothesis_groups", "candidate_count",
                            "tested_families", "tested_bubble_variants", "tested_timeframes",
                            "family_shortlists", "method",
                        )
                    },
                }, ensure_ascii=False)[:26000]
            )
            emit({
                "kind": "agent", "phase": "thinking",
                "title": "PIPBOX::AGENT · MiMo reasoning",
                "detail": "Reading deterministic family calculations and selecting hypotheses for statistical verification.",
            })
            final_text = ""
            tool_schemas = _agent_tools()
            for step_index in range(MAX_AGENT_STEPS):
                message = _mimo_call(messages, tool_schemas)
                calls = message.get("tool_calls") if isinstance(message, dict) else None
                if not calls:
                    final_text = str(message.get("content") or "").strip()
                    emit({
                        "kind": "agent", "phase": "summary",
                        "title": "MiMo · research interpretation",
                        "detail": final_text[:700],
                    })
                    break
                assistant_turn = {
                    "role": "assistant",
                    "content": message.get("content"),
                    "tool_calls": calls,
                }
                # Keep MiMo thinking context for subsequent tool-call rounds.
                # Private reasoning is never exposed in the browser Chalkboard.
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
                        emit({
                            "kind": "agent", "phase": "tool_start",
                            "title": "MiMo selected tool · " + (name or "unknown"),
                            "detail": "Running a deterministic research operation and recording its observations.",
                            "tool": name,
                        })
                        result = self._execute_tool(name, arguments, context, emit)
                        observation = self._step_summary(name, result)
                        step = {
                            "tool": name, "observation": observation,
                            "ok": bool(result.get("ok", True)) if isinstance(result, dict) else True,
                        }
                        context["steps"].append(step)
                        emit({
                            "kind": "agent", "phase": "tool_complete",
                            "title": "MiMo observation · " + (name or "unknown"),
                            "detail": observation,
                            "tool": name, "ok": step["ok"],
                        })
                    except Exception as exc:
                        result = {"ok": False, "error": str(exc)[:350]}
                        context["steps"].append({
                            "tool": name or "unknown_tool",
                            "observation": str(exc)[:350], "ok": False,
                        })
                        emit({
                            "kind": "agent", "phase": "tool_error",
                            "title": "Research tool blocked",
                            "detail": str(exc)[:500], "tool": name, "ok": False,
                        })
                    messages.append({
                        "role": "tool",
                        "tool_call_id": str(call.get("id", "")),
                        "content": json.dumps(result, ensure_ascii=False)[:18000],
                    })
                emit({
                    "kind": "agent", "phase": "reflexion",
                    "title": "MiMo · inspect and reflect",
                    "detail": "Comparing family outcomes, timeframe coverage, baselines and failed validation gates.",
                    "step": step_index + 1,
                })
            if not final_text:
                message = _mimo_call(messages, [])
                final_text = str(message.get("content") or "").strip()
            if not final_text:
                final_text = self._fallback_summary(context)
            emit({
                "kind": "agent", "phase": "complete",
                "title": "PIPBOX::AGENT complete",
                "detail": "Research completed. No trading execution was requested or touched.",
            })
            return {
                "ok": True,
                "provider": "Xiaomi MiMo",
                "model": MIMO_MODEL,
                "agent": "ReAct + Reflexion",
                "profile": profile,
                "config": run_config,
                "steps": context["steps"],
                "events": context["events"],
                "sweep": self._public_sweep(context),
                "verification": list(context["verification"].values()),
                "verified_hypotheses": list(context["verified_groups"].values()),
                "saved_reports": context["saved"],
                "shared_memory_updates": context["memory_updates"],
                "shared_memory_count": public_status()["memory_count"],
                "summary": final_text[:7000],
                "research_only": True,
                "execution_touched": False,
            }
        finally:
            _agent_lock.release()

    def _execute_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        context: dict[str, Any],
        emit: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        if name == "profile_live_deriv_data":
            return {"ok": True, **context["profile"]}
        if name == "read_shared_research_memory":
            with _memory_lock:
                server_notes = list(_shared_memory[-12:])
                server_count = len(_shared_memory)
            client_notes = list(context.get("client_memory", [])[-40:])
            combined = (server_notes + client_notes)[-40:]
            return {
                "ok": True,
                "memory_count": server_count + len(client_notes),
                "server_memory_count": server_count,
                "browser_persistent_memory_count": len(client_notes),
                "notes": combined,
                "scope": "five families and separate EO/OU Bubble strategies; browser memory is local to this browser",
            }
        if name == "run_family_sweep":
            if context.get("sweep_done"):
                previous = context.get("sweep_tool_result", {})
                return {**previous, "cached": True, "note": "The deterministic family sweep is already complete for this run; returning the same observations without recalculating."}
            if not context["profile"]["sweep_ready"]:
                return {
                    "ok": False, "status": "WAITING_FOR_20_MINUTES",
                    "markets_passing_20m_gate": context["profile"]["markets_passing_20m_gate"],
                    "minimum_live_minutes": MIN_LIVE_SPAN_SECONDS // 60,
                }
            if emit:
                emit({
                    "kind": "calculation", "phase": "family_sweep_start",
                    "title": "Deterministic five-family calculation engine",
                    "detail": "RF, EO, OU, MT and DF calculate independently; EO/OU Bubble remains separate.",
                    "families": ["RF", "EO", "OU", "MT", "DF"],
                })
            sweep = build_family_sweep(context["markets"], context["config"], progress=emit)
            context["sweep"] = sweep
            context["candidates"] = sweep["candidates"]
            context["groups"] = sweep["groups"]
            context["sweep_done"] = True
            summaries = sweep["hypothesis_groups"]
            by_family: dict[str, list[dict[str, Any]]] = {}
            for family in ("RF", "EO", "OU", "MT", "DF"):
                family_rows = [row for row in summaries if row["family"] == family]
                family_rows.sort(key=lambda row: (
                    row["best_edge_pp"] if row["best_edge_pp"] is not None else -999,
                    row["total_signals"],
                ), reverse=True)
                by_family[family] = family_rows[:6]

            timeframe_results: dict[str, list[dict[str, Any]]] = {}
            for label in sweep["timeframe_results"]:
                rows = sweep["timeframe_results"].get(label, [])
                rows = sorted(rows, key=lambda row: (
                    row["edge_pp"], row["signals"], row["score"]
                ), reverse=True)
                timeframe_results[label] = [{
                    "hypothesis_id": row["hypothesis_id"],
                    "symbol": row["symbol"], "family": row["family"],
                    "strategy": row["strategy"], "pick": row["pick"],
                    "signals": row["signals"], "wins": row["wins"],
                    "losses": row["losses"], "win_rate_pct": row["win_rate_pct"],
                    "baseline_pct": row["baseline_pct"], "edge_pp": row["edge_pp"],
                    "score": row["score"],
                } for row in rows[:20]]
            top_hypotheses = [
                row for family in ("RF", "EO", "OU", "MT", "DF")
                for row in by_family[family][:3]
            ]
            if emit:
                emit({
                    "kind": "calculation", "phase": "current_snapshot",
                    "title": "Current tick · live candidate snapshot",
                    "detail": "All current candidates use data ending at T0. Future ticks are excluded from the inputs.",
                    "anchor_timestamp": sweep["anchor_timestamp"],
                    "coverage_days": sweep["coverage_days"],
                    "top_by_family": sweep["top_by_family"],
                    "surface": sweep["surface"],
                })
            tool_result = {
                "ok": True,
                "selected_market": sweep["selected_market"],
                "selected_period": sweep["selected_period"],
                "selected_timeframe": sweep["selected_timeframe"],
                "multi_timeframe": sweep["multi_timeframe"],
                "timeframes_calculated": sweep["timeframes_calculated"],
                "direction": sweep["direction"],
                "anchor_timestamp": sweep["anchor_timestamp"],
                "coverage_days": sweep["coverage_days"],
                "markets_selected": sweep["markets_selected"],
                "timeframe_coverage": sweep["timeframe_coverage"],
                "hypothesis_groups": len(summaries),
                "candidate_count": sum(len(rows) for rows in sweep["timeframe_results"].values()),
                "tested_families": ["RF", "EO", "OU", "MT", "DF"],
                "tested_bubble_variants": ["EO BUBBLE", "OU BUBBLE"],
                "tested_timeframes": list(sweep["timeframes_calculated"]),
                "top_by_family": {
                    family: sweep["top_by_family"][family][:4]
                    for family in ("RF", "EO", "OU", "MT", "DF")
                },
                "family_shortlists": by_family,
                "timeframe_results": timeframe_results,
                "top_hypotheses": top_hypotheses,
                "method": sweep["method"],
                "note": "Point-in-time walk-forward. Each target prediction uses only earlier ticks; future ticks are used only for outcome verification.",
            }
            context["sweep_tool_result"] = tool_result
            return tool_result
        if name == "verify_family_hypotheses":
            if not context["sweep_done"]:
                return {"ok": False, "error": "Run the deterministic five-family sweep before verification."}
            ids = arguments.get("hypothesis_ids", [])
            if not isinstance(ids, list) or not 1 <= len(ids) <= 5:
                raise ValueError("Select one to five hypothesis IDs from the family sweep.")
            verified_groups = []
            for group_id in ids:
                if group_id not in context["groups"]:
                    raise ValueError("A hypothesis ID is not part of this run's sweep results.")
                result = verify_group(group_id, context["groups"][group_id])
                context["verification"][group_id] = result
                context["verified_groups"][group_id] = result
                verified_groups.append(result)
                if emit:
                    emit({
                        "kind": "verification", "phase": "hypothesis_verified",
                        "title": "Statistical verification · " + result["family"] + " · " + result["pick"],
                        "detail": (
                            str(len(result["validated_timeframes"])) + " timeframe(s) passed"
                            if result["validated"] else
                            "Not validated · sample, baseline edge or statistical confidence gates did not all pass."
                        ),
                        "family": result["family"], "strategy": result["strategy"],
                        "market": result["symbol"], "hypothesis_id": group_id,
                        "validated": result["validated"],
                        "validated_timeframes": result["validated_timeframes"],
                    })
            return {"ok": True, "groups": verified_groups}
        if name == "save_validated_research":
            ids = arguments.get("hypothesis_ids", [])
            if not isinstance(ids, list) or not ids:
                raise ValueError("Supply hypothesis IDs that have passed verification.")
            saved = []
            for group_id in ids[:5]:
                result = context.get("verified_groups", {}).get(group_id)
                if not result or not result.get("validated"):
                    continue
                report = {
                    "created_at": int(time.time()),
                    "hypothesis_id": group_id,
                    "symbol": result["symbol"], "family": result["family"],
                    "strategy": result["strategy"], "pick": result["pick"],
                    "validated_timeframes": result["validated_timeframes"],
                    "research_only": True,
                }
                memory_note = {**report, "validation": result.get("acceptance_rule", "")}
                context["memory_updates"].append(memory_note)
                with _memory_lock:
                    _reports.append(report)
                    del _reports[:-40]
                    _shared_memory.append(memory_note)
                    del _shared_memory[:-100]
                saved.append(report)
            context["saved"] = saved
            return {
                "ok": True, "saved_count": len(saved), "saved_reports": saved,
                "rejected_count": len(ids[:5]) - len(saved),
                "note": "Only statistically validated findings are saved. Shared memory is in process memory and clears on restart/redeploy unless persistent storage is added.",
            }
        return {"ok": False, "error": "Unknown research tool. No action was performed."}

    @staticmethod
    def _step_summary(name: str, result: dict[str, Any]) -> str:
        if name == "profile_live_deriv_data":
            return (
                f"{result.get('markets_passing_20m_gate', 0)} selected market(s) passed "
                f"the 20-minute fresh live-data gate."
            )
        if name == "read_shared_research_memory":
            return f"Read {result.get('memory_count', 0)} shared validated family research notes."
        if name == "run_family_sweep":
            return (
                f"Tested {result.get('candidate_count', 0)} point-in-time candidate rows "
                f"across {len(result.get('tested_families', []))} native families and "
                f"{len(result.get('tested_timeframes', []))} timeframes."
            )
        if name == "verify_family_hypotheses":
            groups = result.get("groups", [])
            passed = sum(1 for row in groups if row.get("validated"))
            return f"Statistically verified {len(groups)} hypothesis group(s); {passed} passed independent-timeframe gates."
        if name == "save_validated_research":
            return f"Saved {result.get('saved_count', 0)} validated family research reports."
        return str(result)[:300]

    @staticmethod
    def _public_sweep(context: dict[str, Any]) -> dict[str, Any] | None:
        sweep = context.get("sweep")
        if not sweep:
            return None
        top_hypotheses = [
            row for family in ("RF", "EO", "OU", "MT", "DF")
            for row in [candidate for candidate in sweep["hypothesis_groups"] if candidate["family"] == family][:3]
        ]
        current_snapshots = [
            row for family in ("RF", "EO", "OU", "MT", "DF")
            for row in sweep["top_by_family"].get(family, [])
        ]
        current_snapshots.sort(
            key=lambda row: (
                bool(row.get("eligible")),
                float(row.get("score", 0)),
                int(row.get("sample", 0)),
            ),
            reverse=True,
        )
        return {
            "selected_market": sweep["selected_market"],
            "selected_period": sweep["selected_period"],
            "selected_timeframe": sweep["selected_timeframe"],
            "multi_timeframe": sweep["multi_timeframe"],
            "timeframes_calculated": sweep["timeframes_calculated"],
            "direction": sweep["direction"],
            "anchor_timestamp": sweep["anchor_timestamp"],
            "coverage_days": sweep["coverage_days"],
            "markets_selected": sweep["markets_selected"],
            "timeframe_coverage": sweep["timeframe_coverage"],
            "hypothesis_groups": len(sweep["hypothesis_groups"]),
            "top_hypotheses": top_hypotheses,
            "timeframe_results": {
                label: rows[:20] for label, rows in sweep["timeframe_results"].items()
            },
            "current_snapshots": current_snapshots,
            "current_snapshots_by_family": sweep["top_by_family"],
            "surface": sweep["surface"],
            "method": sweep["method"],
        }

    @staticmethod
    def _fallback_summary(context: dict[str, Any]) -> str:
        if not context.get("sweep_done"):
            return "The five-family research sweep did not complete. No report was saved."
        groups = context.get("verified_groups", {})
        passed = [key for key, value in groups.items() if value.get("validated")]
        sweep = context["sweep"]
        count = sum(len(rows) for rows in sweep["timeframe_results"].values())
        return (
            "Completed deterministic research across five independent families and separate EO/OU Bubble variants. "
            + str(count) + " timeframe candidate rows were tested; "
            + str(len(passed)) + " hypotheses passed independent-timeframe validation. "
            "This is research evidence, not a guarantee of future profit, and no trade was executed."
        )

