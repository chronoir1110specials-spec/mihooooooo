import base64
import datetime as dt
import ipaddress
import re
import secrets
import uuid

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, x25519
from cryptography.x509.oid import NameOID


def hostname(value):
    value = str(value).strip()
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        if len(value) > 253 or not all(
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", x)
            for x in value.split(".")
        ):
            raise ValueError("请输入 IP 地址或有效域名") from None
        return value.lower()


def port_number(value):
    try:
        port = int(str(value))
    except ValueError:
        raise ValueError("端口应为 1 至 65535 的整数") from None
    if not 1 <= port <= 65535:
        raise ValueError("端口应为 1 至 65535 的整数")
    return port


def b64url(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def tls_identity(host):
    private = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Local VPS node")])
    try:
        san = x509.IPAddress(ipaddress.ip_address(host))
    except ValueError:
        san = x509.DNSName(host)
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(private.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(hours=1))
        .not_valid_after(now + dt.timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName([san]), critical=False)
        .sign(private, hashes.SHA256())
    )
    return (
        cert.public_bytes(serialization.Encoding.PEM).decode(),
        private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
        cert.fingerprint(hashes.SHA256()).hex(),
    )


def make_node(machine, protocol, port, sni):
    port = port_number(port)
    host = machine["host"]
    base = {"type": protocol, "listen": "::", "listen_port": port}
    proxy = {
        "name": f"{machine['name']}-{protocol}-{port}",
        "server": host,
        "port": port,
        "udp": True,
    }
    if protocol == "vless":
        sni = hostname(sni)
        ident, short = str(uuid.uuid4()), secrets.token_hex(8)
        private = x25519.X25519PrivateKey.generate()
        base["users"] = [{"uuid": ident, "flow": "xtls-rprx-vision"}]
        base["tls"] = {
            "enabled": True,
            "server_name": sni,
            "reality": {
                "enabled": True,
                "handshake": {"server": sni, "server_port": 443},
                "private_key": b64url(private.private_bytes_raw()),
                "short_id": [short],
            },
        }
        proxy.update(
            {
                "type": "vless",
                "uuid": ident,
                "flow": "xtls-rprx-vision",
                "network": "tcp",
                "tls": True,
                "servername": sni,
                "client-fingerprint": "chrome",
                "reality-opts": {
                    "public-key": b64url(private.public_key().public_bytes_raw()),
                    "short-id": short,
                },
            }
        )
    elif protocol == "hysteria2":
        cert, key, fingerprint = tls_identity(host)
        password = secrets.token_urlsafe(32)
        base["users"] = [{"password": password}]
        base["tls"] = {"enabled": True, "certificate": cert, "key": key}
        proxy.update(
            {
                "type": "hysteria2",
                "password": password,
                "sni": host,
                "fingerprint": fingerprint,
            }
        )
    else:
        return mihomo_node(machine, protocol, port, sni)
    return {
        "id": uuid.uuid4().hex,
        "protocol": protocol,
        "port": port,
        "status": "待部署",
        "config": {"inbounds": [base], "outbounds": [{"type": "direct"}]},
        "proxy": proxy,
    }


class NoActiveNodes(ValueError):
    pass


def profile(machine):
    proxies = [
        n.get("activeProxy", n["proxy"])
        for n in machine["nodes"]
        if n["status"] == "运行中" and not n.get("internalExit")
    ]
    if not proxies:
        raise NoActiveNodes("暂无已部署节点")
    names = {"VPS", "DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE", "GLOBAL"}
    unique = []
    for proxy in proxies:
        original = name = proxy["name"]
        suffix = 1
        while name in names:
            suffix += 1
            name = f"{original}-{suffix}"
        names.add(name)
        unique.append(dict(proxy, name=name))
    proxies = unique
    return {
        "mixed-port": 7890,
        "allow-lan": False,
        "mode": "rule",
        "proxies": proxies,
        "proxy-groups": [
            {"name": "VPS", "type": "select", "proxies": [p["name"] for p in proxies]}
        ],
        "rules": ["MATCH,VPS"],
    }


