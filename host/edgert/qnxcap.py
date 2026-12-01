"""Import a QNX console capture (scripts/qnx_capture.sh output) into docs/results.

Everything in the metadata comes from the console log itself (uname, guest clock, scenario, RT flag). Nothing is added by
this importer except the file hashes and counts it verifies. A capture whose line/byte counts do not match is refused."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def clean(text: str) -> list[str]:
    return [ANSI.sub("", l).replace("\r", "") for l in text.split("\n")]


def parse_console(text: str) -> list[dict]:
    """Return one dict per capture block: name, run, info{}, stacklog, telemetry(list[str]) or None, summary{}, problems[]."""
    out, cur, mode = [], None, None
    for ln in clean(text):
        s = ln.strip()
        if s.startswith("@@EDGERT-CAPTURE-BEGIN"):
            kv = dict(re.findall(r"(\w+)=(\S+)", s))
            cur = {"name": kv.get("name", "capture"), "run": kv.get("run", ""), "info": {}, "stacklog": [], "telemetry": None,
                   "tele_decl": None, "summary": {}, "problems": []}
            mode = None
        elif cur is None:
            continue
        elif s.startswith("@@EDGERT-CAPTURE-END"):
            out.append(cur); cur, mode = None, None
        elif s.startswith("@@INFO "):
            k, _, v = s[7:].partition("=")
            cur["info"][k] = v
        elif s.startswith("@@STACKLOG-BEGIN"):
            mode = "log"
        elif s.startswith("@@STACKLOG-END"):
            mode = None; cur["info"]["rc"] = (re.search(r"rc=(\d+)", s) or [None, ""])[1]
        elif s.startswith("@@TELEMETRY-BEGIN"):
            mode = "tele"; cur["telemetry"] = []
        elif s.startswith("@@TELEMETRY-END"):
            mode = None; cur["tele_decl"] = {k: int(v) for k, v in re.findall(r"(lines|bytes)=(\d+)", s)}
        elif s.startswith("@@SUMMARY"):
            cur["summary"] = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", s)}
        elif mode == "log":
            cur["stacklog"].append(ln)
        elif mode == "tele" and s:
            cur["telemetry"].append(ln.strip())
    return out


def verify_and_split(cap: dict) -> tuple[list[dict], list[str]]:
    """Keep only lines that parse as telemetry events. Refuse (via problems) if the declared counts disagree."""
    problems = list(cap["problems"]); events = []
    if cap["telemetry"] is None:
        return events, problems
    bad = 0
    for l in cap["telemetry"]:
        try:
            e = json.loads(l)
            if isinstance(e, dict) and "ev" in e and isinstance(e.get("t_ms"), (int, float)):
                events.append(e)
            else:
                bad += 1
        except ValueError:
            bad += 1
    d = cap["tele_decl"]
    if d is None:
        problems.append("telemetry block has no END marker (console output cut off)")
    elif not d:
        problems.append("target reported no telemetry file (telemetryd did not run or LOGDIR is wrong)")
    else:
        if d.get("lines") != len(cap["telemetry"]):
            problems.append(f"line count mismatch: target says {d.get('lines')}, console has {len(cap['telemetry'])}")
        nbytes = sum(len(l.encode()) + 1 for l in cap["telemetry"])
        if d.get("bytes") != nbytes:
            problems.append(f"byte count mismatch: target says {d.get('bytes')}, console has {nbytes}")
    if bad:
        problems.append(f"{bad} telemetry lines did not parse")
    return events, problems


def write_capture(cap: dict, root: Path, force: bool = False) -> dict:
    events, problems = verify_and_split(cap)
    rec_dir = root / "docs" / "results" / "recordings"; run_dir = root / "docs" / "results" / "runtime"
    rec_dir.mkdir(parents=True, exist_ok=True); run_dir.mkdir(parents=True, exist_ok=True)
    res = {"name": cap["name"], "problems": problems}
    info = cap["info"]; base = f"qnx_{cap['name']}_{cap['run'] or 'run'}"; written = []
    log = run_dir / f"{base}_stack.txt"
    log.write_text("# QNX console capture (scripts/qnx_capture.sh). Target: " + info.get("uname", "unknown") + "\n# " + info.get("scenario", "") + "\n"
                   + "\n".join(cap["stacklog"]).strip("\n") + "\n")
    written.append(str(log.relative_to(root)))
    if events and (force or not problems):
        jl = rec_dir / f"{base}.jsonl"
        text = "".join(json.dumps(e, separators=(",", ":")) + "\n" for e in events)
        jl.write_text(text)
        meta = {"source": "QNX console capture: telemetryd JSONL printed by scripts/qnx_capture.sh and saved from the serial console",
                "target": info.get("uname", "not stated in the capture"), "recorded_at": info.get("target_clock", "not stated in the capture"),
                "captured_with": "scripts/qnx_capture.sh " + info.get("scenario", ""), "run_id": cap["run"],
                "sha256": hashlib.sha256(text.encode()).hexdigest(), "events": len(events),
                "notes": "Guest clock is not verified. Line and byte counts matched the target's own count." if not problems else "IMPORTED WITH PROBLEMS: " + "; ".join(problems)}
        (rec_dir / f"{base}.meta.json").write_text(json.dumps(meta, indent=1))
        written += [str(jl.relative_to(root)), str((rec_dir / f"{base}.meta.json").relative_to(root))]
    res["written"] = written; res["events"] = len(events)
    return res
