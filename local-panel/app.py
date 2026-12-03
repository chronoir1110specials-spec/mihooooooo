import base64
from datetime import datetime, timezone
import argparse
import copy
try:
    import fcntl
except ImportError:
    fcntl = None
    import msvcrt
import hmac
import json
import mimetypes
import re
import secrets
import threading
import uuid
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import paramiko
import yaml

from nodes import hostname, managed_node, port_number, profile
from remote import connection, deploy, probe, run, upgrade
from control import ACTIONS, control, template_config, override, merge_into
from chains import chain_action, invalidate, protected
from diagnostics import test_proxy
from policies import META, workspace, inventory, event
from share import share_uri
from ssh_settings import change_ssh
from subscription import Subscription
from schedule import monitor, deliver_notifications
from vault import Vault
from operations import service, collection
from migration import apply_import, export_bundle, hydrate_embedded_keys

DIST = Path(__file__).parent / "dist"


def view(machine):
    fields = ("id", "name", "host", "port", "user", "auth", "keyfile", "pin")
    has_private_key = bool(str(machine.get("privateKey") or "").strip())
    key_name = str(
        machine.get("keyName")
        or (Path(machine["keyfile"]).name if machine.get("keyfile") else "")
    )
    return {
        "sshPending": bool(machine.get("sshPending")),
        "hasPrivateKey": has_private_key,
        "keyName": key_name,
        "expires": machine.get("expires", ""),
        "quotaGB": machine.get("quotaGB", 0),
        "tags": machine.get("tags", []),
        "region": machine.get("region", ""),
        **{k: machine[k] for k in fields},
        "nodes": [
            {
                "internalExit": node.get("internalExit", False),
                "owner": node.get("owner", ""),
                "endpointText": node.get("endpointText", ""),
                "endpointURL": node.get("endpointURL", ""),
                "extraServer": node.get("extraServer", ""),
                "extraClient": node.get("extraClient", ""),
                "version": node.get("version", ""),
                "engine": node.get("engine", "sing-box"),
                "exitNode": node.get("exitNode", ""),
                "serverTemplate": node.get("serverTemplate", ""),
                "certificate": node.get("certificate", ""),
                "name": node["proxy"]["name"],
                "checked": node.get("checked", ""),
                **{k: node[k] for k in ("id", "protocol", "port", "status")},
            }
            for node in machine["nodes"]
        ],
    }


