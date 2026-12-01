import base64
import json
from urllib.parse import quote, urlencode


def share_uri(proxy):
    host = proxy["server"]
    if ":" in host:
        host = f"[{host}]"
    dest = f"{host}:{proxy['port']}"
    name = quote(proxy["name"], safe="")
    kind = proxy["type"]
    if kind == "ss":
        method = (
            base64.urlsafe_b64encode(
                (proxy["cipher"] + ":" + proxy["password"]).encode()
            )
            .decode()
            .strip("=")
        )
        return f"ss://{method}@{dest}#{name}"
    if kind == "vmess":
        obj = {
            "v": "2",
            "ps": proxy["name"],
            "add": proxy["server"],
            "port": str(proxy["port"]),
            "id": proxy["uuid"],
            "aid": "0",
            "net": proxy.get("network", "tcp"),
            "tls": "tls" if proxy.get("tls") else "",
            "sni": proxy.get("servername", host),
        }
        return "vmess://" + base64.b64encode(json.dumps(obj).encode()).decode()
    if kind not in ("trojan", "vless", "hysteria2", "anytls", "tuic"):
        raise ValueError("此协议请使用 Mihomo YAML 订阅")
    q = {"sni": proxy.get("servername") or proxy.get("sni") or proxy["server"]}
    if proxy.get("fingerprint"):
        q["pinSHA256"] = proxy["fingerprint"]
    if kind == "vless":
        ident = proxy["uuid"]
        reality = proxy.get("reality-opts")
        q.update(
            security="reality" if reality else "tls",
            type=proxy.get("network", "tcp"),
            encryption="none",
        )
        if reality:
            q.update(
                pbk=reality["public-key"],
                sid=reality["short-id"],
                flow=proxy.get("flow", ""),
                fp=proxy.get("client-fingerprint", "chrome"),
            )
        if proxy.get("ws-opts"):
            q["path"] = proxy["ws-opts"].get("path", "/")
    elif kind == "tuic":
        ident = proxy["uuid"] + ":" + quote(proxy["password"], safe="")
    else:
        ident = quote(proxy["password"], safe="")
    return f"{kind}://{ident}@{dest}?{urlencode(q)}#{name}"
