import base64
import copy
import hashlib
import json
import os
import re
import secrets
import subprocess
import time
import uuid
from pathlib import Path

import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization

from endpoints import endpoints
from operations import service
from assets import compile_rules, download_asset, geotags, published, tool
from cloud import warp_template, tunnel
from nodes import hostname
from policies import (
    grant,
    credentials,
    desired,
    event,
    inventory,
    listing,
    now,
    set_user,
    workspace,
)
from remote import apply_config, connection

ACTIONS = {
    "overview",
    "user-save",
    "user-delete",
    "user-rotate",
    "user-link",
    "user-reset",
    "template-save",
    "template-delete",
    "cert-import",
    "cert-save",
    "cert-issue",
    "cert-delete",
    "channel-save",
    "channel-delete",
    "channel-test",
    "rules-save",
    "rules-delete",
    "rules-compile",
    "geo-update",
    "geo-search",
    "endpoint-test",
    "theme-fetch",
    "theme-save",
    "keygen",
    "reorder",
    "warp",
    "tunnel",
    "schedule-save",
    "schedule-delete",
    "schedule-run",
    "cleanup",
    "preferences",
    "sync",
    "collect",
    "catalog",
    "events-clear",
    "compact",
}


def short_name(data):
    value = str(data.get("name", "")).strip()
    if not 1 <= len(value) <= 100:
        raise ValueError("请输入名称（最多 100 个字符）")
    return value


def parse_certificate(pem, key):
    cert = x509.load_pem_x509_certificate(pem.encode())
    priv = serialization.load_pem_private_key(key.encode(), password=None)

    def public(k):
        return k.public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )

    if public(priv.public_key()) != public(cert.public_key()):
        raise ValueError("证书与私钥不匹配")
    return {
        "pem": pem,
        "key": key,
        "fingerprint": cert.fingerprint(hashes.SHA256()).hex(),
        "expires": cert.not_valid_after_utc.isoformat(timespec="seconds"),
    }


PROVIDERS = {
    "cloudflare": {"CF_DNS_API_TOKEN", "CF_ZONE_API_TOKEN"},
    "alidns": {"ALICLOUD_ACCESS_KEY", "ALICLOUD_SECRET_KEY"},
    "dnspod": {"DNSPOD_API_KEY"},
    "http": set(),
}


def issue(cert, root, scheduled=False):
    executable = tool("lego")
    if not executable:
        raise ValueError("签发证书需要本机安装 lego ACME 客户端")
    folder = root / "acme" / cert["id"]
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    env = {**os.environ, **cert["credentials"]}
    host = cert["domain"]
    cmd = [
        executable,
        "--accept-tos",
        "--email",
        cert["email"],
        "--path",
        str(folder),
        "--domains",
        host,
    ]
    cmd += (
        ["--http", "--http.port", cert.get("httpListen", ":80")]
        if cert["provider"] == "http"
        else ["--dns", cert["provider"]]
    )
    if cert.get("staging"):
        cmd += ["--server", "https://acme-staging-v02.api.letsencrypt.org/directory"]
    name = host.replace("*", "_")
    prefix = folder / "certificates" / name
    if Path(str(prefix) + ".crt").exists():
        cmd += ["renew", "--days", "30"]
        if not scheduled:
            cmd += ["--no-random-sleep"]
    else:
        cmd += ["run"]
    result = subprocess.run(
        cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=540
    )
    if result.returncode:
        raise ValueError("ACME 签发未完成，请核对域名、DNS 授权或 HTTP-01 可达性")
    cert.update(
        parse_certificate(
            Path(str(prefix) + ".crt").read_text(),
            Path(str(prefix) + ".key").read_text(),
        )
    )


def notify(channel, title, message):
    import apprise

    sender = apprise.Apprise()
    if not sender.add(channel["url"]) or not sender.notify(title=title, body=message):
        raise ValueError("通知发送失败，请核对渠道地址")


def merge_into(base, patch):
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merge_into(base[key], value)
        else:
            base[key] = copy.deepcopy(value)


