#!/usr/bin/env python3
"""No-press test: does closing the ESP32 serial port in the guest reset the board? Boots the baked image with the board as /dev/ser2.
Usage (venv active, board attached, no other QEMU): python3 scripts/esp32_reset_test.py /dev/ttyACM0     Console log: ~/esp32_reset_test_<time>.log"""
import atexit, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from qnx_autorun import Console

dev = sys.argv[1]
vm = Path.home() / "edgert-qnxvm"
qopt = vm / "local" / "qemu-options"
assert not qopt.exists()
qopt.write_text(f"-serial {dev}\n"); atexit.register(qopt.unlink)
log = Path.home() / f"esp32_reset_test_{time.strftime('%Y%m%d-%H%M%S')}.log"
con = Console(f'source "{Path.home()}/qnx800/qnxsdp-env.sh" >/dev/null 2>&1; cd "{vm}" && exec mkqnximage --run', log)

LISTEN = "./drive_sim --esp32 /dev/ser2 --listen-ms 2500"
KILLED = "./drive_sim --esp32 /dev/ser2 --listen-ms 20000 & P=$!; sleep 3; kill -9 $P; sleep 1"


def run(cmd, tmo=60):
    con.send(cmd + "\r"); con.sync(tmo, cmd)


try:
    con.expect(r"Startup complete", 180, "boot"); time.sleep(1); con.send("\r"); con.sync(30, "shell")
    run("cd /data/home/root")
    run(f"echo @@T first-open; {LISTEN}")
    for i in (1, 2, 3):
        run("sleep 5"); run(f"echo @@T after-normal-close-{i}; {LISTEN}")
    for i in (1, 2, 3):
        run(f"echo @@T before-kill-{i}; {KILLED}"); run("sleep 5"); run(f"echo @@T after-kill-{i}; {LISTEN}")
    run("exec 9<>/dev/ser2; echo @@T holder-opened rc=$?")
    run(f"echo @@T held-first; {LISTEN}")
    for i in (1, 2, 3):
        run("sleep 5"); run(f"echo @@T held-after-normal-close-{i}; {LISTEN}")
    for i in (1, 2, 3):
        run(f"echo @@T held-before-kill-{i}; {KILLED}"); run("sleep 5"); run(f"echo @@T held-after-kill-{i}; {LISTEN}")
    run("exec 9>&-; echo @@T holder-closed"); run("sleep 5"); run(f"echo @@T after-holder-closed; {LISTEN}")
    run("echo @@T end")
finally:
    try: con.send(b"\x01x"); con.proc.wait(timeout=15)
    except Exception: con.proc.kill()
    con.log.close()
    print(log)
