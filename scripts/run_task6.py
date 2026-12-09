"""Audit and consolidate saved measurements without running cache simulations."""
import argparse
import json
import re
import shutil
import subprocess
import sys
from decimal import Decimal as D
from hashlib import sha256 as digest
from pathlib import Path
from tempfile import TemporaryDirectory

from run_baseline import use_project_root
from run_task2 import TRACE_DIR, analyze, sha256, write_csv
from run_task3 import plot_sweep
from run_task4 import DEFAULT, SIZES, config_id, parameters, read_csv
from run_task5 import verify_protocol
from task4_selector import comparison, summarize
from task4_development import BUNDLED, PREFIX, bundled_ids, oracle_ids, profile

R = Path("results")
A, B, C = (R / "task4" / f"phase_{phase}" for phase in "abc")
H = R / "task5"
ALGORITHMS = ("fifo", "lru", "sieve", "s3fifo")
FIGURES = {
    "01_baseline.png": R / "task2/comparison.png",
    "02_reuse_distribution.png": R / "task2/reuse_frequency.png",
    "03_small_queue.png": R / "task3/small_queue_sweep.png",
    "04_ghost_and_promotion.png": A / "parameter_sweeps.png",
    "05_combinations.png": A / "combinations.png",
    "06_development_validation.png": C / "development_comparison.png",
    "07_heldout_miss_ratio.png": H / "miss_ratio_comparison.png",
    "08_heldout_tuning_opportunity.png": H / "offline_tuning_opportunity.png",
}
DEFAULT_ID = config_id(DEFAULT)


def check(condition, context):
    if not condition:
        raise RuntimeError(f"Audit failed: {context}")


def canonical(rows):
    return [{k: str(v) for k, v in row.items()} for row in rows]


def read(path):
    return json.loads(path.read_text())


def case_key(row):
    return row["trace"], int(row["cache_size_objects"])


def audit_raw(path, row, name, traces):
    summary = Path(path).read_text().strip()
    match = re.fullmatch(r"(.+) (\S+) cache size\s+(\d+),\s+(\d+) req, "
                         r"miss ratio (\d\.\d{4}), throughput [\d.]+ MQPS", summary)
    check(match and match[2] == name and Path(match[1]).name in traces
          and int(match[3]) == int(row["cache_size_objects"])
          and int(match[4]) == int(row["requests"]) and match[5] == row["miss_ratio"]
          and D(0) <= D(match[5]) <= D(1), path)


def audit_grid(path, count, raw, baseline=None):
    rows = read_csv(path)
    check(len(rows) == count, path)
    keys = set()
    for row in rows:
        key = case_key(row)
        if "algorithm" in row:
            algo = row["algorithm"]
            name = "S3FIFO-0.1000-2" if algo == "s3fifo" else {"fifo":"FIFO","lru":"LRU","sieve":"Sieve"}[algo]
            setting = algo
        else:
            small = row.get("small_queue_fraction", row.get("small_ratio"))
            threshold = row.get("promotion_threshold", 2)
            name = f"S3FIFO-{D(small):.4f}-{threshold}"
            setting = row.get("config", small)
            if "small_ratio" in row:
                check(setting == config_id((small, row["ghost_ratio"], threshold)), setting)
        check((key, setting) not in keys, (path, key, setting))
        keys.add((key, setting))
        trace = row["trace"]
        raw_path = row["raw_output"]
        audit_raw(raw_path, row, name, {trace, f"{trace}.txt", f"{trace}_evaluation.txt"})
        raw.add(raw_path)
        if baseline is not None:
            ref = D(baseline[key])
            check(D(row.get("default_miss_ratio", row.get("baseline_miss_ratio"))) == ref, path)
            if "improvement_pp" in row:
                delta = ref - D(row["miss_ratio"])
                check(row["improvement_pp"] == f"{100 * delta:.2f}" and
                      row["relative_improvement_pct"] == (f"{100 * delta / ref:.4f}" if ref else ""),
                      (path, key, setting, "delta"))
    return rows


def winners(rows, field, default):
    groups = dict.fromkeys(map(case_key, rows))
    for key in groups:
        group = [r for r in rows if case_key(r) == key]
        groups[key] = min(group, key=lambda r: (D(r["miss_ratio"]), r[field] != default, r[field]))
    return list(groups.values())