def override(raw, blocked):
    if not raw:
        return {}
    patch = yaml.safe_load(raw)
    if not isinstance(patch, dict) or set(patch) & blocked:
        raise ValueError("高级 YAML 应为映射，不能覆盖实例身份或认证凭据")
    return patch


def route_via(config, target):
    out = copy.deepcopy(target.get("activeProxy", target["proxy"]))
    out["name"] = "VPS-EXIT"
    config.setdefault("proxies", []).append(out)
    config["rules"] = [*config.get("rules", [])[:-1], "MATCH,VPS-EXIT"]


def template_config(records, machine, node):
    settings = workspace(records)
    config, granted = desired(records, machine, node)
    if node.get("engine") == "mihomo":
        inbound = config["listeners"][0]
        merge_into(
            inbound,
            override(
                node.get("extraServer", ""),
                {
                    "name",
                    "listen",
                    "port",
                    "type",
                    "users",
                    "password",
                    "psk",
                    "key",
                    "private-key",
                    "certificate",
                },
            ),
        )
    template = settings["templates"].get(node.get("serverTemplate"))
    if template:
        if node.get("engine") != "mihomo":
            raise ValueError("服务端模板需要 Mihomo 实例")
        patch = yaml.safe_load(template["body"])
        config.update(copy.deepcopy(patch))
    cert = settings["certs"].get(node.get("certificate"))
    if cert:
        if not cert.get("pem"):
            raise ValueError("绑定证书尚未签发")
        if node.get("engine") == "mihomo":
            listener = config["listeners"][0]
            if "certificate" not in listener:
                raise ValueError("此协议未使用 TLS 证书")
            listener.update({"certificate": cert["pem"], "private-key": cert["key"]})
        else:
            tls = config["inbounds"][0]["tls"]
            if "certificate" not in tls:
                raise ValueError("此协议未使用 TLS 证书")
            tls.update(certificate=cert["pem"], key=cert["key"])
    target = node.get("exitNode")
    if target:
        for m in inventory(records):
            for n in m["nodes"]:
                if n["id"] == target:
                    if n["status"] != "运行中" or node.get("engine") != "mihomo":
                        raise ValueError("落地未运行或入口内核不支持")
                    route_via(config, n)
                    break
            else:
                continue
            break
        else:
            raise ValueError("落地节点已不存在")
    return config, granted


def sync_machine(records, machine, save, only=None):
    if not machine["pin"]:
        raise ValueError("请先核对 SSH 主机指纹")
    with connection(machine) as client:
        for n in machine["nodes"]:
            if only and n["id"] != only:
                continue
            if (
                n["status"] not in {"运行中", "已停止", "已停用"}
                or n.get("hostPin") != machine["pin"]
            ):
                continue
            config, granted = template_config(records, machine, n)
            digest = hashlib.sha256(
                json.dumps(config, sort_keys=True).encode()
            ).hexdigest()
            if digest == n.get("appliedDigest"):
                continue
            apply_config(client, n, config)
            n["appliedUsers"], n["appliedDigest"] = granted, digest
            cert = workspace(records)["certs"].get(n.get("certificate"))
            if cert:
                n["proxy"]["fingerprint"] = cert["fingerprint"]
            n.pop("activeProxy", None)
            if n["protocol"] in {"snell", "sudoku"} and granted:
                n["activeProxy"] = grant(
                    n,
                    workspace(records)["users"][granted[0]],
                    copy.deepcopy(n["config"]),
                )
            n["checked"] = now()
            save(records)


