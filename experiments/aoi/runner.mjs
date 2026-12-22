#!/usr/bin/env node
// Runs an experiment plan (plan.mjs) on the stacks started by stack.sh. One worker per stack
// takes jobs from a shared queue in a fixed random order, sets the stack's robot link
// (netem.sh), runs the simulation test through the real API and broker, and appends the
// result to results.jsonl with the run's message and trajectory logs. Rerunning resumes:
// jobs with a result are skipped. Touch <data>/STOP to stop after the running jobs.
//
//   node runner.mjs --plan <plan.jsonl> --stacks 5 [--data ~/pxexp] [--ordered] [--traces <dir>]
//
// --traces: copy the replay traces (*.json) from this directory into every stack first.

import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { existsSync, mkdirSync, readFileSync, appendFileSync, writeFileSync, renameSync, readdirSync, copyFileSync } from 'node:fs'
import { loadavg } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { ARENA, ROBOT, BEHAVIOURS, CONDITIONS, POLICIES, jobId } from './design.mjs'

const run = promisify(execFile)
const HERE = path.dirname(fileURLToPath(import.meta.url))
const args = process.argv.slice(2)
const opt = (name, fallback) => {
  const i = args.indexOf(`--${name}`)
  return i >= 0 && args[i + 1] !== undefined ? args[i + 1] : fallback
}
const PLAN = opt('plan')
const STACKS = Number(opt('stacks', 1))
const DATA = opt('data', process.env.PXEXP || path.join(process.env.HOME, 'pxexp'))
// Where stack.sh keeps each stack's uploads and set-up (PXEXP of stack.sh)
const STACK_DATA = opt('stack-data', process.env.PXEXP || path.join(process.env.HOME, 'pxexp'))
const ORDERED = args.includes('--ordered')
const SHUFFLE_SEED = Number(opt('shuffle-seed', 20261214))
const TRACES = opt('traces')
const RESULTS = path.join(DATA, 'results.jsonl')
const RUNS = path.join(DATA, 'runs')
if (!PLAN) {
  console.error('usage: node runner.mjs --plan plan.jsonl --stacks K [--data DIR]')
  process.exit(2)
}
mkdirSync(RUNS, { recursive: true })

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const stamp = () => new Date().toISOString()
const log = (...a) => console.log(stamp().slice(11, 19), ...a)

// ---- Stack API --------------------------------------------------------------------------

class Stack {
  constructor(k) {
    this.k = k
    this.api = `http://127.0.0.1:${3100 + k}`
    this.setupFile = path.join(STACK_DATA, `stack${k}`, 'setup.json')
  }

  async request(method, url, body, retried = false) {
    const res = await fetch(`${this.api}${url}`, {
      method,
      headers: { 'Content-Type': 'application/json', ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}) },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    if (res.status === 401 && !retried && this.setup) {
      await this.login()
      return this.request(method, url, body, true)
    }
    const data = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(`stack ${this.k} ${method} ${url}: ${res.status} ${JSON.stringify(data).slice(0, 300)}`)
    return data
  }

  async login() {
    const { email, password } = this.setup
    const data = await this.request('POST', '/api/auth/login', { email, password }, true)
    this.token = data.token
  }

  /** Account, arena, robot design and behaviours on this stack (made once, kept in setup.json). */
  async prepare() {
    const save = () => {
      mkdirSync(path.dirname(this.setupFile), { recursive: true })
      writeFileSync(this.setupFile, JSON.stringify(this.setup, null, 2))
    }
    if (existsSync(this.setupFile)) {
      this.setup = JSON.parse(readFileSync(this.setupFile, 'utf8'))
    } else {
      const email = `experiments@stack${this.k}.test`
      const password = `px-${Math.random().toString(36).slice(2)}-${Date.now()}`
      await run('docker', ['exec', 'px-db', 'psql', '-U', 'px', '-d', `px${this.k}`, '-qc', `DELETE FROM "User" WHERE email='${email}'`])
      await this.request('POST', '/api/auth/register', { email, password, name: `Experiments ${this.k}` })
      await run('docker', ['exec', 'px-db', 'psql', '-U', 'px', '-d', `px${this.k}`, '-qc',
        `UPDATE "User" SET status='APPROVED', role='SUPER_ADMIN' WHERE email='${email}'`])
      this.setup = { email, password }
      save()
    }
    await this.login()
    if (!this.setup.arenaId) {
      this.setup.arenaId = (await this.request('POST', '/api/environment', ARENA)).data.id
      save()
    }
    if (!this.setup.categoryId) {
      this.setup.categoryId = (await this.request('POST', '/api/robot-catalog/categories', ROBOT)).data.id
      save()
    }
    this.setup.behaviours ??= {}
    for (const [key, b] of Object.entries(BEHAVIOURS)) {
      if (this.setup.behaviours[key]) continue
      const created = await this.request('POST', '/api/robot-catalog/algorithms', {
        name: b.name,
        runtime: 'blocks',
        parameters: { blockConfig: { loop: true, blocks: b.blocks } },
        targets: ['VIRTUAL'],
      })
      this.setup.behaviours[key] = created.data.id
      save()
    }
  }

