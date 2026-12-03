// actuatord: the only place a speed is "applied". It enforces two things regardless of what motiond says:
//   1. a SAFE_STOP from safetyd latches and forces zero speed;
//   2. no ControlCommand for 100 ms forces zero speed until commands resume (a dead or wedged motiond
//      must never leave the last speed applied);
//   3. safetyd is supervised: it sends a pulse every ~20 ms. If none arrives for 100 ms (or none within the
//      startup grace) actuatord latches SAFE_STOP itself with reason SUPERVISOR_LOST and refuses to release
//      a latch while safetyd is not alive, so a dead or frozen safetyd can never leave the actuator driving.
// Log lines (absolute CLOCK_MONOTONIC ms, comparable across processes):
//   ACT t_ms=<ms> applied=<mm/s> src=<init|motiond|safetyd|timeout|reset|supervisor> reason=<n>
//   ACT SUPERVISOR_LOST t_ms=<ms> gap_ms=<ms since last safetyd pulse>
// motiond's commands arrive through a shared-memory slot plus PULSE_COMMAND (edgert_actslot.h); the status slot answers them.
// A ControlCommand message is still accepted (latch_test).
//   4. with --drive, the applied speed is refreshed to drive_sim (a software model of a hardware deadman) at least every
//      20 ms via PULSE_DRIVE_REFRESH; if actuatord dies or freezes, drive_sim forces the output to 0 by itself.
// A SafetyCommand with state=DEGRADED releases the latch (sent only by safetyd after an operator reset).
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "edgert_actslot.h"
#include "edgert_control.h"
#include "edgert_loopstats.h"
#include "edgert_protocol.h"
#include "edgert_rearm.h"
#include "svc_common.h"
#include "tele_tx.h"

using namespace edgert;

