"""EdgeRT Workbench server (stdlib only, 127.0.0.1).

It starts the real runtime services on this machine (host transport), plays the SENSOR itself over the same
wire protocol, and streams everything to the browser over Server-Sent Events:

  * interactive mode: a closed-loop world. The obstacle distance changes with the speed the actuator really
    applied, so the runtime's braking decisions play out as they would on a robot.
  * scenario mode: the same stream, fed from a scenario file (open loop).
  * live fault injection: sensor faults (stale / dropout / invalid / low confidence), and kill / freeze / restart
    of any service.

Logic only: real-time numbers come from QNX (see the Evidence panel).
"""

from __future__ import annotations

import json
import os
import queue
import random
import re
import signal
import socket
import struct
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from urllib.parse import parse_qs, urlparse

from . import evidence as ev
from . import scenario as sc

ROOT = sc.repo_root()
BIN = ROOT / "qnx" / "build" / "host"
UI = Path(__file__).with_name("workbench_ui.html")
EVIDENCE = ROOT / "docs" / "results" / "evidence.json"

SERVICES = ("telemetryd", "actuatord", "safetyd", "riskd", "motiond")   # start order
ARGS = {"safetyd": ["--grace-ms", "4000"], "riskd": ["--persist"]}
MOTION_SOCK = "/tmp/edgert_edgert_motiond.sock"
CYCLE_S = 0.02
SNAPSHOT_EVENTS = ("control_cycle", "risk_detail", "actuator_applied", "state_change")
FAULTS = ("stale", "dropout", "invalid", "lowconf")
SENSOR = struct.Struct("<HHIQIIiIHBBI")        # SensorMsg: header, sequence, SensorFrame (40 bytes)
assert SENSOR.size == 40


def mono_ms() -> float:
    return time.monotonic() * 1000.0           # CLOCK_MONOTONIC: same clock the services stamp telemetry with


def build() -> None:
    """Build the host runtime (no-op when up to date). Raises RuntimeError with the compiler output on failure."""
    r = subprocess.run(["make", "-s", "-C", str(ROOT / "qnx" / "runtime"), "HOST=1"], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("runtime build failed: " + (r.stderr or r.stdout)[-400:])


class Hub:
    """Fan-out of events to every connected browser. Slow clients are dropped, never waited for."""

    def __init__(self):
        self.lock = threading.Lock()
        self.clients: list[queue.Queue] = []
        self.listeners = []
        self.last: dict[str, dict] = {}      # latest event of each kind the UI needs on first paint

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=20000)
        with self.lock:
            self.clients.append(q)
        return q

    def unsubscribe(self, q) -> None:
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)

    def publish(self, ev: dict) -> None:
        if ev.get("k") == "tele" and ev.get("ev") in SNAPSHOT_EVENTS:
            self.last[ev["ev"]] = ev
        for fn in self.listeners:
            fn(ev)
        with self.lock:
            for q in self.clients:
                try:
                    q.put_nowait(ev)
                except queue.Full:
                    pass


HUB = Hub()


