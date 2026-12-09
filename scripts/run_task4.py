"""Run Task 4 simulations against the pinned libCacheSim binary."""
import argparse
import csv
import json
import re
import shlex
import subprocess
from decimal import Decimal
from itertools import product
from pathlib import Path

from run_baseline import REVISION, SIZES, output, use_project_root
from run_task2 import CSV_PARAMS, TRACE_DIR, TRACES, sha256, write_csv
from run_task3 import BASELINES, SIMULATOR

DEFAULT = ("0.10", "0.90", 2)
GHOST = [("0.10", ratio, 2) for ratio in ("0.00", "0.25", "0.50", "0.90", "1.00")]
PROMOTION = [("0.10", "0.90", threshold) for threshold in (1, 2, 3)]


def read_csv(path):
    with Path(path).open() as file:
        return list(csv.DictReader(file))


def config_id(config):
    small, ghost, threshold = config
    return f"s{int(Decimal(small)*100):02d}_g{int(Decimal(ghost)*100):02d}_p{threshold}"


def parameters(config):
    small, ghost, threshold = config
    return f"small-size-ratio={small},ghost-size-ratio={ghost},move-to-main-threshold={threshold}"


def parse_s3fifo_summary(summary_text, path, size, requests, small, threshold):
    """Return the miss ratio, or None when the summary is not the expected line."""
    prefix = f"{path} S3FIFO-{Decimal(small):.4f}-{threshold} cache size"
    match = re.fullmatch(re.escape(prefix) + rf"\s+{size},\s+{requests} req, "
                         r"miss ratio ([01]\.\d{4}), throughput [\d.]+ MQPS",
                         summary_text.strip())
    if not match or Decimal(match[1]) > 1:
        return None
    return match[1]


class Replay:
    def __init__(self, out):
        self.out = out
        (out / "logs").mkdir(parents=True)
        self.checked = set()
        self.results = {}

    def command(self, cmd):
        with (self.out / "commands.txt").open("a") as file:
            file.write(shlex.join(cmd) + "\n")

    def verify(self, config):
        if config in self.checked:
            return
        cmd = [str(SIMULATOR), str(TRACE_DIR / "cloudPhysicsIO.txt"), "txt", "s3fifo", "1000",
               "--output", str(self.out / "probe.txt"),
               "--eviction-params", parameters(config) + ",print=1"]
        self.command(cmd)
        actual = output(*cmd)
        small, ghost, threshold = config
        expected = (
            f"parameters: small-size-ratio={Decimal(small):.4f},"
            f"ghost-size-ratio={Decimal(ghost):.4f},move-to-main-threshold={threshold}"
        )
        if actual != expected:
            raise RuntimeError(f"Parameter verification failed: {actual}")
        with (self.out / "parameter_checks.txt").open("a") as file:
            file.write(actual + "\n")
        self.checked.add(config)

    def run(self, trace, path, requests, size, config):
        key = (trace, size, config)
        if key in self.results:
            return self.results[key]
        self.verify(config)
        ident = config_id(config)
        summary = self.out / "logs" / f"{trace}_{size}_{ident}.txt"
        cmd = [str(SIMULATOR), str(path), path.suffix[1:], "s3fifo", str(size)]
        if path.suffix == ".csv":
            cmd += ["-t", CSV_PARAMS]
        cmd += ["--ignore-obj-size", "1", "--num-thread", "1", "--warmup-sec", "-1",
                "--consider-obj-metadata", "0", "--print-head-req", "0",
                "--eviction-params", parameters(config), "--output", str(summary)]
        self.command(cmd)
        with summary.with_suffix(".log").open("w") as log:
            subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=90)
        small, ghost, threshold = config
        ratio = parse_s3fifo_summary(summary.read_text(), path, size, requests, small, threshold)
        if ratio is None:
            raise RuntimeError(f"Invalid summary: {summary}")
        slots = int(size * Decimal(ghost))
        row = dict(trace=trace, cache_size_objects=size, requests=requests, config=ident,
                   small_ratio=small, ghost_ratio=ghost, promotion_threshold=threshold,
                   ghost_target_entries=slots, ghost_id_bytes_at_capacity=8 * slots,
                   miss_ratio=ratio, raw_output=str(summary))
        self.results[key] = row
        return row


