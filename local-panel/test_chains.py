import contextlib
import copy
import unittest
import uuid
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlsplit

import yaml

from chains import chain_action, plans
from policies import entitled


class ChainsTest(unittest.TestCase):
    def setUp(self):
        self.records = {
            name: {
                "id": name,
                "name": name,
                "pin": name,
                "host": name + ".test",
                "port": 22,
                "nodes": [],
            }
            for name in ("entry", "exit1", "exit2")
        }
        self.data = {
            "key": uuid.uuid4().hex,
            "entry": "entry",
            "exits": [{"machine": "exit1"}, {"machine": "exit2"}],
        }
        self.installs = {}
        self.fail_verify = {"exit2"}
        self.patch("connection", lambda machine: contextlib.nullcontext(machine))
        self.patch("deploy", self.install)
        self.patch("service", self.service)
        self.patch("run", self.run_command)
        self.patch("proxy_egress", self.verify)
        self.patch("sync_machine", lambda *a, **kw: None)

    def patch(self, name, replacement):
        patcher = patch("chains." + name, replacement)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_command(self, machine, cmd, **kw):
        if cmd.startswith("set -e"):
            return "22\n443"
        if "socket.create_connection" in cmd:
            return ""
        return "192.0.2." + machine["id"][-1]

    def install(self, machine, node):
        if machine["id"] == "entry":
            self.assertEqual(node["config"]["rules"], ["MATCH,VPS-EXIT"])
        # The remote installer only accepts the same payload on retry.
        self.assertEqual(
            self.installs.setdefault(node["id"], node["config"]), node["config"]
        )

    def service(self, machine, node, action):
        self.assertIn(node["id"], self.installs)
        if action == "uninstall":
            del self.installs[node["id"]]
        return "active"

    def verify(self, node):
        name = "exit1" if "exit1" in node["proxy"]["name"] else "exit2"
        return ("192.0.2.99" if name in self.fail_verify else "192.0.2." + name[-1], 25)

    def call(self, action, **kw):
        # Re-open the snapshot on every action, as the HTTP handler does.
        def save(records):
            self.records = copy.deepcopy(records)

        return chain_action(
            action, {**self.data, **kw}, copy.deepcopy(self.records), save
        )

    def test_retry_after_partial_deployment(self):
        view = self.call("chain-create")
        self.assertEqual([r["phase"] for r in view["routes"]], ["已验证", "待重试"])
        self.assertNotIn("pendingEntry", str(view))
        self.assertEqual(len(self.records["entry"]["nodes"]), 1)
        self.assertFalse(entitled({}, {}, self.records["exit2"]["nodes"][0]))
        with self.assertRaises(ValueError):
            self.call("chain-export")
        route = view["routes"][0]
        parsed = urlsplit(
            self.call(
                "chain-export", format="shadowrocket", entryNode=route["entryNode"]
            )
        )
        node = self.records["entry"]["nodes"][0]
        self.assertEqual(
            (parsed.scheme, parsed.hostname, parsed.port, parsed.username),
            ("vless", "entry.test", route["entryPort"], node["proxy"]["uuid"]),
        )
        self.assertEqual(unquote(parsed.fragment), route["name"])
        query = parse_qs(parsed.query)
        self.assertEqual(query["pbk"], [node["proxy"]["reality-opts"]["public-key"]])
        self.assertEqual(query["sid"], [node["proxy"]["reality-opts"]["short-id"]])
        for ident in (view["routes"][1]["entryNode"], node["exitNode"]):
            with self.assertRaises(ValueError):
                self.call("chain-export", format="shadowrocket", entryNode=ident)
        staged = plans(self.records)[self.data["key"]]["routes"][1]["entryNode"]
        self.fail_verify.clear()
        self.call("chain-create")
        self.assertEqual(len(self.installs), 4)
        self.assertEqual(self.records["entry"]["nodes"][1]["id"], staged)
        doc = yaml.safe_load(self.call("chain-export"))
        self.assertEqual([n["server"] for n in doc["proxies"]], ["entry.test"] * 2)
        self.assertEqual([n["port"] for n in doc["proxies"]], [20000, 20001])
        self.call("chain-remove")
        self.assertFalse(self.installs)
        self.assertEqual(self.call("chain-list"), [])

    def test_preflight_rejects_duplicate_host_and_conflicting_port(self):
        with self.assertRaisesRegex(ValueError, "已占用"):
            self.call("chain-create", firstPort=443)
        self.records["exit1"]["pin"] = self.records["entry"]["pin"]
        with self.assertRaisesRegex(ValueError, "不同 SSH 主机"):
            self.call("chain-create")
        self.assertFalse(self.installs)


if __name__ == "__main__":
    unittest.main()
