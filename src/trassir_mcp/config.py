"""Configuration loading and multi-server profile management for trassir-mcp."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator


def _parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off", ""}:
        return False
    return default


def _load_dotenv_file(path: Path) -> None:
    """Load simple KEY=VALUE lines from a .env file without overriding existing env vars."""
    if not path.is_file():
        return
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        if key and key not in os.environ:
            os.environ[key] = val


class TrassirServerConfig(BaseModel):
    """Connection and authentication settings for one TRASSIR server."""

    name: str = "default"
    host: str = Field(..., min_length=1)
    port: int = Field(default=8080, ge=1, le=65535)
    stream_port: int = Field(default=555, ge=1, le=65535)
    scheme: str = Field(default="https")
    verify_tls: bool = False
    timeout: float = Field(default=15.0, gt=0.0)
    username: str = ""
    password: str = ""
    sdk_password: str = ""

    @field_validator("scheme")
    @classmethod
    def _validate_scheme(cls, value: str) -> str:
        s = value.strip().lower()
        if s not in {"http", "https"}:
            raise ValueError(f"Unsupported scheme: {value!r} (expected 'http' or 'https')")
        return s

    @property
    def base_url(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}"

    @property
    def stream_base_url(self) -> str:
        return f"http://{self.host}:{self.stream_port}"

    @property
    def rtsp_base_url(self) -> str:
        return f"rtsp://{self.host}:{self.stream_port}"

    @property
    def has_user_credentials(self) -> bool:
        return bool(self.username and self.password)

    @property
    def has_sdk_password(self) -> bool:
        return bool(self.sdk_password)

    def redacted_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "base_url": self.base_url,
            "stream_base_url": self.stream_base_url,
            "verify_tls": self.verify_tls,
            "timeout": self.timeout,
            "username": self.username or None,
            "has_user_credentials": self.has_user_credentials,
            "has_sdk_password": self.has_sdk_password,
        }


class TrassirConfigStore(BaseModel):
    """Collection of configured TRASSIR servers."""

    default_server: str = "default"
    servers: dict[str, TrassirServerConfig] = Field(default_factory=dict)

    def get(self, name: str | None = None) -> TrassirServerConfig:
        target = (name or "").strip() or self.default_server
        if target not in self.servers:
            available = ", ".join(sorted(self.servers.keys())) or "<none>"
            raise KeyError(
                f"TRASSIR server {target!r} is not configured. Available servers: {available}."
            )
        return self.servers[target]


def _server_from_mapping(name: str, data: dict[str, Any]) -> TrassirServerConfig:
    merged = dict(data)
    url_val = str(merged.pop("url", "") or "").strip()
    if url_val and not merged.get("host"):
        parsed = urlparse(url_val if "://" in url_val else f"https://{url_val}")
        merged["scheme"] = parsed.scheme or merged.get("scheme", "https")
        if parsed.hostname:
            merged["host"] = parsed.hostname
        if parsed.port:
            merged["port"] = parsed.port
    merged["name"] = name
    return TrassirServerConfig.model_validate(merged)


def load_config(project_dir: Path | None = None) -> TrassirConfigStore:
    """Load TRASSIR server configuration from env vars, .env, or JSON config file."""
    search_dirs: list[Path] = []
    if project_dir is not None:
        search_dirs.append(project_dir)
    pkg_root = Path(__file__).resolve().parents[2]
    if pkg_root not in search_dirs:
        search_dirs.append(pkg_root)
    cwd = Path.cwd()
    if cwd not in search_dirs:
        search_dirs.append(cwd)
    user_cfg_dir = Path.home() / ".config" / "trassir-mcp"
    if user_cfg_dir not in search_dirs:
        search_dirs.append(user_cfg_dir)

    for directory in search_dirs:
        _load_dotenv_file(directory / ".env")

    servers_json_env = os.environ.get("TRASSIR_SERVERS_JSON", "").strip()
    servers_file_env = os.environ.get("TRASSIR_SERVERS_FILE", "").strip()

    raw_payload: dict[str, Any] | None = None
    if servers_json_env:
        raw_payload = json.loads(servers_json_env)
    elif servers_file_env:
        cfg_path = Path(servers_file_env)
        if not cfg_path.is_absolute():
            for directory in search_dirs:
                candidate = directory / cfg_path
                if candidate.is_file():
                    cfg_path = candidate
                    break
        raw_payload = json.loads(cfg_path.read_text(encoding="utf-8"))
    elif not os.environ.get("TRASSIR_HOST") and not os.environ.get("TRASSIR_URL"):
        for directory in search_dirs:
            candidate = directory / "servers.json"
            if candidate.is_file():
                raw_payload = json.loads(candidate.read_text(encoding="utf-8"))
                break

    if raw_payload is not None:
        servers_raw = raw_payload.get("servers", raw_payload)
        if not isinstance(servers_raw, dict) or not servers_raw:
            raise ValueError("TRASSIR servers config must contain a non-empty 'servers' object")
        servers = {
            str(name): _server_from_mapping(str(name), cfg)
            for name, cfg in servers_raw.items()
            if isinstance(cfg, dict)
        }
        default_name = str(raw_payload.get("default") or next(iter(servers.keys())))
        if default_name not in servers:
            default_name = next(iter(servers.keys()))
        return TrassirConfigStore(default_server=default_name, servers=servers)

    url_env = os.environ.get("TRASSIR_URL", "").strip()
    host_env = os.environ.get("TRASSIR_HOST", "").strip()
    if not url_env and not host_env:
        return TrassirConfigStore(default_server="default", servers={})

    single_data: dict[str, Any] = {
        "url": url_env,
        "host": host_env,
        "port": int(os.environ.get("TRASSIR_PORT", "8080")),
        "stream_port": int(os.environ.get("TRASSIR_STREAM_PORT", "555")),
        "scheme": os.environ.get("TRASSIR_SCHEME", "https"),
        "verify_tls": _parse_bool(os.environ.get("TRASSIR_VERIFY_TLS"), default=False),
        "timeout": float(os.environ.get("TRASSIR_TIMEOUT", "15")),
        "username": os.environ.get("TRASSIR_USERNAME", ""),
        "password": os.environ.get("TRASSIR_PASSWORD", ""),
        "sdk_password": os.environ.get("TRASSIR_SDK_PASSWORD", ""),
    }
    cfg = _server_from_mapping("default", single_data)
    return TrassirConfigStore(default_server="default", servers={"default": cfg})
