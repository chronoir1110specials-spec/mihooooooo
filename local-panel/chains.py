"""Provision one independently verifiable entry per exit, keeping staged secrets in the vault."""

import copy
import ipaddress
import re
import shlex

import yaml

from control import route_via, sync_machine
from diagnostics import ECHO_URL, proxy_egress
from nodes import hostname, managed_node, port_number
from operations import collection, service
from policies import inventory, now, workspace
from remote import connection, deploy, run
from share import share_uri


def plans(records):
    return workspace(records).setdefault("chains", {})


def node_by_id(machine, ident):
    return next((n for n in machine["nodes"] if n["id"] == ident), None)


def require_machine(records, ident):
    machine = next((m for m in inventory(records) if m["id"] == ident), None)
    if not machine or not machine["pin"]:
        raise ValueError("请先登记线路机和落地机，并核对各自的 SSH 指纹")
    return machine


def used_ports(records, machine):
    with connection(machine) as ssh:
        ports = run(
            ssh,
            """set -e; sockets=$(ss -H -lnut); printf '%s\\n' "$sockets" | awk '{print $5}' | sed 's/.*://' | sort -nu""",
        )
    used = {int(p) for p in ports.split() if p.isdecimal()}
    used.update(n["port"] for n in machine["nodes"])
    used.add(machine["port"])
    for plan in plans(records).values():
        for r in plan["routes"]:
            if plan["entry"] == machine["id"]:
                used.add(r["entryPort"])
            if r["exit"] == machine["id"]:
                used.add(r["exitPort"])
    return used


def available(used, preferred=0):
    if preferred and preferred not in used:
        port = preferred
    else:
        port = next((p for p in range(20000, 60000) if p not in used), None)
    if port is None:
        raise ValueError("找不到可用端口")
    used.add(port)
    return port


def new_plan(records, data):
    entry = require_machine(records, data["entry"])
    exits = data.get("exits")
    if not isinstance(exits, list) or not 1 <= len(exits) <= 16:
        raise ValueError("请选择 1 至 16 台落地机")
    protocol = data.get("protocol", "vless")
    if protocol not in {"vless", "vless-ws", "hysteria2"}:
        raise ValueError("请选择支持的入口协议")
    sni = (
        hostname(data.get("sni") or "www.microsoft.com") if protocol == "vless" else ""
    )
    first = port_number(data["firstPort"]) if data.get("firstPort") else 0
    exits_checked = []
    seen = {entry["pin"]}
    for spec in exits:
        m = require_machine(records, spec["machine"])
        if m["pin"] in seen:
            raise ValueError("线路和各落地必须是不同 SSH 主机")
        seen.add(m["pin"])
        existing = None
        if spec.get("node"):
            existing = node_by_id(m, spec["node"])
            if (
                not existing
                or existing["protocol"] != "shadowsocks"
                or existing.get("exitNode")
                or existing["status"] != "运行中"
                or existing.get("hostPin") != m["pin"]
                or existing.get("internalExit")
            ):
                raise ValueError("复用落地需要当前主机上已运行的独立 SS 实例")
        exits_checked.append((m, existing))
    occupied = used_ports(records, entry)
    routes = []
    for i, (m, existing) in enumerate(exits_checked):
        if first:
            port = port_number(first + i)
            if port in occupied:
                raise ValueError(f"线路端口 {port} 已占用，可清空起始端口以自动选择")
            occupied.add(port)
        else:
            port = available(occupied, 443 if i == 0 else 0)
        if existing:
            landing = existing
        else:
            landing = managed_node(
                m, "shadowsocks", available(used_ports(records, m)), ""
            )
            landing.update(hostPin=m["pin"], internalExit=True)
        incoming = managed_node(entry, protocol, port, sni)
        incoming.update(hostPin=entry["pin"], exitNode=landing["id"])
        incoming["proxy"]["name"] = f"{entry['name']} → {m['name']} · {port}"
        routes.append(
            {
                "entryNode": incoming["id"],
                "entryPort": port,
                "pendingEntry": incoming,
                "exit": m["id"],
                "exitPin": m["pin"],
                "exitNode": landing["id"],
                "exitPort": landing["port"],
                "ownedExit": not existing,
                "pendingExit": None if existing else landing,
                "name": incoming["proxy"]["name"],
                "phase": "待部署",
            }
        )
    return {
        "entry": entry["id"],
        "entryPin": entry["pin"],
        "protocol": protocol,
        "routes": routes,
    }