  async netem(cond) {
    const c = CONDITIONS[cond]
    const script = path.join(HERE, 'netem.sh')
    if (c.path === 'mqtt' && c.netem) await run('bash', [script, String(this.k), 'set', c.netem])
    else await run('bash', [script, String(this.k), 'clear'])
  }

  async netemStats(cond) {
    if (!CONDITIONS[cond].netem) return null
    try {
      const { stdout } = await run('bash', [path.join(HERE, 'netem.sh'), String(this.k), 'stats'])
      const parsed = JSON.parse(stdout)
      const band = (list) => (list ?? []).find((q) => q.kind === 'netem') ?? null
      const brief = (q) => q && { bytes: q.bytes, packets: q.packets, drops: q.drops, overlimits: q.overlimits, requeues: q.requeues, backlog: q.backlog, qlen: q.qlen }
      return { down: brief(band(parsed.down)), up: brief(band(parsed.up)) }
    } catch (e) {
      return { error: String(e.message ?? e) }
    }
  }
}

// ---- Jobs -------------------------------------------------------------------------------

function submission(stack, job) {
  const s = stack.setup
  const algorithmId = s.behaviours[job.behaviour]
  const cond = CONDITIONS[job.cond]
  return {
    testType: 'SIMULATION',
    arenaId: s.arenaId,
    robotType: 'VIRTUAL',
    robotMix: [{ categoryId: s.categoryId, count: job.n, algorithmId }],
    placement: { mode: 'random' },
    algorithmIds: [algorithmId],
    algorithmAllocations: [{ id: algorithmId, count: job.n }],
    seed: job.seed,
    measureCommunication: job.measure,
    recordTrajectory: job.traj,
    channel: job.trace
      ? { path: 'direct', trace: job.trace, fastForward: job.fastForward !== false }
      : cond.path === 'direct'
      ? { path: 'direct', delayTicks: cond.delayTicks, fastForward: job.fastForward !== false }
      : { path: 'mqtt', qos: job.qos, tcpNoDelay: job.nd === true },
    actuation: { ageAware: false, localReflex: false, ...POLICIES[job.policy] },
    ...(job.hz ? { loopHz: job.hz } : {}),
  }
}

function moveLog(stack, kind, name, dest) {
  if (typeof name !== 'string') return null
  const src = path.join(STACK_DATA, `stack${stack.k}`, 'uploads', kind, name)
  if (!existsSync(src)) return null
  renameSync(src, dest)
  return path.relative(DATA, dest)
}

