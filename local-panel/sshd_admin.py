"""Executed by a transient systemd service on the managed Linux host."""
import fcntl
import glob
import json
import os
import re
import select
import shlex
import shutil
import tempfile
import time
import subprocess
import sys
from pathlib import Path

MAIN = Path("/etc/ssh/sshd_config")
RECEIPTS = Path("/var/lib/local-vps-panel/ssh-receipts")
SSHD = "/usr/sbin/sshd"


class Refused(Exception):
    pass


def command(args, error, data=None):
    proc = subprocess.run(args, input=data, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=18)
    if proc.returncode:
        raise Refused(error)
    return proc.stdout.decode()


def ctl(*args):
    return command(["systemctl", *args], "systemd 未能切换 SSH 服务")


def active(unit):
    return ctl("show", "-p", "ActiveState", "--value", unit).strip() == "active"


def emit(state, message=""):
    print(json.dumps({"state": state, "message": message}), flush=True)


def effective():
    lines = command([SSHD, "-T"], "OpenSSH 配置校验失败").splitlines()
    return [line.split(" ", 1) for line in lines if " " in line]


def configs(path, seen):
    path = path.resolve()
    if path in seen:
        return
    seen.add(path)
    yield path
    for line in path.read_text().splitlines():
        line = re.sub(r"^([ \t]*[a-zA-Z]+)[ \t]*=[ \t]*", r"\1 ", line)
        parts = shlex.split(line, comments=True)
        if parts and parts[0].lower() == "include":
            for pattern in parts[1:]:
                for match in sorted(glob.glob(str(MAIN.parent / pattern))):
                    yield from configs(Path(match), seen)


