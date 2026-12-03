// Policy tests: exact transition timing, latching, ramping, watchdog, and scenario replays
// that check safety invariants on every cycle.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <string>
#include <vector>

#include <unistd.h>

#include "edgert_actslot.h"
#include "edgert_control.h"
#include "edgert_loopstats.h"
#include "edgert_rearm.h"

using namespace edgert;

static int failures = 0, checks = 0;
#define CHECK(c)                                                  \
    do {                                                          \
        ++checks;                                                 \
        if (!(c)) {                                               \
            printf("FAIL %s:%d  %s\n", __FILE__, __LINE__, #c);    \
            ++failures;                                           \
        }                                                         \
    } while (0)

static CycleInput good(uint32_t vmax = 1500, uint16_t level = RISK_LEVEL_LOW) {
    return CycleInput{true, level, vmax, 10, false, SafetyReason::NONE, false, false};
}
static CycleInput stale() { CycleInput i = good(); i.input_age_ms = 500; return i; }
static CycleInput invalid() { CycleInput i = good(); i.risk_valid = false; return i; }

static void run(Controller& c, const CycleInput& in, int n, CycleOutput* last = nullptr) {
    for (int i = 0; i < n; ++i) { CycleOutput o = c.step(in); if (last) *last = o; }
}

static void test_startup_and_ramp() {
    Controller c;
    CycleOutput o = c.step(good());
    CHECK(o.state == SafetyState::DEGRADED && o.speed_mm_s == 10);  // capped + ramped
    run(c, good(), 30, &o);
    CHECK(o.state == SafetyState::NORMAL);
    CHECK(o.speed_mm_s > 250 && o.speed_mm_s <= 1000);
    run(c, good(), 200, &o);
    CHECK(o.speed_mm_s == 1000);  // nominal, below max_safe 1500
    // Slowing is immediate, not ramped.
    o = c.step(good(300));
    CHECK(o.speed_mm_s == 300);
    // Speeding up is ramped.
    o = c.step(good(1500));
    CHECK(o.speed_mm_s == 310);
}

static void test_recovery_hysteresis_exact() {
    Controller c;
    CycleOutput o;
    for (int i = 1; i <= 24; ++i) { o = c.step(good()); CHECK(o.state == SafetyState::DEGRADED); }
    o = c.step(good());  // 25th healthy cycle
    CHECK(o.state == SafetyState::NORMAL && o.transitioned);
}

static void test_unhealthy_to_stop_exact() {
    Controller c;
    CycleOutput o;
    run(c, good(), 40, &o);
    CHECK(o.state == SafetyState::NORMAL);
    for (int i = 1; i <= 9; ++i) {
        o = c.step(stale());
        CHECK(o.state == SafetyState::DEGRADED && o.reason == SafetyReason::SENSOR_STALE);
        CHECK(o.speed_mm_s <= 250);
    }
    o = c.step(stale());  // 10th = 200 ms
    CHECK(o.state == SafetyState::SAFE_STOP && o.speed_mm_s == 0 && o.reason == SafetyReason::SENSOR_STALE);
    // Latched: healthy inputs alone never release it.
    run(c, good(), 500, &o);
    CHECK(o.state == SafetyState::SAFE_STOP && o.speed_mm_s == 0);
}

static void test_stale_status_picks_reason() {
    Controller c;
    CycleInput i = invalid();
    i.sensor_stale = true;
    CycleOutput o = c.step(i);
    CHECK(o.reason == SafetyReason::SENSOR_STALE);
    o = c.step(invalid());
    CHECK(o.reason == SafetyReason::RISK_INVALID);
}

static void test_blip_recovers_without_stop() {
    Controller c;
    CycleOutput o;
    run(c, good(), 40, &o);
    run(c, invalid(), 5, &o);
    CHECK(o.state == SafetyState::DEGRADED && o.reason == SafetyReason::RISK_INVALID);
    run(c, good(), 25, &o);
    CHECK(o.state == SafetyState::NORMAL && o.reason == SafetyReason::NONE);
    // A blip resets the unhealthy count; two 9-cycle gaps separated by one good cycle never stop us.
    run(c, stale(), 9, &o);
    run(c, good(), 1, &o);
    run(c, stale(), 9, &o);
    CHECK(o.state == SafetyState::DEGRADED);
}

static void test_age_boundary() {
    Controller c;
    CycleOutput o;
    run(c, good(), 40, &o);
    CycleInput i = good(); i.input_age_ms = 100;   // exactly the limit: healthy
    run(c, i, 30, &o);
    CHECK(o.state == SafetyState::NORMAL);
    i.input_age_ms = 101;                          // one over: unhealthy
    o = c.step(i);
    CHECK(o.state == SafetyState::DEGRADED && o.reason == SafetyReason::SENSOR_STALE);
}

static void test_degraded_obeys_max_safe() {
    Controller c;
    CycleOutput o;
    run(c, good(), 5, &o);                          // still DEGRADED, speed ramping
    CHECK(o.state == SafetyState::DEGRADED);
    o = c.step(good(5));                            // valid risk says 5 mm/s: tighter than the 250 cap
    CHECK(o.speed_mm_s == 5);
}

static void test_unhealthy_breaks_critical_streak() {
    Controller c;
    CycleOutput o;
    run(c, good(), 40, &o);
    run(c, good(200, RISK_LEVEL_CRITICAL), 4, &o);
    run(c, invalid(), 1, &o);                       // streak must restart after any unhealthy cycle
    run(c, good(200, RISK_LEVEL_CRITICAL), 4, &o);
    CHECK(o.state != SafetyState::SAFE_STOP);
}

static void test_critical_sustained() {
    Controller c;
    CycleOutput o;
    run(c, good(), 40, &o);
    run(c, good(200, RISK_LEVEL_CRITICAL), 4, &o);
    CHECK(o.state != SafetyState::SAFE_STOP);
    run(c, good(1500, RISK_LEVEL_LOW), 1, &o);       // critical streak broken
    run(c, good(200, RISK_LEVEL_CRITICAL), 4, &o);
    CHECK(o.state != SafetyState::SAFE_STOP);
    o = c.step(good(200, RISK_LEVEL_CRITICAL));      // 5th consecutive
    CHECK(o.state == SafetyState::SAFE_STOP && o.reason == SafetyReason::CRITICAL_RISK && o.speed_mm_s == 0);
}

static void test_reset_rules() {
    Controller c;
    CycleOutput o;
    run(c, stale(), 12, &o);
    CHECK(o.state == SafetyState::SAFE_STOP);
    CycleInput r = stale(); r.reset_request = true;
    o = c.step(r);                                       // reset while unhealthy: refused
    CHECK(o.state == SafetyState::SAFE_STOP);
    r = good(200, RISK_LEVEL_CRITICAL); r.reset_request = true;
    o = c.step(r);                                       // reset while critical: refused
    CHECK(o.state == SafetyState::SAFE_STOP);
    r = good(); r.reset_request = true; r.external_stop = true; r.external_reason = SafetyReason::HEARTBEAT_LOST;
    o = c.step(r);                                       // reset while safetyd still demands stop: refused
    CHECK(o.state == SafetyState::SAFE_STOP);
    r = good(); r.reset_request = true;
    o = c.step(r);                                       // accepted: back through DEGRADED, speed ramps from 0
    CHECK(o.state == SafetyState::DEGRADED && o.speed_mm_s <= 10);
}

static void test_external_stop_overrides() {
    Controller c;
    CycleOutput o;
    run(c, good(), 60, &o);
    CycleInput e = good(); e.external_stop = true; e.external_reason = SafetyReason::HEARTBEAT_LOST;
    o = c.step(e);
    CHECK(o.state == SafetyState::SAFE_STOP && o.speed_mm_s == 0 && o.reason == SafetyReason::HEARTBEAT_LOST);
}

static void test_actuator_timeout_latches() {
    Controller c;
    CycleOutput o;
    run(c, good(), 60, &o);
    CycleInput e = good(); e.external_stop = true; e.external_reason = SafetyReason::ACTUATOR_TIMEOUT;
    o = c.step(e);  // motiond raises this after consecutive actuator call failures
    CHECK(o.state == SafetyState::SAFE_STOP && o.speed_mm_s == 0 && o.reason == SafetyReason::ACTUATOR_TIMEOUT);
    run(c, good(), 100, &o);  // demand gone, but SAFE_STOP stays latched without an operator reset
    CHECK(o.state == SafetyState::SAFE_STOP && o.speed_mm_s == 0);
    CycleInput r = good(); r.reset_request = true; r.external_stop = true; r.external_reason = SafetyReason::ACTUATOR_TIMEOUT;
    o = c.step(r);  // actuator still failing: reset refused
    CHECK(o.state == SafetyState::SAFE_STOP);
}

static const uint64_t MS = 1000000ULL;

static void test_monitor() {
    {
        SafetyMonitor m(0);
        CHECK(!m.evaluate(400 * MS));   // within startup grace
        CHECK(m.evaluate(501 * MS));    // never heard from motiond
    }
    {
        SafetyMonitor m(0);
        uint64_t t = 0;
        for (uint32_t k = 1; k <= 100; ++k) { t += 20 * MS; m.heartbeat(t, k); CHECK(!m.evaluate(t)); }
        CHECK(!m.evaluate(t + 60 * MS));  // exactly at the limit: still ok
        CHECK(m.evaluate(t + 61 * MS));   // beyond: trip
        m.heartbeat(t + 80 * MS, 101);    // late heartbeat does not un-trip
        CHECK(m.tripped());
        m.reset(t + 100 * MS);
        CHECK(!m.tripped());
    }
    {
        SafetyMonitor m(0);                // pulses keep coming but the counter is frozen
        m.heartbeat(20 * MS, 7);
        m.heartbeat(40 * MS, 7);
        CHECK(m.evaluate(41 * MS));
    }
}

static void test_supervisor() {
    static_assert(static_cast<uint8_t>(SafetyReason::SUPERVISOR_LOST) == 9, "wire value");
    {
        SupervisorWatch w(0);
        CHECK(!w.lost(1999 * MS) && !w.fresh(1999 * MS));  // never seen, within grace: not lost, not fresh
        CHECK(w.lost(2001 * MS));                          // safetyd never came: lost after the grace
    }
    {
        SupervisorWatch w(0);
        uint64_t t = 0;
        for (uint32_t k = 1; k <= 50; ++k) { t += 20 * MS; w.pulse(t, k); CHECK(w.fresh(t) && !w.lost(t)); }
        CHECK(!w.lost(t + 100 * MS));                      // exactly at the limit: ok
        CHECK(w.lost(t + 101 * MS) && !w.fresh(t + 101 * MS));
        CHECK(w.gap_ms(t + 130 * MS) == 130);
        w.pulse(t + 150 * MS, 51);                         // safetyd restarted/recovered: fresh again
        CHECK(w.fresh(t + 150 * MS));
    }
    {
        SupervisorWatch w(0);                              // pulses keep coming but the counter is frozen
        w.pulse(20 * MS, 7);
        w.pulse(60 * MS, 7);
        w.pulse(100 * MS, 7);
        CHECK(w.lost(121 * MS));                           // only the first pulse counted
    }
    {
        SupervisorConfig c; c.timeout_ms = 40; c.startup_grace_ms = 100;
        SupervisorWatch w(0, c);
        CHECK(w.lost(101 * MS));
        w.pulse(110 * MS, 1);
        CHECK(!w.lost(150 * MS) && w.lost(151 * MS));
    }
}

static void test_drive_deadman() {
    {
        DriveDeadman d;
        CHECK(d.expired(0) && d.output(5000 * MS) == 0);       // never refreshed: output 0
        d.refresh(1000 * MS, 700);
        CHECK(!d.expired(1000 * MS) && d.output(1000 * MS) == 700);
        CHECK(d.output(1100 * MS) == 700);                     // exactly at the limit: still follows
        CHECK(d.expired(1101 * MS) && d.output(1101 * MS) == 0);  // no refresh for > 100 ms: forced to 0
        CHECK(d.age_ms(1130 * MS) == 130);
        d.refresh(1200 * MS, 300);                             // refresh resumes: follows again
        CHECK(d.output(1250 * MS) == 300);
    }
    {
        DriveDeadman d;                                        // a refresh carrying 0 keeps the drive alive at 0
        d.refresh(0, 0);
        CHECK(!d.expired(50 * MS) && d.output(50 * MS) == 0);
        DriveDeadmanConfig c; c.timeout_ms = 40;
        DriveDeadman e(c);
        e.refresh(0, -250);                                    // negative speeds (reverse) pass through
        CHECK(e.output(40 * MS) == -250 && e.output(41 * MS) == 0);
    }
}


// REARM_PENDING (item 9): a restarted process comes up stopped and cannot clear it by itself.
static void test_rearm_pending() {
    ControllerConfig rc; rc.start_rearm_pending = true;
    {   // a restarted motiond: stopped, speed 0, with healthy inputs for as long as you like and no reset it never leaves
        Controller c(rc);
        CycleOutput o;
        CHECK(c.state() == SafetyState::REARM_PENDING);
        run(c, good(), 500, &o);
        CHECK(o.state == SafetyState::REARM_PENDING && o.speed_mm_s == 0 && o.reason == SafetyReason::REARM_PENDING);
    }
    {   // the guarded release: operator reset AND 25 healthy cycles AND healthy now AND not critical AND no external stop
        Controller c(rc);
        CycleOutput o;
        run(c, good(), 23, &o);
        CycleInput r = good(); r.reset_request = true;
        o = c.step(r);                                   // 24th healthy cycle: reset refused (has not watched the inputs long enough)
        CHECK(o.state == SafetyState::REARM_PENDING);
        r = stale(); r.reset_request = true;
        o = c.step(r);                                   // unhealthy input: refused, and the healthy count restarts
        CHECK(o.state == SafetyState::REARM_PENDING);
        run(c, good(), 24, &o);
        r = good(200, RISK_LEVEL_CRITICAL); r.reset_request = true;
        o = c.step(r);                                   // critical: refused
        CHECK(o.state == SafetyState::REARM_PENDING);
        run(c, good(), 25, &o);
        r = good(); r.reset_request = true; r.external_stop = true; r.external_reason = SafetyReason::HEARTBEAT_LOST;
        o = c.step(r);                                   // safetyd still demands a stop: the external stop wins, state becomes SAFE_STOP
        CHECK(o.state == SafetyState::SAFE_STOP && o.reason == SafetyReason::HEARTBEAT_LOST);
    }
    {
        Controller c(rc);
        CycleOutput o;
        run(c, good(), 24, &o);
        CycleInput r = good(); r.reset_request = true;
        o = c.step(r);                                   // 25 healthy cycles seen, reset requested: accepted -> DEGRADED, speed ramps from 0
        CHECK(o.state == SafetyState::DEGRADED && o.reason == SafetyReason::NONE && o.speed_mm_s <= 10);
    }
    {   // an external stop in REARM_PENDING escalates to SAFE_STOP with the real reason
        Controller c(rc);
        CycleInput x = good(); x.external_stop = true; x.external_reason = SafetyReason::ACTUATOR_TIMEOUT;
        CycleOutput o = c.step(x);
        CHECK(o.state == SafetyState::SAFE_STOP && o.reason == SafetyReason::ACTUATOR_TIMEOUT);
    }
    {   // default behaviour is unchanged: a normal power-up is DEGRADED and needs no reset
        Controller c;
        CHECK(c.state() == SafetyState::DEGRADED);
    }
    {   // safetyd side: a restarted monitor starts tripped and is cleared only by reset()
        SafetyMonitor m(0);
        m.trip_now();
        CHECK(m.tripped() && m.evaluate(1 * MS));
        m.heartbeat(2 * MS, 1); m.heartbeat(22 * MS, 2);
        CHECK(m.evaluate(25 * MS));                      // fresh heartbeats alone do not clear it
        m.reset(30 * MS);
        CHECK(!m.tripped());
    }
    {   // restart detection by marker file
        char dir[] = "/tmp/edgert_rearm_XXXXXX";
        CHECK(mkdtemp(dir) != nullptr);
        bool ok = false;
        CHECK(!detect_restart(dir, "actuatord", &ok) && ok);     // first start
        CHECK(detect_restart(dir, "actuatord", &ok) && ok);      // second start: a restart
        CHECK(!detect_restart(dir, "safetyd", &ok));             // another process has its own marker
        ok = true;
        CHECK(!detect_restart("/nonexistent_edgert_dir", "x", &ok) && !ok);  // unwritable: unknown, reported
        char cmd[96]; snprintf(cmd, sizeof cmd, "rm -rf %s", dir);
        if (system(cmd) != 0) printf("note: could not remove %s\n", dir);
    }
}

// Timing statistics (item 10): period, jitter and execution time from known timestamps.
static bool near(double a, double b, double tol) { return a > b - tol && a < b + tol; }
static void test_loopstats() {
    LoopStats s;
    CHECK(s.activations() == 0 && s.exec_max_ns() == 0 && s.period_sd_ns() == 0);
    s.begin(100 * MS); s.end(103 * MS);            // activation 1: 3 ms
    s.begin(120 * MS); s.end(121 * MS);            // period 20 ms, exec 1 ms
    s.begin(140 * MS); s.end(145 * MS);            // period 20 ms, exec 5 ms
    s.begin(161 * MS); s.end(162 * MS);            // period 21 ms, exec 1 ms
    CHECK(s.activations() == 4);
    CHECK(near(s.period_min_ns(), 20e6, 1) && near(s.period_max_ns(), 21e6, 1));
    CHECK(near(s.period_mean_ns(), 61e6 / 3.0, 1));
    CHECK(near(s.period_sd_ns(), 0.5773502e6, 1e3));   // sample standard deviation of {20, 20, 21} ms
    CHECK(near(s.jitter_max_ns(), 21e6 - 61e6 / 3.0, 1e3));
    CHECK(near(s.exec_max_ns(), 5e6, 1) && near(s.exec_mean_ns(), 2.5e6, 1));
    CHECK(s.exec_quantile_us(0.5) == 1000 && s.exec_quantile_us(0.99) == 5000 && s.exec_quantile_us(1.0) == 5000);  // exec {3,1,5,1} ms
    LoopStats big; big.begin(MS); big.end(26 * MS);       // beyond the histogram: overflow bin
    CHECK(big.exec_quantile_us(0.5) == LoopStats::BINS && near(big.exec_max_ns(), 25e6, 1));
    LoopStats one; one.begin(5 * MS); one.end(6 * MS);   // a single activation has no period
    CHECK(one.activations() == 1 && one.period_mean_ns() == 0 && one.jitter_max_ns() == 0 && near(one.exec_max_ns(), 1e6, 1));
}

// ---- scenario replay with invariants ------------------------------------------------------------

struct Fr { long t_ms, flags, age, level, vmax, status; };

static bool load(const char* path, std::vector<Fr>& out) {
    FILE* f = fopen(path, "r");
    if (!f) return false;
    char line[512];
    if (!fgets(line, sizeof line, f)) { fclose(f); return false; }
    while (fgets(line, sizeof line, f)) {
        long v[14]; char* p = line;
        for (int i = 0; i < 14; ++i) { char* e; v[i] = strtol(p, &e, 10); p = (*e == ',') ? e + 1 : e; }
        out.push_back(Fr{v[1], v[2], v[6], v[9], v[12], v[13]});
    }
    fclose(f);
    return !out.empty();
}

struct Result { SafetyState final_state; SafetyReason reason; uint32_t final_speed; long stop_t_ms; bool saw_degraded; bool violated; };

static Result replay(const std::vector<Fr>& fr, long duration_ms) {
    Controller c;
    Result r{SafetyState::DEGRADED, SafetyReason::NONE, 0, -1, false, false};
    size_t idx = 0;
    bool have = false;
    Fr cur{};
    for (long t = 0; t <= duration_ms; t += 20) {
        while (idx < fr.size() && fr[idx].t_ms <= t) { cur = fr[idx++]; have = true; }
        CycleInput in{};
        in.risk_valid = have && cur.status == RISK_VALID;
        in.risk_level = have ? static_cast<uint16_t>(cur.level) : static_cast<uint16_t>(RISK_LEVEL_INVALID);
        in.max_safe_speed_mm_s = have ? static_cast<uint32_t>(cur.vmax) : 0;
        in.sensor_stale = have && cur.status == RISK_STALE_SENSOR;
        in.input_age_ms = have ? static_cast<uint32_t>(cur.age + (t - cur.t_ms)) : 65535;
        CycleOutput o = c.step(in);
        // Invariants that must hold on every single cycle, whatever the scenario:
        if (o.state == SafetyState::SAFE_STOP && o.speed_mm_s != 0) r.violated = true;
        if (o.state == SafetyState::DEGRADED && o.speed_mm_s > 250) r.violated = true;
        if (in.risk_valid && o.speed_mm_s > in.max_safe_speed_mm_s) r.violated = true;
        if (o.speed_mm_s > 1000) r.violated = true;
        if (o.state == SafetyState::DEGRADED) r.saw_degraded = true;
        if (o.state == SafetyState::SAFE_STOP && r.stop_t_ms < 0) r.stop_t_ms = t;
        r.final_state = o.state; r.reason = o.reason; r.final_speed = o.speed_mm_s;
    }
    return r;
}

static void scenario(const char* dir, const char* name, long duration_ms, void (*expect)(const Result&)) {
    std::vector<Fr> fr;
    std::string p = std::string(dir) + "/" + name + ".csv";
    if (!load(p.c_str(), fr)) { printf("FAIL cannot load %s\n", p.c_str()); ++failures; return; }
    Result r = replay(fr, duration_ms);
    CHECK(!r.violated);
    expect(r);
}

static void test_actuator_slot() {
    const uint64_t MS = 1000000ULL;
    char name[64];
    snprintf(name, sizeof name, "/edgert_test_actslot_%d", static_cast<int>(getpid()));
    CHECK(act_slot_map(false, name) == nullptr);                      // only the creator makes it
    ActSlot* a = act_slot_map(true, name);
    ActSlot* m = act_slot_map(false, name);                           // a second mapping, as motiond has
    CHECK(a && m);
    if (!a || !m) return;
    ControlCommand c, got;
    memset(&c, 0, sizeof c);
    CHECK(!a->cmd.read(&got));                                        // never written
    c.header = make_header(MsgType::CONTROL_COMMAND);
    c.sequence = 7;
    c.monotonic_timestamp_ns = 1000 * MS;
    c.left_velocity_mm_s = c.right_velocity_mm_s = 400;
    m->cmd.write(c);
    CHECK(a->cmd.read(&got) && got.sequence == 7 && got.left_velocity_mm_s == 400);
    CHECK(slot_command_usable(got, 6, 1001 * MS, 100));
    CHECK(!slot_command_usable(got, 7, 1001 * MS, 100));              // already consumed
    CHECK(slot_command_usable(got, 6, 1100 * MS, 100));               // exactly at the timeout
    CHECK(!slot_command_usable(got, 6, 1101 * MS, 100));              // too old: its sender may be dead
    CHECK(!slot_command_usable(got, 6, 999 * MS, 100));               // from the future
    got.header.version = PROTOCOL_VERSION + 1;
    CHECK(!slot_command_usable(got, 6, 1001 * MS, 100));
    m->cmd.seq.store(m->cmd.seq.load() | 1u);                         // writer died inside a write
    CHECK(!a->cmd.read(&got));
    m->cmd.write(c);                                                  // the next complete write makes it readable again
    CHECK(a->cmd.read(&got) && got.sequence == 7);
    ActSlot* fresh = act_slot_map(true, name);                        // a restarted actuatord starts from an empty slot
    CHECK(fresh && !fresh->cmd.read(&got));
    shm_unlink(name);
}

int main(int argc, char** argv) {
    test_startup_and_ramp();
    test_recovery_hysteresis_exact();
    test_unhealthy_to_stop_exact();
    test_stale_status_picks_reason();
    test_blip_recovers_without_stop();
    test_age_boundary();
    test_degraded_obeys_max_safe();
    test_unhealthy_breaks_critical_streak();
    test_critical_sustained();
    test_reset_rules();
    test_external_stop_overrides();
    test_actuator_timeout_latches();
    test_monitor();
    test_supervisor();
    test_drive_deadman();
    test_rearm_pending();
    test_loopstats();
    test_actuator_slot();

    if (argc > 1) {
        const char* d = argv[1];
        scenario(d, "approach_stop", 8000, [](const Result& r) {
            CHECK(r.final_speed == 0);  // ends stopped, by policy or by the scenario itself
        });
        scenario(d, "sudden_obstacle", 3000, [](const Result& r) {
            CHECK(r.final_state == SafetyState::SAFE_STOP && r.reason == SafetyReason::CRITICAL_RISK);
            CHECK(r.stop_t_ms >= 1020 && r.stop_t_ms <= 1020 + 5 * 20 + 20);  // within ~5 cycles of the obstacle
        });
        scenario(d, "sensor_stale", 4000, [](const Result& r) {
            CHECK(r.final_state == SafetyState::SAFE_STOP && r.final_speed == 0);
            CHECK(r.reason == SafetyReason::SENSOR_STALE);                    // reason must say why, not just "invalid"
            CHECK(r.stop_t_ms >= 1500 && r.stop_t_ms <= 1500 + 12 * 20);      // 200 ms after data goes stale
        });
        scenario(d, "low_confidence", 4000, [](const Result& r) {
            CHECK(r.final_state == SafetyState::SAFE_STOP && r.final_speed == 0);   // 1 s of rejected frames is a stop
            CHECK(r.reason == SafetyReason::RISK_INVALID);                        // risk core rejects: not "stale"
            CHECK(r.stop_t_ms >= 1500 && r.stop_t_ms <= 1500 + 12 * 20);
        });
        scenario(d, "dropout_recovery", 4000, [](const Result& r) {
            CHECK(r.final_state == SafetyState::SAFE_STOP);                    // 600 ms silence is a stop
            CHECK(r.stop_t_ms >= 1000 && r.stop_t_ms <= 1000 + 100 + 10 * 20 + 20);
        });
        scenario(d, "invalid_frame", 2000, [](const Result& r) {
            CHECK(r.saw_degraded);
            CHECK(r.final_state == SafetyState::NORMAL && r.stop_t_ms < 0);    // 100 ms blip: degrade, recover, never stop
        });
    }
    printf("CONTROL TEST: %s (%d checks)\n", failures ? "FAIL" : "PASS", checks);
    return failures ? 1 : 0;
}
