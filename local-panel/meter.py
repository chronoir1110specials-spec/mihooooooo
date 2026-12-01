"""Per-instance socket reader. Runs on the VPS, with no network listener."""

import http.client
import json
import os
import signal
import socket
import sys
import time


class LocalHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(3)
        self.sock.connect(self.socket_path)


def sample(path):
    conn = LocalHTTP("localhost")
    conn.socket_path = path
    try:
        conn.request("GET", "/connections")
        res = conn.getresponse()
        if res.status != 200:
            raise IOError("controller unavailable")
        return json.load(res)
    finally:
        conn.close()


def count(state, data):
    connections = {}
    totals = [data.get("uploadTotal", 0), data.get("downloadTotal", 0)]
    prev = state.get("totals", [0, 0])
    for i, n in enumerate(totals):
        state["bytes"][i] += n - prev[i] if n >= prev[i] else n
    state["totals"] = totals
    for c in data.get("connections") or []:
        name = c.get("metadata", {}).get("inboundUser")
        if not name:
            continue
        pair = [int(c.get("upload", 0)), int(c.get("download", 0))]
        old = state["active"].get(c["id"], [0, 0])
        bucket = state["users"].setdefault(name, [0, 0])
        for i in (0, 1):
            bucket[i] += max(0, pair[i] - old[i])
        connections[c["id"]] = pair
    state["active"] = connections
    state["updated"] = int(time.time())


def main():
    path, folder = sys.argv[1:]
    fname = os.path.join(folder, "traffic.json")
    try:
        with open(fname) as f:
            state = json.load(f)
    except FileNotFoundError:
        state = {"bytes": [0, 0], "users": {}, "active": {}}

    def persist():
        with open(fname + ".tmp", "w") as f:
            json.dump(state, f)
        os.replace(fname + ".tmp", fname)

    def stop(*args):
        persist()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    last = 0
    while True:
        try:
            count(state, sample(path))
            if time.monotonic() - last > 5:
                persist()
                last = time.monotonic()
        except (OSError, ValueError, http.client.HTTPException):
            pass
        time.sleep(0.5)


if __name__ == "__main__":
    main()
