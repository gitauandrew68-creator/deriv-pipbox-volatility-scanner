import os
import time
import unittest
from unittest.mock import patch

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
    AGENT_MODEL,
    AGENT_PROVIDER,
    public_status,
    _select_native_hypotheses,
    _apply_holm_correction,
    _reflection_for_group,
    _candidate_series,
    _monte_carlo,
    _normalise_payload,
    _prefixes,
    PRIOR_STRENGTH,
    EDGE_TRIGGER,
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

    def test_rolling_candidate_counts_match_prefix_reference_for_both_features(self):
        now = int(time.time())
        ticks = [
            (now - 1200 + i * 2 + i // 17, (i * 7 + i // 5 + (i % 13) * 3) % 10)
            for i in range(600)
        ]
        digits = [row[1] for row in ticks]
        timestamps = [row[0] for row in ticks]
        freq, trans = _prefixes(digits)

        for feature in ("rolling_frequency", "current_digit_transition"):
            for side_name in ("UNDER6", "OVER4"):
                result = _candidate_series(
                    "1HZ10V", ticks, "1m", 120, 90, side_name, feature, freq, trans,
                )
                side = SIDES[side_name]
                winning = side["digits"]
                baseline = float(side["baseline"])
                prior = PRIOR_STRENGTH[feature]
                expected = []
                total_predictions = 0
                for i in range(1, len(ticks)):
                    cutoff = timestamps[i] - 120
                    time_left = 0
                    while time_left < i and timestamps[time_left] < cutoff:
                        time_left += 1
                    start = max(time_left, i - 90)
                    history_n = i - start
                    if history_n < 25:
                        continue
                    total_predictions += 1
                    if feature == "rolling_frequency":
                        observed_wins = sum(freq[d][i] - freq[d][start] for d in winning)
                        sample_n = history_n
                    else:
                        current = digits[i - 1]
                        row = trans[current]
                        transition_n = sum(row[d][i] - row[d][start + 1] for d in range(10))
                        observed_wins = sum(row[d][i] - row[d][start + 1] for d in winning)
                        sample_n = transition_n
                        if sample_n < 12:
                            continue
                    adjusted = (observed_wins + prior * baseline) / (sample_n + prior)
                    if adjusted < baseline + EDGE_TRIGGER:
                        continue
                    expected.append(int(digits[i] in winning))

                self.assertEqual(result["prediction_observations"], total_predictions)
                self.assertEqual(result["_outcomes"], expected)
                self.assertEqual(result["signals"], len(expected))
                self.assertEqual(result["wins"], sum(expected))

    def test_production_timeframe_sweep_does_not_allocate_dense_prefixes(self):
        now = int(time.time())
        ticks = [
            (now - 2400 + i * 2, (i * 7 + i // 9) % 10)
            for i in range(1201)
        ]
        with patch("quantlab_agent._prefixes", side_effect=AssertionError("dense prefix tensor was used")):
            candidates, _ = _sweep_timeframe(
                [{"symbol": "1HZ10V", "ticks": ticks}], "1m", 60,
            )
        self.assertTrue(candidates)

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


    def test_native_status_is_available_without_external_api_key(self):
        with patch.dict(os.environ, {}, clear=True):
            status = public_status()
        self.assertTrue(status["configured"])
        self.assertTrue(status["available"])
        self.assertEqual(status["provider"], AGENT_PROVIDER)
        self.assertEqual(status["provider"], "PIPBOX Native")
        self.assertEqual(status["model"], AGENT_MODEL)
        self.assertEqual(status["agent"], "Observe · Plan · Calculate · Critique · Verify · Reflect")

    def test_native_planner_selects_each_family_and_keeps_bubble_separate(self):
        summaries = []
        groups = {}
        for family, strategy, pick in (
            ("RF", "NATIVE", "RISE"),
            ("EO", "NATIVE", "EVEN"),
            ("OU", "NATIVE", "UNDER6"),
            ("MT", "NATIVE", "MATCH2"),
            ("DF", "NATIVE", "BARRIER7"),
            ("EO", "BUBBLE", "EVEN"),
            ("OU", "BUBBLE", "OVER4"),
        ):
            hypothesis_id = f"1HZ10V|{family}|{strategy}|{pick}"
            groups[hypothesis_id] = [{"hypothesis_id": hypothesis_id}]
            summaries.append({
                "hypothesis_id": hypothesis_id, "symbol": "1HZ10V",
                "family": family, "strategy": strategy, "pick": pick,
                "best_edge_pp": 4.0, "total_signals": 200,
                "timeframe_results": [
                    {"timeframe": "1m", "signals": 120, "edge_pp": 4.0},
                    {"timeframe": "5m", "signals": 100, "edge_pp": 2.0},
                ],
            })
        selected = _select_native_hypotheses({
            "hypothesis_groups": summaries, "groups": groups,
        })
        found = {(row["family"], row["strategy"]) for row in selected}
        self.assertEqual(found, {
            ("RF", "NATIVE"), ("EO", "NATIVE"), ("OU", "NATIVE"),
            ("MT", "NATIVE"), ("DF", "NATIVE"),
            ("EO", "BUBBLE"), ("OU", "BUBBLE"),
        })
        self.assertTrue(all(row["development_signals"] == 220 for row in selected))
        self.assertTrue(all("holdout has not been inspected" in row["selection_reason"] for row in selected))

    def test_holm_correction_controls_run_wide_false_positives(self):
        accepted = [
            {"timeframe": "1m", "status": "VALIDATED", "validated": True, "null_monte_carlo_p_value": 0.0001},
            {"timeframe": "5m", "status": "VALIDATED", "validated": True, "null_monte_carlo_p_value": 0.0002},
        ]
        rejected = [
            {"timeframe": "15m", "status": "VALIDATED", "validated": True, "null_monte_carlo_p_value": 0.030},
            {"timeframe": "1h", "status": "VALIDATED", "validated": True, "null_monte_carlo_p_value": 0.040},
        ]
        groups = [
            {"hypothesis_id": "strong", "family": "RF", "window_results": accepted, "validated": True},
            {"hypothesis_id": "weak", "family": "EO", "window_results": rejected, "validated": True},
        ]
        result = _apply_holm_correction(groups, alpha=0.05)
        self.assertEqual(result["tests"], 4)
        self.assertEqual(result["method"], "Holm-Bonferroni step-down family-wise error correction")
        self.assertTrue(accepted[0]["multiple_testing_pass"])
        self.assertAlmostEqual(accepted[0]["holm_adjusted_p_value"], 0.0004)
        self.assertTrue(accepted[1]["multiple_testing_pass"])
        self.assertFalse(rejected[0]["multiple_testing_pass"])
        self.assertFalse(rejected[1]["multiple_testing_pass"])
        self.assertTrue(groups[0]["validated"])
        self.assertEqual(groups[0]["validated_timeframes"], ["1m", "5m"])
        self.assertIn("not claimed to be statistically independent", groups[0]["validation_note"])
        self.assertFalse(groups[1]["validated"])

    def test_build_family_sweep_separates_development_and_holdout_chronologically(self):
        now = int(time.time())
        ticks = [
            (now - 1400 + index, 2, 100.0 + index * 0.001)
            for index in range(1401)
        ]

        def fixed_even_candidate(_history):
            return [{
                "family": "EO", "strategy": "NATIVE", "pick": "EVEN",
                "side": "EVEN", "baseline": 0.50, "score": 80,
                "eligible": True, "horizon": 1, "sample": 60,
                "transition": "2→EVEN", "calculation": {"probability": 1.0},
                "features": {},
            }]

        market = {"symbol": "1HZ10V", "ticks": ticks}
        with patch("quantlab_research._family_candidates", side_effect=fixed_even_candidate):
            sweep = build_family_sweep([market], {
                "market": "1HZ10V", "period": "20m",
                "timeframe": "1m", "multi_timeframe": False,
            })
        group = sweep["groups"]["1HZ10V|EO|NATIVE|EVEN"]
        self.assertEqual(len(group), 1)
        candidate = group[0]
        development = candidate["development_signals"]
        holdout = candidate["holdout_sample"]
        total = development + holdout
        self.assertGreater(development, 0)
        self.assertGreater(holdout, 0)
        self.assertGreater(candidate["holdout_split_timestamp"], ticks[0][0])
        self.assertGreaterEqual(development / total, 0.65)
        self.assertLessEqual(development / total, 0.75)
        verification = verify_group(candidate["hypothesis_id"], group, simulations=100)
        window = verification["window_results"][0]
        self.assertEqual(window["data_split"], "OUT_OF_SAMPLE_HOLDOUT")
        self.assertEqual(window["signals"], holdout)
        self.assertEqual(window["development_signals"], development)
        self.assertEqual(window["null_resampling_block_size"], 5)
        self.assertIn("moving-block residual bootstrap", window["null_resampling_method"])

    def test_holdout_null_monte_carlo_uses_serial_residual_blocks(self):
        candidate = {
            "id": "1HZ10V|RF|NATIVE|RISE|1m",
            "hypothesis_id": "1HZ10V|RF|NATIVE|RISE",
            "symbol": "1HZ10V", "family": "RF",
            "strategy": "NATIVE", "pick": "RISE",
            "side": "RISE", "feature": "NATIVE",
            "timeframe": "1m", "window_ticks": 120,
            "baseline": 0.50, "development_signals": 120,
            "signals": 120, "_outcomes": [1] * 120,
            "_holdout_outcomes": [1] * 850 + [0] * 150,
        }
        result = verify_group(
            candidate["hypothesis_id"], [candidate], simulations=200
        )
        window = result["window_results"][0]
        self.assertTrue(window["validated"], window)
        self.assertEqual(window["null_resampling_block_size"], 5)
        self.assertIn("moving-block residual bootstrap", window["null_resampling_method"])
        self.assertLessEqual(window["null_monte_carlo_p_value"], 0.05)

    def test_native_agent_run_finishes_research_only_without_execution(self):
        from quantlab_agent import QuantLabAgent

        now = int(time.time())
        ticks = [
            [now - 1300 + index * 10, index % 10, 100.0 + index * 0.001]
            for index in range(131)
        ]
        empty_family_sweep = {
            "selected_market": "1HZ10V",
            "selected_period": "20m",
            "selected_timeframe": "1m",
            "multi_timeframe": False,
            "timeframes_calculated": ["1m"],
            "direction": "DOWN",
            "anchor_timestamp": now,
            "coverage_days": 0.02,
            "markets_selected": 1,
            "timeframe_coverage": {
                "1m": {"markets_with_coverage": 1, "markets_selected": 1, "status": "AVAILABLE"}
            },
            "hypothesis_groups": [],
            "groups": {},
            "timeframe_results": {"1m": []},
            "current_snapshots": [],
            "top_by_family": {family: [] for family in ("RF", "EO", "OU", "MT", "DF")},
            "surface": {family: 0 for family in ("RF", "EO", "OU", "MT", "DF")},
            "method": {"selection_and_validation": "70/30 chronological"},
        }
        events = []
        with patch("quantlab_agent.build_family_sweep", return_value=empty_family_sweep):
            result = QuantLabAgent().run({
                "config": {
                    "market": "1HZ10V", "period": "20m",
                    "timeframe": "1m", "multi_timeframe": False,
                    "direction": "DOWN",
                },
                "markets": [{"symbol": "1HZ10V", "ticks": ticks}],
            }, event_sink=events.append)
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "PIPBOX Native")
        self.assertTrue(result["research_only"])
        self.assertFalse(result["execution_touched"])
        self.assertEqual(result["selected_hypotheses"], [])
        self.assertEqual(result["multiple_testing"]["tests"], 0)
        phases = {row.get("phase") for row in events}
        self.assertIn("observe", phases)
        self.assertIn("plan", phases)
        self.assertIn("family_sweep_start", phases)
        self.assertIn("summary", phases)
        self.assertIn("complete", phases)

    def test_native_agent_reviews_prior_memory_without_changing_rules(self):
        from quantlab_agent import QuantLabAgent

        now = int(time.time())
        hypothesis_id = "1HZ10V|RF|NATIVE|RISE"
        ticks = [
            [now - 1300 + index * 10, index % 10, 100.0 + index * 0.001]
            for index in range(131)
        ]
        fake_sweep = {
            "selected_market": "1HZ10V", "selected_period": "20m",
            "selected_timeframe": "1m", "multi_timeframe": False,
            "timeframes_calculated": ["1m"], "direction": "DOWN",
            "anchor_timestamp": now, "coverage_days": 0.02,
            "markets_selected": 1, "timeframe_coverage": {
                "1m": {"markets_with_coverage": 1, "markets_selected": 1, "status": "AVAILABLE"}
            },
            "hypothesis_groups": [{
                "hypothesis_id": hypothesis_id, "symbol": "1HZ10V",
                "family": "RF", "strategy": "NATIVE", "pick": "RISE",
                "timeframe_results": [{
                    "timeframe": "1m", "signals": 120, "edge_pp": 3.0,
                }],
            }],
            "groups": {hypothesis_id: [{"hypothesis_id": hypothesis_id}]},
            "timeframe_results": {"1m": []}, "current_snapshots": [],
            "top_by_family": {family: [] for family in ("RF", "EO", "OU", "MT", "DF")},
            "surface": {family: 0 for family in ("RF", "EO", "OU", "MT", "DF")},
            "method": {"selection_and_validation": "70/30 chronological"},
        }
        fake_verification = {
            "hypothesis_id": hypothesis_id, "symbol": "1HZ10V",
            "family": "RF", "strategy": "NATIVE", "pick": "RISE",
            "validated": False, "validated_timeframes": [],
            "validation_note": "Holdout validation did not pass.",
            "window_results": [{
                "timeframe": "1m", "status": "INSUFFICIENT_SAMPLE",
                "signals": 12, "required_signals": 80,
                "null_monte_carlo_p_value": None,
            }],
        }
        previous_note = {
            "hypothesis_id": hypothesis_id, "symbol": "1HZ10V",
            "family": "RF", "strategy": "NATIVE", "pick": "RISE",
            "validated": False, "lessons": ["Previous run failed the holdout sample gate."],
        }
        events = []
        with patch("quantlab_agent.build_family_sweep", return_value=fake_sweep):
            with patch("quantlab_agent.verify_group", return_value=fake_verification):
                result = QuantLabAgent().run({
                    "config": {
                        "market": "1HZ10V", "period": "20m",
                        "timeframe": "1m", "multi_timeframe": False,
                        "direction": "DOWN",
                    },
                    "markets": [{"symbol": "1HZ10V", "ticks": ticks}],
                    "shared_memory": [previous_note],
                }, event_sink=events.append)
        memory_event = next(row for row in events if row.get("phase") == "memory_review")
        selected_event = next(row for row in events if row.get("phase") == "hypothesis_selected")
        self.assertEqual(memory_event["memory_count"], 1)
        self.assertIn("Previous run failed the holdout sample gate", selected_event["detail"])
        self.assertEqual(selected_event["prior_memory_notes"], 1)
        self.assertFalse(result["verified_hypotheses"][0]["validated"])
        self.assertTrue(result["research_only"])
        self.assertFalse(result["execution_touched"])

    def test_verification_uses_holdout_not_development_outcomes(self):
        candidate = {
            "id": "1HZ10V|RF|NATIVE|RISE|1m",
            "hypothesis_id": "1HZ10V|RF|NATIVE|RISE",
            "symbol": "1HZ10V", "family": "RF",
            "strategy": "NATIVE", "pick": "RISE",
            "side": "RISE", "feature": "NATIVE",
            "timeframe": "1m", "window_ticks": 120,
            "baseline": 0.50,
            "signals": 120, "development_signals": 120,
            "_outcomes": [1] * 120,
            "holdout_signals": 79,
            "_holdout_outcomes": [1] * 79,
            "holdout_split_timestamp": 1_800_000_100,
        }
        result = verify_group(
            candidate["hypothesis_id"], [candidate], simulations=100
        )
        row = result["window_results"][0]
        self.assertEqual(row["data_split"], "OUT_OF_SAMPLE_HOLDOUT")
        self.assertEqual(row["signals"], 79)
        self.assertEqual(row["development_signals"], 120)
        self.assertEqual(row["status"], "INSUFFICIENT_SAMPLE")
        self.assertFalse(result["validated"])

    def test_reflexion_returns_specific_holdout_rejection_lesson(self):
        lessons = _reflection_for_group({
            "validated": False,
            "window_results": [{
                "timeframe": "5m", "status": "INSUFFICIENT_SAMPLE",
                "signals": 23, "required_signals": 80,
            }],
        })
        self.assertTrue(any("holdout sample 23" in row for row in lessons))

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
