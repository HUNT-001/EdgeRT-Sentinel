// faultinj: inject one process fault and print when, on the same monotonic clock the telemetry events use.
//   faultinj kill|stop|cont PID LABEL      ->  INJECT t_ms=<monotonic ms> action=<a> target=<LABEL> pid=<PID>
//   faultinj delay PID LABEL MS            ->  SIGSTOP now, SIGCONT after MS ms (a delayed process); prints INJECT for both
//   faultinj mark LABEL                    ->  MARK t_ms=<monotonic ms> label=<LABEL>  (timestamp of an operator step, e.g. a reset request)
// kill = SIGKILL (crash), stop = SIGSTOP (freeze), cont = SIGCONT (undo a freeze).
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "svc_common.h"

using namespace edgert;

int main(int argc, char** argv) {
    if (argc == 3 && !strcmp(argv[1], "mark")) {
        printf("MARK t_ms=%llu label=%s\n", (unsigned long long)ms_of(now_ns()), argv[2]);
        fflush(stdout);
        return 0;
    }
    if (argc == 5 && !strcmp(argv[1], "delay")) {
        const int pid = atoi(argv[2]);
        if (pid <= 1) { fprintf(stderr, "faultinj: bad pid\n"); return 2; }
        uint64_t t = ms_of(now_ns());
        int rc = kill(pid, SIGSTOP);
        printf("INJECT t_ms=%llu action=stop target=%s pid=%d rc=%d\n", (unsigned long long)t, argv[3], pid, rc);
        fflush(stdout);
        sleep_ms(static_cast<unsigned>(atoi(argv[4])));
        t = ms_of(now_ns());
        int rc2 = kill(pid, SIGCONT);
        printf("INJECT t_ms=%llu action=cont target=%s pid=%d rc=%d\n", (unsigned long long)t, argv[3], pid, rc2);
        fflush(stdout);
        return rc == 0 && rc2 == 0 ? 0 : 1;
    }
    if (argc != 4) { fprintf(stderr, "usage: faultinj kill|stop|cont PID LABEL | delay PID LABEL MS | mark LABEL\n"); return 2; }
    int sig = !strcmp(argv[1], "kill") ? SIGKILL : !strcmp(argv[1], "stop") ? SIGSTOP : !strcmp(argv[1], "cont") ? SIGCONT : 0;
    int pid = atoi(argv[2]);
    if (!sig || pid <= 1) { fprintf(stderr, "faultinj: bad action or pid\n"); return 2; }
    uint64_t t = ms_of(now_ns());
    int rc = kill(pid, sig);
    printf("INJECT t_ms=%llu action=%s target=%s pid=%d rc=%d\n", (unsigned long long)t, argv[1], argv[3], pid, rc);
    fflush(stdout);
    return rc == 0 ? 0 : 1;
}
