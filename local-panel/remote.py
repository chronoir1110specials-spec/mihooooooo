import base64
import contextlib
import functools
import gzip
import hashlib
import http.client
import os
import io
import json
import re
import shlex
import socket
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

import paramiko
from cryptography.hazmat.primitives import serialization

VERSION = "1.14.6"
HASHES = {
    "amd64": "273e16c1c7881bee94d71e2e38f5bbb5e14971995fd8dd4e145394bf6d23311b",
    "arm64": "7c38264607307de3d2d715f231833b329d84720da4cfd820400ff7ec7ca0d5ea",
}
INSTALLER = Path(__file__).with_name("install.sh")


def fingerprint(key):
    return "SHA256:" + base64.b64encode(
        hashlib.sha256(key.asbytes()).digest()
    ).decode().rstrip("=")


def probe(machine):
    with socket.create_connection(
        (machine["host"], machine["port"]), timeout=10
    ) as sock:
        with paramiko.Transport(sock) as transport:
            transport.start_client(timeout=10)
            return fingerprint(transport.get_remote_server_key())


class PinnedKey(paramiko.MissingHostKeyPolicy):
    def __init__(self, expected):
        self.expected = expected

    def missing_host_key(self, client, hostname, key):
        if not self.expected or fingerprint(key) != self.expected:
            raise ValueError("SSH 主机指纹不匹配，请核对服务器身份")


def load_private_key(raw_key, passphrase=""):
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise ValueError("缺少可用的 SSH 私钥")
    text = raw_key.replace("\r\n", "\n").strip() + "\n"
    pw = passphrase or None
    key_classes = tuple(
        getattr(paramiko, name)
        for name in ("Ed25519Key", "ECDSAKey", "RSAKey", "DSSKey")
        if hasattr(paramiko, name)
    )
    for cls in key_classes:
        try:
            return cls.from_private_key(io.StringIO(text), password=pw)
        except paramiko.PasswordRequiredException:
            raise ValueError("该 SSH 私钥受口令保护，请填写正确的私钥口令") from None
        except paramiko.SSHException:
            continue
    try:
        priv = serialization.load_pem_private_key(
            text.encode("utf-8"),
            password=passphrase.encode("utf-8") if passphrase else None,
        )
        openssh_pem = priv.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.OpenSSH,
            serialization.NoEncryption(),
        ).decode("utf-8")
    except TypeError:
        raise ValueError("该 SSH 私钥受口令保护，请填写正确的私钥口令") from None
    except ValueError as exc:
        if passphrase:
            raise ValueError("SSH 私钥口令错误或私钥格式无效") from None
        raise ValueError("无法解析 SSH 私钥，请使用 OpenSSH 或 PEM 格式私钥") from exc
    for cls in key_classes:
        try:
            return cls.from_private_key(io.StringIO(openssh_pem))
        except paramiko.SSHException:
            continue
    raise ValueError("不支持的 SSH 私钥算法类型")


@contextlib.contextmanager
def connection(machine):
    with paramiko.SSHClient() as client:
        client.set_missing_host_key_policy(PinnedKey(machine["pin"]))
        kwargs = {"look_for_keys": False, "allow_agent": False}
        if machine["auth"] == "key":
            inline_key = machine.get("privateKey") or ""
            if inline_key.strip():
                kwargs["pkey"] = load_private_key(
                    inline_key, machine.get("secret") or ""
                )
            else:
                key_path = (
                    Path(machine["keyfile"]).expanduser()
                    if machine.get("keyfile")
                    else None
                )
                if not key_path or not key_path.is_file():
                    raise ValueError(
                        "缺少已内嵌的 SSH 私钥且本机找不到原私钥路径，请编辑该机器重新导入私钥文件"
                    )
                raw_text = key_path.read_text(encoding="utf-8", errors="strict")
                kwargs["pkey"] = load_private_key(
                    raw_text, machine.get("secret") or ""
                )
        else:
            kwargs["password"] = machine["secret"]
        try:
            client.connect(
                machine["host"],
                port=machine["port"],
                username=machine["user"],
                timeout=12,
                banner_timeout=12,
                auth_timeout=12,
                **kwargs,
            )
        except paramiko.AuthenticationException:
            if machine["auth"] == "key" and "pkey" in kwargs:
                fp = fingerprint(kwargs["pkey"])
                raise ValueError(
                    f"SSH 公钥认证被服务器拒绝（当前密钥指纹 {fp}），请确认源电脑私钥正确并用新版本重新导出迁移包"
                ) from None
            raise
        yield client


