"""Verify the midterm S3-FIFO baseline and sweep the small queue fraction."""

import argparse
import csv
import json
import re
import shlex
import subprocess
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from run_baseline import REVISION, SIZES, output, use_project_root
from run_task2 import CSV_PARAMS, TRACE_DIR, TRACES, sha256, write_csv

SIMULATOR = Path("build/bin/cachesim")
FRACTIONS = ("0.05", "0.10", "0.20", "0.30")
BASELINES = {
    "cloudPhysicsIO.txt": (Path("results/baseline.csv"), 113872, "CloudPhysics"),
    "twitter_cluster52.csv": (
        Path("results/task2/twitter_baseline.csv"), 1000000, "Twitter cluster52"
    ),
}


def parse_s3fifo_summary(summary, trace_path, size, requests, fraction, source):
    """Return the miss ratio and effective small-queue fraction for one summary."""
    effective_fraction = Decimal(fraction or "0.10")
    prefix = f"{trace_path} S3FIFO-{effective_fraction:.4f}-2 cache size"
    text = summary.strip()
    match = re.fullmatch(
        re.escape(prefix) + rf"\s+{size},\s+{requests} req, "
        r"miss ratio ([01]\.\d{4}), throughput [\d.]+ MQPS", text
    )
    if not match or Decimal(match[1]) > 1:
        raise RuntimeError(f"Unexpected simulator output in {source}: {text!r}")
    return match[1], effective_fraction


def replay(trace, size, fraction, out, commands):
    setting = fraction.replace(".", "") if fraction else "default"
    stem = f"{Path(trace).stem}_{size}_{setting}"
    summary_path = out / "logs" / f"{stem}.txt"
    trace_path = TRACE_DIR / trace
    trace_type = trace_path.suffix[1:]
    command = [str(SIMULATOR), str(trace_path), trace_type, "s3fifo", str(size)]
    if trace_type == "csv":
        command.extend(["-t", CSV_PARAMS])
    command.extend([
        "--ignore-obj-size", "1", "--num-thread", "1", "--warmup-sec", "-1",
        "--consider-obj-metadata", "0", "--print-head-req", "0",
        "--output", str(summary_path),
    ])
    if fraction:
        command.extend(["--eviction-params", f"small-size-ratio={fraction}"])
    commands.append(shlex.join(command))
    with summary_path.with_suffix(".log").open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)

    requests = BASELINES[trace][1]
    summary = summary_path.read_text()
    ratio, effective_fraction = parse_s3fifo_summary(
        summary, trace_path, size, requests, fraction, summary_path)
    print(summary.strip(), flush=True)
    return dict(
        trace=trace, cache_size_objects=size, requests=requests,
        small_queue_fraction=f"{effective_fraction:.2f}",
        small_queue_target_objects=int(size * effective_fraction),
        miss_ratio=ratio, raw_output=str(summary_path),
    )


def verify_parameters(out, commands):
    cli = [str(SIMULATOR), str(TRACE_DIR / next(iter(BASELINES))), "txt", "s3fifo", "1000"]
    with (out / "parameter_checks.txt").open("w") as log:
        for fraction in FRACTIONS:
            command = cli + [
                "--output", str(out / "logs" / "parameter_probe.txt"),
                "--eviction-params", f"small-size-ratio={fraction},print=1",
            ]
            commands.append(shlex.join(command))
            params = output(*command)
            log.write(f"{shlex.join(command)}\n{params}\n\n")
            expected = (
                f"parameters: small-size-ratio={Decimal(fraction):.4f},"
                "ghost-size-ratio=0.9000,move-to-main-threshold=2"
            )
            if params != expected:
                raise RuntimeError(f"Unexpected effective parameters: {params!r}")


