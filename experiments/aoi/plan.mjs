#!/usr/bin/env node
// Writes the jobs of one or more experiments as JSON lines (runner.mjs runs them).
//
//   node plan.mjs <experiment>... > plan.jsonl
//
// Experiments (all 60 s simulation runs; seeds block the comparisons between conditions):
//   pilot     a few runs of every kind, to check the set-up
//   direct    ideal channel and fixed-delay direct channels (deterministic, fast-forward), 2 runs per seed
//   main      every broker condition, 10 robots, 4 behaviours, 10 seeds; 2 runs per seed for base, l5, ge
//   observer  measurement on/off pairs (observer effect), random walk 30 seeds, flocking 15 seeds
//   mitig     actuation policies under the conditions that hurt, 6 seeds
//   qos       MQTT QoS 1 under selected conditions, 6 seeds
//   scale     5, 20 and 40 robots under selected conditions, 6 seeds
//   qos40     QoS 1 with 40 robots over the unimpaired broker, random walk, 6 seeds: whether the
//             controller keeps up without E7's physical receivers (compare scale's QoS 0 runs)
//   more      more seeds for the delay and 10 % loss cells (30) and the walk's mitigation cells (20)
//   rate20    walk and flocking at a 20 Hz loop under selected conditions, 10 seeds
//   hashcheck E2 direct runs again after a back-end change (final-state hashes must match)
//   replay    the Wi-Fi deliveries recorded in E7 (experiments/hw) replayed on the direct channel,
//             every E7 condition, 10 seeds (seed i replays repeat (i mod 5) + 1), and the ideal
//             channel for the same seeds again (the comparison, and a check of determinism)

import { BEHAVIOURS, jobId } from './design.mjs'

const B = Object.keys(BEHAVIOURS)
const seeds = (from, count) => Array.from({ length: count }, (_, i) => from + i)
const MAIN_SEEDS = seeds(1001, 10)
const SUB_SEEDS = seeds(1001, 6)
// Added after the supervisors' review: the delay and 10 % loss cells, which carry the main
// effects, go from 10 to 30 seeds, and the random walk's mitigation cells from 6 to 20
const MORE_SEEDS = seeds(1011, 20)
const MORE_SUB_SEEDS = seeds(1007, 14)

// nd: TCP_NODELAY on the command connections (DEFAULT_ND for every experiment unless given)
const DEFAULT_ND = process.env.PX_ND !== '0'
const job = (o) => ({
  exp: o.exp, behaviour: o.behaviour, n: o.n ?? 10, cond: o.cond, policy: o.policy ?? 'none', qos: o.qos ?? 0, nd: o.nd ?? DEFAULT_ND,
  seed: o.seed, rep: o.rep ?? 1, measure: o.measure ?? true, traj: o.traj ?? true, ...(o.trace ? { trace: o.trace } : {}),
  ...(o.hz ? { hz: o.hz } : {}),
})