def record(data, old):
    name, user = str(data["name"]).strip(), str(data["user"]).strip()
    if not 1 <= len(name) <= 80 or not re.fullmatch(
        r"[a-zA-Z_][a-zA-Z_0-9.-]{0,63}", user
    ):
        raise ValueError("请输入机器名称和有效 SSH 用户名")
    host, port = hostname(data["host"]), port_number(data["port"])
    auth = data["auth"]
    if auth not in ("password", "key"):
        raise ValueError("请选择 SSH 认证方式")
    same_host = bool(old and (host, port) == (old["host"], old["port"]))
    if auth == "password":
        keyfile = ""
        private_key = ""
        key_name = ""
        reusable = bool(same_host and (auth, user) == (old["auth"], old["user"]))
        secret = data.get("secret") or (
            old["secret"] if reusable and not data.get("clearSecret") else ""
        )
        if not secret:
            raise ValueError("请输入 SSH 密码")
    else:
        raw_private = str(data.get("privateKey") or "").replace("\r\n", "\n").strip()
        raw_keyfile = str(data.get("keyfile") or "").strip()
        expanded_keyfile = str(Path(raw_keyfile).expanduser()) if raw_keyfile else ""
        old_private = str((old or {}).get("privateKey") or "").strip()
        if raw_private:
            if len(raw_private.encode("utf-8")) > 32768:
                raise ValueError("SSH 私钥体积不能超过 32 KB")
            private_key = raw_private + "\n"
            key_name = str(
                data.get("keyName")
                or (Path(expanded_keyfile).name if expanded_keyfile else "")
                or "id_key"
            )[:64]
            keyfile = (
                expanded_keyfile
                if (expanded_keyfile and Path(expanded_keyfile).is_file())
                else ""
            )
            key_changed = True
        elif expanded_keyfile and (
            not old
            or expanded_keyfile != old.get("keyfile", "")
            or not old_private
        ):
            if not Path(expanded_keyfile).is_file():
                raise ValueError("本机找不到该私钥文件，可直接选择私钥文件导入")
            raw_bytes = Path(expanded_keyfile).read_bytes()
            if len(raw_bytes) > 32768:
                raise ValueError("SSH 私钥体积不能超过 32 KB")
            inline_text = ""
            if raw_bytes:
                try:
                    inline_text = (
                        raw_bytes.decode("utf-8").replace("\r\n", "\n").strip()
                    )
                except UnicodeDecodeError:
                    raise ValueError(
                        "SSH 私钥需为文本格式（OpenSSH 或 PEM），不支持二进制 .ppk"
                    ) from None
            private_key = (inline_text + "\n") if inline_text else ""
            key_name = str(data.get("keyName") or Path(expanded_keyfile).name)[:64]
            keyfile = expanded_keyfile
            key_changed = bool(not old or expanded_keyfile != old.get("keyfile", ""))
        elif (
            same_host
            and old
            and old.get("auth") == "key"
            and old.get("user") == user
            and old_private
        ):
            private_key = old_private + "\n"
            key_name = str(
                data.get("keyName")
                or old.get("keyName")
                or (Path(old.get("keyfile", "")).name if old.get("keyfile") else "")
                or "id_key"
            )[:64]
            keyfile = (
                expanded_keyfile
                if (expanded_keyfile and Path(expanded_keyfile).is_file())
                else old.get("keyfile", "")
            )
            key_changed = False
        else:
            raise ValueError("请选择或粘贴 SSH 私钥文件（或填写有效的本机私钥路径）")
        reusable = bool(
            same_host
            and old
            and old.get("auth") == "key"
            and old.get("user") == user
            and not key_changed
        )
        secret = data.get("secret") or (
            old.get("secret", "") if reusable and not data.get("clearSecret") else ""
        )
    return {
        **(old or {}),
        "expires": str(data.get("expires", (old or {}).get("expires", "")) or "")[:10],
        "quotaGB": max(0, float(data.get("quotaGB", (old or {}).get("quotaGB", 0)))),
        "region": str(data.get("region", (old or {}).get("region", "")))[:60],
        "tags": [str(t)[:60] for t in data.get("tags", (old or {}).get("tags", []))][
            :20
        ],
        "id": old["id"] if old else uuid.uuid4().hex,
        "name": name,
        "host": host,
        "port": port,
        "user": user,
        "auth": auth,
        "keyfile": keyfile,
        "privateKey": private_key,
        "keyName": key_name,
        "secret": secret,
        "pin": old["pin"] if same_host else "",
        "nodes": old["nodes"] if old else [],
    }


