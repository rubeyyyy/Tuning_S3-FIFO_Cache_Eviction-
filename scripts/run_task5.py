"""Acquire and evaluate the four reserved traces using the frozen Task 4 protocol."""
import argparse
import json
import re
import subprocess
from collections import defaultdict
from decimal import Decimal
from itertools import product
from hashlib import sha256 as digest
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from run_task4 import DEFAULT, SIMULATOR, SIZES, Replay, config_id, provenance
from run_task2 import TRACE_DIR, sha256, write_csv
from task4_development import BASE_URL, BUNDLED, HELD_OUT, MAX_REQUESTS, PREFIX, bundled_ids, oracle_ids, profile
from task4_selector import DEFAULT_ID, FEATURES, comparison, recommend, summarize

TASK4 = Path("results/task4")
FROZEN = TASK4 / "phase_c/frozen_selector.json"
HOLDOUTS = TASK4 / "task5_holdouts.json"
CANDIDATES = TASK4 / "phase_a/candidates.json"
DEV_METADATA = TASK4 / "phase_b/trace_metadata.json"
FROZEN_SHA256 = "87e6798b66f15d537daaadc774fc31b383859231dcdb28a5887e3fad5a6501e6"
RANGE_BYTES = 4 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def load(path):
    return json.loads(path.read_text())


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def verify_protocol():
    require(sha256(FROZEN) == FROZEN_SHA256, "Frozen selector artifact changed")
    frozen = load(FROZEN)
    holdouts = load(HOLDOUTS)
    expected = {str(FROZEN): FROZEN_SHA256, str(HOLDOUTS): frozen["task5_holdouts_sha256"],
                str(CANDIDATES): frozen["candidate_sha256"], **frozen["source_sha256"]}
    for path, checksum in expected.items():
        require(sha256(Path(path)) == checksum, f"Frozen file changed: {path}")
    configs = load(CANDIDATES)
    require(len(configs) == 12 and {config_id(c): c for c in configs} == frozen["configurations"],
            "Unexpected candidate grid")
    require(frozen["policy"] == {"config": DEFAULT_ID} and frozen["default_config"] == DEFAULT_ID
            and tuple(frozen["configurations"][DEFAULT_ID]) == DEFAULT,
            "Unexpected frozen selection")
    require(frozen["prefix_requests"] == PREFIX and frozen["max_source_requests"] == MAX_REQUESTS
            and tuple(frozen["capacities_objects"]) == SIZES
            and tuple(frozen["selector_input_features"]) == FEATURES,
            "Frozen features, split, or capacities disagree with Task 4 code")
    require(holdouts == {name: BASE_URL + key for name, key in HELD_OUT.items()},
            "Unexpected reserved sources")
    build = provenance()
    require(build == load(TASK4 / "provenance.json"), "Simulator or bundled trace provenance changed")
    return frozen, holdouts, {"frozen_files_sha256": expected, "simulator": build,
                              "development_metadata_sha256": sha256(DEV_METADATA)}


def acquire(out):
    _, holdouts, checks = verify_protocol()
    out.mkdir(parents=True, exist_ok=True)
    snapshot = out / "before_evaluation.json"
    if snapshot.exists():
        require(load(snapshot) == checks, "Protocol differs from pre-acquisition snapshot")
    else:
        save(snapshot, checks)
    downloads = out / "downloads"
    downloads.mkdir(exist_ok=True)
    for trace, url in holdouts.items():
        path = downloads / f"{trace}.zst"
        manifest_path = path.with_suffix(".json")
        if manifest_path.exists():
            manifest = load(manifest_path)
            require(manifest["source_url"] == url and sha256(path) == manifest["compressed_range_sha256"],
                    f"Existing download does not match its manifest: {trace}")
            continue
        try:
            request = Request(url, headers={"Range": f"bytes=0-{RANGE_BYTES - 1}"})
            with urlopen(request, timeout=45) as response:
                content_range = response.headers.get("Content-Range", "")
                require(response.status == 206 and re.fullmatch(
                    rf"bytes 0-{RANGE_BYTES - 1}/\d+", content_range),
                    f"Server did not honor the frozen byte range: {content_range}")
                etag = response.headers.get("ETag")
                payload = response.read(RANGE_BYTES + 1)
            require(len(payload) == RANGE_BYTES, "Incomplete compressed range")
        except (URLError, OSError, RuntimeError) as exc:
            with (out / "acquisition_failures.txt").open("a") as log:
                log.write(f"{trace} {url}: {exc}\n")
            print(f"Acquisition failed for {trace}: {exc}", flush=True)
            continue
        path.write_bytes(payload)
        save(manifest_path, dict(source_url=url, content_range=content_range, source_etag=etag,
                                 compressed_range_sha256=sha256(path)))
        print(f"Fetched {trace}: {len(payload):,} bytes", flush=True)
    missing = [trace for trace in holdouts if not (downloads / f"{trace}.json").is_file()]
    require(not missing, f"Reserved trace acquisition incomplete: {', '.join(missing)}")


