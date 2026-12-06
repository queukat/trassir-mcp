"""Tests for configuration loading and server profile management."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from trassir_mcp.config import load_config


def test_load_single_server_from_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TRASSIR_HOST", "192.168.1.200")
    monkeypatch.setenv("TRASSIR_PORT", "8080")
    monkeypatch.setenv("TRASSIR_STREAM_PORT", "555")
    monkeypatch.setenv("TRASSIR_USERNAME", "Admin")
    monkeypatch.setenv("TRASSIR_PASSWORD", "user-secret")
    monkeypatch.setenv("TRASSIR_SDK_PASSWORD", "sdk-secret")
    monkeypatch.delenv("TRASSIR_SERVERS_JSON", raising=False)
    monkeypatch.delenv("TRASSIR_SERVERS_FILE", raising=False)

    store = load_config(tmp_path)
    cfg = store.get()
    assert cfg.base_url == "https://192.168.1.200:8080"
    assert cfg.stream_base_url == "http://192.168.1.200:555"
    assert cfg.has_user_credentials is True
    assert cfg.has_sdk_password is True
    redacted = cfg.redacted_dict()
    assert "user-secret" not in json.dumps(redacted)
    assert "sdk-secret" not in json.dumps(redacted)


def test_load_multi_server_from_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for var in ("TRASSIR_HOST", "TRASSIR_URL", "TRASSIR_SERVERS_JSON"):
        monkeypatch.delenv(var, raising=False)
    servers_file = tmp_path / "servers.json"
    servers_file.write_text(
        json.dumps(
            {
                "default": "office",
                "servers": {
                    "office": {
                        "url": "https://10.0.0.10:8443",
                        "sdk_password": "s1",
                    },
                    "warehouse": {
                        "host": "10.0.0.20",
                        "port": 8080,
                        "username": "op",
                        "password": "p2",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("TRASSIR_SERVERS_FILE", str(servers_file))

    store = load_config(tmp_path)
    assert store.default_server == "office"
    assert store.get().base_url == "https://10.0.0.10:8443"
    assert store.get("warehouse").base_url == "https://10.0.0.20:8080"
    with pytest.raises(KeyError):
        store.get("missing")
