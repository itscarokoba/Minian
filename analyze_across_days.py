"""
Track the same neurons across every trial and day for one mouse, and export
which neurons are active in which trials / experiment types.

Run this after run_minian_batch.py has processed the days you want to compare.

  1. Run once:  python analyze_across_days.py
     The first time, it creates trial_info.csv in the mouse's results folder,
     listing every processed trial. Open it (Excel is fine), fill in the
     experiment_type column, save it as CSV, and delete any rows you want left out.
  2. Run again: python analyze_across_days.py
     (Optional: give a different mouse's results folder, e.g.
      python analyze_across_days.py ~/minian_results/Mouse2)

How it works:
  - Minian numbers neurons separately in every trial, so "unit 5" in one trial is
    not "unit 5" in the next. Minian's cross-registration lines up each trial's
    max projection image, then calls two neurons the same cell if their centers
    are within MAX_DISTANCE pixels. Every tracked neuron gets one cell_id.
  - A neuron is "active" in a trial if Minian detected it there and it has at
    least one calcium event (deconvolved signal S above EVENT_MIN).

Output, in <mouse results folder>/across_days/:
  - <mouse>_across_days.xlsx  Prism-ready tables (see the "README" sheet)
  - figures/*.png and *.pdf   heatmap, counts per trial, days active, type overlap,
                              cell map, and an alignment check
"""

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

from run_minian_batch import RESULTS_ROOT

# ============================== CONFIG ======================================
# One mouse's results folder (holds <DAY>/<TRIAL>/minian/). By default the same
# mouse as run_minian_batch.py; can also be given on the command line.
MOUSE_DIR = RESULTS_ROOT

# Camera frame rate, used to turn event counts into events per minute. Each
# trial's own rate is read from its metaData.json (copied there by
# run_minian_batch.py); this is only used when that file is missing.
FPS = 30

# Two neurons in different trials count as the same cell if their centers are
# closer than this (pixels, after aligning the trials). Minian's default is 5.
MAX_DISTANCE = 5

# Smallest deconvolved signal (S) value that counts as an event. S is exactly 0
# when Minian finds no event; this only ignores tiny numerical noise.
EVENT_MIN = 1e-3
# ============================================================================

TRIAL_INFO_COLUMNS = ["day", "trial", "experiment_type"]
OUTPUT_DIRNAME = "across_days"

# Validated categorical palette, used in this fixed order for experiment types.
TYPE_COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100",
               "#e87ba4", "#008300", "#6250d6", "#e34948"]
BLUE_RAMP = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5",
             "#256abf", "#184f95", "#0d366b"]
NOT_DETECTED = "#f0efec"
INK, INK_2, GRID = "#0b0b0b", "#52514e", "#e4e3df"


# ---------------------------------------------------------------- finding data
def find_processed_trials(mouse_dir):
    """{(day, trial): (trial folder, suggested experiment type)} for every trial
    folder under mouse_dir with Minian results, at any depth: <DAY>/<TRIAL> or
    e.g. vonFrey/<DAY>/<TRIAL>. The suggested type is the top folder's name when
    the trial sits inside a task folder, otherwise blank."""
    found = {}
    for a in sorted(mouse_dir.glob("**/minian/A.zarr")):
        trial_dir = a.parent.parent
        rel = trial_dir.relative_to(mouse_dir).parts
        if len(rel) < 2 or rel[0] == OUTPUT_DIRNAME:
            continue
        key = (trial_dir.parent.name, trial_dir.name)
        if key in found:
            sys.exit(f"Two result folders are both day {key[0]}, trial {key[1]}:\n"
                     f"  {found[key][0]}\n  {trial_dir}\nRename or move one of them.")
        found[key] = (trial_dir, rel[0] if len(rel) > 2 else "")
    return found


