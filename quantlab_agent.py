"""PIPBOX Native quantitative reasoning agent.

This self-contained agent observes public Deriv ticks, plans family-specific research,
calculates and critiques hypotheses, verifies them on a chronological holdout, and
stores evidence-based lessons. It cannot place orders or change execution settings.
"""
from __future__ import annotations

import math
import random
import secrets
import threading
import time
from bisect import bisect_left
from typing import Any, Callable

from quantlab_research import build_family_sweep, verify_group, TIMEFRAMES as RESEARCH_TIMEFRAMES, MIN_RESEARCH_SIGNALS

AGENT_PROVIDER = "PIPBOX Native"
AGENT_MODEL = "PIPBOX Native Reasoning v2"
MAX_AGENT_HYPOTHESES = 7
HOLM_ALPHA = 0.05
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
MAX_LIVE_TICK_AGE_SECONDS = 60
AGENT_RUN_COOLDOWN_SECONDS = 20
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
    cooldown_seconds = max(0, int(math.ceil(AGENT_RUN_COOLDOWN_SECONDS - (time.time() - _last_start_time))))
    return {
        "configured": True, "available": True,
        "provider": AGENT_PROVIDER, "model": AGENT_MODEL,
        "agent": "Observe · Plan · Calculate · Critique · Verify · Reflect",
        "memory_count": memory_count,
        "report_count": report_count,
        "latest_report": latest,
        "minimum_live_minutes": 20,
        "cooldown_seconds_remaining": cooldown_seconds,
        "run_active": active_run,
        "max_ticks_per_market": MAX_TICKS_PER_MARKET,
        "scope": "five independent families; separate EO/OU Bubble research",
    }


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
    freq_prefix: list[list[int]] | None = None,
    trans_prefix: list[list[list[int]]] | None = None,
) -> dict[str, Any]:
    """Evaluate a candidate with O(n) rolling counts and O(1) working memory.

    The optional prefix arguments are retained for compatibility with older
    callers/tests, but the live sweep no longer builds the 100-by-n transition
    prefix tensor.  Each iteration advances one bounded frequency/transition
    window, so long MTF samples do not allocate tens of millions of Python ints.
    """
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

    # At step i, frequencies cover digits[start:i], while transitions cover
    # source indices start..i-2.  Both boundaries move monotonically.
    frequency_counts = [0] * 10
    transition_counts = [[0] * 10 for _ in range(10)]
    left = 0
    time_left = 0

    for i in range(1, len(ticks)):
        newest_digit = digits[i - 1]
        frequency_counts[newest_digit] += 1

        source_index = i - 2
        if source_index >= left:
            transition_counts[digits[source_index]][newest_digit] += 1

        cutoff = timestamps[i] - timeframe_seconds
        while time_left < i and timestamps[time_left] < cutoff:
            time_left += 1
        start = max(time_left, i - window_ticks)

        while left < start:
            old_digit = digits[left]
            frequency_counts[old_digit] -= 1
            if left + 1 <= i - 1:
                transition_counts[old_digit][digits[left + 1]] -= 1
            left += 1

        history_n = i - start
        if history_n < 25:
            continue
        total_predictions += 1

        if feature == "rolling_frequency":
            observed_wins = sum(frequency_counts[d] for d in winning_digits)
            sample_n = history_n
        else:
            current = digits[i - 1]
            row = transition_counts[current]
            transition_n = sum(row)
            observed_wins = sum(row[d] for d in winning_digits)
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
        for window_ticks in WINDOWS:
            for side_name in SIDES:
                for feature in FEATURES:
                    candidate = _candidate_series(
                        market["symbol"], ticks, timeframe_label, timeframe_seconds,
                        window_ticks, side_name, feature,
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


def _select_native_hypotheses(sweep: dict[str, Any]) -> list[dict[str, Any]]:
    """Rank development hypotheses separately by family and strategy."""
    groups = sweep.get("groups", {})
    selected = []
    for family in ("RF", "EO", "OU", "MT", "DF"):
        for strategy in ("NATIVE", "BUBBLE"):
            if strategy == "BUBBLE" and family not in {"EO", "OU"}:
                continue
            candidates = []
            for summary in sweep.get("hypothesis_groups", []):
                if summary.get("family") != family or summary.get("strategy", "NATIVE") != strategy:
                    continue
                hypothesis_id = summary.get("hypothesis_id")
                if hypothesis_id not in groups:
                    continue
                usable = [
                    row for row in summary.get("timeframe_results", [])
                    if int(row.get("signals", 0) or 0) >= MIN_RESEARCH_SIGNALS
                    and row.get("edge_pp") is not None
                ]
                positive = [row for row in usable if float(row["edge_pp"]) >= 1.5]
                if not positive:
                    continue
                n = sum(int(row.get("signals", 0) or 0) for row in usable)
                weighted_edge = sum(
                    float(row["edge_pp"]) * int(row["signals"]) for row in usable
                ) / max(1, n)
                rank = (
                    len(positive),
                    sum(float(row["edge_pp"]) for row in positive) / len(positive),
                    weighted_edge, n,
                )
                candidates.append((rank, summary, usable))
            if not candidates:
                continue
            _rank, summary, usable = max(candidates, key=lambda item: item[0])
            selected.append({
                "hypothesis_id": summary["hypothesis_id"],
                "symbol": summary.get("symbol", ""),
                "family": family, "strategy": strategy,
                "pick": summary.get("pick", ""),
                "development_positive_timeframes": len([
                    row for row in usable if float(row["edge_pp"]) >= 1.5
                ]),
                "development_signals": sum(int(row.get("signals", 0) or 0) for row in usable),
                "development_weighted_edge_pp": round(_rank[2], 3),
                "timeframes_available": [str(row.get("timeframe", "")) for row in usable],
                "selection_reason": "Selected using development data only; the holdout has not been inspected.",
            })
    return selected[:MAX_AGENT_HYPOTHESES]


def _apply_holm_correction(groups: list[dict[str, Any]], alpha: float = HOLM_ALPHA) -> dict[str, Any]:
    """Apply Holm-Bonferroni to all timeframe p-values in one agent run."""
    tests = []
    for group in groups:
        for row in group.get("window_results", []):
            p_value = row.get("null_monte_carlo_p_value")
            if p_value is not None and row.get("status") != "DUPLICATE_SAMPLE":
                tests.append((float(p_value), row))
    tests.sort(key=lambda item: item[0])
    running, total = 0.0, len(tests)
    for index, (p_value, row) in enumerate(tests):
        running = max(running, min(1.0, (total - index) * p_value))
        raw_valid = bool(row.get("validated"))
        row["pre_holm_validated"] = raw_valid
        row["holm_adjusted_p_value"] = round(running, 6)
        row["multiple_testing_alpha"] = alpha
        row["multiple_testing_tests"] = total
        row["multiple_testing_pass"] = running <= alpha
        row["validated"] = raw_valid and running <= alpha
        if row["validated"]:
            row["status"] = "VALIDATED"
        elif raw_valid:
            row["status"] = "NOT_VALIDATED_MULTIPLE_TESTS"
    for group in groups:
        passed = list(dict.fromkeys(
            str(row.get("timeframe", ""))
            for row in group.get("window_results", []) if row.get("validated")
        ))
        group["validated_timeframes"] = passed
        group["validated"] = len(passed) >= 2
        group["validation_note"] = (
            "Different timeframe holdout sequences passed after Holm correction. "
            "Timeframe windows may overlap and are not claimed to be statistically independent."
            if group["validated"] else
            f"Only {len(passed)} timeframe holdout sequence(s) passed Holm correction; at least two are required."
        )
    return {
        "tests": total, "alpha": alpha,
        "method": "Holm-Bonferroni step-down family-wise error correction",
        "hypotheses_tested": len(groups),
    }


def _reflection_for_group(group: dict[str, Any]) -> list[str]:
    """Write auditable lessons from the observed holdout failures."""
    lessons = []
    for row in group.get("window_results", []):
        tf = str(row.get("timeframe", "timeframe"))
        if row.get("status") == "DUPLICATE_SAMPLE":
            lessons.append(f"{tf}: repeated holdout sequence; it cannot count as new evidence.")
        elif row.get("status") == "INSUFFICIENT_SAMPLE":
            lessons.append(f"{tf}: holdout sample {row.get('signals', 0)} is below the required {row.get('required_signals', MIN_RESEARCH_SIGNALS)}.")
        elif row.get("edge_pp") is not None and float(row["edge_pp"]) < 1.5:
            lessons.append(f"{tf}: holdout edge {row['edge_pp']} pp did not reach the 1.5 pp gate.")
        elif row.get("block_bootstrap_windows") and not all(
            item.get("lower_bound_pass") and item.get("probability_pass")
            for item in row["block_bootstrap_windows"]
        ):
            lessons.append(f"{tf}: bootstrap confidence did not exceed the family baseline at every block size.")
        elif row.get("holm_adjusted_p_value") is not None and not row.get("multiple_testing_pass"):
            lessons.append(f"{tf}: Holm-adjusted p={row['holm_adjusted_p_value']} failed the run-wide threshold.")
        elif not row.get("validated"):
            lessons.append(f"{tf}: holdout statistical acceptance was not achieved.")
    if group.get("validated"):
        lessons.append("Passed distinct chronological holdout sequences after multiple-testing correction; research evidence only.")
    return lessons or ["No single failure reason was isolated; keep the gates fixed and gather more holdout data."]


class QuantLabAgent:
    """PIPBOX Native agent: observe, plan, calculate, critique, verify and reflect."""

    def start(self, payload: Any) -> str:
        global _last_start_time
        markets = _normalise_payload(payload)
        config = payload.get("config", {}) if isinstance(payload, dict) else {}
        requested = str(config.get("market", "ALL") or "ALL")
        selected = markets if requested in {"ALL", "all", ""} else [
            row for row in markets if row["symbol"] == requested
        ]
        if not selected:
            raise ValueError("The selected market has no fresh public Deriv ticks.")
        profile = _profile(selected)
        if not profile["sweep_ready"]:
            raise ValueError("PIPBOX Native needs at least 20 minutes of valid Deriv research history ending at a fresh live tick.")
        now = time.time()
        with _runs_lock:
            if self._has_running_job():
                raise RuntimeError("A PIPBOX Native research run is already active.")
            if now - _last_start_time < AGENT_RUN_COOLDOWN_SECONDS:
                raise RuntimeError(f"PIPBOX Native research cooldown: {AGENT_RUN_COOLDOWN_SECONDS} seconds between completed starts.")
            _last_start_time = now
            run_id = secrets.token_urlsafe(18)
            _runs[run_id] = {
                "status": "queued", "created_at": int(now), "result": None,
                "error": None, "events": [], "progress": "PIPBOX Native queued.",
            }
        self._append_event(run_id, {
            "kind": "agent", "phase": "queued", "title": "PIPBOX::AGENT queued",
            "detail": "Native planner is waiting to inspect the public Deriv sample.",
        })
        threading.Thread(
            target=self._run_background, args=(run_id, selected, config), daemon=True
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
            events.append({"seq": len(events) + 1, "timestamp": int(time.time() * 1000), **event})
            del events[:-180]
            row["progress"] = str(event.get("detail") or event.get("title") or "")[:500]

    def _run_background(self, run_id: str, markets: list[dict[str, Any]], config: dict[str, Any]) -> None:
        with _runs_lock:
            if run_id in _runs:
                _runs[run_id]["status"] = "running"
        self._append_event(run_id, {
            "kind": "agent", "phase": "running", "title": "PIPBOX::AGENT running",
            "detail": "Auditing live Deriv data and building the five-family research plan.",
        })
        try:
            result = self.run(
                {"markets": [{"symbol": row["symbol"], "ticks": row["ticks"]} for row in markets], "config": config},
                event_sink=lambda event: self._append_event(run_id, event),
            )
            with _runs_lock:
                if run_id in _runs:
                    _runs[run_id].update({
                        "status": "complete", "result": result,
                        "finished_at": int(time.time()), "progress": "PIPBOX Native research complete.",
                    })
        except Exception as exc:
            with _runs_lock:
                if run_id in _runs:
                    _runs[run_id].update({
                        "status": "failed", "error": str(exc)[:700],
                        "finished_at": int(time.time()),
                    })
            self._append_event(run_id, {
                "kind": "agent", "phase": "failed", "title": "Native research failed",
                "detail": str(exc)[:500],
            })

    @staticmethod
    def get_run(run_id: str) -> dict[str, Any]:
        with _runs_lock:
            row = _runs.get(run_id)
            if not row:
                return {"ok": False, "status": "not_found", "error": "PIPBOX Native run not found or expired."}
            result = dict(row)
            result["events"] = list(row.get("events", []))
            return result

    def run(self, payload: Any, event_sink: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        if not _agent_lock.acquire(blocking=False):
            raise RuntimeError("A PIPBOX Native research run is already active.")
        try:
            markets = _normalise_payload(payload)
            config = payload.get("config", {}) if isinstance(payload, dict) else {}
            market_scope = str(config.get("market", "ALL") or "ALL")
            selected = markets if market_scope in {"ALL", "all", ""} else [
                row for row in markets if row["symbol"] == market_scope
            ]
            if not selected:
                raise ValueError("No public Deriv data was received for the selected market.")
            profile = _profile(selected)
            if not profile["sweep_ready"]:
                raise ValueError("The selected market scope has not met the minimum 20-minute research-history span with a fresh live ending tick.")
            run_config = {
                "market": market_scope,
                "period": str(config.get("period", "20m") or "20m"),
                "timeframe": str(config.get("timeframe", "5m") or "5m"),
                "multi_timeframe": config.get("multi_timeframe", True) is not False,
                "direction": str(config.get("direction", "DOWN") or "DOWN").upper(),
            }
            selected_timeframes = (
                [label for label, _ in RESEARCH_TIMEFRAMES]
                if run_config["multi_timeframe"] else [run_config["timeframe"]]
            )
            context: dict[str, Any] = {
                "markets": selected, "profile": profile, "config": run_config,
                "sweep": None, "sweep_done": False, "groups": {},
                "selected_hypotheses": [], "verified_groups": {}, "saved": [],
                "steps": [], "events": [],
                "client_memory": [row for row in (payload.get("shared_memory") or []) if isinstance(row, dict)][-100:],
                "memory_snapshot": {"validated_findings": [], "research_lessons": []},
                "memory_updates": [], "lessons": [], "multiple_testing": {},
            }

            def emit(event: dict[str, Any]) -> None:
                context["events"].append(dict(event))
                del context["events"][:-180]
                if event_sink:
                    event_sink(dict(event))

            latest = max((row["ticks"][-1] for row in selected), key=lambda row: row[0])
            emit({
                "kind": "agent", "phase": "observe",
                "title": "PIPBOX::AGENT · observe public Deriv data",
                "detail": (
                    f"{profile['markets_received']} allowed markets; {profile['markets_passing_20m_gate']} pass "
                    "the fresh 20-minute gate. Checking timestamps, digit bounds, prices and sample coverage."
                ),
                "coverage": profile,
            })
            emit({
                "kind": "agent", "phase": "plan",
                "title": "PIPBOX::AGENT · plan locked",
                "detail": (
                    f"Scope {market_scope}; period {run_config['period']}; "
                    f"{len(selected_timeframes)} timeframe split(s). RF, EO, OU, MT and DF remain separate. "
                    "EO/OU Bubble is separate. Development data selects candidates; holdout is sealed for verification."
                ),
                "config": run_config, "timeframes": selected_timeframes,
                "anchor_timestamp": latest[0], "anchor_digit": latest[1], "anchor_price": latest[2],
            })
            for name in ("profile_live_deriv_data", "read_shared_research_memory", "run_family_sweep"):
                emit({
                    "kind": "agent", "phase": "tool_start",
                    "title": "PIPBOX::AGENT · " + name,
                    "detail": "Executing a bounded native research action.", "tool": name,
                })
                result = self._execute_tool(name, {}, context, emit)
                if name == "read_shared_research_memory":
                    context["memory_snapshot"] = result
                context["steps"].append({
                    "tool": name, "observation": self._step_summary(name, result),
                    "ok": bool(result.get("ok", True)),
                })
                emit({
                    "kind": "agent", "phase": "tool_complete",
                    "title": "Observation · " + name,
                    "detail": self._step_summary(name, result),
                    "tool": name, "ok": bool(result.get("ok", True)),
                })
                if name == "read_shared_research_memory":
                    emit({
                        "kind": "agent", "phase": "memory_review",
                        "title": "PIPBOX::AGENT · review prior research memory",
                        "detail": (
                            f"Loaded {len(result.get('validated_findings', []))} prior validated finding(s) "
                            f"and {len(result.get('research_lessons', []))} structured rejection lesson(s). "
                            "Memory can guide what deserves rechecking, but never changes a family formula, baseline, "
                            "sample gate, statistical threshold or trade setting."
                        ),
                        "memory_count": result.get("memory_count", 0),
                    })

            selected_hypotheses = _select_native_hypotheses(context["sweep"])
            context["selected_hypotheses"] = selected_hypotheses
            prior_notes = (
                context["memory_snapshot"].get("validated_findings", [])
                + context["memory_snapshot"].get("research_lessons", [])
            )
            for item in selected_hypotheses:
                matching_notes = [
                    note for note in prior_notes
                    if note.get("hypothesis_id") == item["hypothesis_id"]
                ]
                prior_lessons = [
                    str(lesson)
                    for note in matching_notes
                    for lesson in (note.get("lessons") or [])
                ][:4]
                prior_summary = (
                    " Prior memory for this exact hypothesis: " + " | ".join(prior_lessons)
                    + " It is being reassessed on this run's holdout; old notes do not relax gates."
                    if prior_lessons else
                    (" A previous validated note exists for this hypothesis; it must pass the current holdout again."
                     if matching_notes else "")
                )
                emit({
                    "kind": "agent", "phase": "hypothesis_selected",
                    "title": "PIPBOX::AGENT · hypothesis selected",
                    "detail": (
                        f"{item['symbol']} {item['family']} {item['strategy']} {item['pick']}: "
                        f"{item['development_positive_timeframes']} development split(s) show >=1.5 pp edge "
                        "with at least 80 observations. Holdout results have not been inspected."
                        + prior_summary
                    ),
                    "hypothesis_id": item["hypothesis_id"], "family": item["family"],
                    "strategy": item["strategy"], "market": item["symbol"],
                    "timeframes": item["timeframes_available"], "evidence": item,
                    "prior_memory_notes": len(matching_notes),
                })
            if not selected_hypotheses:
                emit({
                    "kind": "agent", "phase": "critique",
                    "title": "No development hypothesis cleared the screen",
                    "detail": (
                        "No family/strategy group had at least 80 development observations and >=1.5 pp edge "
                        "in one or more timeframe splits. Current T0 candidates remain visible; no weak hypothesis is verified."
                    ),
                })
            else:
                emit({
                    "kind": "agent", "phase": "critique",
                    "title": "PIPBOX::AGENT · falsification review",
                    "detail": (
                        "Checking family-specific baselines, development sample sizes, backward-only features, "
                        "purged outcome horizons and the sealed holdout. Timeframes can overlap; they are not treated as independent."
                    ),
                })
                verification = self._execute_tool(
                    "verify_family_hypotheses",
                    {"hypothesis_ids": [row["hypothesis_id"] for row in selected_hypotheses]},
                    context, emit,
                )
                context["steps"].append({
                    "tool": "verify_family_hypotheses",
                    "observation": self._step_summary("verify_family_hypotheses", verification),
                    "ok": bool(verification.get("ok", True)),
                })
                group_rows = list(verification.get("groups", []))
                context["multiple_testing"] = _apply_holm_correction(group_rows)
                context["verified_groups"] = {row["hypothesis_id"]: row for row in group_rows}
                for group in group_rows:
                    lessons = _reflection_for_group(group)
                    context["lessons"].append({
                        "hypothesis_id": group.get("hypothesis_id"),
                        "symbol": group.get("symbol"), "family": group.get("family"),
                        "strategy": group.get("strategy"), "pick": group.get("pick"),
                        "validated": bool(group.get("validated")),
                        "lessons": lessons, "research_only": True,
                    })
                    emit({
                        "kind": "agent", "phase": "reflexion",
                        "title": "Evidence accepted" if group.get("validated") else "Rejection analysis",
                        "detail": " ".join(lessons),
                        "hypothesis_id": group.get("hypothesis_id"),
                        "family": group.get("family"), "strategy": group.get("strategy"),
                        "market": group.get("symbol"), "validated": bool(group.get("validated")),
                        "window_results": group.get("window_results", []),
                    })
                emit({
                    "kind": "agent", "phase": "multiple_testing",
                    "title": "Run-wide multiple-testing correction",
                    "detail": (
                        f"Holm-Bonferroni applied to {context['multiple_testing']['tests']} holdout tests "
                        f"from {context['multiple_testing']['hypotheses_tested']} hypotheses at alpha 0.05."
                    ),
                    "multiple_testing": context["multiple_testing"],
                })
                valid_ids = [
                    key for key, row in context["verified_groups"].items()
                    if row.get("validated") is True
                ]
                if valid_ids:
                    saved = self._execute_tool(
                        "save_validated_research", {"hypothesis_ids": valid_ids}, context, emit
                    )
                    context["steps"].append({
                        "tool": "save_validated_research",
                        "observation": self._step_summary("save_validated_research", saved),
                        "ok": bool(saved.get("ok", True)),
                    })
                    emit({
                        "kind": "agent", "phase": "tool_complete",
                        "title": "Validated research memory updated",
                        "detail": self._step_summary("save_validated_research", saved),
                        "tool": "save_validated_research",
                    })
                else:
                    emit({
                        "kind": "agent", "phase": "review_complete",
                        "title": "No hypothesis passed holdout",
                        "detail": "No finding was promoted. Rejection lessons were stored; family gates and trading settings were not changed.",
                    })
                with _memory_lock:
                    for lesson in context["lessons"]:
                        _shared_memory.append({
                            "created_at": int(time.time()), "kind": "research_lesson", **lesson
                        })
                    del _shared_memory[:-100]
            if not context["multiple_testing"]:
                context["multiple_testing"] = {
                    "tests": 0, "alpha": HOLM_ALPHA,
                    "method": "Holm-Bonferroni step-down family-wise error correction",
                    "hypotheses_tested": 0,
                }
            summary = self._native_summary(context)
            emit({
                "kind": "agent", "phase": "summary",
                "title": "PIPBOX::AGENT · final research decision",
                "detail": summary[:700],
                "validated_hypotheses": sum(bool(row.get("validated")) for row in context["verified_groups"].values()),
                "selected_hypotheses": len(selected_hypotheses),
            })
            emit({
                "kind": "agent", "phase": "complete",
                "title": "PIPBOX::AGENT complete",
                "detail": "Native research complete. No trade was executed or armed by the agent.",
            })
            return {
                "ok": True, "provider": AGENT_PROVIDER, "model": AGENT_MODEL,
                "agent": "Observe → Plan → Calculate → Rank → Critique → Verify → Reflect",
                "profile": profile, "config": run_config, "steps": context["steps"],
                "events": context["events"], "sweep": self._public_sweep(context),
                "selected_hypotheses": selected_hypotheses,
                "verification": list(context["verified_groups"].values()),
                "verified_hypotheses": list(context["verified_groups"].values()),
                "saved_reports": context["saved"],
                "shared_memory_updates": context["memory_updates"],
                "research_lessons": context["lessons"],
                "memory_review": context["memory_snapshot"],
                "shared_memory_count": public_status()["memory_count"],
                "multiple_testing": context["multiple_testing"],
                "summary": summary[:7000], "research_only": True, "execution_touched": False,
            }
        finally:
            _agent_lock.release()

    def _execute_tool(self, name: str, arguments: dict[str, Any], context: dict[str, Any], emit=None) -> dict[str, Any]:
        if name == "profile_live_deriv_data":
            return {"ok": True, **context["profile"]}
        if name == "read_shared_research_memory":
            with _memory_lock:
                notes, count = list(_shared_memory[-20:]), len(_shared_memory)
            client = list(context.get("client_memory", [])[-40:])
            combined = (notes + client)[-50:]
            return {
                "ok": True, "memory_count": count + len(client),
                "validated_findings": [row for row in combined if row.get("validated") is True][-20:],
                "research_lessons": [row for row in combined if row.get("validated") is False][-20:],
                "scope": "memory can prioritise research only; it cannot alter formulas, baselines, gates or trading",
            }
        if name == "run_family_sweep":
            if context.get("sweep_done"):
                return {"ok": True, "cached": True}
            if emit:
                emit({
                    "kind": "calculation", "phase": "family_sweep_start",
                    "title": "Native five-family calculation sweep",
                    "detail": "RF, EO, OU, MT and DF remain separate; EO/OU Bubble remains separate. Ranking reads development outcomes only.",
                    "families": ["RF", "EO", "OU", "MT", "DF"],
                })
            sweep = build_family_sweep(context["markets"], context["config"], progress=emit)
            context["sweep"], context["groups"], context["sweep_done"] = sweep, sweep["groups"], True
            return {
                "ok": True, "selected_market": sweep["selected_market"],
                "selected_period": sweep["selected_period"], "multi_timeframe": sweep["multi_timeframe"],
                "timeframes_calculated": sweep["timeframes_calculated"],
                "anchor_timestamp": sweep["anchor_timestamp"], "coverage_days": sweep["coverage_days"],
                "markets_selected": sweep["markets_selected"], "timeframe_coverage": sweep["timeframe_coverage"],
                "hypothesis_groups": len(sweep["hypothesis_groups"]),
                "candidate_count": sum(len(rows) for rows in sweep["timeframe_results"].values()),
                "tested_families": ["RF", "EO", "OU", "MT", "DF"],
                "tested_bubble_variants": ["EO BUBBLE", "OU BUBBLE"],
                "tested_timeframes": list(sweep["timeframes_calculated"]),
                "development_holdout_split": "70/30 chronological", "method": sweep["method"],
            }
        if name == "verify_family_hypotheses":
            ids = arguments.get("hypothesis_ids", [])
            if not context.get("sweep_done"):
                return {"ok": False, "error": "Development sweep has not completed."}
            if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_AGENT_HYPOTHESES:
                raise ValueError(f"Choose 1 to {MAX_AGENT_HYPOTHESES} hypothesis IDs.")
            results = []
            for hypothesis_id in ids:
                if hypothesis_id not in context["groups"]:
                    raise ValueError("Hypothesis ID is not part of this development sweep.")
                result = verify_group(hypothesis_id, context["groups"][hypothesis_id])
                results.append(result)
                if emit:
                    emit({
                        "kind": "verification", "phase": "hypothesis_verified",
                        "title": "Holdout verification · " + result["family"] + " · " + result["pick"],
                        "detail": result["validation_note"],
                        "family": result["family"], "strategy": result["strategy"],
                        "market": result["symbol"], "hypothesis_id": hypothesis_id,
                        "validated": result["validated"],
                        "validated_timeframes": result["validated_timeframes"],
                    })
            return {"ok": True, "groups": results}
        if name == "save_validated_research":
            ids = arguments.get("hypothesis_ids", [])
            if not isinstance(ids, list) or not ids:
                raise ValueError("No validated hypothesis IDs were supplied.")
            saved = []
            for hypothesis_id in ids[:MAX_AGENT_HYPOTHESES]:
                result = context["verified_groups"].get(hypothesis_id)
                if not result or not result.get("validated"):
                    continue
                report = {
                    "created_at": int(time.time()), "hypothesis_id": hypothesis_id,
                    "symbol": result["symbol"], "family": result["family"],
                    "strategy": result["strategy"], "pick": result["pick"],
                    "validated_timeframes": result["validated_timeframes"],
                    "data_split": "OUT_OF_SAMPLE_HOLDOUT",
                    "multiple_testing_method": "Holm-Bonferroni",
                    "validated": True, "research_only": True,
                }
                note = {**report, "kind": "validated_finding", "validation": result.get("acceptance_rule", "")}
                context["memory_updates"].append(note)
                with _memory_lock:
                    _reports.append(report)
                    del _reports[:-40]
                    _shared_memory.append(note)
                    del _shared_memory[:-100]
                saved.append(report)
            context["saved"] = saved
            return {
                "ok": True, "saved_count": len(saved), "saved_reports": saved,
                "rejected_count": len(ids) - len(saved),
                "note": "Only holdout hypotheses passing Holm correction are saved; memory never edits live trading logic.",
            }
        return {"ok": False, "error": "Unknown native research action. No action was performed."}

    @staticmethod
    def _step_summary(name: str, result: dict[str, Any]) -> str:
        if name == "profile_live_deriv_data":
            return f"{result.get('markets_passing_20m_gate', 0)} market(s) passed the 20-minute live-data gate."
        if name == "read_shared_research_memory":
            return f"Read {result.get('memory_count', 0)} validated findings and research lessons."
        if name == "run_family_sweep":
            return f"Calculated {result.get('candidate_count', 0)} rows using development-only ranking and a 70/30 holdout."
        if name == "verify_family_hypotheses":
            passed = sum(bool(row.get("validated")) for row in result.get("groups", []))
            return f"Verified {len(result.get('groups', []))} hypotheses on holdout; {passed} passed before Holm correction."
        if name == "save_validated_research":
            return f"Saved {result.get('saved_count', 0)} holdout-validated reports."
        return str(result)[:300]

    @staticmethod
    def _native_summary(context: dict[str, Any]) -> str:
        sweep = context.get("sweep") or {}
        selected = context.get("selected_hypotheses", [])
        groups = list(context.get("verified_groups", {}).values())
        validated = [row for row in groups if row.get("validated")]
        correction = context.get("multiple_testing", {})
        status = []
        for family in ("RF", "EO", "OU", "MT", "DF"):
            group = next((row for row in groups if row.get("family") == family), None)
            if group:
                status.append(f"{family}: {'VALIDATED' if group.get('validated') else 'NOT VALIDATED'}")
            elif not any(row.get("family") == family for row in selected):
                status.append(f"{family}: no development candidate met the shortlist gate")
        return (
            f"PIPBOX Native analysed {sweep.get('markets_selected', 0)} market(s) across "
            f"{len(sweep.get('timeframes_calculated', []))} timeframe split(s). "
            f"It shortlisted {len(selected)} hypothesis(es), verified {len(groups)} on holdout, "
            f"and validated {len(validated)} after Holm-Bonferroni correction of {correction.get('tests', 0)} tests. "
            + "; ".join(status)
            + ". The first 70% chose candidates; the final 30% tested them. "
            "Rejected candidates were recorded as lessons only. No trade was placed and live trading rules were not changed."
        )

    @staticmethod
    def _public_sweep(context: dict[str, Any]) -> dict[str, Any] | None:
        sweep = context.get("sweep")
        if not sweep:
            return None
        top = [
            row for family in ("RF", "EO", "OU", "MT", "DF")
            for row in [item for item in sweep["hypothesis_groups"] if item["family"] == family][:3]
        ]
        snapshots = sorted(
            sweep.get("current_snapshots", []),
            key=lambda row: (bool(row.get("eligible")), float(row.get("score", 0)), int(row.get("sample", 0))),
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
            "top_hypotheses": top,
            "timeframe_results": {label: rows[:20] for label, rows in sweep["timeframe_results"].items()},
            "current_snapshots": snapshots[:100],
            "current_snapshots_by_family": sweep["top_by_family"],
            "surface": sweep["surface"],
            "method": sweep["method"],
        }
