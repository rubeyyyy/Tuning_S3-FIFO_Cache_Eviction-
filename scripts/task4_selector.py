"""Fit, validate, and apply a conservative one-condition S3-FIFO selector."""
import argparse
import json
import math
from collections import defaultdict
from decimal import Decimal
from itertools import islice
from pathlib import Path

from run_baseline import use_project_root
from run_task4 import DEFAULT, SIZES, config_id, parameters, read_csv
from run_task2 import sha256, write_csv
from task4_development import BUNDLED, MAX_REQUESTS, PREFIX, profile

DEFAULT_ID = config_id(DEFAULT)
FEATURES = (
    "capacity_to_prefix_unique", "one_time_fraction", "unique_request_ratio",
    "hottest_one_pct_share", "reuse_2_to_4_fraction", "reuse_5_or_more_fraction",
    "median_gap",
)
MIN_IMPROVING_GROUPS = 2
MIN_MATCHED_GROUPS = 3
MIN_MATCHED_IMPROVEMENT = 10  # hundredths of a percentage point
MAX_CASE_REGRESSION = 25


def choose(policy, features):
    """Select a configuration from prefix-derived features and requested capacity."""
    if policy.get("feature") is None:
        return policy["config"]
    value = features.get(policy["feature"])
    if value is None or not math.isfinite(value):
        return DEFAULT_ID
    if not policy["min_value"] <= value <= policy["max_value"]:
        return DEFAULT_ID
    passes = value <= policy["threshold"] if policy["le"] else value > policy["threshold"]
    return policy["config"] if passes else DEFAULT_ID


def group_scores(scored):
    groups = defaultdict(list)
    for trace, improvement in scored:
        groups[trace].append(improvement)
    return [sum(values) / len(values) for values in groups.values()]


def fit(cases, configs):
    """Fit either a global setting or one threshold with default on the other branch."""
    branches = [({}, cases)]
    for feature in FEATURES:
        observed = [c for c in cases if c["features"][feature] is not None]
        values = sorted({c["features"][feature] for c in observed})
        for low, high in zip(values, values[1:]):
            threshold = (low + high) / 2
            for le in (True, False):
                policy = dict(feature=feature, threshold=threshold, le=le,
                              min_value=values[0], max_value=values[-1])
                matched = [c for c in observed
                           if (c["features"][feature] <= threshold) == le]
                branches.append((policy, matched))

    best_policy, best_score = {"config": DEFAULT_ID}, (0, 0)
    for condition, matched in branches:
        for config in configs:
            if config == DEFAULT_ID:
                continue
            scored = [(case["trace"], case["deltas"][config]) for case in matched]
            scores = group_scores(scored)
            if (len(scores) < MIN_MATCHED_GROUPS or min(scores) < 0
                    or sum(score > 0 for score in scores) < MIN_IMPROVING_GROUPS
                    or sum(scores) < MIN_MATCHED_IMPROVEMENT * len(scores)
                    or min(delta for _, delta in scored) < -MAX_CASE_REGRESSION):
                continue
            score = (sum(delta for _, delta in scored), -bool(condition))
            if score > best_score:
                best_policy, best_score = dict(config=config, **condition), score
    return best_policy


def leave_trace_out(cases):
    for trace in dict.fromkeys(case["trace"] for case in cases):
        train = [case for case in cases if case["trace"] != trace]
        test = [case for case in cases if case["trace"] == trace]
        yield trace, train, test


def validated_fit(cases, configs):
    """Require positive trace-grouped inner validation before deploying an override."""
    scored = []
    for _, train, test in leave_trace_out(cases):
        policy = fit(train, configs)
        scored.extend((case["trace"], case["deltas"][choose(policy, case["features"])])
                      for case in test)
    scores = group_scores(scored)
    passes = (min(scores) >= 0 and sum(score > 0 for score in scores) >= MIN_IMPROVING_GROUPS
              and min(delta for _, delta in scored) >= -MAX_CASE_REGRESSION)
    fitted_policy = fit(cases, configs)
    evidence = dict(gate_passed=passes, inner_mean_improvement_pp=sum(scores) / len(scores) / 100,
                    inner_improved_traces=sum(score > 0 for score in scores),
                    inner_regressed_traces=sum(score < 0 for score in scores),
                    inner_worst_case_pp=min(delta for _, delta in scored) / 100,
                    fitted_policy_before_gate=fitted_policy)
    return fitted_policy if passes else {"config": DEFAULT_ID}, evidence


def load_cases(root, configs):
    options = defaultdict(dict)
    for row in read_csv(root / "phase_b/candidate_results.csv"):
        key = row["trace"], int(row["cache_size_objects"])
        if row["config"] in options[key]:
            raise ValueError(f"Duplicate candidate: {key}, {row['config']}")
        options[key][row["config"]] = Decimal(row["miss_ratio"])
    cases = []
    for row in read_csv(root / "phase_b/workload_features.csv"):
        trace, size = row["trace"], int(row["cache_size_objects"])
        ratios = options.pop((trace, size))
        if set(ratios) != set(configs):
            raise ValueError(f"Incomplete candidates for {trace}, {size}")
        base = ratios[DEFAULT_ID]
        features = {feature: float(row[feature]) if row[feature] else None for feature in FEATURES}
        cases.append(dict(trace=trace, size=size, features=features, ratios=ratios,
                          deltas={name: int((base - ratio) * 10_000) for name, ratio in ratios.items()}))
    if options or len({c["trace"] for c in cases}) < 5:
        raise ValueError("Expected matched features and candidate runs on at least five traces")
    return cases


