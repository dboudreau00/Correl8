"""Settings, read from the environment once. `.env` in the working directory fills what is unset."""
from __future__ import annotations

import base64
import binascii
import ipaddress
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


class ConfigError(RuntimeError):
    pass


def load_env_file(path: Path = Path(".env")) -> None:
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def _need(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is not set. Run `correl8 setup` to create a .env file")
    return value


def _flag(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def _key_ring() -> tuple[str, dict[str, bytes]]:
    """The active key-encryption key, and retired ones that may still open older files."""
    active = os.environ.get("CORREL8_KEK_ID", "k1").strip()
    ring = {active: _need("CORREL8_KEK")}
    for pair in filter(str.strip, os.environ.get("CORREL8_KEK_RETIRED", "").split(",")):
        kid, _, value = pair.partition("=")
        kid = kid.strip()
        if kid in ring:
            raise ConfigError(f"two keys are both called {kid}, so one of them would never be used. Give the new key a name of its own in "
                              "CORREL8_KEK_ID, such as k2, and list the old one in CORREL8_KEK_RETIRED under the name it had")
        ring[kid] = value.strip()
    out = {}
    for kid, value in ring.items():
        try:
            raw = base64.b64decode(value, validate=True)
        except binascii.Error as exc:
            raise ConfigError(f"key {kid} is not valid base64. CORREL8_KEK holds 32 random bytes, as `correl8 setup` writes them") from exc
        if len(raw) != 32:
            raise ConfigError(f"key {kid} is {len(raw)} bytes, expected 32")
        out[kid] = raw
    return active, out


def _sandbox() -> str:
    """A misspelling must not quietly choose the weaker of the two."""
    value = os.environ.get("CORREL8_SANDBOX", "process")
    if value not in ("process", "spool"):
        raise ConfigError(f"CORREL8_SANDBOX is {value!r}. Set it to process, or to spool to use the parser container")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str
    s3_endpoint: str
    s3_access_key: str
    s3_secret_key: str
    s3_secure: bool
    bucket_prefix: str
    kek_id: str
    keks: dict[str, bytes]
    base_url: str
    max_upload_bytes: int
    sandbox: str            # "process" or "spool"
    spool_dir: Path
    inline_worker: bool
    capture_proxy: str
    trusted_proxies: int
    source_url: str
    allow_weak_sandbox: bool = False
    backup_dir: str = ""
    backup_every_hours: int = 0     # 0 is off
    backup_keep: int = 14
    partner_networks: tuple = ()    # private networks a partner may be reached in
    partner_ca: str = ""            # a file of certificates to trust for partners, besides the system's

    def __repr__(self) -> str:      # never print keys
        return f"Settings(base_url={self.base_url!r})"


def _networks(name: str) -> tuple:
    out = []
    for said in filter(None, (p.strip() for p in os.environ.get(name, "").split(","))):
        try:
            out.append(ipaddress.ip_network(said))
        except ValueError as exc:
            raise ConfigError(f"{name} holds {said!r}. Give networks as 10.20.0.0/16, with commas between them") from exc
    return tuple(out)


def _whole(name: str, default: int, least: int) -> int:
    said = os.environ.get(name, "").strip()
    if said and not (said.isascii() and said.isdigit() and int(said) >= least):
        raise ConfigError(f"{name} is {said!r}. Set it to a whole number, {least} or more")
    return int(said) if said else default


@lru_cache
def settings() -> Settings:
    load_env_file()
    kek_id, keks = _key_ring()
    return Settings(
        database_url=_need("CORREL8_DATABASE_URL"),
        s3_endpoint=_need("CORREL8_S3_ENDPOINT"),
        s3_access_key=_need("CORREL8_S3_ACCESS_KEY"),
        s3_secret_key=_need("CORREL8_S3_SECRET_KEY"),
        s3_secure=_flag("CORREL8_S3_SECURE"),
        bucket_prefix=os.environ.get("CORREL8_BUCKET_PREFIX", "correl8"),
        kek_id=kek_id,
        keks=keks,
        base_url=os.environ.get("CORREL8_BASE_URL", "http://localhost:8080").rstrip("/"),
        max_upload_bytes=int(os.environ.get("CORREL8_MAX_UPLOAD_MB", "512")) * 1024 * 1024,
        sandbox=_sandbox(),
        spool_dir=Path(os.environ.get("CORREL8_SPOOL_DIR", "spool")),
        inline_worker=_flag("CORREL8_INLINE_WORKER", True),
        capture_proxy=os.environ.get("CORREL8_CAPTURE_PROXY", "").strip(),
        trusted_proxies=int(os.environ.get("CORREL8_TRUSTED_PROXIES", "0")),
        source_url=os.environ.get("CORREL8_SOURCE_URL", "").strip() or "https://github.com/dboudreau00/Correl8",
        allow_weak_sandbox=_flag("CORREL8_ALLOW_WEAK_SANDBOX"),
        backup_dir=os.environ.get("CORREL8_BACKUP_DIR", "").strip(),
        backup_every_hours=_whole("CORREL8_BACKUP_EVERY_HOURS", 0, 0),
        backup_keep=_whole("CORREL8_BACKUP_KEEP", 14, 1),
        partner_networks=_networks("CORREL8_PARTNER_NETWORKS"),
        partner_ca=os.environ.get("CORREL8_PARTNER_CA_FILE", "").strip(),
    )


def owner_database_url() -> str:
    """The role that owns the schema. Only `correl8 migrate` uses it."""
    load_env_file()
    return _need("CORREL8_OWNER_DATABASE_URL")
