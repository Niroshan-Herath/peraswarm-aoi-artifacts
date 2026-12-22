#!/usr/bin/env python3
"""E7: the platform's command stream over a real Wi-Fi network.

The server side is the paper's: the backend's 60 Hz loop publishes every virtual robot's
command to the EMQX broker (experiments/aoi/stack.sh, stack 1, robot listener published on
the LAN with ROBOT_PORT=1883), and the virtual robots drive the simulation as usual. Real
Wi-Fi stations subscribe to the same command topics, one robot's commands per receiver
connection, and note when each command arrived:

  - the two ESP32 robots (firmware `listen`/`tsync` topics), robots 0 and 1 of each run
  - the Orange Pis, PER_PI receiver processes each (tools/pxrecv.py), the other robots

Clocks: every receiver device is aligned to this host's CLOCK_MONOTONIC_RAW by min-RTT echo
through the broker before and after each run, linearly in between. The backend's message log
gives each command's send time on CLOCK_MONOTONIC (which it shares with this host), and NTP
slews that clock (by up to about 1 % in WSL), so a thread here samples both clocks every 20 ms
through the run (bridge.json) and the analysis maps the send times onto the raw clock.

Factors: receiver Wi-Fi power save (off/on), MQTT QoS (0/1), load (10 robots, 40 robots,
10 robots plus a TCP download to one Pi, paced at 16 Mbit/s or unpaced: the network carried
about 33 Mbit/s to a Pi). Every condition is run once per repeat, in a
random order per repeat. Results: <data>/e7/results.jsonl and <data>/e7/runs/<id>/.

    ~/pxenv/bin/python e7.py setup            # copy and start the Pi receivers
    ~/pxenv/bin/python e7.py run --repeats 5  # resumable; touch <data>/e7/STOP to stop
"""
import argparse
import gzip
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

import paho.mqtt.client as mqtt

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("PXEXP", str(Path.home() / "pxe7")))
OUT = DATA / "e7"  # run --hz 20: DATA / "e7h20"
HZ = 60  # the backend's loop rate (run --hz); a run is 60 s of simulated time at either rate
STACK = 1
API = f"http://127.0.0.1:{3100 + STACK}"
BROKER = ("127.0.0.1", 1883)  # the stack's robot listener, as published on the host
HOST_IP = "192.168.1.7"
PIS = {"opi14": "pi14", "opi20": "pi20", "opi21": "pi21"}  # ssh alias -> receiver name prefix
PER_PI = 13
BG_PI = ("opi21", "192.168.1.21")  # the bulk download's destination
ESP32 = {"esp0": 0, "esp2": 2}  # receiver name -> robot id
BEHAVIOUR = "walk"
SYNC_ROUNDS = 120
RECV_PATTERN = "[p]ython3 /home/orangepi/pxhw/pxrecv.py"


def now_us() -> int:
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW) // 1000


