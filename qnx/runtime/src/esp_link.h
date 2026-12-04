// Serial link from drive_sim to the external deadman (ESP32-S3). Non-blocking in both directions: a missing, slow or
// unplugged board must never delay drive_sim. Keepalive frames: edgert_ka.h. The board's report lines are copied to the log.
#pragma once

#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <termios.h>
#include <unistd.h>

#include "edgert_ipc.h"
#include "edgert_ka.h"

namespace edgert {

class EspLink {
public:
    // discard_old: drop what the board sent before now (otherwise an "ESP armed" of an earlier run could be read as new).
    bool open_port(const char* dev, bool discard_old) {
        fd_ = open(dev, O_RDWR | O_NONBLOCK | O_NOCTTY);
        if (fd_ < 0) return false;
        termios t;
        if (tcgetattr(fd_, &t) == 0) {   // raw 115200 8N1; a plain file or pipe in a test just stays as it is
            cfmakeraw(&t);
            cfsetispeed(&t, B115200);
            cfsetospeed(&t, B115200);
            t.c_cflag |= CLOCAL | CREAD;
            tcsetattr(fd_, TCSANOW, &t);
        }
        if (discard_old) tcflush(fd_, TCIFLUSH);
        return true;
    }
    bool is_open() const { return fd_ >= 0; }
    void keepalive(uint32_t sender_ms) {
        uint8_t f[edgert_ka::FRAME_LEN];
        edgert_ka::encode(f, ++seq_, sender_ms);
        if (write(fd_, f, sizeof f) == static_cast<ssize_t>(sizeof f)) ++sent_;
        else ++failed_;
    }
    // Print every complete line the board has sent, prefixed with this machine's clock at the time it was READ.
    void pump() {
        char in[256];
        for (int k = 0; k < 4; ++k) {
            const ssize_t n = read(fd_, in, sizeof in);
            if (n <= 0) return;
            for (ssize_t i = 0; i < n; ++i) {
                if (in[i] == '\n') {
                    line_[len_] = 0;
                    if (len_) { printf("ESPRX t_ms=%llu %s\n", (unsigned long long)(now_ns() / 1000000ULL), line_); fflush(stdout); }
                    len_ = 0;
                } else if (in[i] != '\r' && len_ < sizeof line_ - 1) {
                    line_[len_++] = in[i];
                }
            }
        }
    }
    uint64_t sent() const { return sent_; }
    uint64_t failed() const { return failed_; }
    void close_port() { if (fd_ >= 0) close(fd_); fd_ = -1; }

private:
    int fd_ = -1;
    uint32_t seq_ = 0;
    uint64_t sent_ = 0, failed_ = 0;
    char line_[320];
    size_t len_ = 0;
};

}  // namespace edgert
