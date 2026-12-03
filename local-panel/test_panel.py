import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest

import yaml
from app import State
from nodes import make_node, managed_node, profile
from vault import Vault


class InventoryTest(unittest.TestCase):
    def test_master_password_lengths(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "inventory.enc"
            vault = Vault(path)
            with self.assertRaises(ValueError):
                vault.unlock("")
            self.assertFalse(path.exists())
            vault.unlock("字")
            vault.save({"sample": "preserved"})
            long_password = "a" * 1025
            for current, new in (("字", long_password), (long_password, "x")):
                vault.rekey(current, new)
                vault.lock()
                with self.assertRaises(ValueError):
                    vault.unlock(current)
                vault.unlock(new)
                self.assertEqual(vault.data, {"sample": "preserved"})
            with self.assertRaises(ValueError):
                vault.rekey("x", "")
            vault.lock()
            vault.unlock("x")

    def test_encrypted_crud(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "inventory.enc"
            state = State(Vault(path))
            state.vault.unlock("temporary master password")
            form = dict(
                name="test",
                host="localhost",
                port=22,
                user="root",
                auth="password",
                secret="server-password",
            )
            mid = state.action("save", form)
            self.assertNotIn(b"server-password", path.read_bytes())
            state.vault.lock()
            with self.assertRaises(ValueError):
                state.vault.unlock("incorrect password")
            state.vault.unlock("temporary master password")
            state.action("save", dict(form, id=mid, name="edited", secret=""))
            public = state.action("list", {})[0]
            self.assertEqual(public["name"], "edited")
            self.assertNotIn("secret", public)
            self.assertEqual(state.vault.data[mid]["secret"], form["secret"])
            with self.assertRaises(ValueError):
                state.action("save", dict(form, id=mid, host="127.0.0.1", secret=""))
            state.action("delete", {"id": mid})
            self.assertEqual(state.action("list", {}), [])


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def process(args, log):
    with log.open("wb") as output:
        p = subprocess.Popen(args, stdout=output, stderr=output)
        try:
            yield p
        finally:
            p.terminate()
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


class Observer(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"node-verified")

    def log_message(self, *args):
        pass


@unittest.skipUnless(
    os.environ.get("NODE_CONSOLE_KERNELS_DIR"), "requires sing-box and mihomo"
)
class KernelTest(unittest.TestCase):
    def test_export_through_each_protocol(self):
        kernels = Path(os.environ["NODE_CONSOLE_KERNELS_DIR"])
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            folder = Path(tmp)
            tls_port = free_port()
            subprocess.run(
                [
                    "openssl",
                    "req",
                    "-x509",
                    "-nodes",
                    "-newkey",
                    "ec",
                    "-pkeyopt",
                    "ec_paramgen_curve:P-256",
                    "-keyout",
                    str(folder / "key"),
                    "-out",
                    str(folder / "cert"),
                    "-subj",
                    "/CN=localhost",
                    "-days",
                    "1",
                ],
                capture_output=True,
                check=True,
            )
            stack.enter_context(
                process(
                    [
                        "openssl",
                        "s_server",
                        "-accept",
                        f"127.0.0.1:{tls_port}",
                        "-key",
                        str(folder / "key"),
                        "-cert",
                        str(folder / "cert"),
                        "-www",
                        "-alpn",
                        "h2,http/1.1",
                    ],
                    folder / "tls.log",
                )
            )
            observer = stack.enter_context(
                ThreadingHTTPServer(("127.0.0.1", 0), Observer)
            )
            threading.Thread(target=observer.serve_forever, daemon=True).start()
            stack.callback(observer.shutdown)
            upstream = make_node(
                {"name": "JLS fixture", "host": "127.0.0.1"},
                "hysteria2",
                free_port(),
                "localhost",
            )
            quic = upstream["config"]["inbounds"][0]
            quic["listen"] = "127.0.0.1"
            quic["tls"]["alpn"] = ["h3"]
            upstream_file = folder / "upstream.json"
            upstream_file.write_text(json.dumps(upstream["config"]))
            stack.enter_context(
                process(
                    [kernels / "sing-box", "run", "-c", upstream_file],
                    folder / "upstream.log",
                )
            )
            for proto in (
                "legacy-hysteria2",
                "legacy-vless",
                "hysteria2",
                "vless",
                "vless-ws",
                "vmess",
                "trojan",
                "shadowsocks",
                "anytls",
                "tuic",
                "mieru",
                "trusttunnel",
                "snell",
                "sudoku",
                "http",
                "socks",
                "mixed",
                "shadowquic",
            ):
                with self.subTest(protocol=proto), contextlib.ExitStack() as procs:
                    machine = {"name": "loopback", "host": "127.0.0.1", "nodes": []}
                    n = (
                        make_node(machine, proto[7:], free_port(), "localhost")
                        if proto.startswith("legacy-")
                        else managed_node(machine, proto, free_port(), "localhost")
                    )
                    n["config"].pop("external-controller-unix", None)
                    mihomo = n.get("engine") == "mihomo"
                    inbound = n["config"]["listeners" if mihomo else "inbounds"][0]
                    inbound["listen"] = "127.0.0.1"
                    if proto == "shadowquic":
                        inbound["jls-upstream"]["addr"] = (
                            f"127.0.0.1:{quic['listen_port']}"
                        )
                    if proto == "vless":
                        inbound["reality-config"]["dest"] = f"127.0.0.1:{tls_port}"
                    if proto == "legacy-vless":
                        inbound["tls"]["reality"]["handshake"] = {
                            "server": "127.0.0.1",
                            "server_port": tls_port,
                        }
                    n["status"] = "运行中"
                    machine["nodes"].append(n)
                    server_file = folder / "server.json"
                    server_file.write_text(json.dumps(n["config"]))
                    cfg = profile(machine)
                    cfg["mixed-port"] = free_port()
                    client_file = folder / "client.yaml"
                    client_file.write_text(yaml.safe_dump(cfg))
                    command = (
                        [kernels / "mihomo", "-d", folder, "-f", server_file]
                        if mihomo
                        else [kernels / "sing-box", "run", "-c", server_file]
                    )
                    procs.enter_context(process(command, folder / "server.log"))
                    procs.enter_context(
                        process(
                            [kernels / "mihomo", "-d", folder, "-f", client_file],
                            folder / "client.log",
                        )
                    )
                    for _ in range(10):
                        time.sleep(0.2)
                        result = subprocess.run(
                            [
                                "curl",
                                "-fsS",
                                "--max-time",
                                "2",
                                "--noproxy",
                                "",
                                "-x",
                                f"http://127.0.0.1:{cfg['mixed-port']}",
                                f"http://127.0.0.1:{observer.server_port}/",
                            ],
                            capture_output=True,
                        )
                        if result.returncode == 0 and result.stdout == b"node-verified":
                            break
                    else:
                        self.fail(
                            (folder / "client.log").read_text()[-2000:]
                            + (folder / "server.log").read_text()[-1200:]
                        )


if __name__ == "__main__":
    unittest.main()
