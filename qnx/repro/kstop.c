/* kstop: minimal attempt to reproduce a QNX 8.0 kernel shutdown seen right after SIGSTOP. Plain QNX/POSIX C, nothing from the rest of this repository.
 *
 *   kstop VARIANT CYCLE ITERATIONS [LOAD]
 *   VARIANT (what the target process does, SCHED_FIFO 50):
 *     spin     one thread, busy loop
 *     periodic one thread: 200 us of work every 1 ms
 *     threads  four periodic threads
 *     ipc      periodic thread + a message server that a second process calls every 1 ms with a 5 ms kernel timeout (channel with _NTO_CHF_UNBLOCK)
 *   CYCLE:   cont  = SIGSTOP, wait, SIGCONT, same target again
 *            kill  = SIGSTOP, wait, SIGKILL while still stopped, start a new target
 *   LOAD:    number of busy-loop processes at priority 5 (default 2)
 * The signalling process stays at the default priority 10. Progress is printed every 500 iterations and flushed, so the last line before a crash
 * gives the iteration reached.
 * A watchdog thread at priority 63 reports "stalled iter=N step=S" if no iteration finishes for 3 s. It speaks only if the kernel still schedules and the
 * console still works: its silence in a run that stops means more than a stuck program. */
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define SRV_NAME "kstop_srv"
extern char** environ;

typedef union { struct _pulse pulse; struct { _Uint16t type; _Uint16t pad; unsigned n; } m; } kmsg_t;

static void fifo(int prio) {
    struct sched_param p;
    memset(&p, 0, sizeof p);
    p.sched_priority = prio;
    if (pthread_setschedparam(pthread_self(), SCHED_FIFO, &p)) { perror("kstop: priority"); exit(1); }
}

static unsigned long long now_us(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000ULL + t.tv_nsec / 1000;
}

static void nap_us(unsigned us) {
    struct timespec t = {us / 1000000, (long)(us % 1000000) * 1000};
    nanosleep(&t, NULL);
}

static void* periodic(void* arg) {
    (void)arg;
    for (;;) {
        unsigned long long end = now_us() + 200;
        while (now_us() < end) {}
        nap_us(1000);
    }
    return NULL;
}

static void* serve(void* arg) {
    name_attach_t* na = (name_attach_t*)arg;
    kmsg_t m;
    for (;;) {
        int id = MsgReceive(na->chid, &m, sizeof m, NULL);
        if (id == -1) continue;
        if (id == 0) {
            if (m.pulse.code == _PULSE_CODE_UNBLOCK) MsgError(m.pulse.value.sival_int, EINTR);
            else if (m.pulse.code == _PULSE_CODE_DISCONNECT) ConnectDetach(m.pulse.scoid);
            continue;
        }
        if (m.m.type == _IO_CONNECT) { MsgReply(id, 0, NULL, 0); continue; }
        MsgReply(id, 0, &m, sizeof m.m);
    }
    return NULL;
}

static int target(const char* variant) {
    pthread_t t;
    fifo(50);
    if (!strcmp(variant, "spin")) { volatile unsigned long x = 0; for (;;) ++x; }
    if (!strcmp(variant, "threads")) for (int i = 0; i < 3; ++i) pthread_create(&t, NULL, periodic, NULL);
    if (!strcmp(variant, "ipc")) {
        name_attach_t* na = name_attach(NULL, SRV_NAME, 0);
        if (!na) { perror("kstop: name_attach"); return 1; }
        pthread_create(&t, NULL, serve, na);
    }
    periodic(NULL);
    return 0;
}

static int client(void) {
    kmsg_t m, r;
    int coid = -1;
    fifo(50);
    for (unsigned n = 0;; ++n) {
        if (coid < 0) coid = name_open(SRV_NAME, 0);
        if (coid >= 0) {
            struct sigevent ev;
            uint64_t ns = 5000000ULL;
            memset(&m, 0, sizeof m);
            m.m.type = _IO_MAX + 1;
            m.m.n = n;
            SIGEV_UNBLOCK_INIT(&ev);
            TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY, &ev, &ns, NULL);
            if (MsgSend(coid, &m, sizeof m.m, &r, sizeof r.m) == -1 && errno != ETIMEDOUT && errno != EINTR) { name_close(coid); coid = -1; }
        }
        nap_us(1000);
    }
    return 0;
}

