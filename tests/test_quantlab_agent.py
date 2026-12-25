import json
import os
import time
import unittest
from unittest.mock import MagicMock, patch

from quantlab_research import (
    _family_candidates,
    _history_before_target,
    build_family_sweep,
    verify_group,
)

from quantlab_agent import (
    MIN_SIGNALS,
    SIDES,
    TIMEFRAMES,
    WINDOWS,
    MIMO_MODEL,
    MIMO_URL,
    _mimo_call,
    _candidate_series,
    _monte_carlo,
    _normalise_payload,
    _prefixes,
    _profile,
    _sweep,
    _sweep_timeframe,
)


class QuantLabResearchTests(unittest.TestCase):
    def test_under_and_over_contract_baselines_are_correct(self):
        self.assertEqual(SIDES["UNDER6"]["digits"], (0, 1, 2, 3, 4, 5))
        self.assertAlmostEqual(SIDES["UNDER6"]["baseline"], 0.60)
        self.assertEqual(SIDES["OVER4"]["digits"], (5, 6, 7, 8, 9))
        self.assertAlmostEqual(SIDES["OVER4"]["baseline"], 0.50)

    def test_transition_prefix_excludes_the_unseen_target_tick(self):
        digits = [1, 2, 1, 3, 1, 9]
        _, transition_prefix = _prefixes(digits)
        target_index = 5
        start = 0
        current_digit = digits[target_index - 1]
        row = transition_prefix[current_digit]
        observed = sum(row[d][target_index] - row[d][start + 1] for d in range(10))
        under_wins = sum(row[d][target_index] - row[d][start + 1] for d in SIDES["UNDER6"]["digits"])
        self.assertEqual(observed, 2)  # 1→2 and 1→3; not the unseen 1→9 target.
        self.assertEqual(under_wins, 2)

    def test_changing_final_target_does_not_change_its_own_signal_gate(self):
        digits_a = [i % 6 for i in range(121)]
        digits_b = list(digits_a)
        digits_b[-1] = 9
        timestamps = [1_800_000_000 + i for i in range(len(digits_a))]
        freq_a, trans_a = _prefixes(digits_a)
        freq_b, trans_b = _prefixes(digits_b)

        def candidate(digits, freq, trans):
            return _candidate_series(
                "1HZ10V", list(zip(timestamps, digits)), "5m", 300, 60,
                "UNDER6", "rolling_frequency", freq, trans,
            )

        result_a = candidate(digits_a, freq_a, trans_a)
        result_b = candidate(digits_b, freq_b, trans_b)
        self.assertGreater(result_a["signals"], 80)
        self.assertEqual(result_a["signals"], result_b["signals"])
        self.assertEqual(result_a["wins"], result_b["wins"] + 1)

    def test_monte_carlo_rejects_insufficient_sample(self):
        result = _monte_carlo({
            "id": "small-sample",
            "baseline": 0.60,
            "_outcomes": [1] * (MIN_SIGNALS - 1),
        })
        self.assertEqual(result["status"], "INSUFFICIENT_SAMPLE")
        self.assertFalse(result.get("validated", False))

    def test_monte_carlo_accepts_a_clear_repeatable_edge(self):
        result = _monte_carlo({
            "id": "strong-under-edge",
            "symbol": "1HZ10V",
            "side": "UNDER6",
            "feature": "rolling_frequency",
            "timeframe": "5m",
            "window_ticks": 120,
            "baseline": 0.60,
            "_outcomes": [1] * 850 + [0] * 150,
        })
        self.assertTrue(result["validated"], result)
        self.assertGreater(result["block_bootstrap_95_ci_pct"][0], 60.0)
        self.assertLessEqual(result["null_monte_carlo_p_value"], 0.05)

    def test_monte_carlo_rejects_no_edge(self):
        result = _monte_carlo({
            "id": "no-under-edge",
            "symbol": "1HZ10V",
            "side": "UNDER6",
            "feature": "rolling_frequency",
            "timeframe": "5m",
            "window_ticks": 120,
            "baseline": 0.60,
            "_outcomes": [1] * 500 + [0] * 500,
        })
        self.assertFalse(result["validated"])

    def test_stale_live_ticks_are_rejected(self):
        now = int(time.time())
        payload = {
            "markets": [{
                "symbol": "1HZ10V",
                "ticks": [[now - 180, i % 10] for i in range(120)],
            }]
        }
        with self.assertRaises(ValueError):
            _normalise_payload(payload)

    def test_unsupported_markets_are_rejected(self):
        now = int(time.time())
        payload = {
            "markets": [{
                "symbol": "BOOM1000",
                "ticks": [[now - 1200 + i * 10, i % 10] for i in range(120)],
            }]
        }
        with self.assertRaises(ValueError):
            _normalise_payload(payload)

    def test_twenty_minute_live_gate(self):
        now = int(time.time())
        digits = [[now - 1300 + i * 10, i % 10] for i in range(131)]
        markets = _normalise_payload({"markets": [{"symbol": "1HZ10V", "ticks": digits}]})
        profile = _profile(markets)
        self.assertTrue(profile["sweep_ready"])
        self.assertEqual(profile["markets_passing_20m_gate"], 1)

    def test_quantlab_payload_keeps_more_than_3600_ticks(self):
        now = int(time.time())
        count = 5000
        ticks = [
            [now - 1300 + int(i * 1300 / (count - 1)), i % 10, 100.0 + i * 0.001]
            for i in range(count)
        ]
        markets = _normalise_payload({"markets": [{"symbol": "1HZ10V", "ticks": ticks}]})
        self.assertEqual(len(markets[0]["ticks"]), count)
        self.assertGreaterEqual(markets[0]["ticks"][-1][0] - markets[0]["ticks"][0][0], 1200)

    def test_sweep_dimensions_are_the_intended_quant_lab_grid(self):
        self.assertEqual(tuple(label for label, _ in TIMEFRAMES), ("1m", "5m", "15m"))
        self.assertEqual(WINDOWS, (60, 120, 300))

    def test_each_timeframe_is_swept_in_its_own_candidate_set(self):
        now = int(time.time())
        ticks = [(now - 1400 + i, (i * 7 + i // 11) % 10) for i in range(1401)]
        market = {"symbol": "1HZ10V", "ticks": ticks}
        combined, by_id = _sweep([market])
        self.assertEqual(len(combined), len(TIMEFRAMES) * len(WINDOWS) * len(SIDES) * 2)
        self.assertEqual(len(by_id), len(combined))
        for label, seconds in TIMEFRAMES:
            timeframe_rows, timeframe_by_id = _sweep_timeframe([market], label, seconds)
            self.assertEqual(len(timeframe_rows), len(WINDOWS) * len(SIDES) * 2)
            self.assertEqual(len(timeframe_by_id), len(timeframe_rows))
            self.assertTrue(all(row["timeframe"] == label for row in timeframe_rows))
            self.assertTrue(all(f"|{label}|" in key for key in timeframe_by_id))
        self.assertEqual({row["timeframe"] for row in combined}, {label for label, _ in TIMEFRAMES})


    def test_mimo_status_uses_xiaomi_provider_and_model(self):
        with patch.dict(os.environ, {"MIMO_API_KEY": "test-key"}, clear=False):
            from quantlab_agent import public_status
            status = public_status()
        self.assertTrue(status["configured"])
        self.assertEqual(status["provider"], "Xiaomi MiMo")
        self.assertEqual(status["model"], MIMO_MODEL)

    def test_mimo_call_uses_official_endpoint_tool_calls_and_reasoning_context(self):
        tool_call = {
            "id": "call_1",
            "type": "function",
            "function": {"name": "profile_live_deriv_data", "arguments": "{}"},
        }
        response_message = {
            "role": "assistant",
            "content": None,
            "reasoning_content": "Review the supplied live sample before selecting a tool.",
            "tool_calls": [tool_call],
        }
        response_payload = {"choices": [{"message": response_message}]}
        fake_response = MagicMock()
        fake_response.__enter__.return_value.read.return_value = json.dumps(response_payload).encode("utf-8")
        tool_schema = [{"type": "function", "function": {"name": "profile_live_deriv_data", "parameters": {"type": "object", "properties": {}}}}]
        prior_messages = [
            {"role": "user", "content": "profile this sample"},
            {"role": "assistant", "content": None, "reasoning_content": "Previous reasoning context.", "tool_calls": [tool_call]},
            {"role": "tool", "tool_call_id": "call_1", "content": json.dumps({"ok": True})},
        ]
        with patch.dict(os.environ, {"MIMO_API_KEY": "test-key"}, clear=False):
            with patch("quantlab_agent.urllib.request.urlopen", return_value=fake_response) as mocked:
                message = _mimo_call(prior_messages, tool_schema)
        request = mocked.call_args.args[0]
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(request.full_url, MIMO_URL)
        self.assertEqual(request.get_header("Api-key"), "test-key")
        self.assertEqual(body["model"], MIMO_MODEL)
        self.assertEqual(body["thinking"], {"type": "enabled"})
        self.assertEqual(body["max_completion_tokens"], 4096)
        self.assertNotIn("temperature", body)
        self.assertEqual(body["tools"], tool_schema)
        self.assertEqual(body["tool_choice"], "auto")
        self.assertEqual(body["messages"][1]["reasoning_content"], "Previous reasoning context.")
        self.assertEqual(message["reasoning_content"], response_message["reasoning_content"])
        self.assertEqual(message["tool_calls"], [tool_call])


    def test_target_history_is_strictly_backward_looking(self):
        ticks = [
            (1_800_000_000 + i, i % 10, 100.0 + i)
            for i in range(400)
        ]
        target_index = 350
        history = _history_before_target(ticks, target_index, 300)
        self.assertTrue(history)
        self.assertLess(history[-1][0], ticks[target_index][0])
        self.assertNotIn(ticks[target_index], history)
        self.assertGreaterEqual(history[0][0], ticks[target_index][0] - 300)

    def test_all_five_native_families_and_separate_bubbles_are_calculated(self):
        ticks = []
        now = int(time.time())
        for i in range(400):
            digit = (i * 7 + (i // 3) * 2 + i // 17) % 10
            price = 100.0 + (i * 0.013) + ((i % 9) - 4) * 0.025
            ticks.append((now - 399 + i, digit, price))
        candidates = _family_candidates(ticks)
        native_families = {row["family"] for row in candidates if row["strategy"] == "NATIVE"}
        self.assertEqual(native_families, {"RF", "EO", "OU", "MT", "DF"})
        bubble_rows = [row for row in candidates if row["strategy"] == "BUBBLE"]
        self.assertTrue(bubble_rows)
        self.assertTrue(all(row["family"] in {"EO", "OU"} for row in bubble_rows))
        self.assertTrue(any(row["family"] == "MT" for row in candidates))

    def test_matches_mesh_is_independent_of_price_inputs(self):
        now = int(time.time())
        digits = [(i * 7 + i // 3 + i // 11) % 10 for i in range(360)]
        first = [(now - 359 + i, digit, 100.0 + i * 0.01) for i, digit in enumerate(digits)]
        second = [(now - 359 + i, digit, 9000.0 - i * 0.07) for i, digit in enumerate(digits)]
        first_match = next(row for row in _family_candidates(first) if row["family"] == "MT")
        second_match = next(row for row in _family_candidates(second) if row["family"] == "MT")
        self.assertEqual(first_match["pick"], second_match["pick"])
        self.assertEqual(first_match["score"], second_match["score"])
        self.assertEqual(first_match["calculation"], second_match["calculation"])
        self.assertIn("five-window Digit Transition Mesh only", first_match["calculation"]["Strategy"])
        self.assertIn("No price zones", first_match["calculation"]["Excluded inputs"])

    def test_seven_timeframes_are_anchored_at_latest_tick(self):
        now = int(time.time())
        count = 3600
        # A one-week evaluation period plus a one-week W1 lookback needs 14 days.
        span = 14 * 86400
        ticks = []
        for i in range(count):
            timestamp = now - span + int(i * span / (count - 1))
            digit = (i * 7 + i // 13 + i // 37) % 10
            price = 100.0 + i * 0.0005 + ((i % 11) - 5) * 0.001
            ticks.append((timestamp, digit, price))
        result = build_family_sweep(
            [{"symbol": "1HZ10V", "ticks": ticks}],
            {"market": "ALL", "period": "1w", "timeframe": "1d", "direction": "DOWN"},
        )
        self.assertEqual(result["anchor_timestamp"], ticks[-1][0])
        self.assertEqual(result["required_history_seconds"], 14 * 86400)
        self.assertTrue(result["multi_timeframe"])
        self.assertEqual(
            set(result["timeframe_results"]),
            {"1m", "5m", "15m", "1h", "4h", "1d", "1w"},
        )
        self.assertEqual(result["timeframes_calculated"], ["1m", "5m", "15m", "1h", "4h", "1d", "1w"])
        self.assertEqual(result["method"]["anchor"], "latest observed Deriv tick T0")
        self.assertIn("only prior ticks", result["method"]["lookback"])
        self.assertTrue(result["current_snapshots"])
        candidate = result["current_snapshots"][0]
        for field in ("pick", "condition", "strategy", "horizon", "sample", "timeframe", "calculation", "gate_status"):
            self.assertIn(field, candidate)

    def test_selected_timeframe_requires_period_plus_timeframe_history(self):
        now = int(time.time())
        period_seconds = 20 * 60
        timeframe_seconds = 60 * 60
        required = period_seconds + timeframe_seconds
        full_ticks = [
            (now - required + i, (i * 7 + i // 11) % 10, 100.0 + i * 0.001)
            for i in range(required + 1)
        ]
        result = build_family_sweep(
            [{"symbol": "1HZ10V", "ticks": full_ticks}],
            {
                "market": "1HZ10V", "period": "20m", "timeframe": "1h",
                "direction": "DOWN", "multi_timeframe": False,
            },
        )
        self.assertEqual(result["required_history_seconds"], required)
        self.assertEqual(result["timeframe_coverage"]["1h"]["status"], "AVAILABLE")
        self.assertEqual(result["timeframe_coverage"]["1h"]["markets_with_coverage"], 1)
        self.assertEqual(result["timeframes_calculated"], ["1h"])

        short_ticks = full_ticks[-3601:]
        short = build_family_sweep(
            [{"symbol": "1HZ10V", "ticks": short_ticks}],
            {
                "market": "1HZ10V", "period": "20m", "timeframe": "1h",
                "direction": "DOWN", "multi_timeframe": False,
            },
        )
        self.assertEqual(short["timeframe_coverage"]["1h"]["status"], "INSUFFICIENT_HISTORY")
        self.assertEqual(short["timeframe_coverage"]["1h"]["markets_with_coverage"], 0)

    def test_focus_only_mode_is_adjustable_without_running_all_timeframes(self):
        now = int(time.time())
        ticks = [
            (now - 1799 + i, (i * 7 + i // 11) % 10, 100.0 + i * 0.001)
            for i in range(1800)
        ]
        result = build_family_sweep(
            [{"symbol": "1HZ10V", "ticks": ticks}],
            {
                "market": "ALL", "period": "1h", "timeframe": "5m",
                "direction": "DOWN", "multi_timeframe": False,
            },
        )
        self.assertFalse(result["multi_timeframe"])
        self.assertEqual(result["selected_timeframe"], "5m")
        self.assertEqual(result["timeframes_calculated"], ["5m"])
        self.assertEqual(set(result["timeframe_results"]), {"5m"})
        self.assertFalse(result["method"]["multi_timeframe"])

    def test_one_timeframe_cannot_claim_independent_multitimeframe_validation(self):
        candidate = {
            "id": "single|RF|NATIVE|RISE|5m",
            "symbol": "1HZ10V",
            "family": "RF",
            "strategy": "NATIVE",
            "pick": "RISE",
            "timeframe": "5m",
            "window_ticks": 120,
            "baseline": 0.50,
            "side": "RISE",
            "feature": "NATIVE",
            "_outcomes": [1] * 100,
        }
        result = verify_group("single|RF|NATIVE|RISE", [candidate], simulations=100)
        self.assertTrue(result["window_results"][0]["validated"])
        self.assertFalse(result["validated"])
        self.assertEqual(result["validated_timeframes"], ["5m"])
        self.assertIn("at least two", result["validation_note"])

    def test_identical_outcome_sequences_cannot_count_as_two_timeframes(self):
        base = {
            "symbol": "1HZ10V",
            "family": "RF",
            "strategy": "NATIVE",
            "pick": "RISE",
            "window_ticks": 120,
            "baseline": 0.50,
            "side": "RISE",
            "feature": "NATIVE",
            "_outcomes": [1] * 100,
        }
        first = {**base, "id": "same|RF|NATIVE|RISE|1m", "timeframe": "1m"}
        duplicate = {**base, "id": "same|RF|NATIVE|RISE|5m", "timeframe": "5m"}
        result = verify_group("same|RF|NATIVE|RISE", [first, duplicate], simulations=100)
        self.assertTrue(result["window_results"][0]["validated"])
        self.assertEqual(result["window_results"][1]["status"], "DUPLICATE_SAMPLE")
        self.assertFalse(result["window_results"][1]["validated"])
        self.assertFalse(result["validated"])
        self.assertEqual(result["validated_timeframes"], ["1m"])
        self.assertIn("distinct", result["validation_note"])

    def test_verification_rejects_small_sample_for_family_hypothesis(self):
        group = [{
            "id": "small|RF|NATIVE|RISE|1m",
            "hypothesis_id": "small|RF|NATIVE|RISE",
            "symbol": "1HZ10V",
            "family": "RF",
            "strategy": "NATIVE",
            "pick": "RISE",
            "timeframe": "1m",
            "window_ticks": 60,
            "baseline": 0.5,
            "_outcomes": [1] * 79,
        }]
        result = verify_group("small|RF|NATIVE|RISE", group, simulations=50)
        self.assertFalse(result["validated"])
        self.assertEqual(result["window_results"][0]["status"], "INSUFFICIENT_SAMPLE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