class ClockBridge:
    """Pairs (CLOCK_MONOTONIC us, CLOCK_MONOTONIC_RAW us) every 20 ms while it runs."""

    def __init__(self):
        self.pairs = []
        self.stop_flag = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def loop(self):
        while not self.stop_flag.is_set():
            m1 = time.monotonic_ns()
            r = time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
            m2 = time.monotonic_ns()
            self.pairs.append(((m1 + m2) // 2000, r // 1000))
            time.sleep(0.02)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.stop_flag.set()
        self.thread.join()
        return self.pairs


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---- receivers --------------------------------------------------------------------------

def receivers():
    r = [dict(name=name, kind="esp32", prefix=f"peraswarm/robot/{rid}/", device=name) for name, rid in ESP32.items()]
    for host, short in PIS.items():
        for j in range(PER_PI):
            name = f"{short}{chr(97 + j)}"
            r.append(dict(name=name, kind="pi", host=host, prefix=f"pxhw/{name}/", device=host))
    return r


RECEIVERS = receivers()
BY_NAME = {r["name"]: r for r in RECEIVERS}


def assignment(n: int) -> dict:
    """Robot index -> receiver: robots 0 and 1 on the ESP32s, the rest in contiguous blocks on the Pis."""
    out = {0: "esp0", 1: "esp2"}
    rest = list(range(2, n))
    hosts = list(PIS.values())
    size = [len(rest) // len(hosts) + (1 if i < len(rest) % len(hosts) else 0) for i in range(len(hosts))]
    k = 0
    for h, s in zip(hosts, size):
        for j in range(s):
            out[rest[k]] = f"{h}{chr(97 + j)}"
            k += 1
    return out


# ---- conditions -------------------------------------------------------------------------

# bg: a TCP download (iperf3) to one Pi during the run, at this rate (None: unpaced, a bulk transfer)
LOADS = {
    "n10": dict(n=10, bg=False, bgRate=None),
    "n40": dict(n=40, bg=False, bgRate=None),
    "bgp": dict(n=10, bg=True, bgRate="16M"),
    "bgb": dict(n=10, bg=True, bgRate=None),
}
CONDS = {
    f"ps{ps}-q{q}-{load}": dict(ps=ps, qos=q, load=load, **LOADS[load])
    for ps in (0, 1) for q in (0, 1) for load in LOADS
}


# ---- the stack's API --------------------------------------------------------------------

class Api:
    def __init__(self):
        self.setup = json.loads((DATA / f"stack{STACK}" / "setup.json").read_text())
        self.token = None

    def request(self, method, url, body=None, retried=False):
        req = urllib.request.Request(API + url, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {self.token}"} if self.token else {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                return json.loads(res.read() or b"{}")
        except urllib.error.HTTPError as e:
            if e.code == 401 and not retried:
                self.login()
                return self.request(method, url, body, True)
            raise RuntimeError(f"{method} {url}: {e.code} {e.read()[:300]!r}") from None

    def login(self):
        self.token = None
        self.token = self.request("POST", "/api/auth/login", {"email": self.setup["email"], "password": self.setup["password"]}, True)["token"]

    def submit(self, cond, seed):
        s = self.setup
        algo = s["behaviours"][BEHAVIOUR]
        body = {
            "testType": "SIMULATION", "arenaId": s["arenaId"], "robotType": "VIRTUAL",
            "robotMix": [{"categoryId": s["categoryId"], "count": cond["n"], "algorithmId": algo}],
            "placement": {"mode": "random"}, "algorithmIds": [algo], "algorithmAllocations": [{"id": algo, "count": cond["n"]}],
            "seed": seed, "measureCommunication": True, "recordTrajectory": False,
            "channel": {"path": "mqtt", "qos": cond["qos"], "tcpNoDelay": True},
            "actuation": {"ageAware": False, "localReflex": False},
            **({"loopHz": HZ} if HZ != 60 else {}),
        }
        return self.request("POST", "/api/testing/submit", body)["data"]["id"]


# ---- MQTT side: listen, clock sync, dumps -----------------------------------------------

class Bus:
    def __init__(self):
        self.lock = threading.Lock()
        self.acks = {}
        self.sync = defaultdict(list)  # device -> [(t_send, remote, t_recv)]
        self.data = defaultdict(dict)  # receiver -> {message number: text}
        self.ends = {}
        self.notes = defaultdict(list)
        self.status = {}
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"px-e7-{os.getpid()}")
        self.c.on_message = self.on_message
        self.c.on_connect = lambda c, *_: c.subscribe([("pxhw/+/listen/ack", 1), ("pxhw/+/listen/data", 1), ("pxhw/+/tsync/r", 0),
                                                       ("peraswarm/robot/+/listen/ack", 1), ("peraswarm/robot/+/listen/data", 1),
                                                       ("peraswarm/robot/+/tsync/r", 0), ("peraswarm/robot/+/log", 0),
                                                       ("peraswarm/robot/+/status", 0)])
        self.c.connect(*BROKER, keepalive=30)
        self.c.loop_start()
        self.by_prefix = {r["prefix"]: r for r in RECEIVERS}

    def on_message(self, _c, _u, msg):
        t = now_us()
        topic = msg.topic
        for suffix in ("tsync/r", "listen/ack", "listen/data", "log", "status"):
            if topic.endswith("/" + suffix):
                prefix = topic[: -len(suffix)]
                break
        else:
            return
        r = self.by_prefix.get(prefix)
        if r is None:
            return
        with self.lock:
            if suffix == "tsync/r":
                parts = msg.payload.decode().split()
                if len(parts) == 3 and parts[0] == "px":
                    self.sync[r["device"]].append((int(parts[1]), int(parts[2]), t))
            elif suffix == "listen/ack":
                self.acks[r["name"]] = json.loads(msg.payload)
            elif suffix == "listen/data":
                text = msg.payload.decode()
                if text.startswith("E,"):
                    self.ends[r["name"]] = int(text[2:])
                else:
                    number = int(text[1:text.index("\n")])
                    self.data[r["name"]][number] = text
            elif suffix == "log":
                self.notes[r["name"]].append(msg.payload.decode(errors="replace"))
            elif suffix == "status":
                self.status[r["name"]] = json.loads(msg.payload)

    def publish(self, topic, payload, qos=1):
        self.c.publish(topic, payload, qos=qos).wait_for_publish(10)

    def listen(self, plan: dict, qos: int, test_id: str, timeout=10.0):
        """plan: receiver -> robot index (receivers left out stop listening). Returns the receivers that did not ack."""
        with self.lock:
            self.acks.clear()
        for r in RECEIVERS:
            idx = plan.get(r["name"])
            topics = [] if idx is None else [f"robot/robot-{test_id}-{idx}/+/move"]
            self.publish(r["prefix"] + "listen", json.dumps({"topics": topics, "qos": qos, "max": 8000}))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                missing = [r["name"] for r in RECEIVERS if r["name"] not in self.acks]
            if not missing:
                return []
            time.sleep(0.1)
        return missing

    def clock_sync(self, rounds=SYNC_ROUNDS, min_samples=SYNC_ROUNDS // 2, tries=6):
        """Echo through the broker to one receiver per device, at random gaps; returns the samples.

        A device that answered fewer than min_samples echoes (its queue at the access point still
        draining after a loaded run) is asked again after a pause, up to tries times.
        """
        devices = {}
        for r in RECEIVERS:
            devices.setdefault(r["device"], r)
        with self.lock:
            self.sync.clear()
        rnd = random.Random()
        todo = list(devices.values())
        for attempt in range(tries):
            for _ in range(rounds):
                for r in todo:
                    self.c.publish(r["prefix"] + "tsync", f"px {now_us()}", qos=0)
                    time.sleep(rnd.uniform(0.001, 0.004))
                time.sleep(rnd.uniform(0.010, 0.040))
            time.sleep(0.6)
            with self.lock:
                todo = [r for r in todo if len(self.sync.get(r["device"], [])) < min_samples]
            if not todo:
                break
            log(f"clock sync: few answers from {[r['device'] for r in todo]}, again in 5 s")
            time.sleep(5)
        with self.lock:
            return {d: list(v) for d, v in self.sync.items()}

    def dump(self, names, timeout=30.0):
        with self.lock:
            for n in names:
                self.data.pop(n, None)
                self.ends.pop(n, None)
        for n in names:
            self.publish(BY_NAME[n]["prefix"] + "listen/dump", "1")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                if all(n in self.ends and len(self.data.get(n, {})) >= self.ends[n] for n in names):
                    break
            time.sleep(0.1)
        with self.lock:
            return {n: {"end": self.ends.get(n), "messages": [self.data[n][k] for k in sorted(self.data.get(n, {}))]} for n in names}

    def wait_note(self, name, text, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                if any(text in m for m in self.notes[name]):
                    return True
            time.sleep(0.1)
        return False


# ---- devices ----------------------------------------------------------------------------

def ssh(host, command, timeout=30, check=True):
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, command], capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"ssh {host} {command!r}: {p.returncode} {p.stderr.strip()[:300]}")
    return p.stdout


def set_power_save(bus: Bus, on: bool, current: dict):
    for host in PIS:
        if current.get(host) != on:
            ssh(host, f"sudo -n /usr/sbin/iw dev wlan0 set power_save {'on' if on else 'off'}")
            got = ssh(host, "iw dev wlan0 get power_save").strip()
            if got != f"Power save: {'on' if on else 'off'}":
                raise RuntimeError(f"{host}: {got}")
            current[host] = on
    for name, rid in ESP32.items():
        if current.get(name) != on:
            with bus.lock:
                bus.notes[name].clear()
            bus.publish(f"peraswarm/robot/{rid}/config", json.dumps({"set": {"wifiSleep": on}}))
            # The firmware notes the change (or only "settings saved" if it was already so)
            if not bus.wait_note(name, "settings saved", 5):
                raise RuntimeError(f"{name}: no answer to wifiSleep={on}")
            current[name] = on


def wifi_state():
    out = {}
    for host in PIS:
        try:
            link = ssh(host, "iw dev wlan0 link; iw dev wlan0 get power_save; cat /proc/loadavg", timeout=15)
            out[host] = link
        except Exception as e:  # noqa: BLE001
            out[host] = f"error: {e}"
    return out


class Background:
    """A TCP download (iperf3) from this host to one Pi for the run's duration, paced or not."""

    def __init__(self, run_dir: Path, rate):
        self.run_dir = run_dir
        self.rate = rate
        self.proc = None

    def start(self):
        ssh(BG_PI[0], "pkill -x iperf3; nohup iperf3 -s -1 >/dev/null 2>&1 & sleep 0.5")
        self.out = open(self.run_dir / "iperf3.json", "w")
        pace = ["-b", self.rate] if self.rate else []
        secs = "200" if HZ == 60 else "400"  # stopped when the run ends; this only has to outlast it
        self.proc = subprocess.Popen(["iperf3", "-c", BG_PI[1], "-t", secs, "-J", "-i", "1", *pace], stdout=self.out, stderr=subprocess.STDOUT)

    def stop(self):
        if self.proc:
            self.proc.send_signal(2)  # SIGINT: iperf3 writes its JSON summary
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.out.close()
            self.proc = None
        ssh(BG_PI[0], "pkill -x iperf3", check=False)


# ---- broker sessions --------------------------------------------------------------------

class Broker:
    """The stack's EMQX REST API, with the dashboard account in EMQX_DASHBOARD_USER (default
    admin) and EMQX_DASHBOARD_PASSWORD, as for tools/emqx_poll.py.

    Every run starts with empty receiver sessions. EMQX 5.8 never resends an unacknowledged
    QoS 1 message (5.0 did after 30 s), and the robots' firmware sometimes acknowledges a wrong
    packet id under heavy load: the message it should have acknowledged then holds one of the
    session's 32 in-flight slots until the connection closes. Over runs on a connection that
    stays up the slots run out and the session stops sending altogether (a robot then answers
    nothing). So before each run, every receiver session that still holds in-flight or queued
    messages is disconnected by the broker; the receivers reconnect at once and subscribe again.
    """

    PREFIXES = ("peraswarm-esp32-", "pxrecv-")

    def __init__(self):
        ip = subprocess.run(["docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", f"px{STACK}-mq"],
                            capture_output=True, text=True, check=True).stdout.strip()
        self.base = f"http://{ip}:18083/api/v5"
        self.token = None

    def call(self, method: str, path: str, body=None, auth=True):
        req = urllib.request.Request(self.base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"content-type": "application/json", **({"authorization": f"Bearer {self.token}"} if auth else {})})
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
        return json.loads(raw) if raw else None

    def login(self):
        self.token = self.call("POST", "/login", {"username": os.environ.get("EMQX_DASHBOARD_USER", "admin"),
                                                  "password": os.environ["EMQX_DASHBOARD_PASSWORD"]}, auth=False)["token"]

    def sessions(self) -> list:
        try:
            data = self.call("GET", "/clients?limit=1000")["data"]
        except urllib.error.HTTPError as e:
            if e.code != 401:
                raise
            self.login()
            data = self.call("GET", "/clients?limit=1000")["data"]
        return [c for c in data if c["clientid"].startswith(self.PREFIXES)]

    def clean(self) -> list:
        """Disconnects the receiver sessions holding in-flight or queued messages and waits until
        they are back; returns what they held."""
        stale = [{"id": c["clientid"], "inflight": c.get("inflight_cnt") or 0, "mqueue": c.get("mqueue_len") or 0}
                 for c in self.sessions() if (c.get("inflight_cnt") or 0) > 0 or (c.get("mqueue_len") or 0) > 0]
        for s in stale:
            try:
                self.call("DELETE", f"/clients/{urllib.parse.quote(s['id'], safe='')}")
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
        if stale:
            ids = {s["id"] for s in stale}
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                time.sleep(2)
                back = {c["clientid"] for c in self.sessions() if c.get("connected") and (c.get("subscriptions_cnt") or 0) > 0
                        and not (c.get("inflight_cnt") or 0) and not (c.get("mqueue_len") or 0)}
                if ids <= back:
                    break
            else:
                raise RuntimeError(f"receivers not back after a reset: {sorted(ids - back)}")
            time.sleep(2)  # let them subscribe to everything
        return stale


# ---- one run ----------------------------------------------------------------------------

def run_one(api: Api, bus: Bus, broker: Broker, ps_state: dict, cond_name: str, rep: int, seed: int):
    cond = CONDS[cond_name]
    rid = f"e7:{cond_name}:r{rep}"
    run_dir = OUT / "runs" / rid.replace(":", "_")
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    reset = broker.clean()
    if reset:
        log("sessions reset:", ", ".join(f"{s['id']} ({s['inflight']} in flight, {s['mqueue']} queued)" for s in reset))
        for name, rid_ in ESP32.items():
            if any(s["id"].startswith(f"peraswarm-esp32-{rid_}-") for s in reset):
                ps_state.pop(name, None)  # set its power saving again, and wait for its answer
    set_power_save(bus, bool(cond["ps"]), ps_state)
    with bus.lock:
        for name in ESP32:
            bus.notes[name].clear()

    bridge = ClockBridge().start()
    test_id = api.submit(cond, seed)
    plan = {name: idx for idx, name in assignment(cond["n"]).items()}
    missing = bus.listen(plan, cond["qos"], test_id)
    if missing:
        raise RuntimeError(f"no listen ack from {missing}")
    wifi_before = wifi_state()
    sync_pre = bus.clock_sync()
    bg = Background(run_dir, cond["bgRate"]) if cond["bg"] else None
    if bg:
        bg.start()
        time.sleep(3)
    started_wall = time.time()
    api.request("POST", "/api/simulation/start", {"testId": test_id})
    deadline = time.monotonic() + (240 if HZ == 60 else 420)
    test = None
    while time.monotonic() < deadline:
        time.sleep(2)
        t = api.request("GET", f"/api/testing/{test_id}")["data"]
        if t["status"] == "COMPLETED" and (t.get("report") or {}).get("metrics"):
            test = t
            break
        if t["status"] == "FAILED":
            break
    if bg:
        bg.stop()
        time.sleep(3)  # let the access point's queues drain
    if test is None:
        raise RuntimeError(f"test {test_id} did not complete")
    sync_post = bus.clock_sync()
    (run_dir / "bridge.json").write_text(json.dumps(bridge.stop()))
    dumps = bus.dump(list(plan))
    short = [n for n, d in dumps.items() if d["end"] is None or len(d["messages"]) < d["end"]]
    metrics = test["report"]["metrics"]
    comm_log = (metrics.get("comm") or {}).get("log")
    src = DATA / f"stack{STACK}" / "uploads" / "comm" / str(comm_log)
    if comm_log and src.exists():
        shutil.move(str(src), run_dir / "comm.jsonl.gz")
    (run_dir / "dumps.json").write_text(json.dumps(dumps))
    meta = {
        "id": rid, "cond": cond_name, **cond, "hz": HZ, "rep": rep, "seed": seed, "testId": test_id, "startedWall": started_wall,
        "assignment": plan, "receivers": {r["name"]: {k: v for k, v in r.items() if k != "name"} for r in RECEIVERS if r["name"] in plan},
        "sync": {"pre": sync_pre, "post": sync_post}, "wifi": wifi_before, "esp32Status": dict(bus.status),
        "esp32Notes": {name: list(bus.notes[name]) for name in ESP32},
        "incompleteDumps": short, "commLog": comm_log is not None and (run_dir / "comm.jsonl.gz").exists(),
        "sessionsReset": reset,
    }
    (run_dir / "run.json").write_text(json.dumps(meta))
    api.request("DELETE", f"/api/testing/{test_id}")
    c = (metrics.get("comm") or {}).get("commands") or {}
    return {"id": rid, "cond": cond_name, "rep": rep, "seed": seed, "testId": test_id, "dir": str(run_dir.relative_to(OUT)),
            "incompleteDumps": short, "loop": metrics.get("loop"), "deliveryLocal": c.get("deliveryRatio"), "sessionsReset": reset,
            "at": time.strftime("%FT%T")}


# ---- commands ---------------------------------------------------------------------------

def setup(_a):
    src = HERE / "tools" / "pxrecv.py"
    for host, short in PIS.items():
        subprocess.run(["scp", "-q", "-o", "BatchMode=yes", str(src), f"{host}:pxhw/pxrecv.py"], check=True)
        names = " ".join(f"{short}{chr(97 + j)}" for j in range(PER_PI))
        # The patterns ([p]ython3 /home/...) match the receivers, not the shell running this command
        ssh(host, f"pkill -f '{RECV_PATTERN}'; sleep 0.5; "
                  f"for n in {names}; do PYTHONPATH=$HOME/pxhw/lib nohup python3 $HOME/pxhw/pxrecv.py --name $n --broker {HOST_IP} "
                  "> $HOME/pxhw/recv-$n.log 2>&1 < /dev/null & done; sleep 3")
        log(host, "receivers running:", ssh(host, f"pgrep -fc '{RECV_PATTERN}'").strip())


def run(a):
    global OUT, HZ
    HZ = a.hz
    if HZ != 60:
        OUT = DATA / f"e7h{HZ}"
    OUT.mkdir(parents=True, exist_ok=True)
    results = OUT / "results.jsonl"
    done = set()
    if results.exists():
        done = {json.loads(l)["id"] for l in results.read_text().splitlines() if l.strip() and "error" not in json.loads(l)}
    jobs = []
    for rep in range(1, a.repeats + 1):
        names = sorted(CONDS) if a.only is None else [c for c in sorted(CONDS) if c in a.only.split(",")]
        random.Random(20261218 + rep).shuffle(names)
        jobs += [(c, rep) for c in names if f"e7:{c}:r{rep}" not in done]
    log(f"{len(jobs)} runs to do ({len(done)} done)")
    api = Api()
    api.login()
    bus = Bus()
    broker = Broker()
    broker.login()
    time.sleep(1)
    ps_state: dict = {}
    for i, (c, rep) in enumerate(jobs, 1):
        if (OUT / "STOP").exists():
            log("STOP")
            break
        seed = 7000 + rep
        t0 = time.monotonic()
        for attempt in (1, 2):
            try:
                r = run_one(api, bus, broker, ps_state, c, rep, seed)
                with results.open("a") as f:
                    f.write(json.dumps(r) + "\n")
                log(f"[{i}/{len(jobs)}] {r['id']} ok {time.monotonic() - t0:.0f}s skip={(r['loop'] or {}).get('skipped')} incomplete={r['incompleteDumps']} reset={len(r['sessionsReset'])}")
                break
            except Exception as e:  # noqa: BLE001
                log(f"[{i}/{len(jobs)}] e7:{c}:r{rep} FAILED (attempt {attempt}): {e}")
                ps_state.clear()
                if attempt == 2:
                    with results.open("a") as f:
                        f.write(json.dumps({"id": f"e7:{c}:r{rep}", "error": str(e), "at": time.strftime("%FT%T")}) + "\n")
                time.sleep(5)
    set_power_save(bus, False, {})  # leave the devices as they were: power save on for the Pis is the OS default
    for host in PIS:
        ssh(host, "sudo -n /usr/sbin/iw dev wlan0 set power_save on", check=False)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup")
    r = sub.add_parser("run")
    r.add_argument("--repeats", type=int, default=5)
    r.add_argument("--only", help="comma-separated condition names")
    r.add_argument("--hz", type=int, choices=[60, 20], default=60, help="the backend's loop rate (20: results in <data>/e7h20)")
    a = ap.parse_args()
    {"setup": setup, "run": run}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
