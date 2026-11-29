# Case Study 1: Processor Power

Code and small inputs for Section V, Case Study 1 of the paper, and its Fig. 3.

Four tenants run micro-queries on in-memory DuckDB tables, one tenant per socket.
The power domain of each socket is its uncore clock.
Each tenant's dispatcher knows its arrivals in advance and runs one query at a time.
The arrival rate of each tenant alternates every 20 sec between 90% busy at the highest level and 30% busy.
The cases compared are:

| Case (paper) | Policy key | What sets the uncore |
|---|---|---|
| Static caps 1.7, 1.8, 2.0, 2.2 GHz | `K2`, `K4`, `K5`, `K6` | A fixed cap on the processor's automatic uncore control for the whole run |
| Off-the-shelf (the 2.4 GHz cap) | `T` | The processor's automatic control, unlimited |
| Load watcher | `L0.2` | The adapter polls each socket's cores every 0.1 sec and raises the uncore when they are busy |
| Own-socket windows | `W0.2` | Power-level windows sent only to the query's own socket's window adapter |
| Power-level windows | `X0.2` | As above, and joins with a large table (`j8u`) are also announced to the other sockets' adapters |
| Runs without power control (B) | `K7` (in the 9-level list) | Cores' frequency floor at 3.7 GHz, uncore fixed at 2.4 GHz |

For the window cases, the dispatcher announces for each query the lowest level that keeps its response time,
including waits, within (1 + ε)R̂_q, with ε = 0.2.
R̂_q is the mean execution time of the query's kind in the runs without power control.
Each socket's window adapter writes only the lower and upper limits of its uncore clock.
At the highest level it keeps the full range, so the processor's automatic control chooses the clock.
At a lower level it sets both limits to that level's clock.
A socket that no window needs is set to 1.2 GHz.

The results count a query as a slowdown-bound violation when its response time exceeds (1 + ε)R_q.
R_q is the query's mean response time over the three runs without power control on the same trace (Section III).
Energy is the RAPL energy of the processor packages and their DRAM.
Energy saved is measured against the runs without power control.

## Testbed

The experiments ran on Testbed 1 of the paper.
It has four Xeon Gold 6130 processors (2.1 GHz, 16 cores and 32 threads per socket) and 2.8 TB of DDR4 DRAM.
It ran Ubuntu 24.04 with Linux 6.8, `intel_pstate` with HWP, and the `intel_uncore_frequency` driver.
The firmware must let the operating system set the processor's P-states and the uncore range.

Some values in the code are specific to this machine.
Change them for another machine.

- 16 cores per socket: `run_tenants.sh` gives each tenant the first 16 logical CPUs of its package, and `stream.py` and `bench.py` default to 16 threads.
- `LOGCPUS=79` in `run_policy.sh` is the CPU of the recorders. It is the sibling thread of the last core of socket 0.
- The default `--cpus 0-15,64-79` of `make_levels.py` is one package's CPUs. `run_tenants.sh` passes the real list.
- The IPMI sensor numbers in `powersample.py` belong to the test machine's BMC. The paper uses only RAPL. The BMC readings are only recorded.

## Requirements

