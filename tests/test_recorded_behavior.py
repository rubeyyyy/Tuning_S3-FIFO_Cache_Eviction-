"""Lock recorded measurements. These tests do not run the simulator."""
import json
import os
import subprocess
import sys
import unittest
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from run_baseline import ALGORITHMS, TRACE, parse_summary  # noqa: E402
from run_task2 import TRACE_DIR, parse_summary as parse_task2_summary  # noqa: E402
from run_task3 import parse_s3fifo_summary as parse_task3_summary  # noqa: E402
from run_task4 import parse_s3fifo_summary, read_csv  # noqa: E402
from task4_development import best_configuration  # noqa: E402
from task4_selector import FEATURES, choose  # noqa: E402


def rows(path):
    return read_csv(ROOT / path)


def summary_text(relative):
    return (ROOT / relative).read_text()


class RecordedResults(unittest.TestCase):
    def test_import_leaves_the_working_directory_unchanged(self):
        probe = subprocess.run(
            [sys.executable, "-c",
             "import os, sys; sys.path.insert(0, sys.argv[1]); before = os.getcwd(); "
             "import run_baseline, run_task2; assert os.getcwd() == before",
             str(ROOT / "scripts")],
            cwd=Path("/tmp"), check=False, text=True, capture_output=True,
        )
        self.assertEqual(probe.returncode, 0, probe.stderr)

    def test_baseline_summaries_match_the_saved_csv(self):
        for row in rows("results/baseline.csv"):
            size, requests, ratio = parse_summary(
                summary_text(row["raw_output"]), TRACE, ALGORITHMS[row["algorithm"]])
            self.assertEqual(int(size), int(row["cache_size_objects"]))
            self.assertEqual(int(requests), int(row["requests"]))
            self.assertEqual(ratio, row["miss_ratio"])

    def test_twitter_summaries_match_the_saved_csv(self):
        trace = TRACE_DIR / "twitter_cluster52.csv"
        for row in rows("results/task2/twitter_baseline.csv"):
            size, requests, ratio = parse_task2_summary(
                summary_text(row["raw_output"]), trace, ALGORITHMS[row["algorithm"]])
            self.assertEqual(int(size), int(row["cache_size_objects"]))
            self.assertEqual(int(requests), int(row["requests"]))
            self.assertEqual(ratio, row["miss_ratio"])

    def test_small_queue_summaries_match_the_saved_csv(self):
        saved = rows("results/task3/small_queue_sweep.csv") + rows("results/task3/default_verification.csv")
        for row in saved:
            text = summary_text(row["raw_output"]).strip()
            trace = text.split(" S3FIFO-", 1)[0]
            ratio, fraction = parse_task3_summary(
                text, trace, row["cache_size_objects"], row["requests"],
                row["small_queue_fraction"], row["raw_output"])
            self.assertEqual(ratio, row["miss_ratio"])
            self.assertEqual(f"{fraction:.2f}", row["small_queue_fraction"])

    def test_task4_summaries_match_the_saved_csvs(self):
        tables = [
            "results/task4/phase_a/ghost_sweep.csv",
            "results/task4/phase_a/promotion_sweep.csv",
            "results/task4/phase_a/combinations.csv",
            "results/task4/phase_b/candidate_results.csv",
        ]
        for table in tables:
            for row in rows(table):
                text = summary_text(row["raw_output"])
                trace = text.strip().split(" S3FIFO-", 1)[0]
                ratio = parse_s3fifo_summary(
                    text, trace, row["cache_size_objects"], row["requests"],
                    row["small_ratio"], row["promotion_threshold"])
                self.assertEqual(ratio, row["miss_ratio"], row["raw_output"])

    def test_best_configuration_matches_the_saved_table(self):
        grouped = defaultdict(list)
        measured = rows("results/task4/phase_b/candidate_results.csv")
        for row in measured:
            grouped[row["trace"], row["cache_size_objects"]].append(row)
        default = measured[0]["config"]
        recorded = rows("results/task4/phase_b/best_configurations.csv")
        self.assertEqual(len(recorded), len(grouped))
        for row in recorded:
            chosen = best_configuration(grouped[row["trace"], row["cache_size_objects"]], default)
            self.assertEqual(chosen["config"], row["config"])
            self.assertEqual(chosen["miss_ratio"], row["miss_ratio"])

    def test_frozen_selector_stays_on_the_default(self):
        frozen = json.loads((ROOT / "results/task4/phase_c/frozen_selector.json").read_text())
        self.assertEqual(frozen["policy"], {"config": "s10_g90_p2"})
        for row in rows("results/task4/phase_b/workload_features.csv"):
            features = {name: float(row[name]) if row[name] else None for name in FEATURES}
            self.assertEqual(choose(frozen["policy"], features), "s10_g90_p2")

    def test_recorded_prefix_features_are_internally_consistent(self):
        for row in rows("results/task4/phase_b/workload_features.csv"):
            unique = float(row["prefix_unique"])
            covered = (float(row["one_time_fraction"]) + float(row["reuse_2_to_4_fraction"])
                       + float(row["reuse_5_or_more_fraction"]))
            self.assertAlmostEqual(covered, 1)
            self.assertAlmostEqual(float(row["capacity_to_prefix_unique"]),
                                   int(row["cache_size_objects"]) / unique)
            self.assertEqual(int(row["prefix_requests"]), 20000)


if __name__ == "__main__":
    os.chdir(ROOT)
    unittest.main()
