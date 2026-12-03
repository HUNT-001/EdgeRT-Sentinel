// One-way actuator path (motiond -> actuatord): the command is written into a shared-memory slot and announced with a pulse,
// so motiond never blocks on actuatord. actuatord publishes its status (last consumed command, latch, applied speed) into a
// second slot that motiond reads at the start of the next cycle. Both slots are seqlocks with one writer each.
// actuatord creates the object (fresh at every start); motiond only opens it.
#pragma once

#include <atomic>
#include <fcntl.h>
#include <new>
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include "edgert_protocol.h"

namespace edgert {

constexpr const char* ACT_SHM_NAME = "/edgert_actslot";

template <class T>
struct Seqlocked {
    std::atomic<uint32_t> seq{0};   // 0 = never written; odd = a write is in progress (or its writer died inside it)
    T v;
    void write(const T& x) {
        const uint32_t s = seq.load(std::memory_order_relaxed) | 1u;
        seq.store(s, std::memory_order_relaxed);
        std::atomic_thread_fence(std::memory_order_release);
        memcpy(&v, &x, sizeof v);
        seq.store(s + 1, std::memory_order_release);
    }
    // false: never written, or no consistent copy in a few attempts. Never waits for the writer.
    bool read(T* out) const {
        for (int i = 0; i < 4; ++i) {
            const uint32_t a = seq.load(std::memory_order_acquire);
            if (a & 1u) continue;
            memcpy(out, &v, sizeof v);
            std::atomic_thread_fence(std::memory_order_acquire);
            if (seq.load(std::memory_order_relaxed) == a) return a != 0;
        }
        return false;
    }
};

struct ActSlot {
    Seqlocked<ControlCommand> cmd;     // writer: motiond
    Seqlocked<ActuatorAck> status;     // writer: actuatord
};

// May actuatord act on the command it found in the slot? Unlike a message, the slot keeps the last command after its sender has
// died, so a command older than the command timeout is refused (a resumed actuatord must not apply it).
inline bool slot_command_usable(const ControlCommand& c, uint32_t last_seq, uint64_t now_ns, uint32_t timeout_ms) {
    if (c.header.version != PROTOCOL_VERSION || c.header.type != static_cast<uint16_t>(MsgType::CONTROL_COMMAND)) return false;
    if (c.sequence == last_seq) return false;
    if (now_ns < c.monotonic_timestamp_ns) return false;
    return now_ns - c.monotonic_timestamp_ns <= static_cast<uint64_t>(timeout_ms) * 1000000ULL;
}

// create = true (actuatord): remove any old object and make a zeroed one. Returns nullptr on failure (errno set).
inline ActSlot* act_slot_map(bool create, const char* name = ACT_SHM_NAME) {
    if (create) shm_unlink(name);
    const int fd = shm_open(name, create ? (O_RDWR | O_CREAT | O_EXCL) : O_RDWR, 0600);
    if (fd < 0) return nullptr;
    if (create && ftruncate(fd, sizeof(ActSlot)) != 0) { close(fd); return nullptr; }
    void* p = mmap(nullptr, sizeof(ActSlot), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (p == MAP_FAILED) return nullptr;
    return create ? new (p) ActSlot() : static_cast<ActSlot*>(p);
}

}  // namespace edgert
