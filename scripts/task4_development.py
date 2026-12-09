"""Acquire development excerpts and separate profiling from cold-cache replay."""
import argparse
import csv
import json
import math
import re
import statistics
import struct
import subprocess
from collections import Counter
from decimal import Decimal
from itertools import islice
from pathlib import Path
from urllib.request import Request, urlopen

from run_baseline import REVISION, use_project_root
from run_task2 import TRACE_DIR, sha256, write_csv

PREFIX = 20_000
MAX_REQUESTS = 200_000
MIN_REQUESTS = 100_000
BASE_URL = "https://cache-datasets.s3.amazonaws.com/cache_dataset_oracleGeneral/"
ORACLE = struct.Struct("<IQIq")
DEVELOPMENT = {
    "msr_hm_0": ("Microsoft Cambridge", "2007_msr/msr_hm_0.oracleGeneral.zst"),
    "msr_proj_0": ("Microsoft Cambridge", "2007_msr/msr_proj_0.oracleGeneral.zst"),
    "wiki_2019t": ("Wikimedia CDN", "2019_wiki/wiki_2019t.oracleGeneral.zst"),
    "twitter_cluster10": ("Twitter", "2020_twitter/cluster10.oracleGeneral.sample10.zst"),
    "twitter_cluster26": ("Twitter", "2020_twitter/cluster26.oracleGeneral.sample10.zst"),
    "meta_reag": ("Meta CDN", "2022_metaCDN/meta_reag.oracleGeneral.zst"),
}
HELD_OUT = {
    "msr_web_2": "2007_msr/msr_web_2.oracleGeneral.zst",
    "wiki_2019u": "2019_wiki/wiki_2019u.oracleGeneral.zst",
    "twitter_cluster13": "2020_twitter/cluster13.oracleGeneral.sample10.zst",
    "meta_rnha": "2022_metaCDN/meta_rnha.oracleGeneral.zst",
}
BUNDLED = {
    "cloudphysics": ("CloudPhysics", "cloudPhysicsIO.txt"),
    "twitter_cluster52": ("Twitter", "twitter_cluster52.csv"),
}


def download(destination):
    """Fetch bounded compressed prefixes of development sources only."""
    destination.mkdir(parents=True, exist_ok=False)
    for name, (_, key) in DEVELOPMENT.items():
        url = BASE_URL + key
        limit = 4 * 1024 * 1024
        request = Request(url, headers={"Range": f"bytes=0-{limit - 1}"})
        with urlopen(request, timeout=45) as response:
            content_range = response.headers.get("Content-Range", "")
            match = re.fullmatch(r"bytes 0-(\d+)/(\d+)", content_range)
            if response.status != 206 or not match or int(match[1]) != limit - 1:
                raise RuntimeError(f"{name}: server did not honor bounded range: {content_range}")
            payload = response.read(limit + 1)
            etag = response.headers.get("ETag")
        if len(payload) != limit:
            raise RuntimeError(f"{name}: incomplete range")
        path = destination / f"{name}.zst"
        path.write_bytes(payload)
        print(f"Fetched {name}: {len(payload)} bytes", flush=True)
        manifest = dict(source_url=url, content_range=content_range, source_etag=etag,
                        compressed_range_sha256=sha256(path))
        path.with_suffix(".json").write_text(json.dumps(manifest, indent=2) + "\n")


