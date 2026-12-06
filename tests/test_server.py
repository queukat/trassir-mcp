"""End-to-end tests for MCPServer tools, resources, prompts, and safety gates."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from test_client import FakeTrassirBackend

from trassir_mcp.client import TrassirClientPool
from trassir_mcp.config import TrassirConfigStore, TrassirServerConfig
from trassir_mcp.server import create_server


def _make_test_server() -> tuple[object, FakeTrassirBackend]:
    backend = FakeTrassirBackend()
    cfg = TrassirServerConfig(
        name="main",
        host="192.168.1.200",
        port=8080,
        username="Admin",
        password="user-pass",
        sdk_password="sdk-pass",
    )
    store = TrassirConfigStore(default_server="main", servers={"main": cfg})
    pool = TrassirClientPool(
        store,
        transport_factory=lambda _c: httpx.MockTransport(backend.handler),
        login_cooldown_sec=0.0,
    )
    return create_server(pool=pool), backend


async def test_mcp_tool_catalog_and_core_calls(tmp_path: Path) -> None:
    mcp, backend = _make_test_server()

    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    assert {
        "trassir_list_servers",
        "trassir_login",
        "trassir_server_health",
        "trassir_list_channels",
        "trassir_get_objects",
        "trassir_get_object",
        "trassir_get_class",
        "trassir_call_object_method",
        "trassir_get_settings",
        "trassir_set_setting",
        "trassir_manage_users",
        "trassir_get_screenshot",
        "trassir_open_video_stream",
        "trassir_ping_stream",
        "trassir_archive_status",
        "trassir_archive_command",
        "trassir_archive_events",
        "trassir_local_archive_export",
        "trassir_local_export_tasks",
        "trassir_local_export_cancel",
        "trassir_jit_export_create",
        "trassir_jit_export_status",
        "trassir_jit_export_download",
        "trassir_jit_export_cancel",
        "trassir_jit_export_clip",
        "trassir_get_events",
        "trassir_get_lpr_events",
        "trassir_get_pos_events",
        "trassir_get_fr_events",
        "trassir_get_deep_detector",
        "trassir_ptz_control",
        "trassir_raw_request",
    }.issubset(tool_names)

    # Confirm safety gate blocks unconfirmed setting writes
    call_count_before = len(backend.calls)
    blocked = await mcp.call_tool(
        "trassir_set_setting",
        {"path": "ip_cameras/Dev1/channel00_video_bitrate", "value": "4096"},
    )
    assert json.loads(blocked.content[0].text)["applied"] is False
    assert len(backend.calls) == call_count_before

    # Confirmed write succeeds
    applied = await mcp.call_tool(
        "trassir_set_setting",
        {"path": "ip_cameras/Dev1/channel00_video_bitrate", "value": "4096", "confirm": True},
    )
    assert json.loads(applied.content[0].text)["applied"] is True

    # Screenshot returns TextContent + ImageContent and saves file
    shot_file = tmp_path / "frame.jpg"
    shot = await mcp.call_tool(
        "trassir_get_screenshot",
        {"channel": "Camera 01", "save_path": str(shot_file)},
    )
    assert shot.content[0].type == "text"
    assert shot.content[1].type == "image"
    assert shot.content[1].mime_type == "image/jpeg"
    assert shot_file.is_file()

    # One-shot JIT clip export
    clip_file = tmp_path / "clip.mp4"
    clip = await mcp.call_tool(
        "trassir_jit_export_clip",
        {
            "channel": "ChanGuid1",
            "start_time": "2026-12-06T01:00:00",
            "end_time": "2026-12-06T01:02:00",
            "output_path": str(clip_file),
        },
    )
    assert json.loads(clip.content[0].text)["bytes_written"] > 0
    assert clip_file.is_file()

    # Unknown server surfaces clean ToolError instead of opaque UnexpectedToolError
    with pytest.raises(ToolError, match="nonexistent"):
        await mcp.call_tool("trassir_server_health", {"server": "nonexistent"})


async def test_mcp_resources_and_prompts() -> None:
    mcp, _ = _make_test_server()

    resources = await mcp.list_resources()
    assert any(str(r.uri) == "trassir://servers" for r in resources)

    res_servers = await mcp.read_resource("trassir://servers")
    data = json.loads(res_servers[0].content)
    assert data["default_server"] == "main"

    res_channels = await mcp.read_resource("trassir://main/channels")
    ch_data = json.loads(res_channels[0].content)
    assert ch_data["channels"][0]["guid"] == "ChanGuid1"

    prompts = await mcp.list_prompts()
    assert {p.name for p in prompts} >= {"investigate_incident", "server_health_audit"}
    pr = await mcp.get_prompt("investigate_incident", {"channel": "Camera 01", "timestamp": "2026-12-06T12:00:00"})
    assert "Camera 01" in pr.messages[0].content.text
