import re
import hmac
import json
import mimetypes
from datetime import datetime
from pathlib import Path
import yaml

DIST = Path(__file__).with_name("dist")
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit
from nodes import NoActiveNodes
from policies import META, document, now


class Subscription(BaseHTTPRequestHandler):
    """Only subscription data is exposed by this listener; there are no administration routes."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        state = self.server.state
        # Vault publishes complete snapshots atomically; subscriptions do not wait for SSH.
        data = state.vault.data
        if data is None:
            return self.send_error(503, "Vault locked")
        settings = data.get(META, {})
        parts = urlsplit(self.path).path.strip("/").split("/")
        if (
            len(parts) == 2
            and parts[0] == "assets"
            and re.fullmatch(r"[\w.-]+\.(js|css)", parts[1])
        ):
            path = DIST / "assets" / parts[1]
            if not path.is_file():
                return self.send_error(404)
            blob = path.read_bytes()
            self.send_response(200)
            self.send_header(
                "Content-Type",
                mimetypes.guess_type(path)[0] or "application/octet-stream",
            )
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(blob)))
            self.end_headers()
            self.wfile.write(blob)
            return
        if (
            len(parts) == 2
            and parts[0] == "rules"
            and re.fullmatch(r"[a-f0-9]{64}\.mrs", parts[1])
        ):
            if not any(
                v.get("digest") == parts[1][:-4]
                for v in settings.get("rules", {}).values()
            ):
                return self.send_error(404)
            path = state.vault.path.parent / "rules" / parts[1]
            if not path.is_file():
                return self.send_error(404)
            blob = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(blob)))
            self.end_headers()
            self.wfile.write(blob)
            return
        prefix = settings.get("preferences", {}).get("path", "sub")
        if (
            len(parts) not in (2, 3)
            or parts[0] != prefix
            or (len(parts) == 3 and parts[2] not in {"portal", "info"})
        ):
            return self.send_error(404)
        user = next(
            (
                u
                for u in settings.get("users", {}).values()
                if hmac.compare_digest(parts[1].encode(), u["token"].encode())
            ),
            None,
        )
        if (
            not user
            or not user["enabled"]
            or (user["expires"] and user["expires"] <= now())
            or (user["quota"] and sum(user["usage"].values()) >= user["quota"])
        ):
            return self.send_error(404)
        try:
            content = document(data, user)
        except NoActiveNodes:
            if len(parts) == 2:
                return self.send_error(409, "No synchronized nodes")
            content = "proxies: []"
        except ValueError:
            return self.send_error(409, "Invalid subscription configuration")
        used = sum(user["usage"].values())
        kind = "application/yaml; charset=utf-8"
        if len(parts) == 3 and parts[2] == "info":
            kind = "application/json; charset=utf-8"
            content = json.dumps(
                {
                    "theme": settings.get("theme", {}),
                    "name": user["name"],
                    "used": used,
                    "quota": user["quota"],
                    "expires": user["expires"],
                    "nodes": [n["name"] for n in yaml.safe_load(content)["proxies"]],
                },
                ensure_ascii=False,
            )
        elif len(parts) == 3:
            kind = "text/html; charset=utf-8"
            content = (DIST / "portal.html").read_text()
        body = content.encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "private, no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'",
        )
        self.send_header("Referrer-Policy", "no-referrer")
        expire = (
            int(datetime.fromisoformat(user["expires"]).timestamp())
            if user["expires"]
            else 0
        )
        self.send_header("Profile-Update-Interval", "12")
        self.send_header(
            "Subscription-Userinfo",
            f"upload=0; download={used}; total={user['quota']}; expire={expire}",
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
