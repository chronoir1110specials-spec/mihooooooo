import copy
import json
import os
import secrets
import tempfile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt


class Vault:
    """Single-process, atomically replaced encrypted inventory."""

    def __init__(self, path):
        self.path = path
        self.key = self.salt = self.data = None

    def unlock(self, password):
        if not isinstance(password, str) or not 1 <= len(password) <= 1024:
            raise ValueError("请输入主密码")
        existing = self.path.exists()
        if existing:
            raw = self.path.read_bytes()
            if raw[:4] != b"VPS1":
                raise ValueError("数据文件格式异常")
            salt = raw[4:20]
        else:
            if len(password) < 12:
                raise ValueError("首次创建时主密码至少 12 个字符")
            salt = secrets.token_bytes(16)
        key = Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(password.encode())
        try:
            data = (
                json.loads(AESGCM(key).decrypt(raw[20:32], raw[32:], raw[:20]))
                if existing
                else {}
            )
        except InvalidTag:
            raise ValueError("主密码错误或文件损坏") from None
        self.key, self.salt, self.data = key, salt, data
        if not existing:
            self.save(data)

    def save(self, data):
        header = b"VPS1" + self.salt
        nonce = secrets.token_bytes(12)
        payload = AESGCM(self.key).encrypt(
            nonce, json.dumps(data, separators=(",", ":")).encode(), header
        )
        fd, tmp = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(header + nonce + payload)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, self.path)
            self.data = copy.deepcopy(data)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def rekey(self, current, password):
        if not isinstance(password, str) or not 12 <= len(password) <= 1024:
            raise ValueError("新主密码至少 12 个字符")
        original = (self.key, self.salt, self.data)
        self.unlock(current)
        self.salt = secrets.token_bytes(16)
        self.key = Scrypt(salt=self.salt, length=32, n=2**17, r=8, p=1).derive(
            password.encode()
        )
        try:
            self.save(self.data)
        except Exception:
            self.key, self.salt, self.data = original
            raise

    def lock(self):
        self.key = self.salt = self.data = None
