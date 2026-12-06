// safetyd: independent watchdog. Receives only motiond's heartbeat pulses; on loss or freeze it
// commands SAFE_STOP straight to actuatord (never via motiond) and keeps retrying until acknowledged.
//   SAFETYD trip t_ms=<ms> gap_ms=<ms since last heartbeat> reason=<n>
//   SAFETYD reset t_ms=<ms> result=<OperatorResult>
// safetyd is itself supervised: it pulses actuatord (PULSE_SUPERVISOR, advancing counter) every ~20 ms;
// when the pulses stop actuatord latches SAFE_STOP on its own (SUPERVISOR_LOST).
// Operator RESET (from motiond): accepted only while heartbeats are fresh. safetyd clears its own latch and
// itself tells actuatord to release; motiond alone can never unlatch the actuator. The reset is OK only if actuatord
// acknowledges the release (release_done); otherwise safetyd stays tripped and answers REJECTED.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "edgert_control.h"
#include "edgert_loopstats.h"
#include "edgert_rearm.h"
#include "svc_common.h"
#include "tele_tx.h"

using namespace edgert;

int main(int argc, char** argv) {
    int prio = 0;
    MonitorConfig mc;
    const char* state_dir = nullptr;
    for (int i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--prio") && i + 1 < argc) prio = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--state-dir") && i + 1 < argc) state_dir = argv[++i];
        else if (!strcmp(argv[i], "--grace-ms") && i + 1 < argc) mc.startup_grace_ms = static_cast<uint32_t>(atoi(argv[++i]));
        else if (!strcmp(argv[i], "--timeout-ms") && i + 1 < argc) mc.heartbeat_timeout_ms = static_cast<uint32_t>(atoi(argv[++i]));
        else { fprintf(stderr, "usage: safetyd [--state-dir D] [--prio P] [--grace-ms N] [--timeout-ms N]\n"); return 2; }
    }
    install_stop_handlers();
    TeleTx tele(ServiceId::SAFETY, prio > 0 ? 20 : 0);
    tele.emit(EventCode::SERVICE_START);
    if (set_fifo_priority(prio) != 0) { perror("safetyd: set priority"); return 1; }
    Server* s = server_open(NAME_SAFETYD);
    if (!s) { perror("safetyd: server_open"); return 1; }
    server_set_exit_when_idle(s, false);
    Client* act_raw = connect_retry(NAME_ACTUATORD, 10000);
    if (!act_raw) { fprintf(stderr, "safetyd: cannot reach actuatord\n"); return 1; }
    // Calls to actuatord run on a worker thread: a frozen actuatord must not stall the watchdog loop.
    TimedCaller* act = new TimedCaller(act_raw, prio);

    SafetyMonitor mon(now_ns(), mc);
    // REARM_PENDING: a restarted safetyd does not know what the previous one had latched. It trips at once (SAFE_STOP with
    // reason REARM_PENDING to actuatord) and is cleared only by an operator reset, which needs fresh heartbeats.
    SafetyReason trip_reason = SafetyReason::HEARTBEAT_LOST;
    if (state_dir) {
        bool mok = true;
        if (detect_restart(state_dir, "safetyd", &mok)) { mon.trip_now(); trip_reason = SafetyReason::REARM_PENDING; }
        if (!mok) fprintf(stderr, "safetyd: state dir %s not writable, restart detection is off\n", state_dir);
    }
    uint64_t last_hb_ns = now_ns(), beats = 0;
    bool announced = false, acked = false;
    uint32_t seq = 0, last_cycle_seen = 0, sup_counter = 0;
    uint64_t last_sup_ns = 0;
    LoopStats st_loop, st_hb, st_sup;   // timing statistics: loop iteration, heartbeat arrival, supervisor pulse send
    fprintf(stderr, "safetyd: watching heartbeat timeout=%u ms grace=%u ms\n", mc.heartbeat_timeout_ms, mc.startup_grace_ms);

    while (!g_stop) {
        alignas(8) uint8_t buf[64];
        size_t n = 0;
        int h = server_receive(s, buf, sizeof buf, &n, 10);
        uint64_t now = now_ns();
        st_loop.begin(now);
        if (now - last_sup_ns >= 20ULL * 1000000ULL) {  // supervisor pulse: proves this loop is running
            client_pulse(act_raw, PULSE_SUPERVISOR, ++sup_counter);
            last_sup_ns = now;
            st_sup.begin(now);
        }
        if (h == RX_PULSE) {
            int8_t code;
            uint32_t val;
            server_last_pulse(s, &code, &val);
            if (code == PULSE_HEARTBEAT) { st_hb.begin(now); mon.heartbeat(now, val); last_hb_ns = now; last_cycle_seen = val; ++beats; }
        } else if (h >= 0) {
            OperatorCommand oc;
            memcpy(&oc, buf, sizeof oc);
            if (n == sizeof oc && oc.header.version == PROTOCOL_VERSION &&
                oc.header.type == static_cast<uint16_t>(MsgType::OPERATOR_COMMAND) &&
                oc.command == static_cast<uint8_t>(OperatorCmd::RESET)) {
                OperatorResult res = OperatorResult::REJECTED;
                const bool fresh = ms_of(now - last_hb_ns) <= mc.heartbeat_timeout_ms && beats > 0;
                if (fresh) {
                    SafetyCommand rel;
                    memset(&rel, 0, sizeof rel);
                    rel.header = make_header(MsgType::SAFETY_COMMAND);
                    rel.sequence = ++seq;
                    rel.monotonic_timestamp_ns = now;
                    rel.state = static_cast<uint8_t>(SafetyState::DEGRADED);  // release the actuator latch
                    Ack ra;
                    if (release_done(act->call(&rel, sizeof rel, &ra, sizeof ra, 10), ra, rel.sequence)) {  // a refusal keeps our latch too
                        mon.reset(now);
                        mon.heartbeat(now, last_cycle_seen);  // keep the monitor armed from the live heartbeat
                        announced = acked = false;
                        trip_reason = SafetyReason::HEARTBEAT_LOST;
                        res = OperatorResult::OK;
                    }
                }
                printf("SAFETYD reset t_ms=%llu result=%u\n", (unsigned long long)ms_of(now), (unsigned)res);
                fflush(stdout);
                tele.emit(EventCode::OPERATOR_RESET, static_cast<uint32_t>(res));
                OperatorAck ak;
                memset(&ak, 0, sizeof ak);
                ak.header = make_header(MsgType::OPERATOR_ACK);
                ak.sequence = oc.sequence;
                ak.result = static_cast<uint8_t>(res);
                server_reply(s, h, &ak, sizeof ak);
            } else {
                Ack a;  // unexpected message: answer so the sender is never left blocked
                memset(&a, 0, sizeof a);
                a.header = make_header(MsgType::GENERIC_ACK);
                server_reply(s, h, &a, sizeof a);
            }
        }
        if (mon.evaluate(now) && !acked) {
            if (!announced) {
                announced = true;
                tele.emit(EventCode::WATCHDOG_TRIP, static_cast<uint32_t>(ms_of(now - last_hb_ns)));
                printf("SAFETYD trip t_ms=%llu gap_ms=%llu reason=%u\n", (unsigned long long)ms_of(now),
                       (unsigned long long)ms_of(now - last_hb_ns), (unsigned)trip_reason);
                fflush(stdout);
            }
            SafetyCommand sc;
            memset(&sc, 0, sizeof sc);
            sc.header = make_header(MsgType::SAFETY_COMMAND);
            sc.sequence = ++seq;
            sc.monotonic_timestamp_ns = now;
            sc.state = static_cast<uint8_t>(SafetyState::SAFE_STOP);
            sc.reason = static_cast<uint8_t>(trip_reason);
            Ack a;
            if (act->call(&sc, sizeof sc, &a, sizeof a, 10) == static_cast<int>(sizeof a)) acked = true;
        }
        st_loop.end(now_ns());
    }
    st_loop.print("safetyd", "loop"); st_hb.print("safetyd", "heartbeat_rx"); st_sup.print("safetyd", "supervisor_tx");
    printf("safetyd: stopped beats=%llu tripped=%d acked=%d\n", (unsigned long long)beats, mon.tripped() ? 1 : 0, acked ? 1 : 0);
    server_close(s);
    return 0;  // the TimedCaller worker may be blocked in the kernel; process exit reaps it
}
