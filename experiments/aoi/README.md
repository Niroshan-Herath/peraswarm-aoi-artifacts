# Communication-timing experiments (age of information)

The harness behind the study of how the robots' command link (delay, jitter, loss,
bandwidth) changes what a swarm does, and which communication measure predicts it. It
drives the real backend and EMQX broker through the API, like a user would, on isolated
stacks; only the robots' access link is emulated.

| File | What |
|---|---|
| `stack.sh` | Starts K isolated stacks: per stack an EMQX broker (5.8.8, `MQ_IMAGE`) and a backend, pinned to their own CPUs, plus one shared PostgreSQL. The broker has a second listener (1884) for the virtual robots' connections. |
| `netem.sh` | Emulates a stack's robot link with Linux netem, in both directions, on port 1884 only. The controller's connection (1883) is never impaired. |
| `design.mjs` | Arena, robot, the four behaviours, the channel conditions and the actuation policies. |
| `plan.mjs` | The runs of each experiment (`pilot`, `nagle`, `direct`, `equiv`, `main`, `more`, `observer`, `mitig`, `qos`, `qos40`, `scale`, `ctrl`, `rate20`, `replay`, `hashcheck`). |
| `runner.mjs` | Runs a plan on the stacks in a fixed random order, resumable; writes `results.jsonl` and each run's message and trajectory logs. |
| `analysis/` | Python analysis (per-run table, divergence, effects, predictors, figures). |

## Set-up

Linux (WSL 2 works) with Docker, `tc`/`nsenter` and passwordless `sudo` (for `nsenter`),
Node.js 20 and Python 3.12.

```bash
# Backend image of the PeraSwarm testbed (its source is not part of this repository)
cd experiments/aoi
bash stack.sh up 5                      # stacks 1..5 on 127.0.0.1:3101..3105
node plan.mjs direct main observer > ~/pxexp/plan.jsonl
node runner.mjs --plan ~/pxexp/plan.jsonl --stacks 5
python3 -m venv ~/pxenv && ~/pxenv/bin/pip install numpy scipy pandas matplotlib statsmodels scikit-learn
~/pxenv/bin/python analysis/collect.py ~/pxexp ~/pxexp/tables
```

`touch ~/pxexp/STOP` stops the runner after the running jobs; running it again resumes.
`heartbeat.sh` writes the time every 5 s; `analysis/collect.py` flags runs that overlap a gap
(the host paused, e.g. a laptop asleep) and lists them in `invalid.txt`, which the runner runs
again. `analyze.sh` runs the whole analysis (pinned to CPU 0, away from the stacks) and writes
the paper's figures, tables and `numbers.tex`. The batches of the paper, on EMQX 5.8.8:

```bash
bash run-batch.sh v588 5 main more ctrl mitig qos scale rate20 observer nagle qos40 direct equiv
# the same command under new batch names reran the runs flagged in invalid.txt
```

`PX_OLD_TABLES=<5.0.26 data>/tables` makes the report compare the two broker versions on the
runs both made. The direct-path runs of the first data set involve no broker and were copied into
the new one before its batches, after a check (`hashcheck`) that they reproduce their final-state
hashes; the batches ran only the seeds added since.

## What a run is

A 60 s simulation test (60 Hz; 20 Hz in `rate20`) of 10 robots (5 to 40 in `scale`) in a 4 m x 4 m arena with
five obstacles, one behaviour, a seed, a channel condition and an actuation policy. The
test options used:

- `channel.path = mqtt`: every command crosses the broker; a robot stands still until its
  first command arrives. `direct`: no broker (ideal channel), optionally with a fixed delay
  of whole ticks, run in fast-forward: these runs are deterministic, and their
  `finalStateHash` is the same for the same seed.
- `actuation.ageAware`: the robot caps its speed so that it drives at most 5 cm on a command
  of the age it has. `actuation.localReflex`: the robot applies obstacle and robot
  avoidance to the command from its own current sensing.
- `measureCommunication` and `recordTrajectory`: message log (latency, delivery, AoI every
  tick) and poses at 10 Hz.

## Conditions

Each condition's netem arguments apply to each direction of the robot link (`design.mjs`):
delay 5/50/100/200 ms; jitter 50 ± 25 ms (normal); random loss 1/2/5/10 % (with 5 ms
delay); Gilbert-Elliott bursty loss (p = 1 %, r = 20 %, about 4.8 % loss in bursts of mean
5 packets); Wi-Fi-like slotting (packets released in bursts every 5-25 ms) with 1 % loss;
rate limits of 2, 1.2 and 1 Mbit/s and 512 kbit/s, and at 20 Hz also 333 and 171 kbit/s.
