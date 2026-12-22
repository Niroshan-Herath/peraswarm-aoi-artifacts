# Data

Processed records of the experiments, enough to regenerate every figure, table and number of
the article (see the [top-level README](../README.md)). The raw records (every run's message
and trajectory logs, and the E7 receivers' arrival dumps) are archived separately on Zenodo
([doi:10.5281/zenodo.25393864](https://doi.org/10.5281/zenodo.25393864)).
Times are in milliseconds unless a column name says otherwise (`_s`: seconds, `_m`: metres).
All broker runs used EMQX 5.8.8.

## `emulation/`: E0–E6, the controls and E9 (4880 runs)

| File | What |
|---|---|
| `tables/runs.csv` | One row per run: experiment, behaviour, swarm size `n`, channel condition `cond` (codes of the article's Table 3), actuation `policy`, `qos`, control rate `hz`, `seed`, repeat `rep`; task metrics (coverage, distance, obstacle and robot contacts, spread, ...); loop timing (`tick_*`, `ticks_skipped`); final-state and trajectory hashes; message counts and delivery; emulated-queue counters (`tc_*`); latency, gap and age-of-information summaries; slips and watchdog stop time (`stale_s`); flags for runs that overlapped a pause of the host or started before every robot had connected |
| `tables/effects_main.csv` | Paired effect of each condition on each task metric (mean difference, Student-*t* interval, Wilcoxon *p*, Holm-adjusted *p*) |
| `tables/effects_without_clock_steps.csv` | The same effects without the runs that overlap a clock step of the host |
| `tables/matched_arms.csv` | Constant broker delays against the direct path of the same whole-tick lag |
| `tables/predictors_main.csv`, `tables/predictors_delta.csv` | Out-of-sample *R*² of each communication measure (leave one family out, leave one condition out), and its difference from the mean age with bootstrap intervals |
| `tables/divergence_pairs.csv`, `tables/divergence_series.csv.gz` | Same-seed run pairs: identity, first slip, separation times, final divergence; and the divergence over time (to six significant digits) |
| `tables/icc.csv` | Intraclass correlation of task metrics with seed as the group |
| `tables/mitigation.csv`, `tables/drift.csv` | Effects of age-aware actuation and the local reflex; agreement of the controls with the main batch |
| `tables/rate20.csv` | E9: load, age, slips and effects at the 20 Hz control rate beside the same seeds at 60 Hz |
| `tables/versions_cells.csv`, `tables/versions_effects.csv` | The broker runs made on both EMQX 5.0.26 and 5.8.8: age, latency, delivery and slips per cell, and the primary effects in each version |
| `tables/offered_load.csv`, `tables/stacks_base.csv` | Offered load per behaviour; slip rate and tick timing per stack |
| `tables/qos40_runs.csv` | The QoS 1 control with 40 robots (also in `../wifi/qos40/`) |
| `results.jsonl` | The runner's record of every attempt (job, report, files), read by the analysis |
| `heartbeat.log` | The host's wall-clock time, written every 5 s of its monotonic clock: pauses of the host and steps of its wall clock (the report finds the runs that overlap a step from it) |
| `invalid.txt`, `rerun-*.txt` | Runs flagged for a rerun: overlapping a host pause, a power cut, or started before every robot's client had connected |
| `runner-*.log`, `plans/plan-*.jsonl` | Runner logs and the run plans of the batches (the later batches rerun the flagged runs) |
| `runs/*/comm.jsonl.gz` | Message logs of the four runs shown in the age-trace figure |

## `emulation-5.0.26/`

`tables/runs.csv`: the per-run table of a first version of the study, run on EMQX 5.0.26, used
only for the comparison of the two broker versions.

## `wifi/`: E7 (80 runs at 60 Hz, 24 at 20 Hz), E8 (680 runs) and the QoS 1 control (6 runs)

| File | What |
|---|---|
| `e7/tables/streams.csv` | One row per run and receiver stream (robot): condition (`ps` power saving, `qos`, `load`), receiver kind and device, delivery, one-way delay percentiles (`d_*`), age of information (`aoi_*`), its decomposition terms, watchdog shares, longest gap, clock-offset bound |
| `e7/tables/sync.csv` | Clock alignment of every device before and after every run |
| `e7/tables/queues.csv` | The broker's per-session queue maxima and discards per condition |
| `e7/tables/aoi_samples.npz` | Per-tick age samples behind the complementary CDFs |
| `e7/runs/*/run.json`, `bridge.json`, `iperf3.json` | Per run: metadata, the receiver sessions reset before it, and link state of the receivers (network name and access-point address removed), the clock bridge between the host's slewed and raw clocks, and the competing download's log |
| `e7/results.jsonl`, `e7/emqx_poll.jsonl`, `e7/emqx_clients_end.json`, `e7/emqx_metrics_end.json`, `e7/emqx.log` | Run list; the broker's session statistics, polled every 2 s during the runs and at the end; the broker's metrics at the end; the broker's log |
| `e7h20/` | The same for E7 at a 20 Hz control rate (eight conditions, three repeats) |
| `traces/e7-*.json` | Delivery traces of robots 0–9 per E7 run at 60 Hz (delay of every command, or its loss), replayed in E8 |
| `replay/` | E8: per-run table, effects against the ideal channel, out-of-sample predictor scores and points, and the determinism check |
| `qos40/runs.csv` | The simulation-only control at QoS 1 with 40 robots |
| `plans/` | The run plan of E8 |

Licence: [CC BY 4.0](LICENSE.md).
