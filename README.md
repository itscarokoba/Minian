# Minian batch runner

Runs the [Minian](https://github.com/denisecailab/minian) calcium-imaging pipeline
on every trial of a recording day, reusing the parameters you tuned by hand on trial 1,
then tracks the same neurons across trials and days.

## Files
Each section below starts with a **File:** line naming the file it is about.

| File | What it does | Sections |
|---|---|---|
| `Minian.ipynb` | The Minian pipeline notebook. You tune parameters here on one trial; it is the template for every other trial. | Workflow steps 1–3, Re-tuning |
| `run_minian_batch.py` | Re-runs that notebook, non-interactively, on all the other trials. | Expected data layout, Workflow steps 0, 4–5, Output |
| `analyze_across_days.py` | Tracks the same neurons across all trials and days of one mouse and exports which neurons are active when (Excel for Prism + figures). | Comparing neurons across trials and days, Before trusting the matches |
| `trial_info.csv` | Created by `analyze_across_days.py` in the results folder; you fill in the experiment type of each trial. | Comparing neurons, step 3 |

## Setup (once)
**File:** none (installs the environment all three files need)

1. Install Minian in its own conda environment:
   ```bash
   conda create -y -n minian -c conda-forge minian
   conda activate minian
   pip install nbclient nbformat openpyxl
   ```
2. Download this repo (green **Code** button → *Download ZIP*, or `git clone <repo URL>`).

## Expected data layout
**File:** `run_minian_batch.py` (reads this layout; set in its CONFIG block: `DATA_ROOT`, `DAYS`, `VIDEO_SUBFOLDERS`, `VIDEO_PATTERNS`)

```
<DATA_ROOT>/            e.g. ~/minian_data/<animal> (a copy of the server folder)
  <DAY>/                e.g. 2025_07_21
    <TRIAL>/            named HH_MM_SS, e.g. 11_02_45
      Miniscope/        (or Toddes_mini2/; set VIDEO_SUBFOLDERS)
        Trial_1.avi  (or 0.avi, 1.avi, ...)
```
A day folder can also sit inside a task folder, e.g. `vonFrey/2026_10_07/` or
`coldramp/F02_GE/2026_10_06/`: list it in `DAYS` with that path. Folders not named
`HH_MM_SS` inside a day (e.g. TDT `F02-261027-...` folders) are ignored.

## Workflow: process every trial
**Files:** `Minian.ipynb` (steps 1–3), then `run_minian_batch.py` (steps 0, 4–5)

0. **Copy the recordings to your computer (recommended).** *(Terminal; then set `DATA_ROOT`
   in `run_minian_batch.py`.)* Long recordings read straight off the server fail if the
   network drops mid-run. Copy each recording's video folder, `metaData.json` and `notes.csv`
   into `~/minian_data/<animal>/`, keeping the same layout. This only reads from the server.
   For one recording:
   ```bash
   rsync -a --include='/metaData.json' --include='/notes.csv' \
     --include='/Toddes_mini2/***' --exclude='*' \
     "/Volumes/<server>/<your folder>/<animal>/2026_10_27/13_24_34/" \
     ~/minian_data/<animal>/2026_10_27/13_24_34/
   ```
1. **Tune one trial by hand.** *(`Minian.ipynb`)* Open it with the `minian` environment active,
   edit the paths in the *Set up Initial Basic Parameters* cell (`dpath`, `out_dir`, `intpath`)
   to point at that trial, keep `interactive = True`, and run it top to bottom,
   adjusting parameters until the results look good. If you set `out_dir` to the trial's
   folder under `~/minian_results/<animal>/`, the batch run sees it is done and skips it.
2. **Save the notebook.** *(`Minian.ipynb`)* The batch script reads your tuned values from it.
3. **Shut down that notebook's kernel** *(`Minian.ipynb`)* to free memory.
4. **Edit the CONFIG block** *(top of `run_minian_batch.py`)*: set `DATA_ROOT` (the animal's
   folder) and `DAYS` (the day folders to run), and `SUBSET_MC` if you drew a motion-correction
   mask. `SKIP_FIRST_TRIAL = True` skips each day's first trial; leave it `False` when there is
   one recording per day. Optionally change `RESULTS_ROOT` (see *Output*).
5. **Run** *(`run_minian_batch.py`)*:
   ```bash
   conda activate minian
   python run_minian_batch.py                       # every day in DAYS (from CONFIG)
   python run_minian_batch.py <DAY>                 # just this day folder
   python run_minian_batch.py <DAY> <TRIAL> ...     # only the listed trial(s), e.g. to re-run a failure
   ```
   Replace `<DAY>` and `<TRIAL>` with your own folder names, e.g.
   `python run_minian_batch.py 2025_07_21 11_32_05` or `python run_minian_batch.py vonFrey/2026_10_07`.
   You can also press Run in an IDE (VS Code, PyCharm) with the `minian` environment
   selected as the interpreter.

## Output
**File:** produced by `run_minian_batch.py` (or by `Minian.ipynb` for a trial you ran by hand)

Results are saved **on your own computer** (the lab server is only read from), in your home folder:

```
~/minian_results/<animal>/<DAY>/<TRIAL>/
```

- `~` is your home folder: `/Users/<you>` on a Mac (Finder → Go → Home), `C:\Users\<you>` on Windows.
- `<animal>` is the last folder name in `DATA_ROOT`.
- The script prints the exact folder when it starts.
- To save somewhere else, change `RESULTS_ROOT` in the CONFIG block of `run_minian_batch.py`.

Each trial folder contains:
- `minian/` – final results (`A`, `C`, `S`, `max_proj`, `motion`, … as `.zarr`)
- `minian_mc.mp4`, `minian.mp4` – motion-correction and result videos
- `<TRIAL>_executed.ipynb` – the notebook as run, with all plots
- `params_used.json` – the exact parameters used
- `metaData.json`, `notes.csv` – copied from the recording (frame rate, timestamped notes)

Each day folder also gets `batch_log.txt` (ok/failed/skipped for each trial) and
`template_used.ipynb` (the notebook settings the batch used).
Trials that already have results are skipped; delete a trial's folder to re-run it.
Intermediate files go to `~/minian_scratch/` and are deleted after each successful trial.

Load results in Python (any script or notebook in the `minian` environment):
```python
import os
import xarray as xr
C = xr.open_zarr(os.path.expanduser("~/minian_results/<animal>/<DAY>/<TRIAL>/minian/C.zarr"))["C"]
```

### Re-tuning a single recording
**Files:** `Minian.ipynb` → `run_minian_batch.py` → `analyze_across_days.py`

Settings tuned on one day can find too few or too many cells on another (e.g. a different
LED power or a dimmer image). To redo one recording with its own settings:
1. Delete its results folder, `~/minian_results/<animal>/<DAY>/<TRIAL>/`.
2. Either tune it by hand in `Minian.ipynb` with `out_dir` set to that same folder (the notebook
   writes the results itself), or save the new settings in `Minian.ipynb` and run
   `python run_minian_batch.py <DAY> <TRIAL>`.
3. Re-run `python analyze_across_days.py` so the cross-registration uses the new results.

Note that `run_minian_batch.py` applies whatever is saved in `Minian.ipynb` to every trial it
runs, so re-save your usual settings before running other days.

## Comparing neurons across trials and days
**Files:** `analyze_across_days.py` (and `trial_info.csv`, which it creates and you edit)

Minian numbers neurons separately in every trial, so "unit 5" in one trial is not "unit 5" in
the next. `analyze_across_days.py` uses Minian's **cross-registration** to line up the trials
and give each neuron one `cell_id` across all of them.

1. Process the days you want to compare with `run_minian_batch.py` (see *Workflow*).
2. Run `python analyze_across_days.py`. The first time, it creates `trial_info.csv` in the
   mouse's results folder (`~/minian_results/<animal>/`) listing every processed trial,
   including ones inside task folders (e.g. `vonFrey/...`), and stops.
3. Open `trial_info.csv` (Excel is fine), fill in the `experiment_type` column (trials inside a
   task folder come pre-filled with the folder name, e.g. `vonFrey`), delete rows for trials
   you want to leave out, and save it as CSV.
4. Run `python analyze_across_days.py` again. To analyze a different mouse:
   `python analyze_across_days.py ~/minian_results/<other animal>`.

Settings at the top of `analyze_across_days.py`: `MAX_DISTANCE` (how close, in pixels, two
neurons must be to count as the same cell; Minian's default is 5), `EVENT_MIN`, and `FPS`
(frame rate used only when a trial has no `metaData.json`; normally each trial's own rate is
read from it).

A neuron counts as **active** in a trial if Minian found it there and it has at least one
calcium event (deconvolved signal `S` > 0).

Output of `analyze_across_days.py` goes to `~/minian_results/<animal>/across_days/`:
- `<animal>_across_days.xlsx` – one plain table per sheet (starting at A1), ready to paste into Prism:
  - `README` – explains every sheet and column
  - `Active_by_trial` – cell_id × trial: 1 = active, 0 = not active or not found
  - `EventRate_by_trial` – events per minute per cell × trial (blank = not found in that trial)
  - `Trial_summary` – cells found and active per trial
  - `Day_summary` – per day, including how many cells were also active the day before
  - `Cell_summary` – per cell: days and experiment types it was active in
  - `Type_overlap` – cells active in both of any two experiment types
  - `All_data` – every value per cell × trial, in long format
  - `Cell_ID_key` – Minian's own `unit_id` in each trial for each `cell_id`
- `alignment_shifts_px.csv` – how far (in pixels) each trial was shifted to line up with the others
- `figures/` (PNG + PDF):
  - `1_activity_heatmap` – each tracked cell's event rate in each trial
  - `2_active_per_trial` – number of active cells per trial
  - `3_days_active` – how many days each cell was active
  - `4_type_overlap` – cell overlap between experiment types
  - `5_cell_map` – where the tracked cells sit in the field of view
  - `6_alignment_check` – whether the trials line up (check this first)

### Before trusting the matches
**Files:** outputs of `analyze_across_days.py` (`figures/`) and of `run_minian_batch.py` (each trial folder)

- **Check `figures/6_alignment_check.png` first** *(from `analyze_across_days.py`)*. Matching
  only works if the trials line up: blood vessels and cells should sit in the same place in
  every panel. Alignment corrects shifts, not rotation or a change of focus, so days where the
  field of view moved a lot can give wrong matches.
- Check each trial's `<TRIAL>_executed.ipynb` or `minian.mp4` *(from `run_minian_batch.py`)*,
  especially on days with a different LED power or poor image quality. If a trial finds clearly
  too few or too many cells, re-tune it in `Minian.ipynb` (see *Re-tuning a single recording*).
- Be cautious matching across tasks recorded weeks apart.
- "Active" is coarse for long recordings: in a 30–50 min session nearly every cell has at
  least one event. Compare event rates, or split recordings into epochs (e.g. from `notes.csv`).
- Two neurons closer than `MAX_DISTANCE` (5 px, set in `analyze_across_days.py`) may be merged
  or split wrongly.

## Troubleshooting
| Symptom | File | Fix |
|---|---|---|
| `Device not configured` / `Input/output error` | `run_minian_batch.py` | The server disconnected mid-read. Copy the videos locally (Workflow step 0) and run from the copy. |
| `no video folder` / `no video matching` | `run_minian_batch.py` | Folder layout or video names differ. Check *Expected data layout*, or add the name to `VIDEO_SUBFOLDERS` / `VIDEO_PATTERNS` in CONFIG. |
| Trial skipped: results already exist | `run_minian_batch.py` | Delete its results folder to re-run it. |
| One step runs for over an hour | `run_minian_batch.py` / `Minian.ipynb` | Usually still working (check CPU in Activity Monitor). Let it finish, or re-tune with stricter cell detection in `Minian.ipynb`. |
| `No module named 'minian'` | any | Wrong Python: run `conda activate minian`, or select that environment in the IDE. |
| `Need at least 2 trials` | `analyze_across_days.py` | Fewer than 2 trials have results, or rows were deleted from `trial_info.csv`. |
| `Two result folders are both day ...` | `analyze_across_days.py` | Two task folders hold the same date and time; rename or move one. |