class Stack:
    """The five runtime services as child processes."""

    def __init__(self, hub: Hub):
        self.hub = hub
        self.lock = threading.RLock()
        self.procs: dict[str, subprocess.Popen] = {}
        self.frozen: set[str] = set()
        self.injected: dict[str, float] = {}
        self.logdir = Path(tempfile.mkdtemp(prefix="edgert_wb_"))
        self.stopping = False
        threading.Thread(target=self._monitor, daemon=True).start()

    def status(self) -> dict:
        with self.lock:
            out = {}
            for n in SERVICES:
                p = self.procs.get(n)
                out[n] = "frozen" if n in self.frozen and p and p.poll() is None else \
                    "up" if p and p.poll() is None else "down"
            return out

    def _publish_svc(self, name: str) -> None:
        state = self.status()[name]
        t = mono_ms()
        if state != "up":                          # stamp a failure when it was injected, not when the monitor polled it
            t = self.injected.pop(name, t)
        self.hub.publish({"k": "svc", "name": name, "state": state, "t_ms": t})

    def start_one(self, name: str) -> None:
        with self.lock:
            p = self.procs.get(name)
            if p and p.poll() is None:
                return
            self.frozen.discard(name)
            out = subprocess.PIPE if name == "telemetryd" else open(self.logdir / f"{name}.log", "ab")
            p = subprocess.Popen([str(BIN / name), *ARGS.get(name, [])], stdout=out, stderr=subprocess.STDOUT)
            self.procs[name] = p
            if name == "telemetryd":
                threading.Thread(target=self._read_telemetry, args=(p,), daemon=True).start()
        self._publish_svc(name)

    def _read_telemetry(self, p: subprocess.Popen) -> None:
        for raw in p.stdout:
            try:
                e = json.loads(raw)
            except ValueError:
                continue
            e["k"] = "tele"
            self.hub.publish(e)

    def start(self) -> None:
        build()
        self.stopping = False
        for n in SERVICES:
            self.start_one(n)
            if n == "telemetryd":
                time.sleep(0.2)

    def stop(self) -> None:
        self.stopping = True
        with self.lock:
            for p in self.procs.values():
                if p.poll() is None:
                    p.send_signal(signal.SIGCONT)
                    p.terminate()
        for n, p in list(self.procs.items()):
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
        for n in SERVICES:
            self._publish_svc(n)

    def kill(self, name: str) -> None:
        with self.lock:
            p = self.procs.get(name)
            if p and p.poll() is None:
                self.injected[name] = mono_ms()
                p.send_signal(signal.SIGCONT)
                p.kill()

    def freeze(self, name: str) -> None:
        """motiond: wedge (keeps pulsing a frozen counter). Others: SIGSTOP (no activity at all)."""
        with self.lock:
            p = self.procs.get(name)
            if not p or p.poll() is not None:
                return
            self.injected[name] = mono_ms()
            p.send_signal(signal.SIGUSR1 if name == "motiond" else signal.SIGSTOP)
            self.frozen.add(name)
        self._publish_svc(name)

    def _monitor(self) -> None:
        last = {}
        while True:
            time.sleep(0.1)
            if self.stopping:
                continue
            st = self.status()
            for n, s in st.items():
                if last.get(n) != s and (n in last or s != "down"):
                    self._publish_svc(n)
                last[n] = s


class World:
    """50 Hz sensor source. mode: 'sim' (closed loop), 'scenario' (open loop playback) or 'idle'."""

    def __init__(self, hub: Hub):
        self.hub = hub
        self.lock = threading.Lock()
        self.mode = "sim"
        self.dist = 8000.0           # true obstacle distance, mm
        self.obs_speed = 0.0         # obstacle approach speed, mm/s (positive = toward the robot)
        self.ego = 0.0               # applied speed reported by actuatord, mm/s
        self.faults = {k: False for k in FAULTS}
        self.stale_age = 500
        self.noise = 0.0
        self.collision = False
        self.link = False
        self.scn: list[dict] | None = None
        self.scn_t0 = 0.0
        self.scn_name = ""
        self.seq = 0
        self.sock: socket.socket | None = None
        self.running = True
        hub.listeners.append(self._on_event)
        threading.Thread(target=self._loop, daemon=True).start()

    def _on_event(self, e: dict) -> None:
        if e.get("k") == "tele" and e.get("ev") == "actuator_applied":
            self.ego = float(e["v0"])
        elif e.get("k") == "svc" and e.get("name") == "actuatord" and e.get("state") != "up":
            self.ego = 0.0

    def state(self) -> dict:
        return {"k": "sim", "t_ms": mono_ms(), "mode": self.mode, "dist": round(self.dist), "obs": round(self.obs_speed),
                "ego": round(self.ego), "faults": dict(self.faults), "stale_age": self.stale_age, "noise": self.noise,
                "collision": self.collision, "link": self.link, "scn": self.scn_name}

    # -- commands -------------------------------------------------------------------------------------------
    def set_obstacle(self, dist=None, speed=None) -> None:
        with self.lock:
            if self.mode != "sim":
                self.mode = "sim"
                self.scn = None
            if dist is not None:
                self.dist, self.collision = float(dist), False
            if speed is not None:
                self.obs_speed = float(speed)

    def set_fault(self, kind: str, on: bool) -> None:
        self.faults[kind] = bool(on)

    def start_scenario(self, name: str) -> None:
        frames = sc.expand(sc.load(ROOT / "scenarios" / f"{name}.yaml"))
        with self.lock:
            self.scn, self.scn_name, self.scn_t0, self.mode, self.collision = frames, name, time.monotonic() + 0.2, "scenario", False

    def stop_scenario(self) -> None:
        with self.lock:
            self.mode, self.scn, self.scn_name = "sim", None, ""

    # -- 50 Hz loop -----------------------------------------------------------------------------------------
    def _connect(self) -> None:
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            s.settimeout(0.05)
            s.connect(MOTION_SOCK)
            self.sock, self.link = s, True
        except OSError:
            self.sock, self.link = None, False

    def _send(self, dist, closing, ego, age, conf, flags) -> None:
        if self.sock is None:
            self._connect()
            if self.sock is None:
                return
        self.seq += 1
        msg = SENSOR.pack(0x0201, 1, self.seq, time.monotonic_ns(), self.seq, max(0, min(200000, int(dist))),
                          int(closing), max(0, int(ego)), max(0, min(65535, int(age))), conf, flags, 0)
        try:
            self.sock.send(msg)
            self.sock.recv(16)                     # Ack: motiond replies once per frame
            self.link = True
        except OSError:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock, self.link = None, False

    def _loop(self) -> None:
        nxt = time.monotonic()
        tick = 0
        idx = 0
        while self.running:
            nxt += CYCLE_S
            delay = nxt - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -0.5:
                nxt = time.monotonic()
            tick += 1
            with self.lock:
                mode = self.mode
                if mode == "scenario" and self.scn is not None:
                    now = time.monotonic() - self.scn_t0
                    if now < 0:
                        continue
                    while idx < len(self.scn) and self.scn[idx]["t_ms"] / 1000 <= now:
                        f = self.scn[idx]
                        i = f["in"]
                        idx += 1
                        self.dist, self.ego = i["obstacle_distance_mm"], i["ego_speed_mm_s"]
                        self.obs_speed = i["closing_speed_mm_s"] - i["ego_speed_mm_s"]
                        self._send(i["obstacle_distance_mm"], i["closing_speed_mm_s"], i["ego_speed_mm_s"],
                                   i["sensor_age_ms"], i["confidence_u8"], f["flags"])
                    if idx >= len(self.scn):
                        self.mode, self.scn, idx = "sim", None, 0
                elif mode == "sim":
                    idx = 0
                    closing = self.ego + self.obs_speed
                    self.dist = max(0.0, self.dist - closing * CYCLE_S)
                    if self.dist <= 0.0 and closing > 0:
                        self.collision = True
                    f = self.faults
                    if not f["dropout"]:
                        d = self.dist + (random.gauss(0, self.noise) if self.noise else 0)
                        self._send(d, closing, self.ego, self.stale_age if f["stale"] else 0, 40 if f["lowconf"] else 255,
                                   1 if f["invalid"] else 0)
                    elif self.sock is None:
                        self._connect()
            if tick % 2 == 0:
                self.hub.publish(self.state())