async function runJob(stack, job) {
  const id = jobId(job)
  const fast = CONDITIONS[job.cond].path === 'direct' && job.fastForward !== false
  await stack.netem(job.cond)
  await sleep(fast ? 50 : 500)
  const startedAt = stamp()
  const load = loadavg()[0]
  const t0 = Date.now()
  const { data } = await stack.request('POST', '/api/testing/submit', submission(stack, job))
  await stack.request('POST', '/api/simulation/start', { testId: data.id })
  const deadline = Date.now() + (fast ? 120_000 : 300_000)
  let test = null
  while (Date.now() < deadline) {
    await sleep(fast ? 300 : 2000)
    const res = await stack.request('GET', `/api/testing/${data.id}`)
    if (res.data.status === 'COMPLETED' && res.data.report?.metrics) {
      test = res.data
      break
    }
    if (res.data.status === 'FAILED') throw new Error(`run ${data.id} failed`)
  }
  if (!test) throw new Error(`run ${data.id} did not finish in time`)
  const wallS = (Date.now() - t0) / 1000
  const tc = await stack.netemStats(job.cond)
  const dir = path.join(RUNS, id.replace(/:/g, '_'))
  mkdirSync(dir, { recursive: true })
  const m = test.report.metrics
  const files = {
    comm: moveLog(stack, 'comm', m.comm?.log, path.join(dir, 'comm.jsonl.gz')),
    traj: moveLog(stack, 'traj', m.trajectory?.log, path.join(dir, 'traj.jsonl.gz')),
  }
  // The test row is not needed any more (its metrics are in the results)
  await stack.request('DELETE', `/api/testing/${data.id}`).catch(() => {})
  return { id, job, stack: stack.k, testId: data.id, startedAt, endedAt: stamp(), wallS, loadavg1: load, tc, files, metrics: m }
}

// ---- Main -------------------------------------------------------------------------------

function mulberry32(seed) {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) | 0
    let t = Math.imul(a ^ (a >>> 15), a | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

const plan = readFileSync(PLAN, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l))
const done = new Set(
  existsSync(RESULTS)
    ? readFileSync(RESULTS, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l)).filter((r) => !r.error).map((r) => r.id)
    : []
)
// Runs that overlapped a host pause (analysis/collect.py) are run again
const INVALID = path.join(DATA, 'invalid.txt')
if (existsSync(INVALID)) for (const id of readFileSync(INVALID, 'utf8').split('\n').filter(Boolean)) done.delete(id)
const queue = plan.filter((j) => !done.has(jobId(j)))
if (!ORDERED) {
  const random = mulberry32(SHUFFLE_SEED)
  for (let i = queue.length - 1; i > 0; i -= 1) {
    const j = Math.floor(random() * (i + 1))
    ;[queue[i], queue[j]] = [queue[j], queue[i]]
  }
}
const total = queue.length
log(`${plan.length} jobs in the plan, ${done.size} done, ${total} to run on ${STACKS} stacks`)

const stacks = Array.from({ length: STACKS }, (_, i) => new Stack(i + 1))
for (const s of stacks) await s.prepare()
if (TRACES) {
  const names = readdirSync(TRACES).filter((f) => f.endsWith('.json'))
  for (const s of stacks) {
    const dir = path.join(STACK_DATA, `stack${s.k}`, 'uploads', 'traces')
    mkdirSync(dir, { recursive: true })
    for (const f of names) copyFileSync(path.join(TRACES, f), path.join(dir, f))
  }
  log(`${names.length} traces copied to the stacks`)
}
log('stacks ready')

let finished = 0
let failed = 0
const attempts = new Map()
async function worker(stack) {
  while (queue.length) {
    if (existsSync(path.join(DATA, 'STOP'))) return
    const job = queue.shift()
    const id = jobId(job)
    try {
      const result = await runJob(stack, job)
      appendFileSync(RESULTS, JSON.stringify(result) + '\n')
      finished += 1
      const c = result.metrics.comm?.commands
      log(`[${finished + failed}/${total}] s${stack.k} ${id} cov=${result.metrics.coverage} hits=${result.metrics.obstacleContacts}/${result.metrics.robotContacts} ` +
        `aoi=${c?.ageMs?.mean ?? '-'} lat95=${c?.latencyMs?.p95 ?? '-'} deliv=${c?.deliveryRatio ?? '-'} skip=${result.metrics.loop?.skipped} ${result.wallS.toFixed(0)}s`)
    } catch (e) {
      const n = (attempts.get(id) ?? 0) + 1
      attempts.set(id, n)
      log(`s${stack.k} ${id} FAILED (attempt ${n}): ${e.message}`)
      if (n < 2) queue.push(job)
      else {
        failed += 1
        appendFileSync(RESULTS, JSON.stringify({ id, job, stack: stack.k, error: String(e.message), at: stamp() }) + '\n')
      }
      await sleep(5000)
      await stack.login().catch(() => {})
    }
  }
}
await Promise.all(stacks.map(worker))
for (const s of stacks) await s.netem('base').catch(() => {})
log(`finished: ${finished} ok, ${failed} failed`)
