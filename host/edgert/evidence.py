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
