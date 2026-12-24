"""Clean-room macOS Keychain master key + authenticated at-rest secret store (G19)."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import struct
import subprocess
import sys
import tempfile

try:
    from cryptography.exceptions import InvalidTag as _CryptoInvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM as _CryptoAESGCM
except ImportError:  # pragma: no cover - exercised via force_stdlib=True
    _CryptoAESGCM = None
    _CryptoInvalidTag = Exception

__all__ = [
    "ALG_AES_256_GCM",
    "ALG_STDLIB_CTR_HMAC",
    "ENVELOPE_MAGIC",
    "KEY_BYTES",
    "KEYCHAIN_ACCOUNT",
    "KEYCHAIN_SERVICE",
    "KeyProvider",
    "KeychainError",
    "MacOSKeychainProvider",
    "MemoryKeyProvider",
    "SecretIntegrityError",
    "SecretNotFoundError",
    "SecretStore",
    "SecretStoreError",
    "decrypt_bytes",
    "encrypt_bytes",
]

ENVELOPE_MAGIC = b"LGK1"
ALG_AES_256_GCM = 1
ALG_STDLIB_CTR_HMAC = 2
KEY_BYTES = 32
NONCE_BYTES = 12
_GCM_TAG_BYTES = 16
_HMAC_TAG_BYTES = 32

KEYCHAIN_SERVICE = "com.linkget.secretstore"
KEYCHAIN_ACCOUNT = "master-key"

_SECRET_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_KEYCHAIN_TOKEN_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,128}$")


class SecretStoreError(RuntimeError):
    """Base error for encrypted secret storage."""


class KeychainError(SecretStoreError):
    """Raised when the master key backend cannot read or store the key."""


class SecretIntegrityError(SecretStoreError):
    """Raised when an encrypted secret fails authentication or envelope validation."""


class SecretNotFoundError(SecretStoreError, FileNotFoundError):
    """Raised when a requested secret does not exist in the store."""


def _validate_secret_name(name: str) -> str:
    if not isinstance(name, str) or not _SECRET_NAME_RE.fullmatch(name) or ".." in name:
        raise ValueError(
            "Secret name must be 1..128 ASCII alphanumeric characters (._- allowed, no path traversal)."
        )
    return name


def _validate_master_key(key: bytes) -> bytes:
    if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_BYTES:
        raise KeychainError(f"Master key must be exactly {KEY_BYTES} bytes.")
    return bytes(key)


def _hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    okm = bytearray()
    prev = b""
    counter = 1
    while len(okm) < length:
        prev = hmac.new(prk, prev + info + bytes([counter]), hashlib.sha256).digest()
        okm.extend(prev)
        counter += 1
    return bytes(okm[:length])


def _ctr_xor_sha256(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Deterministic SHA-256 counter-mode keystream XOR (stdlib Encrypt-then-MAC fallback)."""
    out = bytearray(len(data))
    mv = memoryview(data)
    offset = 0
    counter = 0
    while offset < len(data):
        block = hashlib.sha256(enc_key + nonce + struct.pack(">Q", counter)).digest()
        take = min(32, len(data) - offset)
        for i in range(take):
            out[offset + i] = mv[offset + i] ^ block[i]
        offset += take
        counter += 1
    return bytes(out)


def encrypt_bytes(
    key: bytes,
    plaintext: bytes,
    *,
    aad: bytes = b"",
    force_stdlib: bool = False,
) -> bytes:
    """Encrypt bytes into a versioned authenticated LGK1 binary envelope."""
    master = _validate_master_key(key)
    if not isinstance(plaintext, (bytes, bytearray)):
        raise TypeError("plaintext must be bytes.")
    if not isinstance(aad, (bytes, bytearray)):
        raise TypeError("aad must be bytes.")
    raw_plain = bytes(plaintext)
    raw_aad = bytes(aad)
    nonce = secrets.token_bytes(NONCE_BYTES)

    if not force_stdlib and _CryptoAESGCM is not None:
        header = ENVELOPE_MAGIC + bytes([ALG_AES_256_GCM])
        full_aad = header + raw_aad
        ct_and_tag = _CryptoAESGCM(master).encrypt(nonce, raw_plain, full_aad)
        return header + nonce + ct_and_tag

    header = ENVELOPE_MAGIC + bytes([ALG_STDLIB_CTR_HMAC])
    derived = _hkdf_sha256(master, nonce, header + raw_aad, 64)
    enc_key, mac_key = derived[:32], derived[32:]
    ciphertext = _ctr_xor_sha256(enc_key, nonce, raw_plain)
    tag = hmac.new(mac_key, header + nonce + struct.pack(">Q", len(raw_aad)) + raw_aad + ciphertext, hashlib.sha256).digest()
    return header + nonce + ciphertext + tag


