# ESP32-S3 external deadman

An independent board that holds an enable output high only while the QNX side keeps proving it is alive. **Status (2026-12-06): 40 board runs done under KVM, results below.**

## Behaviour (logic in `include/deadman_core.h`, host-tested: `tests/unit/test_esp32_deadman.cpp`)

- Starts LATCHED, enable (GPIO4) low.
- ARMED to LATCHED when no valid keepalive arrived for more than 100 ms. A late keepalive does not rescue it.
- Valid keepalive: 14 bytes with magic, version, CRC-16 and a sequence number (`qnx/common/include/edgert_ka.h`). While ARMED a sequence not higher than the last accepted one is ignored; while LATCHED any is taken, so a restarted sender can begin again.
- Re-arm: press **BOOT**, then 10 consecutive keepalives within 5 s. Nothing else re-arms it.
- Reports over the same serial line with `esp_timer` timestamps: boot, button, armed, gap (> 40 ms while armed), trip, and a status line every 500 ms carrying the last trip.
- `drive_sim --esp32 DEV` sends one keepalive per 20 ms **only while its own deadman is healthy**. So a frozen actuatord is seen in two steps: drive_sim's 100 ms, then the board's 100 ms.

## Wiring and limits

None needed for timestamp evidence. Anything driven from GPIO4 needs an external pull-down, so that a chip in reset reads as disabled. This is a demonstration deadman, not a certified safety
device: one channel, no output feedback, no self-test of the output stage.

## Flash

Use the board's **UART** connector (it stays attached across chip resets).

Windows, administrator PowerShell: `usbipd list`, `usbipd bind --busid <id>`, `usbipd attach --wsl --busid <id>`.
WSL, once: `sudo adduser $USER dialout`, then restart WSL. If no `/dev/ttyUSB*` or `/dev/ttyACM*` appears: `sudo modprobe cp210x` (or `ch341`, `cdc_acm`).

    ~/.edgert-pio/bin/pio run -d hw/esp32_deadman -t upload --upload-port /dev/ttyUSB0
    ~/.edgert-pio/bin/pio device monitor -p /dev/ttyUSB0      # expect "ESP boot ... state=LATCHED" and status lines; Ctrl-C to leave

(The toolchain lives in its own virtualenv, `/usr/bin/python3 -m venv ~/.edgert-pio && ~/.edgert-pio/bin/pip install platformio`.) Close the monitor before starting QEMU: one user of the port.

## Runs

    source .venv/bin/activate
    bash scripts/qnx_autorun.sh --build --kvm --esp32 /dev/ttyUSB0 esp32:healthy esp32:freeze_actuatord esp32:kill_drive esp32:guest_stop --repeat 10

40 runs; **press BOOT once per run when the LED blinks blue** (green = armed, red = latched without keepalives). A run not armed within 90 s is recorded as not armed. Results:
`docs/results/esp32/esp32_<stamp>.csv`, `_summary.txt`, `_console.log.gz`.

`inject_to_trip_ms` mixes two clocks: (guest time in the last accepted keepalive minus guest time of the injection) plus the board's own measured silence. `trip_gap_us` is purely the board's
clock. For the guest-freeze case only the board's clock is used.

## Rehearsal without the board

`sim/esp32_sim.cpp` runs the same logic behind a pseudo-terminal that QEMU takes as the second serial port; it presses its own button. Its output is written to `~/esp32_rehearsal/`, never under
`docs/`. A rehearsal on 2026-12-04 exercised all four cases. It is not evidence about the board. It did show healthy-run keepalive gaps of up to 75 ms against the 100 ms timeout, so **false trips
through a USB-serial path are a real possibility** and must be measured.

## Board results (2026-12-06, run 20261206-034903)

ESP32-S3 on a real serial line; the rest of the stack in a QNX x86_64 virtual machine under KVM. 10 runs per case, all 40 armed. Source: `docs/results/esp32/`.

| Case | Result |
|---|---|
| `healthy` | no trip during the run in 10/10; 5 to 16 keepalive gaps over 40 ms per run, largest 87.9 ms against the 100 ms timeout |
| `freeze_actuatord` | tripped 10/10; injection to trip 144 to 183 ms, median 163 (two clocks, see below) |
| `guest_stop` | tripped 10/10 after 100.0 ms of board-clock silence; stayed latched with keepalives arriving again until the next BOOT press (9 runs had one, which re-armed it as designed; 1 had none and stayed latched) |
| `kill_drive` | **not measured**: the board was reset (`reset_reason=1`) after the kill in 10/10, so a trip was neither seen nor ruled out. It came up LATCHED |

**False trip:** 1 of the 40 armed runs (a `kill_drive` run) tripped about 1.6 s before anything was injected, on a keepalive silence over 100 ms (last accepted keepalive 1.7 s before the injection). Cause unknown (USB-serial path, guest or sender). The margin
seen in `healthy` runs is small, so this timeout is not shown to be free of false trips on this path.

**Board reset when the port closes:** a test without button presses (`scripts/esp32_reset_test.py`, `docs/results/esp32/reset_test_20261206-041716_summary.txt`) shows that the board resets when the last descriptor on the guest's serial port is closed,
by a normal exit (3/3) or `SIGKILL` (3/3), and does not reset while a second descriptor holds the port open (0/6). So a `drive_sim` crash resets the board on this wiring. **Unverified:** that the path is the
modem-control lines driving the UART connector's auto-reset circuit; the line levels were not observed. Anything on GPIO4 relies on the external pull-down while the chip is in reset (see below). No workaround
was applied; `kill_drive` is to be redone on the Raspberry Pi UART wiring.

## If serial passthrough fails

The fallback is a relay in WSL between the guest's serial port and the board. It adds an unmeasured WSL delay in the keepalive path and any result from it must be labelled as weaker evidence.
Not written yet.
