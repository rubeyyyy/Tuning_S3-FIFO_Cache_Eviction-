# Tuning S3-FIFO Cache Eviction

**CSCE 555 Operating Systems research project**

This project compares FIFO, LRU, SIEVE and S3-FIFO, measures how S3-FIFO parameters affect request misses, and evaluates a workload-aware selector on development and unseen traces. Read the [final research report](FINAL_REPORT.md) and [deliverables manifest](DELIVERABLES.md).

## Repository structure

| Location | Purpose |
| --- | --- |
| `TASK2.md` through `TASK7.md` | Workload study, parameter sweeps, grouped validation, holdout evaluation, audit and submission notes |
| `scripts/` | Build, trace acquisition, experiment, selector, plotting and audit scripts |
| `results/baseline.csv`, `results/task2/` | Baseline measurements and full-sample workload statistics |
| `results/task3/`, `results/task4/`, `results/task5/` | Sweeps, development and held-out results with commands, raw summaries and provenance |
| `results/task6/report_assets/` | Final figures and consolidated Markdown and CSV tables |
| `vendor/libCacheSim/`, `build/` | Local simulator checkout and build |

## Dependencies and setup

Run from the project root. The original environment used Ubuntu 26.04.

```bash
sudo apt-get update
sudo apt-get install -y git build-essential pkg-config cmake libglib2.0-dev libzstd-dev python3 python3-matplotlib zstd
git clone https://github.com/1a1a11a/libCacheSim.git vendor/libCacheSim
git -C vendor/libCacheSim checkout --detach 40fb623af3793fbe5736bda9a35488d0f366ef6e
bash scripts/build.sh
source scripts/env.sh
```

Skip clone and checkout when the clean pinned source is present. For project-local build dependencies on Ubuntu 26.04 amd64, use `bash scripts/install_local_deps.sh` with the compiler, Make, CMake, pkg-config, Python and matplotlib already installed. The frozen holdout and audit checks require the archived simulator's SHA-256. Its expected digest and source revision are in [Task 4 provenance](results/task4/provenance.json). Build-environment differences can change binary hashes. Record any mismatch with the archived digest.

## Datasets and preprocessing

The pinned upstream checkout supplies CloudPhysics (`cloudPhysicsIO.txt`) and Twitter cluster52 (`twitter_cluster52.csv`). The baseline scripts validate their SHA-256 values and use the entire samples. Twitter CSV parsing uses numeric object IDs and skips the header. [Original Twitter release](https://github.com/twitter/cache-trace)

Six additional development traces and four separate held-out traces come from the public cacheMon collection. The acquisition scripts request the first 4 MiB of each compressed OracleGeneral object, then decode 200,000 records. Replays retain one numeric object ID per line in request order and use unit object sizes. The first 20,000 requests supply profile features. The remaining requests form a separate cold replay. Development and holdout metadata record source URLs, format, counts and hashes. [Public archive](https://github.com/cacheMon/cache_dataset) · [Development metadata](results/task4/phase_b/trace_metadata.json) · [Held-out metadata](results/task5/trace_metadata.json)

## Reproduce Tasks 1–6

Tasks 1 and 2 write fixed paths. Run them in a scratch tree to preserve the archived outputs. This shares the built simulator and trace files and copies the historical scripts.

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

Run the remaining commands from the project root with fresh output paths. Task 4 builds on the archived Task 3 small-queue results. Task 5 uses the archived frozen Task 4 files and requires verified copies of the original development ranges for the overlap check. Task 6 audits the canonical archived results.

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

Substitute `results/task4/downloads` for the Task 5 development path if the original local ranges are present. See [Task 5](TASK5.md) for a standalone acquisition command for development ranges. Per-case command lines, checksum snapshots and logs are stored alongside the archived CSVs.

## Workload-aware selector

The [selector implementation](scripts/task4_selector.py) learns a constant override or one prefix feature threshold and validates it with trace-grouped folds. A conservative regression gate requires support across validation traces before enabling an override. The final fit failed the gate. The [frozen policy](results/task4/phase_c/frozen_selector.json) returns 10% small queue, 90% ghost queue, and promotion threshold 2.

```bash
python3 scripts/task4_selector.py select \
  results/task4/phase_c/frozen_selector.json \
  vendor/libCacheSim/data/cloudPhysicsIO.txt 1000
```

## Findings and limitations

Default S3-FIFO had the lowest miss ratio in five of six baseline cases. On the independent development traces, offline best gained 0.4511 percentage points and the nested grouped selector gained 0.0022 points on average, with one 1.07-point regression. On unseen traces the frozen selector tied default in all 12 cases, and the retrospective offline best gained 0.4050 points on average. Development and held-out means describe separate protocols.

The study uses a finite grid, short excerpts from a limited number of families, unit object sizes and cold caches. Request miss ratio is the primary metric. No production throughput, latency or actual metadata memory measurements were collected. The fixed grid reveals retrospective headroom and the evaluated selector did not establish reliable out-of-trace gains.
