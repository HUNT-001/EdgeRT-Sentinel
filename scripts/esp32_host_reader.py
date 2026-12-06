#!/usr/bin/env python3
"""Long-lived reader of the ESP32 board's USB-UART on the host: one open for the whole run set, so the open/close of the port
(DTR/RTS auto-reset path) happens once, at the start. Timestamps are host epoch seconds; it is an independent record of what the board
reports, not the source of the figures (those come from the Pi's own ESPRX lines).   python3 scripts/esp32_host_reader.py DEV OUTFILE
Stops on SIGTERM/SIGINT. Do not start a second reader or a monitor on the same port."""
import signal, sys, time
import serial

dev, out = sys.argv[1], sys.argv[2]
stop = False
def _s(*_): global stop; stop = True
signal.signal(signal.SIGTERM, _s); signal.signal(signal.SIGINT, _s)
s = serial.Serial(); s.port = dev; s.baudrate = 115200; s.timeout = 0.2; s.dtr = False; s.rts = False; s.open()
buf = b""
with open(out, "a") as f:
    f.write(f"# host reader start {time.time():.3f} {dev}\n"); f.flush()
    while not stop:
        buf += s.read(512)
        while b"\n" in buf:
            l, buf = buf.split(b"\n", 1)
            f.write("%.3f %s\n" % (time.time(), l.decode("latin1").rstrip("\r"))); f.flush()
    f.write(f"# host reader stop {time.time():.3f}\n")
