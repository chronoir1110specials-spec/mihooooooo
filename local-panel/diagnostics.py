import ipaddress
import json
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import yaml
from assets import tool
from nodes import profile


ECHO_URL = "https://api.ipify.org?format=json"


def proxy_egress(node):
    cfg = profile({"nodes": [{**node, "status": "运行中"}]})
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    cfg.update({"mixed-port": port, "bind-address": "127.0.0.1", "log-level": "error"})
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "client.yaml"
        path.write_text(yaml.safe_dump(cfg))
        proc = subprocess.Popen(
            [tool("mihomo"), "-d", tmp, "-f", str(path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(50):
                if proc.poll() is not None:
                    raise ValueError("本地测试内核启动失败")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.1)
            started = time.monotonic()
            reply = subprocess.run(
                [
                    "curl",
                    "-fsS",
                    "--noproxy",
                    "",
                    "--proxy",
                    f"http://127.0.0.1:{port}",
                    "--max-time",
                    "12",
                    ECHO_URL,
                ],
                capture_output=True,
                timeout=14,
            )
            if reply.returncode:
                raise ValueError("通过节点请求出口 IP 失败，请查看服务日志和公网端口")
            address = ipaddress.ip_address(json.loads(reply.stdout)["ip"])
            return str(address), round((time.monotonic() - started) * 1000)
        finally:
            proc.terminate()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def test_proxy(node):
    address, latency = proxy_egress(node)
    return f"出口 {address} · HTTPS 往返 {latency} ms"