def collect(records, m):
    settings = workspace(records)
    with connection(m) as client, client.open_sftp() as sftp:
        sftp.get_channel().settimeout(8)
        for n in m["nodes"]:
            if n.get("hostPin") != m["pin"] or n["status"] in {"待部署", "待复核"}:
                continue
            live = service(client, n, "inspect")
            if live == "active":
                n["status"] = "运行中"
            elif live == "inactive" and n["status"] != "已停用":
                n["status"] = "已停止"
            elif live == "failed":
                n["status"] = "故障"
            n["checked"] = now()
            if n.get("engine") != "mihomo":
                continue
            try:
                with sftp.open(
                    "/var/lib/vps-" + n["id"][:20] + "-meter/traffic.json"
                ) as f:
                    raw = json.load(f)
            except FileNotFoundError:
                continue
            updated = int(raw["updated"])
            if updated <= n.get("lastSample", 0):
                continue
            n["lastSample"] = updated
            n["bytes"] = raw["bytes"]
            settings["samples"].append(
                {
                    "at": updated,
                    "machine": m["name"],
                    "node": n["id"],
                    "name": n["proxy"]["name"],
                    "users": {},
                    "up": raw["bytes"][0],
                    "down": raw["bytes"][1],
                }
            )
            for u in settings["users"].values():
                name, _, uid, _ = credentials(u, n)
                names = [name, uid]
                count = sum(sum(raw["users"].get(k, [0, 0])) for k in names)
                counters = u.setdefault("counters", {})
                if n["protocol"] in {"snell", "sudoku"}:
                    count = sum(raw["bytes"])
                    if u["id"] not in n.get("appliedUsers", []):
                        counters[n["id"]] = count
                        continue
                prev = counters.get(n["id"], 0)
                u["usage"][n["id"]] = u["usage"].get(n["id"], 0) + (
                    count - prev if count >= prev else count
                )
                counters[n["id"]] = count
            settings["samples"][-1]["users"] = {
                u["id"]: {
                    "node": u["usage"].get(n["id"], 0),
                    "total": sum(u["usage"].values()),
                }
                for u in settings["users"].values()
                if n["id"] in u["usage"]
            }
    del settings["samples"][:-5000]


def access_record(settings, group, key):
    obj = settings[group].get(key)
    if obj is None:
        raise ValueError("记录不存在，请刷新页面")
    return obj