int main(int argc, char** argv) {
    int prio = 0;
    uint32_t cmd_timeout_ms = 100;
    SupervisorConfig sc;
    bool use_drive = false;
    const char* state_dir = nullptr;
    for (int i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--prio") && i + 1 < argc) prio = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--cmd-timeout-ms") && i + 1 < argc) cmd_timeout_ms = static_cast<uint32_t>(atoi(argv[++i]));
        else if (!strcmp(argv[i], "--sup-timeout-ms") && i + 1 < argc) sc.timeout_ms = static_cast<uint32_t>(atoi(argv[++i]));
        else if (!strcmp(argv[i], "--sup-grace-ms") && i + 1 < argc) sc.startup_grace_ms = static_cast<uint32_t>(atoi(argv[++i]));
        else if (!strcmp(argv[i], "--drive")) use_drive = true;
        else if (!strcmp(argv[i], "--state-dir") && i + 1 < argc) state_dir = argv[++i];
        else { fprintf(stderr, "usage: actuatord [--drive] [--state-dir D] [--prio P] [--cmd-timeout-ms N] [--sup-timeout-ms N] [--sup-grace-ms N]\n"); return 2; }
    }
    install_stop_handlers();
    TeleTx tele(ServiceId::ACTUATOR, prio > 0 ? 20 : 0);
    tele.emit(EventCode::SERVICE_START);
    if (set_fifo_priority(prio) != 0) { perror("actuatord: set priority"); return 1; }
    ActSlot* slot = act_slot_map(true);   // before server_open: a client that finds the name also finds the slot
    if (!slot) { perror("actuatord: shared command slot"); return 1; }
    Server* s = server_open(NAME_ACTUATORD);
    if (!s) { perror("actuatord: server_open"); return 1; }
    server_set_exit_when_idle(s, false);

    Client* drive = use_drive ? connect_retry(NAME_DRIVE, 3000) : nullptr;
    if (use_drive && !drive) { fprintf(stderr, "actuatord: --drive but drive_sim not found\n"); return 1; }
    uint64_t last_refresh_ns = 0;
    LoopStats st_cmd, st_ref;   // timing statistics: ControlCommand handling, refresh pulses to drive_sim
    SupervisorWatch sup(now_ns(), sc);
    bool latched = false, timed_out = false, have_cmd = false;
    SafetyReason latch_reason = SafetyReason::NONE;
    // REARM_PENDING: with --state-dir, an earlier incarnation's marker means this is a restart. The latch of the previous
    // incarnation is lost, so come up latched (output 0); the release is the normal guarded path (SafetyCommand DEGRADED from safetyd
    // after an operator reset, only while the supervisor pulses are fresh).
    if (state_dir) {
        bool mok = true;
        if (detect_restart(state_dir, "actuatord", &mok)) { latched = true; latch_reason = SafetyReason::REARM_PENDING; }
        if (!mok) fprintf(stderr, "actuatord: state dir %s not writable, restart detection is off\n", state_dir);
    }
    int32_t applied = 0;
    const char* src = "init";
    uint64_t last_cmd_ns = 0, commands = 0, safety_stops = 0, timeouts = 0, bad = 0, max_gap_ms = 0, sup_losses = 0;
    printf("ACT t_ms=%llu applied=0 src=init reason=%u\n", (unsigned long long)ms_of(now_ns()), (unsigned)latch_reason);
    if (latched) printf("ACT REARM_PENDING t_ms=%llu (restart detected: stays at 0 until an operator reset releases the latch)\n", (unsigned long long)ms_of(now_ns()));
    fflush(stdout);

    auto apply = [&](int32_t v, const char* why, uint8_t reason) {
        if (v != applied || strcmp(why, src) != 0) {
            applied = v;
            src = why;
            tele.emit(EventCode::ACTUATOR_APPLIED, static_cast<uint32_t>(v),
                      !strcmp(why, "motiond") ? 1 : !strcmp(why, "safetyd") ? 2 : !strcmp(why, "timeout") ? 3 : !strcmp(why, "reset") ? 4 : !strcmp(why, "supervisor") ? 5 : 0);
            printf("ACT t_ms=%llu applied=%d src=%s reason=%u\n", (unsigned long long)ms_of(now_ns()), v, why, reason);
            fflush(stdout);
            if (drive) { client_pulse(drive, PULSE_DRIVE_REFRESH, static_cast<uint32_t>(applied)); last_refresh_ns = now_ns(); st_ref.begin(last_refresh_ns); }
        }
    };

    uint32_t consumed_seq = 0;   // last command acted on, from either path
    // Common to both command paths.
    auto take_command = [&](const ControlCommand& c, uint64_t now) {
        ++commands;
        if (have_cmd) {
            uint64_t gap = ms_of(now - last_cmd_ns);
            if (gap > max_gap_ms) max_gap_ms = gap;
        }
        st_cmd.begin(now);
        have_cmd = true;
        last_cmd_ns = now;
        timed_out = false;
        consumed_seq = c.sequence;
        if (latched) apply(0, "safetyd", static_cast<uint8_t>(latch_reason));
        else apply(c.left_velocity_mm_s, "motiond", c.reason);
    };
    auto make_status = [&](ActuatorAck* a) {
        memset(a, 0, sizeof *a);
        a->header = make_header(MsgType::ACTUATOR_ACK);
        a->sequence = consumed_seq;
        a->applied_left_mm_s = a->applied_right_mm_s = applied;
        a->state = static_cast<uint8_t>(latched ? SafetyState::SAFE_STOP : SafetyState::NORMAL);
        a->reason = static_cast<uint8_t>(latch_reason);
        a->safety_override = latched ? 1 : 0;
    };
    ActuatorAck published;
    make_status(&published);
    slot->status.write(published);
    auto publish_status = [&] {   // on every change, so motiond sees a latch without waiting for its next command
        ActuatorAck a;
        make_status(&a);
        if (a.sequence != published.sequence || a.applied_left_mm_s != published.applied_left_mm_s ||
            a.safety_override != published.safety_override || a.reason != published.reason) {
            published = a;
            slot->status.write(a);
        }
    };

    while (!g_stop) {
        if (drive) {
            const uint64_t t = now_ns();
            if (last_refresh_ns == 0 || ms_of(t - last_refresh_ns) >= 20) {  // refresh even when idle: liveness for the deadman
                client_pulse(drive, PULSE_DRIVE_REFRESH, static_cast<uint32_t>(applied));
                last_refresh_ns = t;
                st_ref.begin(t);
            }
        }
        union { ControlCommand c; SafetyCommand sc; uint8_t raw[64]; } m;
        size_t n = 0;
        int h = server_receive(s, &m, sizeof m, &n, 10);
        const uint64_t now = now_ns();
        if (h == RX_PULSE) {
            int8_t code;
            uint32_t val;
            server_last_pulse(s, &code, &val);
            if (code == PULSE_SUPERVISOR) sup.pulse(now, val);
            else if (code == PULSE_COMMAND) {
                ControlCommand c;
                if (slot->cmd.read(&c) && slot_command_usable(c, consumed_seq, now, cmd_timeout_ms)) {
                    take_command(c, now);
                    publish_status();
                    st_cmd.end(now_ns());
                }
            }
        } else if (h >= 0) {
            const MsgHeader hd = *reinterpret_cast<const MsgHeader*>(&m);
            if (hd.version == PROTOCOL_VERSION && hd.type == static_cast<uint16_t>(MsgType::CONTROL_COMMAND) &&
                n == sizeof(ControlCommand)) {
                take_command(m.c, now);
                ActuatorAck a;
                make_status(&a);
                server_reply(s, h, &a, sizeof a);
                st_cmd.end(now_ns());
            } else if (hd.version == PROTOCOL_VERSION && hd.type == static_cast<uint16_t>(MsgType::SAFETY_COMMAND) &&
                       n == sizeof(SafetyCommand)) {
                if (m.sc.state == static_cast<uint8_t>(SafetyState::SAFE_STOP) && !latched) {
                    latched = true;
                    latch_reason = static_cast<SafetyReason>(m.sc.reason);
                    ++safety_stops;
                    apply(0, "safetyd", m.sc.reason);
                }
                else if (m.sc.state == static_cast<uint8_t>(SafetyState::DEGRADED) && latched && !sup.fresh(now)) {
                    // release refused: safetyd is not demonstrably alive (stays latched)
                }
                else if (m.sc.state == static_cast<uint8_t>(SafetyState::DEGRADED) && latched) {
                    latched = false;
                    latch_reason = SafetyReason::NONE;
                    timed_out = false;
                    apply(0, "reset", 0);  // stays at zero; motiond ramps up again under its own policy
                }
                Ack a;
                memset(&a, 0, sizeof a);
                a.header = make_header(MsgType::GENERIC_ACK);
                a.sequence = m.sc.sequence;
                server_reply(s, h, &a, sizeof a);
            } else {
                ++bad;
                Ack a;
                memset(&a, 0, sizeof a);
                a.header = make_header(MsgType::GENERIC_ACK);
                server_reply(s, h, &a, sizeof a);  // never leave a sender blocked
            }
        }
        if (!latched && sup.lost(now)) {
            const uint64_t gap = sup.gap_ms(now);
            latched = true;
            latch_reason = SafetyReason::SUPERVISOR_LOST;
            ++safety_stops;
            ++sup_losses;
            printf("ACT SUPERVISOR_LOST t_ms=%llu gap_ms=%llu\n", (unsigned long long)ms_of(now), (unsigned long long)gap);
            fflush(stdout);
            tele.emit(EventCode::SUPERVISOR_LOST, static_cast<uint32_t>(gap));
            apply(0, "supervisor", static_cast<uint8_t>(SafetyReason::SUPERVISOR_LOST));
        }
        if (have_cmd && !latched && !timed_out && ms_of(now - last_cmd_ns) > cmd_timeout_ms) {
            timed_out = true;
            ++timeouts;
            apply(0, "timeout", static_cast<uint8_t>(SafetyReason::ACTUATOR_TIMEOUT));
        }
        publish_status();
    }
    printf("actuatord: stopped commands=%llu safety_stops=%llu timeouts=%llu bad=%llu max_cmd_gap_ms=%llu supervisor_losses=%llu\n",
           (unsigned long long)commands, (unsigned long long)safety_stops, (unsigned long long)timeouts,
           (unsigned long long)bad, (unsigned long long)max_gap_ms, (unsigned long long)sup_losses);
    st_cmd.print("actuatord", "command");
    if (drive) st_ref.print("actuatord", "drive_refresh");
    if (drive) client_close(drive);
    server_close(s);
    return 0;
}
