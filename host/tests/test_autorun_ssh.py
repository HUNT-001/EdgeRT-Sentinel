"""qnx_autorun.py SSH driver, tested against a local shell (--ssh-cmd) in a sandbox copy of the repo layout: the reconnect
retries with backoff and the resume option (merge of an earlier console log). Tooling only; no target, no runtime."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from edgert import scenario as sc

ROOT = sc.repo_root()


def sandbox(tmp_path):
    box = tmp_path / "repo"; (box / "scripts").mkdir(parents=True); (box / "docs").mkdir()
    for n in ("qnx_autorun.py", "scrub_ssh_log.py"): shutil.copy(ROOT / "scripts" / n, box / "scripts" / n)
    (box / "host").symlink_to(ROOT / "host")
    # stand-in for qnx_repeat_report.py: records what the driver hands to it
    (box / "scripts" / "qnx_repeat_report.py").write_text(
        "import os, sys\nopen(os.environ['REPORT_ARGS'], 'w').write(repr(sys.argv[1:]) + '\\n' + os.environ.get('EDGERT_RUN_NOTE', '') + '\\n')\n")
    tgt = tmp_path / "target"; tgt.mkdir()
    (tgt / "stack_run.sh").write_text("")
    (tgt / "qnx_capture.sh").write_text("echo @@EDGERT-CAPTURE-BEGIN name=$1\necho body\necho @@EDGERT-CAPTURE-END name=$1\n")
    home = tmp_path / "home"; home.mkdir()
    return box, tgt, home


def drive(tmp_path, ssh_cmd, *args):
    box, tgt, home = sandbox(tmp_path)
    env = {**os.environ, "HOME": str(home), "REPORT_ARGS": str(tmp_path / "report_args.txt"), "PYTHONPATH": str(ROOT / "host")}
    r = subprocess.run([sys.executable, str(box / "scripts" / "qnx_autorun.py"), "--ssh", "x@y", "--ssh-cmd", ssh_cmd, "--ssh-dir", str(tgt), *args],
                       env=env, capture_output=True, text=True, timeout=120)
    return r, home


SHELL = "exec bash --noprofile --norc -i"


def test_reconnect_retries_with_backoff_until_the_shell_answers(tmp_path):
    flaky = tmp_path / "flaky.sh"; count = tmp_path / "count"
    flaky.write_text(f'n=$(cat {count} 2>/dev/null || echo 0); n=$((n+1)); echo $n > {count}\n[ $n -le 2 ] && exit 1\n{SHELL}\n')
    r, home = drive(tmp_path, f"sh {flaky}", "--reconnect-wait", "0.2", "csv:a.csv")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "connection attempt 1/5 failed" in r.stdout and "connection attempt 2/5 failed" in r.stdout
    assert "connection attempt 3/5" not in r.stdout and "[csv:a.csv] done" in r.stdout and count.read_text().strip() == "3"


def test_reconnect_gives_up_after_the_configured_attempts(tmp_path):
    r, _ = drive(tmp_path, "exit 1", "--reconnect-tries", "2", "--reconnect-wait", "0.1", "csv:a.csv")
    assert r.returncode != 0 and "connection attempt 1/2 failed" in r.stdout and "connection attempt 2/2" not in r.stdout
    assert "timed out" in r.stderr


def test_resume_merges_the_earlier_log_and_keeps_its_stamp(tmp_path):
    earlier = tmp_path / "qnx_autorun_20261210-022043.log"
    earlier.write_text("@@RDY-1\n@@EDGERT-CAPTURE-BEGIN name=a\n@@EDGERT-CAPTURE-END name=a\n")
    r, home = drive(tmp_path, SHELL, "csv:a.csv", "--resume-log", str(earlier), "--run-note", "interrupted at T1, resumed at T2")
    assert r.returncode == 0, r.stdout + r.stderr
    args, note = (tmp_path / "report_args.txt").read_text().splitlines()
    new_log = next(home.glob("qnx_autorun_*.log"))
    assert eval(args) == [str(earlier), str(new_log), "20261210-022043"] and note == "interrupted at T1, resumed at T2"


def test_without_resume_a_single_ssh_run_is_not_reported(tmp_path):
    r, _ = drive(tmp_path, SHELL, "csv:a.csv")
    assert r.returncode == 0 and not (tmp_path / "report_args.txt").exists()
