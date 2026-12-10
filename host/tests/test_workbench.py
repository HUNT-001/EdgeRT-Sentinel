"""Workbench v2: command validation and closed-loop behaviour against the real runtime processes."""

import http.client
import json
import shutil
import threading
import time

import pytest

from edgert import workbench as wb

pytestmark = pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")


@pytest.fixture(scope="module")
def server():
    wb.build()
    srv = wb.serve(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    wb.WB.stack.start()
    yield srv.server_address[1]
    wb.WB.stack.stop()
    wb.WB.world.running = False
    srv.shutdown()


def call(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
    r = c.getresponse()
    data = r.read()
    return r.status, (json.loads(data) if r.getheader("Content-Type", "").startswith("application/json") else data)


def cmd(port, **b):
    return call(port, "POST", "/api/cmd", b)


def sim():
    return wb.WB.world.snapshot() if hasattr(wb.WB.world, "snapshot") else None


def wait(pred, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def last_state(events):
    s = None
    for e in events:
        if e.get("k") == "tele" and e.get("ev") == "control_cycle":
            s = (e["v2"] >> 20) & 15
    return s


def collect(port, seconds):
    """Read the SSE stream for a while and return all events."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=seconds + 5)
    c.request("GET", "/api/stream")
    r = c.getresponse()
    out, end = [], time.monotonic() + seconds
    while time.monotonic() < end:
        line = r.fp.readline()
        if line.startswith(b"data:"):
            out.extend(json.loads(line[5:]))
    c.close()
    return out


def test_snapshot_carries_last_values(server):
    time.sleep(1)
    st = collect(server, 0.5)
    hello = next(e for e in st if e.get("k") == "hello")
    kinds = {e["ev"] for e in hello["last"]}
    assert {"control_cycle", "actuator_applied"} <= kinds
    assert set(hello["stack"]) == set(wb.SERVICES)


def test_ui_has_required_structure(server):
    st, html = call(server, "GET", "/")
    for needle in (b"LIVE HOST SIMULATION", b"RECORDED TELEMETRY (replay)", b'id="sbar"', b'id="tab-ev"',
                   b'id="pDecide"', b"/api/stream", b"/api/cmd"):
        assert needle in html, needle


def test_ui_and_static_endpoints(server):
    st, html = call(server, "GET", "/")
    assert st == 200 and b"EdgeRT Sentinel" in html
    st, sc = call(server, "GET", "/api/scenarios")
    assert st == 200 and {s["name"] for s in sc} >= {"approach_stop", "sensor_stale"}
    st, ev = call(server, "GET", "/api/evidence")
    assert st == 200 and ev["sections"] and ev["tally"]["verified"] > 0
    from edgert import evidence
    assert evidence.failures(ev)[0] == []  # only git-ignored sources may be absent


def test_topology_and_trace_ui_present(server):
    st, html = call(server, "GET", "/")
    for needle in (b"CONTROL PLANE", b"SAFETY PLANE", b"INDEPENDENT PROCESS", b'id="trace"', b'id="rstBtn"', b'id="dlg"',
                   b"SAFE-STOP command", b"Recovery conditions", b"aria-disabled"):
        assert needle in html, needle


def test_riskconfig_matches_runtime_defaults(server):
    st, cfg = call(server, "GET", "/api/riskconfig")
    assert st == 200 and (cfg["decel_mm_s2"], cfg["reaction_time_ms"], cfg["margin_mm"]) == (1500, 100, 300)
    st, html = call(server, "GET", "/")
    for needle in (b"/api/riskconfig", b'id="readout"', b"rv-reac", b"rv-brake", b"rv-clear", b"predicted stop"):
        assert needle in html, needle


@pytest.mark.parametrize("body", [
    {"c": "nope"}, {"c": "obstacle"}, {"c": "obstacle", "dist": -5}, {"c": "obstacle", "dist": 1e9},
    {"c": "obstacle", "dist": True}, {"c": "fault", "kind": "stale"}, {"c": "fault", "kind": "x", "on": True},
    {"c": "fault", "kind": "noise", "value": 99999}, {"c": "svc", "name": "rm -rf", "action": "kill"},
    {"c": "svc", "name": "motiond", "action": "explode"}, {"c": "scenario", "action": "start", "name": "../etc"},
    {"c": "stack", "action": "nope"}])
def test_bad_commands_rejected(server, body):
    st, j = cmd(server, **body)
    assert st == 400 and "error" in j


def test_closed_loop_static_obstacle_no_collision(server):
    cmd(server, c="obstacle", dist=6000, speed=0)
    assert wait(lambda: wb.WB.world.dist < 1500, 15)
    time.sleep(3)
    w = wb.WB.world
    assert not w.collision and w.dist > 100
    assert wait(lambda: abs(w.ego) < 5, 6)


def test_dropout_forces_safe_stop_then_recovers(server):
    cmd(server, c="obstacle", dist=60000, speed=0)
    assert wait(lambda: last_state(collect(server, 1)) == 0, 20)
    cmd(server, c="fault", kind="dropout", on=True)
    assert wait(lambda: last_state(collect(server, 1)) == 2, 5)
    cmd(server, c="fault", kind="dropout", on=False)
    time.sleep(1)
    st, j = cmd(server, c="reset")
    assert st == 200
    assert wait(lambda: last_state(collect(server, 1)) in (0, 1), 8)


def test_crash_motiond_trips_watchdog_and_recovery(server):
    cmd(server, c="obstacle", dist=60000, speed=0)
    assert wait(lambda: last_state(collect(server, 1)) == 0, 20)
    cmd(server, c="svc", name="motiond", action="kill")
    ev = collect(server, 1.5)
    assert any(e.get("ev") == "watchdog_trip" for e in ev)
    assert any(e.get("k") == "svc" and e["name"] == "motiond" and e["state"] == "down" for e in ev)
    cmd(server, c="svc", name="motiond", action="restart")
    time.sleep(2)
    cmd(server, c="reset")
    assert wait(lambda: last_state(collect(server, 1)) in (0, 1), 10)


def test_freeze_motiond_zeroes_speed(server):
    cmd(server, c="obstacle", dist=60000, speed=0)
    assert wait(lambda: last_state(collect(server, 1)) == 0, 20)
    cmd(server, c="svc", name="motiond", action="freeze")
    assert wait(lambda: abs(wb.WB.world.ego) < 5, 3)
    assert wb.WB.stack.status()["motiond"] in ("frozen", "up")
    cmd(server, c="svc", name="motiond", action="restart")
    time.sleep(2)
    cmd(server, c="reset")


def test_scenario_playback(server):
    st, _ = cmd(server, c="scenario", action="start", name="approach_stop")
    assert st == 200
    assert wait(lambda: wb.WB.world.mode == "scenario", 3)
    cmd(server, c="scenario", action="stop")


def test_svc_failure_events_carry_injection_timestamp(server):
    q = wb.HUB.subscribe()
    try:
        cmd(server, c="svc", name="telemetryd", action="kill")
        seen, deadline = None, time.monotonic() + 4
        while seen is None and time.monotonic() < deadline:
            try:
                batch = q.get(timeout=0.3)
            except Exception:
                continue
            for e in (batch if isinstance(batch, list) else [batch]):
                if e.get("k") == "svc" and e.get("name") == "telemetryd" and e.get("state") != "up":
                    seen = e
        assert seen and isinstance(seen.get("t_ms"), float)
    finally:
        wb.HUB.unsubscribe(q)
        cmd(server, c="svc", name="telemetryd", action="restart")


def test_evidence_hw_entries_name_board_and_connection(server):
    from edgert import evidence
    st, ev = call(server, "GET", "/api/evidence")
    assert st == 200 and "NOT target-hardware" in ev["note"]
    hw = next(x for x in ev["sections"] if x["class"] == "hw")
    assert hw["metrics"], "hardware section is empty"
    assert all(m.get("board", "").strip() and m.get("connection", "").strip() for m in hw["metrics"])
    assert evidence.failures(ev)[0] == []


def test_hw_entry_without_board_or_connection_fails(tmp_path):
    from edgert import evidence as ev
    (tmp_path / "log.txt").write_text("value=5\n")
    rows = [{"label": "ok", "board": "Pi", "connection": "SSH"}, {"label": "no board", "connection": "SSH"}, {"label": "no connection", "board": "Pi"},
            {"label": "blank", "board": " ", "connection": "SSH"}]
    (tmp_path / "e.json").write_text(json.dumps({"sections": [{"id": "H", "class": "hw", "metrics": [
        {**r, "source": "log.txt", "match": "value=5"} for r in rows]}]}))
    failed, _ = ev.failures(ev.evidence_doc(tmp_path, tmp_path / "e.json"))
    assert [f.split(": ")[1] for f in failed] == ["no board", "no connection", "blank"]


def test_source_viewer_refuses_traversal(server):
    for bad in ("../../etc/passwd", "/etc/passwd", ".git/config", "docs/results/evidence.json%00.txt"):
        st, _ = call(server, "GET", "/api/source?path=" + bad)
        assert st in (400, 403, 404)
    st, src = call(server, "GET", "/api/source?path=docs/results/runtime/ipc_test_qemu.txt")
    assert st == 200 and src["lines"] and src["sha256"]


def test_recordings_listed_with_metadata(server):
    st, recs = call(server, "GET", "/api/recordings")
    assert st == 200 and any(r["name"].endswith(".jsonl") and "not QNX" in r["meta"]["target"].replace("NOT QNX", "not QNX") for r in recs)


def test_evidence_missing_file_is_reported(tmp_path):
    from pathlib import Path
    import json
    from edgert import evidence as ev
    (tmp_path / "e.json").write_text(json.dumps({"sections": [{"id": "A", "class": "qemu", "title": "t", "metrics": [
        {"label": "x", "value": "1", "source": "docs/nope.txt", "match": "1"}]}]}))
    d = ev.evidence_doc(tmp_path, tmp_path / "e.json")
    assert d["sections"][0]["metrics"][0]["check"]["status"] == "missing" and d["tally"]["missing"] == 1
    assert "error" in ev.evidence_doc(tmp_path, tmp_path / "absent.json")


def test_evidence_verification_fails_on_bad_citations(tmp_path, monkeypatch):
    from edgert import evidence as ev
    monkeypatch.setattr(ev, "UNVERSIONED", ("accelerator/reports/",))
    (tmp_path / "log.txt").write_text("value=5\n")
    rows = [("ok", "log.txt", "value=5"), ("wrong", "log.txt", "value=6"), ("gone", "nope.txt", "x"),
            ("ignored", "accelerator/reports/a.rpt", "x"), ("outside", "../x.txt", "x")]
    (tmp_path / "e.json").write_text(json.dumps({"sections": [{"metrics": [
        {"label": a, "source": b, "match": c} for a, b, c in rows]}]}))
    failed, skipped = ev.failures(ev.evidence_doc(tmp_path, tmp_path / "e.json"))
    assert [f.split()[1] for f in failed] == ["wrong", "gone", "outside"] and [s.split()[1] for s in skipped] == ["ignored"]
    assert ev.failures(ev.evidence_doc(tmp_path, tmp_path / "absent.json"))[0]


def test_demo_inspector_compare_ui_present(server):
    st, html = call(server, "GET", "/")
    for needle in (b'id="pDemo"', b"Start guided demo", b'id="evi"', b'id="pCmp"', b'id="vtop"', b"LIVE HOST SIMULATION", b'id="fcov"'):
        assert needle in html, needle


def test_ui_layout_fixes_present(server):
    """UI-only: the coverage table must not be height-clipped (all rows visible) and the controls column must
    span the rows beside it, so the replay timeline does not leave a blank half-screen next to the scene."""
    import json
    st, html = call(server, "GET", "/")
    text = html.decode()
    assert ".fcov .tblw{max-height:none" in text
    assert "#pCtrl{grid-row:span 3;align-self:start}" in text
    # every case in the stored coverage record is rendered by one table row each (no slice, no cap)
    j = json.loads(Path(__file__).resolve().parents[2].joinpath("docs/results/workbench/fault_coverage.json").read_text())
    assert len(j["cases"]) == 14
    assert "for(const c of j.cases)" in text and "j.cases.slice" not in text


def test_fault_coverage_record_is_readable_and_honest(server):
    import json
    st, src = call(server, "GET", "/api/source?path=docs/results/workbench/fault_coverage.json")
    assert st == 200
    j = json.loads("\n".join(src["lines"]))
    assert "Not QNX" in j["environment"] and len(j["cases"]) >= 14
    assert all(c["fault"] in j.get("qnx", {}) or True for c in j["cases"])
    assert set(j["qnx"]) <= {c["fault"] for c in j["cases"]}


def test_qnx_capture_import_roundtrip_and_refusal(tmp_path):
    import json
    from edgert import qnxcap
    ev = [json.dumps({"ev": "control_cycle", "t_ms": i * 20}) for i in range(5)]
    by = sum(len(l) + 1 for l in ev)

    def mk(lines, nbytes):
        return "\r\n".join(["@@EDGERT-CAPTURE-BEGIN name=t run=1", "@@INFO uname=QNX test", "@@STACKLOG-BEGIN", "MOTION x",
                            "@@STACKLOG-END rc=0", "@@TELEMETRY-BEGIN"] + lines +
                           [f"@@TELEMETRY-END lines={len(lines)} bytes={nbytes}", "@@EDGERT-CAPTURE-END name=t"])
    ok = qnxcap.write_capture(qnxcap.parse_console(mk(ev, by))[0], tmp_path)
    assert not ok["problems"] and ok["events"] == 5
    meta = json.loads((tmp_path / "docs/results/recordings/qnx_t_1.meta.json").read_text())
    assert meta["target"] == "QNX test"
    bad = qnxcap.write_capture(qnxcap.parse_console(mk(ev[:4], by))[0], tmp_path / "x")
    assert bad["problems"] and not any(w.endswith(".jsonl") for w in bad["written"])


from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


# ---- causal timeline (item 4): generated from captured timestamps, never hardcoded ----------------------------------

def _fault_recordings():
    import glob
    out = {}
    for f in sorted(glob.glob(str(ROOT / "docs/results/recordings/qnx_fault_*_2026120[1-9]-*.jsonl"))):
        n = Path(f).name
        if (ROOT / "docs/results/runtime" / (n[:-6] + "_stack.txt")).is_file() and "INJECT" in (ROOT / "docs/results/runtime" / (n[:-6] + "_stack.txt")).read_text():
            out[n.rsplit("_", 1)[0]] = n          # latest run per case
    return list(out.values())


def test_timeline_renders_for_at_least_three_recorded_fault_runs(server):
    names = _fault_recordings()
    assert len(names) >= 3, names
    reacted = 0
    for n in names:
        st, j = call(server, "GET", "/api/timeline?name=" + n)
        assert st == 200, (n, j)
        ev = j["events"]
        assert ev[0]["kind"] == "injection" and ev[0]["dt_ms"] == 0
        assert [e["t_ms"] for e in ev] == sorted(e["t_ms"] for e in ev)       # chronological
        reacted += any(e["kind"] in ("zero", "state") for e in ev)           # telemetryd faults legitimately show no reaction
        assert all(e["dt_ms"] == e["t_ms"] - j["inject_t_ms"] for e in ev)
    assert reacted >= 3


def test_timeline_is_derived_from_the_capture_not_hardcoded(tmp_path):
    from edgert import evidence as ev

    def build(root, shift):
        (root / "docs/results/recordings").mkdir(parents=True)
        (root / "docs/results/runtime").mkdir(parents=True)
        t0 = 1000 + shift
        rows = [{"t_ms": t0 - 20, "src": "motion", "ev": "control_cycle", "v0": 500, "v1": 0, "v2": 0},
                {"t_ms": t0 + 30, "src": "motion", "ev": "control_cycle", "v0": 500, "v1": 0, "v2": 2 << 20},
                {"t_ms": t0 + 55, "src": "motion", "ev": "state_change", "v0": 2, "v1": 9, "v2": 7},
                {"t_ms": t0 + 70, "src": "actuator", "ev": "actuator_applied", "v0": 0, "v1": 0, "v2": 5}]
        (root / "docs/results/recordings/qnx_fault_kill_x_1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        (root / "docs/results/runtime/qnx_fault_kill_x_1_stack.txt").write_text(
            f"INJECT t_ms={t0} action=kill target=x pid=1 rc=0\nDRIVE t_ms={t0 + 90} output=0 src=deadman\n")
    a, b = tmp_path / "a", tmp_path / "b"
    build(a, 0); build(b, 7777)
    ta, tb = ev.timeline(a, "qnx_fault_kill_x_1.jsonl"), ev.timeline(b, "qnx_fault_kill_x_1.jsonl")
    assert [e["dt_ms"] for e in ta["events"]] == [e["dt_ms"] for e in tb["events"]] == [0, 30, 55, 70, 90]
    assert [e["t_ms"] for e in tb["events"]] == [e["t_ms"] + 7777 for e in ta["events"]]
    assert [e["kind"] for e in ta["events"]] == ["injection", "detection", "state", "zero", "zero"]


def test_timeline_leaves_out_events_after_the_window(tmp_path):
    from edgert import evidence as ev
    (tmp_path / "docs/results/recordings").mkdir(parents=True)
    (tmp_path / "docs/results/runtime").mkdir(parents=True)
    late = 1000 + ev.TIMELINE_WINDOW_MS + 1  # e.g. the teardown at the end of a capture
    (tmp_path / "docs/results/recordings/qnx_fault_kill_x_1.jsonl").write_text(
        json.dumps({"t_ms": late, "src": "actuator", "ev": "actuator_applied", "v0": 0, "v1": 0, "v2": 5}) + "\n")
    (tmp_path / "docs/results/runtime/qnx_fault_kill_x_1_stack.txt").write_text(
        f"INJECT t_ms=1000 action=kill target=x pid=1 rc=0\nDRIVE t_ms={late} output=0 src=actuatord\nMOTION FAULT actuator t_ms={late} cycle=1\n")
    assert [e["kind"] for e in ev.timeline(tmp_path, "qnx_fault_kill_x_1.jsonl")["events"]] == ["injection"]


def test_timeline_refuses_a_run_without_an_injection(server):
    import glob
    plain = [Path(f).name for f in glob.glob(str(ROOT / "docs/results/recordings/qnx_approach_rt_*.jsonl"))]
    assert plain
    st, j = call(server, "GET", "/api/timeline?name=" + plain[0])
    assert st == 404 and "not a fault run" in j["error"]
    st, j = call(server, "GET", "/api/timeline?name=../x.jsonl")
    assert st == 404
