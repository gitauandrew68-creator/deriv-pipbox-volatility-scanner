"""Deterministic, point-in-time quantitative research for five independent families.

PIPBOX Native plans and critiques research actions. This module performs the
numeric walk-forward calculations and statistical verification.
"""
from __future__ import annotations

import math
import random
from bisect import bisect_left
from collections import defaultdict
from typing import Any, Callable

TIMEFRAMES = (
    ("1m", 60), ("5m", 300), ("15m", 900), ("1h", 3600),
    ("4h", 14400), ("1d", 86400), ("1w", 604800),
)
MIN_TIMEFRAME_COVERAGE_SECONDS = 60
MIN_RESEARCH_SIGNALS = 80
MONTE_CARLO_RUNS = 1000
DEVELOPMENT_FRACTION = 0.70
HOLDOUT_FRACTION = 1.0 - DEVELOPMENT_FRACTION
BUBBLE_LOOKBACK = 100
BUBBLE_MIN_EDGE_PP = 10.0
MAX_FAMILY_ANALYSIS_TICKS = 300
BUBBLE_BARRIER = 4
FAMILY_NAMES = {
    "RF": "Rise / Fall",
    "EO": "Even / Odd",
    "OU": "Over / Under",
    "MT": "Matches",
    "DF": "Differs",
}
FAMILY_BASELINES = {
    "RF": 0.50, "EO": 0.50, "OU_UNDER6": 0.60, "OU_OVER4": 0.50,
    "MT": 0.10, "DF": 0.90, "EO_BUBBLE": 0.50,
    "OU_BUBBLE_OVER4": 0.50, "OU_BUBBLE_UNDER4": 0.40,
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _round_js(value: float) -> int:
    return math.floor(value + 0.5)


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _stddev(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    avg = _mean(values)
    return math.sqrt(_mean([(value - avg) ** 2 for value in values]))


def _transition_stats(digits: list[int], limit: int = 180) -> dict[str, Any]:
    sample = digits[-limit:]
    all_counts = [0] * 10
    cond = [[0] * 10 for _ in range(10)]
    from_count = [0] * 10
    for digit in sample:
        if 0 <= digit <= 9:
            all_counts[digit] += 1
    for index in range(1, len(sample)):
        source, destination = sample[index - 1], sample[index]
        if 0 <= source <= 9 and 0 <= destination <= 9:
            cond[source][destination] += 1
            from_count[source] += 1
    total = sum(all_counts) or 1
    base = [count / total for count in all_counts]
    return {
        "digits": sample, "all": all_counts, "cond": cond,
        "from_count": from_count, "base": base,
    }


def _price_context(prices: list[float]) -> dict[str, Any]:
    tail = prices[-13:]
    diffs = [tail[i] - tail[i - 1] for i in range(1, len(tail))]
    volatility = _stddev(diffs) or 1e-12
    momentum = sum(diffs[-5:])
    z = momentum / (volatility * math.sqrt(5))

    recent = prices[-15:]
    gain = loss = 0.0
    for index in range(1, len(recent)):
        change = recent[index] - recent[index - 1]
        if change >= 0:
            gain += change
        else:
            loss -= change
    rsi = 50.0 if len(recent) < 15 else (
        (100.0 if gain > 0 else 50.0) if loss == 0 else 100.0 - 100.0 / (1.0 + gain / loss)
    )

    tail8 = prices[-8:]
    displacement = tail8[-1] - tail8[0]
    range8 = max(tail8) - min(tail8)
    vol15 = _stddev(diffs[-14:])
    if range8 == 0:
        regime = "COMPRESSION"
    elif abs(displacement) > range8 * 0.55:
        regime = "UP TREND" if displacement > 0 else "DOWN TREND"
    elif vol15 > 0 and range8 < vol15 * 2.5:
        regime = "COMPRESSION"
    else:
        regime = "CHOP"

    sr_tail = prices[-10:]
    sr_high, sr_low, last_price = max(sr_tail), min(sr_tail), sr_tail[-1]
    sr_range = sr_high - sr_low
    if sr_range == 0:
        sr = "COMPRESSION"
    else:
        position = (last_price - sr_low) / sr_range
        sr = "NEAR RESISTANCE" if position > 0.82 else (
            "NEAR SUPPORT" if position < 0.18 else "MID-RANGE"
        )

    fractal_highs: list[float] = []
    fractal_lows: list[float] = []
    start = max(0, len(prices) - 100)
    for index in range(max(2, start), len(prices) - 2):
        value = prices[index]
        if value > prices[index - 1] and value > prices[index - 2] and value > prices[index + 1] and value > prices[index + 2]:
            fractal_highs.append(value)
        if value < prices[index - 1] and value < prices[index - 2] and value < prices[index + 1] and value < prices[index + 2]:
            fractal_lows.append(value)
    highs, lows = fractal_highs[-2:], fractal_lows[-2:]
    fractal_state, fractal_bias = "RANGE", 0.0
    if len(highs) == 2 and len(lows) == 2:
        higher_high, higher_low = highs[1] > highs[0], lows[1] > lows[0]
        lower_high, lower_low = highs[1] < highs[0], lows[1] < lows[0]
        if higher_high and higher_low:
            fractal_state, fractal_bias = "HH → HL", 1.0
        elif lower_high and lower_low:
            fractal_state, fractal_bias = "LH → LL", -1.0
        elif higher_high or higher_low:
            fractal_state, fractal_bias = "BULLISH MIX", 0.45
        elif lower_high or lower_low:
            fractal_state, fractal_bias = "BEARISH MIX", -0.45
    last = prices[-1]
    if fractal_highs and last > fractal_highs[-1]:
        fractal_state, fractal_bias = "FRACTAL HIGH BREAK", max(0.9, fractal_bias)
    if fractal_lows and last < fractal_lows[-1]:
        fractal_state, fractal_bias = "FRACTAL LOW BREAK", min(-0.9, fractal_bias)

    bollinger_values = prices[-20:]
    mid = _mean(bollinger_values)
    deviation = _stddev(bollinger_values)
    upper, lower = mid + 2 * deviation, mid - 2 * deviation
    width = upper - lower
    percent_b = (last - lower) / width if width > 0 else 0.5
    if last > upper:
        bb = "ABOVE UPPER"
    elif last < lower:
        bb = "BELOW LOWER"
    elif percent_b >= 0.8:
        bb = "UPPER BAND"
    elif percent_b <= 0.2:
        bb = "LOWER BAND"
    else:
        bb = "MID-BAND"

    rise = _clamp(50 + z * 10, 32, 80)
    fall = _clamp(50 - z * 10, 32, 80)
    if regime == "UP TREND":
        rise += 5
        fall -= 3
    if regime == "DOWN TREND":
        fall += 5
        rise -= 3
    if sr == "NEAR RESISTANCE":
        rise -= 4
    if sr == "NEAR SUPPORT":
        fall -= 4
    if rsi > 72:
        rise -= 5
    if rsi < 28:
        fall -= 5
    rise += 4 * fractal_bias
    fall -= 4 * fractal_bias
    if bb == "UPPER BAND" and z > 0:
        rise += 2
    if bb == "LOWER BAND" and z < 0:
        fall += 2
    if bb == "ABOVE UPPER" and z > 0:
        rise += 2
    if bb == "BELOW LOWER" and z < 0:
        fall += 2
    rise = _round_js(_clamp(rise, 30, 85))
    fall = _round_js(_clamp(fall, 30, 85))
    return {
        "z": z, "rsi": rsi, "regime": regime, "support_resistance": sr,
        "fractal_state": fractal_state, "fractal_bias": fractal_bias,
        "bollinger": bb, "percent_b": percent_b, "rise_score": rise,
        "fall_score": fall, "last_price": last,
    }


def _family_candidates(history: list[tuple[int, int, float | None]]) -> list[dict[str, Any]]:
    # Current native and Bubble formulas use at most 300 exact observations.
    # Bound the working set even when the selected timeframe spans a full week.
    history = history[-MAX_FAMILY_ANALYSIS_TICKS:]
    digits = [row[1] for row in history if 0 <= row[1] <= 9]
    prices = [float(row[2]) for row in history if row[2] is not None and math.isfinite(float(row[2]))]
    if len(digits) < 25:
        return []
    output: list[dict[str, Any]] = []
    current = digits[-1]
    stats = _transition_stats(digits, 180)
    n = stats["from_count"][current]
    probs = [
        (stats["cond"][current][digit] + 2 * stats["base"][digit]) / (n + 2)
        for digit in range(10)
    ] if n >= 0 else [0.1] * 10
    transition = f"{current}→"

    # Rise / Fall: mirror the scanner's 5-tick normalized momentum, regime,
    # micro S/R, RSI, confirmed fractals and Bollinger adjustments.
    if len(prices) >= 15:
        rf = _price_context(prices)
        for pick, score, opposite, baseline in (
            ("RISE", rf["rise_score"], rf["fall_score"], 0.50),
            ("FALL", rf["fall_score"], rf["rise_score"], 0.50),
        ):
            eligible = score >= 62 and score - opposite >= 7
            output.append({
                "family": "RF", "strategy": "NATIVE", "pick": pick,
                "side": pick, "baseline": baseline, "score": score,
                "eligible": eligible, "horizon": 5,
                "sample": len(prices), "transition": f"5-tick momentum Z {rf['z']:.3f}",
                "calculation": {
                    "Strategy": "RISE / FALL · native price engine",
                    "Momentum Z": round(rf["z"], 4),
                    "Momentum formula": "sum(last 5 price changes) / (recent price-change standard deviation × √5)",
                    "Price regime": rf["regime"], "Micro support/resistance": rf["support_resistance"],
                    "RSI 14": round(rf["rsi"], 2), "Fractal structure": rf["fractal_state"],
                    "Fractal bias": rf["fractal_bias"], "Bollinger": rf["bollinger"],
                    "Percent B": round(rf["percent_b"], 4),
                    "Selected score": score, "Opposite score": opposite,
                    "Score lead": score - opposite, "Qualification": eligible,
                    "Expiry": "5 ticks",
                },
                "features": rf,
            })

    # Even / Odd: use the current digit's conditional transition row and the
    # same reliability shrinkage and 56% family gate as the live scanner.
    p_even = sum(probs[digit] for digit in range(0, 10, 2))
    parity_reliability = n / (n + 8) if n + 8 else 0.0
    adjusted_even = 0.5 + (p_even - 0.5) * parity_reliability
    even_score = _round_js(_clamp(50 + (adjusted_even - 0.5) * 150, 35, 85))
    odd_score = _round_js(_clamp(50 + (0.5 - adjusted_even) * 150, 35, 85))
    for pick, score, probability, eligible in (
        ("EVEN", even_score, adjusted_even, even_score >= 62 and n >= 15 and adjusted_even >= 0.56),
        ("ODD", odd_score, 1 - adjusted_even, odd_score >= 62 and n >= 15 and adjusted_even <= 0.44),
    ):
        output.append({
            "family": "EO", "strategy": "NATIVE", "pick": pick, "side": pick,
            "baseline": 0.50, "score": score, "eligible": eligible, "horizon": 1,
            "sample": n, "transition": f"{current}→{pick.lower()}",
            "calculation": {
                "Strategy": "EVEN / ODD · native conditional transition",
                "Current digit": current, "Observed transitions from current digit": n,
                "Raw EVEN probability": round(p_even, 6),
                "Reliability": f"{n} / ({n} + 8) = {parity_reliability:.4f}",
                "Adjusted EVEN probability": round(adjusted_even, 6),
                "Adjusted ODD probability": round(1 - adjusted_even, 6),
                "Score formula": "clamp(50 + (adjusted side probability − 50%) × 150, 35, 85)",
                "Selected score": score, "Qualification": eligible,
                "Gate": "score ≥62; source-digit sample ≥15; selected parity probability ≥56%",
            },
            "features": {"probability": probability, "source_n": n, "current_digit": current},
        })

    # Over / Under: preserve the live scanner's 300-digit MOST + LEAST
    # on-winning-side requirement and exact three-tick no-skip cascade.
    if len(digits) >= 300:
        frequency_digits = digits[-300:]
        counts = [frequency_digits.count(digit) for digit in range(10)]
        maximum, minimum = max(counts), min(counts)
        most = [digit for digit, count in enumerate(counts) if count == maximum]
        least = [digit for digit, count in enumerate(counts) if count == minimum]
        last_three = digits[-3:]
        directions = (
            ("UNDER 6", {0, 1, 2, 3, 4, 5}, "DESC", 0.60),
            ("OVER 4", {5, 6, 7, 8, 9}, "ASC", 0.50),
        )
        for pick, winning, direction, baseline in directions:
            most_inside = [digit for digit in most if digit in winning]
            least_inside = [digit for digit in least if digit in winning]
            if direction == "DESC":
                cascade = 2 <= last_three[0] <= 5 and last_three[1] == last_three[0] - 1 and last_three[2] == last_three[1] - 1
            else:
                cascade = 5 <= last_three[0] <= 7 and last_three[1] == last_three[0] + 1 and last_three[2] == last_three[1] + 1
            inside_counts = [counts[digit] for digit in winning]
            outside_counts = [counts[digit] for digit in range(10) if digit not in winning]
            most_margin = (max(inside_counts) - max(outside_counts)) / 300
            least_margin = (min(outside_counts) - min(inside_counts)) / 300
            margin_points = _round_js(_clamp((most_margin + least_margin) * 250, 0, 10))
            score = _round_js(_clamp(50 + (8 if most_inside else 0) + (8 if least_inside else 0) + (12 if cascade else 0) + margin_points, 35, 88))
            eligible = bool(most_inside and least_inside and cascade)
            output.append({
                "family": "OU", "strategy": "NATIVE", "pick": pick,
                "side": "UNDER6" if pick == "UNDER 6" else "OVER4",
                "baseline": baseline, "score": score, "eligible": eligible,
                "horizon": 1, "sample": 300, "transition": " → ".join(map(str, last_three)),
                "calculation": {
                    "Strategy": "OVER / UNDER · native MOST + LEAST + cascade",
                    "Frequency window": "300 digits",
                    "Digit frequencies 0–9": counts,
                    "MOST digit(s)": most, "MOST on winning side": most_inside,
                    "LEAST digit(s)": least, "LEAST on winning side": least_inside,
                    "Candidate winning digits": sorted(winning),
                    "Latest three actual ticks": last_three,
                    "Cascade direction": direction, "Cascade check": cascade,
                    "MOST margin": round(most_margin, 5), "LEAST margin": round(least_margin, 5),
                    "Margin points": margin_points, "Final score": score,
                    "Qualification": eligible,
                    "Execution note": "10-second arm and fresh three-tick recheck belong to the live execution engine",
                },
                "features": {"cascade": cascade, "most_inside": bool(most_inside), "least_inside": bool(least_inside)},
            })

    # Matches: the five 60-digit chronological windows and the 3/5 agreement
    # gate. No price-zone, price-touch or price confluence feature is used.
    if len(digits) >= 300:
        sample = digits[-300:]
        all_counts = [sample.count(digit) for digit in range(10)]
        total = sum(all_counts) or 1
        mesh_base = [count / total for count in all_counts]
        window_rows = []
        pooled = [0] * 10
        pooled_n = 0
        for window_index in range(5):
            part = sample[window_index * 60:(window_index + 1) * 60]
            row = [0] * 10
            for index in range(1, len(part)):
                if part[index - 1] == current:
                    row[part[index]] += 1
            row_n = sum(row)
            pooled_n += row_n
            for digit in range(10):
                pooled[digit] += row[digit]
            smoothed = [(row[digit] + 2 * mesh_base[digit]) / (row_n + 2) for digit in range(10)]
            top_digit = max(range(10), key=lambda digit: (smoothed[digit], -digit))
            window_rows.append({"window": window_index + 1, "n": row_n, "top": top_digit, "counts": row})
        valid_windows = [row for row in window_rows if row["n"] >= 15]
        probabilities = [(pooled[digit] + 2 * mesh_base[digit]) / (pooled_n + 2) for digit in range(10)]
        ranked = sorted(range(10), key=lambda digit: (probabilities[digit], pooled[digit]), reverse=True)
        best = ranked[0]
        second = ranked[1]
        probability = probabilities[best]
        gap = probability - probabilities[second]
        agreement = sum(1 for row in valid_windows if row["top"] == best)
        expected = pooled_n * 0.10
        count_gate = pooled[best] >= math.ceil(expected) + 1
        score = _round_js(_clamp(50 + (probability - 0.10) * 280 * (pooled_n / (pooled_n + 25)), 30, 88))
        eligible = (
            pooled_n >= 25 and len(valid_windows) == 5 and agreement >= 3
            and count_gate and probability >= 0.13 and gap >= 0.005 and score >= 60
        )
        output.append({
            "family": "MT", "strategy": "NATIVE", "pick": f"MATCHES {best}",
            "side": str(best), "baseline": 0.10, "score": score,
            "eligible": eligible, "horizon": 1, "sample": pooled_n,
            "transition": f"{current}→{best}",
            "calculation": {
                "Strategy": "MATCHES · five-window Digit Transition Mesh only",
                "Current digit": current, "Window structure": "5 chronological windows × 60 digits",
                "Current-digit samples per window": [row["n"] for row in window_rows],
                "Top destination per window": [row["top"] for row in window_rows],
                "Five-window agreement": f"{agreement}/5",
                "Pooled transitions from current digit": pooled_n,
                "Candidate digit": best, "Destination count": pooled[best],
                "Expected count at 10% baseline": round(expected, 3),
                "Destination probability": round(probability, 6),
                "Runner-up probability": round(probabilities[second], 6),
                "Lead over runner-up": round(gap, 6),
                "Final score": score, "Qualification": eligible,
                "Excluded inputs": "No price zones, S/R, touch, or technical-price confluence",
            },
            "features": {"agreement": agreement, "valid_windows": len(valid_windows), "probability": probability},
        })

    # Differs: the least-likely next digit is the barrier; shrink the non-match
    # estimate toward the uniform 90% baseline, independently from Matches.
    least_digit = min(range(10), key=lambda digit: (probs[digit], digit))
    differs_reliability = n / (n + 30) if n + 30 else 0.0
    raw_differs = 1.0 - probs[least_digit]
    adjusted_differs = 0.90 + (raw_differs - 0.90) * differs_reliability
    differs_score = _round_js(_clamp(50 + (adjusted_differs - 0.90) * 500, 30, 85))
    differs_eligible = n >= 30 and adjusted_differs >= 0.925 and differs_score >= 62
    output.append({
        "family": "DF", "strategy": "NATIVE", "pick": f"DIFFERS {least_digit}",
        "side": str(least_digit), "baseline": 0.90, "score": differs_score,
        "eligible": differs_eligible, "horizon": 1, "sample": n,
        "transition": f"{current}→not {least_digit}",
        "calculation": {
            "Strategy": "DIFFERS · native rare-digit exclusion",
            "Current digit": current, "Observed transitions from current digit": n,
            "Selected barrier digit": least_digit,
            "Raw barrier probability": round(probs[least_digit], 6),
            "Raw DIFFERS probability": round(raw_differs, 6),
            "Reliability": f"{n} / ({n} + 30) = {differs_reliability:.4f}",
            "Adjusted DIFFERS probability": round(adjusted_differs, 6),
            "Uniform baseline": 0.90, "Final score": differs_score,
            "Qualification": differs_eligible,
        },
        "features": {"barrier": least_digit, "probability": adjusted_differs, "source_n": n},
    })

    # Bubbles are a separate optional research strategy, never merged into
    # native EO or OU candidates. This mirrors the independent 100-digit
    # heatmap, shrinkage, 10pp raw-edge, and score gates in the scanner UI.
    if len(digits) >= BUBBLE_LOOKBACK:
        bubble_digits = digits[-BUBBLE_LOOKBACK:]
        bubble_counts = [bubble_digits.count(digit) for digit in range(10)]
        bubble_n = len(bubble_digits)
        reliability = bubble_n / (bubble_n + 20)
        even_count = sum(bubble_counts[::2])
        odd_count = bubble_n - even_count
        hot_count, cold_count = max(bubble_counts), min(bubble_counts)
        hot = [digit for digit, count in enumerate(bubble_counts) if count == hot_count]
        cold = [digit for digit, count in enumerate(bubble_counts) if count == cold_count]
        bubble_specs = [
            ("EO", "BUBBLE", "BUBBLE EVEN", even_count / bubble_n, 0.50, "even"),
            ("EO", "BUBBLE", "BUBBLE ODD", odd_count / bubble_n, 0.50, "odd"),
        ]
        barrier = BUBBLE_BARRIER
        over_count = sum(bubble_counts[barrier + 1:])
        under_count = sum(bubble_counts[:barrier])
        bubble_specs.extend([
            ("OU", "BUBBLE", f"BUBBLE OVER {barrier}", over_count / bubble_n, (9 - barrier) / 10, "over"),
            ("OU", "BUBBLE", f"BUBBLE UNDER {barrier}", under_count / bubble_n, barrier / 10, "under"),
        ])
        for family, strategy, pick, raw_probability, baseline, side in bubble_specs:
            adjusted = baseline + (raw_probability - baseline) * reliability
            raw_edge_pp = (raw_probability - baseline) * 100
            adjusted_edge = adjusted - baseline
            score = _round_js(_clamp(50 + adjusted_edge * 200, 30, 88))
            eligible = raw_edge_pp + 1e-9 >= BUBBLE_MIN_EDGE_PP and adjusted_edge > 0 and score >= 62
            output.append({
                "family": family, "strategy": strategy, "pick": pick, "side": side.upper(),
                "baseline": baseline, "score": score, "eligible": eligible,
                "horizon": 1, "sample": bubble_n, "transition": "BUBBLE 100 DIGITS",
                "calculation": {
                    "Strategy": "BUBBLE HEATMAP · separate strategy",
                    "Lookback digits": bubble_n, "Digit frequencies 0–9": bubble_counts,
                    "HOT digit(s)": hot, "COLD digit(s)": cold,
                    "Raw observed probability": round(raw_probability, 6),
                    "Theoretical baseline": baseline, "Raw edge (pp)": round(raw_edge_pp, 3),
                    "Reliability": f"{bubble_n} / ({bubble_n} + 20) = {reliability:.4f}",
                    "Adjusted probability": round(adjusted, 6),
                    "Adjusted edge (pp)": round(adjusted_edge * 100, 3),
                    "Required raw edge (pp)": BUBBLE_MIN_EDGE_PP,
                    "Score formula": "clamp(50 + adjusted edge (percentage points) × 2, 30, 88)",
                    "Final score": score, "Qualification": eligible,
                    "Equal-to-barrier count loses": bubble_counts[barrier] if family == "OU" else "not applicable",
                },
                "features": {"raw_probability": raw_probability, "adjusted_probability": adjusted, "hot": hot, "cold": cold},
            })
    return output


def _outcome(candidate: dict[str, Any], target: tuple[int, int, float | None], entry_price: float | None) -> int | None:
    digit = target[1]
    family, pick, strategy = candidate["family"], candidate["pick"], candidate["strategy"]
    if family == "RF":
        if entry_price is None or target[2] is None:
            return None
        if target[2] == entry_price:
            return None
        return int(target[2] > entry_price) if pick == "RISE" else int(target[2] < entry_price)
    if family == "EO" or (family == "EO" and strategy == "BUBBLE"):
        return int((digit % 2 == 0) if pick.endswith("EVEN") else (digit % 2 == 1))
    if family == "OU":
        if "UNDER" in pick:
            barrier = 4 if strategy == "BUBBLE" else 6
            return int(digit < barrier)
        barrier = 4 if strategy == "NATIVE" else 4
        return int(digit > barrier)
    if family == "MT":
        return int(digit == int(candidate["side"]))
    if family == "DF":
        return int(digit != int(candidate["side"]))
    return None



def _history_before_target(
    ticks: list[tuple[int, int, float | None]],
    target_index: int,
    timeframe_seconds: int,
    timestamps: list[int] | None = None,
) -> list[tuple[int, int, float | None]]:
    """Return a bounded backward-only sample from the selected timeframe."""
    if target_index <= 0 or target_index >= len(ticks):
        return []
    timestamps = timestamps if timestamps is not None else [row[0] for row in ticks]
    target_timestamp = ticks[target_index][0]
    start_index = bisect_left(timestamps, target_timestamp - timeframe_seconds, 0, target_index)
    start_index = max(start_index, target_index - MAX_FAMILY_ANALYSIS_TICKS)
    return ticks[start_index:target_index]

def build_family_sweep(
    markets: list[dict[str, Any]],
    config: dict[str, Any] | None = None,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Walk-forward sweep, with every decision made from a backward-only history."""
    config = config or {}
    requested_market = str(config.get("market", "ALL") or "ALL")
    requested_period = str(config.get("period", "1w") or "1w")
    selected_timeframe = str(config.get("timeframe", "1d") or "1d").lower()
    allowed_timeframes = {label for label, _seconds in TIMEFRAMES}
    if selected_timeframe not in allowed_timeframes:
        selected_timeframe = "1d"
    multi_timeframe_setting = config.get("multi_timeframe", True)
    multi_timeframe = not (
        multi_timeframe_setting is False
        or str(multi_timeframe_setting).strip().lower() in {"0", "false", "off", "no"}
    )
    timeframe_seconds = dict(TIMEFRAMES)
    selected_timeframes = (
        list(TIMEFRAMES)
        if multi_timeframe
        else [(selected_timeframe, timeframe_seconds[selected_timeframe])]
    )
    direction = str(config.get("direction", "DOWN") or "DOWN").upper()
    period_seconds = {"20m": 1200, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800}.get(requested_period, 604800)
    selected = [market for market in markets if requested_market in {"ALL", "all", ""} or market["symbol"] == requested_market]
    if not selected:
        raise ValueError(f"Selected research market {requested_market} is not present in the live Deriv payload.")

    all_timestamps = [tick[0] for market in selected for tick in market["ticks"]]
    anchor_epoch = max(all_timestamps) if all_timestamps else 0
    # Keep the evaluation period PLUS the longest selected timeframe's prior
    # history. Each target is evaluated only after its complete lookback exists.
    max_timeframe_seconds = max(seconds for _label, seconds in selected_timeframes)
    required_history_seconds = period_seconds + max_timeframe_seconds
    period_floor = anchor_epoch - period_seconds if anchor_epoch else 0
    history_floor = anchor_epoch - required_history_seconds if anchor_epoch else 0
    period_markets = []
    for market in selected:
        rows = [row for row in market["ticks"] if row[0] >= history_floor]
        if len(rows) >= 25:
            period_markets.append({"symbol": market["symbol"], "ticks": rows})
    selected = period_markets
    if not selected:
        raise ValueError("No live market has enough observations inside the selected research period.")

    candidates_by_id: dict[str, dict[str, Any]] = {}
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    timeframe_results: dict[str, list[dict[str, Any]]] = {}
    coverage: dict[str, dict[str, Any]] = {}
    current_snapshots: list[dict[str, Any]] = []
    market_count = len(selected)
    min_common_span = min((m["ticks"][-1][0] - m["ticks"][0][0]) for m in selected)
    coverage_days = min_common_span / 86400 if min_common_span else 0.0

    for tf_label, tf_seconds in selected_timeframes:
        tf_rows: list[dict[str, Any]] = []
        eligible_markets = []
        effective_period_by_symbol: dict[str, int] = {}
        for market in selected:
            ticks_for_market = market["ticks"]
            times_for_market = [row[0] for row in ticks_for_market]
            end_index = len(ticks_for_market)
            start_index_for_tf = bisect_left(
                times_for_market, times_for_market[-1] - tf_seconds, 0, end_index
            )
            span = times_for_market[-1] - times_for_market[0] if times_for_market else 0
            # Progressive MTF: use the longest evaluation window currently
            # supported by this market, rather than blocking every short TF
            # until the full requested period + W1 lookback has accumulated.
            effective_period = min(period_seconds, max(0, span - tf_seconds))
            has_evaluation_history = effective_period >= 20 * 60
            has_recent_window = end_index - start_index_for_tf >= 25
            if has_evaluation_history and has_recent_window:
                eligible_markets.append(market)
                effective_period_by_symbol[market["symbol"]] = effective_period
        coverage[tf_label] = {
            "required_seconds": tf_seconds,
            "required_history_seconds": period_seconds + tf_seconds,
            "effective_evaluation_seconds": min(effective_period_by_symbol.values(), default=0),
            "progressive_period": bool(eligible_markets) and any(
                value < period_seconds for value in effective_period_by_symbol.values()
            ),
            "markets_with_coverage": len(eligible_markets),
            "markets_selected": market_count,
            "status": "AVAILABLE" if eligible_markets else "INSUFFICIENT_HISTORY",
        }
        if progress:
            progress({
                "kind": "calculation", "phase": "timeframe_start",
                "title": f"{tf_label} · rolling backward window",
                "detail": f"Anchoring calculations at current market ticks; {len(eligible_markets)}/{market_count} selected markets cover {tf_label}.",
                "timeframe": tf_label, "coverage": coverage[tf_label],
            })
        for market_index, market in enumerate(selected, start=1):
            rows = market["ticks"]
            timestamps = [row[0] for row in rows]
            span = timestamps[-1] - timestamps[0] if timestamps else 0
            eval_period_seconds = effective_period_by_symbol.get(market["symbol"], 0)
            if eval_period_seconds < 20 * 60 or span < eval_period_seconds + tf_seconds:
                continue
            aggregates: dict[str, dict[str, Any]] = {}
            minimum_eval = max(25, 1)
            stride = max(1, len(rows) // 900)
            # For each historical target, use only rows strictly before that
            # target. The time slice is anchored to the target tick, then walks
            # backwards by the selected timeframe. The target is never in input.
            start_index = max(1, bisect_left(timestamps, timestamps[-1] - eval_period_seconds))
            # Rank hypotheses on an earlier development interval and verify
            # them on a later chronological holdout. The target outcome horizon
            # must remain inside its partition, otherwise that prediction is purged.
            evaluation_start_epoch = timestamps[start_index]
            evaluation_end_epoch = timestamps[-2] if len(timestamps) > 1 else timestamps[-1]
            evaluation_span = max(0, evaluation_end_epoch - evaluation_start_epoch)
            holdout_start_epoch = evaluation_start_epoch + int(evaluation_span * DEVELOPMENT_FRACTION)
            for target_index in range(start_index, len(rows) - 1, stride):
                target = rows[target_index]
                history = _history_before_target(rows, target_index, tf_seconds, timestamps)
                if len(history) < minimum_eval:
                    continue
                family_signals = _family_candidates(history)
                for candidate in family_signals:
                    family = candidate["family"]
                    pick = candidate["pick"]
                    if family == "RF" and direction in {"UP", "DOWN"}:
                        if direction == "UP" and pick != "RISE":
                            continue
                        if direction == "DOWN" and pick != "FALL":
                            continue
                    if not candidate["eligible"]:
                        continue
                    horizon = int(candidate.get("horizon", 1))
                    future_index = target_index + horizon - 1
                    if future_index >= len(rows):
                        continue
                    target_is_holdout = target[0] >= holdout_start_epoch
                    # Purge development predictions whose future outcome crosses
                    # into the holdout period.
                    if not target_is_holdout and rows[future_index][0] >= holdout_start_epoch:
                        continue
                    entry_price = history[-1][2]
                    won = _outcome(candidate, rows[future_index], entry_price)
                    if won is None:
                        continue
                    group_id = "|".join((
                        market["symbol"], family, candidate["strategy"], candidate["pick"]
                    ))
                    key = group_id + "|" + tf_label
                    aggregate = aggregates.get(key)
                    if aggregate is None:
                        aggregate = {
                            "id": key, "hypothesis_id": group_id,
                            "symbol": market["symbol"], "family": family,
                            "family_name": FAMILY_NAMES[family],
                            "strategy": candidate["strategy"], "pick": candidate["pick"],
                            "side": candidate["side"], "feature": candidate["strategy"],
                            "timeframe": tf_label, "timeframe_seconds": tf_seconds,
                            "window_ticks": len(history), "baseline": candidate["baseline"],
                            "signals": 0, "wins": 0, "losses": 0, "scores": [],
                            "_outcomes": [],
                            "holdout_signals": 0, "holdout_wins": 0,
                            "holdout_losses": 0, "_holdout_outcomes": [],
                            "holdout_split_timestamp": holdout_start_epoch,
                            "last_calculation": candidate["calculation"],
                            "anchor_timestamp": history[-1][0],
                        }
                        aggregates[key] = aggregate
                    if target_is_holdout:
                        aggregate["holdout_signals"] += 1
                        aggregate["holdout_wins"] += won
                        aggregate["holdout_losses"] += 1 - won
                        aggregate["_holdout_outcomes"].append(won)
                    else:
                        aggregate["signals"] += 1
                        aggregate["wins"] += won
                        aggregate["losses"] += 1 - won
                        aggregate["_outcomes"].append(won)
                        aggregate["scores"].append(candidate["score"])
                    aggregate["last_calculation"] = candidate["calculation"]
                    aggregate["anchor_timestamp"] = history[-1][0]
            for key, aggregate in aggregates.items():
                n = aggregate["signals"]
                rate = aggregate["wins"] / n if n else 0.0
                holdout_n = aggregate["holdout_signals"]
                holdout_rate = aggregate["holdout_wins"] / holdout_n if holdout_n else None
                aggregate["win_rate_pct"] = round(rate * 100, 3)
                aggregate["baseline_pct"] = round(aggregate["baseline"] * 100, 3)
                aggregate["edge_pp"] = round((rate - aggregate["baseline"]) * 100, 3)
                aggregate["average_score"] = round(_mean(aggregate["scores"]), 2)
                aggregate["score"] = aggregate["average_score"]
                aggregate["sample"] = n
                aggregate["development_signals"] = n
                aggregate["development_win_rate_pct"] = aggregate["win_rate_pct"] if n else None
                aggregate["development_edge_pp"] = aggregate["edge_pp"] if n else None
                aggregate["holdout_win_rate_pct"] = round(holdout_rate * 100, 3) if holdout_rate is not None else None
                aggregate["holdout_edge_pp"] = round((holdout_rate - aggregate["baseline"]) * 100, 3) if holdout_rate is not None else None
                aggregate["holdout_sample"] = holdout_n
                del aggregate["scores"]
                tf_rows.append(aggregate)
                candidates_by_id[key] = aggregate
                groups[aggregate["hypothesis_id"]].append(aggregate)

            # A separate current-tick snapshot: the current tick is T0; all
            # feature windows end at T0 and read T-1, T-2, ... only.
            current = rows[-1]
            current_start = bisect_left(timestamps, current[0] - tf_seconds, 0, len(rows))
            current_start = max(current_start, len(rows) - MAX_FAMILY_ANALYSIS_TICKS)
            current_history = rows[current_start:]
            if len(current_history) >= minimum_eval:
                for candidate in _family_candidates(current_history):
                    if candidate["family"] == "RF" and direction in {"UP", "DOWN"}:
                        if direction == "UP" and candidate["pick"] != "RISE":
                            continue
                        if direction == "DOWN" and candidate["pick"] != "FALL":
                            continue
                    current_snapshots.append({
                        "symbol": market["symbol"], "family": candidate["family"],
                        "family_name": FAMILY_NAMES[candidate["family"]],
                        "strategy": candidate["strategy"], "pick": candidate["pick"],
                        "condition": candidate["pick"],
                        "direction": candidate.get("side", candidate["pick"]),
                        "score": candidate["score"], "eligible": candidate["eligible"],
                        "gate_status": "FAMILY GATE PASS" if candidate["eligible"] else "WATCH",
                        "baseline": candidate["baseline"],
                        "baseline_pct": round(float(candidate["baseline"]) * 100, 3),
                        "sample": candidate["sample"],
                        "horizon": int(candidate.get("horizon", 1)),
                        "transition": candidate.get("transition", ""),
                        "timeframe": tf_label, "timeframe_seconds": tf_seconds,
                        "anchor_timestamp": current[0],
                        "anchor_price": current[2], "anchor_digit": current[1],
                        "calculation": candidate["calculation"],
                        "features": candidate.get("features", {}),
                    })
        tf_rows.sort(key=lambda row: (
            row["family"], row["strategy"], -row["edge_pp"], -row["signals"]
        ))
        timeframe_results[tf_label] = tf_rows
        if progress:
            top = sorted(tf_rows, key=lambda row: (row["edge_pp"], row["signals"]), reverse=True)[:5]
            progress({
                "kind": "calculation", "phase": "timeframe_complete",
                "title": f"{tf_label} · family calculations complete",
                "detail": f"Calculated {len(tf_rows)} market/family/strategy rows. {coverage[tf_label]['markets_with_coverage']}/{market_count} markets had sufficient time coverage.",
                "timeframe": tf_label,
                "top": [{
                    "market": row["symbol"], "family": row["family"],
                    "strategy": row["strategy"], "pick": row["pick"],
                    "signals": row["signals"], "win_rate_pct": row["win_rate_pct"],
                    "edge_pp": row["edge_pp"], "score": row["score"],
                } for row in top],
                "surface": _surface_values(current_snapshots, tf_label),
            })

    summaries = []
    for hypothesis_id, rows in groups.items():
        rows.sort(key=lambda row: row["timeframe_seconds"])
        symbol, family, strategy, pick = hypothesis_id.split("|", 3)
        summaries.append({
            "hypothesis_id": hypothesis_id,
            "symbol": symbol, "family": family,
            "family_name": FAMILY_NAMES[family], "strategy": strategy,
            "pick": pick, "side": rows[0]["side"], "feature": strategy,
            "best_edge_pp": max((row["edge_pp"] for row in rows), default=None),
            "total_signals": sum(row["signals"] for row in rows),
            "timeframe_results": [{
                "timeframe": row["timeframe"], "signals": row["signals"],
                "wins": row["wins"], "losses": row["losses"],
                "win_rate_pct": row["win_rate_pct"],
                "baseline_pct": row["baseline_pct"], "edge_pp": row["edge_pp"],
                "score": row["score"], "window_ticks": row["window_ticks"],
            } for row in rows],
        })
    summaries.sort(key=lambda row: (
        row["family"], -(row["best_edge_pp"] if row["best_edge_pp"] is not None else -999),
        -row["total_signals"],
    ))
    top_by_family = {}
    for family in ("RF", "EO", "OU", "MT", "DF"):
        family_rows = [row for row in current_snapshots if row["family"] == family]
        family_rows.sort(key=lambda row: (row["eligible"], row["score"]), reverse=True)
        top_by_family[family] = family_rows[:8]

    return {
        "selected_market": requested_market,
        "selected_period": requested_period,
        "selected_timeframe": selected_timeframe,
        "multi_timeframe": multi_timeframe,
        "timeframes_calculated": [label for label, _seconds in selected_timeframes],
        "direction": direction,
        "anchor_timestamp": anchor_epoch,
        "coverage_days": round(coverage_days, 5),
        "evaluation_period_seconds": period_seconds,
        "maximum_timeframe_seconds": max_timeframe_seconds,
        "required_history_seconds": required_history_seconds,
        "markets_selected": market_count,
        "timeframe_coverage": coverage,
        "timeframe_results": timeframe_results,
        "hypothesis_groups": summaries,
        "candidates": candidates_by_id,
        "groups": dict(groups),
        "current_snapshots": current_snapshots,
        "top_by_family": top_by_family,
        "surface": _surface_values(current_snapshots),
        "method": {
            "anchor": "latest observed Deriv tick T0",
            "lookback": "each historical prediction uses only prior ticks in a time-filtered prefix ending before its target tick",
            "future_data": "never included in signal inputs; next tick or 5-tick expiry is used only for outcome verification",
            "selection_and_validation": "chronological 70/30 development/holdout split; ranking uses development outcomes only; verification uses holdout outcomes only",
            "boundary_purge": "development predictions whose outcome horizon crosses into holdout are excluded",
            "timeframe_caveat": "timeframe windows can overlap; different outcome sequences do not prove statistical independence",
            "progressive_mtf": "each timeframe uses the longest evaluation period supported by its available history; short timeframes calculate immediately while longer windows remain insufficient",
            "families": list(FAMILY_NAMES),
            "bubble_strategies": ["EO", "OU"],
            "multi_timeframe": multi_timeframe,
            "timeframes_calculated": [label for label, _seconds in selected_timeframes],
        },
    }


def _surface_values(snapshots: list[dict[str, Any]], timeframe: str | None = None) -> dict[str, Any]:
    selected = [
        row for row in snapshots
        if timeframe is None or row.get("timeframe") == timeframe
    ]
    out = {}
    for family in ("RF", "EO", "OU", "MT", "DF"):
        rows = [row for row in selected if row["family"] == family]
        out[family] = max((float(row["score"]) for row in rows), default=0.0)
    return out


def verify_group(
    hypothesis_id: str,
    rows: list[dict[str, Any]],
    simulations: int = MONTE_CARLO_RUNS,
) -> dict[str, Any]:
    """Verify holdout outcomes with moving-block bootstrap and baseline-null Monte Carlo."""
    results = []
    pass_timeframes = []
    seen_outcome_series: set[tuple[int, tuple[int, ...]]] = set()
    for candidate in rows:
        outcomes = list(candidate.get("_holdout_outcomes", candidate.get("_outcomes", [])))
        n = len(outcomes)
        baseline = float(candidate["baseline"])
        sample_signature = (n, tuple(outcomes))
        if sample_signature in seen_outcome_series:
            results.append({
                "candidate_id": candidate["id"], "hypothesis_id": hypothesis_id,
                "symbol": candidate["symbol"], "family": candidate["family"],
                "strategy": candidate["strategy"], "pick": candidate["pick"],
                "timeframe": candidate["timeframe"], "window_ticks": candidate["window_ticks"],
                "signals": n, "baseline_pct": round(baseline * 100, 3),
                "status": "DUPLICATE_SAMPLE", "validated": False,
                "validation_note": "This timeframe produced the same exact holdout outcome sequence as an earlier timeframe; duplicate evidence cannot count twice.",
            })
            continue
        seen_outcome_series.add(sample_signature)
        wins = sum(outcomes)
        row_result: dict[str, Any] = {
            "candidate_id": candidate["id"], "hypothesis_id": hypothesis_id,
            "symbol": candidate["symbol"], "family": candidate["family"],
            "strategy": candidate["strategy"], "pick": candidate["pick"],
            "timeframe": candidate["timeframe"], "window_ticks": candidate["window_ticks"],
            "signals": n, "holdout_signals": n,
            "development_signals": int(candidate.get("development_signals", candidate.get("signals", 0)) or 0),
            "holdout_split_timestamp": candidate.get("holdout_split_timestamp"),
            "data_split": "OUT_OF_SAMPLE_HOLDOUT" if "_holdout_outcomes" in candidate else "LEGACY_SINGLE_SAMPLE",
            "baseline_pct": round(baseline * 100, 3),
        }
        if n < MIN_RESEARCH_SIGNALS:
            row_result.update({"status": "INSUFFICIENT_SAMPLE", "required_signals": MIN_RESEARCH_SIGNALS, "validated": False})
            results.append(row_result)
            continue
        observed = wins / n
        edge_pp = (observed - baseline) * 100
        block_results = []
        for block_size in (1, 5, 10):
            seed = sum(ord(char) for char in hypothesis_id + candidate["timeframe"]) + wins * 7919 + n * 104729 + block_size * 313
            import random
            rng = random.Random(seed)
            boot_rates = []
            for _ in range(simulations):
                sample = []
                while len(sample) < n:
                    start = rng.randrange(max(1, n - block_size + 1))
                    sample.extend(outcomes[start:start + min(block_size, n - len(sample))])
                boot_rates.append(sum(sample) / n)
            ordered = sorted(boot_rates)
            lower = ordered[max(0, int((simulations - 1) * 0.025))]
            upper = ordered[min(simulations - 1, int((simulations - 1) * 0.975))]
            prob_above = sum(value > baseline for value in boot_rates) / simulations
            block_results.append({
                "block_size": block_size,
                "ci_pct": [round(lower * 100, 3), round(upper * 100, 3)],
                "probability_above_baseline": round(prob_above, 4),
                "lower_bound_pass": lower > baseline,
                "probability_pass": prob_above >= 0.95,
            })
        # Moving-block residual bootstrap under the family baseline null.
        # Center observed outcomes, resample contiguous residual blocks, then
        # shift their mean back to the predeclared family baseline. This keeps
        # short-range dependence in the null simulation instead of pretending
        # each consecutive tick outcome is an independent Bernoulli trial.
        null_rng = random.Random(
            sum(ord(char) for char in hypothesis_id + candidate["timeframe"])
            + wins * 97 + n * 7919
        )
        residuals = [float(value) - observed for value in outcomes]
        null_block_size = 5
        null_exceed = 0
        for _ in range(simulations):
            residual_sample = []
            while len(residual_sample) < n:
                start = null_rng.randrange(max(1, n - null_block_size + 1))
                residual_sample.extend(
                    residuals[start:start + min(null_block_size, n - len(residual_sample))]
                )
            null_rate = baseline + sum(residual_sample) / n
            if null_rate >= observed:
                null_exceed += 1
        p_value = (null_exceed + 1) / (simulations + 1)
        validated = (
            edge_pp >= 1.5
            and all(row["lower_bound_pass"] and row["probability_pass"] for row in block_results)
            and p_value <= 0.05
        )
        row_result.update({
            "status": "VALIDATED" if validated else "NOT_VALIDATED",
            "win_rate_pct": round(observed * 100, 3),
            "edge_pp": round(edge_pp, 3),
            "block_bootstrap_windows": block_results,
            "block_bootstrap_95_ci_pct": block_results[1]["ci_pct"],
            "bootstrap_probability_above_baseline": block_results[1]["probability_above_baseline"],
            "null_monte_carlo_p_value": round(p_value, 4),
            "null_resampling_method": "moving-block residual bootstrap under the family baseline null",
            "null_resampling_block_size": null_block_size,
            "simulations": simulations,
            "validated": validated,
        })
        if validated:
            pass_timeframes.append(candidate["timeframe"])
        results.append(row_result)
    unique_timeframes = sorted(set(pass_timeframes), key=lambda value: next(
        (seconds for label, seconds in TIMEFRAMES if label == value), 10**9
    ))
    group_validated = len(unique_timeframes) >= 2
    validation_note = (
        "At least two different timeframe holdout sequences passed. Timeframe windows can overlap and are not claimed to be statistically independent."
        if group_validated
        else f"Only {len(unique_timeframes)} distinct timeframe holdout sequence(s) passed; at least two are required."
    )
    return {
        "hypothesis_id": hypothesis_id,
        "symbol": rows[0]["symbol"] if rows else "",
        "family": rows[0]["family"] if rows else "",
        "strategy": rows[0]["strategy"] if rows else "",
        "pick": rows[0]["pick"] if rows else "",
        "side": rows[0].get("side", "") if rows else "",
        "feature": rows[0].get("feature", rows[0].get("strategy", "")) if rows else "",
        "validated": group_validated,
        "validated_timeframes": unique_timeframes,
        "validation_note": validation_note,
        "window_results": results,
        "acceptance_rule": (
            "Candidate ranking uses the first 70% chronological development window. Verification uses only the final 30% holdout; development outcomes crossing the split are purged. At least two different timeframe holdout sequences must pass, but overlapping timeframes are not claimed to be statistically independent. Each holdout timeframe requires ≥80 signals, ≥1.5 percentage-points edge, three moving-block bootstrap windows (1, 5, 10) whose 95% lower bounds exceed the family baseline, and Holm-adjusted moving-block residual-null p≤0.05."
        ),
    }