def plot_sweep(rows, out):
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(10, 4.5), layout="constrained")
    for ax, (trace, (_, _, label)) in zip(axes, BASELINES.items()):
        ax.axvline(10, color="gray", linestyle="--", linewidth=1, label="Default fraction")
        for size in SIZES:
            points = [row for row in rows if row["trace"] == trace
                      and row["cache_size_objects"] == size]
            ax.plot(
                [float(row["small_queue_fraction"]) * 100 for row in points],
                [float(row["miss_ratio"]) * 100 for row in points],
                marker="o", label=f"{size:,} objects",
            )
        ax.set(title=label, xlabel="Small queue fraction (%)", ylabel="Miss ratio (%)",
               xticks=[5, 10, 20, 30])
        ax.grid(axis="y", alpha=0.25)
        ax.legend()
    fig.savefig(out / "small_queue_sweep.png", dpi=180)
    plt.close(fig)


def main():
    use_project_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("results/task3"),
                        help="New directory for this run")
    out = parser.parse_args().output_dir
    revision = output("git", "-C", "vendor/libCacheSim", "rev-parse", "HEAD")
    if revision != REVISION or output("git", "-C", "vendor/libCacheSim", "status", "--porcelain"):
        raise RuntimeError("Expected the clean, pinned midterm libCacheSim source")
    for trace, checksum in TRACES.items():
        if sha256(TRACE_DIR / trace) != checksum:
            raise RuntimeError(f"Trace checksum mismatch for {trace}")

    try:
        out.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        parser.error(f"Output directory already exists: {out}")
    (out / "logs").mkdir()
    commands, defaults, rows, best = [], [], [], []
    verify_parameters(out, commands)
    for trace, (baseline_path, requests, _) in BASELINES.items():
        with baseline_path.open() as file:
            baseline = {
                int(row["cache_size_objects"]): row for row in csv.DictReader(file)
                if row["algorithm"] == "s3fifo" and row["trace"] == trace
            }
        for size in SIZES:
            row = replay(trace, size, None, out, commands)
            expected = baseline[size]
            if row["miss_ratio"] != expected["miss_ratio"] or requests != int(expected["requests"]):
                raise RuntimeError(f"Default replay differs from {baseline_path}: {row}")
            defaults.append(dict(
                **row, baseline_miss_ratio=expected["miss_ratio"],
                baseline_csv=str(baseline_path),
            ))
    write_csv(out / "default_verification.csv", defaults)

    for default in defaults:
        trace, size = default["trace"], default["cache_size_objects"]
        reference = Decimal(default["miss_ratio"])
        candidates = []
        for fraction in FRACTIONS:
            row = replay(trace, size, fraction, out, commands)
            measured = Decimal(row["miss_ratio"])
            if fraction == "0.10" and measured != reference:
                raise RuntimeError(f"Explicit 10% differs from the implicit default: {row}")
            reduction = reference - measured
            row.update(
                default_miss_ratio=f"{reference:.4f}",
                improvement_pp=f"{100 * reduction:.2f}",
                relative_improvement_pct=f"{100 * reduction / reference:.4f}",
            )
            candidates.append(row)
        lowest = min(row["miss_ratio"] for row in candidates)
        best.extend(row for row in candidates if row["miss_ratio"] == lowest)
        rows.extend(candidates)

    write_csv(out / "small_queue_sweep.csv", rows)
    write_csv(out / "best_settings.csv", best)
    (out / "commands.txt").write_text("\n".join(commands) + "\n")
    metadata = dict(
        measured_at_utc=datetime.now(timezone.utc).isoformat(),
        upstream_commit=revision, simulator_sha256=sha256(SIMULATOR),
        trace_sha256=TRACES,
        baseline_sha256={str(path): sha256(path) for path, _, _ in BASELINES.values()},
        cache_sizes_objects=SIZES, small_queue_fractions=FRACTIONS,
        ghost_size_ratio="0.90", move_to_main_threshold=2,
        miss_ratio_decimal_places=4,
    )
    (out / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")
    plot_sweep(rows, out)


if __name__ == "__main__":
    main()
