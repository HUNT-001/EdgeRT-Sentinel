== protocol contract (compile-time layout + round trip)
PROTOCOL TEST: PASS
== RACE C++ vs golden model (directed + 10000 random)
GATE RISK TB: PASS (10096 vectors, 6402 batches, 0 errors)
GATE RISK TB: PASS (496 vectors, 271 batches, 0 errors)
== python: golden model properties + host CLI/scenarios
...................                                                      [100%]
19 passed in 0.46s
........................................................................ [ 52%]
.................................................................        [100%]
137 passed in 441.58s (0:07:21)
== control policy + safety monitor (unit + scenario invariants)
CONTROL TEST: PASS (294 checks)
== external deadman logic (ESP32 firmware core, simulated clock; no board)
ESP32 DEADMAN CORE TEST: PASS (32 checks)
== riskd IPC replay of all scenarios (host transport)
ALL TESTS PASS