class State:
    def __init__(self, vault):
        self.vault = vault
        self.session = ""
        self.started = False
        self.failed_logins = 0
        self.mutex = threading.Lock()

    def action(self, action, data):
        records = copy.deepcopy(self.vault.data)
        if action in {
            "chain-create",
            "chain-retry",
            "chain-verify",
            "chain-list",
            "chain-remove",
            "chain-export",
        }:
            return chain_action(action, data, records, self.vault.save)
        if action in ACTIONS:
            return control(action, data, records, self.vault)
        mid = data.get("id")
        if mid == META:
            raise ValueError("无效机器编号")
        machine = records[mid] if mid else None
        if action == "change-password":
            self.vault.rekey(data.get("current", ""), data.get("password", ""))
            return
        if action == "machine-order":
            ids = data["ids"]
            if len(ids) != len(inventory(records)) or set(ids) != {
                m["id"] for m in inventory(records)
            }:
                raise ValueError("机器清单已变化")
            ordered = {k: records[k] for k in ids}
            if META in records:
                ordered[META] = records[META]
            self.vault.save(ordered)
            return
        if action == "backup":
            if hydrate_embedded_keys(records):
                self.vault.save(records)
            return base64.b64encode(self.vault.path.read_bytes()).decode()
        if action == "bundle-export":
            return export_bundle(
                self.vault,
                data.get("password", ""),
                bool(data.get("includeKeys", True)),
            )
        if action == "bundle-import":
            return apply_import(
                self.vault,
                data.get("bundle", ""),
                data.get("password", ""),
                data.get("mode", "merge"),
            )
        if action == "collection":
            return yaml.safe_dump(
                collection(records, data["nodes"]), allow_unicode=True, sort_keys=False
            )
        if action == "list":
            if hydrate_embedded_keys(records):
                self.vault.save(records)
            return [view(m) for m in inventory(records)]
        if machine and machine.get("sshPending") and action in ("save", "delete", "trust", "machine-reset"):
            raise ValueError("请先核对上次 SSH 变更的结果")
        if action == "save":
            original_pin = machine["pin"] if machine else None
            machine = record(data, machine)
            if original_pin and original_pin != machine["pin"]:
                invalidate(records, mid)
            records[machine["id"]] = machine
        elif machine is None:
            raise ValueError("请选择机器")
        elif action == "ssh-settings":
            return change_ssh(machine, data, records, self.vault.save)
        elif action == "draft":
            if not machine["pin"]:
                raise ValueError("请先核对 SSH 指纹")
            port = port_number(data["nodePort"])
            if any(
                n["protocol"] == data["protocol"] and n["port"] == port
                for n in machine["nodes"]
            ):
                raise ValueError("已有同协议同端口的记录")
            n = managed_node(machine, data["protocol"], port, data.get("sni", ""))
            n["hostPin"] = machine["pin"]
            machine["nodes"].append(n)
            self.vault.save(records)
            return yaml.safe_dump(n["config"], allow_unicode=True, sort_keys=False)
        elif action == "discard-draft":
            n = next(
                (
                    n
                    for n in machine["nodes"]
                    if n["id"] == data["nodeId"] and n["status"] == "待部署"
                ),
                None,
            )
            if n is None:
                raise ValueError("只可丢弃尚未部署的草稿")
            machine["nodes"].remove(n)
        elif action == "node-order":
            ids = data["ids"]
            by_id = {n["id"]: n for n in machine["nodes"]}
            if len(ids) != len(by_id) or set(ids) != set(by_id):
                raise ValueError("节点排序不完整")
            machine["nodes"] = [by_id[k] for k in ids]
        elif action == "machine-reset":
            settings = workspace(records)
            machine["trafficOffset"] = sum(
                sum(n.get("bytes", [0, 0])) for n in machine["nodes"]
            )
            machine["alertMarkers"] = []
        elif action == "delete":
            if protected(records, mid):
                raise ValueError("机器仍属于托管链路，请先在「线路与落地」移除链路")
            del records[mid]
        elif action == "probe":
            return probe(machine)
        elif action == "trust":
            fresh = probe(machine)
            if not hmac.compare_digest(fresh, data["fingerprint"]):
                raise ValueError("指纹已改变，请重新核对")
            machine["pin"] = fresh
        elif action == "export":
            return yaml.safe_dump(profile(machine), allow_unicode=True, sort_keys=False)
        elif action in {"edit-instance", "preview"}:
            node = next(
                (n for n in machine["nodes"] if n["id"] == data["nodeId"]), None
            )
            if not node:
                raise ValueError("节点不存在")
            if action == "edit-instance":
                node["proxy"]["name"] = str(data.get("name") or node["proxy"]["name"])[
                    :100
                ]
                port = port_number(data.get("port", node["port"]))
                node["port"] = node["proxy"]["port"] = port
                if node.get("engine") == "mihomo":
                    node["config"]["listeners"][0]["port"] = port
                else:
                    node["config"]["inbounds"][0]["listen_port"] = port
                for field in (
                    "endpointText",
                    "endpointURL",
                    "extraServer",
                    "extraClient",
                ):
                    node[field] = str(data.get(field, node.get(field, "")))[:16000]
                if node["endpointURL"] and not node["endpointURL"].startswith(
                    "https://"
                ):
                    raise ValueError("地址 API 需要 HTTPS")
                if node["extraServer"] or node["extraClient"]:
                    if node.get("engine") != "mihomo":
                        raise ValueError("高级字段需要 Mihomo 实例")
                base_proxy = node.setdefault(
                    "originalProxy", copy.deepcopy(node["proxy"])
                )
                identity = {k: node["proxy"][k] for k in ("name", "port")}
                node["proxy"] = {**copy.deepcopy(base_proxy), **identity}
                merge_into(
                    node["proxy"],
                    override(
                        node["extraClient"],
                        {
                            "name",
                            "port",
                            "type",
                            "uuid",
                            "password",
                            "psk",
                            "key",
                            "username",
                        },
                    ),
                )
                for field in ("serverTemplate", "certificate", "exitNode", "owner"):
                    node[field] = data.get(field, "")
                index = {n["id"]: n for m in inventory(records) for n in m["nodes"]}
                path = set()
                n = node
                while n:
                    if n["id"] in path:
                        raise ValueError("出口链路形成循环")
                    path.add(n["id"])
                    n = index.get(n.get("exitNode"))
            cfg, users = template_config(records, machine, node)
            if action == "preview":
                return yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False)
            from control import sync_machine

            if not machine["pin"] or node.get("hostPin") != machine["pin"]:
                raise ValueError("实例主机身份已改变")
            if node["status"] not in ("运行中", "已停止", "已停用"):
                raise ValueError("请先完成部署或检查实例")
            invalidate(records, mid, node["id"])
            sync_machine(records, machine, self.vault.save, only=node["id"])
        elif action == "service":
            node = next(
                (n for n in machine["nodes"] if n["id"] == data["nodeId"]), None
            )
            if not node or not machine["pin"] or node.get("hostPin") != machine["pin"]:
                raise ValueError("实例未绑定到当前主机指纹")
            operation = data["operation"]
            if operation == "uninstall" and protected(records, mid, node["id"]):
                raise ValueError("请先在「线路与落地」移除该链路")
            if operation in {"upgrade", "rollback", "stop", "disable", "restart"}:
                invalidate(records, mid, node["id"])
            if operation == "test-proxy":
                return test_proxy(node)
            if operation == "share":
                return share_uri(node.get("activeProxy", node["proxy"]))
            with connection(machine) as client:
                if operation in {"upgrade", "rollback"}:
                    node["version"] = upgrade(
                        client, node, operation, data.get("version") or "latest"
                    )
                    event(
                        workspace(records),
                        "node-upgrade",
                        node["proxy"]["name"] + " · " + node["version"],
                    )
                    self.vault.save(records)
                    return node["version"]
                result = service(client, node, operation)
            if operation == "logs":
                return result
            if operation == "uninstall":
                machine["nodes"].remove(node)
            else:
                node["status"] = {
                    "active": "运行中",
                    "inactive": "已停止",
                    "failed": "故障",
                }.get(result, result)
                if operation == "disable":
                    node["status"] = "已停用"
                node["checked"] = datetime.now(timezone.utc).isoformat(
                    timespec="seconds"
                )
        elif action in ("test", "deploy", "retry"):
            if not machine["pin"]:
                raise ValueError("请先核对并保存 SSH 主机指纹")
            with connection(machine) as client:
                if action == "test":
                    return run(client, "uname -sr && id -un")
                if action == "deploy":
                    port = port_number(data["nodePort"])
                    protocol = data["protocol"]
                    if any(
                        n["port"] == port and n["protocol"] == protocol
                        for n in machine["nodes"]
                    ):
                        raise ValueError("已有同协议同端口的记录，请查看或重试原记录")
                    node = managed_node(machine, protocol, port, data.get("sni", ""))
                    node["hostPin"] = machine["pin"]
                    machine["nodes"].append(node)
                    # Persist the exact ID and credentials before touching the host.
                    self.vault.save(copy.deepcopy(records))
                else:
                    node = next(
                        (n for n in machine["nodes"] if n["id"] == data["nodeId"]), None
                    )
                    if not node:
                        raise ValueError("找不到部署记录")
                    if node.get("hostPin") != machine["pin"]:
                        raise ValueError("原部署记录绑定另一台主机，请新建部署")
                try:
                    config = node["config"]
                    if node.get("exitNode"):
                        config, _ = template_config(records, machine, node)
                    deploy(client, {**node, "config": config})
                except Exception:
                    node["status"] = "待复核"
                    event(workspace(records), "config-error", node["proxy"]["name"])
                    self.vault.save(records)
                    raise
                node["status"] = "运行中"
                node["checked"] = datetime.now(timezone.utc).isoformat(
                    timespec="seconds"
                )
        else:
            raise ValueError("未知操作")
        self.vault.save(records)
        return machine["id"] if action == "save" else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def reply(self, code, payload, kind="application/json; charset=utf-8", cookie=None):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        if cookie is not None:
            self.send_header(
                "Set-Cookie", f"vps_session={cookie}; SameSite=Strict; HttpOnly; Path=/"
            )
        body = (
            payload
            if isinstance(payload, bytes)
            else json.dumps(payload, ensure_ascii=False).encode()
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def authenticated(self):
        cookies = SimpleCookie()
        cookies.load(self.headers.get("Cookie", ""))
        entry = cookies.get("vps_session")
        return bool(
            self.server.state.session
            and entry
            and hmac.compare_digest(entry.value, self.server.state.session)
        )

    def do_GET(self):
        if not self.allowed():
            return self.reply(403, {})
        if self.path == "/api/status":
            vault = self.server.state.vault
            return self.reply(
                200,
                {
                    "exists": vault.path.exists(),
                    "authenticated": self.authenticated(),
                    "sharePort": self.server.share_port,
                },
            )
        path = "index.html" if self.path == "/" else self.path.lstrip("/")
        if path != "index.html" and not re.fullmatch(r"assets/[\w.-]+\.(js|css)", path):
            return self.reply(404, {})
        asset = DIST / path
        if not asset.is_file():
            return self.reply(404, {})
        self.reply(
            200,
            asset.read_bytes(),
            mimetypes.guess_type(path)[0] or "application/octet-stream",
        )

    def do_POST(self):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        if (
            not self.allowed()
            or self.headers.get("Origin") != origin
            or self.headers.get_content_type() != "application/json"
        ):
            return self.reply(403, {"error": "请求来源无效"})
        state = self.server.state
        try:
            size = int(self.headers.get("Content-Length", 0))
            limit = (
                4 * 1024 * 1024
                if self.path in ("/api/bundle-import", "/api/restore-new")
                else 262144
            )
            if not 0 < size <= limit or not self.path.startswith("/api/"):
                raise ValueError("请求无效")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("请求格式无效")
            action = self.path[5:]
            with state.mutex:
                if action == "restore-new":
                    if state.vault.path.exists():
                        raise ValueError("本机已有资料库，请先解锁后在「设置」中导入")
                    summary = apply_import(
                        state.vault,
                        data.get("bundle", ""),
                        data.get("password", ""),
                        mode="replace",
                        new_master=data.get("newMaster", ""),
                    )
                    records = copy.deepcopy(state.vault.data)
                    event(workspace(records), "hub-started", "已从迁移包初始化管理台")
                    state.vault.save(records)
                    state.started = True
                    state.failed_logins = 0
                    state.session = secrets.token_hex(32)
                    return self.reply(200, {"result": summary}, cookie=state.session)
                if action == "unlock":
                    try:
                        state.vault.unlock(data["password"])
                    except ValueError:
                        state.failed_logins += 1
                        raise
                    records = copy.deepcopy(state.vault.data)
                    hydrated = hydrate_embedded_keys(records)
                    if not state.started or state.failed_logins or hydrated:
                        settings = workspace(records)
                        if not state.started:
                            event(settings, "hub-started", "本地管理台已解锁")
                        if state.failed_logins:
                            event(
                                settings,
                                "login-failed",
                                f"{state.failed_logins} 次解锁失败",
                            )
                        state.vault.save(records)
                        state.started = True
                        state.failed_logins = 0
                    state.session = secrets.token_hex(32)
                    return self.reply(200, {}, cookie=state.session)
                if not self.authenticated():
                    return self.reply(401, {"error": "请先解锁"})
                if action == "lock":
                    state.vault.lock()
                    state.session = ""
                    return self.reply(200, {}, cookie="")
                result = state.action(action, data)
            self.reply(200, {"result": result})
        except paramiko.AuthenticationException:
            self.reply(400, {"error": "SSH 认证失败，请检查账号和凭据"})
        except yaml.YAMLError:
            self.reply(400, {"error": "YAML 格式无效，请检查缩进和字段"})
        except (ValueError, KeyError) as exc:
            self.reply(
                400,
                {
                    "error": str(exc)
                    if isinstance(exc, ValueError)
                    else "记录不存在或缺少字段"
                },
            )
        except (OSError, paramiko.SSHException, EOFError) as exc:
            self.reply(400, {"error": f"连接或文件操作失败（{type(exc).__name__}）"})
        except Exception as exc:
            self.reply(500, {"error": f"操作未完成（{type(exc).__name__}）"})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--data-dir", type=Path, default=Path.home() / ".local/share/local-vps-panel"
    )
    parser.add_argument("--share-port", type=int)
    args = parser.parse_args()
    if not (DIST / "index.html").is_file():
        parser.error("请先运行 npm run local:build")
    args.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (args.data_dir / ".lock").open("a+") as guard:
        if fcntl is not None:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            guard.seek(0)
            guard.write("0")
            guard.flush()
            guard.seek(0)
            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.state = State(Vault(args.data_dir / "inventory.enc"))
            share = ThreadingHTTPServer(
                ("127.0.0.1", args.share_port or server.server_port + 1), Subscription
            )
            share.state = server.state
            server.share_port = share.server_port
            threading.Thread(target=share.serve_forever, daemon=True).start()
            threading.Thread(target=monitor, args=(server.state,), daemon=True).start()
            threading.Thread(
                target=deliver_notifications, args=(server.state,), daemon=True
            ).start()
            print(f"http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()


if __name__ == "__main__":
    main()
