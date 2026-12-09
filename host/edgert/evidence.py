"""Evidence verification and source viewing for the workbench.

evidence.json lists metrics with a source file and the exact text that carries the value. This module checks every
metric against the file on disk at request time, so the UI can say whether a number is verified, whether its source
file is missing, or whether the file exists but does not contain the claimed text. Nothing is ever filled in here.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

TEXT_EXT = {".txt", ".md", ".rpt", ".json", ".jsonl", ".csv", ".sh", ".py", ".cpp", ".h", ".hpp", ".log", ".yml", ".yaml",
            ".tcl", ".cfg", ".toml", ".mk", ".v"}
MAX_BYTES = 1_500_000
REC_DIR = Path("docs") / "results" / "recordings"


def _resolve(root: Path, rel: str) -> Path | None:
    """Resolve a repository-relative path; refuse anything outside the repository, hidden paths and unknown types."""
    if not isinstance(rel, str) or not rel or "\x00" in rel or rel.startswith(("/", "\\")):
        return None
    p = (root / rel).resolve()
    try:
        parts = p.relative_to(root.resolve()).parts
    except ValueError:
        return None
    if any(x.startswith(".") for x in parts) or "node_modules" in parts or ".venv" in parts:
        return None
    if p.suffix.lower() not in TEXT_EXT and p.name not in ("Makefile",):
        return None
    return p


def _read(p: Path) -> str | None:
    try:
        if p.stat().st_size > MAX_BYTES:
            return None
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def check_source(root: Path, rel: str, match=None, prov=None) -> dict:
    """Return {status, path, line, excerpt, size, sha256, mtime, prov_ok}. status: verified | unmatched | reference | missing | refused."""
    out: dict = {"path": rel, "status": "missing"}
    p = _resolve(root, rel)
    if p is None:
        out["status"] = "refused"
        return out
    if not p.is_file():
        return out
    text = _read(p)
    if text is None:
        out["status"] = "refused"
        return out
    st = p.stat()
    out.update(size=st.st_size, mtime=int(st.st_mtime), sha256=hashlib.sha256(text.encode()).hexdigest()[:16])
    lines = text.splitlines()
    wants = [match] if isinstance(match, str) else list(match or [])
    if not wants:
        out["status"] = "reference"
    else:
        found = []
        for w in wants:
            ln = next((i + 1 for i, s in enumerate(lines) if w in s), None)
            found.append(ln)
        if all(found):
            out.update(status="verified", line=found[0], lines=found, excerpt=lines[found[0] - 1].strip()[:200])
        else:
            out.update(status="unmatched", missing=[w for w, f in zip(wants, found) if not f])
    if prov:
        out["prov_ok"] = all(any(w in s for s in lines) for w in prov)
    return out


def evidence_doc(root: Path, path: Path) -> dict:
    if not path.is_file():
        return {"error": "evidence file missing", "path": str(path.relative_to(root)) if path.is_relative_to(root) else str(path)}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"error": "evidence file unreadable: %s" % e}
    tally = {"verified": 0, "unmatched": 0, "reference": 0, "missing": 0, "refused": 0, "none": 0}
    for sec in doc.get("sections", []):
        for m in sec.get("metrics", []):
            if m.get("source"):
                m["check"] = check_source(root, m["source"], m.get("match"), m.get("prov"))
                tally[m["check"]["status"]] += 1
            else:
                m["check"] = {"status": "none"}
                tally["none"] += 1
        for r in sec.get("reports", []):
            r["check"] = check_source(root, r["source"])
            tally[r["check"]["status"]] += 1
    doc["tally"] = tally
    return doc


# Sources that are cited but deliberately not in git (see .gitignore): they cannot be checked in a clean checkout.
# Empty: the HLS reports are cited from their committed copies in docs/results/hls/risk_v2/, so every citation must verify.
UNVERSIONED: tuple[str, ...] = ()


def failures(doc: dict) -> tuple[list[str], list[str]]:
    """(failed, not_checkable) citations of an evidence_doc() result. A missing UNVERSIONED source is not checkable;
    every other missing, unmatched or refused source is a failure."""
    if "error" in doc:
        return [doc["error"]], []
    failed, skipped = [], []
    for sec in doc.get("sections", []):
        if sec.get("class") == "hw":   # a hardware entry must say which board it was measured on and how it was connected
            for m in sec.get("metrics", []):
                if not (str(m.get("board") or "").strip() and str(m.get("connection") or "").strip()):
                    failed.append(f"hardware entry without board and connection: {m.get('label') or '?'}")
        for m in sec.get("metrics", []) + sec.get("reports", []):
            status = m.get("check", {}).get("status")
            if status in ("missing", "unmatched", "refused"):
                text = f"{status}: {m.get('label') or m.get('title') or '?'} ({m.get('source')})"
                (skipped if status == "missing" and m.get("source", "").startswith(UNVERSIONED) else failed).append(text)
    return failed, skipped


def read_source(root: Path, rel: str) -> dict:
    p = _resolve(root, rel)
    if p is None or not p.is_file():
        return {"error": "not found"}
    text = _read(p)
    if text is None:
        return {"error": "file too large or unreadable"}
    st = p.stat()
    return {"path": rel, "size": st.st_size, "mtime": int(st.st_mtime), "sha256": hashlib.sha256(text.encode()).hexdigest(),
            "lines": text.splitlines()}


def list_recordings(root: Path) -> list[dict]:
    d = root / REC_DIR
    out = []
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.jsonl")):
        meta = None
        mp = f.with_suffix(".meta.json")
        if mp.is_file():
            try:
                meta = json.loads(mp.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {"error": "metadata file unreadable"}
        out.append({"name": f.name, "size": f.stat().st_size, "meta": meta, "path": str(REC_DIR / f.name)})
    return out


def read_recording(root: Path, name: str) -> bytes | None:
    if "/" in name or "\\" in name or not name.endswith(".jsonl"):
        return None
    p = root / REC_DIR / name
    return p.read_bytes() if p.is_file() else None


# ---- causal timeline of a recorded fault run -------------------------------------------------------------------------
# Built only from captured timestamps: the INJECT line printed by faultinj, the telemetry events of the recording and the
# DRIVE/MOTION lines of the stack log. Nothing here is a constant: shift all captured times and every dt shifts with them.
_STATE = {0: "NORMAL", 1: "DEGRADED", 2: "SAFE STOP", 3: "REARM PENDING"}
_REASON = {0: "none", 1: "sensor stale", 2: "risk stale", 3: "risk invalid", 4: "deadline miss", 5: "critical risk",
           6: "heartbeat lost", 7: "actuator timeout", 8: "command invalid", 9: "supervisor lost", 10: "rearm pending"}
# Events later than this after the injection are not attributed to the fault (captures end by stopping the stack, which
# also zeroes the outputs). Same cut-off as the drive_sim times in scripts/qnx_fault_report.py.
TIMELINE_WINDOW_MS = 3000


def timeline(root: Path, name: str) -> dict:
    """Ordered events of one recorded QNX fault run, with dt_ms relative to the injection. {"error": ...} if not a fault run."""
    import re
    rec = read_recording(root, name)
    if rec is None:
        return {"error": "recording not found"}
    stack = root / "docs" / "results" / "runtime" / (name[:-len(".jsonl")] + "_stack.txt")
    text = stack.read_text(errors="replace") if stack.is_file() else ""
    m = re.search(r"INJECT t_ms=(\d+) action=(\w+) target=(\w+) pid=\d+ rc=(\d+)", text)
    if not m or m.group(4) != "0":
        return {"error": "not a fault run: no successful INJECT line in " + stack.name}
    t0 = int(m.group(1))
    evs = [json.loads(l) for l in rec.decode().splitlines() if l.strip()]
    post = [e for e in evs if t0 <= e["t_ms"] <= t0 + TIMELINE_WINDOW_MS]
    out = [{"t_ms": t0, "kind": "injection", "label": f"fault injected: {m.group(2)} {m.group(3)}", "source": "INJECT line (faultinj)"}]
    det = next((e for e in post if e["ev"] == "control_cycle" and (e["v2"] >> 20) & 15 != 0), None)
    if det:
        out.append({"t_ms": det["t_ms"], "kind": "detection", "label": "first 10 Hz sample with controller out of NORMAL (" + _STATE.get((det["v2"] >> 20) & 15, "?") + ")", "source": "telemetry control_cycle"})
    for e in post:
        if e["ev"] == "watchdog_trip":
            out.append({"t_ms": e["t_ms"], "kind": "detection", "label": f"safetyd watchdog trip (gap {e['v0']} ms)", "source": "telemetry watchdog_trip"})
        elif e["ev"] == "supervisor_lost":
            out.append({"t_ms": e["t_ms"], "kind": "detection", "label": f"actuatord: safetyd supervisor lost (gap {e['v0']} ms)", "source": "telemetry supervisor_lost"})
        elif e["ev"] == "state_change":
            out.append({"t_ms": e["t_ms"], "kind": "state", "label": f"state -> {_STATE.get(e['v0'], e['v0'])} (reason {_REASON.get(e['v1'], e['v1'])})", "source": "telemetry state_change"})
    z = next((e for e in post if e["ev"] == "actuator_applied" and e["v0"] == 0), None)
    if z:
        out.append({"t_ms": z["t_ms"], "kind": "zero", "label": "actuatord applied 0", "source": "telemetry actuator_applied"})
    for t, o, src in ((int(a), int(b), c) for a, b, c in re.findall(r"^DRIVE t_ms=(\d+) output=(-?\d+) src=(\w+)", text, re.M)):
        if t0 <= t <= t0 + TIMELINE_WINDOW_MS and o == 0:
            out.append({"t_ms": t, "kind": "zero", "label": "drive_sim output 0 (" + src + "; software model of a hardware deadman)", "source": "stack log DRIVE line"})
            break
    for what, t in re.findall(r"^MOTION FAULT (\w+) t_ms=(\d+)", text, re.M):
        if t0 <= int(t) <= t0 + TIMELINE_WINDOW_MS:
            out.append({"t_ms": int(t), "kind": "detection", "label": f"motiond: MOTION FAULT {what}", "source": "stack log MOTION FAULT line"})
    out.sort(key=lambda e: (e["t_ms"], {"injection": 0, "detection": 1, "state": 2, "zero": 3}[e["kind"]]))
    for e in out:
        e["dt_ms"] = e["t_ms"] - t0
    return {"name": name, "inject_t_ms": t0, "events": out, "window_ms": TIMELINE_WINDOW_MS, "source": "docs/results/runtime/" + stack.name,
            "note": "all times are captured timestamps (QNX under QEMU, guest clock); dt is relative to the injection; "
                    f"events more than {TIMELINE_WINDOW_MS} ms after it are left out"}