def encode(ids):
    return "".join(f"{obj_id}\n" for obj_id in ids).encode("ascii")


def check_overlap(held, development_dir):
    """Verify reserved keys, compressed objects and sampled ordered ID sequences."""
    archive = load(DEV_METADATA)
    checks = []
    for dev in archive:
        name = dev["trace"]
        source = dev["source"]
        if name in BUNDLED:
            path = TRACE_DIR / BUNDLED[name][1]
            require(sha256(path) == source["source_sha256"], f"Changed development file: {name}")
            ids = bundled_ids(path)
        else:
            path = development_dir / f"{name}.zst"
            require(sha256(path) == source["compressed_range_sha256"],
                    f"Changed development range: {name}")
            ids = oracle_ids(path)
        require(digest(encode(ids[PREFIX:])).hexdigest() == dev["evaluation_sha256"],
                f"Development decode differs from archived suffix: {name}")
        dev_bytes = b"\n" + encode(ids)
        for item, holdout_ids in held:
            observed = item["source"]
            require(item["trace"] != name and observed["source_url"] != source["source_url"],
                    f"Shared development source: {name}")
            for key in ("source_etag", "compressed_range_sha256"):
                if observed.get(key) and source.get(key):
                    require(observed[key] != source[key], f"Shared source {key}: {name}")
            # Search every complete, aligned 1,024-request block in the held-out
            # excerpt at any request boundary in the development excerpt.
            block_size = 1024
            blocks = range(0, len(holdout_ids) - block_size + 1, block_size)
            for start in blocks:
                require(b"\n" + encode(holdout_ids[start:start + block_size]) not in dev_bytes,
                        f"Exact shared ID block: {item['trace']} and {name} at {start}")
            checks.append(dict(held_out=item["trace"], development=name,
                               distinct_source=True, matching_id_blocks=0,
                               aligned_held_out_blocks=len(blocks), block_requests=block_size))
    return checks


def prepare(out, holdouts, development_dir):
    held, inputs, features, reuse, selections = [], [], [], [], {}
    sequences = out / "sequences"
    sequences.mkdir()
    families = {"2007_msr": "Microsoft Cambridge", "2019_wiki": "Wikimedia CDN",
                "2020_twitter": "Twitter", "2022_metaCDN": "Meta CDN"}
    for trace, url in holdouts.items():
        path = out / "downloads" / f"{trace}.zst"
        source = load(path.with_suffix(".json"))
        require(source["source_url"] == url and sha256(path) == source["compressed_range_sha256"],
                f"Unexpected held-out source: {trace}")
        ids = oracle_ids(path)
        prefix, suffix = ids[:PREFIX], ids[PREFIX:]
        metrics, histogram = profile(prefix)
        prefix_path = sequences / f"{trace}_prefix.txt"
        suffix_path = sequences / f"{trace}_evaluation.txt"
        prefix_path.write_bytes(encode(prefix))
        suffix_path.write_bytes(encode(suffix))
        for size in SIZES:
            selected = recommend(FROZEN, prefix_path, size)
            require(selected["config"] == DEFAULT_ID, f"Unexpected selector result: {trace}, {size}")
            selections[trace, size] = selected["config"]
            features.append(dict(trace=trace, cache_size_objects=size, **metrics,
                                 capacity_to_prefix_unique=size / metrics["prefix_unique"],
                                 selected_config=selected["config"],
                                 selected_eviction_params=selected["eviction_params"]))
        reuse.extend(dict(trace=trace, requests_per_object=count, objects=histogram[count])
                     for count in sorted(histogram))
        metadata = dict(trace=trace, family=families[url.removeprefix(BASE_URL).split("/")[0]],
                        upstream_format="oracleGeneral.zst (24-byte little-endian records)",
                        source=source, sampled_requests=len(ids), sampled_unique=len(set(ids)),
                        prefix_requests=len(prefix), prefix_unique=metrics["prefix_unique"],
                        evaluation_requests=len(suffix), evaluation_unique=len(set(suffix)),
                        prefix_sha256=sha256(prefix_path), evaluation_sha256=sha256(suffix_path))
        held.append((metadata, ids))
        inputs.append((trace, suffix_path, len(suffix)))
    write_csv(out / "development_overlap_checks.csv", check_overlap(held, development_dir))
    save(out / "trace_metadata.json", [metadata for metadata, _ in held])
    write_csv(out / "workload_features.csv", features)
    write_csv(out / "reuse_frequency.csv", reuse)
    return inputs, selections


def delta_columns(row, baseline):
    ref, current = Decimal(baseline), Decimal(row["miss_ratio"])
    delta = ref - current
    return dict(**row, default_miss_ratio=baseline, improvement_pp=f"{100 * delta:.2f}",
                relative_improvement_pct=f"{100 * delta / ref:.4f}" if ref else "")


