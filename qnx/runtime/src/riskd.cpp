// riskd: stateless RACE service. One request in, one response out, fixed work per call.
// Malformed or wrong-version requests get a fail-safe response, never silence, so the
// caller's sequence check and timeout logic stay meaningful.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "edgert_placement.h"
#include "edgert_ipc.h"
#include "edgert_loopstats.h"
#include "edgert_risk_adapter.h"
#include "svc_common.h"

using namespace edgert;

int main(int argc, char** argv) {
    place_on_cpu("riskd", CPUMASK_CONTROL);
    const char* name = "edgert_riskd";
    int prio = 0;
    bool persist = false;
    for (int i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--name") && i + 1 < argc) name = argv[++i];
        else if (!strcmp(argv[i], "--prio") && i + 1 < argc) prio = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--persist")) persist = true;  // host: do not exit when clients leave
        else { fprintf(stderr, "usage: riskd [--name N] [--prio P] [--persist]\n"); return 2; }
    }
    if (set_fifo_priority(prio) != 0) { perror("riskd: set priority"); return 1; }
    Server* s = server_open(name);
    if (!s) { perror("riskd: server_open"); return 1; }
    if (persist) server_set_exit_when_idle(s, false);
    const RiskConfig cfg = default_risk_config();
    fprintf(stderr, "riskd: serving '%s' prio=%d protocol=v%u\n", name, prio, PROTOCOL_VERSION);

    install_stop_handlers();   // SIGTERM ends the loop so the timing statistics are printed (no effect on decisions)
    LoopStats st_req;
    uint64_t served = 0, rejected = 0;
    for (;;) {
        if (g_stop) break;
        RiskRequest req;
        size_t n = 0;
        int h = server_receive(s, &req, sizeof req, &n);
        if (h == RX_STOP) break;
        if (h == RX_TIMEOUT || h == RX_PULSE) continue;
        if (h < 0) { perror("riskd: receive"); server_close(s); return 1; }

        st_req.begin(now_ns());
        RiskOutput out;
        uint32_t seq = 0;
        if (n == sizeof req && req.header.type == static_cast<uint16_t>(MsgType::RISK_REQUEST) &&
            req.header.version == PROTOCOL_VERSION) {
            seq = req.sequence;
            out = risk_eval(to_risk_input(req.sensor), cfg);
        } else {
            ++rejected;
            RiskInput bad{};
            bad.obstacle_distance_mm = RISK_DIST_MAX_MM + 1;  // forces the invalid-input fail-safe
            out = risk_eval(bad, cfg);
        }
        RiskResponse rsp = make_risk_response(seq, now_ns(), out);
        if (server_reply(s, h, &rsp, sizeof rsp) != 0) perror("riskd: reply");
        ++served;
        st_req.end(now_ns());
    }
    st_req.print("riskd", "request");
    fprintf(stderr, "riskd: stopped served=%llu rejected=%llu\n", (unsigned long long)served,
            (unsigned long long)rejected);
    server_close(s);
    return 0;
}
