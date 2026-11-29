# Case Study 2: Disk Power

Code for Case Study 2 in Section V of the paper. A prototype dispatcher runs TPC-H queries on an unmodified DuckDB and
stops and restarts four RAID-0 volumes of hard disks. It announces each query's next uses of the volumes as
power-level windows, and a window adapter turns the windows of one or two tenants into disk commands.

The queries and the data are generated with DuckDB's TPC-H extension. The workload is derived from TPC-H, and the
results are not comparable to published TPC-H results.

## Mapping to the paper

| Paper | Here |
|---|---|
| Exp 2-A (one dispatcher, trace of seed 1, two queries at a time) | `trace` lines of `prototype/plan_paper.txt`, run by `prototype/run_trace.sh` |
| Exp 2-A with shorter notice (n = 0, 20, 40, 70 sec, one run each) | `trace ... Dd ... --notice n` lines |
| Exp 2-B (two tenants, one window adapter, traces of seeds 1-3) | `owner` lines of `prototype/plan_paper.txt`, run by `prototype/run_owner.sh` |
| Fig. 4 (timeline of the first runs of Baseline, Off-the-shelf (w/ 30 sec) and Power-level windows) | `analysis/figures.py --only timeline` |
| Fig. 5 (energy saved and slowdown-bound violation ratio) | `analysis/figures.py --only results`, data in `analysis/data/exp1.csv` and `exp2.csv` |
| Numbers of the shorter-notice runs in the text | `analysis/data/notice.csv` (`analysis/figures.py --only notice` draws them; this figure is not in the paper) |
| Table I, rows 2 and 3 | columns `other_stop_*` and `W10` of `exp2.csv` (Per-tenant) and `gate_wait_*` of `exp1.csv` (Off-the-shelf) |

Case names in the code and in the paper:

| Code | Paper |
|---|---|
| policy `L` (`L2` in two-tenant runs) | Baseline |
| policy `T` with `--timer 10` / `--timer 30` (`T`, `T30`) | Off-the-shelf (w/ 10 sec) / (w/ 30 sec) |
| policy `Dd --clairvoyant` (`Ddk`) | Power-level windows |
| policy `Dd --notice n` (`Ddkn<n>`) | Power-level windows (n sec notice) |
| `OWNER_MODE=comb` (`Comb`) / `OWNER_MODE=uncomb` (`Uncomb`) | Combined / Per-tenant |
| `owner.py` | window adapter |
| the gate in `dispatch.py` | domain-ready gate |
| `prototype/profiles.json` | the next-use tracker, reproduced from profiles measured in earlier runs of each query |

`dispatch.py` also contains policies that control processors (`D`, `Dc`, `Dk`, `Dp`, `Dt`). The paper does not use them.

## Testbed

Testbed 2 in the paper: two Xeon Gold 6132 processors (2.6 GHz, 14 cores and 28 threads per socket), 96 GB of DDR4
DRAM, and 28 1.2 TB 10k rpm SAS HDDs behind a RAID controller for database storage. Each disk is exported by the
controller as a single-disk virtual drive. Linux md builds four RAID-0 volumes from them: v1 (4 disks, dimension tables
of tenant A), v2 (8 disks, orders), v3 (12 disks, lineitem) and v4 (4 disks, a copy of the dimension tables for
tenant B). The AC input of the whole server is read from its baseboard management controller.

Several values in the code belong to this machine and must be adapted on other hardware: the CPU numbering in
`dispatch.py` (56 logical CPUs, even numbers on socket 0), the CPUs given to `taskset`, the restore times in
`cs_lib.VolumePower` (a volume is treated as ready 20 sec after a start, plus 15 sec for every further group of
13 disks started together), the per-disk stop time in `owner.py`, and the RAPL wrap-around values in `profile.py` and
`analysis/runs_lib.py`.

## Requirements