def assert_pins(records, plan, route):
    entry = require_machine(records, plan["entry"])
    landing = require_machine(records, route["exit"])
    if entry["pin"] != plan["entryPin"] or landing["pin"] != route["exitPin"]:
        raise ValueError("SSH 指纹已变更，请核对原链路的主机身份")
    return entry, landing


def deploy_route(records, plan, r, save):
    r["phase"] = "检查主机身份"
    entry, landing = assert_pins(records, plan, r)
    target = node_by_id(landing, r["exitNode"])
    r["phase"] = "检查落地"
    with connection(landing) as ssh:
        if r.get("pendingExit"):
            target = r["pendingExit"]
            r["touchedExit"] = True
            save(records)
            deploy(ssh, target)
            target.update(status="运行中", checked=now())
            landing["nodes"].append(target)
            r.pop("pendingExit")
            save(records)
        if (
            not target
            or target.get("hostPin") != landing["pin"]
            or target.get("exitNode")
            or target["status"] != "运行中"
            or service(ssh, target, "inspect") != "active"
        ):
            raise ValueError("落地实例已变更或未运行，请检查落地服务")
        # Bypass proxy environment variables so the reference is the landing host's egress.
        probe = (
            "import json,urllib.request; u=urllib.request.build_opener(urllib.request.ProxyHandler({}));"
            f" print(json.load(u.open({ECHO_URL!r},timeout=12))['ip'])"
        )
        expected = str(
            ipaddress.ip_address(
                run(ssh, "python3 -c " + shlex.quote(probe), timeout=16)
            )
        )
    incoming = r.get("pendingEntry") or node_by_id(entry, r["entryNode"])
    if not incoming or incoming.get("exitNode") != target["id"]:
        raise ValueError("线路实例已移除或更换落地")
    r["phase"] = "测试线路到落地"
    endpoint = target.get("activeProxy", target["proxy"])
    tcp_probe = "import socket,sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), 6).close()"
    with connection(entry) as ssh:
        try:
            run(
                ssh,
                shlex.join(
                    [
                        "python3",
                        "-c",
                        tcp_probe,
                        endpoint["server"],
                        str(endpoint["port"]),
                    ]
                ),
                timeout=10,
            )
        except ValueError as exc:
            raise ValueError(
                f"线路机无法连接落地 TCP {endpoint['port']}，请检查路由及防火墙"
            ) from exc
    if r.get("pendingEntry"):
        r["phase"] = "部署线路"
        r["touchedEntry"] = True
        save(records)
        staged = copy.deepcopy(incoming)
        route_via(staged["config"], target)
        with connection(entry) as ssh:
            deploy(ssh, staged)
    else:
        r["phase"] = "同步线路"
        if incoming["status"] != "运行中" or incoming.get("hostPin") != entry["pin"]:
            raise ValueError("线路实例未运行或主机身份已改变")
        sync_machine(records, entry, save, only=incoming["id"])
    r["phase"] = "核对出口"
    save(records)
    observed, latency = proxy_egress(incoming)
    if observed != expected:
        raise ValueError(f"出口不匹配，落地为 {expected}，经线路测得 {observed}")
    if r.pop("pendingEntry", None):
        incoming.update(status="运行中", checked=now())
        entry["nodes"].append(incoming)
    r.update(
        phase="已验证",
        address=observed,
        latency=latency,
        checked=now(),
        entryPort=incoming["port"],
        exitPort=target["port"],
        name=incoming["proxy"]["name"],
    )
    r.pop("error", None)


def describe(key, plan):
    return {
        "id": key,
        "protocol": plan["protocol"],
        "deleting": plan.get("deleting", False),
        "routes": [
            {
                k: v
                for k, v in r.items()
                if k
                in {
                    "name",
                    "phase",
                    "entryNode",
                    "entryPort",
                    "exitPort",
                    "ownedExit",
                    "address",
                    "latency",
                    "checked",
                    "error",
                }
            }
            for r in plan["routes"]
        ],
    }