def run(client, command, timeout=90):
    with client.get_transport().open_session(timeout=12) as channel:
        channel.set_combine_stderr(True)
        channel.exec_command(command)
        channel.shutdown_write()
        end, output = time.monotonic() + timeout, bytearray()
        while True:
            if channel.recv_ready():
                output.extend(channel.recv(8192))
                del output[:-8192]
            elif channel.exit_status_ready():
                break
            elif time.monotonic() > end:
                raise ValueError("远端操作超时，请使用同一条部署记录重试")
            else:
                time.sleep(0.05)
        message = output.decode(errors="replace").strip()
        if channel.recv_exit_status() != 0:
            # Avoid exposing config values or uncontrolled remote logs in the browser.
            public = [
                "所选端口已占用",
                "部署需要 root",
                "需要 systemd 240 或更新版本",
                "需要 systemd 247 或更新版本",
                "需要 python3 采集流量",
                "服务未监听所选端口",
                "缺少 ss 或 flock",
                "服务名称已占用",
                "存在同名未就绪实例",
            ]
            raise ValueError(
                next(
                    (s for s in public if s in message),
                    "远端命令失败，请检查 systemd 和系统日志",
                )
            )
        return message


@functools.lru_cache(maxsize=2)
def binary(arch):
    stem = f"sing-box-{VERSION}-linux-{arch}"
    url = f"https://github.com/SagerNet/sing-box/releases/download/v{VERSION}/{stem}.tar.gz"
    with (
        urllib.request.urlopen(url, timeout=60) as response,
        tempfile.TemporaryFile() as archive,
    ):
        sha = hashlib.sha256()
        while chunk := response.read(1024 * 1024):
            archive.write(chunk)
            sha.update(chunk)
        if sha.hexdigest() != HASHES[arch]:
            raise ValueError("发行包摘要校验失败")
        archive.seek(0)
        with tarfile.open(fileobj=archive, mode="r:gz") as tar:
            return tar.extractfile(stem + "/sing-box").read()


def verified_download(url, digest):
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("发行包摘要无效")
    folder = Path.home() / ".cache/local-vps-panel"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = folder / digest
    if target.exists():
        data = target.read_bytes()
        if hashlib.sha256(data).hexdigest() == digest:
            return data
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=60) as resp:
                data = resp.read()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("发行包摘要校验失败")
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
                f.write(data)
            os.replace(f.name, target)
            return data
        except (OSError, http.client.IncompleteRead):
            if attempt == 2:
                r = subprocess.run(
                    ["curl", "-fsSL", "--retry", "2", "--max-time", "110", url],
                    capture_output=True,
                    timeout=350,
                )
                if r.returncode or hashlib.sha256(r.stdout).hexdigest() != digest:
                    raise ValueError("发行包下载中断或摘要不符") from None
                with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
                    f.write(r.stdout)
                os.replace(f.name, target)
                return r.stdout
    raise ValueError("发行包下载失败")


@functools.lru_cache(maxsize=2)
def mihomo_binary(arch):
    assets = {
        "arm64": (
            "arm64",
            "daaf78a6240a282cdfd75bcbf98fe321f6bd52765cc29e79f344191198f0b50f",
        ),
        "amd64": (
            "amd64-compatible",
            "2763f5b414527f7baf6dc57e3f82f3ab561eedf34bfd7c2f2cde1f7e592efe06",
        ),
    }
    suffix, digest = assets[arch]
    url = f"https://github.com/MetaCubeX/mihomo/releases/download/v1.19.34/mihomo-linux-{suffix}-v1.19.34.gz"
    return gzip.decompress(verified_download(url, digest))


def transports(node):
    if node["protocol"] in {"tuic", "hysteria2", "shadowquic"}:
        return "u"
    if node["protocol"] in {"shadowsocks", "mixed", "socks"}:
        return "t u"
    return "t"


