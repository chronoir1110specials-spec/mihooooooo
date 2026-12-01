import contextlib
import copy
import tempfile
import unittest
from unittest.mock import patch

from app import view
from ssh_settings import change_ssh


class SshChangeTests(unittest.TestCase):
    def setUp(self):
        self.machine = dict(id="vps", name="example", host="192.0.2.1", port=22,
                            user="root", keyfile="", auth="password", secret="old",
                            pin="synthetic-pin", nodes=[])
        self.records = {"vps": self.machine}
        self.snapshots = []
        self.commands = []
        self.reply = "committed"
        self.connection = self.enter(patch("ssh_settings.connection",
                                           side_effect=lambda _: contextlib.nullcontext(object())))
        self.verify = self.enter(patch("ssh_settings.verify"))
        self.enter(patch("ssh_settings.run", side_effect=lambda _, cmd:
                         "0" if cmd == "id -u" else "a 123 b 22" if "printf" in cmd else "ready"))
        self.enter(patch("ssh_settings.transaction", self.transaction))

    def enter(self, resource):
        value = resource.start()
        self.addCleanup(resource.stop)
        return value

    def save(self, records):
        self.snapshots.append(copy.deepcopy(records))

    @contextlib.contextmanager
    def transaction(self, client, request):
        def read():
            if self.reply == "disconnect" and self.commands:
                raise EOFError()
            return {"state": self.reply if request["operation"] == "recover" or self.commands else "ready"}
        yield self, read

    def sendall(self, command):
        self.commands.append(command)

    def change(self, operation, **kwargs):
        return change_ssh(self.machine, dict(operation=operation, **kwargs), self.records, self.save)

    def test_password_commit_is_recoverable_and_secret_is_private(self):
        self.reply = "disconnect"
        with self.assertRaises(EOFError):
            self.change("password", password="new")
        self.assertEqual(self.machine["secret"], "old")
        self.assertEqual(self.machine["sshPending"]["updates"], {"secret": "new"})
        self.assertIs(view(self.machine)["sshPending"], True)
        self.assertNotIn("secret", view(self.machine))
        self.reply = "committed"
        self.change("recover")
        self.assertEqual(self.machine["secret"], "new")
        self.assertNotIn("sshPending", self.machine)

    def test_failed_verification_cancels_and_preserves_original(self):
        self.verify.side_effect = OSError("blocked")
        self.reply = "original"
        original = copy.deepcopy(self.machine)
        with self.assertRaisesRegex(ValueError, "已恢复原设置"):
            self.change("port", port=22000)
        self.assertEqual(self.machine, original)
        self.assertEqual(self.commands, [b"cancel\n"])

    def test_key_login_must_work_before_mutation(self):
        with tempfile.NamedTemporaryFile() as key:
            self.verify.side_effect = OSError("wrong key")
            with self.assertRaises(OSError):
                self.change("key-only", keyfile=key.name)
        self.assertFalse(self.commands)
        self.assertFalse(self.snapshots)

    def test_key_authenticated_password_change_keeps_key_credentials(self):
        self.machine.update(auth="key", keyfile="/path/to/key", secret="passphrase")
        self.change("password", password="new")
        self.assertEqual(self.machine["secret"], "passphrase")
        self.assertEqual(self.snapshots[0]["vps"]["sshPending"]["updates"], {})

    def test_pending_operation_blocks_second_change(self):
        self.machine["sshPending"] = {"id": "in-flight", "updates": {"port": 2233}}
        with self.assertRaisesRegex(ValueError, "请先核对"):
            self.change("port", port=2244)
        self.connection.assert_not_called()
