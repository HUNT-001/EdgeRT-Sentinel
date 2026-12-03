// CPU placement for the 2-CPU guest. The control chain (motiond -> riskd, actuatord) shares one CPU, so a request does not need
// to wake the other CPU; the supervisor, the deadman model, telemetry and the sensor replay use the other. Call place_on_cpu()
// first thing in main(): threads created later inherit the mask. Host build: does nothing.
#pragma once

#include <stdio.h>
#ifdef __QNX__
#include <sys/neutrino.h>
#include <sys/syspage.h>
#endif

namespace edgert {

constexpr unsigned CPUMASK_SUPERVISION = 0x1;
constexpr unsigned CPUMASK_CONTROL = 0x2;

inline void place_on_cpu(const char* proc, unsigned mask) {
#ifdef __QNX__
    struct { int size; unsigned runmask; unsigned inherit_mask; } rm = {1, mask, mask};
    if (_syspage_ptr->num_cpu < 2 || ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET_INHERIT, &rm) == -1) {
        fprintf(stderr, "PLACEMENT proc=%s FAILED mask=0x%x (runs unpinned)\n", proc, mask);
    } else {
        fprintf(stderr, "PLACEMENT proc=%s mask=0x%x\n", proc, mask);
    }
#else
    (void)proc;
    (void)mask;
#endif
}

}  // namespace edgert