def deploy(client, node):
    env = run(client, "id -u && uname -s && uname -m").splitlines()
    if env[:2] != ["0", "Linux"]:
        raise ValueError("首版部署需要 Linux 的 root SSH 账号")
    arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(env[-1])
    if not arch:
        raise ValueError("暂时只支持 amd64 和 arm64")
    engine = node.get("engine", "sing-box")
    blob = mihomo_binary(arch) if engine == "mihomo" else binary(arch)
    stage = run(client, "umask 077 && mktemp -d /tmp/local-vps.XXXXXXXX")
    if not re.fullmatch(r"/tmp/local-vps\.[a-zA-Z0-9]{8}", stage):
        raise ValueError("远端临时目录异常")
    try:
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            for name, raw in [
                (engine, blob),
                ("server.json", json.dumps(node["config"]).encode()),
                ("install.sh", INSTALLER.read_bytes()),
                ("meter.py", INSTALLER.with_name("meter.py").read_bytes()),
            ]:
                sftp.putfo(io.BytesIO(raw), stage + "/" + name)
            sftp.chmod(stage + "/" + engine, 0o700)
        args = [
            "sh",
            stage + "/install.sh",
            stage,
            node["id"],
            str(node["port"]),
            transports(node),
            engine,
        ]
        run(client, shlex.join(args))
    finally:
        if client.get_transport() and client.get_transport().is_active():
            run(client, "rm -rf -- " + shlex.quote(stage))


def apply_config(client, node, config):
    stage = run(client, "umask 077 && mktemp -d /tmp/local-vps.XXXXXXXX")
    if not re.fullmatch(r"/tmp/local-vps\.[a-zA-Z0-9]{8}", stage) or not re.fullmatch(
        r"[a-f0-9]{32}", node["id"]
    ):
        raise ValueError("远端目录或实例编号异常")
    try:
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            payload = json.dumps(config).encode()
            sftp.putfo(io.BytesIO(payload), stage + "/candidate")
            sftp.putfo(
                io.BytesIO(INSTALLER.with_name("update-config.sh").read_bytes()),
                stage + "/apply",
            )
        run(
            client,
            shlex.join(
                [
                    "sh",
                    stage + "/apply",
                    stage,
                    node["id"],
                    node.get("engine", "sing-box"),
                    str(node["port"]),
                    transports(node),
                ]
            ),
        )
    finally:
        if client.get_transport() and client.get_transport().is_active():
            run(client, "rm -rf -- " + shlex.quote(stage))


def upgrade(client, node, operation, version):
    if not re.fullmatch(r"[a-f0-9]{32}", node["id"]):
        raise ValueError("无效实例")
    engine = node.get("engine", "sing-box")
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(run(client, "uname -m"))
    if not arch:
        raise ValueError("内核不支持此架构")
    blob = None
    if operation == "upgrade":
        from assets import published, download_asset

        if version != "latest" and not re.fullmatch(
            r"v[0-9]+\.[0-9]+\.[0-9]+", version
        ):
            raise ValueError("请输入稳定版本标签")
        tag, assets = published(
            "MetaCubeX/mihomo" if engine == "mihomo" else "SagerNet/sing-box", version
        )
        if engine == "mihomo":
            suffix = "amd64-compatible" if arch == "amd64" else arch
            name = f"mihomo-linux-{suffix}-{tag}.gz"
        else:
            name = f"sing-box-{tag[1:]}-linux-{arch}.tar.gz"
        packed = download_asset(assets, name)
        if engine == "mihomo":
            blob = gzip.decompress(packed)
        else:
            with tarfile.open(fileobj=io.BytesIO(packed), mode="r:gz") as t:
                blob = t.extractfile(name[:-7] + "/sing-box").read()
    stage = run(client, "umask 077 && mktemp -d /tmp/local-vps.XXXXXXXX")
    if not re.fullmatch(r"/tmp/local-vps\.[a-zA-Z0-9]{8}", stage):
        raise ValueError("临时目录异常")
    try:
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            if blob:
                sftp.putfo(io.BytesIO(blob), stage + "/new-core")
            sftp.putfo(
                io.BytesIO(INSTALLER.with_name("upgrade.sh").read_bytes()),
                stage + "/upgrade",
            )
        run(
            client,
            shlex.join(
                ["sh", stage + "/upgrade", stage, node["id"], engine, operation]
            ),
        )
        return run(
            client,
            shlex.join(
                [
                    "/opt/local-vps-panel/node-" + node["id"] + "/" + engine,
                    "-v" if engine == "mihomo" else "version",
                ]
            ),
        ).splitlines()[0]
    finally:
        if client.get_transport() and client.get_transport().is_active():
            run(client, "rm -rf -- " + shlex.quote(stage))
