// latch_test: plays a fake motiond against a running actuatord + safetyd to check the latch/release path.
//   heartbeat -> stop heartbeats (trip, actuator latched) -> reset refused without heartbeats ->
//   heartbeats resume -> reset accepted -> actuator applies commands again and safetyd does not re-trip.
// Two further modes check that a refused release is never counted as done:
//   --refused          only actuatord running: a release without supervisor pulses must be answered RELEASE_REFUSED
//   --fake-actuatord   start BEFORE safetyd, actuatord not running: this process answers safetyd's release with a refusal or a
//                      stray acknowledgement; the operator reset must be rejected until a matching GENERIC_ACK is returned
#include <pthread.h>
#include <stdio.h>
#include <string.h>

#include "svc_common.h"

using namespace edgert;

static int fails = 0;
#define CHECK(c, msg) do { if (!(c)) { printf("FAIL: %s\n", msg); ++fails; } } while (0)

static Client *g_act, *g_safe;
static uint32_t g_cycle = 0, g_seq = 0;

static void beat_for(int ms, int32_t cmd, ActuatorAck* last) {
    for (int t = 0; t < ms; t += 20) {
        client_pulse(g_safe, PULSE_HEARTBEAT, ++g_cycle);
        if (cmd >= 0) {
            ControlCommand c;
            memset(&c, 0, sizeof c);
            c.header = make_header(MsgType::CONTROL_COMMAND);
            c.sequence = ++g_seq;
            c.left_velocity_mm_s = c.right_velocity_mm_s = cmd;
            ActuatorAck a;
            memset(&a, 0, sizeof a);
            if (client_call(g_act, &c, sizeof c, &a, sizeof a, 20) == static_cast<int>(sizeof a) && last) *last = a;
        }
        sleep_ms(20);
    }
}

static OperatorResult reset() {
    OperatorCommand oc;
    memset(&oc, 0, sizeof oc);
    oc.header = make_header(MsgType::OPERATOR_COMMAND);
    oc.sequence = 1;
    oc.command = static_cast<uint8_t>(OperatorCmd::RESET);
    OperatorAck a;
    memset(&a, 0, sizeof a);
    if (client_call(g_safe, &oc, sizeof oc, &a, sizeof a, 100) != static_cast<int>(sizeof a)) return OperatorResult::UNSUPPORTED;
    return static_cast<OperatorResult>(a.result);
}

// Send one SafetyCommand to actuatord; returns the reply type (0 on failure) and checks that the sequence is echoed.
static uint16_t safety_cmd(SafetyState st) {
    SafetyCommand s;
    memset(&s, 0, sizeof s);
    s.header = make_header(MsgType::SAFETY_COMMAND);
    s.sequence = ++g_seq;
    s.state = static_cast<uint8_t>(st);
    s.reason = static_cast<uint8_t>(SafetyReason::HEARTBEAT_LOST);
    Ack a;
    memset(&a, 0, sizeof a);
    if (client_call(g_act, &s, sizeof s, &a, sizeof a, 50) != static_cast<int>(sizeof a) || a.sequence != s.sequence) return 0;
    return a.header.type;
}

static int overridden() {  // 1 if actuatord forces the speed to 0, 0 if it applies the command, -1 on no answer
    ControlCommand c;
    memset(&c, 0, sizeof c);
    c.header = make_header(MsgType::CONTROL_COMMAND);
    c.sequence = ++g_seq;
    c.left_velocity_mm_s = c.right_velocity_mm_s = 400;
    ActuatorAck a;
    memset(&a, 0, sizeof a);
    if (client_call(g_act, &c, sizeof c, &a, sizeof a, 50) != static_cast<int>(sizeof a)) return -1;
    return a.safety_override ? 1 : 0;
}

static int refused_mode() {
    g_act = connect_retry(NAME_ACTUATORD, 5000);
    if (!g_act) { printf("FAIL: actuatord not reachable\n"); return 1; }
    const uint16_t ok = static_cast<uint16_t>(MsgType::GENERIC_ACK);
    CHECK(safety_cmd(SafetyState::SAFE_STOP) == ok, "stop acknowledged");
    CHECK(overridden() == 1, "latched");
    const uint16_t r = safety_cmd(SafetyState::DEGRADED);  // no supervisor pulse was ever sent
    printf("release without supervisor pulses: reply type=0x%04x\n", r);
    CHECK(r == static_cast<uint16_t>(MsgType::RELEASE_REFUSED), "refused release is answered RELEASE_REFUSED");
    CHECK(overridden() == 1, "still latched after the refusal");
    for (uint32_t i = 1; i <= 3; ++i) { client_pulse(g_act, PULSE_SUPERVISOR, i); sleep_ms(20); }
    CHECK(safety_cmd(SafetyState::DEGRADED) == ok, "release with fresh pulses is acknowledged");
    CHECK(overridden() == 0, "released");
    return 0;
}