def read_trial_info(mouse_dir, processed):
    """Load trial_info.csv, creating a template to fill in if it is missing."""
    path = mouse_dir / "trial_info.csv"
    if not path.exists():
        pd.DataFrame([(d, t, typ) for (d, t), (_, typ) in sorted(processed.items())],
                     columns=TRIAL_INFO_COLUMNS).to_csv(path, index=False)
        sys.exit(
            f"Created {path}\n"
            "Fill in the experiment_type column for each trial (types taken from task\n"
            "folder names, e.g. vonFrey, are pre-filled; check them), delete rows to leave\n"
            "trials out, save it as CSV, then run this script again.")

    info = pd.read_csv(path, dtype=str, keep_default_na=False)
    info.columns = [c.strip().lower() for c in info.columns]
    missing = [c for c in TRIAL_INFO_COLUMNS if c not in info.columns]
    if missing:
        sys.exit(f"{path} is missing column(s) {missing}; expected {TRIAL_INFO_COLUMNS}.")
    info = info[TRIAL_INFO_COLUMNS].apply(lambda col: col.str.strip())
    info = info[(info["day"] != "") & (info["trial"] != "")]

    done = set(processed)
    listed = set(zip(info["day"], info["trial"]))
    for day, trial in sorted(listed - done):
        print(f"  WARNING: {day}/{trial} is in trial_info.csv but has no results; skipped")
    for day, trial in sorted(done - listed):
        print(f"  note: {day}/{trial} has results but is not in trial_info.csv; skipped")
    info = info[[(d, t) in done for d, t in zip(info["day"], info["trial"])]]

    blank = info["experiment_type"] == ""
    if blank.any():
        print(f"  WARNING: {blank.sum()} trial(s) have no experiment_type; labeled 'unlabeled'")
        info.loc[blank, "experiment_type"] = "unlabeled"
    if info.duplicated(["day", "trial"]).any():
        sys.exit(f"{path} lists the same day/trial more than once.")
    info = info.sort_values(["day", "trial"]).reset_index(drop=True)
    # Short internal session names; Minian's matching code splits names on "-".
    info["session"] = [f"s{i:03d}" for i in range(len(info))]
    info["label"] = info["day"] + " " + info["trial"]
    return info


def trial_fps(trial_dir):
    """Frame rate from the metaData.json run_minian_batch.py copies next to the
    results ("10FPS" or 10); FPS from CONFIG if it is missing."""
    import json
    try:
        rate = json.loads((trial_dir / "metaData.json").read_text())["frameRate"]
        return float(str(rate).upper().replace("FPS", "").strip())
    except (OSError, KeyError, ValueError):
        print(f"  note: no frame rate found for {trial_dir.name}; using FPS = {FPS}")
        return float(FPS)


def load_trial(trial_dir):
    def arr(name):
        a = xr.open_zarr(trial_dir / "minian" / f"{name}.zarr")[name]
        return a.reset_coords(drop=True)  # drop Minian's folder-name coords
    d = {k: arr(k) for k in ("A", "S", "C", "max_proj")}
    d["fps"] = trial_fps(trial_dir)
    return d


# ------------------------------------------------------------ cross-registration
def cross_register(info, data):
    """Match neurons across sessions with Minian's cross-registration."""
    from minian.cross_registration import (calculate_centroid_distance,
                                           calculate_centroids, calculate_mapping,
                                           group_by_session, resolve_mapping)
    from minian.motion_correction import apply_transform, estimate_motion

    sessions = list(info["session"])
    temps = xr.concat(
        [data[s]["max_proj"].astype(float).expand_dims(session=[s]) for s in sessions],
        dim="session", join="outer").fillna(0)  # pads if trials differ in size
    print("Aligning trials...", flush=True)
    shifts = estimate_motion(temps, dim="session").compute()
    temps_sh = apply_transform(temps, shifts, fill=np.nan).compute()
    # Only compare cells in the part of the image every trial covers.
    n_missing = temps_sh.isnull().sum("session")
    window = n_missing == n_missing.min()

    cents = []
    for s in sessions:
        A = data[s]["A"].reindex(height=temps.height, width=temps.width, fill_value=0)
        A_sh = apply_transform(A.chunk({"height": -1, "width": -1}), shifts.sel(session=s))
        c = calculate_centroids(A_sh, window)
        c["session"] = s
        cents.append(c)
    cents = pd.concat(cents, ignore_index=True)

    print("Matching neurons...", flush=True)
    rows = []
    dist = calculate_centroid_distance(cents, index_dim=[]) if len(sessions) > 1 else None
    if dist is not None and len(dist):
        dist = dist[dist["variable", "distance"] < MAX_DISTANCE].copy()
    if dist is not None and len(dist):
        mapping = resolve_mapping(calculate_mapping(group_by_session(dist)))
        if len(mapping):
            rows = mapping["session"].to_dict("records")

    # Each matched group is one cell; every unmatched neuron is its own cell.
    seen = {(s, int(u)) for r in rows for s, u in r.items() if pd.notna(u)}
    for s, u in zip(cents["session"], cents["unit_id"]):
        if (s, int(u)) not in seen:
            rows.append({s: u})
    registry = pd.DataFrame(rows, columns=sessions).astype("Int64")
    return registry, cents, temps_sh, shifts


