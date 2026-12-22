# Stalls, delay and overload at the actuator of robots commanded over MQTT: artifacts

Experiment scripts, analysis code and processed data behind the article *When the Network
Steers the Swarm: Stalls, Delay and Overload at the Actuator of Robots Commanded over MQTT* by
Niroshan Herath, Isuru Nawinne and Roshan G. Ragel (Department of Computer Engineering,
University of Peradeniya).

The study commands simulated swarms of 5 to 40 robots through a real EMQX 5.8.8 broker and
real TCP connections, impairs only the robots' access link with Linux NetEm, and measures the
age of the command each robot acts on (E0-E6, the controls and E9: 4880 runs, 200 of them at a
20 Hz control rate, the others at 60 Hz). It then sends the same command stream over a real
2.4 GHz Wi-Fi network to two ESP32 robots and three single-board computers (E7: 80 runs at
60 Hz, 24 at 20 Hz), and replays what they received in the simulator (E8, 680 runs).

| Path | What |
|---|---|
| [`experiments/aoi/`](experiments/aoi/README.md) | Emulation experiments E0-E6, E9 and the replay E8: stack set-up, link emulation, the arena, behaviours and conditions, run plans, runner, and the analysis |
| [`experiments/hw/`](experiments/hw/README.md) | The real-network experiment E7 (runner, receiver, broker polling), its analysis, and the measurement of the robot firmware's control-loop stalls |
| [`data/`](data/README.md) | Processed per-run tables, derived tables behind every figure and table, run plans, and the E7 delivery traces that E8 replays |

The raw records (every run's message and trajectory log, broker logs and the E7 receivers'
dumps) are archived separately on Zenodo:
[doi:10.5281/zenodo.25393864](https://doi.org/10.5281/zenodo.25393864).

The PeraSwarm testbed itself (back end, robot firmware) is under active development and is
not part of this repository; the experiment scripts drive it through its web API. Its source
at the state used in the article is available from the authors on request.

## Reproducing the results

The figures, tables and every number quoted in the article are generated from `data/`. With
Python 3.12 and the packages in [`requirements.txt`](requirements.txt), from the repository
root:

```bash
pip install -r requirements.txt
cd experiments/aoi/analysis      # E0-E6, E9: figures, tables, numbers.tex
PX_OLD_TABLES=../../../data/emulation-5.0.26/tables \
  python report.py ../../../data/emulation ../../../data/emulation/tables ../../../out
cd ../../hw                      # E7, E8: figures, tables, numbers_e7.tex
python e7_report.py ../../data/wifi/e7 ../../data/wifi/replay \
  ../../data/emulation/tables/runs.csv ../../out ../../data/wifi/qos40/runs.csv
```

Both write into `out/`. Run this way, every number (4237 in `numbers.tex`, 1660 in
`numbers_e7.tex`) and every table came out identical to the article's. `PX_OLD_TABLES` points
the report at the runs of a first version of the study on EMQX 5.0.26, for the comparison of
the two broker versions; without it that comparison is skipped.

From the raw records, `experiments/aoi/analyze.sh <emulation dir>` rebuilds the per-run table
and the divergence analysis before the report, and `experiments/hw/e7_analyze.py` and
`experiments/aoi/analysis/replay.py` do the same for E7 and E8 (see the two READMEs).

## Licence

The code is released under the MIT licence ([`LICENSE`](LICENSE)); the data in `data/` under
Creative Commons Attribution 4.0 International ([`data/LICENSE.md`](data/LICENSE.md)).

## Citation

If you use these artifacts, please cite the article and this archive
([`CITATION.cff`](CITATION.cff)).
