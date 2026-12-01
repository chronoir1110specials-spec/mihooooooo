import functools
import gzip
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

from remote import verified_download


@functools.lru_cache(maxsize=12)
def _published(repo, tag, window):
    url = f"https://api.github.com/repos/{repo}/releases/" + (
        "latest" if tag == "latest" else "tags/" + tag
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=20) as r:
                info = json.load(r)
            return info["tag_name"], {a["name"]: a for a in info["assets"]}
        except Exception:
            if attempt == 2:
                result = subprocess.run(
                    [
                        "curl",
                        "--fail",
                        "--silent",
                        "--show-error",
                        "--compressed",
                        "--retry",
                        "2",
                        "--max-time",
                        "25",
                        url,
                    ],
                    capture_output=True,
                    timeout=85,
                )
                if result.returncode:
                    raise ValueError("暂时无法读取官方发行列表，请重试") from None
                info = json.loads(result.stdout)
                return info["tag_name"], {a["name"]: a for a in info["assets"]}


def published(repo, tag):
    return _published(repo, tag, int(time.time() // 600) if tag == "latest" else 0)


def download_asset(assets, name):
    a = assets.get(name, {})
    digest = (a.get("digest") or "").removeprefix("sha256:")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("未找到可校验的官方发行文件 " + name)
    return verified_download(a["browser_download_url"], digest)


def tool(name):
    installed = shutil.which(name)
    if installed:
        return installed
    system = platform.system().lower()
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64"}.get(
        platform.machine()
    )
    if not arch or system not in ("linux", "darwin"):
        raise ValueError("本机架构暂无工具发行包")
    root = Path.home() / ".cache/local-vps-panel/tools"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    version = "v1.19.34" if name == "mihomo" else "v4.26.0"
    target = root / (name + "-" + version)
    if target.is_file():
        return str(target)
    if name == "mihomo":
        _, assets = published("MetaCubeX/mihomo", version)
        suffix = arch + "-compatible" if arch == "amd64" and system == "linux" else arch
        blob = gzip.decompress(
            download_asset(assets, f"mihomo-{system}-{suffix}-{version}.gz")
        )
    elif name == "lego":
        _, assets = published("go-acme/lego", version)
        packed = download_asset(assets, f"lego_{version}_{system}_{arch}.tar.gz")
        with tarfile.open(fileobj=io.BytesIO(packed), mode="r:gz") as gz:
            blob = gz.extractfile("lego").read()
    else:
        raise ValueError("未知工具")
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as f:
        f.write(blob)
    os.chmod(f.name, 0o700)
    os.replace(f.name, target)
    return str(target)


def compile_rules(item, folder):
    kind = item["behavior"]
    if kind not in {"ipcidr", "domain"}:
        raise ValueError("MRS 支持 domain 或 ipcidr")
    directory = folder / "rules"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        src, dst = Path(tmp) / "rules", Path(tmp) / "result.mrs"
        src.write_text(item["text"])
        result = subprocess.run(
            [tool("mihomo"), "convert-ruleset", kind, "text", str(src), str(dst)],
            capture_output=True,
            timeout=60,
        )
        if result.returncode or not dst.exists() or dst.stat().st_size < 8:
            raise ValueError("规则集编译失败")
        digest = hashlib.sha256(dst.read_bytes()).hexdigest()
        os.replace(dst, directory / (digest + ".mrs"))
        item["digest"] = digest


def geotags(blob):
    """Read only country_code (field 1) from GeoIPList or GeoSiteList entries."""

    def varint(pos):
        value = 0
        for shift in range(0, 64, 7):
            b = blob[pos]
            pos += 1
            value |= (b & 127) << shift
            if b < 128:
                return value, pos
        raise ValueError("GeoData 格式异常")

    tags = set()
    p = 0
    while p < len(blob):
        key, p = varint(p)
        if key != 10:
            raise ValueError("GeoData 列表格式异常")
        length, p = varint(p)
        end = p + length
        if end > len(blob):
            raise ValueError("GeoData 数据截断")
        if length and blob[p] == 10:
            n, start = varint(p + 1)
            if start + n <= end:
                tags.add(blob[start : start + n].decode())
        p = end
    return sorted(tags)
