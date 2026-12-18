# Age of information at the actuator of robots commanded over MQTT: artifacts

Experiment scripts, analysis code and processed data behind the article *When the Network
Steers the Swarm: Age of Information at the Actuator of Robots Commanded over MQTT* by
Niroshan Herath, Isuru Nawinne and Roshan G. Ragel (Department of Computer Engineering,
University of Peradeniya).

The study commands simulated swarms of 5 to 40 robots at 60 Hz through a real EMQX broker
and real TCP connections, impairs only the robots' access link with Linux NetEm, and measures
the age of the command each robot acts on (E0-E6, 2714 runs). It then sends the same command
stream over a real 2.4 GHz Wi-Fi network to two ESP32 robots and three single-board
computers (E7, 80 runs), and replays what they received in the simulator (E8, 680 runs).

| Path | What |
|---|---|
| [`experiments/aoi/`](experiments/aoi/README.md) | Emulation experiments E0-E6 and the replay E8: stack set-up, link emulation, the arena, behaviours and conditions, run plans, runner, and the analysis |
| [`experiments/hw/`](experiments/hw/README.md) | The real-network experiment E7 (runner, receiver, broker polling), its analysis, and the measurement of the robot firmware's control-loop stalls |
| [`data/`](data/README.md) | Processed per-run tables, derived tables behind every figure and table, run plans, and the E7 delivery traces that E8 replays |

The raw records (every run's message and trajectory log, broker logs and the E7 receivers'
dumps, about 2 GB) are archived separately on Zenodo:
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
cd experiments/aoi/analysis      # E0-E6: figures, tables, numbers.tex
python report.py ../../../data/emulation ../../../data/emulation/tables ../../../out
cd ../../hw                      # E7, E8: figures, table, numbers_e7.tex
python e7_report.py ../../data/wifi/e7 ../../data/wifi/replay \
  ../../data/emulation/tables/runs.csv ../../out ../../data/wifi/qos40/runs.csv
```

Both write into `out/`. Run this way, every number (3947 in `numbers.tex`, 1450 in
`numbers_e7.tex`) and every table came out identical to the article's.

From the raw records, `experiments/aoi/analyze.sh <emulation dir>` rebuilds the per-run table
and the divergence analysis before the report, and `experiments/hw/e7_analyze.py` and
`experiments/aoi/analysis/replay.py` do the same for E7 and E8 (see the two READMEs).

## Licence

The code is released under the MIT licence ([`LICENSE`](LICENSE)); the data in `data/` under
Creative Commons Attribution 4.0 International ([`data/LICENSE.md`](data/LICENSE.md)).

## Citation

If you use these artifacts, please cite the article and this archive
([`CITATION.cff`](CITATION.cff)).
