import base64
import io
import json
import re
import shlex
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlsplit

import yaml
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec, x25519

from assets import published, download_asset
from remote import connection, run


def encode(raw):
    return base64.b64encode(raw).decode()


def warp_template(protocol, jwt, accept, via=None):
    if not accept or protocol not in ("wireguard", "masque"):
        raise ValueError("注册前须确认 Cloudflare WARP 服务条款和协议")
    url = "https://api.cloudflareclient.com/v0a4471/reg"

    def request(method, endpoint, fields, bearer=None):
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "local-vps-panel/1.0",
        }
        if jwt:
            headers["Cf-Access-Jwt-Assertion"] = jwt
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
        if via is not None:
            script = """import json,sys,urllib.request
d=json.load(sys.stdin)
r=urllib.request.Request(d['url'],data=json.dumps(d['fields']).encode(),headers=d['headers'],method=d['method'])
with urllib.request.urlopen(r,timeout=25) as res:sys.stdout.write(res.read(1048576).decode())
"""
            stdin, stdout, stderr = via.exec_command(
                "python3 -c " + shlex.quote(script), timeout=35
            )
            stdin.write(
                json.dumps(
                    {
                        "fields": fields,
                        "url": endpoint,
                        "method": method,
                        "headers": headers,
                    }
                )
            )
            stdin.channel.shutdown_write()
            raw = stdout.read(1048576)
            if stdout.channel.recv_exit_status():
                raise ValueError("远端 WARP 注册请求未成功")
            return json.loads(raw)
        req = urllib.request.Request(
            endpoint, data=json.dumps(fields).encode(), method=method, headers=headers
        )
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.load(r)

    k = x25519.X25519PrivateKey.generate()
    account = request(
        "POST",
        url,
        {
            "key": encode(k.public_key().public_bytes_raw()),
            "tos": datetime.now(timezone.utc).isoformat(),
            "type": "Linux",
            "model": "VPS",
            "locale": "en_US",
            "install_id": "",
            "fcm_token": "",
        },
    )
    private = encode(k.private_bytes_raw())
    if protocol == "masque":
        k = ec.generate_private_key(ec.SECP256R1())
        pub = encode(
            k.public_key().public_bytes(
                ser.Encoding.DER, ser.PublicFormat.SubjectPublicKeyInfo
            )
        )
        private = encode(
            k.private_bytes(
                ser.Encoding.DER,
                ser.PrivateFormat.TraditionalOpenSSL,
                ser.NoEncryption(),
            )
        )
        account = request(
            "PATCH",
            url + "/" + account["id"],
            {"key": pub, "key_type": "secp256r1", "tunnel_type": "masque"},
            account["token"],
        )
    cfg = account["config"]
    peer = cfg["peers"][0]
    endpoint = urlsplit("//" + peer["endpoint"]["v4"])
    addresses = cfg["interface"]["addresses"]
    proxy = {
        "name": "WARP",
        "type": protocol,
        "private-key": private,
        "server": endpoint.hostname,
        "port": endpoint.port or (2408 if protocol == "wireguard" else 443),
        "public-key": peer["public_key"],
        "udp": True,
        "mtu": 1280,
        "ip": addresses["v4"],
    }
    if addresses.get("v6"):
        proxy["ipv6"] = addresses["v6"]
    if protocol == "wireguard" and cfg.get("client_id"):
        proxy["reserved"] = list(base64.b64decode(cfg["client_id"]))[:3]
    if protocol == "masque":
        proxy["sni"] = (
            "zt-masque.cloudflareclient.com"
            if jwt
            else "consumer-masque.cloudflareclient.com"
        )
        if "-----BEGIN" in proxy["public-key"]:
            key = ser.load_pem_public_key(proxy["public-key"].encode())
            proxy["public-key"] = encode(
                key.public_bytes(
                    ser.Encoding.DER, ser.PublicFormat.SubjectPublicKeyInfo
                )
            )
        for name, prefix in (("ip", "32"), ("ipv6", "128")):
            if proxy.get(name) and "/" not in proxy[name]:
                proxy[name] += "/" + prefix
    return yaml.safe_dump(
        {"proxies": [proxy], "rules": ["MATCH,WARP"]}, sort_keys=False
    )


def tunnel(machine, operation, token):
    if not machine.get("pin") or not re.fullmatch(r"[a-f0-9]{32}", machine["id"]):
        raise ValueError("请先确认主机指纹")
    unit = "local-vps-tunnel-" + machine["id"] + ".service"
    dest = "/opt/local-vps-panel/tunnel-" + machine["id"]
    target = "/etc/systemd/system/" + unit
    owner = f'test "$(readlink {target})" = {dest}/{unit}'
    with connection(machine) as client:
        if operation == "status":
            return run(client, "systemctl show -p ActiveState --value " + unit)
        if operation == "remove":
            run(
                client,
                owner
                + " && systemctl disable --now "
                + unit
                + " && rm -f "
                + target
                + " && systemctl daemon-reload && rm -r "
                + dest,
            )
            return "已卸载"
        if (
            operation != "install"
            or not token
            or not re.fullmatch(r"[A-Za-z0-9_=./+-]{20,8192}", token)
        ):
            raise ValueError("请输入有效的 Tunnel Token")
        arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(run(client, "uname -m"))
        if not arch:
            raise ValueError("不支持该架构")
        tag, assets = published("cloudflare/cloudflared", "latest")
        blob = download_asset(assets, "cloudflared-linux-" + arch)
        stage = run(client, "umask 077 && mktemp -d /tmp/local-vps.XXXXXXXX")
        if not re.fullmatch(r"/tmp/local-vps\.[a-zA-Z0-9]{8}", stage):
            raise ValueError("临时目录无效")
        config = f"""[Unit]
Description=Local VPS Cloudflare Tunnel
After=network-online.target
[Service]
User=vps-tun-{machine["id"][:16]}
DynamicUser=yes
LoadCredential=token:{dest}/token
ExecStart={dest}/cloudflared tunnel --no-autoupdate run --token-file %d/token
Restart=on-failure
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
[Install]
WantedBy=multi-user.target
"""
        try:
            with client.open_sftp() as sf:
                sf.get_channel().settimeout(60)
                for name, raw in (
                    ("token", token.encode()),
                    ("cloudflared", blob),
                    (unit, config.encode()),
                ):
                    sf.putfo(io.BytesIO(raw), stage + "/" + name)
            # Exclusive directory and symlink prevent replacing unrelated or existing services.
            run(
                client,
                f"test ! -e {target} && test ! -L {target} && install -d -m0755 /opt/local-vps-panel && mkdir -m0755 {dest}",
            )
            try:
                run(
                    client,
                    f"install -m0600 {stage}/token {dest}/token && install -m0755 {stage}/cloudflared {dest}/cloudflared && install -m0644 {stage}/{unit} {dest}/{unit} && ln -s {dest}/{unit} {target} && systemctl daemon-reload && systemctl enable --now {unit} && sleep 2 && systemctl is-active --quiet {unit}",
                )
            except Exception:
                run(
                    client,
                    f"if {owner}; then systemctl disable --now {unit} || true; rm -f {target}; systemctl daemon-reload; fi; rm -r {dest}",
                )
                raise
        finally:
            run(client, "rm -rf -- " + shlex.quote(stage))
        return "已启动 " + tag
