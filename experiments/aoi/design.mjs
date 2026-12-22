// Experiment design shared by plan.mjs (which runs to make) and runner.mjs (how to make one):
// the arena, the robot, the four behaviours, the channel conditions and actuation policies.

/** 4 m x 4 m arena with four pillars and a central block (heights 0.3 m). */
export const ARENA = {
  name: 'AoI experiments arena (4 x 4 m)',
  type: 'land',
  dimensions: { x: 4, y: 0.5, z: 4 },
  physics: {},
  startPos: [0, 0, 0],
  endPos: [0, 0, 0],
  obstacles: [
    { id: 'pillar-nw', type: 'cylinder', position: [-1, 0.15, -1], scale: [0.3, 0.3, 0.3], rotation: [0, 0, 0] },
    { id: 'pillar-ne', type: 'cylinder', position: [1, 0.15, -1], scale: [0.3, 0.3, 0.3], rotation: [0, 0, 0] },
    { id: 'pillar-sw', type: 'cylinder', position: [-1, 0.15, 1], scale: [0.3, 0.3, 0.3], rotation: [0, 0, 0] },
    { id: 'pillar-se', type: 'cylinder', position: [1, 0.15, 1], scale: [0.3, 0.3, 0.3], rotation: [0, 0, 0] },
    { id: 'block', type: 'box', position: [0, 0.15, 0], scale: [0.4, 0.3, 0.4], rotation: [0, 0, 0] },
  ],
}

/** A small differential-drive swarm robot with an omnidirectional 0.8 m range sensor. */
export const ROBOT = {
  name: 'Swarm robot (AoI experiments)',
  shape: 'circular',
  dimensions: { radius: 0.075, height: 0.08 },
  maxSpeed: 0.3,
  batteryMah: 2000,
  sensors: [{ direction: 0, fov: 360, range: 0.8 }],
  appearance: { model: 'pera-swarm' },
}

const AVOID = { type: 'avoid', order: 1, params: { enabled: true, detection_radius: 0.3, turn_intensity: 0.5 } }

/** Behaviours: one block each (for the whole 60 s run) plus obstacle and robot avoidance. */
export const BEHAVIOURS = {
  walk: {
    name: 'Random walk',
    blocks: [{ type: 'random_walk', order: 0, params: { duration: 60, speed: 0.2, turn_interval: 2, max_turn: 90 } }, AVOID],
  },
  flock: {
    name: 'Flocking',
    blocks: [
      { type: 'flock', order: 0, params: { duration: 60, speed: 0.2, separation: 0.25, separation_weight: 1.5, alignment_weight: 1, cohesion_weight: 1 } },
      AVOID,
    ],
  },
  aggregate: {
    name: 'Aggregation',
    blocks: [{ type: 'aggregate', order: 0, params: { duration: 60, speed: 0.2, spacing: 0.3 } }, AVOID],
  },
  disperse: {
    name: 'Dispersion',
    blocks: [{ type: 'disperse', order: 0, params: { duration: 60, speed: 0.2, spacing: 0.6 } }, AVOID],
  },
}

/**
 * Channel conditions. netem: arguments for each direction of the robots' access link
 * (netem.sh); null = real broker, no emulation. path direct = no broker (ideal channel),
 * optionally with a fixed delay of whole 60 Hz ticks.
 */