const EXPERIMENTS = {
  pilot: () => [
    job({ exp: 'pilot', behaviour: 'walk', cond: 'ideal', seed: 1 }),
    job({ exp: 'pilot', behaviour: 'walk', cond: 'ideal', seed: 1, rep: 2 }),
    job({ exp: 'pilot', behaviour: 'walk', cond: 't6', seed: 1 }),
    job({ exp: 'pilot', behaviour: 'walk', cond: 'base', seed: 1 }),
    job({ exp: 'pilot', behaviour: 'walk', cond: 'd100', seed: 1 }),
    job({ exp: 'pilot', behaviour: 'walk', cond: 'l5', seed: 1 }),
    job({ exp: 'pilot', behaviour: 'walk', cond: 'bw1', seed: 1 }),
    job({ exp: 'pilot', behaviour: 'walk', cond: 'wifi', seed: 1 }),
    job({ exp: 'pilot', behaviour: 'flock', cond: 'ge', seed: 1, policy: 'both' }),
  ],
  nagle: () =>
    ['walk', 'flock'].flatMap((behaviour) =>
      ['base', 'd5', 'd100', 'l5'].flatMap((cond) => seeds(4001, 3).flatMap((seed) => [true, false].map((nd) => job({ exp: 'nagle', behaviour, cond, nd, seed }))))
    ),
  direct: () =>
    B.flatMap((behaviour) =>
      ['ideal', 't1', 't3', 't6', 't12'].flatMap((cond) =>
        MAIN_SEEDS.flatMap((seed) => [1, 2].map((rep) => job({ exp: 'direct', behaviour, cond, seed, rep })))
      )
    ),
  // Is a constant broker delay the same as a fixed delay of whole ticks? (compare state hashes)
  equiv: () =>
    B.flatMap((behaviour) => ['t4', 't7', 't13'].flatMap((cond) => MAIN_SEEDS.map((seed) => job({ exp: 'direct', behaviour, cond, seed })))),
  main: () =>
    B.flatMap((behaviour) =>
      ['base', 'd5', 'd50', 'd100', 'd200', 'jit', 'l1', 'l2', 'l5', 'l10', 'ge', 'wifi', 'bw2', 'bw12', 'bw1', 'bw05'].flatMap((cond) =>
        MAIN_SEEDS.flatMap((seed) =>
          (['base', 'l5', 'ge'].includes(cond) ? [1, 2] : [1]).map((rep) => job({ exp: 'main', behaviour, cond, seed, rep }))
        )
      )
    ),
  observer: () =>
    [
      ...seeds(2001, 30).map((seed) => ['walk', seed]),
      ...seeds(3001, 15).map((seed) => ['flock', seed]),
    ].flatMap(([behaviour, seed]) => [true, false].map((on) => job({ exp: 'observer', behaviour, cond: 'base', seed, measure: on, traj: on }))),
  mitig: () =>
    B.flatMap((behaviour) =>
      ['age', 'reflex', 'both'].flatMap((policy) =>
        ['ideal', 'base', 'd100', 'd200', 'l5', 'l10', 'ge', 'bw05'].flatMap((cond) =>
          SUB_SEEDS.map((seed) => job({ exp: 'mitig', behaviour, cond, policy, seed }))
        )
      )
    ),
  // Controls run again in a later batch: the unmitigated cells of E4 and the QoS 0 cells of E5
  // (their first instances ran in E3, in an earlier batch); comparing them with E3 also checks
  // for drift between batches
  ctrl: () =>
    B.flatMap((behaviour) => [
      ...['ideal', 'base', 'd100', 'd200', 'l5', 'l10', 'ge', 'bw05'].flatMap((cond) => SUB_SEEDS.map((seed) => job({ exp: 'ctrl', behaviour, cond, seed }))),
      ...['d100', 'l5', 'ge', 'bw1', 'bw05'].flatMap((cond) => SUB_SEEDS.map((seed) => job({ exp: 'ctrl', behaviour, cond, seed }))),
    ]),
  qos: () =>
    B.flatMap((behaviour) =>
      ['base', 'd100', 'l5', 'ge', 'bw1', 'bw05'].flatMap((cond) => SUB_SEEDS.map((seed) => job({ exp: 'qos', behaviour, cond, qos: 1, seed })))
    ),
  replay: () => {
    const e7 = []
    for (const ps of [0, 1]) for (const q of [0, 1]) for (const load of ['n10', 'n40', 'bgp', 'bgb']) e7.push(`ps${ps}-q${q}-${load}`)
    return B.flatMap((behaviour) =>
      MAIN_SEEDS.flatMap((seed) => [
        job({ exp: 'replay', behaviour, cond: 'ideal', seed }),
        ...e7.map((c) => job({ exp: 'replay', behaviour, cond: 'trace', seed, trace: `e7-${c}-r${((seed - 1001) % 5) + 1}.json` })),
      ])
    )
  },
  // More seeds for the cells that carry the main effects (same experiment names, so the
  // analysis pools them with the first seeds): direct ideal and fixed delays, the matched
  // fixed delays, the unimpaired broker, delay, jitter and 10 % loss (4 behaviours), and the
  // random walk's controls and mitigation policies under delay and 10 % loss
  more: () => [
    ...B.flatMap((behaviour) =>
      ['ideal', 't1', 't3', 't6', 't12'].flatMap((cond) =>
        MORE_SEEDS.flatMap((seed) => [1, 2].map((rep) => job({ exp: 'direct', behaviour, cond, seed, rep })))
      )
    ),
    ...B.flatMap((behaviour) => ['t4', 't7', 't13'].flatMap((cond) => MORE_SEEDS.map((seed) => job({ exp: 'direct', behaviour, cond, seed })))),
    ...B.flatMap((behaviour) =>
      ['base', 'd5', 'd50', 'd100', 'd200', 'jit', 'l10'].flatMap((cond) =>
        MORE_SEEDS.flatMap((seed) => (cond === 'base' ? [1, 2] : [1]).map((rep) => job({ exp: 'main', behaviour, cond, seed, rep })))
      )
    ),
    ...['ideal', 'base', 'd100', 'd200', 'l10'].flatMap((cond) => MORE_SUB_SEEDS.map((seed) => job({ exp: 'ctrl', behaviour: 'walk', cond, seed }))),
    ...['age', 'reflex', 'both'].flatMap((policy) =>
      ['ideal', 'base', 'd100', 'd200', 'l10'].flatMap((cond) => MORE_SUB_SEEDS.map((seed) => job({ exp: 'mitig', behaviour: 'walk', cond, policy, seed })))
    ),
  ],
  // The same set-up at a 20 Hz loop, the rate of the physical robots' programs: the two
  // behaviours that move (random walk, flocking), the ideal channel, the unimpaired broker,
  // delay, 10 % loss, and the bandwidths that load the link as at 60 Hz (bw033, bw017) or
  // with the same rates as there (bw1, bw05)
  rate20: () =>
    ['walk', 'flock'].flatMap((behaviour) =>
      ['ideal', 'base', 'd50', 'd100', 'd200', 'l10', 'bw1', 'bw05', 'bw033', 'bw017'].flatMap((cond) =>
        MAIN_SEEDS.map((seed) => job({ exp: 'rate20', behaviour, cond, seed, hz: 20 }))
      )
    ),
  // After a back-end change: the same direct runs as in E2 again, whose final-state hashes must
  // not change (the 60 Hz loop is unchanged)
  hashcheck: () =>
    B.flatMap((behaviour) => ['ideal', 't6'].flatMap((cond) => seeds(1001, 3).map((seed) => job({ exp: 'direct', behaviour, cond, seed })))),
  qos40: () => SUB_SEEDS.map((seed) => job({ exp: 'qos40', behaviour: 'walk', n: 40, cond: 'base', qos: 1, seed })),
  scale: () =>
    B.flatMap((behaviour) =>
      [5, 20, 40].flatMap((n) =>
        ['ideal', 'base', 'd100', 'l5', 'bw2'].flatMap((cond) => SUB_SEEDS.map((seed) => job({ exp: 'scale', behaviour, n, cond, seed })))
      )
    ),
}

const names = process.argv.slice(2)
if (!names.length || names.some((n) => !EXPERIMENTS[n])) {
  console.error(`usage: node plan.mjs <${Object.keys(EXPERIMENTS).join('|')}>...`)
  process.exit(2)
}
const seen = new Set()
for (const name of names) {
  for (const j of EXPERIMENTS[name]()) {
    const id = jobId(j)
    if (seen.has(id)) continue
    seen.add(id)
    process.stdout.write(JSON.stringify(j) + '\n')
  }
}