def audit_comparisons(path, grid, records, raw=None):
    measured = {}
    for row in grid:
        measured.setdefault(case_key(row), {})[row["config"]] = D(row["miss_ratio"])
    comparisons = read_csv(path)
    check(len(comparisons) == len(records) and set(map(case_key, comparisons)) == set(records), path)
    for row in comparisons:
        trace, size = case_key(row)
        ratios = measured[trace, size]
        selected = records[trace, size]
        expected = comparison(dict(trace=trace, size=size, ratios=ratios), selected)
        check(all(str(value) == row[k] for k, value in expected.items()), (path, trace, size))
        if raw is not None:
            audit_raw(row["default_raw_output"], dict(**row, requests=180000,
                      miss_ratio=row["default_miss_ratio"]), "S3FIFO-0.1000-2",
                      {f"{trace}_evaluation.txt"})
            raw.add(row["default_raw_output"])
            check(row["selected_miss_ratio"] == row["default_miss_ratio"] and
                  row["remaining_opportunity_pp"] == row["offline_improvement_pp"], trace)
    for row in comparisons:
        row["cache_size_objects"] = int(row["cache_size_objects"])
    return comparisons


def render_legacy():
    """Regenerate legacy plots in a temporary mirror from their source CSVs."""
    from matplotlib.image import imread

    plots = {
        R / "baseline.png", *FIGURES.values(), H / "best_configurations.png",
        H / "prefix_features_and_opportunity.png", A / "combinations.png",
    }
    with TemporaryDirectory() as directory:
        temp = Path(directory)
        for path in R.rglob("*.csv"):
            if any(part in ("task6", "downloads", "sequences") for part in path.parts):
                continue
            dest = temp / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest)
        for name in ("plot_baseline.py", "plot_task2.py"):
            script = temp / "scripts" / name
            script.parent.mkdir(exist_ok=True)
            shutil.copyfile(Path("scripts") / name, script)
            subprocess.run([sys.executable, str(script)], check=True, stdout=subprocess.DEVNULL)
        plot_sweep([dict(r, cache_size_objects=int(r["cache_size_objects"]))
                    for r in read_csv(R / "task3/small_queue_sweep.csv")], temp / "results/task3")
        for task in (4, 5):
            subprocess.run([sys.executable, f"scripts/plot_task{task}.py", "--output-dir",
                            str(temp / f"results/task{task}")], check=True)
        comparison = {}
        for path in sorted(plots):
            actual, regenerated = imread(path), imread(temp / path)
            comparison[str(path)] = ("pixel-identical" if actual.shape == regenerated.shape
                                     and (actual == regenerated).all() else "render differs")
        return comparison


def write_markdown(path, columns, rows):
    lines = ["| " + " | ".join(columns) + " |", "| " + " | ".join(["---"] * len(columns)) + " |"]
    lines += ["| " + " | ".join(map(str, row)) + " |" for row in rows]
    path.write_text("\n".join(lines) + "\n")


def case_name(trace):
    return {"cloudPhysicsIO.txt": "CloudPhysics", "twitter_cluster52.csv": "Twitter cluster52",
            "msr_web_2": "MSR web_2", "wiki_2019u": "Wikimedia 2019u",
            "twitter_cluster13": "Twitter cluster13", "meta_rnha": "Meta rnha"}.get(trace, trace)


def pct(ratio):
    return f"{D(ratio) * 100:.2f}%"


def grouped_rerun(temp):
    from task4_selector import train

    for path in (A / "candidates.json", B / "candidate_results.csv",
                 B / "workload_features.csv", R / "task4/task5_holdouts.json"):
        dest = temp / path.relative_to(R / "task4")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
    train(temp)
    for name in ("development_validation.csv", "validation_summary.csv",
                 "validation_folds.json", "frozen_selector.json"):
        check((temp / "phase_c" / name).read_bytes() == (C / name).read_bytes(), name)


def audit_prefixes(root, downloads, heldout=False):
    features, reuse = [], []
    for meta in read(root / "trace_metadata.json"):
        trace = meta["trace"]
        if trace in BUNDLED:
            ids = bundled_ids(TRACE_DIR / BUNDLED[trace][1])
        else:
            path = downloads / f"{trace}.zst"
            if not path.is_file():
                return "archived only (reacquire compressed ranges for source check)"
            check(sha256(path) == meta["source"]["compressed_range_sha256"], path)
            ids = oracle_ids(path)
        prefix, suffix = ids[:PREFIX], ids[PREFIX:]
        metrics, histogram = profile(prefix)
        suffix_bytes = "".join(f"{obj_id}\n" for obj_id in suffix).encode("ascii")
        check(digest(suffix_bytes).hexdigest() == meta["evaluation_sha256"], (trace, "suffix hash"))
        check((len(ids), len(set(ids)), len(prefix), len(set(prefix)), len(suffix), len(set(suffix))) ==
              tuple(meta[key] for key in ("sampled_requests", "sampled_unique", "prefix_requests",
                                          "prefix_unique", "evaluation_requests", "evaluation_unique")), trace)
        for size in SIZES:
            row = dict(trace=trace, cache_size_objects=size, **metrics,
                       capacity_to_prefix_unique=size / metrics["prefix_unique"])
            if heldout:
                row.update(selected_config=DEFAULT_ID, selected_eviction_params=parameters(DEFAULT))
            features.append(row)
        reuse.extend(dict(trace=trace, requests_per_object=n, objects=histogram[n]) for n in sorted(histogram))
    check(canonical(features) == read_csv(root / "workload_features.csv"), (root, "prefix features"))
    check(canonical(reuse) == read_csv(root / "reuse_frequency.csv"), (root, "prefix reuse"))
    return "recomputed from verified source excerpts"


