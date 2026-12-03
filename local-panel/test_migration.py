import base64
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
import paramiko

from app import State, view
from migration import apply_import, unpack_bundle
from nodes import managed_node, tls_identity
from remote import connection, load_private_key
from vault import Vault


class MigrationBundleTests(unittest.TestCase):
    def test_cross_machine_export_and_restore_with_ssh_keys(self):
        with (
            tempfile.TemporaryDirectory() as src_dir,
            tempfile.TemporaryDirectory() as dst_dir,
        ):
            src_root = Path(src_dir)
            ssh_key_path = src_root / "id_ed25519_custom"
            ssh_key_bytes = b"-----BEGIN OPENSSH PRIVATE KEY-----\ntest-key-payload\n-----END OPENSSH PRIVATE KEY-----\n"
            ssh_key_path.write_bytes(ssh_key_bytes)

            src_vault = Vault(src_root / "inventory.enc")
            src_vault.unlock("source-master-password")
            src_state = State(src_vault)

            key_mid = src_state.action(
                "save",
                {
                    "name": "Tokyo-Key",
                    "host": "198.51.100.10",
                    "port": 2222,
                    "user": "root",
                    "auth": "key",
                    "keyfile": str(ssh_key_path),
                    "secret": "key-passphrase",
                },
            )
            pwd_mid = src_state.action(
                "save",
                {
                    "name": "SG-Pass",
                    "host": "203.0.113.20",
                    "port": 22,
                    "user": "root",
                    "auth": "password",
                    "secret": "root-ssh-secret",
                },
            )
            node = managed_node(src_vault.data[key_mid], "vless", 443, "www.microsoft.com")
            node["status"] = "运行中"
            records = src_vault.data
            records[key_mid]["nodes"].append(node)
            src_vault.save(records)

            pem, priv_pem, _ = tls_identity("example.com")
            cert_id = src_state.action(
                "cert-import", {"name": "main-cert", "pem": pem, "privateKey": priv_pem}
            )

            bundle_b64 = src_state.action(
                "bundle-export",
                {"includeKeys": True, "password": "transfer-secret-password"},
            )
            raw_bundle = base64.b64decode(bundle_b64)
            self.assertTrue(raw_bundle.startswith(b"VPS2"))
            self.assertNotIn(b"test-key-payload", raw_bundle)
            self.assertNotIn(b"root-ssh-secret", raw_bundle)

            with self.assertRaises(ValueError):
                unpack_bundle(bundle_b64, "wrong-password")

            # Simulate restoring onto a brand-new computer where original ssh_key_path no longer exists
            ssh_key_path.unlink()
            dst_root = Path(dst_dir)
            dst_vault = Vault(dst_root / "inventory.enc")
            summary = apply_import(
                dst_vault,
                bundle_b64,
                "transfer-secret-password",
                mode="replace",
                new_master="new-computer-master",
            )
            self.assertEqual(summary["machines"], 2)
            self.assertEqual(summary["nodes"], 1)
            self.assertEqual(summary["sshKeys"], 1)
            self.assertEqual(summary["missingKeys"], 0)

            dst_vault.lock()
            dst_vault.unlock("new-computer-master")
            restored_machine = dst_vault.data[key_mid]
            new_keyfile = Path(restored_machine["keyfile"])
            self.assertTrue(new_keyfile.is_file())
            self.assertEqual(new_keyfile.parent.resolve(), (dst_root / "keys").resolve())
            self.assertEqual(new_keyfile.read_bytes(), ssh_key_bytes)
            self.assertEqual(dst_vault.data[pwd_mid]["secret"], "root-ssh-secret")
            self.assertIn(cert_id, dst_vault.data["_settings"]["certs"])

    def test_merge_and_legacy_vps1_compatibility(self):
        with (
            tempfile.TemporaryDirectory() as dir_a,
            tempfile.TemporaryDirectory() as dir_b,
        ):
            vault_a = Vault(Path(dir_a) / "inventory.enc")
            vault_a.unlock("alpha-pass")
            state_a = State(vault_a)
            mid_a = state_a.action(
                "save",
                {
                    "name": "Host-A",
                    "host": "192.0.2.11",
                    "port": 22,
                    "user": "root",
                    "auth": "password",
                    "secret": "sec-a",
                },
            )
            legacy_enc_b64 = state_a.action("backup", {})

            vault_b = Vault(Path(dir_b) / "inventory.enc")
            vault_b.unlock("beta-pass")
            state_b = State(vault_b)
            mid_b = state_b.action(
                "save",
                {
                    "name": "Host-B",
                    "host": "192.0.2.22",
                    "port": 22,
                    "user": "root",
                    "auth": "password",
                    "secret": "sec-b",
                },
            )
            res = state_b.action(
                "bundle-import",
                {"bundle": legacy_enc_b64, "password": "alpha-pass", "mode": "merge"},
            )
            self.assertEqual(res["machines"], 1)
            self.assertIn(mid_a, vault_b.data)
            self.assertIn(mid_b, vault_b.data)

            state_b.action(
                "bundle-import",
                {"bundle": legacy_enc_b64, "password": "alpha-pass", "mode": "replace"},
            )
            self.assertIn(mid_a, vault_b.data)
            self.assertNotIn(mid_b, vault_b.data)

    def test_vault_embedded_private_key_works_across_machines_without_keyfile(self):
        ed_key = ed25519.Ed25519PrivateKey.generate()
        ed_pem = ed_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.OpenSSH,
            serialization.BestAvailableEncryption(b"key-pass-99"),
        ).decode("utf-8")
        pkcs8_rsa = (
            rsa.generate_private_key(public_exponent=65537, key_size=2048)
            .private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            .decode("utf-8")
        )
        self.assertIsInstance(load_private_key(pkcs8_rsa), paramiko.RSAKey)

        with (
            tempfile.TemporaryDirectory() as src_dir,
            tempfile.TemporaryDirectory() as dst_dir,
        ):
            src_vault = Vault(Path(src_dir) / "inventory.enc")
            src_vault.unlock("src-master")
            src_state = State(src_vault)
            mid = src_state.action(
                "save",
                {
                    "name": "Embedded-VPS",
                    "host": "198.51.100.88",
                    "port": 22,
                    "user": "root",
                    "auth": "key",
                    "privateKey": ed_pem,
                    "keyName": "my_ed25519",
                    "secret": "key-pass-99",
                },
            )
            public_view = view(src_vault.data[mid])
            self.assertTrue(public_view["hasPrivateKey"])
            self.assertEqual(public_view["keyName"], "my_ed25519")
            self.assertNotIn("privateKey", public_view)

            # Even a plain inventory.enc backup now carries the encrypted privateKey
            enc_backup_b64 = src_state.action("backup", {})

            dst_vault = Vault(Path(dst_dir) / "inventory.enc")
            summary = apply_import(
                dst_vault,
                enc_backup_b64,
                "src-master",
                mode="replace",
                new_master="dst-master",
            )
            self.assertEqual(summary["machines"], 1)
            self.assertEqual(summary["sshKeys"], 1)
            self.assertEqual(summary["missingKeys"], 0)

            dst_state = State(dst_vault)
            # Editing non-credential metadata on the new machine works without any local keyfile
            dst_state.action(
                "save",
                {
                    "id": mid,
                    "name": "Embedded-VPS-Renamed",
                    "host": "198.51.100.88",
                    "port": 22,
                    "user": "root",
                    "auth": "key",
                    "keyfile": "",
                    "secret": "",
                    "tags": ["migrated"],
                },
            )
            restored = dst_vault.data[mid]
            restored["pin"] = "SHA256:dummy"
            captured = {}

            def fake_connect(self_client, host, **kwargs):
                captured["host"] = host
                captured["pkey"] = kwargs.get("pkey")

            with patch.object(paramiko.SSHClient, "connect", fake_connect):
                with connection(restored):
                    pass

            self.assertEqual(captured["host"], "198.51.100.88")
            self.assertIsInstance(captured["pkey"], paramiko.Ed25519Key)


if __name__ == "__main__":
    unittest.main()