- Linux on Intel processors with RAPL (`/sys/class/powercap/intel-rapl:*`) and `intel_uncore_frequency`.
- Root through `sudo` (password-less is easiest). It is used for frequency and uncore settings (`freqd.py`, `adapter.py`), reading RAPL and IPMI, and `sysprep.sh`. `sysprep.sh` sets `numa_balancing` and stops cron and some systemd timers during a run, then restores them.
- `numactl`. If `numactl`, `ipmitool` or `turbostat` is missing, `prep.sh` unpacks it from the Ubuntu packages under `$WS/tools`. The runs use only `numactl`.
- Python 3.12 with DuckDB 2.0.0. `prep.sh` creates it as a `uv` virtual environment in `$WS/venv`.
- [perfmonger](https://github.com/hayamiz/perfmonger) in record mode, which logs CPU and I/O. Set `PM` to its binary, or put it on `PATH`. Set `PM_DEV` to the block device to record.
- For the figure: matplotlib and fontTools, and the TeX Gyre Termes OpenType fonts. Set `TERMES_OTF` if they are not under `/usr/share/texmf/fonts/opentype/public/tex-gyre/`.

## How to run

Choose a work directory `WS` for the database and the results.

```sh
export WS=/path/to/work            # data/, results/, venv/ and tools/ go here
cd "$WS"
/path/to/case_study_1_processors/prep.sh          # venv, kernel modules, data/micro.duckdb
PM=/path/to/perfmonger /path/to/case_study_1_processors/case_study_1.sh
```

`case_study_1.sh` runs the following steps in order. They take about 2.5 hours.

1. It runs B on 2 traces × 3 runs, on schedules spaced with the initial estimate in `data/p3_rhat_T.json`. Then it writes R̂_q to `results/p3_rhat_B.json`.
2. It runs the eight cases on 2 traces × 3 runs, on schedules spaced with R̂_q. One trace is 400 queries per run, 100 per tenant.
3. It runs B again on the schedules of step 2. These runs are the energy baseline and give R_q per query.
4. It writes the analysis to `results/cs1/`:
   - `energy.md` and `rqB_baseB_cs1.json`: energy saved against B, and the violations against R̂_q.
   - `violations.md` and `rqB_baseB_pq_cs1.json`: violation ratios with R_q per query. These are the points of Fig. 3.
   - `waits.txt`: the share of Power-level windows' violations that ran at the highest level after a wait.
   - `paired.txt`: Power-level windows against the 2.0 and 2.2 GHz caps, as paired differences with 95% intervals.
   - `figs/fig_cpu_scatter.pdf`: Fig. 3.

Each set saves the machine's settings before and after its runs and compares them (`state.sh`).
The whole script also checks the settings at its start against those at its end.
With `PROFILE_SWEEP=1`, the script first measures the per-kind, per-level profile on socket 0.
Otherwise it uses `data/profile.json`, the profile of the paper's runs.

To draw Fig. 3 from the included numbers only:

```sh
python3 cs1_fig.py --data rqB_baseB_pq --data-dir data --out-dir figs
```

Run it in this directory. It writes `figs/fig_cpu_scatter_rqB_baseB_pq.pdf` (Fig. 3) and `figs/fig_cpu_bars_rqB_baseB_pq.pdf`, a bar form of the same numbers. With `--paper` it also writes `figs/fig_cpu_scatter.pdf`, the name used in step 4.

## Files

| File | Role |
|---|---|
| `case_study_1.sh` | Runs everything above in order |
| `prep.sh` | Sets up the venv with DuckDB 2.0.0, loads the kernel modules, builds `data/micro.duckdb` and prints the settings the experiment depends on |
| `run_tenants.sh` | One set of runs: writes levels and schedules, runs the listed policies through `run_policy.sh` (one tenant and one window adapter per package), then runs `analyze_stream.py`, `compare_policies.py` and `outside_check.py` |
| `run_policy.sh` | Starts the recorders (`powersample.py`, perfmonger), the root helper `freqd.py` and the window adapters, then runs `stream.py` (or `bench.py` for a sweep) bound to each tenant's node |
| `stream.py` | The dispatcher: replays an announced arrival schedule on DuckDB under one policy per run, and sends power-level windows to the adapters |
| `adapter.py` | The window adapter of one package: combines the windows of all sessions and writes the cores' caps and the uncore range |
| `freqd.py` | Root helper: core and uncore settings, and RAPL energy at run boundaries |
| `powersample.py` | Samples RAPL and the BMC's power readings into a CSV |
| `make_levels.py` | Writes an adapter's level table from a level list |
| `make_schedule.py` | Writes an announced arrival schedule (mix of kinds, load phases, spacing from R̂_q) |
| `profile_alias.py` | Copies a profile entry to another level name |
| `bench.py` | Single-query sweep over frequency settings, and `mkdb`, which builds the micro-query database |
| `summarize.py` | Summarizes a sweep into the profile used by the dispatcher |
| `analyze_stream.py` | Per run: RAPL and AC energy, and the queries over the bound. Writes `runs_summary.csv` and `summary.md` |
| `compare_policies.py` | Paired differences against a base policy of the same repetition, with 95% t intervals |
| `outside_check.py` | Flags runs that work outside the measured node may have disturbed |
| `rhat_from_runs.py` | Per-kind mean execution time of one policy (R̂_q) |
| `cs1_energy.py` | Energy saved against the runs without power control |
| `cs1_violations.py` | Violation ratios with R_q per query (the points of Fig. 3) |
| `cs1_waits.py` | The share of violations that ran at the highest level after a wait |
| `cs1_fig.py`, `figstyle.py` | Fig. 3 (scatter), and a bar form of the same numbers |
| `sysprep.sh`, `state.sh`, `cpu_settings.sh` | Quiet the machine during a run, and record and compare the settings that a run may touch |
| `micro/` | `setup.sql` (tables) and the four query kinds: `comp` (compute only), `j5u` (join with a table that fits in the L3 cache), `j8u` (join with a large table), `scan` |
| `data/profile.json` | Per-kind, per-level execution times and powers on socket 0, from the paper's profile sweep |
| `data/p3_rhat_T.json` | Initial per-kind estimate used to space the schedules of step 1 |
| `data/p3_rhat_B.json` | R̂_q of the paper's runs (step 1) |
| `data/rqB_baseB_cs1.json`, `data/rqB_baseB_pq_cs1.json` | The paper's numbers from step 4: energy saved, and the points of Fig. 3 |

The policy keys `F`, `G`, `N`, `U` and `D` in `stream.py`, and the `stream` and `stream2` modes of `run_policy.sh`, are not used in Case Study 1.
`cs1_fig.py` can also read row files of the same form under other names (`--data`). Only the two files above are included.
