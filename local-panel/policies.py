"""Compile local policies into authenticated listener users and client subscriptions."""

import base64
import copy
import hashlib
import hmac
import re
import secrets
import uuid
from datetime import datetime, timezone

import yaml

from endpoints import variants
from nodes import profile

META = "_settings"


def workspace(records):
    return records.setdefault(
        META,
        {
            "users": {},
            "templates": {},
            "certs": {},
            "channels": {},
            "events": [],
            "samples": [],
        },
    )


def inventory(records):
    return [m for k, m in records.items() if k != META]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def event(settings, kind, message):
    settings["events"].append({"time": now(), "kind": kind, "message": message})
    del settings["events"][:-300]
    alert = (
        kind
        in {
            "online",
            "error",
            "cert-expiring",
            "cert-renew",
            "cert-error",
            "user-expired",
            "node-expiring",
            "node-upgrade",
            "config-error",
            "hub-started",
            "login-failed",
        }
        or "-quota-" in kind
    )
    if alert:
        queue = settings.setdefault("deliveries", [])
        for ch in settings["channels"].values():
            if ch["enabled"] and (not ch["events"] or kind in ch["events"]):
                queue.append(
                    {
                        "id": uuid.uuid4().hex,
                        "channel": ch["id"],
                        "kind": kind,
                        "message": message,
                        "attempt": 0,
                        "after": 0,
                    }
                )
        del queue[:-1000]


def entitled(user, machine, node):
    if node.get("internalExit"):
        return False
    if not user["enabled"] or (user["expires"] and user["expires"] <= now()):
        return False
    if user["quota"] and sum(user.get("usage", {}).values()) >= user["quota"]:
        return False
    if node["protocol"] in {"snell", "sudoku"}:
        return node.get("owner") == user["id"]
    explicit = node["id"] in user["nodes"]
    rules = user.get("filters", {})
    if not explicit and not any(rules.values()):
        return False
    if explicit:
        return True
    return (
        all(
            not rules.get(field) or value in rules[field]
            for field, value in [
                ("regions", machine.get("region", "")),
                ("protocols", node["protocol"]),
            ]
        )
        and (
            not rules.get("tags")
            or bool(set(rules["tags"]) & set(machine.get("tags", [])))
        )
        and (
            not rules.get("pattern")
            or re.search(rules["pattern"], node["proxy"]["name"]) is not None
        )
    )


def credentials(user, node):
    digest = hmac.digest(bytes.fromhex(user["seed"]), node["id"].encode(), "sha256")
    key = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return (
        "u" + user["id"],
        key,
        str(uuid.UUID(bytes=digest[:16], version=4)),
        base64.b64encode(digest[:16]).decode(),
    )


def grant(node, user, config):
    proxy = copy.deepcopy(node["proxy"])
    proto = node["protocol"]
    name, pw, uid, sskey = credentials(user, node)
    if proto in {"sudoku", "snell"}:
        field = "psk" if proto == "snell" else "key"
        secret = pw if proto == "snell" else hashlib.sha256(pw.encode()).hexdigest()
        config["listeners"][0][field] = proxy[field] = secret
        return proxy
    if node.get("engine") != "mihomo":
        inbound = config["inbounds"][0]
        if proto == "vless":
            inbound["users"].append(
                {"name": name, "uuid": uid, "flow": "xtls-rprx-vision"}
            )
            proxy["uuid"] = uid
        elif proto == "hysteria2":
            inbound["users"].append({"name": name, "password": pw})
            proxy["password"] = pw
        else:
            raise ValueError("旧实例协议不支持独立凭据")
        return proxy
    inbound = config["listeners"][0]
    users = inbound["users"]
    if proto in {"vless", "vless-ws", "vmess"}:
        entry = {"username": name, "uuid": uid}
        if proxy.get("flow"):
            entry["flow"] = proxy["flow"]
        users.append(entry)
        proxy["uuid"] = uid
    elif proto == "shadowsocks":
        users[name] = sskey
        proxy["password"] = inbound["password"] + ":" + sskey
    elif proto == "tuic":
        users[uid] = pw
        proxy.update({"uuid": uid, "password": pw})
    elif isinstance(users, dict):
        users[name] = pw
        proxy["password"] = pw
        if "username" in proxy:
            proxy["username"] = name
    else:
        users.append({"username": name, "password": pw})
        proxy.update({"username": name, "password": pw})
    return proxy


def desired(records, machine, node):
    cfg = copy.deepcopy(node["config"])
    users = []
    for u in workspace(records)["users"].values():
        if entitled(u, machine, node):
            grant(node, u, cfg)
            users.append(u["id"])
    return cfg, sorted(users)


def document(records, user):
    nodes = []
    names = set()
    for machine in inventory(records):
        for node in machine["nodes"]:
            if (
                node["status"] != "运行中"
                or user["id"] not in node.get("appliedUsers", [])
                or not entitled(user, machine, node)
            ):
                continue
            proxy = grant(node, user, copy.deepcopy(node["config"]))
            for i, variant in enumerate(variants(node, proxy)):
                if variant["name"] in names:
                    variant["name"] += f"-{node['id'][:8]}-{i + 1}"
                names.add(variant["name"])
                nodes.append({"status": "运行中", "proxy": variant})
    cfg = profile({"nodes": nodes})
    template = workspace(records)["templates"].get(user.get("template", ""))
    if template:
        body = yaml.safe_load(template["body"])
        if not isinstance(body, dict):
            raise ValueError("订阅模板格式无效")
        cfg.update(copy.deepcopy(body))
        for group in cfg.get("proxy-groups", []):
            if group.get("proxies") == ["$NODES"]:
                group["proxies"] = [proxy["name"] for proxy in cfg["proxies"]]
    return yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False)


def set_user(settings, data):
    key = data.get("key") or uuid.uuid4().hex
    old = settings["users"].get(key)
    if data.get("key") and not old:
        raise ValueError("用户不存在")
    name = str(data["name"]).strip()
    expires = data.get("expires", "")
    if expires:
        expires = (
            datetime.fromisoformat(expires)
            .astimezone(timezone.utc)
            .isoformat(timespec="seconds")
        )
    quota = int(data.get("quota", 0))
    filters = data.get("filters", {})
    if not name or quota < 0 or not isinstance(filters, dict):
        raise ValueError("名称、额度或筛选条件无效")
    for field in ("regions", "tags", "protocols"):
        if field in filters and not isinstance(filters[field], list):
            raise ValueError("动态条件应为数组")
    if filters.get("pattern"):
        try:
            re.compile(filters["pattern"])
        except re.error:
            raise ValueError("名称正则无效") from None
    nodes = data.get("nodes", [])
    if not isinstance(nodes, list):
        raise ValueError("节点列表格式无效")
    user = old or {
        "id": key,
        "seed": secrets.token_hex(32),
        "token": secrets.token_urlsafe(32),
        "usage": {},
    }
    user.update(
        name=name,
        quota=quota,
        expires=expires,
        nodes=nodes,
        filters=filters,
        enabled=bool(data.get("enabled", True)),
        template=data.get("template", ""),
    )
    settings["users"][key] = user
    return key


def listing(settings):
    return [
        {k: v for k, v in u.items() if k not in ("seed", "token")}
        for u in settings["users"].values()
    ]
