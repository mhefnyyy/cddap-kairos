#!/usr/bin/env python3
"""
UDP delay proxy for development tests on any OS (Phase 2, Member 2).

netem only exists on Linux and changes the whole interface.  This proxy sits
between the clients and the server and impairs each DIRECTION separately, so it
can also create ASYMMETRIC delay, which netem on loopback cannot easily do:

    clients --(up: delay/jitter/loss)--> proxy :5700 --> server :5600
    clients <--(down: delay/jitter/loss)-- proxy <------ server

Each client gets its own upstream socket, so the server still sees four
different client addresses.  Jitter is uniform +/- like netem's default, so
packets can be reordered.  Loss can be correlated like `netem loss P% C%`.
Deterministic with --seed.  Standard library only.

    python scripts/delay_proxy.py --listen-port 5700 --server 127.0.0.1:5600 \
        --up-delay-ms 50 --down-delay-ms 50            # symmetric 50 ms
    python scripts/delay_proxy.py --up-delay-ms 80 --down-delay-ms 50   # asymmetric
    python scripts/delay_proxy.py --up-delay-ms 40 --up-jitter-ms 20 \
        --down-delay-ms 40 --down-jitter-ms 20         # like netem delay 40ms 20ms

NOT a replacement for the graded netem runs; use it to develop and to run the
supplementary asymmetric-delay test.
"""
from __future__ import annotations

import argparse
import heapq
import random
import selectors
import signal
import socket
import sys
import time


class Direction:
    """Delay / jitter / (correlated) loss for one direction."""

    def __init__(self, rng: random.Random, delay_ms: float, jitter_ms: float,
                 loss: float, loss_corr: float):
        self.rng, self.delay, self.jitter = rng, delay_ms / 1000, jitter_ms / 1000
        self.loss, self.corr, self._last = loss, loss_corr, rng.random()
        self.sent = self.dropped = 0

    def plan(self) -> float | None:
        """Seconds to hold the packet, or None to drop it."""
        if self.loss > 0:
            # same correlation idea as netem: r = corr * last + (1 - corr) * random
            r = self.corr * self._last + (1 - self.corr) * self.rng.random()
            self._last = r
            if r < self.loss:
                self.dropped += 1
                return None
        self.sent += 1
        if self.jitter:
            return max(0.0, self.delay + self.rng.uniform(-self.jitter, self.jitter))
        return self.delay


def main(argv=None):
    p = argparse.ArgumentParser(description="UDP delay/jitter/loss proxy (dev tool)")
    p.add_argument("--listen-port", type=int, default=5700)
    p.add_argument("--server", default="127.0.0.1:5600")
    p.add_argument("--up-delay-ms", type=float, default=0.0, help="client -> server")
    p.add_argument("--up-jitter-ms", type=float, default=0.0)
    p.add_argument("--down-delay-ms", type=float, default=0.0, help="server -> client")
    p.add_argument("--down-jitter-ms", type=float, default=0.0)
    p.add_argument("--loss", type=float, default=0.0, help="loss probability per packet, e.g. 0.05")
    p.add_argument("--loss-corr", type=float, default=0.0, help="loss correlation 0..1, e.g. 0.10")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--duration-s", type=float, default=600.0)
    a = p.parse_args(argv)

    host, port = a.server.rsplit(":", 1)
    server = (host, int(port))
    rng = random.Random(a.seed)
    up = Direction(rng, a.up_delay_ms, a.up_jitter_ms, a.loss, a.loss_corr)
    down = Direction(rng, a.down_delay_ms, a.down_jitter_ms, a.loss, a.loss_corr)

    front = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    front.bind(("127.0.0.1", a.listen_port))
    front.setblocking(False)
    sel = selectors.DefaultSelector()
    sel.register(front, selectors.EVENT_READ, None)
    upstream = {}            # client addr -> socket towards the server
    queue = []               # (deliver_at, n, socket, data, dest)
    n = 0
    end = time.monotonic() + a.duration_s
    if hasattr(signal, "SIGTERM"):             # print stats when the runner stops us
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    print(f"delay_proxy :{a.listen_port} -> {a.server}  up {a.up_delay_ms}+-{a.up_jitter_ms} ms, "
          f"down {a.down_delay_ms}+-{a.down_jitter_ms} ms, loss {a.loss} corr {a.loss_corr}, "
          f"seed {a.seed}", flush=True)
    try:
        while time.monotonic() < end:
            now = time.monotonic()
            while queue and queue[0][0] <= now:
                _, _, s, data, dest = heapq.heappop(queue)
                try:
                    s.sendto(data, dest)
                except OSError:
                    pass
            timeout = min(0.05, max(0.0, queue[0][0] - now)) if queue else 0.05
            for key, _ in sel.select(timeout):
                s = key.fileobj
                try:
                    data, src = s.recvfrom(4096)
                except (BlockingIOError, ConnectionResetError, OSError):
                    continue
                if key.data is None:                 # from a client, going up
                    if src not in upstream:
                        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                        u.bind(("127.0.0.1", 0))
                        u.setblocking(False)
                        upstream[src] = u
                        sel.register(u, selectors.EVENT_READ, src)
                    hold = up.plan()
                    if hold is not None:
                        n += 1
                        heapq.heappush(queue, (time.monotonic() + hold, n, upstream[src], data, server))
                else:                                # from the server, going down
                    hold = down.plan()
                    if hold is not None:
                        n += 1
                        heapq.heappush(queue, (time.monotonic() + hold, n, front, data, key.data))
    except KeyboardInterrupt:
        pass
    finally:
        print(f"delay_proxy done: up sent={up.sent} dropped={up.dropped}, "
              f"down sent={down.sent} dropped={down.dropped}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