// Fake actuatord. g_mode: 0 = accept, 1 = refuse, 2 = stray GENERIC_ACK (sequence 0, as for an unrecognised message).
static volatile int g_mode = 0;
static Server* g_fake;
static void* fake_actuatord(void*) {
    for (;;) {
        union { SafetyCommand sc; uint8_t raw[64]; } m;
        size_t n = 0;
        const int h = server_receive(g_fake, &m, sizeof m, &n, 10);
        if (h < 0) continue;
        const bool release = n == sizeof(SafetyCommand) && m.sc.state == static_cast<uint8_t>(SafetyState::DEGRADED);
        Ack a;
        memset(&a, 0, sizeof a);
        a.header = make_header(release && g_mode == 1 ? MsgType::RELEASE_REFUSED : MsgType::GENERIC_ACK);
        a.sequence = release && g_mode == 2 ? 0 : m.sc.sequence;
        server_reply(g_fake, h, &a, sizeof a);
    }
    return nullptr;
}

static int fake_mode() {
    g_fake = server_open(NAME_ACTUATORD);
    if (!g_fake) { printf("FAIL: cannot register as actuatord\n"); return 1; }
    server_set_exit_when_idle(g_fake, false);
    pthread_t th;
    pthread_create(&th, nullptr, fake_actuatord, nullptr);
    printf("fake actuatord ready\n");
    fflush(stdout);
    g_safe = connect_retry(NAME_SAFETYD, 10000);
    if (!g_safe) { printf("FAIL: safetyd not reachable\n"); return 1; }
    beat_for(200, -1, nullptr);
    sleep_ms(200);  // no heartbeats: safetyd trips
    beat_for(100, -1, nullptr);
    g_mode = 1;
    CHECK(reset() == OperatorResult::REJECTED, "reset rejected when actuatord refuses the release");
    beat_for(100, -1, nullptr);
    g_mode = 2;
    CHECK(reset() == OperatorResult::REJECTED, "reset rejected on an acknowledgement that does not match the release");
    beat_for(100, -1, nullptr);
    g_mode = 0;
    CHECK(reset() == OperatorResult::OK, "reset accepted on a matching acknowledgement");
    return 0;
}

int main(int argc, char** argv) {
    if (argc > 1) {
        if (!strcmp(argv[1], "--refused")) refused_mode();
        else if (!strcmp(argv[1], "--fake-actuatord")) fake_mode();
        else { fprintf(stderr, "usage: latch_test [--refused | --fake-actuatord]\n"); return 2; }
        printf(fails ? "LATCH TEST: FAIL\n" : "LATCH TEST: PASS\n");
        return fails ? 1 : 0;
    }
    g_act = connect_retry(NAME_ACTUATORD, 5000);
    g_safe = connect_retry(NAME_SAFETYD, 5000);
    if (!g_act || !g_safe) { printf("FAIL: services not reachable\n"); return 1; }
    ActuatorAck a;
    memset(&a, 0, sizeof a);

    beat_for(200, 500, &a);
    CHECK(a.applied_left_mm_s == 500 && !a.safety_override, "healthy: command applied");

    sleep_ms(200);  // no heartbeats: safetyd trips and latches the actuator
    beat_for(0, 0, nullptr);
    ControlCommand c;
    memset(&c, 0, sizeof c);
    c.header = make_header(MsgType::CONTROL_COMMAND);
    c.left_velocity_mm_s = c.right_velocity_mm_s = 500;
    CHECK(client_call(g_act, &c, sizeof c, &a, sizeof a, 50) == static_cast<int>(sizeof a), "ack while latched");
    CHECK(a.safety_override == 1 && a.applied_left_mm_s == 0, "latched: speed forced to 0");

    CHECK(reset() == OperatorResult::REJECTED, "reset refused without a fresh heartbeat");
    CHECK(client_call(g_act, &c, sizeof c, &a, sizeof a, 50) == static_cast<int>(sizeof a) && a.safety_override == 1,
          "still latched after refused reset");

    beat_for(100, 0, &a);  // heartbeats are back
    CHECK(reset() == OperatorResult::OK, "reset accepted with fresh heartbeat");
    beat_for(40, 300, &a);
    CHECK(!a.safety_override && a.applied_left_mm_s == 300, "released: command applied again");
    beat_for(400, 300, &a);  // longer than the heartbeat timeout: must not re-trip
    CHECK(!a.safety_override && a.applied_left_mm_s == 300, "no re-trip after reset");

    printf(fails ? "LATCH TEST: FAIL\n" : "LATCH TEST: PASS\n");
    return fails ? 1 : 0;
}