def write(path, content):
    path = path.resolve()
    fd, temp = tempfile.mkstemp(dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            stat = path.stat()
            os.chown(temp, stat.st_uid, stat.st_gid)
            shutil.copystat(str(path), temp)
        os.replace(temp, str(path))
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


class Change:
    def __init__(self):
        self.backups = {}
        self.service = self.socket = None
        self.reload_needed = False
        self.shadow = None

    def replace(self, path, content):
        original = path.read_bytes() if path.exists() else None
        if content != original:
            self.backups.setdefault(path, original)
            write(path, content)

    def restart(self):
        command([SSHD, "-t"], "OpenSSH 配置校验失败")
        if self.socket:
            ctl("daemon-reload")
            # The helper runs outside ssh.service. KillMode=process preserves sessions.
            ctl("stop", self.service, self.socket)
            ctl("start", self.socket)
            ctl("start", self.service)
        else:
            ctl("reload", self.service)

    def revert(self):
        for path, original in reversed(list(self.backups.items())):
            if original is None:
                if path.exists():
                    path.unlink()
            else:
                write(path, original)
        if self.reload_needed:
            self.restart()
        if self.shadow:
            user, hashed, day = self.shadow
            command(["chpasswd", "-e"], "无法恢复原密码", (user + ":" + hashed + "\n").encode())
            command(["chage", "-d", day or "-1", user], "无法恢复密码修改日期")

    def password(self, req):
        user, password = req["user"], req["password"]
        for row in Path("/etc/shadow").read_text().splitlines():
            fields = row.split(":")
            if fields[0] == user:
                self.shadow = (user, fields[1], fields[2])
                break
        if not self.shadow:
            raise Refused("仅支持本机 shadow 账户")
        command(["chpasswd"], "系统密码策略拒绝了新密码", (user + ":" + password + "\n").encode())

    def configure(self, req):
        self.service = next((s for s in ("ssh.service", "sshd.service") if active(s)), None)
        if not self.service:
            raise Refused("未发现运行中的 OpenSSH systemd 服务")
        command([SSHD, "-t"], "现有 OpenSSH 配置未通过校验")
        files = list(configs(MAIN, set()))
        before = effective()
        if req["operation"] == "key-only":
            for path in files:
                if re.search(r"(?im)^\s*Match(?:\s|=)", path.read_text()):
                    raise Refused("存在 Match 条件，请先手工核对各账户的认证策略")
            if dict(before).get("authenticationmethods") not in ("any", "publickey"):
                raise Refused("检测到自定义多因素认证策略，请先手工核对")
            # ChallengeResponseAuthentication is also understood by older OpenSSH.
            policy = b"PubkeyAuthentication yes\nPasswordAuthentication no\nChallengeResponseAuthentication no\nAuthenticationMethods publickey\n"
            current = dict(before)
            if not (current.get("authenticationmethods") == "publickey"
                    and current.get("pubkeyauthentication") == "yes"
                    and current.get("passwordauthentication") == "no"
                    and current.get("kbdinteractiveauthentication", current.get("challengeresponseauthentication")) == "no"):
                self.replace(MAIN, policy + MAIN.read_bytes())
            result = dict(effective())
            if (result.get("authenticationmethods") != "publickey" or
                    result.get("pubkeyauthentication") != "yes" or
                    result.get("passwordauthentication") != "no" or
                    result.get("kbdinteractiveauthentication", result.get("challengeresponseauthentication")) != "no"):
                raise Refused("未能确认仅公钥认证已生效")
        else:
            self.port(req, files, before)
        self.reload_needed = True
        self.restart()
        if req["operation"] == "port":
            # A successful systemctl reload can return before sshd has rebound.
            for attempt in range(20):
                listeners = command(["ss", "-H", "-ltn"], "需要 ss 检查端口占用")
                ports = {row.split()[3].rsplit(":", 1)[-1] for row in listeners.splitlines()}
                if str(req["oldPort"]) not in ports and str(req["port"]) in ports:
                    break
                time.sleep(0.15)
            else:
                raise Refused("实际监听端口与新配置不一致")

    def port(self, req, files, before):
        old, new = str(req["oldPort"]), str(req["port"])
        ports = {v for k, v in before if k == "port"}
        if old not in ports or new in ports:
            raise Refused("当前端口和 OpenSSH 配置不一致，或新端口已配置")
        listening = command(["ss", "-H", "-ltn"], "需要 ss 检查端口占用")
        if any(line.split()[3].endswith(":" + new) for line in listening.splitlines()):
            raise Refused("所选 TCP 端口已占用")
        self.socket = next((s for s in ("ssh.socket", "sshd.socket") if active(s)), None)
        if self.socket:
            if ctl("show", "-p", "KillMode", "--value", self.service).strip() != "process":
                raise Refused("当前 socket 服务无法在切换时保留 SSH 会话")
            # Explicit override keeps the existing bind addresses on socket-activated hosts.
            listeners = ctl("show", "-p", "Listen", "--value", self.socket).splitlines()
            addresses = []
            matched = False
            for line in listeners:
                match = re.fullmatch(r"([0-9.a-fA-F:\[\]%]+):(\d+) \(Stream\)", line)
                if not match:
                    raise Refused("SSH socket 使用自定义监听地址，请手工核对")
                addr, port = match.groups()
                matched |= port == old
                addresses.append("ListenStream=" + addr + ":" + (new if port == old else port))
            if not matched:
                raise Refused("当前端口与 SSH socket 监听端口不一致")
            folder = Path("/etc/systemd/system") / (self.socket + ".d")
            folder.mkdir(exist_ok=True)
            self.replace(folder / "99-local-vps-panel-port.conf",
                         ("[Socket]\nListenStream=\n" + "\n".join(addresses) + "\n").encode())
        pattern = re.compile(rb"(?im)^([ \t]*Port(?:[ \t]*=[ \t]*|[ \t]+))" + old.encode() + rb"(?=[ \t#\r]*$|[ \t]*#)")
        found = False
        for path in files:
            data, count = pattern.subn(lambda m: m[1] + new.encode(), path.read_bytes())
            if count:
                found = True
                self.replace(path, data)
        if not found:
            self.replace(MAIN, ("Port " + new + "\n").encode() + MAIN.read_bytes())
        after = effective()
        if {v for k, v in after if k == "port"} != (ports - {old}) | {new}:
            raise Refused("未能保留现有 SSH 多端口配置")
        expected = {v.rsplit(":", 1)[0] + ":" + new if v.endswith(":" + old) else v
                    for k, v in before if k == "listenaddress"}
        if {v for k, v in after if k == "listenaddress"} != expected:
            raise Refused("SSH ListenAddress 指定了独立端口，请手工核对")


def main():
    os.umask(0o077)
    req = json.loads(sys.stdin.readline())
    if os.getuid() or not re.fullmatch("[0-9a-f]{32}", req["id"]):
        raise Refused("需要通过 root 账户管理 SSH")
    with open("/run/local-vps-panel-sshd.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        RECEIPTS.mkdir(parents=True, exist_ok=True, mode=0o700)
        receipt = RECEIPTS / req["id"]
        in_progress = receipt.with_suffix(".pending")
        if req["operation"] == "recover":
            emit("committed" if receipt.exists() else
                 "uncertain" if in_progress.exists() else "original")
            return
        in_progress.touch(exist_ok=False)
        change = Change()
        try:
            if req["operation"] == "password":
                change.password(req)
            else:
                change.configure(req)
            emit("ready")
            if not select.select([sys.stdin], [], [], 75)[0] or sys.stdin.readline().strip() != "commit":
                raise Refused("新连接未得到确认")
            in_progress.rename(receipt)
        except Exception as ex:
            try:
                change.revert()
            except Exception:
                emit("uncertain", "远端回滚未完成，请通过服务商控制台核对")
                return
            in_progress.unlink()
            emit("original", str(ex) if isinstance(ex, Refused) else "远端依赖或配置检查失败")
            return
        emit("committed")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(1)
