"""Create held-out miss-ratio, tuning-headroom and configuration figures."""
import argparse
from itertools import cycle
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

from run_task4 import SIZES, read_csv

LABELS = {
    "msr_web_2": "MSR web_2",
    "wiki_2019u": "Wikimedia 2019u",
    "twitter_cluster13": "Twitter cluster13",
    "meta_rnha": "Meta rnha",
}
COLORS = ("#266c9c", "#b54b38", "#347452", "#785090")
MARKERS = {1000: "o", 5000: "s", 10000: "^"}


def save(fig, out, name):
    fig.savefig(out / f"{name}.png", dpi=240, facecolor="white")
    plt.close(fig)


def plot_ratios(data, out):
    fig, axes = plt.subplots(2, 2, figsize=(9, 6.3), sharey=True, layout="constrained")
    for ax, (trace, rows) in zip(axes.flat, data.items()):
        x = list(range(len(rows)))
        for field, label, color, marker, style in (
            ("default_miss_ratio", "Default and frozen selector", "#26384a", "o", "-"),
            ("offline_miss_ratio", "Offline best (retrospective)", "#bd4f36", "x", "--"),
        ):
            ax.plot(x, [float(r[field]) for r in rows], marker=marker,
                    linestyle=style, linewidth=1.7, label=label, color=color)
        ax.set(title=LABELS[trace], xticks=x, xticklabels=[f"{s:,}" for s in SIZES])
        ax.yaxis.set_major_formatter(PercentFormatter(1))
        ax.grid(axis="y", alpha=.25)
    axes[0, 0].set_ylim(.60, 1.02)
    fig.supxlabel("Cache capacity (objects)")
    fig.supylabel("Request miss ratio")
    axes[0, 0].legend(loc="best", fontsize=8)
    save(fig, out, "miss_ratio_comparison")


def plot_gains(data, out):
    fig, ax = plt.subplots(figsize=(9, 4.8), layout="constrained")
    x = list(range(len(SIZES)))
    for i, ((trace, rows), color) in enumerate(zip(data.items(), cycle(COLORS))):
        pos = [j + .19 * (i - 1.5) for j in x]
        gains = [float(r["offline_improvement_pp"]) for r in rows]
        ax.bar(pos, gains, width=.17, label=LABELS[trace], color=color, zorder=2)
        ax.scatter([p for p, g in zip(pos, gains) if g == 0], [0] * gains.count(0),
                   s=17, color=color, zorder=4)
    ax.axhline(0, color="#333333", linewidth=1, label="Default and frozen selector")
    ax.set(xlabel="Cache capacity (objects)", ylabel="Miss ratio reduction (pp)",
           xticks=x, xticklabels=[f"{s:,}" for s in SIZES])
    ax.grid(axis="y", alpha=.25)
    ax.legend(ncol=2, fontsize=8)
    save(fig, out, "offline_tuning_opportunity")


def plot_configs(data, out):
    fig, ax = plt.subplots(figsize=(8, 4.2), layout="constrained")
    ax.set(xlim=(0, 3), ylim=(len(data), 0),
           xticks=[.5, 1.5, 2.5], xticklabels=[f"{s:,}" for s in SIZES],
           yticks=[i + .5 for i in range(len(data))],
           yticklabels=[LABELS[t] for t in data], xlabel="Cache capacity (objects)",
           title="Offline best  ·  small queue / ghost queue / promotion threshold")
    choices = dict.fromkeys(r["offline_config"] for rows in data.values() for r in rows)
    palette = ("#d4e6ee", "#eed4c8", "#cfe3d3", "#e4dbea", "#e9e3be",
               "#d7e4ea", "#ead9b5", "#dbe3c8", "#edd5dc", "#dbe3df", "#e6d7b4", "#ded9e7")
    colors = dict(zip(choices, palette))
    for i, rows in enumerate(data.values()):
        for j, row in enumerate(rows):
            color = colors[row["offline_config"]]
            ax.add_patch(plt.Rectangle((j, i), 1, 1, facecolor=color, edgecolor="white", linewidth=2))
            small = float(row["offline_small_ratio"])
            ghost = float(row["offline_ghost_ratio"])
            threshold = row["offline_promotion_threshold"]
            ax.text(j + .5, i + .5, f"{small:.0%} / {ghost:.0%} / {threshold}",
                    ha="center", va="center", color="#182731")
    ax.tick_params(length=0)
    ax.spines[:].set_visible(False)
    save(fig, out, "best_configurations")


def plot_features(data, features, out):
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), layout="constrained", sharey=True)
    for (trace, rows), color in zip(data.items(), COLORS):
        for row in rows:
            size = int(row["cache_size_objects"])
            feature = features[trace, size]
            y = float(row["remaining_opportunity_pp"])
            for ax, field in zip(axes, ("capacity_to_prefix_unique", "one_time_fraction")):
                ax.scatter(float(feature[field]), y, color=color, s=48, marker=MARKERS[size])
    axes[0].set(xlabel="Cache capacity / unique prefix objects", ylabel="Remaining tuning opportunity (pp)",
                xscale="log")
    axes[0].set_xticks([.05, .10, .20, .40, .80], ["0.05", "0.10", "0.20", "0.40", "0.80"])
    axes[1].set(xlabel="One-time objects in prefix")
    axes[1].xaxis.set_major_formatter(PercentFormatter(1))
    for ax in axes:
        ax.grid(alpha=.25)
    trace_key = [plt.Line2D([], [], color=c, marker="o", linestyle="", label=LABELS[t])
                 for t, c in zip(data, COLORS)]
    capacity_key = [plt.Line2D([], [], color="#333333", marker=m, linestyle="", label=f"{s:,} objects")
                    for s, m in MARKERS.items()]
    axes[0].legend(handles=trace_key, fontsize=8, loc="best")
    axes[1].legend(handles=capacity_key, fontsize=8, loc="best")
    save(fig, out, "prefix_features_and_opportunity")


def main(out):
    data = {}
    for row in read_csv(out / "performance_comparison.csv"):
        data.setdefault(row["trace"], []).append(row)
    features = {(r["trace"], int(r["cache_size_objects"])): r
                for r in read_csv(out / "workload_features.csv")}
    plot_ratios(data, out)
    plot_gains(data, out)
    plot_configs(data, out)
    plot_features(data, features, out)


if __name__ == "__main__":
    from run_baseline import use_project_root

    use_project_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("results/task5"))
    main(parser.parse_args().output_dir)