def oracle_ids(path):
    needed = MAX_REQUESTS * ORACLE.size
    with subprocess.Popen(["zstd", "-dc", str(path)], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as process:
        try:
            data = process.stdout.read(needed)
        finally:
            if process.poll() is None:
                process.terminate()
    if len(data) != needed:
        raise RuntimeError(f"Compressed range did not yield {MAX_REQUESTS} records: {path}")
    return [obj_id for _, obj_id, _, _ in ORACLE.iter_unpack(data)]


def bundled_ids(path):
    with path.open() as file:
        if path.suffix == ".csv":
            rows = csv.reader(file)
            next(rows)
            return [int(row[1]) for row in islice(rows, MAX_REQUESTS)]
        return [int(line) for line in islice(file, MAX_REQUESTS)]


def profile(ids):
    if len(ids) != PREFIX:
        raise ValueError(f"Expected exactly {PREFIX} profiling requests")
    counts = Counter(ids)
    histogram = Counter(counts.values())
    last = {}
    gaps = []
    for position, obj_id in enumerate(ids):
        if obj_id in last:
            gaps.append(position - last[obj_id])
        last[obj_id] = position
    unique = len(counts)
    hottest = math.ceil(unique * .01)
    return dict(
        prefix_requests=len(ids), prefix_unique=unique,
        one_time_fraction=histogram[1] / unique,
        unique_request_ratio=unique / len(ids),
        hottest_one_pct_share=sum(n for _, n in counts.most_common(hottest)) / len(ids),
        reuse_2_to_4_fraction=sum(histogram[i] for i in range(2, 5)) / unique,
        reuse_5_or_more_fraction=sum(n for i, n in histogram.items() if i >= 5) / unique,
        median_gap=statistics.median(gaps) if gaps else None,
    ), histogram


def best_configuration(options, default):
    """Prefer the lower miss ratio, then the default configuration, then the name."""
    return min(options, key=lambda row: (
        Decimal(row["miss_ratio"]), row["config"] != default, row["config"]))


def phase_b(root):
    from run_task4 import SIZES, Replay, measure

    configs = [tuple(c) for c in json.loads((root / "phase_a/candidates.json").read_text())]
    out = root / "phase_b"
    replay = Replay(out)
    sequences = out / "sequences"
    sequences.mkdir()
    metadata, features, reuse, inputs = [], [], [], []

    for name, (family, source) in (BUNDLED | DEVELOPMENT).items():
        if name in BUNDLED:
            path = TRACE_DIR / source
            provenance = dict(source_url=f"https://github.com/1a1a11a/libCacheSim/blob/"
                              f"{REVISION}/data/{source}",
                              source_sha256=sha256(path))
            ids = bundled_ids(path)
            original_format = path.suffix[1:]
        else:
            path = root / "downloads" / f"{name}.zst"
            provenance = json.loads(path.with_suffix(".json").read_text())
            if provenance["source_url"] != BASE_URL + source:
                raise RuntimeError(f"Wrong source URL for {name}")
            if sha256(path) != provenance["compressed_range_sha256"]:
                raise RuntimeError(f"Compressed range checksum mismatch for {name}")
            ids = oracle_ids(path)
            original_format = "oracleGeneral.zst (24-byte little-endian records)"
        if not MIN_REQUESTS <= len(ids) <= MAX_REQUESTS:
            raise RuntimeError(f"Insufficient requests for {name}: {len(ids)}")
        prefix, evaluation = ids[:PREFIX], ids[PREFIX:]
        metrics, histogram = profile(prefix)
        suffix_path = sequences / f"{name}.txt"
        suffix_path.write_text("".join(f"{obj_id}\n" for obj_id in evaluation))
        inputs.append((name, suffix_path, len(evaluation)))
        metadata.append(dict(trace=name, family=family, upstream_format=original_format,
                             source=provenance, sampled_requests=len(ids),
                             sampled_unique=len(set(ids)), prefix_requests=len(prefix),
                             prefix_unique=metrics["prefix_unique"],
                             evaluation_requests=len(evaluation),
                             evaluation_unique=len(set(evaluation)),
                             evaluation_sha256=sha256(suffix_path)))
        for size in SIZES:
            features.append(dict(trace=name, cache_size_objects=size, **metrics,
                                 capacity_to_prefix_unique=size / metrics["prefix_unique"]))
        reuse.extend(dict(trace=name, requests_per_object=count, objects=histogram[count])
                     for count in sorted(histogram))

    (out / "trace_metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")
    (root / "task5_holdouts.json").write_text(json.dumps(
        {name: BASE_URL + key for name, key in HELD_OUT.items()}, indent=2) + "\n")
    write_csv(out / "workload_features.csv", features)
    write_csv(out / "reuse_frequency.csv", reuse)
    rows = measure(replay, inputs, configs)
    write_csv(out / "candidate_results.csv", rows)
    default = rows[0]["config"]
    best = []
    for feature in features:
        trace, size = feature["trace"], feature["cache_size_objects"]
        options = [r for r in rows if r["trace"] == trace and r["cache_size_objects"] == size]
        best.append(best_configuration(options, default))
    write_csv(out / "best_configurations.csv", best)


if __name__ == "__main__":
    use_project_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("results/task4"))
    download(parser.parse_args().output_dir / "downloads")