def plot_summary(rows, destination):
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(8.2, 3.3), sharey=True, layout="constrained")
    for ax, protocol, label in zip(axes, ("development", "heldout"),
                                  ("Grouped development validation (18 cases)", "Frozen unseen evaluation (12 cases)")):
        values = {r["approach"]: float(r["mean_improvement_pp"]) for r in rows
                  if r["protocol"] == protocol and r["cache_size_objects"] == "all"}
        ordered = [values[k] for k in ("default", "selected", "offline")]
        ax.bar(range(3), ordered, color=["#66707d", "#ae583e", "#256880"], width=.58)
        for i, value in enumerate(ordered):
            ax.text(i, value + .015, f"{value:.4f}", ha="center", fontsize=9)
        ax.set(title=label, ylim=(-.02, .57), xticks=range(3),
               xticklabels=["Default", "Workload-\naware", "Offline best"])
        ax.axhline(0, color="#333333", linewidth=.8)
        ax.grid(axis="y", alpha=.22)
        ax.set_axisbelow(True)
    axes[0].set_ylabel("Mean miss ratio reduction (pp)")
    fig.savefig(destination, dpi=250, facecolor="white")
    plt.close(fig)


def main(out):
    frozen, _, protocol = verify_protocol()
    check(read(H / "before_evaluation.json") == read(H / "after_evaluation.json") == protocol,
          "frozen protocol snapshots")
    raw = set()
    baselines = audit_grid(R / "baseline.csv", 12, raw) + audit_grid(R / "task2/twitter_baseline.csv", 12, raw)
    check(baselines == read_csv(R / "task2/comparison.csv"), "baseline merge")
    baseline = {case_key(r): r["miss_ratio"] for r in baselines if r["algorithm"] == "s3fifo"}
    defaults = audit_grid(R / "task3/default_verification.csv", 6, raw, baseline)
    check(all(r["miss_ratio"] == baseline[case_key(r)] for r in defaults), "Task 3 defaults")
    small = audit_grid(R / "task3/small_queue_sweep.csv", 24, raw, baseline)
    ghost = audit_grid(A / "ghost_sweep.csv", 30, raw, baseline)
    promotion = audit_grid(A / "promotion_sweep.csv", 18, raw, baseline)
    combos = audit_grid(A / "combinations.csv", 54, raw, baseline)

    stats, hist, bins = [], [], []
    for trace, _ in baseline:
        if any(row["trace"] == trace for row in stats):
            continue
        summary, exact, bucketed = analyze(trace)
        stats.append(summary)
        hist.extend(exact)
        bins.extend(bucketed)
    for name, rows in (("trace_statistics", stats), ("reuse_frequency", hist), ("frequency_buckets", bins)):
        check(canonical(rows) == read_csv(R / f"task2/{name}.csv"), name)

    dev_path = B / "candidate_results.csv"
    dev_rows = read_csv(dev_path)
    dev_ref = {case_key(r): r["miss_ratio"] for r in dev_rows if r["config"] == DEFAULT_ID}
    dev = audit_grid(dev_path, 288, raw, dev_ref)
    check(winners(dev, "config", DEFAULT_ID) == read_csv(B / "best_configurations.csv"), "development winners")
    folds = read(C / "validation_folds.json")
    dev_selected = {(trace, size): next(r["selected_config"] for r in read_csv(C / "development_validation.csv")
                                      if case_key(r) == (trace, size))
                    for trace in folds for size in SIZES}
    development = audit_comparisons(C / "development_validation.csv", dev, dev_selected)
    check(canonical(summarize(development)) == read_csv(C / "validation_summary.csv"), "development aggregates")
    with TemporaryDirectory() as directory:
        grouped_rerun(Path(directory))

    held_runs = []
    for run in ("run_1", "run_2"):
        root = H / run
        records = read_csv(root / "performance_comparison.csv")
        reference = {case_key(r): r["default_miss_ratio"] for r in records}
        candidates = audit_grid(root / "candidate_results.csv", 144, raw, reference)
        check(all({r["config"] for r in candidates if case_key(r) == key} ==
                  set(frozen["configurations"]) for key in reference), run)
        held = audit_comparisons(root / "performance_comparison.csv", candidates,
                                 dict.fromkeys(reference, DEFAULT_ID), raw)
        held_runs.append((candidates, held))
    check(held_runs[0][0] == read_csv(H / "candidate_results.csv") and
          canonical(held_runs[0][1]) == read_csv(H / "performance_comparison.csv"), "held-out export")
    for left, right in zip(*held_runs):
        clean = lambda rows: [{k:v for k,v in row.items() if not k.endswith("raw_output")} for row in rows]
        check(clean(left) == clean(right), "held-out replay repeat")
    held = held_runs[0][1]
    check(canonical(summarize(held)) == read_csv(H / "aggregate_performance.csv"), "held-out aggregates")
    family = {r["trace"]: r["family"] for r in read(H / "trace_metadata.json")}
    by_family = [dict(family=family[trace], **summary)
                 for trace in family for summary in summarize([r for r in held if r["trace"] == trace])
                 if summary["cache_size_objects"] == "all"]
    check(canonical(by_family) == read_csv(H / "family_performance.csv"), "held-out family aggregates")
    plot_checks = render_legacy()
    prefixes = {
        "development": audit_prefixes(B, R / "task4/downloads"),
        "heldout": audit_prefixes(H, H / "downloads", heldout=True),
    }

    tables = out / "report_assets/tables"
    figures = out / "report_assets/figures"
    tables.mkdir(parents=True, exist_ok=False)
    figures.mkdir()
    for filename, source in FIGURES.items():
        shutil.copyfile(source, figures / filename)
    results = {"baseline": baselines, "workload_characterization": stats,
               "small_queue": small, "ghost_queue": ghost, "promotion_threshold": promotion,
               "combinations": combos, "development_candidates": dev,
               "development_validation": development, "heldout_candidates": held_runs[0][0],
               "heldout_evaluation": held, "heldout_by_family": by_family,
               "approach_summary": [dict(protocol=label, **r)
                                    for label, cases in (("development", development), ("heldout", held))
                                    for r in summarize(cases)]}
    plot_summary(results["approach_summary"], figures / "09_approach_summary.png")
    for name, rows in results.items():
        write_csv(tables / f"{name}.csv", rows)
    baseline_table = []
    for trace, size in baseline:
        ratios = {r["algorithm"]: r["miss_ratio"] for r in baselines if case_key(r) == (trace, size)}
        baseline_table.append([case_name(trace), f"{size:,}", *(pct(ratios[a]) for a in ALGORITHMS)])
    write_markdown(tables / "baseline.md", ["Trace", "Objects", "FIFO", "LRU", "SIEVE", "S3-FIFO"], baseline_table)
    write_markdown(tables / "heldout_evaluation.md",
                   ["Trace", "Objects", "Default", "Frozen", "Offline best", "Offline configuration",
                    "Gain (pp)", "Relative gain"],
                   [[case_name(r["trace"]), f'{r["cache_size_objects"]:,}', pct(r["default_miss_ratio"]),
                     pct(r["selected_miss_ratio"]), pct(r["offline_miss_ratio"]), r["offline_config"],
                     r["offline_improvement_pp"], r["offline_relative_improvement_pct"] + "%"] for r in held])
    write_markdown(tables / "approach_summary.md",
                   ["Protocol", "Approach", "Mean miss ratio (%)", "Gain (pp)", "Improved", "Tied", "Regressed"],
                   [[r["protocol"], r["approach"], f'{D(r["mean_miss_ratio"])*100:.4f}',
                     r["mean_improvement_pp"], r["improved"], r["tied"], r["regressed"]]
                    for r in results["approach_summary"] if r["cache_size_objects"] == "all"])
    (out / "audit.json").write_text(json.dumps(
        dict(unique_raw_summaries_checked=len(raw), baseline_cases=len(baselines),
             task3_default_checks=6, grouped_validation_and_freeze="byte-identical regeneration",
             heldout_candidate_rows_per_pass=144, heldout_implicit_default_rows_per_pass=12,
             plots=plot_checks, prefix_feature_checks=prefixes, protocol=protocol,
             preserved_input_hashes={path: sha256(Path(path)) for path in sorted(raw)}), indent=2) + "\n")
    print(f"Audited {len(raw)} unique simulator summaries and {len(plot_checks)} plots")


if __name__ == "__main__":
    use_project_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=R / "task6")
    main(parser.parse_args().output_dir)
