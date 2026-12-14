#!/usr/bin/env python3
"""Clean console logs of an SSH target before they are kept as results: drop the login banner (everything before the first ready marker) and any line
that mentions a password, and replace private network addresses (ssh prints the target's when the connection fails) with <private-ip>. Usage: scrub_ssh_log.py FILE[.gz] ...   (rewrites in place)"""
import gzip, re, sys

PRIVATE_IP = re.compile(r"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?![\d.]*\d)")


def scrub(text):
    m = re.search(r"echo @@RDY-1", text)
    if m: text = text[text.rfind("\n", 0, m.start()) + 1:]
    return PRIVATE_IP.sub("<private-ip>", "".join(l for l in text.splitlines(True) if "password" not in l.lower()))


if __name__ == "__main__":
    for path in sys.argv[1:]:
        op = gzip.open if path.endswith(".gz") else open
        with op(path, "rt", errors="replace", newline="") as f: t = f.read()
        with op(path, "wt", newline="") as f: f.write(scrub(t))
        print("scrubbed", path)
