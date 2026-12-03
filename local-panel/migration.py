"""Portable AEAD-encrypted migration bundle (.vpspack) with embedded SSH keys."""

import base64
import copy
from datetime import datetime, timezone
import gzip
import io
import json
import os
import re
import secrets
import tempfile
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from nodes import hostname, port_number
from policies import META, inventory, workspace

MAGIC_V1 = b"VPS1"
MAGIC_V2 = b"VPS2"
MAX_BUNDLE_BYTES = 3 * 1024 * 1024
MAX_PLAIN_BYTES = 16 * 1024 * 1024
MAX_SSH_KEY_BYTES = 32 * 1024


def _derive_key(password, salt):
    if not isinstance(password, str) or not 1 <= len(password) <= 1024:
        raise ValueError("请输入有效密码（最多 1024 个字符）")
    return Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(password.encode())


def _bounded_gunzip(compressed):
    with gzip.GzipFile(fileobj=io.BytesIO(compressed), mode="rb") as gz:
        data = gz.read(MAX_PLAIN_BYTES + 1)
    if len(data) > MAX_PLAIN_BYTES:
        raise ValueError("迁移包解压体积超出安全限制")
    return data


def _validate_records(records):
    if not isinstance(records, dict):
        raise ValueError("迁移包数据结构无效")
    for mid, item in records.items():
        if mid == META:
            if not isinstance(item, dict):
                raise ValueError("工作区设置格式无效")
            continue
        if not isinstance(item, dict) or item.get("id") != mid:
            raise ValueError("机器记录编号不匹配")
        for field in ("name", "host", "port", "user", "auth", "nodes"):
            if field not in item:
                raise ValueError("机器记录缺少必要字段")
        hostname(item["host"])
        port_number(item["port"])
        if item["auth"] not in ("password", "key") or not isinstance(
            item["nodes"], list
        ):
            raise ValueError("机器认证方式或节点列表无效")


def hydrate_embedded_keys(records):
    """Opportunistically embed readable local SSH private key files into machine records."""
    changed = False
    for machine in inventory(records):
        if (
            machine.get("auth") != "key"
            or machine.get("privateKey")
            or not machine.get("keyfile")
        ):
            continue
        path = Path(machine["keyfile"]).expanduser()
        if not path.is_file():
            continue
        try:
            raw = path.read_bytes()
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if 0 < len(raw) <= MAX_SSH_KEY_BYTES and text.strip():
            machine["privateKey"] = text.replace("\r\n", "\n").strip() + "\n"
            if not machine.get("keyName"):
                machine["keyName"] = path.name[:64]
            changed = True
    return changed


def export_bundle(vault, password="", include_keys=True):
    """Pack vault records and optional referenced SSH private keys into a VPS2 archive."""
    if vault.data is None or vault.key is None:
        raise ValueError("请先解锁资料库")
    if hydrate_embedded_keys(vault.data):
        vault.save(vault.data)
    records = copy.deepcopy(vault.data)
    if META in records and isinstance(records[META], dict):
        records[META].pop("deliveries", None)
    ssh_keys = {}
    if include_keys:
        for machine in inventory(records):
            if machine.get("auth") != "key":
                continue
            inline = str(machine.get("privateKey") or "")
            if inline.strip():
                raw = inline.encode("utf-8")
                if 0 < len(raw) <= MAX_SSH_KEY_BYTES:
                    name = str(
                        machine.get("keyName")
                        or (Path(machine["keyfile"]).name if machine.get("keyfile") else "")
                        or "id_key"
                    )[:64]
                    ssh_keys[machine["id"]] = {
                        "name": name,
                        "data": base64.b64encode(raw).decode(),
                    }
                continue
            if not machine.get("keyfile"):
                continue
            path = Path(machine["keyfile"]).expanduser()
            if not path.is_file():
                continue
            raw = path.read_bytes()
            if 0 < len(raw) <= MAX_SSH_KEY_BYTES:
                ssh_keys[machine["id"]] = {
                    "name": path.name[:64],
                    "data": base64.b64encode(raw).decode(),
                }
    else:
        for machine in inventory(records):
            machine.pop("privateKey", None)
    payload = {
        "version": 2,
        "exportedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "records": records,
        "sshKeys": ssh_keys,
    }
    compressed = gzip.compress(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(),
        compresslevel=6,
    )
    salt = secrets.token_bytes(16)
    key = _derive_key(password, salt) if password else vault.key
    if not password:
        salt = vault.salt
    header = MAGIC_V2 + salt
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(key).encrypt(nonce, compressed, header)
    return base64.b64encode(header + nonce + ciphertext).decode()


