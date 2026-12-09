"""Plot measured Task 4 sweep and development validation results."""
import argparse
from pathlib import Path

import matplotlib.pyplot as plt

from run_task4 import BASELINES, SIZES, read_csv


def sweeps(root):
    out = root / "phase_a"
    fig, axes = plt.subplots(2, 2, figsize=(10, 7), layout="constrained")
    for family, field, label, default, panels in (
        ("ghost", "ghost_ratio", "Ghost queue ratio (%)", 90, axes[0]),
        ("promotion", "promotion_threshold", "Promotion threshold (hits)", 2, axes[1]),
    ):
        data = read_csv(out / f"{family}_sweep.csv")
        for ax, (trace, (_, _, name)) in zip(panels, BASELINES.items()):
            for size in SIZES:
                rows = [r for r in data if r["trace"] == trace and int(r["cache_size_objects"]) == size]
                x = [float(r[field]) * (100 if family == "ghost" else 1) for r in rows]
                y = [float(r["miss_ratio"]) * 100 for r in rows]
                ax.plot(x, y, marker="o", label=f"{size:,} objects")
            ax.axvline(default, color="gray", linestyle="--", linewidth=1, label="Default")
            ax.set(title=name, xlabel=label, ylabel="Miss ratio (%)", xticks=x)
            ax.grid(axis="y", alpha=.25)
            ax.legend()
    fig.savefig(out / "parameter_sweeps.png", dpi=170)
    plt.close(fig)

    data = read_csv(out / "combinations.csv")
    configs = list(dict.fromkeys(r["config"] for r in data))
    fig, ax = plt.subplots(figsize=(9.5, 5), layout="constrained")
    matrix = [[float(r["improvement_pp"]) for r in data if r["config"] == config] for config in configs]
    scale = max(abs(x) for row in matrix for x in row)
    heat = ax.imshow(matrix, cmap="RdBu", vmin=-scale, vmax=scale, aspect="auto")
    ax.set_xticks(range(6), [f"{name}\n{size:,}" for _, _, name in BASELINES.values() for size in SIZES])
    ax.set_yticks(range(len(configs)), configs)
    ax.set(xlabel="Workload and cache capacity (objects)", ylabel="Configuration")
    for i, row in enumerate(matrix):
        for j, value in enumerate(row):
            ax.text(j, i, f"{value:+.2f}", ha="center", va="center",
                    color="white" if abs(value) > scale * .55 else "black")
    fig.colorbar(heat, ax=ax, label="Miss ratio reduction vs. default (pp)")
    fig.savefig(out / "combinations.png", dpi=170)
    plt.close(fig)


def validation(root):
    out = root / "phase_c"
    rows = read_csv(out / "development_validation.csv")
    traces = list(dict.fromkeys(r["trace"] for r in rows))
    fig, axes = plt.subplots(1, 3, figsize=(13, 5.7), sharex=True, sharey=True, layout="constrained")
    for ax, size in zip(axes, SIZES):
        cases = [r for r in rows if int(r["cache_size_objects"]) == size]
        for offset, field, label, color in (
            (-.14, "offline_improvement_pp", "Offline best", "#277e8a"),
            (.14, "selected_improvement_pp", "Workload-aware (held-out folds)", "#b54f35"),
        ):
            ax.barh([i + offset for i in range(len(traces))], [float(r[field]) for r in cases],
                    height=.25, color=color, label=label)
        chosen = [i + .14 for i, r in enumerate(cases) if float(r["selected_improvement_pp"]) == 0]
        ax.scatter([0] * len(chosen), chosen, s=14, color="#b54f35", zorder=3)
        ax.axvline(0, color="black", linewidth=.8, label="Default")
        ax.set(title=f"{size:,} objects", xlabel="Miss ratio reduction (pp)")
        ax.grid(axis="x", alpha=.25)
    axes[0].set_yticks(range(len(traces)), traces)
    axes[0].invert_yaxis()
    axes[-1].legend(loc="lower right", fontsize="small")
    fig.savefig(out / "development_comparison.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    from run_baseline import use_project_root

    use_project_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("results/task4"))
    args = parser.parse_args()
    sweeps(args.output_dir)
    validation(args.output_dir)