# ------------------------------------------------------------------ activity
def trial_activity(S, C, fps):
    """Per-unit activity numbers for one trial."""
    s = np.nan_to_num(S.transpose("unit_id", "frame").values)
    ev = s > EVENT_MIN
    onsets = (ev & ~np.pad(ev, ((0, 0), (1, 0)))[:, :-1]).sum(axis=1)
    minutes = s.shape[1] / fps / 60
    amp = np.where(onsets > 0, np.where(ev, s, 0).sum(axis=1) / np.maximum(onsets, 1), np.nan)
    return pd.DataFrame({
        "unit_id": S["unit_id"].values.astype(int),
        "active": (onsets > 0).astype(int),
        "n_events": onsets,
        "event_rate_per_min": onsets / minutes if minutes else np.nan,
        "mean_event_amplitude": amp,
        "mean_C": np.nan_to_num(C.transpose("unit_id", "frame").values).mean(axis=1),
    })


def build_tables(info, data, registry, cents):
    """Long table: one row per tracked cell x trial."""
    order = registry.notna().to_numpy()
    first = np.where(order.any(1), order.argmax(1), len(info))
    registry = registry.assign(_first=first, _n=order.sum(1)) \
        .sort_values(["_first", "_n"], ascending=[True, False]) \
        .drop(columns=["_first", "_n"]).reset_index(drop=True)
    registry.index = pd.RangeIndex(1, len(registry) + 1, name="cell_id")

    cent = cents.set_index(["session", "unit_id"])
    parts = []
    for i, row in info.iterrows():
        s = row["session"]
        act = trial_activity(data[s]["S"], data[s]["C"], data[s]["fps"]).set_index("unit_id")
        uid = registry[s]
        df = pd.DataFrame({"cell_id": registry.index, "unit_id_in_trial": uid.values})
        df["detected"] = uid.notna().astype(int).values
        known = uid.dropna().astype(int)
        for col in act.columns:
            df[col] = np.nan
            df.loc[uid.notna().values, col] = act.loc[known.values, col].values
        df["active"] = df["active"].fillna(0).astype(int)
        df["n_events"] = df["n_events"].fillna(0).astype(int)
        xy = cent.loc[s].loc[known.values] if len(known) else None
        df["center_height_px"] = np.nan
        df["center_width_px"] = np.nan
        if xy is not None:
            df.loc[uid.notna().values, "center_height_px"] = xy["height"].values
            df.loc[uid.notna().values, "center_width_px"] = xy["width"].values
        df["unit_id_in_trial"] = df["unit_id_in_trial"].astype("Int64")
        df.insert(1, "trial_order", i + 1)
        df.insert(2, "day", row["day"])
        df.insert(3, "trial", row["trial"])
        df.insert(4, "experiment_type", row["experiment_type"])
        parts.append(df)
    return pd.concat(parts, ignore_index=True), registry