def control(action, data, records, vault):
    s = workspace(records)
    key = str(data.get("key", ""))
    if key and not re.fullmatch(r"[0-9a-f]{32}", key):
        raise ValueError("记录编号无效")
    for group in ("rules", "geo", "schedules"):
        s.setdefault(group, {})
    if action == "geo-search":
        q = str(data.get("query", "")).lower()
        return [
            t
            for t in s["geo"].get(data.get("kind", "geoip"), {}).get("tags", [])
            if q in t.lower()
        ][:200]
    if action == "endpoint-test":
        return endpoints(
            data.get("manual", ""), data.get("url", ""), int(data.get("port", 443))
        )
    if action in {"theme-fetch", "theme-save"}:
        theme = data.get("theme", {})
        if action == "theme-fetch":
            import urllib.request
            from urllib.parse import urlsplit

            url = str(data["url"])
            if urlsplit(url).scheme != "https":
                raise ValueError("主题来源须为 HTTPS")
            with urllib.request.urlopen(url, timeout=8) as reply:
                theme = json.loads(reply.read(32769))
        clean = {}
        for k in ("accent", "background", "panel", "rail"):
            if k in theme:
                if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(theme[k])):
                    raise ValueError("颜色必须为六位十六进制")
                clean[k] = theme[k]
        if not clean:
            raise ValueError("主题缺少可用颜色")
        if action == "theme-save":
            s["theme"] = clean
            vault.save(records)
        return clean
    if action == "keygen":
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

        k = X25519PrivateKey.generate()
        return {
            "uuid": str(uuid.uuid4()),
            "privateKey": base64.urlsafe_b64encode(k.private_bytes_raw())
            .decode()
            .strip("="),
            "publicKey": base64.urlsafe_b64encode(k.public_key().public_bytes_raw())
            .decode()
            .strip("="),
            "shortId": secrets.token_hex(8),
        }
    if action in {"overview", "catalog"}:
        return {
            "rules": list(s["rules"].values()),
            "schedules": list(s["schedules"].values()),
            "geo": {k: len(v["tags"]) for k, v in s["geo"].items()},
            "theme": s.get("theme", {}),
            "storageBytes": vault.path.stat().st_size,
            "users": listing(s),
            "templates": list(s["templates"].values()),
            "certs": [
                {
                    k: c[k]
                    for k in ("id", "name", "domain", "provider", "expires")
                    if k in c
                }
                for c in s["certs"].values()
            ],
            "channels": [
                {k: c[k] for k in ("id", "name", "enabled", "events")}
                for c in s["channels"].values()
            ],
            "events": s["events"][-100:][::-1],
            "samples": s["samples"][-200:][::-1],
            "preferences": s.get("preferences", {}),
        }
    if action == "warp":
        key = uuid.uuid4().hex
        if data.get("via"):
            m = records[data["via"]]
            if not m["pin"]:
                raise ValueError("请先核对 SSH 主机指纹")
            with connection(m) as ssh:
                body = warp_template(
                    data["protocol"], data.get("jwt", ""), data.get("accept"), ssh
                )
        else:
            body = warp_template(
                data["protocol"], data.get("jwt", ""), data.get("accept")
            )
        s["templates"][key] = {
            "id": key,
            "name": short_name(data),
            "kind": "server",
            "body": body,
        }
    elif action == "tunnel":
        result = tunnel(records[data["id"]], data["operation"], data.get("token", ""))
        event(s, "tunnel", result)
        vault.save(records)
        return result
    elif action == "user-save":
        key = set_user(s, data)
    elif action in {"user-link", "user-reset", "user-rotate", "user-delete"}:
        user = access_record(s, "users", key)
        if action == "user-link":
            return user["token"]
        if action == "user-delete":
            del s["users"][key]
        elif action == "user-reset":
            user["usage"] = {}
        else:
            user["token"] = secrets.token_urlsafe(32)
    elif action == "template-save":
        body = data["body"]
        patch = yaml.safe_load(body)
        if not isinstance(patch, dict):
            raise ValueError("模板应为 YAML 对象")
        kind = data.get("kind", "client")
        allowed = {
            "client": {
                "rules",
                "proxy-groups",
                "dns",
                "mode",
                "ipv6",
                "rule-providers",
            },
            "server": {
                "rules",
                "proxy-groups",
                "proxies",
                "dns",
                "ipv6",
                "rule-providers",
            },
        }.get(kind)
        if allowed is None or not set(patch) <= allowed:
            raise ValueError("模板包含不支持的顶层字段")
        key = key or uuid.uuid4().hex
        s["templates"][key] = {
            "id": key,
            "name": short_name(data),
            "kind": kind,
            "body": body,
        }
    elif action in {"rules-save", "rules-compile"}:
        key = key or uuid.uuid4().hex
        rule = (
            {
                "id": key,
                "name": short_name(data),
                "text": data.get("text", ""),
                "behavior": data.get("behavior", "domain"),
            }
            if action == "rules-save"
            else access_record(s, "rules", key)
        )
        compile_rules(rule, vault.path.parent)
        s["rules"][key] = rule
    elif action == "geo-update":
        kind = data["kind"]
        if kind not in ("geoip", "geosite", "mmdb", "asn"):
            raise ValueError("未知地理数据类型")
        tag, assets = published("MetaCubeX/meta-rules-dat", "latest")
        name = {
            "geoip": "geoip.dat",
            "geosite": "geosite.dat",
            "mmdb": "country.mmdb",
            "asn": "GeoLite2-ASN.mmdb",
        }[kind]
        blob = download_asset(assets, name)
        tags = geotags(blob) if kind in ("geoip", "geosite") else []
        s["geo"][kind] = {"version": tag, "tags": tags, "bytes": len(blob)}
    elif action == "reorder":
        group = data["group"]
        if group not in {"users", "templates", "certs", "rules", "channels"}:
            raise ValueError("不支持此排序")
        keys = data["keys"]
        if len(keys) != len(s[group]) or set(keys) != set(s[group]):
            raise ValueError("排序项不匹配")
        s[group] = {k: s[group][k] for k in keys}
    elif action == "schedule-save":
        key = key or uuid.uuid4().hex
        minutes = int(data.get("interval", 1440))
        if not 1 <= minutes <= 525600 or data["channel"] not in s["channels"]:
            raise ValueError("通知周期或渠道无效")
        s["schedules"][key] = {
            "id": key,
            "name": short_name(data),
            "interval": minutes,
            "channel": data["channel"],
            "next": time.time() + minutes * 60,
        }
    elif action == "schedule-run":
        job = access_record(s, "schedules", key)
        channel = access_record(s, "channels", job["channel"])
        if not channel["enabled"]:
            raise ValueError("通知渠道已停用")
        notify(
            channel,
            job["name"],
            f"{len(inventory(records))} 台机器 · {len(s['users'])} 位用户",
        )
    elif action == "compact":
        vault.save(records)
        return vault.path.stat().st_size
    elif action == "cleanup":
        s["events"].clear()
        s["samples"].clear()
    elif action.endswith("-delete"):
        group = {
            "cert-delete": "certs",
            "channel-delete": "channels",
            "template-delete": "templates",
            "rules-delete": "rules",
            "schedule-delete": "schedules",
        }[action]
        field = {"certs": "certificate", "templates": "serverTemplate"}.get(group, "")
        if field and any(
            n.get(field) == key for m in inventory(records) for n in m["nodes"]
        ):
            raise ValueError("该记录仍绑定在实例上")
        if group == "templates" and any(
            u.get("template") == key for u in s["users"].values()
        ):
            raise ValueError("模板仍绑定在订阅用户上")
        if group == "channels" and any(
            j["channel"] == key for j in s["schedules"].values()
        ):
            raise ValueError("通知计划仍在使用此渠道")
        del s[group][key]
    elif action.startswith("cert-"):
        if action == "cert-issue":
            issue(access_record(s, "certs", key), vault.path.parent)
        else:
            key = key or uuid.uuid4().hex
            cert = {"id": key, "name": short_name(data)}
            if action == "cert-import":
                cert.update(
                    parse_certificate(data["pem"], data["privateKey"]),
                    provider="import",
                )
            else:
                provider = data["provider"]
                creds = data.get("credentials", {})
                if (
                    provider not in PROVIDERS
                    or not isinstance(creds, dict)
                    or not set(creds) <= PROVIDERS[provider]
                ):
                    raise ValueError("签发提供商或凭据字段无效")
                domain = str(data["domain"]).strip()
                hostname(domain.removeprefix("*."))
                cert.update(
                    provider=provider,
                    credentials=creds,
                    domain=domain,
                    email=str(data["email"]),
                    staging=bool(data.get("staging")),
                )
            s["certs"][key] = cert
    elif action == "channel-save":
        import apprise

        key = key or uuid.uuid4().hex
        url = str(data.get("url") or s["channels"].get(key, {}).get("url", ""))
        if not apprise.Apprise().add(url):
            raise ValueError("通知渠道格式无效")
        s["channels"][key] = {
            "id": key,
            "name": short_name(data),
            "url": url,
            "enabled": bool(data.get("enabled", True)),
            "events": data.get("events", []),
        }
    elif action == "channel-test":
        notify(access_record(s, "channels", key), "VPS 管理台", "通知渠道测试")
    elif action == "preferences":
        prefix = str(data.get("path", "sub")).strip("/")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", prefix) or prefix in {
            "api",
            "assets",
            "rules",
        }:
            raise ValueError("订阅路径无效")
        thresholds = sorted(set(int(t) for t in data.get("thresholds", [80, 95, 100])))
        if any(t <= 0 or t > 100 for t in thresholds):
            raise ValueError("流量阈值应为 1 至 100")
        public = str(data.get("publicBase", "")).rstrip("/")
        if public:
            from urllib.parse import urlsplit

            u = urlsplit(public)
            if (
                u.scheme not in {"https", "http"}
                or not u.hostname
                or u.username
                or u.password
                or u.query
                or u.fragment
            ):
                raise ValueError("订阅公开地址格式无效")
        s["preferences"] = {
            "thresholds": thresholds,
            "auto": bool(data.get("auto")),
            "path": prefix,
            "publicBase": str(data.get("publicBase", "")).rstrip("/"),
        }
    elif action in {"sync", "collect"}:
        m = records[data["id"]]
        if action == "sync":
            sync_machine(records, m, vault.save)
        else:
            collect(records, m)
    elif action == "events-clear":
        s["events"].clear()
    event(s, action, short_name(data) if data.get("name") else action)
    vault.save(records)
    return key