def unpack_bundle(blob_b64, password):
    """Decrypt and validate either a VPS2 (.vpspack) bundle or legacy VPS1 (.enc) backup."""
    if not isinstance(blob_b64, str) or not blob_b64:
        raise ValueError("请选择要导入的迁移包文件")
    try:
        raw = base64.b64decode(blob_b64, validate=True)
    except Exception:
        raise ValueError("文件编码无效，请选择 .vpspack 或 .enc 文件") from None
    if len(raw) < 48 or len(raw) > MAX_BUNDLE_BYTES:
        raise ValueError("迁移包文件大小异常")
    magic, salt, nonce, body = raw[:4], raw[4:20], raw[20:32], raw[32:]
    if magic not in (MAGIC_V1, MAGIC_V2):
        raise ValueError("不支持的文件格式，仅支持 .vpspack 或 inventory.enc")
    key = _derive_key(password, salt)
    try:
        plain = AESGCM(key).decrypt(nonce, body, raw[:20])
    except InvalidTag:
        raise ValueError("解密失败：迁移包密码错误或文件已损坏") from None
    if magic == MAGIC_V1:
        if len(plain) > MAX_PLAIN_BYTES:
            raise ValueError("备份文件体积超出限制")
        records = json.loads(plain)
        ssh_keys = {}
    else:
        bundle = json.loads(_bounded_gunzip(plain))
        if not isinstance(bundle, dict) or bundle.get("version") != 2:
            raise ValueError("迁移包版本不受支持")
        records = bundle.get("records")
        ssh_keys = bundle.get("sshKeys") or {}
        if not isinstance(ssh_keys, dict):
            raise ValueError("SSH 密钥归档格式无效")
    _validate_records(records)
    return records, ssh_keys


def _restore_ssh_keys(records, ssh_keys, data_dir):
    if not ssh_keys:
        return 0
    keys_dir = (data_dir / "keys").resolve()
    keys_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(keys_dir, 0o700)
    except OSError:
        pass
    restored = 0
    for mid, entry in ssh_keys.items():
        machine = records.get(mid)
        if (
            not machine
            or mid == META
            or machine.get("auth") != "key"
            or not isinstance(entry, dict)
        ):
            continue
        raw_name = Path(str(entry.get("name") or "id_key")).name
        safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", raw_name)[:48] or "id_key"
        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(mid))[:32]
        if not safe_id:
            continue
        raw_key = base64.b64decode(str(entry.get("data") or ""), validate=True)
        if not 0 < len(raw_key) <= MAX_SSH_KEY_BYTES:
            raise ValueError("嵌入的 SSH 私钥大小异常")
        target = (keys_dir / f"{safe_id}_{safe_name}").resolve()
        if target.parent != keys_dir:
            raise ValueError("检测到异常密钥路径")
        fd, tmp = tempfile.mkstemp(dir=keys_dir)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(raw_key)
                out.flush()
                os.fsync(out.fileno())
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        machine["keyfile"] = str(target)
        try:
            decoded_key = raw_key.decode("utf-8")
        except UnicodeDecodeError:
            decoded_key = ""
        if decoded_key.strip() and not machine.get("privateKey"):
            machine["privateKey"] = decoded_key.replace("\r\n", "\n").strip() + "\n"
        if not machine.get("keyName"):
            machine["keyName"] = safe_name
        restored += 1
    return restored


def apply_import(vault, blob_b64, bundle_password, mode="merge", new_master=""):
    """Import unpacked records and SSH keys into an unlocked or uninitialized vault."""
    imported_records, ssh_keys = unpack_bundle(blob_b64, bundle_password)
    restored_keys = _restore_ssh_keys(imported_records, ssh_keys, vault.path.parent)
    embedded_keys = sum(
        1
        for m in inventory(imported_records)
        if m.get("auth") == "key" and bool(str(m.get("privateKey") or "").strip())
    )
    missing_keys = sum(
        1
        for m in inventory(imported_records)
        if m.get("auth") == "key"
        and not str(m.get("privateKey") or "").strip()
        and (not m.get("keyfile") or not Path(m["keyfile"]).expanduser().is_file())
    )
    if vault.key is None:
        master = new_master or bundle_password
        salt = secrets.token_bytes(16)
        vault.key = _derive_key(master, salt)
        vault.salt = salt
        final_records = imported_records
    elif mode == "replace":
        final_records = imported_records
    elif mode == "merge":
        final_records = copy.deepcopy(vault.data)
        for mid, machine in imported_records.items():
            if mid != META:
                final_records[mid] = machine
        if META in imported_records:
            dst = workspace(final_records)
            src = imported_records[META]
            for group in (
                "users",
                "templates",
                "certs",
                "channels",
                "rules",
                "schedules",
                "chains",
                "geo",
            ):
                if isinstance(src.get(group), dict):
                    dst.setdefault(group, {}).update(copy.deepcopy(src[group]))
            for single in ("theme", "preferences"):
                if src.get(single) and not dst.get(single):
                    dst[single] = copy.deepcopy(src[single])
    else:
        raise ValueError("请选择有效的导入模式")

    machines = inventory(final_records if mode != "merge" else imported_records)
    nodes_count = sum(len(m.get("nodes", [])) for m in machines)
    vault.save(final_records)
    return {
        "machines": len(machines),
        "nodes": nodes_count,
        "sshKeys": max(restored_keys, embedded_keys),
        "missingKeys": missing_keys,
    }