def summaries(info, long):
    wide = lambda col: long.pivot(index="cell_id", columns="trial_order", values=col) \
        .rename(columns=dict(zip(info.index + 1, info["label"] + " " + info["experiment_type"])))

    per_trial = long.groupby("trial_order").agg(
        day=("day", "first"), trial=("trial", "first"),
        experiment_type=("experiment_type", "first"),
        cells_detected=("detected", "sum"), cells_active=("active", "sum"))
    per_trial["fps"] = info["fps"].values
    per_trial["pct_of_tracked_cells_active"] = 100 * per_trial["cells_active"] / long["cell_id"].nunique()
    per_trial["mean_event_rate_active_cells"] = long[long["active"] == 1] \
        .groupby("trial_order")["event_rate_per_min"].mean()
    per_trial = per_trial.reset_index()

    days = list(dict.fromkeys(info["day"]))
    day_active = long.groupby(["cell_id", "day"])["active"].max().unstack()[days]
    per_day = []
    for k, d in enumerate(days):
        on = day_active[d] == 1
        prev = day_active[days[k - 1]] == 1 if k else None
        before = day_active[days[:k]].max(axis=1) == 1 if k else None
        per_day.append({
            "day": d,
            "cells_active": int(on.sum()),
            "also_active_previous_day": int((on & prev).sum()) if k else None,
            "pct_also_active_previous_day": 100 * (on & prev).sum() / on.sum() if k and on.sum() else np.nan,
            "first_active_this_day": int((on & ~before).sum()) if k else int(on.sum()),
        })
    per_day = pd.DataFrame(per_day).astype({"also_active_previous_day": "Int64"})

    types = list(dict.fromkeys(info["experiment_type"]))
    n_type = info["experiment_type"].value_counts()
    by_type = long.groupby(["cell_id", "experiment_type"])["active"].sum().unstack()[types]
    per_cell = pd.DataFrame(index=by_type.index)
    for t in types:
        per_cell[f"{t}: trials active"] = by_type[t].astype(int)
        per_cell[f"{t}: fraction of trials"] = by_type[t] / n_type[t]
    act = long[long["active"] == 1]
    per_cell.insert(0, "n_trials_active", long.groupby("cell_id")["active"].sum())
    per_cell.insert(1, "n_days_active", act.groupby("cell_id")["day"].nunique().reindex(per_cell.index).fillna(0).astype(int))
    per_cell.insert(2, "days_active", act.groupby("cell_id")["day"].agg(lambda x: ", ".join(dict.fromkeys(x))).reindex(per_cell.index).fillna(""))
    per_cell.insert(3, "types_active", act.groupby("cell_id")["experiment_type"].agg(lambda x: ", ".join(dict.fromkeys(x))).reindex(per_cell.index).fillna(""))
    per_cell = per_cell.reset_index()

    on = by_type > 0
    overlap = pd.DataFrame({a: {b: int((on[a] & on[b]).sum()) for b in types} for a in types}).loc[types, types]
    overlap.index.name = "active in"
    return wide, per_trial, per_day, per_cell, overlap, day_active


