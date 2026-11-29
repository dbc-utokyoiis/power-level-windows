# Power-Level Windows from Query Engines

Code for the case studies in

> Yuto Hayamizu, Masaru Kitsuregawa, and Kazuo Goda.
> "Idle Now, Needed When? Power-Level Windows from Query Engines."
> Submitted to the ICDE 2027 Data Engineering Future Technologies (DEFT) track.

A query engine knows when each device power level will next be needed and how long a query can wait.
The prototype dispatcher passes this to power management as power-level windows.
It runs outside an unmodified DuckDB and reproduces the next-use tracker from profiles measured in earlier runs of each query.

## Layout

| Directory | Paper | Content |
|---|---|---|
| `case_study_1_processors/` | Section V, Case Study 1, Fig. 3 | Per-socket uncore clock control on a four-socket server (Testbed 1), four tenants, micro-queries on in-memory tables |
| `case_study_2_disks/` | Section V, Case Study 2, Figs. 4 and 5, Table I | Stopping and restarting four RAID-0 volumes of 28 HDDs (Testbed 2), TPC-H tables at scale factor 300 |

Each directory has its own README with requirements and the steps to run.

## Caution

The scripts change system settings and need root. Run them only on a dedicated test machine.

- Case Study 2 builds RAID-0 volumes with `mdadm` and `mkfs.ext4` when `hdd/setup_volumes.sh` is run with `--apply`. This destroys all data on the listed disks, and `--wipe` also erases their existing signatures. Even without `--apply`, the script spins up the listed disks. The runs put the disks into standby.
- Both case studies change the CPU frequency and uncore settings, stop cron and some systemd timers, and change `numa_balancing` during a run. Case Study 2 also drops the page cache, and at the end of a run it kills the processes in its cgroup (`CS2_CGROUP`). Do not point `CS2_CGROUP` at an existing cgroup.
- The settings are restored when a run ends or is interrupted, but not after `SIGKILL` or a power loss. If stopping a service fails partway, some services may stay stopped. In these cases, check and restore the settings by hand.

## Note on the code

The programs for the experiments, including the scripts that draw the figures, were written with Claude Code (Anthropic).
The authors reviewed them and verified the correctness of the experiments.

## License

MIT License. See [LICENSE](LICENSE).