export const CONDITIONS = {
  ideal: { path: 'direct', delayTicks: 0, label: 'Ideal (direct)' },
  t1: { path: 'direct', delayTicks: 1, label: 'Direct, 1 tick (16.7 ms)' },
  t3: { path: 'direct', delayTicks: 3, label: 'Direct, 3 ticks (50 ms)' },
  t6: { path: 'direct', delayTicks: 6, label: 'Direct, 6 ticks (100 ms)' },
  t12: { path: 'direct', delayTicks: 12, label: 'Direct, 12 ticks (200 ms)' },
  // The fixed delays a constant broker delay amounts to at 16.24 ms ticks: 50 ms -> 4, 100 -> 7, 200 -> 13
  t4: { path: 'direct', delayTicks: 4, label: 'Direct, 4 ticks' },
  t7: { path: 'direct', delayTicks: 7, label: 'Direct, 7 ticks' },
  t13: { path: 'direct', delayTicks: 13, label: 'Direct, 13 ticks' },
  base: { path: 'mqtt', netem: null, label: 'Broker, no emulation' },
  d5: { path: 'mqtt', netem: 'delay 5ms', label: 'Delay 5 ms' },
  d50: { path: 'mqtt', netem: 'delay 50ms', label: 'Delay 50 ms' },
  d100: { path: 'mqtt', netem: 'delay 100ms', label: 'Delay 100 ms' },
  d200: { path: 'mqtt', netem: 'delay 200ms', label: 'Delay 200 ms' },
  jit: { path: 'mqtt', netem: 'delay 50ms 25ms distribution normal', label: 'Jitter 50 ± 25 ms' },
  l1: { path: 'mqtt', netem: 'delay 5ms loss 1%', label: 'Loss 1 %' },
  l2: { path: 'mqtt', netem: 'delay 5ms loss 2%', label: 'Loss 2 %' },
  l5: { path: 'mqtt', netem: 'delay 5ms loss 5%', label: 'Loss 5 %' },
  l10: { path: 'mqtt', netem: 'delay 5ms loss 10%', label: 'Loss 10 %' },
  ge: { path: 'mqtt', netem: 'delay 5ms loss gemodel 1% 20% 100% 0%', label: 'Bursty loss (Gilbert-Elliott)' },
  wifi: { path: 'mqtt', netem: 'delay 5ms slot 5ms 25ms loss 1%', label: 'Wi-Fi-like (slotted + 1 % loss)' },
  // 10 robots at 60 Hz need about 0.96 Mbit/s towards the robots (204 B per command on the wire)
  bw2: { path: 'mqtt', netem: 'delay 5ms rate 2mbit', label: 'Bandwidth 2 Mbit/s' },
  bw12: { path: 'mqtt', netem: 'delay 5ms rate 1200kbit', label: 'Bandwidth 1.2 Mbit/s' },
  bw1: { path: 'mqtt', netem: 'delay 5ms rate 1mbit', label: 'Bandwidth 1 Mbit/s' },
  bw05: { path: 'mqtt', netem: 'delay 5ms rate 512kbit', label: 'Bandwidth 512 kbit/s' },
  // At a 20 Hz loop the commands need a third of that (about 0.32 Mbit/s): these two rates load
  // the link as 1 Mbit/s and 512 kbit/s do at 60 Hz (about 96 % and 188 %)
  bw033: { path: 'mqtt', netem: 'delay 5ms rate 333kbit', label: 'Bandwidth 333 kbit/s' },
  bw017: { path: 'mqtt', netem: 'delay 5ms rate 171kbit', label: 'Bandwidth 171 kbit/s' },
  // Direct channel replaying deliveries recorded on the real Wi-Fi network (experiments/hw, E7):
  // the job's trace names the file, robot i gets the trace's stream i
  trace: { path: 'direct', delayTicks: 0, label: 'Replayed Wi-Fi trace' },
}

/** Actuation policies (backend/src/services/actuation.ts). */
export const POLICIES = {
  none: {},
  age: { ageAware: true },
  reflex: { localReflex: true },
  both: { ageAware: true, localReflex: true },
}

export const jobId = (j) =>
  [j.exp, j.behaviour, `n${j.n}`, j.cond, j.policy, `q${j.qos}`, `nd${j.nd ? 1 : 0}`, `s${j.seed}`, `r${j.rep}`, `m${j.measure ? 1 : 0}`,
    ...(j.trace ? [`t${j.trace.replace(/\.json$/, '')}`] : []), ...(j.hz && j.hz !== 60 ? [`h${j.hz}`] : [])].join(':')
