#!/usr/bin/env python3
"""Clean console logs of an SSH target before they are kept as results: drop the login banner (everything before the first ready marker) and any line
that mentions a password. Usage: scrub_ssh_log.py FILE[.gz] ...   (rewrites in place)"""
import gzip, re, sys


def scrub(text):
    m = re.search(r"echo @@RDY-1", text)
    if m: text = text[text.rfind("\n", 0, m.start()) + 1:]
    return "".join(l for l in text.splitlines(True) if "password" not in l.lower())


if __name__ == "__main__":
    for path in sys.argv[1:]:
        op = gzip.open if path.endswith(".gz") else open
        with op(path, "rt", errors="replace", newline="") as f: t = f.read()
        with op(path, "wt", newline="") as f: f.write(scrub(t))
        print("scrubbed", path)