def mihomo_node(machine, protocol, port, sni):
    host = machine["host"]
    ident = uuid.uuid4().hex
    username, password = "node", secrets.token_urlsafe(32)
    user = {"username": username, "password": password}
    listener = {"name": "entry", "type": protocol, "listen": "::", "port": port}
    proxy = {
        "name": f"{machine['name']}-{protocol}-{port}",
        "server": host,
        "port": port,
        "type": protocol,
    }
    if protocol in {"trojan", "tuic", "anytls", "trusttunnel", "vless-ws", "vmess"}:
        cert, key, fp = tls_identity(host)
        listener.update({"certificate": cert, "private-key": key})
        proxy.update({"fingerprint": fp, "sni": host})
    if protocol in {"vless-ws", "vmess"}:
        kind = "vless" if protocol == "vless-ws" else "vmess"
        uid = str(uuid.uuid4())
        listener.update({"type": kind, "users": [{"username": username, "uuid": uid}]})
        proxy.update({"type": kind, "uuid": uid, "tls": True, "servername": host})
        if protocol == "vless-ws":
            listener["ws-path"] = "/ws"
            proxy.update({"network": "ws", "ws-opts": {"path": "/ws"}})
        else:
            proxy.update({"cipher": "auto", "alterId": 0})
    elif protocol in {"http", "socks", "mixed", "trojan", "trusttunnel", "shadowquic"}:
        listener["users"] = [user]
        proxy.update(user)
        if protocol in {"socks", "mixed"}:
            proxy["type"] = "socks5"
            listener["udp"] = True
        elif protocol == "shadowquic":
            server = hostname(sni)
            listener["jls-upstream"] = {"addr": server + ":443", "sni": server}
            listener["alpn"] = proxy["alpn"] = ["h3"]
            proxy["sni"] = server
        elif protocol == "trusttunnel":
            listener["network"] = ["tcp"]
    elif protocol in {"tuic", "anytls", "mieru"}:
        uid = str(uuid.uuid4()) if protocol == "tuic" else username
        listener["users"] = {uid: password}
        proxy["password"] = password
        if protocol == "tuic":
            proxy["uuid"] = uid
            proxy["alpn"] = listener["alpn"] = ["h3"]
        elif protocol == "mieru":
            listener["transport"] = proxy["transport"] = "TCP"
            proxy["username"] = username
    elif protocol == "shadowsocks":
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        client = base64.b64encode(secrets.token_bytes(16)).decode()
        cipher = "2022-blake3-aes-128-gcm"
        listener.update(
            {
                "cipher": cipher,
                "password": key,
                "users": {username: client},
                "udp": True,
            }
        )
        proxy.update(
            {"type": "ss", "cipher": cipher, "password": f"{key}:{client}", "udp": True}
        )
    elif protocol == "snell":
        opts = {"psk": password, "version": 4, "udp": True}
        listener.update(opts)
        proxy.update(opts)
    elif protocol == "sudoku":
        opts = {"key": secrets.token_hex(32), "httpmask": {"disable": True}}
        listener.update(opts)
        proxy.update(opts)
    else:
        raise ValueError("协议暂不支持")
    return {
        "id": ident,
        "engine": "mihomo",
        "protocol": protocol,
        "port": port,
        "status": "待部署",
        "proxy": proxy,
        "config": {
            "allow-lan": True,
            "listeners": [listener],
            "rules": ["MATCH,DIRECT"],
        },
    }


def managed_node(machine, protocol, port, sni):
    """New installs share the Mihomo accounting API. Existing instances retain their core."""
    node = make_node(machine, protocol, port, sni)
    if node.get("engine") != "mihomo":
        inbound = node["config"]["inbounds"][0]
        tls = inbound["tls"]
        proxy = node["proxy"]
        entry = {"name": "entry", "type": protocol, "listen": "::", "port": port}
        if protocol == "vless":
            reality = tls["reality"]
            entry["users"] = [
                {"username": "owner", "uuid": proxy["uuid"], "flow": proxy["flow"]}
            ]
            entry["reality-config"] = {
                "dest": tls["server_name"] + ":443",
                "server-names": [tls["server_name"]],
                "private-key": reality["private_key"],
                "short-id": reality["short_id"],
            }
        else:
            entry.update(
                {
                    "certificate": tls["certificate"],
                    "private-key": tls["key"],
                    "users": {"owner": proxy["password"]},
                    "alpn": ["h3"],
                }
            )
        node["config"] = {
            "allow-lan": True,
            "listeners": [entry],
            "rules": ["MATCH,DIRECT"],
        }
        node["engine"] = "mihomo"
    node["config"]["external-controller-unix"] = (
        "/run/vps-" + node["id"][:20] + "/controller.sock"
    )
    return node