static volatile long g_iter = 0;
static volatile const char* g_step = "setup";
static pid_t g_kids[16];
static int g_nkids = 0;

static void* watchdog(void* arg) {
    (void)arg;
    fifo(63);
    long last = -1;
    for (int quiet = 0;;) {
        sleep(1);
        if (g_iter != last) { last = g_iter; quiet = 0; continue; }
        if (++quiet < 3) continue;
        printf("kstop: stalled iter=%ld step=%s\n", g_iter, (const char*)g_step);
        fflush(stdout);
        if (quiet >= 6) {
            for (int i = 0; i < g_nkids; ++i) kill(g_kids[i], SIGKILL);
            _exit(3);
        }
    }
    return NULL;
}

static pid_t start(const char* self, const char* role, const char* variant) {
    char* argv[] = {(char*)self, (char*)role, (char*)variant, NULL};
    pid_t pid;
    int rc = posix_spawn(&pid, self, NULL, NULL, argv, environ);
    if (rc) { fprintf(stderr, "kstop: spawn %s: %s\n", role, strerror(rc)); exit(1); }
    return pid;
}

int main(int argc, char** argv) {
    if (argc >= 3 && !strcmp(argv[1], "--target")) return target(argv[2]);
    if (argc >= 2 && !strcmp(argv[1], "--client")) return client();
    if (argc >= 2 && !strcmp(argv[1], "--burn")) { fifo(5); volatile unsigned long x = 0; for (;;) ++x; }
    if (argc < 4 || (strcmp(argv[1], "spin") && strcmp(argv[1], "periodic") && strcmp(argv[1], "threads") && strcmp(argv[1], "ipc")) ||
        (strcmp(argv[2], "cont") && strcmp(argv[2], "kill"))) {
        fprintf(stderr, "usage: kstop spin|periodic|threads|ipc cont|kill ITERATIONS [LOAD]\n");
        return 2;
    }
    const char* variant = argv[1];
    const int respawn = !strcmp(argv[2], "kill");
    const long iterations = atol(argv[3]);
    const int load = argc > 4 ? atoi(argv[4]) : 2;
    pid_t burners[8], cl = 0;
    pthread_t wd;
    pthread_create(&wd, NULL, watchdog, NULL);
    for (int i = 0; i < load && i < 8; ++i) g_kids[g_nkids++] = burners[i] = start(argv[0], "--burn", "-");
    if (!strcmp(variant, "ipc")) g_kids[g_nkids++] = cl = start(argv[0], "--client", "-");
    pid_t pid = start(argv[0], "--target", variant);
    const int target_slot = g_nkids++;
    g_kids[target_slot] = pid;
    srand(1);
    nap_us(200000);
    printf("kstop: start variant=%s cycle=%s iterations=%ld load=%d\n", variant, argv[2], iterations, load);
    fflush(stdout);
    for (long i = 1; i <= iterations; ++i) {
        g_iter = i;
        g_step = "run";
        nap_us(1000 + rand() % 4000);
        g_step = "sigstop";
        if (kill(pid, SIGSTOP)) { perror("kstop: SIGSTOP"); break; }
        g_step = "stopped";
        nap_us(1000 + rand() % 8000);
        g_step = "resume";
        if (respawn) {
            kill(pid, SIGKILL);
            waitpid(pid, NULL, 0);
            g_step = "spawn";
            g_kids[target_slot] = pid = start(argv[0], "--target", variant);
            nap_us(5000);
        } else if (kill(pid, SIGCONT)) { perror("kstop: SIGCONT"); break; }
        if (i % 500 == 0) { printf("kstop: progress iter=%ld\n", i); fflush(stdout); }
    }
    g_step = "cleanup";
    kill(pid, SIGKILL);
    if (cl) kill(cl, SIGKILL);
    for (int i = 0; i < load && i < 8; ++i) kill(burners[i], SIGKILL);
    while (waitpid(-1, NULL, 0) > 0) {}
    printf("kstop: done variant=%s cycle=%s iterations=%ld\n", variant, argv[2], iterations);
    return 0;
}
