// REARM_PENDING support: restart detection.
// A process that finds the marker of an earlier incarnation in its state directory is a RESTART. It cannot know what the
// previous incarnation had latched, so it comes up in REARM_PENDING: output 0, and it leaves that state only through the
// operator reset path (opctl -> motiond -> safetyd -> actuatord) with all its guards. It never clears SAFE_STOP by itself.
// The marker lives in a directory the caller chooses (RAM on QNX: /dev/shmem/edgert/state); the scripts wipe it at the start of a run,
// so the first start of a run is not a restart. Without --state-dir the feature is off and nothing changes.
#pragma once

#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>

namespace edgert {

// Returns true if `<dir>/<name>.started` already existed (this process is a restart). Always (re)writes the marker.
// If the directory is not writable the answer is false (unknown is treated as first start) and *ok is set to false.
inline bool detect_restart(const char* dir, const char* name, bool* ok = nullptr) {
    char path[256];
    snprintf(path, sizeof path, "%s/%s.started", dir, name);
    struct stat st;
    const bool existed = stat(path, &st) == 0;
    FILE* f = fopen(path, "w");
    if (f) { fprintf(f, "%d\n", static_cast<int>(getpid())); fclose(f); }
    if (ok) *ok = f != nullptr;
    return existed;
}

}  // namespace edgert
