// timedcall_test: TimedCaller must return by its deadline whatever the server does, never mix up replies,
// and recover once the server answers again. Host transport: checks the logic (deadline, busy handling,
// recovery). The QNX-specific case (client stuck in REPLY state on a SIGSTOP'd server) is covered by the
// QNX freeze runs of motiond/safetyd against riskd/actuatord, not by this test.
#include <pthread.h>
#include <stdio.h>
#include <string.h>

#include "svc_common.h"

using namespace edgert;

static int fails = 0;
#define CHECK(c, msg) do { if (!(c)) { printf("FAIL: %s\n", msg); ++fails; } } while (0)

static Server* g_srv;
static volatile int g_mode = 0;  // 0 reply at once, 1 stall (reply late), 2 never reply
static volatile int g_done = 0;

static void* serve(void*) {
    while (!g_done) {
        union { Ack a; uint8_t raw[64]; } m;
        size_t n = 0;
        int h = server_receive(g_srv, &m, sizeof m, &n, 20);
        if (h < 0) continue;
        if (g_mode == 1) sleep_ms(150);
        if (g_mode == 2) continue;
        Ack r = m.a;
        r.header = make_header(MsgType::GENERIC_ACK);
        server_reply(g_srv, h, &r, sizeof r);
    }
    return nullptr;
}

static int one(TimedCaller* tc, uint32_t seq, Ack* rep, double* ms) {
    Ack q;
    memset(&q, 0, sizeof q);
    q.header = make_header(MsgType::GENERIC_ACK);
    q.sequence = seq;
    memset(rep, 0, sizeof *rep);
    const uint64_t t0 = now_ns();
    int n = tc->call(&q, sizeof q, rep, sizeof *rep, 10);
    *ms = (now_ns() - t0) / 1e6;
    return n;
}

int main() {
    g_srv = server_open("edgert_timedcall_test");
    if (!g_srv) { perror("server_open"); return 1; }
    server_set_exit_when_idle(g_srv, false);
    pthread_t th;
    pthread_create(&th, nullptr, serve, nullptr);
    Client* c = connect_retry("edgert_timedcall_test", 2000);
    if (!c) { printf("FAIL: connect\n"); return 1; }
    TimedCaller* tc = new TimedCaller(c, 0);
    Ack r;
    double ms;

    g_mode = 0;
    for (uint32_t i = 1; i <= 200; ++i) {
        int n = one(tc, i, &r, &ms);
        if (n != static_cast<int>(sizeof r) || r.sequence != i) { CHECK(false, "healthy: reply missing or mismatched"); break; }
    }

    g_mode = 1;  // server stalls 150 ms: every call must fail near its 10 ms deadline, never hang
    double worst = 0;
    int ok = 0;
    for (uint32_t i = 1000; i < 1020; ++i) {
        int n = one(tc, i, &r, &ms);
        if (ms > worst) worst = ms;
        if (n == static_cast<int>(sizeof r)) ++ok;
        else CHECK(errno == ETIMEDOUT, "stalled: errno is not ETIMEDOUT");
    }
    CHECK(worst < 40, "stalled: a call overran its deadline by far");
    CHECK(ok == 0, "stalled: a call succeeded against a stalled server");

    g_mode = 2;  // server never replies at all
    for (uint32_t i = 2000; i < 2010; ++i) {
        int n = one(tc, i, &r, &ms);
        CHECK(n == -1 && ms < 40, "dead: call did not fail by its deadline");
    }

    g_mode = 0;  // server answers again: calls recover and carry the right sequence (no stale reply mix-up)
    sleep_ms(250);
    int good = 0;
    for (uint32_t i = 3000; i < 3050; ++i) {
        int n = one(tc, i, &r, &ms);
        if (n == static_cast<int>(sizeof r)) { ++good; CHECK(r.sequence == i, "recovered: reply for another request"); }
        sleep_ms(2);
    }
    CHECK(good >= 45, "recovered: calls did not resume");

    {   // counters: one request outstanding at most, none left over, every call accounted for
        sleep_ms(300);
        const TimedCaller::Counters k = tc->counters();
        CHECK(k.in_flight == 0 && k.max_in_flight == 1, "never more than one request outstanding");
        CHECK(k.calls == k.completed + k.busy_rejected, "every call was either handed over and returned, or refused");
        CHECK(k.busy_rejected > 0 && k.timed_out > 0, "stalled server: callers gave up and later calls were refused");
    }
    g_done = 1;
    pthread_join(th, nullptr);
    server_close(g_srv);
    printf("worst stalled call %.1f ms, missed deadlines counted %llu\n", worst, (unsigned long long)tc->missed_deadlines());
    printf(fails ? "TIMEDCALL TEST: FAIL\n" : "TIMEDCALL TEST: PASS\n");
    return fails ? 1 : 0;
}