- Linux with cgroup v2, `mdadm`, `numactl`, `taskset`, `ipmitool` (DCMI power reading), `smartctl` with
  `-d megaraid,N` pass-through (disk STANDBY and ACTIVE), and the controller CLI `perccli64` (health checks and volume
  setup). [`perfmonger`](https://github.com/hayamiz/perfmonger) is optional (CPU and I/O records; set `PERFMONGER=0` to skip it).
- Root: the scripts call `sudo -n` for the disk commands, `mdadm`, cgroup files, dropping the page cache, the power
  recorder `prototype/sampler.py`, the CPU helper `sys/freqd.py` and `sys/sysprep.sh`.
- Python 3 with DuckDB 2.0.0 (`pip install duckdb==2.0.0`) in a venv at `$CS2_PYTHON` (default `venv/bin/python`).
  Create the venv with `python3 -m venv venv && venv/bin/pip install duckdb==2.0.0`.
- For the figures: `matplotlib`, `numpy` and `fontTools`. The TeX Gyre Termes fonts are used when present, and
  `pdftoppm` is used for PNG copies.

All settings are in `config.sh` and can be overridden from the environment: `CS2_HOME`, `CS2_RESULTS`,
`CS2_VOLUMES`, `CS2_DATA` (mount base of v1..v4), `CS2_RAID_DEV`, `CS2_PERCCLI`, `CS2_PERFMONGER`, `CS2_CGROUP`,
`CS2_PYTHON`, and the disk layout used by `hdd/setup_volumes.sh` and `hdd/health.sh`. Python code reads the same
variables, plus `CS2_VOLS`, `CS2_LAYOUT`, `CS2_FREQD`, `CS2_RUNS` and `CS2_FONT_DIR`.

## How to run

Run every step from this directory.

1. Volumes. `bash hdd/diskmap.sh` prints the map from controller virtual drives to OS devices. Set the disk lists in
   `config.sh`, then run `bash hdd/setup_volumes.sh` (checks only) and `bash hdd/setup_volumes.sh --apply`. This
   creates the md arrays, makes ext4 file systems, mounts them at `$CS2_DATA/v1..v4` and writes `hdd/volumes.tsv`
   (format as in `hdd/volumes.example.tsv`). This destroys all data on the listed disks. See Caution in the top-level
   README.
2. Data. `venv/bin/python hdd/gen_split.py 300` generates TPC-H at scale factor 300 and writes
   `$CS2_DATA/v1/sf300_dims.duckdb`, `$CS2_DATA/v2/sf300_orders.duckdb` and `$CS2_DATA/v3/sf300_lineitem.duckdb`.
   Copy the dimension tables for tenant B: `cp $CS2_DATA/v1/sf300_dims.duckdb $CS2_DATA/v4/`.
3. Profiles. `prototype/profiles.json` holds the profiles used in the paper's runs. To measure them again on another
   machine, `bash prototype/calib_run.sh results/calib "L S0" 1-22` runs each query alone from a cold cache.
   Then `python3 -I prototype/profile.py results/calib --out prototype/profiles.json` builds the profiles.
4. Traces. The traces of the paper are in `prototype/traces/`. To regenerate them:
   `python3 -I prototype/gen_trace.py prototype/traces/s1_g60_n30_seed1.csv --kind s1 --n 30 --gap 60 --seed 1`,
   then `python3 -I prototype/split_trace.py prototype/traces/s1_g60_n30_seed1.csv`. Do the same for seeds 2 and 3.
5. Runs. `bash prototype/run_plan.sh prototype/plan_paper.txt` runs the 41 runs of the paper in order. Each takes
   about 40 minutes. Every run writes `$CS2_RESULTS/runs/<label>/`, and `hdd/health.sh` checks the volumes and
   the controller before and after each one. A run that is already in `$CS2_RESULTS/runs/` is skipped, so the plan
   can be restarted.
6. Two-tenant runs. For each `owner` run, `python3 -I analysis/merge_owner_run.py results/runs/<label>`
   merges the two tenants' outputs, and `python3 -I analysis/check_owner_run.py results/runs/<label>` checks
   the run.
7. Figure data. `python3 -I analysis/build_figdata.py` writes the first runs, then
   `python3 -I -B analysis/build_figdata_repeats.py` adds the repeated runs. Both read `$CS2_RUNS` (default
   `results/runs`) and write `analysis/data/exp1.csv`, `exp2.csv` and `notice.csv`. The files shipped here are the
   ones behind the paper.
8. Figures. `python3 -B -I analysis/figures.py` writes `analysis/figs/fig_timeline.pdf` (Fig. 4),
   `fig_results_a.pdf` (Fig. 5) and `fig_notice.pdf`. The timeline also reads `queries.csv` and `events.log` of
   the runs under `$CS2_RUNS`.

`python3 -I analysis/x28_summary.py --ref <Baseline run> <run>...` prints a per-run summary: energy, queries over
the slowdown bound for eps = 0.2 and 0.5, and restore waits.

## Files

| File | Purpose |
|---|---|
| `config.sh` | Settings shared by the shell scripts |
| `queries/q01.sql` .. `q22.sql` | The 22 TPC-H queries (DuckDB `tpch_queries()`) |
| `hdd/diskmap.sh` | Map controller virtual drives to disk IDs and OS devices |
| `hdd/setup_volumes.sh` | Build and mount the four md RAID-0 volumes, write `hdd/volumes.tsv` |
| `hdd/volumes.example.tsv` | Example of `hdd/volumes.tsv` |
| `hdd/hddctl.sh` | Send STANDBY or ACTIVE to disks through the RAID controller |
| `hdd/health.sh` | Snapshot and compare controller, disk and md state before and after a run |
| `hdd/gen_split.py` | Generate TPC-H and write one DuckDB file per table group and volume |
| `sys/sysprep.sh` | Quiet the machine during a run (timers, cron, NUMA balancing) and restore it afterwards |
| `sys/freqd.py` | Root helper started by the dispatcher in every run (CPU frequency control and RAPL readings) |
| `prototype/cs_lib.py` | Shared code: volumes, table-to-volume layout, disk power commands, read counters |
| `prototype/worker.py` | Run one TPC-H query in one DuckDB process |
| `prototype/dispatch.py` | The dispatcher: runs a trace under a policy, the domain-ready gate, the idle timer, power-level windows |
| `prototype/owner.py` | The window adapter for two-tenant runs (Combined or Per-tenant) |
| `prototype/sampler.py` | Record AC input power, RAPL energy and per-volume reads every 0.5 sec |
| `prototype/calib.py`, `prototype/calib_run.sh` | Run each query alone for the profiles |
| `prototype/profile.py` | Build `profiles.json` from the calibration runs |
| `prototype/profiles.json` | Per-query profiles used in the paper's runs (durations, volumes read and their intervals) |
| `prototype/gen_trace.py` | Generate an arrival trace (30 queries drawn uniformly with replacement from the 22, Poisson arrivals) |
| `prototype/split_trace.py` | Assign the queries of a trace to two tenants in arrival order |
| `prototype/traces/` | The three traces of the paper (seeds 1-3) and their per-tenant files |
| `prototype/layout_v4dims.json` | Layout for queries of tenant B, which read the dimension tables from v4 |
| `prototype/run_trace.sh` | One run with one dispatcher |
| `prototype/run_owner.sh` | One run with the window adapter and two dispatchers |
| `prototype/run_plan.sh` | Run the lines of a plan file in order, with health checks around each run |
| `prototype/plan_paper.txt` | The 41 runs of the paper |
| `prototype/pm_devs.sh` | Device list for the optional perfmonger recorder |
| `analysis/merge_owner_run.py` | Merge the two tenants' outputs of a two-tenant run |
| `analysis/check_owner_run.py` | Check a two-tenant run (no read of a stopped volume, windows sent by the right tenant) |
| `analysis/x28_summary.py` | Per-run summary |
| `analysis/runs_lib.py` | Collect the run summaries and per-query timelines for the figure data and figures |
| `analysis/build_figdata.py`, `analysis/build_figdata_repeats.py` | Write `analysis/data/*.csv` |
| `analysis/figures.py` | Draw Figs. 4 and 5 and the notice figure |
| `analysis/names.json` | Case names used in the figures |
| `analysis/data/exp1.csv`, `exp2.csv`, `notice.csv` | Per-run results behind the paper |