def protected(records, machine, node=None):
    for plan in plans(records).values():
        for r in plan["routes"]:
            if (plan["entry"] == machine and (not node or r["entryNode"] == node)) or (
                r["exit"] == machine and (not node or r["exitNode"] == node)
            ):
                return True
    return False


def invalidate(records, machine, node=None):
    for plan in plans(records).values():
        for route in plan["routes"]:
            matches = (
                plan["entry"] == machine and (not node or route["entryNode"] == node)
            ) or (route["exit"] == machine and (not node or route["exitNode"] == node))
            if matches and route["phase"] == "已验证":
                route["phase"] = "待复测"


def remove_plan(records, plan, save):
    # Process entries first. Reused standalone exits remain independent.
    for r in plan["routes"]:
        for field in ("Entry", "Exit"):
            if field == "Exit" and not r["ownedExit"]:
                continue
            ident = r[field.lower() + "Node"]
            if any(
                n.get("exitNode") == ident
                for m in inventory(records)
                for n in m["nodes"]
                if n["id"] != r["entryNode"]
            ):
                raise ValueError("实例仍被其他线路引用，请先解除引用")
    plan["deleting"] = True
    save(records)
    for field in ("Entry", "Exit"):
        for r in plan["routes"]:
            if not r.get("touched" + field) or r.get("removed" + field):
                continue
            m = require_machine(
                records, plan["entry"] if field == "Entry" else r["exit"]
            )
            if m["pin"] != (plan["entryPin"] if field == "Entry" else r["exitPin"]):
                raise ValueError("主机身份已改变，无法卸载原实例")
            n = node_by_id(m, r[field.lower() + "Node"])
            target = n or r.get("pending" + field)
            with connection(m) as ssh:
                service(ssh, target, "uninstall")
            if n:
                m["nodes"].remove(n)
            r["removed" + field] = True
            save(records)


def chain_action(action, data, records, save):
    jobs = plans(records)
    if action == "chain-list":
        return [describe(k, v) for k, v in reversed(jobs.items())]
    key = str(data.get("key", ""))
    if not re.fullmatch(r"[a-f0-9]{32}", key):
        raise ValueError("无效的链路编号")
    if action == "chain-create" and key not in jobs:
        jobs[key] = new_plan(records, data)
        save(records)
    plan = jobs.get(key)
    if not plan:
        raise ValueError("链路记录不存在")
    if action == "chain-remove":
        remove_plan(records, plan, save)
        del jobs[key]
        save(records)
        return
    if plan.get("deleting"):
        raise ValueError("请继续完成链路移除")
    if action == "chain-export" and data.get("format") == "shadowrocket":
        route = next(
            (r for r in plan["routes"] if r["entryNode"] == data.get("entryNode")), None
        )
        if not route or route["phase"] != "已验证":
            raise ValueError("请选择本组中已验证的入口")
        entry, landing = assert_pins(records, plan, route)
        node = node_by_id(entry, route["entryNode"])
        target = node_by_id(landing, route["exitNode"])
        if (
            not node
            or node.get("exitNode") != route["exitNode"]
            or node.get("hostPin") != entry["pin"]
            or not target
            or target.get("hostPin") != landing["pin"]
            or target["status"] != "运行中"
        ):
            raise ValueError("链路已变更，请重新验证")
        proxy = collection(records, [node["id"]])["proxies"][0]
        return share_uri(proxy)
    if action == "chain-export":
        if not all(r["phase"] == "已验证" for r in plan["routes"]):
            raise ValueError("请先验证全部出口")
        return yaml.safe_dump(
            collection(records, [r["entryNode"] for r in plan["routes"]]),
            allow_unicode=True,
            sort_keys=False,
        )
    for r in plan["routes"]:
        if action != "chain-verify" and r["phase"] == "已验证":
            continue
        try:
            deploy_route(records, plan, r, save)
        except Exception as exc:
            detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            r["error"] = f"{r['phase']}失败 · {detail}"
            r["phase"] = "待重试"
            for field in ("address", "latency", "checked"):
                r.pop(field, None)
        save(records)
    return describe(key, plan)