def comparison(case, selected):
    ratios = case["ratios"]
    default = ratios[DEFAULT_ID]
    offline = min(ratios, key=lambda config: (ratios[config], config != DEFAULT_ID, config))
    row = dict(trace=case["trace"], cache_size_objects=case["size"],
               default_config=DEFAULT_ID, default_miss_ratio=str(default))
    for label, config in (("offline", offline), ("selected", selected)):
        delta = default - ratios[config]
        row.update({f"{label}_config": config, f"{label}_miss_ratio": str(ratios[config]),
                    f"{label}_improvement_pp": f"{100 * delta:.2f}",
                    f"{label}_relative_improvement_pct": f"{100 * delta / default:.4f}" if default else ""})
    return row


def summarize(rows):
    result = []
    for approach in ("default", "offline", "selected"):
        for size in ("all", *SIZES):
            subset = [r for r in rows if size == "all" or r["cache_size_objects"] == size]
            deltas = [Decimal(r.get(f"{approach}_improvement_pp", "0")) for r in subset]
            ratios = [Decimal(r[f"{approach}_miss_ratio"]) for r in subset]
            result.append(dict(approach=approach, cache_size_objects=size, cases=len(subset),
                               mean_miss_ratio=f"{sum(ratios) / len(ratios):.6f}",
                               mean_improvement_pp=f"{sum(deltas) / len(deltas):.4f}",
                               best_pp=f"{max(deltas):.2f}", worst_pp=f"{min(deltas):.2f}",
                               improved=sum(d > 0 for d in deltas),
                               tied=sum(d == 0 for d in deltas),
                               regressed=sum(d < 0 for d in deltas)))
    return result


def train(root):
    candidate_path = root / "phase_a/candidates.json"
    configs = {config_id(c): c for c in json.loads(candidate_path.read_text())}
    # The bundled traces contributed full-trace results to candidate screening.
    # Their overlapping excerpts are descriptive only.
    cases = [case for case in load_cases(root, configs) if case["trace"] not in BUNDLED]
    if len({case["trace"] for case in cases}) < 5:
        raise ValueError("Nested validation requires at least five independent-from-screening traces")
    out = root / "phase_c"
    out.mkdir(exist_ok=False)
    rows, folds = [], {}
    for trace, training, test in leave_trace_out(cases):
        policy, evidence = validated_fit(training, configs)
        folds[trace] = dict(training_traces=sorted({c["trace"] for c in training}),
                            policy=policy, **evidence)
        rows.extend(comparison(c, choose(policy, c["features"])) for c in test)
    write_csv(out / "development_validation.csv", rows)
    write_csv(out / "validation_summary.csv", summarize(rows))
    (out / "validation_folds.json").write_text(json.dumps(folds, indent=2) + "\n")

    policy, evidence = validated_fit(cases, configs)
    frozen = dict(
        protocol_version=1, policy=policy, evidence=evidence, configurations=configs,
        default_config=DEFAULT_ID, trace_groups=sorted(folds),
        screening_exclusions=sorted(BUNDLED), capacities_objects=SIZES,
        selector_input_features=FEATURES, prefix_requests=PREFIX, max_source_requests=MAX_REQUESTS,
        evaluation="Requests after prefix through max_source_requests; cold unit-object cache; "
                   "no warmup, metadata charge, sampling, or prefetch; one thread.",
        task5_holdouts_sha256=sha256(root / "task5_holdouts.json"),
        candidate_sha256=sha256(candidate_path),
        source_sha256={str(path): sha256(path) for path in
                       (Path("scripts/task4_selector.py"), Path("scripts/task4_development.py"),
                        Path("scripts/run_task4.py"))},
    )
    (out / "frozen_selector.json").write_text(json.dumps(frozen, indent=2) + "\n")


def recommend(frozen_path, input_path, capacity):
    """Read at most the initial prefix of a normalized object-ID stream."""
    frozen = json.loads(frozen_path.read_text())
    with input_path.open() as file:
        ids = [int(line) for line in islice(file, frozen["prefix_requests"])]
    ident = frozen["default_config"]
    if len(ids) == frozen["prefix_requests"] and capacity in frozen["capacities_objects"]:
        features, _ = profile(ids)
        features["capacity_to_prefix_unique"] = capacity / features["prefix_unique"]
        ident = choose(frozen["policy"], features)
    return dict(config=ident, eviction_params=parameters(frozen["configurations"][ident]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    fit_parser = subcommands.add_parser("train")
    fit_parser.add_argument("--output-dir", type=Path, default=Path("results/task4"))
    select_parser = subcommands.add_parser("select")
    select_parser.add_argument("frozen", type=Path)
    select_parser.add_argument("trace", type=Path)
    select_parser.add_argument("capacity", type=int)
    args = parser.parse_args()
    use_project_root()
    if args.action == "train":
        train(args.output_dir)
    else:
        print(json.dumps(recommend(args.frozen, args.trace, args.capacity), indent=2))
