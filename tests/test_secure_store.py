"""Offline unit tests for linkget.secure_store (G19)."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

import linkget.secure_store as secure_store
from linkget.secure_store import (
    ALG_AES_256_GCM,
    ALG_STDLIB_CTR_HMAC,
    ENVELOPE_MAGIC,
    KEY_BYTES,
    KeychainError,
    MacOSKeychainProvider,
    MemoryKeyProvider,
    SecretIntegrityError,
    SecretNotFoundError,
    SecretStore,
    SecretStoreError,
    decrypt_bytes,
    encrypt_bytes,
)


class SecureStoreTests(unittest.TestCase):
    def test_encrypt_decrypt_roundtrip_both_aes_gcm_and_stdlib_fallback(self):
        key = os.urandom(KEY_BYTES)
        plaintext = b"# Netscape HTTP Cookie File\n.bilibili.com\tTRUE\t/\tTRUE\t0\tSESSDATA\tsecret_cookie_val\n"

        expected_default_alg = (
            ALG_AES_256_GCM if secure_store._CryptoAESGCM is not None else ALG_STDLIB_CTR_HMAC
        )
        for force_stdlib, expected_alg in (
            (False, expected_default_alg),
            (True, ALG_STDLIB_CTR_HMAC),
        ):
            blob1 = encrypt_bytes(key, plaintext, aad=b"bilibili", force_stdlib=force_stdlib)
            blob2 = encrypt_bytes(key, plaintext, aad=b"bilibili", force_stdlib=force_stdlib)
            self.assertTrue(blob1.startswith(ENVELOPE_MAGIC))
            self.assertEqual(blob1[len(ENVELOPE_MAGIC)], expected_alg)
            self.assertNotEqual(blob1, blob2)  # Fresh random nonce each time
            self.assertNotIn(b"secret_cookie_val", blob1)
            self.assertEqual(decrypt_bytes(key, blob1, aad=b"bilibili"), plaintext)

            # Tampered ciphertext / tag rejected
            tampered = bytearray(blob1)
            tampered[-1] ^= 0x01
            with self.assertRaises(SecretIntegrityError):
                decrypt_bytes(key, bytes(tampered), aad=b"bilibili")

            # Wrong AAD rejected
            with self.assertRaises(SecretIntegrityError):
                decrypt_bytes(key, blob1, aad=b"youtube")

            # Wrong key rejected
            wrong_key = bytes([key[0] ^ 0xFF]) + key[1:]
            with self.assertRaises(SecretIntegrityError):
                decrypt_bytes(wrong_key, blob1, aad=b"bilibili")

    def test_secret_store_permissions_tamper_wrong_key_and_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp) / "secrets"
            provider = MemoryKeyProvider()
            store = SecretStore(store_dir, key_provider=provider)

            payload = b"SESSDATA=topsecret123; bili_jct=csrf456"
            saved_path = store.save_secret("bilibili_cookies", payload)
            self.assertTrue(saved_path.is_file())
            self.assertEqual(stat.S_IMODE(store_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(saved_path.stat().st_mode), 0o600)
            self.assertNotIn(b"topsecret123", saved_path.read_bytes())
            self.assertEqual(store.load_secret("bilibili_cookies"), payload)
            self.assertEqual(store.list_secrets(), ["bilibili_cookies"])
            self.assertIsNone(store.load_secret("nonexistent"))

            # Renaming ciphertext file to another secret name fails AAD verification
            swapped = store_dir / "other_site.lgk"
            swapped.write_bytes(saved_path.read_bytes())
            with self.assertRaises(SecretIntegrityError):
                store.load_secret("other_site")

            # Wrong key cannot decrypt
            other_store = SecretStore(store_dir, key_provider=MemoryKeyProvider())
            with self.assertRaises(SecretIntegrityError):
                other_store.load_secret("bilibili_cookies")

            # Bit-flip tamper detection
            raw = bytearray(saved_path.read_bytes())
            raw[len(ENVELOPE_MAGIC) + 5] ^= 0x80
            saved_path.write_bytes(bytes(raw))
            with self.assertRaises(SecretIntegrityError):
                store.load_secret("bilibili_cookies")

            self.assertTrue(store.delete_secret("bilibili_cookies"))
            self.assertFalse(store.delete_secret("bilibili_cookies"))
            self.assertIsNone(store.load_secret("bilibili_cookies"))

    def test_migrate_plaintext_cookie_file_encrypts_and_removes_plaintext(self):
        with tempfile.TemporaryDirectory() as tmp:
            txt_file = Path(tmp) / "cookies.txt"
            original = b"# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tabcdef\n"
            txt_file.write_bytes(original)

            store = SecretStore(Path(tmp) / "vault", key_provider=MemoryKeyProvider())
            stored = store.migrate_plaintext_cookie_file(txt_file, "youtube")
            self.assertFalse(txt_file.exists())
            self.assertTrue(stored.is_file())
            self.assertNotIn(b"abcdef", stored.read_bytes())
            self.assertEqual(store.load_secret("youtube"), original)

            # Symlink plaintext file is refused
            link_txt = Path(tmp) / "link.txt"
            target_txt = Path(tmp) / "real.txt"
            target_txt.write_bytes(b"real")
            link_txt.symlink_to(target_txt)
            with self.assertRaises(SecretStoreError):
                store.migrate_plaintext_cookie_file(link_txt, "bad_link")
            self.assertTrue(target_txt.exists())

    def test_ephemeral_cookie_file_permissions_and_cleanup_on_success_and_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SecretStore(Path(tmp) / "vault", key_provider=MemoryKeyProvider())
            secret_bytes = b"session=ephemeral_secret_value\n"
            store.save_secret("douyin", secret_bytes)

            seen_path: Path | None = None
            seen_dir: Path | None = None
            with store.ephemeral_cookie_file("douyin") as cookie_path:
                seen_path = cookie_path
                seen_dir = cookie_path.parent
                self.assertEqual(stat.S_IMODE(seen_dir.stat().st_mode), 0o700)
                self.assertEqual(stat.S_IMODE(cookie_path.stat().st_mode), 0o600)
                self.assertEqual(cookie_path.read_bytes(), secret_bytes)

            assert seen_path is not None and seen_dir is not None
            self.assertFalse(seen_path.exists())
            self.assertFalse(seen_dir.exists())

            # Cleanup still runs when exception escapes the with-block
            err_path: Path | None = None
            err_dir: Path | None = None
            with self.assertRaises(RuntimeError):
                with store.ephemeral_cookie_file("douyin") as cookie_path:
                    err_path = cookie_path
                    err_dir = cookie_path.parent
                    raise RuntimeError("tool crashed")

            assert err_path is not None and err_dir is not None
            self.assertFalse(err_path.exists())
            self.assertFalse(err_dir.exists())

            with self.assertRaises(SecretNotFoundError):
                with store.ephemeral_cookie_file("missing_name"):
                    pass

    def test_macos_keychain_provider_with_mock_runner_never_puts_secret_in_argv(self):
        keychain = tempfile.NamedTemporaryFile(prefix="fake keychain ")
        self.addCleanup(keychain.close)
        saved_hex: list[str] = []
        calls: list[tuple[list[str], str | None]] = []

        def fake_runner(args, *, input=None, capture_output=True, text=True, timeout=None, check=False):
            calls.append((list(args), input))
            if "default-keychain" in args:
                return subprocess.CompletedProcess(args, 0, stdout=f'    "{keychain.name}"\n', stderr="")
            if "find-generic-password" in args:
                if not saved_hex:
                    return subprocess.CompletedProcess(args, 44, stdout="", stderr="could not be found")
                return subprocess.CompletedProcess(args, 0, stdout=saved_hex[-1] + "\n", stderr="")
            if "-i" in args and input:
                # Extract hex token after "-w " from stdin command.
                token = input.strip().split(" -w ", 1)[1]
                saved_hex.append(token)
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="unexpected command")

        provider = MacOSKeychainProvider(runner=fake_runner)
        created = provider.get_or_create_key()
        self.assertEqual(len(created), KEY_BYTES)
        reloaded = provider.get_or_create_key()
        self.assertEqual(reloaded, created)

        # Ensure master key hex NEVER appeared in process argv
        for argv, _stdin in calls:
            for arg in argv:
                self.assertNotIn(created.hex(), arg)

        # Corrupt Keychain entry raises KeychainError
        saved_hex[-1] = "not-valid-hex!"
        with self.assertRaises(KeychainError):
            provider.load_key()

    def test_missing_default_keychain_never_finds_or_adds(self):
        with tempfile.TemporaryDirectory() as tmp:
            for status, output in [(1, ""), (0, ""), (0, '"relative"'), (0, f'"{tmp}/missing"'), (0, f'"{tmp}"')]:
                def unavailable(args, **kwargs):
                    self.assertEqual(args[1:], ["default-keychain", "-d", "user"])
                    return subprocess.CompletedProcess(args, status, stdout=output, stderr="")

                provider = MacOSKeychainProvider(runner=unavailable)
                with self.subTest(status=status, output=output):
                    with self.assertRaises(KeychainError):
                        provider.get_or_create_key()
                    with self.assertRaises(KeychainError):
                        provider.store_key(bytes(KEY_BYTES))

    def test_keychain_disappears_between_find_and_add(self):
        with tempfile.NamedTemporaryFile() as keychain:
            probes = []
            def runner(args, **kwargs):
                if "default-keychain" in args:
                    probes.append(True)
                    path = keychain.name if len(probes) == 1 else ""
                    return subprocess.CompletedProcess(args, 0, stdout=path, stderr="")
                self.assertIn("find-generic-password", args)
                return subprocess.CompletedProcess(args, 44, stdout="", stderr="")

            with self.assertRaises(KeychainError):
                MacOSKeychainProvider(runner=runner).get_or_create_key()
            self.assertEqual(len(probes), 2)

    def test_rejects_path_traversal_secret_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SecretStore(Path(tmp) / "vault", key_provider=MemoryKeyProvider())
            for bad_name in ("", "../escape", "a/b", ".hidden", "foo..bar", "has space"):
                with self.assertRaises(ValueError):
                    store.save_secret(bad_name, b"x")


if __name__ == "__main__":
    unittest.main()