def measure(replay, inputs, configs):
    rows = []
    for (trace, path, requests), size in product(inputs, SIZES):
        default = replay.run(trace, path, requests, size, DEFAULT)
        ref = Decimal(default["miss_ratio"])
        for config in configs:
            row = replay.run(trace, path, requests, size, config)
            delta = ref - Decimal(row["miss_ratio"])
            rows.append(dict(**row, default_miss_ratio=default["miss_ratio"],
                             improvement_pp=f"{100 * delta:.2f}",
                             relative_improvement_pct=f"{100 * delta / ref:.4f}" if ref else ""))
        print(f"{trace}: {size} objects, {len(configs)} configurations", flush=True)
    return rows


def alternatives(rows, field, default_value, count):
    """Rank non-default settings by mean improvement on the six full-trace cases."""
    values = {row[field] for row in rows} - {default_value}
    return sorted(values, key=lambda value: (
        -sum(Decimal(r["improvement_pp"]) for r in rows if r[field] == value), value
    ))[:count]


def phase_a(out):
    replay = Replay(out)
    inputs = [(trace, TRACE_DIR / trace, info[1]) for trace, info in BASELINES.items()]
    for trace, path, requests in inputs:
        path_csv = BASELINES[trace][0]
        expected = {int(r["cache_size_objects"]): r["miss_ratio"]
                    for r in read_csv(path_csv) if r["algorithm"] == "s3fifo"}
        for size in SIZES:
            if replay.run(trace, path, requests, size, DEFAULT)["miss_ratio"] != expected[size]:
                raise RuntimeError(f"Baseline mismatch: {trace}, {size}")
    ghost_rows = measure(replay, inputs, GHOST)
    promotion_rows = measure(replay, inputs, PROMOTION)
    write_csv(out / "ghost_sweep.csv", ghost_rows)
    write_csv(out / "promotion_sweep.csv", promotion_rows)

    small = alternatives(read_csv("results/task3/small_queue_sweep.csv"),
                         "small_queue_fraction", "0.10", 1)[0]
    ghosts = alternatives(ghost_rows, "ghost_ratio", "0.90", 2)
    threshold = alternatives(promotion_rows, "promotion_threshold", 2, 1)[0]
    combo = [DEFAULT, (small, "0.90", 2)]
    for ghost in ghosts:
        combo += [("0.10", ghost, 2), ("0.10", ghost, threshold),
                  (small, ghost, threshold)]
    combo += [("0.10", "0.90", threshold)]
    write_csv(out / "combinations.csv", measure(replay, inputs, combo))
    candidates = list(dict.fromkeys([DEFAULT, *GHOST, *PROMOTION, *combo]))
    (out / "candidates.json").write_text(json.dumps(candidates, indent=2) + "\n")


def provenance():
    if output("git", "-C", "vendor/libCacheSim", "rev-parse", "HEAD") != REVISION or output(
        "git", "-C", "vendor/libCacheSim", "status", "--porcelain"
    ):
        raise RuntimeError("Expected a clean pinned libCacheSim checkout")
    for trace, expected in TRACES.items():
        if sha256(TRACE_DIR / trace) != expected:
            raise RuntimeError(f"Trace checksum mismatch: {trace}")
    return dict(libCacheSim_revision=REVISION, simulator_sha256=sha256(SIMULATOR),
                bundled_trace_sha256=TRACES)


def main():
    use_project_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["a", "b"])
    parser.add_argument("--output-dir", type=Path, default=Path("results/task4"))
    args = parser.parse_args()
    info = provenance()
    if args.phase == "a":
        phase_a(args.output_dir / "phase_a")
        (args.output_dir / "provenance.json").write_text(json.dumps(info, indent=2) + "\n")
    else:
        from task4_development import phase_b
        phase_b(args.output_dir)


if __name__ == "__main__":
    main()
