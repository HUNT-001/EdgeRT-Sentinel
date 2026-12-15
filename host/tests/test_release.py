"""What a fresh clone depends on: bake_runtime.sh creates the image directory the other scripts boot, and the terminal demo
shows fault, trip and stop. Host run with a stand-in for mkqnximage and a host shell for the target: logic only, not QNX."""

import gzip
import os
import re
import shutil
import subprocess
import sys

import pytest

from edgert import scenario as sc

ROOT = sc.repo_root()
pytestmark = pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")


def test_bake_creates_the_image_dir_that_the_other_scripts_boot(tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(ROOT / "scripts", repo / "scripts")
    shutil.copytree(ROOT / "scenarios", repo / "scenarios")
    text = (repo / "scripts" / "bake_runtime.sh").read_text()
    bins = repo / "qnx" / "build" / "qnx-x86_64"
    bins.mkdir(parents=True)
    for b in next(l for l in text.splitlines() if l.startswith("BINS=")).split('"')[1].split():
        (bins / b).write_text("")
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "mkqnximage").write_text("#!/bin/sh\npwd > built_in.txt\n")
    (fake / "mkqnximage").chmod(0o755)
    vm = tmp_path / "vm"   # does not exist, and IMG is not set
    env = {"HOME": str(tmp_path), "PATH": f"{fake}:{os.path.dirname(sys.executable)}:/usr/bin:/bin",
           "PYTHONPATH": str(ROOT / "host"), "QNX_TARGET": "stub", "EDGERT_VM_DIR": str(vm)}
    r = subprocess.run(["bash", str(repo / "scripts" / "bake_runtime.sh")], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (vm / "built_in.txt").read_text().strip() == str(vm)
    assert "home/root/qnx_demo.sh=" in (vm / "local" / "snippets" / "data_files.custom").read_text()


def test_demo_shows_fault_trip_and_stop(tmp_path):
    subprocess.run(["make", "-s", "-C", str(ROOT / "qnx" / "runtime"), "HOST=1"], check=True)
    target = tmp_path / "target"
    target.mkdir()
    for f in (ROOT / "qnx" / "build" / "host").iterdir():
        if f.is_file():
            shutil.copy2(f, target / f.name)
    shutil.copy2(ROOT / "scripts" / "qnx_demo.sh", target)
    csv = target / "hold_far.csv"
    csv.write_text("\n".join(sc.to_csv_lines(sc.expand(sc.load(ROOT / "scenarios" / "hold_far.yaml")))) + "\n")
    boot = f"cd {target} && echo 'Startup complete' && LOGDIR={tmp_path}/logs PS1='# ' exec sh"
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "qnx_demo.py"), "--qemu-cmd", boot, "--dir", str(target), "--no-wait"],
                       env={**os.environ, "HOME": str(tmp_path)}, capture_output=True, text=True, timeout=90)
    out = r.stdout
    assert r.returncode == 0, out + r.stderr
    assert "MISSING" not in out
    assert out.index("FAULT: kill motiond") < out.index("TRIP: safetyd") < out.index("STOP: actuatord") < out.index("Stopped.")
    assert "applied=1000 src=motiond" in out and "STOP: drive output 0" in out


def test_scrubber_removes_private_addresses():
    sys.path.insert(0, str(ROOT / "scripts"))
    from scrub_ssh_log import scrub
    ip = ".".join(("10", "1", "2", "3"))   # built here so that this file holds no address itself
    out = scrub(f"ssh: connect to host {ip} port 22: No route to host\nuname 8.0.0 build 2026.06.05\n")
    assert ip not in out and "<private-ip> port 22" in out and "2026.06.05" in out


def test_no_tracked_file_holds_a_private_address_or_key():
    r = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True)
    if r.returncode:
        pytest.skip("not a git checkout")
    sys.path.insert(0, str(ROOT / "scripts"))
    from scrub_ssh_log import PRIVATE_IP
    key = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_\w{30,}")
    bad = []
    for name in r.stdout.decode().split("\0"):
        p = ROOT / name
        if not p.is_file():
            continue
        data = p.read_bytes()
        if name.endswith(".gz"):
            data = gzip.decompress(data)
        text = data.decode(errors="replace")
        bad += [f"{name}: {m.group(0)[:40]}" for rx in (PRIVATE_IP, key) for m in rx.finditer(text)]
    assert not bad, bad[:20]


def test_readme_headline_numbers_come_from_the_evidence_file():
    """Every figure in the README headline must equal an entry in evidence.json (which the verifier checks against its source file)."""
    import json
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    readme = open(os.path.join(root, "README.md"), encoding="utf-8").read()
    ev = json.load(open(os.path.join(root, "docs", "results", "evidence.json"), encoding="utf-8"))
    vals = {}
    def walk(o):
        if isinstance(o, dict):
            if "source" in o and "match" in o:
                vals[o["label"]] = [x.strip() for x in str(o["value"]).split("/")]
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(ev)
    need = {
        "ESP32 on the Pi UART, 4 busy loops at priority 50: load start to board trip (min / median / max)": [1],
        "ESP32 on the Pi UART, 4 busy loops at priority 50: safetyd's own trip, after load start (min / median / max)": [1],
        "Pi 4: 4 busy loops at priority 50: safetyd trip after load start, fixed-priority build (min / median / max)": [1],
        "Pi 4: 4 busy loops at priority 56: safetyd trip after load start, fixed-priority build (min / median / max)": [1, 2],
        "Pi 4: 4 busy loops at priority 63: external board trip after load start; no software stop during the load (min / median / max)": [0, 1, 2],
    }
    for label, idx in need.items():
        for i in idx:
            v = vals[label][i]
            shown = f"{int(v):,}" if v.isdigit() and int(v) >= 1000 else v
            assert shown in readme, (label, shown)