def implicit_default(replay, trace, path, requests, size):
    summary = replay.out / "logs" / f"{trace}_{size}_implicit_default.txt"
    cmd = [str(SIMULATOR), str(path), "txt", "s3fifo", str(size),
           "--ignore-obj-size", "1", "--num-thread", "1", "--warmup-sec", "-1",
           "--consider-obj-metadata", "0", "--print-head-req", "0", "--output", str(summary)]
    replay.command(cmd)
    with summary.with_suffix(".log").open("w") as log:
        subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=90)
    match = re.fullmatch(re.escape(f"{path} S3FIFO-0.1000-2 cache size") +
                         rf"\s+{size},\s+{requests} req, miss ratio ([01]\.\d{{4}}), "
                         r"throughput [\d.]+ MQPS", summary.read_text().strip())
    require(match and Decimal(match[1]) <= 1, f"Invalid default simulator result: {summary}")
    return match[1], str(summary)


def simulate(out, inputs, selections, configs):
    replay = Replay(out)
    candidates, comparisons = [], []
    config_map = configs_by_id(configs)
    for (trace, path, requests), size in product(inputs, SIZES):
        baseline, raw = implicit_default(replay, trace, path, requests, size)
        ratios = {}
        for config in configs:
            result = replay.run(trace, path, requests, size, config)
            ratios[result["config"]] = Decimal(result["miss_ratio"])
            candidates.append(delta_columns(result, baseline))
        selected = selections[trace, size]
        require(ratios[selected] == Decimal(baseline),
                f"Explicit frozen settings differ from implicit default: {trace}, {size}")
        row = comparison(dict(trace=trace, size=size, ratios=ratios), selected)
        small, ghost, threshold = config_map[row["offline_config"]]
        remaining = ratios[selected] - Decimal(row["offline_miss_ratio"])
        row.update(offline_small_ratio=small, offline_ghost_ratio=ghost,
                   offline_promotion_threshold=threshold, remaining_opportunity_pp=f"{100 * remaining:.2f}",
                   default_raw_output=raw)
        comparisons.append(row)
        print(f"{out.name}: {trace}, {size} objects, verified default and 12 candidates", flush=True)
    write_csv(out / "candidate_results.csv", candidates)
    write_csv(out / "performance_comparison.csv", comparisons)
    return candidates, comparisons


def configs_by_id(configs):
    return {config_id(config): config for config in configs}


def without_paths(rows):
    return [{k: v for k, v in row.items() if k not in ("raw_output", "default_raw_output")}
            for row in rows]


def evaluate(out, development_dir):
    frozen, holdouts, before = verify_protocol()
    require(load(out / "before_evaluation.json") == before,
            "Protocol differs from pre-acquisition snapshot")
    inputs, selections = prepare(out, holdouts, development_dir)
    configs = [tuple(config) for config in frozen["configurations"].values()]
    first = simulate(out / "run_1", inputs, selections, configs)
    second = simulate(out / "run_2", inputs, selections, configs)
    require(all(without_paths(a) == without_paths(b) for a, b in zip(first, second)),
            "Repeated evaluation differs")
    candidates, comparisons = first
    write_csv(out / "candidate_results.csv", candidates)
    write_csv(out / "performance_comparison.csv", comparisons)
    write_csv(out / "aggregate_performance.csv", summarize(comparisons))
    families = {item["trace"]: item["family"] for item in load(out / "trace_metadata.json")}
    grouped = defaultdict(list)
    for row in comparisons:
        grouped[families[row["trace"]]].append(row)
    write_csv(out / "family_performance.csv", [
        dict(family=family, **summary)
        for family, rows in grouped.items()
        for summary in summarize(rows) if summary["cache_size_objects"] == "all"
    ])
    _, _, after = verify_protocol()
    require(before == after, "Frozen protocol or build changed during evaluation")
    for item in load(out / "trace_metadata.json"):
        name = item["trace"]
        for segment in ("prefix", "evaluation"):
            path = out / "sequences" / f"{name}_{segment}.txt"
            require(sha256(path) == item[f"{segment}_sha256"], f"Sequence changed: {path}")
    save(out / "after_evaluation.json", after)
    save(out / "verification.json", dict(
        repeat_candidate_rows_matching=len(candidates),
        repeat_comparison_rows_matching=len(comparisons),
        independent_implicit_default_runs=2 * len(comparisons),
        explicit_selector_matches_default=True,
        precision_decimal_places=4, frozen_checksums_unchanged=True,
        replay_input_checksums_unchanged=True,
    ))


if __name__ == "__main__":
    from run_baseline import use_project_root

    use_project_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("acquire", "evaluate"))
    parser.add_argument("--output-dir", type=Path, default=Path("results/task5"))
    parser.add_argument("--development-downloads", type=Path, default=TASK4 / "downloads")
    args = parser.parse_args()
    if args.phase == "acquire":
        acquire(args.output_dir)
    else:
        evaluate(args.output_dir, args.development_downloads)
