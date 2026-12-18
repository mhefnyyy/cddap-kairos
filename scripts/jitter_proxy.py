#!/usr/bin/env python3
"""
User-space UDP delay/jitter emulator: a fallback for machines without Linux
netem (e.g. macOS).  NOT a substitute for netem in graded results; label any
numbers produced with it as "application-level jitter emulation".

Clients talk to --listen; every datagram is forwarded to --upstream (the
server) and every reply back to its client, each one held for an
independent delay drawn uniformly from [delay - jitter, delay + jitter] ms,
matching netem's "delay 40ms 20ms" without a distribution table (uniform).
Like netem, independent per-packet delays can reorder packets.  Each client
gets its own upstream socket, so the server still sees distinct peers.
Optional --loss drops a fraction of packets in each direction.

    python scripts/jitter_proxy.py --listen 5600 --upstream 127.0.0.1:5700 \
        --delay-ms 40 --jitter-ms 20 --seed 1
"""
from __future__ import annotations

import argparse
import csv
import heapq
import itertools
import random
import selectors
import signal
import socket
import sys
import threading
import time


class JitterProxy:
    def __init__(self, listen_port, upstream, delay_ms, jitter_ms, loss=0.0, seed=None,
                 log_path=None):
        self.up = upstream
        self.delay_s, self.jitter_s, self.loss = delay_ms / 1000, jitter_ms / 1000, loss
        self.rng = random.Random(seed)
        self.front = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.front.bind(("127.0.0.1", listen_port))
        self.front.setblocking(False)
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.front, selectors.EVENT_READ, None)
        self.back = {}                       # client addr -> upstream socket
        self.queue = []                      # (due_monotonic, tiebreak, sock, data, dst)
        self.tie = itertools.count()
        self.cv = threading.Condition()
        self.running = True
        self.stats = {"up": 0, "down": 0, "dropped": 0}
        self.log = None
        if log_path:
            self.logf = open(log_path, "w", newline="")
            self.log = csv.writer(self.logf)
            self.log.writerow(["recv_wall_us", "direction", "peer", "bytes", "delay_us", "dropped"])

    def _delay(self):
        return max(0.0, self.rng.uniform(self.delay_s - self.jitter_s, self.delay_s + self.jitter_s))

    def _enqueue(self, sock, data, dst, direction, peer):
        dropped = self.loss > 0 and self.rng.random() < self.loss
        d = self._delay()
        if self.log:
            self.log.writerow([time.time_ns() // 1000, direction, f"{peer[0]}:{peer[1]}",
                               len(data), int(d * 1e6), int(dropped)])
        if dropped:
            self.stats["dropped"] += 1
            return
        self.stats[direction] += 1
        with self.cv:
            heapq.heappush(self.queue, (time.monotonic() + d, next(self.tie), sock, data, dst))
            self.cv.notify()

    def _sender(self):
        while self.running:
            with self.cv:
                while self.running and not self.queue:
                    self.cv.wait(0.1)
                if not self.running:
                    return
                wait = self.queue[0][0] - time.monotonic()
                if wait > 0:
                    self.cv.wait(wait)
                    continue
                _, _, sock, data, dst = heapq.heappop(self.queue)
            try:
                sock.sendto(data, dst)
            except OSError:
                pass

    def serve(self):
        threading.Thread(target=self._sender, daemon=True).start()
        while self.running:
            for key, _ in self.sel.select(timeout=0.1):
                sock = key.fileobj
                try:
                    data, addr = sock.recvfrom(4096)
                except OSError:
                    continue
                if sock is self.front:                       # client -> server
                    b = self.back.get(addr)
                    if b is None:
                        b = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                        b.bind(("127.0.0.1", 0))
                        b.setblocking(False)
                        self.back[addr] = b
                        self.sel.register(b, selectors.EVENT_READ, addr)
                    self._enqueue(b, data, self.up, "up", addr)
                else:                                        # server -> client
                    client = key.data
                    self._enqueue(self.front, data, client, "down", client)

    def stop(self, *_):
        self.running = False
        with self.cv:
            self.cv.notify_all()


def main(argv=None):
    p = argparse.ArgumentParser(description="UDP delay/jitter emulator (netem fallback)")
    p.add_argument("--listen", type=int, default=5600)
    p.add_argument("--upstream", default="127.0.0.1:5700")
    p.add_argument("--delay-ms", type=float, default=40.0)
    p.add_argument("--jitter-ms", type=float, default=20.0)
    p.add_argument("--loss", type=float, default=0.0, help="drop probability per packet")
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--log", default=None, help="CSV of every packet's injected delay")
    a = p.parse_args(argv)
    host, port = a.upstream.rsplit(":", 1)
    px = JitterProxy(a.listen, (host, int(port)), a.delay_ms, a.jitter_ms, a.loss, a.seed, a.log)
    signal.signal(signal.SIGTERM, px.stop)
    signal.signal(signal.SIGINT, px.stop)
    print(f"jitter proxy :{a.listen} -> {a.upstream}  delay {a.delay_ms}±{a.jitter_ms} ms "
          f"loss {a.loss}", flush=True)
    px.serve()
    if px.log:
        px.logf.close()
    print(f"jitter proxy stopped: {px.stats}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
