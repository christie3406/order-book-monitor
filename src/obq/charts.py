"""Static charts (SVG) shared by the monitor and the research note."""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"
BLUE, ORANGE, AQUA, YELLOW = "#257de0", "#f47230", "#00b894", "#f2a600"
GROUP = {"one-tick": BLUE, "wider": ORANGE}
LABEL = {"one-tick": "One-tick stocks", "wider": "Wider-spread stocks"}
OBI = ["Our side\ncrowded", "", "Balanced", "", "Our side\nthin"]

plt.rcParams.update({
    "font.family": "sans-serif", "font.sans-serif": ["Lato", "Liberation Sans", "DejaVu Sans"], "font.size": 9,
    "text.color": INK, "axes.labelcolor": MUTED, "xtick.color": MUTED, "ytick.color": MUTED,
    "axes.edgecolor": GRID, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
    "xtick.major.size": 0, "ytick.major.size": 0, "legend.frameon": False,
    "axes.titlesize": 10, "axes.titleweight": "medium", "axes.titlelocation": "left",
    "svg.hashsalt": "obq",
})


def save(fig, path):
    fig.savefig(path, bbox_inches="tight", metadata={"Date": None})
    plt.close(fig)


def spreads(df, path):
    df = df.sort_values("spread_bps", ascending=False)
    fig, ax = plt.subplots(figsize=(7, 4.6))
    ax.barh(range(len(df)), df.spread_bps, height=0.65, color=[GROUP[g] for g in df.grp])
    ax.set_yticks(range(len(df)), df.symbol)
    for i, v in enumerate(df.spread_bps):
        ax.text(v, i, f" {v:.1f}", va="center", color=MUTED, fontsize=8)
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("Time-weighted quoted spread, basis points")
    ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=GROUP[g], label=LABEL[g]) for g in GROUP],
              loc="upper right")
    save(fig, path)


def costs(df, path):
    df = df.sort_values("effective_bps", ascending=False)
    fig, ax = plt.subplots(figsize=(7, 4.6))
    y = range(len(df))
    ax.axvline(0, color=MUTED, lw=0.8)
    ax.scatter(df.effective_bps, y, s=46, color=BLUE, label="Effective spread (paid)", zorder=3)
    ax.scatter(df.impact_bps, y, s=46, color=ORANGE, marker="D", label="Price impact after 10 s", zorder=3)
    ax.scatter(df.realised_bps, y, s=46, color=AQUA, marker="s", label="Realised spread (kept)", zorder=3)
    ax.set_yticks(y, df.symbol)
    ax.set_xlabel("Basis points, dollar-weighted")
    ax.legend(loc="lower center", bbox_to_anchor=(0.45, 1.0), ncol=3)
    save(fig, path)


def intraday(df, path):
    m = df.groupby("hour")[["spread_rel", "touch_rel", "volume_rel"]].mean()
    fig, axes = plt.subplots(1, 3, figsize=(9, 2.7))
    for ax, col, t in zip(axes, m.columns, ["Quoted spread", "Size at best price", "Traded volume"]):
        ax.axhline(1, color=MUTED, lw=0.8, ls=(0, (3, 3)))
        ax.plot(m.index + 0.125, m[col], color=BLUE, lw=2)
        ax.set_title(t)
        ax.set_ylim(0)
        ax.set_xticks([10, 12, 14, 16], ["10:00", "12:00", "14:00", "16:00"])
    axes[0].set_ylabel("Relative to daily average")
    fig.tight_layout()
    save(fig, path)


def volume(df, path):
    df = df.sort_values("closing_share")
    parts = [("displayed", BLUE, "Displayed book"), ("hidden", ORANGE, "Hidden orders"),
             ("opening", AQUA, "Opening auction"), ("closing", YELLOW, "Closing auction")]
    fig, ax = plt.subplots(figsize=(7, 4.6))
    left = 0 * df.total
    for col, c, lab in parts:
        w = df[col] / df.total * 100
        ax.barh(df.symbol, w, left=left, height=0.65, color=c, label=lab, edgecolor="white", linewidth=1.2)
        for i, (x, v) in enumerate(zip(left, w)):
            if v >= 7:
                ax.text(x + v / 2, i, f"{v:.0f}", ha="center", va="center", fontsize=7.5,
                        color="white" if c == BLUE else INK)
        left = left + w
    ax.grid(axis="y", visible=False)
    ax.set_xlim(0, 100)
    ax.set_xlabel("Share of Nasdaq volume, %")
    ax.legend(loc="lower center", bbox_to_anchor=(0.45, 1.0), ncol=4, columnspacing=1.2)
    save(fig, path)


def _lines(ax, df, x, scale=1.0):
    for k, (g, c) in enumerate(GROUP.items()):
        d = df[df.grp == g].sort_values(x)
        if d.empty:
            continue
        px = d[x] + (k - 0.5) * 0.08
        ax.errorbar(px, d["mean"] * scale, yerr=[(d["mean"] - d.lo) * scale, (d.hi - d["mean"]) * scale],
                    color=c, lw=2, marker="o" if k == 0 else "s", ms=6, elinewidth=1.2, label=LABEL[g])


def by_obi(panels, path):
    """panels: list of (DataFrame, title, y label, scale)."""
    fig, axes = plt.subplots(1, len(panels), figsize=(4.7 * len(panels), 3.4), squeeze=False)
    for ax, (df, title, ylab, scale) in zip(axes[0], panels):
        if df["lo"].min() * scale < 0:
            ax.axhline(0, color=MUTED, lw=0.9)
        _lines(ax, df, "obi_bucket", scale)
        ax.set_xticks(range(5), OBI, fontsize=8)
        ax.set_title(title)
        ax.set_ylabel(ylab)
        ax.grid(axis="x", visible=False)
        if df["lo"].min() * scale >= 0:
            ax.set_ylim(0)
    h, lab = axes[0][0].get_legend_handles_labels()
    fig.legend(h, lab, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 1.06))
    fig.tight_layout()
    save(fig, path)


def by_queue(panels, path):
    fig, axes = plt.subplots(1, len(panels), figsize=(4.7 * len(panels), 3.1), squeeze=False)
    for ax, (df, title, ylab, scale) in zip(axes[0], panels):
        if df["lo"].min() * scale < 0:
            ax.axhline(0, color=MUTED, lw=0.9)
        _lines(ax, df, "queue_quartile", scale)
        ax.set_xticks([1, 2, 3, 4], ["Shortest", "2nd", "3rd", "Longest"])
        ax.set_xlabel("Queue ahead, quartile within each stock")
        ax.set_title(title)
        ax.set_ylabel(ylab)
        ax.grid(axis="x", visible=False)
        if df["lo"].min() * scale >= 0:
            ax.set_ylim(0)
    h, lab = axes[0][0].get_legend_handles_labels()
    fig.legend(h, lab, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 1.07))
    fig.tight_layout()
    save(fig, path)
