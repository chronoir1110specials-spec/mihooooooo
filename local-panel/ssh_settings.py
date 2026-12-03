"""Coordinate a verified SSH change with the encrypted local inventory."""
import contextlib
import json
import shlex
import socket
import uuid
from pathlib import Path

import paramiko

from nodes import port_number
from remote import connection, fingerprint, run

HELPER = Path(__file__).with_name("sshd_admin.py")


def prepare(machine, data):
    if not machine["pin"]:
        raise ValueError("请先核对 SSH 主机指纹")
    op = data.get("operation")
    request = {"id": uuid.uuid4().hex, "operation": op, "user": machine["user"]}
    updates = {}
    if op == "port":
        port = port_number(data["port"])
        if port == machine["port"]:
            raise ValueError("新端口与当前端口相同")
        updates["port"] = port
        request.update(port=port, oldPort=machine["port"])
    elif op == "password":
        password = data.get("password")
        if not isinstance(password, str) or not password or len(password) > 1024 or any(
            c in password for c in "\r\n\x00"
        ):
            raise ValueError("请输入有效的新密码")
        request["password"] = password
        if machine["auth"] == "password":
            updates["secret"] = password
    elif op == "key-only":
        if machine["auth"] != "key":
            raw_private = str(data.get("privateKey") or "").replace("\r\n", "\n").strip()
            raw_keyfile = str(data.get("keyfile") or "").strip()
            if raw_private:
                if len(raw_private.encode("utf-8")) > 32768:
                    raise ValueError("SSH 私钥体积不能超过 32 KB")
                key_name = str(
                    data.get("keyName")
                    or (Path(raw_keyfile).name if raw_keyfile else "")
                    or "id_key"
                )[:64]
                resolved = (
                    str(Path(raw_keyfile).expanduser().resolve())
                    if (raw_keyfile and Path(raw_keyfile).expanduser().is_file())
                    else ""
                )
                updates.update(
                    auth="key",
                    keyfile=resolved,
                    privateKey=raw_private + "\n",
                    keyName=key_name,
                    secret=data.get("passphrase", ""),
                )
            else:
                path = Path(raw_keyfile).expanduser()
                if not raw_keyfile or not path.is_file():
                    raise ValueError("本机找不到该私钥文件，可直接选择私钥文件导入")
                raw_bytes = path.read_bytes()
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
                updates.update(
                    auth="key",
                    keyfile=str(path.resolve()),
                    privateKey=(inline_text + "\n") if inline_text else "",
                    keyName=path.name[:64],
                    secret=data.get("passphrase", ""),
                )
    else:
        raise ValueError("未知 SSH 设置")
    return request, updates


@contextlib.contextmanager
def transaction(client, request):
    # Running independently of ssh.service also permits socket-activated port changes.
    command = "systemd-run --quiet --pipe --wait --collect -- python3 -u -c " + shlex.quote(HELPER.read_text())
    with client.get_transport().open_session(timeout=12) as channel:
        channel.settimeout(110)
        channel.exec_command(command)
        channel.sendall((json.dumps(request) + "\n").encode())
        with channel.makefile("rb") as output:
            def response():
                line = output.readline(2048)
                if not line:
                    raise ValueError("未收到远端确认，请核对变更结果及 systemd-run、Python 3 是否可用")
                return json.loads(line)
            yield channel, response


def verify(machine):
    with connection(machine) as client:
        if run(client, "id -u", timeout=10) != "0":
            raise ValueError("需要通过 root 账户管理 SSH")


def verify_key_policy(machine):
    with socket.create_connection((machine["host"], machine["port"]), timeout=10) as sock:
        with paramiko.Transport(sock) as transport:
            transport.start_client(timeout=10)
            transport.auth_timeout = 10
            if fingerprint(transport.get_remote_server_key()) != machine["pin"]:
                raise ValueError("SSH 主机指纹不匹配")
            try:
                transport.auth_none(machine["user"])
            except paramiko.BadAuthenticationType as exc:
                if set(exc.allowed_types) == {"publickey"}:
                    return
            raise ValueError("服务端仍提供其他 SSH 认证方式")


def finish(machine, records, save, state):
    if state not in ("committed", "original"):
        raise ValueError("变更结果待核对，请通过服务商控制台检查 SSH 状态")
    if state == "committed":
        machine.update(machine["sshPending"]["updates"])
    del machine["sshPending"]
    save(records)
    return state


def recover(machine, records, save):
    pending = machine["sshPending"]
    request = {"operation": "recover", "id": pending["id"]}
    for settings in ({**machine, **pending["updates"]}, machine):
        try:
            with connection(settings) as client, transaction(client, request) as (_, read):
                state = read()["state"]
        except Exception:
            continue
        return finish(machine, records, save, state)
    raise ValueError("新旧连接都无法核对结果，请检查网络或使用服务商控制台")


def change_ssh(machine, data, records, save):
    if data.get("operation") == "recover":
        return recover(machine, records, save) if machine.get("sshPending") else "original"
    if machine.get("sshPending"):
        raise ValueError("请先核对上次 SSH 变更的结果")
    request, updates = prepare(machine, data)
    candidate = {**machine, **updates}
    with connection(machine) as client:
        if run(client, "id -u") != "0":
            raise ValueError("需要通过 root 账户管理 SSH")
        if request["operation"] == "key-only":
            verify(candidate)
        if request["operation"] == "port":
            actual = run(client, 'printf "%s" "$SSH_CONNECTION"').split()
            if len(actual) != 4 or actual[-1] != str(machine["port"]):
                raise ValueError("外部端口和 sshd 端口不一致，请先核对端口映射")
        preflight = run(client, "command -v python3 >/dev/null && "
                        "systemd-run --quiet --pipe --wait --collect -- python3 -c "
                        "'import sys; sys.exit(sys.version_info < (3, 6))' "
                        "&& echo ready || echo unavailable")
        if preflight != "ready":
            raise ValueError("远端需要支持临时服务的 systemd-run 和 Python 3.6 或更新版本")
        # Save both possible login methods before the first remote write.
        machine["sshPending"] = {"id": request["id"], "updates": updates}
        save(records)
        with transaction(client, request) as (channel, read):
            result = read()
            if result["state"] == "ready":
                try:
                    verify(candidate)
                    if request["operation"] == "key-only":
                        verify_key_policy(candidate)
                except Exception:
                    channel.sendall(b"cancel\n")
                    finish(machine, records, save, read()["state"])
                    message = "新 SSH 登录验证失败，已恢复原设置"
                    if request["operation"] == "port":
                        message += "。请检查新端口的防火墙和安全组规则"
                    raise ValueError(message) from None
                channel.sendall(b"commit\n")
                result = read()
            state = finish(machine, records, save, result["state"])
            if state == "original":
                raise ValueError(result["message"] or "远端已恢复原设置")
            return state
