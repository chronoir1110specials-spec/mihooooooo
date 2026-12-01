import copy
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import yaml
from app import State
from cloud import warp_template
from control import parse_certificate
from endpoints import endpoints
from meter import count
from nodes import managed_node, tls_identity
from policies import META, desired, document, workspace
from subscription import Subscription
from vault import Vault


class ControlTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.vault = Vault(Path(self.folder.name) / "inventory.enc")
        self.vault.unlock("test master passphrase")
        self.app = State(self.vault)
        self.mid = self.app.action(
            "save",
            {
                "name": "test",
                "host": "127.0.0.1",
                "port": 22,
                "user": "root",
                "auth": "password",
                "secret": "test password",
                "region": "JP",
                "tags": ["home"],
            },
        )
        records = copy.deepcopy(self.vault.data)
        node = managed_node(records[self.mid], "shadowsocks", 31443, "localhost")
        node["status"] = "运行中"
        self.nid = node["id"]
        records[self.mid]["nodes"].append(node)
        self.vault.save(records)

    def user(self, **extras):
        return self.app.action(
            "user-save", {"name": "Reader", "nodes": [self.nid], **extras}
        )

    def acknowledge(self):
        records = copy.deepcopy(self.vault.data)
        m = records[self.mid]
        n = m["nodes"][0]
        cfg, ids = desired(records, m, n)
        n["appliedUsers"] = ids
        self.vault.save(records)
        return cfg

    def test_user_credentials_policy_and_template(self):
        uid = self.user(
            nodes=[],
            filters={
                "regions": ["JP"],
                "protocols": ["shadowsocks"],
                "tags": ["home"],
                "pattern": "test",
            },
        )
        records = self.vault.data
        u = workspace(records)["users"][uid]
        with self.assertRaises(ValueError):
            document(records, u)
        cfg = self.acknowledge()
        self.assertIn("u" + uid, cfg["listeners"][0]["users"])
        records = self.vault.data
        generated = yaml.safe_load(document(records, workspace(records)["users"][uid]))
        self.assertNotEqual(
            generated["proxies"][0]["password"],
            records[self.mid]["nodes"][0]["proxy"]["password"],
        )
        template = self.app.action(
            "template-save",
            {
                "kind": "client",
                "name": "select",
                "body": "proxy-groups:\n- name: ALL\n  type: select\n  proxies: [$NODES]\nrules:\n- MATCH,ALL",
            },
        )
        self.user(key=uid, template=template)
        doc = yaml.safe_load(
            document(self.vault.data, workspace(self.vault.data)["users"][uid])
        )
        self.assertEqual(doc["proxy-groups"][0]["proxies"], [doc["proxies"][0]["name"]])
        self.user(key=uid, expires="2001-01-01T00:00:00Z")
        self.assertNotIn("u" + uid, self.acknowledge()["listeners"][0]["users"])

    def test_subscription_isolation_rotation_lock(self):
        uid = self.user()
        self.acknowledge()
        server = ThreadingHTTPServer(("127.0.0.1", 0), Subscription)
        server.state = self.app
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}/"
        token = self.app.action("user-link", {"key": uid})
        with urllib.request.urlopen(base + "sub/" + token + "/info") as response:
            info = json.load(response)
            self.assertEqual(info["name"], "Reader")
        with urllib.request.urlopen(base + "sub/" + token) as response:
            self.assertIn("Subscription-Userinfo", response.headers)
            self.assertIn("2022-blake3", response.read().decode())
        for url in ["api/list", "sub/invalid"]:
            with self.assertRaises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(base + url)
            self.assertEqual(err.exception.code, 404)
            err.exception.close()
        self.app.action("user-rotate", {"key": uid})
        with self.assertRaises(urllib.error.HTTPError) as invalid:
            urllib.request.urlopen(base + "sub/" + token)
        invalid.exception.close()
        self.vault.lock()
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(base + "sub/" + token)
        self.assertEqual(err.exception.code, 503)
        err.exception.close()

    def test_meter_restarts_and_quota(self):
        state = {"bytes": [0, 0], "users": {}, "active": {}}

        def snap(up, down):
            return {
                "uploadTotal": up,
                "downloadTotal": down,
                "connections": [
                    {
                        "id": "a",
                        "upload": up,
                        "download": down,
                        "metadata": {"inboundUser": "a"},
                    }
                ],
            }

        count(state, snap(30, 10))
        count(state, snap(50, 15))
        count(state, dict(uploadTotal=0, downloadTotal=0, connections=[]))
        count(state, snap(5, 3))
        self.assertEqual(state["users"]["a"], [55, 18])
        self.assertEqual(state["bytes"], [55, 18])
        uid = self.user(quota=50)
        self.acknowledge()
        records = self.vault.data
        u = workspace(records)["users"][uid]
        u["usage"][self.nid] = 73
        with self.assertRaises(ValueError):
            document(records, u)

    def test_storage_rekey_and_cert(self):
        pem, key, _ = tls_identity("localhost")
        other = tls_identity("localhost")[1]
        with self.assertRaises(ValueError):
            parse_certificate(pem, other)
        cert = self.app.action(
            "cert-import", dict(name="test", pem=pem, privateKey=key)
        )
        self.assertNotIn(key, str(self.app.action("catalog", {})))
        self.app.action(
            "change-password",
            {
                "current": "test master passphrase",
                "password": "updated secure password",
            },
        )
        self.vault.lock()
        with self.assertRaises(ValueError):
            self.vault.unlock("test master passphrase")
        self.vault.unlock("updated secure password")
        self.assertIn(cert, self.vault.data[META]["certs"])

    def test_custom_endpoints(self):
        out = endpoints("203.0.113.8:443#Primary\n[2001:db8::1]:8443#IPv6", None, 443)
        self.assertEqual([e["port"] for e in out], [443, 8443])

    def test_warp_exchange_contract(self):
        result = {
            "id": "fixture",
            "token": "fixture",
            "config": {
                "client_id": "AQID",
                "peers": [
                    {"public_key": "fixture", "endpoint": {"v4": "192.0.2.1:2408"}}
                ],
                "interface": {"addresses": {"v4": "10.0.0.2", "v6": "2001:db8::2"}},
            },
        }
        for protocol in ["wireguard", "masque"]:
            with patch(
                "cloud.urllib.request.urlopen",
                side_effect=lambda *a, **k: io.BytesIO(json.dumps(result).encode()),
            ) as req:
                tpl = yaml.safe_load(warp_template(protocol, "test-jwt", True))
                self.assertEqual(tpl["proxies"][0]["type"], protocol)
                self.assertEqual(req.call_count, 1 if protocol == "wireguard" else 2)


if __name__ == "__main__":
    unittest.main()
