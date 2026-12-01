import functools
import ipaddress
import time
import urllib.request
from urllib.parse import urlsplit

from nodes import hostname, port_number


@functools.lru_cache(maxsize=64)
def fetch(url, period):
    target = urlsplit(url)
    if (
        target.scheme != "https"
        or not target.hostname
        or target.username
        or target.password
    ):
        raise ValueError("客户端地址 API 需要 HTTPS 地址")
    with urllib.request.urlopen(url, timeout=8) as response:
        content = response.read(512 * 1024 + 1)
    if len(content) > 512 * 1024:
        raise ValueError("地址列表超过 512 KB")
    return content.decode()


def endpoints(manual, url, port):
    lines = manual or ""
    if url:
        lines += "\n" + fetch(url, int(time.time() // 300))
    found = {}
    for line in lines.splitlines():
        hostpart, _, label = line.strip().partition("#")
        if not hostpart:
            continue
        try:
            try:
                addr = str(ipaddress.ip_address(hostpart))
                number = port
            except ValueError:
                uri = urlsplit("//" + hostpart)
                if uri.path or uri.username or not uri.hostname:
                    continue
                addr = hostname(uri.hostname)
                number = port_number(uri.port or port)
            found[(addr, number)] = label.strip()[:60] or addr
        except ValueError:
            continue
        if len(found) >= 100:
            break
    return [{"server": h, "port": p, "label": v} for (h, p), v in found.items()]


def variants(node, proxy):
    if not node.get("endpointText") and not node.get("endpointURL"):
        return [proxy]
    try:
        choices = endpoints(
            node.get("endpointText", ""), node.get("endpointURL", ""), proxy["port"]
        )
    except (OSError, ValueError):
        choices = []
    return [
        {
            **proxy,
            "server": ep["server"],
            "port": ep["port"],
            "name": proxy["name"] + " · " + ep["label"],
        }
        for ep in choices
    ] or [proxy]
