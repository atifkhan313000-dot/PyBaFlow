"""Secrets vault: API keys and passwords encrypted with the master password.

Scripts ask for a secret by name with a header line:

    # @secret SMTP_PASSWORD
    # @secret OPENAI_API_KEY

and receive it as an environment variable of the same name, only for that run,
and only if the vault is unlocked. Secrets are never written into scripts,
run history or receipts; their exact values are masked in stored logs.

Crypto: a random 256-bit data key encrypts each secret with AES-256-GCM (fresh
nonce, secret name as associated data). The data key is wrapped with a key
derived from the master password by Argon2id (OWASP 2025 minimum: 19 MiB, t=2,
p=1; we use 64 MiB, t=3) or scrypt on older `cryptography` versions. Changing
the master password only re-wraps the data key.

Needs the `cryptography` package (pip install cryptography).
"""
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

SECRET_RE = re.compile(r"^\s*#\s*@secret\s+([A-Za-z_][A-Za-z0-9_]{0,63})\s*$")
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
VERSION = 1
_WRAP_AAD = b"pybaflow-vault-v1"


class VaultError(Exception):
    pass


def available() -> bool:
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _unb64(s: str) -> bytes:
    return base64.b64decode(s.encode("ascii"))


def _derive(password: str, salt: bytes, kdf: dict) -> bytes:
    pw = password.encode("utf-8")
    if kdf["name"] == "argon2id":
        from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
        return Argon2id(salt=salt, length=32, iterations=kdf["t"], lanes=kdf["p"],
                        memory_cost=kdf["m"]).derive(pw)
    if kdf["name"] == "scrypt":
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
        return Scrypt(salt=salt, length=32, n=kdf["n"], r=kdf["r"], p=kdf["p"]).derive(pw)
    raise VaultError(f"unknown key-derivation method {kdf['name']}")


def _default_kdf() -> dict:
    try:
        from cryptography.hazmat.primitives.kdf.argon2 import Argon2id  # noqa: F401
        return {"name": "argon2id", "m": 65536, "t": 3, "p": 1}
    except ImportError:
        return {"name": "scrypt", "n": 2 ** 17, "r": 8, "p": 1}


def scan_secret_names(code: str) -> list:
    """Names requested with '# @secret NAME' header lines (first 80 lines)."""
    out = []
    for line in code.splitlines()[:80]:
        m = SECRET_RE.match(line)
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return out


class Vault:
    def __init__(self, path, kdf: dict | None = None):
        self.path = Path(path)
        self._key: bytes | None = None
        self._kdf_override = kdf
        self.data = self._read()

    # ---- file ----------------------------------------------------------------------
    def _read(self) -> dict | None:
        if not self.path.exists():
            return None
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise VaultError(f"vault file is damaged: {exc}") from exc

    def _write(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    @property
    def exists(self) -> bool:
        return self.data is not None

    @property
    def unlocked(self) -> bool:
        return self._key is not None

    # ---- lifecycle -----------------------------------------------------------------
    def create(self, password: str):
        if self.exists:
            raise VaultError("vault already exists")
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        data_key = AESGCM.generate_key(bit_length=256)
        self.data = {"version": VERSION, "secrets": {}}
        self._wrap(data_key, password)
        self._key = data_key
        self._write()

    def _wrap(self, data_key: bytes, password: str):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        kdf = dict(self._kdf_override or _default_kdf())
        salt, nonce = os.urandom(16), os.urandom(12)
        kek = _derive(password, salt, kdf)
        self.data["kdf"] = kdf
        self.data["salt"] = _b64(salt)
        self.data["wrap_nonce"] = _b64(nonce)
        self.data["wrapped_key"] = _b64(AESGCM(kek).encrypt(nonce, data_key, _WRAP_AAD))

    def unlock(self, password: str) -> bool:
        if not self.exists:
            return False
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        kek = _derive(password, _unb64(self.data["salt"]), self.data["kdf"])
        try:
            self._key = AESGCM(kek).decrypt(_unb64(self.data["wrap_nonce"]), _unb64(self.data["wrapped_key"]), _WRAP_AAD)
            return True
        except InvalidTag:
            self._key = None
            return False

    def lock(self):
        self._key = None

    def change_password(self, new_password: str):
        if not self.unlocked:
            raise VaultError("unlock the vault first")
        self._wrap(self._key, new_password)
        self._write()

    # ---- secrets -------------------------------------------------------------------
    def names(self) -> list:
        return sorted((self.data or {}).get("secrets", {}))

    def set(self, name: str, value: str):
        if not NAME_RE.match(name):
            raise VaultError("Secret names use letters, digits and _ only, e.g. SMTP_PASSWORD")
        if not self.unlocked:
            raise VaultError("vault is locked")
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        nonce = os.urandom(12)
        ct = AESGCM(self._key).encrypt(nonce, value.encode("utf-8"), name.encode("utf-8"))
        self.data["secrets"][name] = {"nonce": _b64(nonce), "ct": _b64(ct)}
        self._write()

    def get(self, name: str) -> str:
        if not self.unlocked:
            raise VaultError("vault is locked")
        rec = self.data["secrets"].get(name)
        if rec is None:
            raise KeyError(name)
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return AESGCM(self._key).decrypt(_unb64(rec["nonce"]), _unb64(rec["ct"]), name.encode("utf-8")).decode("utf-8")

    def delete(self, name: str):
        if self.data and self.data["secrets"].pop(name, None) is not None:
            self._write()

    def env_for(self, names: list) -> tuple:
        """({NAME: value} for the requested names, [missing names])."""
        env, missing = {}, []
        for n in names:
            try:
                env[n] = self.get(n)
            except (KeyError, VaultError):
                missing.append(n)
        return env, missing


def mask_values(text: str, values) -> str:
    """Replace exact secret values (4+ chars) in text with [SECRET]."""
    if not text:
        return text
    for v in sorted({v for v in values if v and len(v) >= 4}, key=len, reverse=True):
        text = text.replace(v, "[SECRET]")
    return text


# one vault per app process (unlocked at login, locked on auto-lock)
_VAULT: Vault | None = None


def get_vault(path) -> Vault:
    global _VAULT
    if _VAULT is None or _VAULT.path != Path(path):
        _VAULT = Vault(path)
    return _VAULT