def decrypt_bytes(key: bytes, blob: bytes, *, aad: bytes = b"") -> bytes:
    """Authenticate and decrypt an LGK1 binary envelope; raises SecretIntegrityError on any tamper."""
    master = _validate_master_key(key)
    if not isinstance(blob, (bytes, bytearray)):
        raise SecretIntegrityError("Encrypted secret must be bytes.")
    if not isinstance(aad, (bytes, bytearray)):
        raise TypeError("aad must be bytes.")
    raw_blob = bytes(blob)
    raw_aad = bytes(aad)

    header_len = len(ENVELOPE_MAGIC) + 1
    if len(raw_blob) < header_len + NONCE_BYTES:
        raise SecretIntegrityError("Encrypted secret envelope is truncated.")
    if raw_blob[: len(ENVELOPE_MAGIC)] != ENVELOPE_MAGIC:
        raise SecretIntegrityError("Unrecognized secret envelope magic header.")

    alg = raw_blob[len(ENVELOPE_MAGIC)]
    header = raw_blob[:header_len]
    nonce = raw_blob[header_len : header_len + NONCE_BYTES]
    body = raw_blob[header_len + NONCE_BYTES :]

    if alg == ALG_AES_256_GCM:
        if _CryptoAESGCM is None:
            raise SecretIntegrityError(
                "AES-256-GCM secret requires the 'cryptography' package to decrypt."
            )
        if len(body) < _GCM_TAG_BYTES:
            raise SecretIntegrityError("AES-256-GCM secret payload is truncated.")
        try:
            return _CryptoAESGCM(master).decrypt(nonce, body, header + raw_aad)
        except _CryptoInvalidTag as exc:
            raise SecretIntegrityError("Secret authentication failed (tampered data or wrong key).") from exc

    if alg == ALG_STDLIB_CTR_HMAC:
        if len(body) < _HMAC_TAG_BYTES:
            raise SecretIntegrityError("Authenticated secret payload is truncated.")
        ciphertext = body[:-_HMAC_TAG_BYTES]
        tag = body[-_HMAC_TAG_BYTES:]
        derived = _hkdf_sha256(master, nonce, header + raw_aad, 64)
        enc_key, mac_key = derived[:32], derived[32:]
        expected_tag = hmac.new(
            mac_key,
            header + nonce + struct.pack(">Q", len(raw_aad)) + raw_aad + ciphertext,
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(tag, expected_tag):
            raise SecretIntegrityError("Secret authentication failed (tampered data or wrong key).")
        return _ctr_xor_sha256(enc_key, nonce, ciphertext)

    raise SecretIntegrityError(f"Unsupported secret envelope algorithm id: {alg}")


class KeyProvider:
    """Abstract master-key backend."""

    def get_or_create_key(self) -> bytes:
        raise NotImplementedError


class MemoryKeyProvider(KeyProvider):
    """In-memory 32-byte key backend for offline tests and ephemeral sessions."""

    def __init__(self, key: bytes | None = None):
        self._key = _validate_master_key(key) if key is not None else secrets.token_bytes(KEY_BYTES)

    @property
    def key(self) -> bytes:
        return self._key

    def get_or_create_key(self) -> bytes:
        return self._key


class MacOSKeychainProvider(KeyProvider):
    """Stores and retrieves a 32-byte random master key in macOS Keychain via /usr/bin/security."""

    def __init__(
        self,
        *,
        service: str = KEYCHAIN_SERVICE,
        account: str = KEYCHAIN_ACCOUNT,
        security_bin: str = "/usr/bin/security",
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        timeout: float = 10.0,
    ):
        if not _SAFE_KEYCHAIN_TOKEN_RE.fullmatch(service):
            raise ValueError("Invalid Keychain service identifier.")
        if not _SAFE_KEYCHAIN_TOKEN_RE.fullmatch(account):
            raise ValueError("Invalid Keychain account identifier.")
        self.service = service
        self.account = account
        self.security_bin = security_bin
        self._runner = runner
        self.timeout = timeout

    def _run(self, args: list[str], *, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        if self._runner is None and sys.platform != "darwin":
            raise KeychainError("macOS Keychain backend is only supported on macOS.")
        exec_fn = self._runner or subprocess.run
        try:
            return exec_fn(
                args,
                input=input_text,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise KeychainError("Failed to invoke macOS Keychain utility.") from exc

    def _require_default_keychain(self, *, writing: bool = False) -> None:
        # A password command can open the macOS reset dialog when the
        # configured keychain has disappeared. Query only its path first.
        probe = self._run([self.security_bin, "default-keychain", "-d", "user"])
        value = (probe.stdout or "").strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        path = Path(value)
        mode = os.R_OK | (os.W_OK if writing else 0)
        if (probe.returncode != 0 or not path.is_absolute() or any(c in value for c in "\r\n\0")
                or not path.is_file() or not os.access(path, mode)):
            raise KeychainError("No usable default macOS keychain.")

    def load_key(self) -> bytes | None:
        self._require_default_keychain()
        result = self._run(
            [
                self.security_bin,
                "find-generic-password",
                "-a",
                self.account,
                "-s",
                self.service,
                "-w",
            ]
        )
        if result.returncode != 0:
            # Exit code 44 is errSecItemNotFound on macOS security CLI.
            if result.returncode == 44:
                return None
            raise KeychainError(f"macOS Keychain lookup failed (exit {result.returncode}).")
        hex_value = (result.stdout or "").strip()
        try:
            key = bytes.fromhex(hex_value)
        except ValueError as exc:
            raise KeychainError("Stored Keychain master key is not valid hex.") from exc
        return _validate_master_key(key)

    def store_key(self, key: bytes) -> None:
        validated = _validate_master_key(key)
        self._require_default_keychain(writing=True)
        # Pass the secret via `security -i` stdin so the key never appears in process argv.
        cmd_line = (
            f"add-generic-password -U -a {self.account} -s {self.service} -w {validated.hex()}\n"
        )
        result = self._run([self.security_bin, "-i"], input_text=cmd_line)
        if result.returncode != 0:
            raise KeychainError(f"macOS Keychain write failed (exit {result.returncode}).")

    def get_or_create_key(self) -> bytes:
        existing = self.load_key()
        if existing is not None:
            return existing
        new_key = secrets.token_bytes(KEY_BYTES)
        self.store_key(new_key)
        return new_key


def _secure_wipe_and_unlink(path: Path) -> None:
    """Best-effort zero-overwrite + fsync + unlink of a regular file (never follows symlinks)."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISREG(info.st_mode):
        try:
            fd = os.open(path, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
            try:
                remaining = info.st_size
                zeros = b"\x00" * min(65536, max(1, remaining))
                while remaining > 0:
                    chunk = zeros[: min(len(zeros), remaining)]
                    written = os.write(fd, chunk)
                    if written <= 0:
                        break
                    remaining -= written
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            pass
    try:
        path.unlink()
    except FileNotFoundError:
        pass


class SecretStore:
    """Encrypted at-rest secret store with atomic 0o600 writes and ephemeral cookie exports."""

    def __init__(
        self,
        root_dir: str | Path,
        *,
        key_provider: KeyProvider | None = None,
        force_stdlib_crypto: bool = False,
    ):
        self.root_dir = Path(root_dir)
        self.key_provider = key_provider or MacOSKeychainProvider()
        self.force_stdlib_crypto = force_stdlib_crypto
        self._cached_key: bytes | None = None
        self._key_error: KeychainError | None = None

    def _ensure_root(self) -> Path:
        if self.root_dir.is_symlink():
            raise SecretStoreError("Refusing to use symlinked secret store directory.")
        self.root_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(self.root_dir, 0o700)
        return self.root_dir

    def _secret_path(self, name: str) -> Path:
        validated = _validate_secret_name(name)
        root = self._ensure_root()
        target = root / f"{validated}.lgk"
        if target.is_symlink():
            raise SecretStoreError(f"Refusing to operate on symlinked secret file: {validated}")
        if target.is_dir():
            raise SecretStoreError(f"Secret target path is a directory: {validated}")
        return target

    def _get_key(self) -> bytes:
        if self._cached_key is None:
            if self._key_error is not None:
                raise self._key_error
            try:
                self._cached_key = _validate_master_key(self.key_provider.get_or_create_key())
            except KeychainError as error:
                # A denied Keychain request must not come back for every secret.
                self._key_error = error
                raise
        return self._cached_key

    def save_secret(self, name: str, data: bytes) -> Path:
        """Encrypt and atomically write a secret with 0o600 permissions (no plaintext temp files)."""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("Secret data must be bytes.")
        validated = _validate_secret_name(name)
        target = self._secret_path(validated)
        key = self._get_key()
        blob = encrypt_bytes(
            key,
            bytes(data),
            aad=validated.encode("utf-8"),
            force_stdlib=self.force_stdlib_crypto,
        )

        tmp = target.parent / f".{validated}.{secrets.token_hex(8)}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.fchmod(fd, 0o600)
            pos = 0
            while pos < len(blob):
                written = os.write(fd, blob[pos:])
                if written <= 0:
                    raise OSError("Failed to write encrypted secret.")
                pos += written
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        os.close(fd)
        try:
            os.replace(tmp, target)
            os.chmod(target, 0o600)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        return target

    def load_secret(self, name: str) -> bytes | None:
        """Load and authenticate an encrypted secret, returning None if absent."""
        validated = _validate_secret_name(name)
        if not self.root_dir.exists():
            return None
        if self.root_dir.is_symlink():
            raise SecretStoreError("Refusing to read from symlinked secret store directory.")
        target = self.root_dir / f"{validated}.lgk"
        if target.is_symlink():
            raise SecretStoreError(f"Refusing to read symlinked secret file: {validated}")
        if not target.exists():
            return None
        info = target.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise SecretStoreError(f"Secret path is not a regular file: {validated}")
        blob = target.read_bytes()
        key = self._get_key()
        return decrypt_bytes(key, blob, aad=validated.encode("utf-8"))

    def delete_secret(self, name: str) -> bool:
        """Delete an encrypted secret from the store; returns True if it existed."""
        validated = _validate_secret_name(name)
        if not self.root_dir.exists():
            return False
        target = self.root_dir / f"{validated}.lgk"
        if target.is_symlink():
            raise SecretStoreError(f"Refusing to delete symlinked secret file: {validated}")
        if not target.exists():
            return False
        _secure_wipe_and_unlink(target)
        return True

    def list_secrets(self) -> list[str]:
        """List stored secret names in sorted order."""
        if not self.root_dir.exists() or self.root_dir.is_symlink():
            return []
        names: list[str] = []
        for entry in self.root_dir.iterdir():
            if entry.is_symlink() or not entry.is_file():
                continue
            if entry.name.endswith(".lgk"):
                stem = entry.name[:-4]
                if _SECRET_NAME_RE.fullmatch(stem):
                    names.append(stem)
        return sorted(names)

    def migrate_plaintext_cookie_file(self, txt_path: str | Path, name: str) -> Path:
        """Encrypt a plaintext cookie .txt file into the store, verify round-trip, then wipe & unlink it."""
        src = Path(txt_path)
        if src.is_symlink():
            raise SecretStoreError("Refusing to migrate symlinked plaintext cookie file.")
        if not src.exists():
            raise FileNotFoundError(f"Plaintext cookie file not found: {src}")
        info = src.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise SecretStoreError("Plaintext cookie source is not a regular file.")

        plaintext = src.read_bytes()
        stored_path = self.save_secret(name, plaintext)
        verified = self.load_secret(name)
        if verified != plaintext:
            raise SecretIntegrityError("Post-migration secret verification failed; plaintext kept.")
        _secure_wipe_and_unlink(src)
        return stored_path

    @contextmanager
    def ephemeral_cookie_file(self, name: str, *, suffix: str = ".txt") -> Iterator[Path]:
        """Decrypt secret into a 0o700 temp dir / 0o600 file; always wipe & delete on exit."""
        validated = _validate_secret_name(name)
        plaintext = self.load_secret(validated)
        if plaintext is None:
            raise SecretNotFoundError(f"Secret not found in store: {validated}")
        if not suffix or "/" in suffix or "\\" in suffix or ".." in suffix:
            raise ValueError("Invalid ephemeral file suffix.")

        temp_dir = Path(tempfile.mkdtemp(prefix="linkget-sec-"))
        os.chmod(temp_dir, 0o700)
        cookie_path = temp_dir / f"cookies{suffix}"
        try:
            fd = os.open(cookie_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.fchmod(fd, 0o600)
                pos = 0
                while pos < len(plaintext):
                    written = os.write(fd, plaintext[pos:])
                    if written <= 0:
                        raise OSError("Failed to write ephemeral cookie file.")
                    pos += written
                os.fsync(fd)
            finally:
                os.close(fd)
            yield cookie_path
        finally:
            _secure_wipe_and_unlink(cookie_path)
            shutil.rmtree(temp_dir, ignore_errors=True)