class Workbench:
    def __init__(self):
        self.stack = Stack(HUB)
        self.world = World(HUB)

    def snapshot(self) -> list[dict]:
        return [{"k": "hello", "now_ms": mono_ms(), "stack": self.stack.status(), "last": list(HUB.last.values())},
                self.world.state()]


WB: Workbench | None = None


_RISKCFG: dict | None = None


def risk_config() -> dict | None:
    """The risk engine's default_risk_config(), read from the real code via the riskcfg helper (cached)."""
    global _RISKCFG
    if _RISKCFG is None and (BIN / "riskcfg").exists():
        r = subprocess.run([str(BIN / "riskcfg")], capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            _RISKCFG = json.loads(r.stdout)
    return _RISKCFG


def scenarios() -> list[dict]:
    out = []
    for p in sorted((ROOT / "scenarios").glob("*.yaml")):
        s = sc.load(p)
        out.append({"name": p.stem, "description": s.get("description", ""), "duration_ms": s.get("duration_ms", 0)})
    return out


def run_cmd(body: dict) -> tuple[int, dict]:
    wb = WB
    c = body.get("c")
    num = lambda k, lo, hi: (body.get(k) if isinstance(body.get(k), (int, float)) and not isinstance(body.get(k), bool)
                             and lo <= body.get(k) <= hi else None)
    if c == "stack":
        a = body.get("action")
        if a == "start":
            try:
                wb.stack.start()
            except RuntimeError as e:
                return 500, {"error": str(e)}
        elif a == "stop":
            wb.stack.stop()
        elif a == "restart":
            wb.stack.stop()
            time.sleep(0.3)
            wb.stack.start()
        else:
            return 400, {"error": "bad action"}
    elif c == "svc":
        n, a = body.get("name"), body.get("action")
        if n not in SERVICES or a not in ("kill", "freeze", "restart"):
            return 400, {"error": "bad service command"}
        if a == "kill":
            wb.stack.kill(n)
        elif a == "freeze":
            wb.stack.freeze(n)
        else:
            wb.stack.kill(n)
            time.sleep(0.15)
            wb.stack.start_one(n)
    elif c == "obstacle":
        d, s = num("dist", 0, 200000), num("speed", -3000, 3000)
        if d is None and s is None:
            return 400, {"error": "bad obstacle"}
        wb.world.set_obstacle(d, s)
    elif c == "fault":
        k = body.get("kind")
        if k in FAULTS and isinstance(body.get("on"), bool):
            wb.world.set_fault(k, body["on"])
        elif k == "stale_age" and num("value", 0, 5000) is not None:
            wb.world.stale_age = int(body["value"])
        elif k == "noise" and num("value", 0, 500) is not None:
            wb.world.noise = float(body["value"])
        else:
            return 400, {"error": "bad fault"}
    elif c == "reset":
        if not (BIN / "opctl").exists():
            return 409, {"error": "runtime not built"}
        r = subprocess.run([str(BIN / "opctl"), "reset"], capture_output=True, text=True, timeout=10)
        return 200, {"rc": r.returncode, "text": (r.stdout + r.stderr).strip()}
    elif c == "scenario":
        n, a = body.get("name"), body.get("action")
        if a == "stop":
            wb.world.stop_scenario()
        elif a == "start" and isinstance(n, str) and re.fullmatch(r"[a-z0-9_]+", n) and n in {s["name"] for s in scenarios()}:
            wb.world.start_scenario(n)
        else:
            return 400, {"error": "unknown scenario"}
    else:
        return 400, {"error": "unknown command"}
    return 200, {"ok": True}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj).encode())

    def do_GET(self):
        url = urlparse(self.path)
        path, qs = url.path, parse_qs(url.query)
        if path in ("/", "/index.html"):
            self._send(200, UI.read_bytes(), "text/html; charset=utf-8")
        elif path == "/favicon.ico":
            self._send(204, b"")
        elif path == "/api/scenarios":
            self._json(200, scenarios())
        elif path == "/api/riskconfig":
            cfg = risk_config()
            self._json(200 if cfg else 404, cfg or {"error": "riskcfg not built"})
        elif path == "/api/evidence":
            doc = ev.evidence_doc(ROOT, EVIDENCE)
            self._json(404 if "error" in doc else 200, doc)
        elif path == "/api/source":
            r = ev.read_source(ROOT, (qs.get("path") or [""])[0])
            self._json(404 if "error" in r else 200, r)
        elif path == "/api/recordings":
            self._json(200, ev.list_recordings(ROOT))
        elif path == "/api/recording":
            b = ev.read_recording(ROOT, (qs.get("name") or [""])[0])
            self._send(404 if b is None else 200, b if b is not None else b'{"error":"not found"}', "application/x-ndjson" if b is not None else "application/json")
        elif path == "/api/timeline":
            r = ev.timeline(ROOT, (qs.get("name") or [""])[0])
            self._json(404 if "error" in r else 200, r)
        elif path == "/api/stream":
            self._stream()
        else:
            self._json(404, {"error": "not found"})

    def _stream(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        q = HUB.subscribe()
        try:
            self.wfile.write(("data: " + json.dumps(WB.snapshot()) + "\n\n").encode())
            self.wfile.flush()
            idle = 0
            while True:
                batch = []
                try:
                    batch.append(q.get(timeout=0.5))
                    time.sleep(0.03)                      # coalesce ~30 ms of events into one message
                    while len(batch) < 2000:
                        batch.append(q.get_nowait())
                except queue.Empty:
                    pass
                if batch:
                    idle = 0
                    self.wfile.write(("data: " + json.dumps(batch, separators=(",", ":")) + "\n\n").encode())
                else:
                    idle += 1
                    if idle % 20 == 0:
                        self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            HUB.unsubscribe(q)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}") if n < 4096 else {}
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._json(400, {"error": "bad json"})
        if self.path != "/api/cmd":
            return self._json(404, {"error": "not found"})
        code, obj = run_cmd(body)
        self._json(code, obj)


class Server(ThreadingHTTPServer):
    daemon_threads = True


def serve(port: int = 8765) -> Server:
    global WB
    WB = Workbench()
    return Server(("127.0.0.1", port), Handler)


def main(port: int = 8765) -> None:
    print("Building host runtime ...")
    build()
    srv = serve(port)
    WB.stack.start()
    print(f"EdgeRT Workbench: http://127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        WB.stack.stop()
        WB.world.running = False
        srv.server_close()


if __name__ == "__main__":
    main()
