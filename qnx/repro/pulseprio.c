/* pulseprio: what priority does a QNX thread have after it receives a pulse? Uses no EdgeRT code.
 *   pulseprio probe  MODE     print the receiving thread's priority after each kind of receive
 *   pulseprio starve MODE     10 ms periodic timer for 6 s; print the longest gap between wake-ups (start a load beside it)
 * MODE  asis      name_attach(NULL) channel, pulses with SIGEV_PULSE_PRIO_INHERIT   (what server_open / ticker_open / client_pulse do)
 *       explicit  same channel, pulses carry priority 60
 *       fixed     channel created with _NTO_CHF_FIXED_PRIORITY, pulses as in asis
 * The receiving thread is set to SCHED_FIFO 60 first, as safetyd does.
 * Build: qcc -Vgcc_ntoaarch64le -O2 -Wall -o pulseprio pulseprio.c */
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include <sys/siginfo.h>
#include <time.h>
#include <unistd.h>

#define WANT 60

static int g_coid, g_pulse_prio;

static void set_fifo(int p) {
    struct sched_param sp;
    memset(&sp, 0, sizeof sp);
    sp.sched_priority = p;
    int rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    if (rc) { fprintf(stderr, "set priority %d: %s\n", p, strerror(rc)); exit(1); }
}

static int my_prio(void) {   /* the priority the scheduler is using now */
    struct sched_param sp;
    int policy;
    pthread_getschedparam(pthread_self(), &policy, &sp);
    return sp.sched_curpriority;
}

static uint64_t now_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000u + t.tv_nsec / 1000000u;
}

static void* pulse_from(void* p) {
    set_fifo((int)(intptr_t)p);
    if (MsgSendPulse(g_coid, g_pulse_prio, 1, 0) == -1) perror("MsgSendPulse");
    return NULL;
}

static void* message_from(void* p) {
    set_fifo((int)(intptr_t)p);
    uint32_t m = 0x12345678, r = 0;
    if (MsgSend(g_coid, &m, sizeof m, &r, sizeof r) == -1) perror("MsgSend");
    return NULL;
}

static int receive(int chid, int timeout_ms) {
    union { struct _pulse p; char raw[64]; } u;
    if (timeout_ms) {
        uint64_t ns = (uint64_t)timeout_ms * 1000000u;
        TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, NULL, &ns, NULL);
    }
    return MsgReceive(chid, &u, sizeof u, NULL);
}

static timer_t start_timer(int period_ms) {
    struct sigevent ev;
    timer_t tid;
    SIGEV_PULSE_INIT(&ev, g_coid, g_pulse_prio, 1, 0);
    if (timer_create(CLOCK_MONOTONIC, &ev, &tid) == -1) { perror("timer_create"); exit(1); }
    struct itimerspec its;
    memset(&its, 0, sizeof its);
    its.it_value.tv_nsec = period_ms * 1000000L;
    its.it_interval = its.it_value;
    timer_settime(tid, 0, &its, NULL);
    return tid;
}

int main(int argc, char** argv) {
    if (argc != 3) { fprintf(stderr, "usage: pulseprio probe|starve asis|explicit|fixed\n"); return 2; }
    const char* mode = argv[2];
    const int fixed = !strcmp(mode, "fixed"), expl = !strcmp(mode, "explicit");
    if (!fixed && !expl && strcmp(mode, "asis")) { fprintf(stderr, "unknown mode\n"); return 2; }
    const int started_at = my_prio();

    dispatch_t* dpp = NULL;
    if (fixed) {
        int c = ChannelCreate(_NTO_CHF_FIXED_PRIORITY | _NTO_CHF_DISCONNECT | _NTO_CHF_COID_DISCONNECT | _NTO_CHF_UNBLOCK);
        if (c == -1 || !(dpp = dispatch_create_channel(c, 0))) { perror("fixed channel"); return 1; }
    }
    char name[64];
    snprintf(name, sizeof name, "edgert_pulseprio_%d", (int)getpid());
    name_attach_t* att = name_attach(dpp, name, 0);
    if (!att) { perror("name_attach"); return 1; }
    const int chid = att->chid;
    g_coid = ConnectAttach(0, 0, chid, _NTO_SIDE_CHANNEL, 0);
    if (g_coid == -1) { perror("ConnectAttach"); return 1; }
    g_pulse_prio = expl ? WANT : SIGEV_PULSE_PRIO_INHERIT;
    set_fifo(WANT);

    if (!strcmp(argv[1], "probe")) {
        pthread_t th;
        printf("probe mode=%s process_started_at=%d thread_set_to=%d now=%d\n", mode, started_at, WANT, my_prio());
        const int senders[] = {30, 50};
        for (int i = 0; i < 2; ++i) {
            set_fifo(WANT);
            pthread_create(&th, NULL, pulse_from, (void*)(intptr_t)senders[i]);
            pthread_join(th, NULL);   /* the sender is gone before we receive */
            receive(chid, 0);
            printf("  after a pulse from a thread at %d: %d\n", senders[i], my_prio());
        }
        set_fifo(WANT);
        timer_t t = start_timer(10);
        receive(chid, 0);
        printf("  after a timer pulse: %d\n", my_prio());
        timer_delete(t);
        while (receive(chid, 30) >= 0) {}
        printf("  after a following receive that timed out: %d\n", my_prio());
        set_fifo(WANT);
        pthread_create(&th, NULL, message_from, (void*)(intptr_t)30);
        int rcvid;
        while ((rcvid = receive(chid, 0)) <= 0) {}
        printf("  while serving a message from a thread at 30: %d\n", my_prio());
        MsgReply(rcvid, 0, NULL, 0);
        pthread_join(th, NULL);
        printf("  after replying to it: %d\n", my_prio());
    } else {
        timer_t t = start_timer(10);
        uint64_t start = now_ms(), last = start, worst = 0, worst_at = 0, n = 0;
        int lowest = 255;
        while (now_ms() - start < 6000) {
            receive(chid, 0);
            uint64_t now = now_ms();
            if (now - last > worst) { worst = now - last; worst_at = last - start; }
            last = now;
            ++n;
            if (my_prio() < lowest) lowest = my_prio();
        }
        timer_delete(t);
        printf("starve mode=%s lowest_prio_seen=%d longest_gap_ms=%llu gap_began_ms=%llu wakeups=%llu\n", mode, lowest,
               (unsigned long long)worst, (unsigned long long)worst_at, (unsigned long long)n);
    }
    name_detach(att, 0);
    return 0;
}