def write_excel(path, info, long, registry, wide, per_trial, per_day, per_cell, overlap):
    readme = pd.DataFrame({"sheet / column": [
        "Each sheet is a plain table starting at A1: copy it into Prism, or use Prism's Import.",
        "",
        "Active_by_trial", "  rows = cell_id, columns = trials; 1 = active, 0 = not active or not found",
        "EventRate_by_trial", "  events per minute; blank = neuron not found in that trial",
        "Trial_summary", "  cells found / active per trial, % of all tracked cells active",
        "Day_summary", "  cells active per day, and how many were also active the day before",
        "Cell_summary", "  per neuron: trials and days active, fraction of each experiment type's trials",
        "Type_overlap", "  number of neurons active in at least one trial of both types (diagonal = that type)",
        "All_data", "  one row per neuron x trial with every measure (filter/pivot this for anything else)",
        "Cell_ID_key", "  which Minian unit_id each cell_id has in each trial (to go back to the trial results)",
        "",
        "cell_id", "  one neuron tracked across all trials (numbered by first appearance)",
        "unit_id_in_trial", "  Minian's own number for that neuron in that trial",
        "active", f"  1 if the neuron has at least one event (S > {EVENT_MIN}) in the trial",
        "n_events / event_rate_per_min", "  number of separate events; rate uses each trial's frame rate (Trial_summary: fps)",
        "mean_event_amplitude", "  average summed S per event (Minian's arbitrary units)",
        "mean_C", "  average denoised calcium trace over the trial",
        "center_height_px / center_width_px", "  neuron center after aligning the trials",
        "",
        "Settings", f"  MAX_DISTANCE = {MAX_DISTANCE} px, EVENT_MIN = {EVENT_MIN}",
    ]})
    key = registry.rename(columns=dict(zip(info["session"], info["label"]))).reset_index()
    with pd.ExcelWriter(path, engine="openpyxl") as xl:
        readme.to_excel(xl, sheet_name="README", index=False)
        wide("active").fillna(0).astype(int).to_excel(xl, sheet_name="Active_by_trial")
        wide("event_rate_per_min").to_excel(xl, sheet_name="EventRate_by_trial")
        per_trial.to_excel(xl, sheet_name="Trial_summary", index=False)
        per_day.to_excel(xl, sheet_name="Day_summary", index=False)
        per_cell.to_excel(xl, sheet_name="Cell_summary", index=False)
        overlap.to_excel(xl, sheet_name="Type_overlap")
        long.to_excel(xl, sheet_name="All_data", index=False)
        key.to_excel(xl, sheet_name="Cell_ID_key", index=False)
        for ws in xl.book.worksheets:
            ws.freeze_panes = "B2"
            for col in ws.columns:
                width = max(len(str(c.value)) if c.value is not None else 0 for c in col[:50])
                ws.column_dimensions[col[0].column_letter].width = min(max(8, width + 2), 60)


