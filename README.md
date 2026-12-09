# Tuning S3-FIFO Cache Eviction

Welcome to Tuning S3-FIFO Cache Eviction, a CSCE 555 Operating Systems research project built with Python and [libCacheSim](https://github.com/1a1a11a/libCacheSim). The project replays public cache traces through FIFO, LRU, SIEVE, and S3-FIFO, measures how S3-FIFO's queue sizes and promotion threshold change request miss ratios, and tests a workload-aware selector on development traces and on traces it did not see during fitting. The selector is a research check. It did not replace the upstream default.

## Table of Contents

- [Results](#results)
- [Editor Setup](#editor-setup)
- [Development Setup](#development-setup)
- [Project Configuration](#project-configuration)
- [Datasets](#datasets)
- [Running the Experiments Locally](#running-the-experiments-locally)
- [Workload-Aware Selector](#workload-aware-selector)
- [About Cache Eviction](#about-cache-eviction)
- [S3-FIFO](#s3-fifo)
- [Build](#build)
- [Findings and Limitations](#findings-and-limitations)

## Results

Archived figures live in [`results/task6/report_assets/figures/`](results/task6/report_assets/figures/). The baseline comparison is below. Connecting lines are visual guides between the measured cache sizes.

![Miss ratios for FIFO, LRU, SIEVE, and default S3-FIFO](results/task6/report_assets/figures/01_baseline.png)

Small-queue, ghost, promotion, and held-out figures are in the same folder. Consolidated tables are in [`results/task6/report_assets/tables/`](results/task6/report_assets/tables/).

## Editor Setup

The experiment scripts are Python 3. Plotting uses matplotlib. The checks under `tests/` use the standard-library `unittest` module. No separate formatter or lint package is configured for this repo.

Run commands from the project root so relative paths such as `build/bin/cachesim` and `results/` resolve.

## Development Setup

### Prerequisites

- Git
- A C toolchain, pkg-config, and CMake
- GLib (`libglib2.0-dev`) and zstd (`libzstd-dev`, plus the `zstd` CLI for trace decoding)
- Python 3 and `python3-matplotlib`

> The archived runs used Ubuntu 26.04. On that platform, `bash scripts/install_local_deps.sh` can install the project-local build dependencies when the compiler, Make, CMake, pkg-config, Python, and matplotlib are already present.

The repo is organized like this:

| Path | Project | Role |
| --- | --- | --- |
| `TASK2.md` through `TASK7.md` | Task notes | Workload study, parameter sweeps, grouped validation, holdout evaluation, audit and submission notes |
| [`scripts/`](scripts/) | Experiment runners | Build the simulator, replay traces, fit the selector, and draw figures |
| `vendor/libCacheSim/`, `build/` | libCacheSim | Unmodified cache simulator. Not committed until you clone and build it |
| [`results/`](results/) | Archived measurements | CSVs, raw summaries, provenance, and figures from the recorded runs |
| [`tests/`](tests/) | Recorded-result checks | Confirm the parsers and the frozen selector still match the saved outputs |

libCacheSim is not modified by this project. The runners call `build/bin/cachesim`.

## Project Configuration

There is no secrets file. The experiment is pinned by the simulator revision, the cache sizes, and the S3-FIFO parameters.

The simulator checkout is commit `40fb623af3793fbe5736bda9a35488d0f366ef6e` from [libCacheSim](https://github.com/1a1a11a/libCacheSim). Every replay uses an empty cache, one thread, object capacity rather than bytes, and unit object size. The sizes are 1,000, 5,000, and 10,000 objects.

Default S3-FIFO parameters, and the parameters the frozen selector returns:

```text
small-size-ratio=0.10
ghost-size-ratio=0.90
move-to-main-threshold=2
```

Task 3 changes only `small-size-ratio` (0.05, 0.10, 0.20, 0.30). Task 4 also sweeps the ghost ratio and the promotion threshold, then keeps a short candidate list. The expected simulator digest for the archived holdout and audit checks is in [`results/task4/provenance.json`](results/task4/provenance.json). A different build machine can change that binary hash. Record the mismatch rather than treating it as a new measurement.

Before running Python, load the local environment when you used `scripts/install_local_deps.sh`:

```bash
source scripts/env.sh
```

## Datasets

Two trace families are used. The runners check checksums and the pinned source revision before a replay. They keep request order and do not resample.

**Bundled libCacheSim samples** are CloudPhysics (`cloudPhysicsIO.txt`, 113,872 requests) and Twitter cluster52 (`twitter_cluster52.csv`, 1,000,000 requests). Twitter rows are numeric object IDs with a header. The original production traces are described in the [Twitter cache-trace release](https://github.com/twitter/cache-trace). These experiments use libCacheSim's samples, not the full week-long release.

**cacheMon excerpts** add six development traces and four held-out traces from the [public cache dataset](https://github.com/cacheMon/cache_dataset). Acquisition reads the first 4 MiB of each compressed OracleGeneral object and decodes 200,000 records. The first 20,000 requests are profile features only. The remaining requests are a separate cold replay. Source URLs and hashes are in [`results/task4/phase_b/trace_metadata.json`](results/task4/phase_b/trace_metadata.json) and [`results/task5/trace_metadata.json`](results/task5/trace_metadata.json).

## Running the Experiments Locally

From the project root, after the simulator is built. Tasks 1 and 2 write fixed paths under `results/`. Run them in a scratch tree so the archived CSVs stay in place.

### 1. Replay the baseline without overwriting archived outputs

```bash
project_root=$PWD
baseline_replay=$(mktemp -d)
cp -r scripts "$baseline_replay/"
ln -s "$project_root/vendor" "$baseline_replay/vendor"
ln -s "$project_root/build" "$baseline_replay/build"
(
  cd "$baseline_replay"
  python3 scripts/run_baseline.py
  python3 scripts/plot_baseline.py
  python3 scripts/run_task2.py
  python3 scripts/plot_task2.py
)
```

### 2. Replay the later tasks into fresh directories

Task 4 reads the archived Task 3 small-queue table. Task 5 reads the archived frozen Task 4 files and checks them against the original development downloads. Task 6 audits the archived results and does not rerun the simulator.

```bash
# Task 3
python3 scripts/run_task3.py --output-dir results/task3-replay

# Task 4
python3 scripts/run_task4.py a --output-dir results/task4-replay
python3 scripts/task4_development.py --output-dir results/task4-replay
python3 scripts/run_task4.py b --output-dir results/task4-replay
python3 scripts/task4_selector.py train --output-dir results/task4-replay
python3 scripts/plot_task4.py --output-dir results/task4-replay

# Task 5
python3 scripts/run_task5.py acquire --output-dir results/task5-replay
python3 scripts/run_task5.py evaluate --output-dir results/task5-replay \
  --development-downloads results/task4-replay/downloads
python3 scripts/plot_task5.py --output-dir results/task5-replay

# Task 6, using the archived results
python3 scripts/run_task6.py --output-dir results/task6-replay
```

If the original development ranges are already in `results/task4/downloads`, pass that path to Task 5 instead of `results/task4-replay/downloads`.

### 3. Check the recorded outputs

```bash
python3 -m unittest tests.test_recorded_behavior -v
```

These tests parse the saved simulator logs and confirm the frozen selector. They do not replay traces.

## Workload-Aware Selector

The selector in [`scripts/task4_selector.py`](scripts/task4_selector.py) may learn either one configuration for every trace or a single threshold on one prefix feature. Leave-one-trace-out folds have to support an override before it is kept. The fit did not pass that gate, so the [frozen policy](results/task4/phase_c/frozen_selector.json) always returns the default: 10% small queue, 90% ghost queue, and promotion threshold 2.

```bash
python3 scripts/task4_selector.py select \
  results/task4/phase_c/frozen_selector.json \
  vendor/libCacheSim/data/cloudPhysicsIO.txt 1000
```

## About Cache Eviction

A cache holds a limited number of objects. When a requested object is already there, the request is a hit. When it is missing, the cache loads it. If the cache is full, it must remove some resident object first. That removal is an eviction, and the policy is the rule that picks which object to remove.

This project compares four policies on the same traces and the same object capacities:

| Policy | Rule |
| --- | --- |
| **FIFO** | Remove the object that has been in the cache the longest |
| **LRU** | Remove the object that has gone the longest without another request |
| **SIEVE** | Walk a queue and keep objects that were reused after they entered |
| **S3-FIFO** | Filter new objects in a small FIFO, keep reused objects in a main FIFO, and remember recently rejected IDs in a ghost queue |

Miss ratio is the share of requests that were not served from the cache. A miss ratio of 0.83 means 83% of requests missed. These runs report request miss ratio with every object counted as size 1. They are not byte miss ratios and they are not equal-RAM comparisons.

## S3-FIFO

S3-FIFO keeps objects in two FIFO queues and remembers recently rejected IDs in a third. A hit increments a counter and leaves the object where it is in line.

| Queue | Default | What it stores |
| --- | --- | --- |
| **Small FIFO** | 10% of the cache | New objects on probation |
| **Main FIFO** | The other 90% | Objects that were reused enough to keep |
| **Ghost FIFO** | 0.9× the cache, IDs only | Objects just discarded from the small queue |

An unknown object enters the small queue with frequency 0. Each later request while it is still there adds 1. When it reaches the end of the small queue, a frequency of at least 2 moves it to the main queue. A lower frequency discards the object and writes its ID into the ghost queue. A later request for a ghost ID is still a miss, but the reloaded object skips probation and enters the main queue. In the main queue, an object that was used during its pass through the queue is placed at the front again with a lower count. An object whose count is 0 is discarded and is not written to the ghost queue.

The three parameters are the probation size (`small-size-ratio`), how many rejected IDs to remember (`ghost-size-ratio`), and how many hits in the small queue are required before promotion (`move-to-main-threshold`). Parameter tuning means replaying the same traces with other values of those three numbers. Workload-aware selection means choosing a value from the first 20,000 requests instead of always using 0.10, 0.90, and 2.

## Build

From the project root:

```bash
sudo apt-get update
sudo apt-get install -y git build-essential pkg-config cmake libglib2.0-dev libzstd-dev python3 python3-matplotlib zstd
git clone https://github.com/1a1a11a/libCacheSim.git vendor/libCacheSim
git -C vendor/libCacheSim checkout --detach 40fb623af3793fbe5736bda9a35488d0f366ef6e
bash scripts/build.sh
source scripts/env.sh
```

Skip the clone and checkout when that clean pinned checkout is already present. `bash scripts/build.sh` configures and builds `build/bin/cachesim`. The eviction policies inside libCacheSim are left as upstream wrote them.

## Findings and Limitations

Default S3-FIFO had the lowest miss ratio in five of six baseline cases. On the independent development traces, the offline best candidate gained 0.4511 percentage points on average. The nested grouped selector gained 0.0022 points on average and had one regression of 1.07 points. On unseen traces the frozen selector tied the default in all 12 cases. The retrospective offline best on those traces gained 0.4050 points on average. The development mean and the held-out mean come from separate protocols.

The study uses a finite parameter grid, short excerpts from a limited number of trace families, unit object sizes, and cold caches. Request miss ratio is the primary metric. The runs did not measure production throughput, latency, or the real memory used by policy metadata. The grid shows that another setting can be better after the fact. The selector did not turn that headroom into a reliable gain on traces it had not used for fitting.