# ------------------------------------------------------------------- figures
def make_figures(outdir, mouse, info, long, per_trial, day_active, overlap, temps_sh, cents, registry):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap
    from matplotlib.patches import Patch

    plt.rcParams.update({
        "font.size": 9, "axes.edgecolor": INK_2, "axes.labelcolor": INK, "text.color": INK,
        "xtick.color": INK_2, "ytick.color": INK_2, "axes.spines.top": False,
        "axes.spines.right": False, "savefig.dpi": 200, "savefig.bbox": "tight",
        "pdf.fonttype": 42,
    })
    figdir = outdir / "figures"
    figdir.mkdir(exist_ok=True)
    types = list(dict.fromkeys(info["experiment_type"]))
    if len(types) > len(TYPE_COLORS):
        print(f"  note: more than {len(TYPE_COLORS)} experiment types; extra types drawn in gray")
    color = {t: TYPE_COLORS[i] if i < len(TYPE_COLORS) else "#8a8984" for i, t in enumerate(types)}
    blues = LinearSegmentedColormap.from_list("blues", BLUE_RAMP)
    gray = plt.get_cmap("gray").copy()
    gray.set_bad("black")  # edge pixels not covered after alignment
    day_edges = np.flatnonzero(info["day"].values[1:] != info["day"].values[:-1]) + 0.5
    xlabels = [f"{t}\n{e}" for t, e in zip(info["trial"], info["experiment_type"])]

    def day_axis(ax):
        for x in day_edges:
            ax.axvline(x, color=INK_2, lw=1)
        starts = np.r_[0, np.ceil(day_edges)].astype(int)
        ends = np.r_[np.floor(day_edges), len(info) - 1]
        for a, b in zip(starts, ends):
            ax.text((a + b) / 2, 1.01, info["day"].iloc[a], transform=ax.get_xaxis_transform(),
                    ha="center", va="bottom", fontsize=9, color=INK)

    def save(fig, name):
        for ext in ("png", "pdf"):
            fig.savefig(figdir / f"{name}.{ext}")
        plt.close(fig)

    # 1. Activity heatmap: every tracked neuron x every trial.
    rate = long.pivot(index="cell_id", columns="trial_order", values="event_rate_per_min")
    n_cells = len(rate)
    fig, ax = plt.subplots(figsize=(max(6, 1.05 * len(info) + 2), min(12, 3 + n_cells * 0.02)))
    ax.set_facecolor(NOT_DETECTED)
    im = ax.imshow(np.ma.masked_invalid(rate.values), aspect="auto", cmap=blues,
                   interpolation="nearest", vmin=0, vmax=np.nanpercentile(rate.values, 99) or 1,
                   extent=(-0.5, len(info) - 0.5, n_cells + 0.5, 0.5))  # rows labeled by cell_id
    ax.set_xticks(range(len(info)), xlabels, fontsize=7)
    ax.set_ylabel(f"Neuron (cell_id, n = {n_cells})")
    day_axis(ax)
    cb = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.02)
    cb.set_label("Events per minute")
    cb.outline.set_visible(False)
    ax.legend(handles=[Patch(facecolor=NOT_DETECTED, edgecolor=GRID, label="Not found in trial")],
              loc="upper left", bbox_to_anchor=(1.0, -0.02), frameon=False, fontsize=8)
    ax.set_title(f"{mouse}: activity of each tracked neuron", loc="left", pad=22)
    save(fig, "1_activity_heatmap")

    # 2. Active neurons per trial, colored by experiment type.
    fig, ax = plt.subplots(figsize=(max(6, 1.05 * len(info) + 2), 3.6))
    ax.bar(range(len(info)), per_trial["cells_active"], width=0.7,
           color=[color[t] for t in info["experiment_type"]], edgecolor="white", linewidth=1)
    ax.set_xticks(range(len(info)), xlabels, fontsize=7)
    ax.set_ylabel("Active neurons")
    ax.yaxis.grid(True, color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    day_axis(ax)
    ax.legend(handles=[Patch(facecolor=color[t], label=t) for t in types], title="Experiment type",
              loc="upper left", bbox_to_anchor=(1.01, 1), frameon=False, fontsize=8)
    ax.set_title(f"{mouse}: active neurons per trial", loc="left", pad=22)
    save(fig, "2_active_per_trial")

    # 3. How many days each neuron is active.
    n_days = day_active.fillna(0).sum(axis=1).astype(int)
    counts = n_days.value_counts().reindex(range(0, day_active.shape[1] + 1), fill_value=0)
    fig, ax = plt.subplots(figsize=(4.5, 3.4))
    ax.bar(counts.index, counts.values, width=0.6, color=TYPE_COLORS[0])
    for x, y in zip(counts.index, counts.values):
        ax.text(x, y, str(y), ha="center", va="bottom", fontsize=8, color=INK_2)
    ax.set_xticks(counts.index)
    ax.set_xlabel(f"Number of days active (of {day_active.shape[1]})")
    ax.set_ylabel("Neurons")
    ax.yaxis.grid(True, color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    ax.set_title(f"{mouse}: how many days each neuron is active", loc="left")
    save(fig, "3_days_active")

    # 4. Overlap between experiment types.
    if len(types) > 1:
        fig, ax = plt.subplots(figsize=(1.0 * len(types) + 2.5, 0.8 * len(types) + 2))
        v = overlap.values
        ax.imshow(v, cmap=blues, vmin=0, vmax=v.max() or 1)
        for (r, c), n in np.ndenumerate(v):
            ax.text(c, r, str(n), ha="center", va="center", fontsize=9,
                    color="white" if n > 0.55 * (v.max() or 1) else INK)
        ax.set_xticks(range(len(types)), types, rotation=30, ha="right")
        ax.set_yticks(range(len(types)), types)
        for side in ("left", "bottom"):
            ax.spines[side].set_visible(False)
        ax.set_title("Neurons active in both types\n(diagonal: active in that type)", loc="left")
        save(fig, "4_type_overlap")

    # 5. Cell map: where tracked neurons are, colored by days active.
    from matplotlib.colors import BoundaryNorm
    bg = temps_sh.mean("session", skipna=True)
    h, w = bg["height"].values, bg["width"].values
    extent = (w[0] - 0.5, w[-1] + 0.5, h[-1] + 0.5, h[0] - 0.5)  # match centroid pixel coords
    bg = bg.values
    xy = cents.set_index(["session", "unit_id"])
    pos = []
    for cid, row in registry.iterrows():
        pts = [xy.loc[(s, int(u)), ["height", "width"]].values for s, u in row.dropna().items()]
        pos.append(np.mean(pts, axis=0))
    pos = np.array(pos)
    fig, ax = plt.subplots(figsize=(6, 6 * bg.shape[0] / bg.shape[1] + 0.6))
    ax.imshow(np.ma.masked_invalid(bg), cmap=gray, extent=extent)
    n_d = day_active.shape[1]
    norm = BoundaryNorm(np.arange(-0.5, n_d + 1), blues.N)  # whole days only
    sc = ax.scatter(pos[:, 1], pos[:, 0], c=n_days.reindex(registry.index).values, s=18,
                    cmap=blues, norm=norm, edgecolors="white", linewidths=0.8)
    cb = fig.colorbar(sc, ax=ax, fraction=0.04, pad=0.02, ticks=range(n_d + 1))
    cb.set_label("Days active")
    cb.outline.set_visible(False)
    ax.set_axis_off()
    ax.set_title(f"{mouse}: tracked neurons", loc="left")
    save(fig, "5_cell_map")

    # 6. Alignment check: every trial's max projection after alignment.
    n = len(info)
    cols = min(n, 6)
    rws = int(np.ceil(n / cols))
    fig, axes = plt.subplots(rws, cols, figsize=(2.2 * cols, 2.3 * rws), squeeze=False)
    for ax in axes.flat:
        ax.set_axis_off()
    for ax, (_, row) in zip(axes.flat, info.iterrows()):
        ax.imshow(np.ma.masked_invalid(temps_sh.sel(session=row["session"]).values), cmap=gray)
        ax.set_title(f"{row['day']}\n{row['trial']}", fontsize=7)
    fig.suptitle("Alignment check: blood vessels and cells should sit in the same place "
                 "in every panel", fontsize=9, x=0.01, ha="left")
    save(fig, "6_alignment_check")


# ---------------------------------------------------------------------- main
def main():
    warnings.filterwarnings("ignore", category=FutureWarning)
    mouse_dir = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else MOUSE_DIR
    if not mouse_dir.is_dir():
        sys.exit(f"{mouse_dir} not found. Set MOUSE_DIR or pass the mouse's results folder.")
    mouse = mouse_dir.name
    processed = find_processed_trials(mouse_dir)
    if not processed:
        sys.exit(f"No Minian results (<DAY>/<TRIAL>/minian/A.zarr) found under {mouse_dir}.")

    info = read_trial_info(mouse_dir, processed)
    if len(info) < 2:
        sys.exit("Need at least 2 trials in trial_info.csv to compare.")
    print(f"{mouse}: {len(info)} trials on {info['day'].nunique()} day(s)")
    data = {s: load_trial(processed[(d, t)][0])
            for s, d, t in zip(info["session"], info["day"], info["trial"])}
    info["fps"] = [data[s]["fps"] for s in info["session"]]

    registry, cents, temps_sh, shifts = cross_register(info, data)
    n_units = sum(int(data[s]["A"].sizes["unit_id"]) for s in info["session"])
    print(f"  {n_units} neurons across all trials -> {len(registry)} tracked cells "
          f"({(registry.notna().sum(1) > 1).sum()} found in 2+ trials)")
    if len(cents) < n_units:
        print(f"  {n_units - len(cents)} neurons sat outside the area shared by all trials; left out")

    long, registry = build_tables(info, data, registry, cents)
    wide, per_trial, per_day, per_cell, overlap, day_active = summaries(info, long)

    outdir = mouse_dir / OUTPUT_DIRNAME
    outdir.mkdir(exist_ok=True)
    xlsx = outdir / f"{mouse}_across_days.xlsx"
    write_excel(xlsx, info, long, registry, wide, per_trial, per_day, per_cell, overlap)
    make_figures(outdir, mouse, info, long, per_trial, day_active, overlap, temps_sh, cents, registry)
    shifts.to_series().unstack().rename(index=dict(zip(info["session"], info["label"]))) \
        .to_csv(outdir / "alignment_shifts_px.csv")

    print(f"\nSaved to {outdir}\n  {xlsx.name}\n  figures/")
    print("Check figures/6_alignment_check.png first: if trials are misaligned, matches are wrong.")


if __name__ == "__main__":
    main()
