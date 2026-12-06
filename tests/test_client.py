"""Mocked HTTP integration tests for TrassirClient covering full TRASSIR SDK."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from trassir_mcp.client import TrassirApiError, TrassirClient
from trassir_mcp.config import TrassirServerConfig


class FakeTrassirBackend:
    """Simulates a DSSL TRASSIR server HTTP SDK backend for testing."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, str], bytes]] = []
        self.sdk_sid = "sdk-sid-1"
        self.user_sid = "user-sid-1"
        self.sdk_sid_expired_once = False
        self.bitrate = "2048"
        self.events_poll_count = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        params = dict(request.url.params)
        self.calls.append((request.method, path, params, request.content))

        if path == "/login":
            if params.get("username") == "Admin" and params.get("password") == "user-pass":
                return httpx.Response(200, json={"success": 1, "sid": self.user_sid})
            if "username" not in params and params.get("password") == "sdk-pass":
                return httpx.Response(200, json={"success": 1, "sid": self.sdk_sid})
            return httpx.Response(200, json={"success": "0", "error_code": "invalid username or password"})

        # Direct SDK password access for /events, /lpr_events, /pos_events
        if "password" in params and params.get("password") == "sdk-pass" and path in (
            "/events",
            "/lpr_events",
            "/pos_events",
        ):
            if path == "/events":
                return httpx.Response(
                    200,
                    json=[
                        {"timestamp": "1700000000000000", "type": "Motion Start", "origin": "ChanGuid1"},
                        {"timestamp": "1700000010000000", "type": "Motion Stop", "origin": "ChanGuid1"},
                    ],
                )
            if path == "/lpr_events":
                if params.get("plate_filter") == "empty" or getattr(self, "lpr_empty", False):
                    return httpx.Response(200, content=b"")
                return httpx.Response(
                    200,
                    json=[
                        {
                            "best_guess": "b663kt777",
                            "plate": "b663kt777",
                            "channel": "ChanGuid1",
                            "flags": "1073741825",
                            "quality": "98.90",
                            "time_bestview": "1700000000000000",
                        }
                    ],
                )
            if path == "/pos_events":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "event_timestamp": "1700000000000000",
                            "pos_terminal": "POS1",
                            "pos_terminal_name": "Cash1",
                            "type": "POSNG_POSITION_ADD",
                            "text": "Coffee",
                            "price": 250,
                        }
                    ],
                )

        sid = params.get("sid")
        sdk_only_prefixes = (
            "/objects",
            "/classes",
            "/events",
            "/pos_events",
            "/lpr_events",
            "/fr_events",
            "/deep_detector",
            "/screenshot",
            "/ptz",
            "/settings/users/user_add",
        )
        user_only_prefixes = (
            "/channels",
            "/get_video",
            "/archive_status",
            "/archive_command",
            "/archive_events",
        )

        if any(path.startswith(p) for p in sdk_only_prefixes) and sid != self.sdk_sid:
            return httpx.Response(200, json={"success": "0", "error_code": "invalid sid"})
        if any(path.startswith(p) for p in user_only_prefixes) and sid != self.user_sid:
            return httpx.Response(200, json={"success": "0", "error_code": "invalid sid"})

        if path == "/health":
            return httpx.Response(
                200,
                json={"disks": "1", "database": "1", "channels_total": "2", "channels_online": "2", "cpu_load": "12.50"},
            )

        if path == "/channels":
            return httpx.Response(
                200,
                json={
                    "channels": [
                        {
                            "guid": "ChanGuid1",
                            "name": "Camera 01",
                            "rights": "783",
                            "codec": "h264",
                            "have_mainstream": "1",
                            "have_substream": "1",
                            "have_ptz": "1",
                        }
                    ],
                    "remote_channels": [],
                    "zombies": [],
                    "templates": [],
                },
            )

        if path == "/objects/":
            if not self.sdk_sid_expired_once:
                self.sdk_sid_expired_once = True
                self.sdk_sid = "sdk-sid-2"
                return httpx.Response(401, json={"success": "0", "error_code": "invalid sid"})
            return httpx.Response(
                200,
                json=[
                    {"name": "Camera 01", "guid": "ChanGuid1", "class": "Channel", "parent": "Dev1"},
                    {"name": "LocalServer", "guid": "Srv1", "class": "Server", "parent": "Srv1"},
                ],
            )

        if path == "/objects/ChanGuid1":
            return httpx.Response(200, json={"guid": "ChanGuid1", "signal": "Signal", "motion": "No Motion"})

        if path == "/classes/Channel":
            return httpx.Response(
                200,
                json={
                    "possible_states_vector": [{"name": "signal", "values": ["No Signal", "Signal"]}],
                    "methods": [{"name": "manual_record_start", "parameters": []}],
                },
            )

        if path == "/objects/ChanGuid1/manual_record_start":
            return httpx.Response(200, json={"success": "1"})

        if path == "/objects/ChanGuid1/export_archive":
            return httpx.Response(200, json={"success": "1"})

        if path == "/settings/":
            return httpx.Response(200, json={"name": "Srv1", "subdirs": ["health", "ip_cameras", "users"], "values": ["name"]})

        if path == "/settings/health/":
            return httpx.Response(200, json={"name": "health", "subdirs": [], "values": ["cpu_usage"]})

        if path == "/settings/health/cpu_usage":
            return httpx.Response(200, json={"directory": "health/", "name": "cpu_usage", "type": "real", "value": "12.5"})

        if path == "/settings/ip_cameras/Dev1/channel00_video_bitrate":
            return httpx.Response(
                200,
                json={"directory": "ip_cameras/Dev1/", "name": "channel00_video_bitrate", "type": "integer", "value": self.bitrate},
            )

        if path.startswith("/settings/ip_cameras/Dev1/channel00_video_bitrate="):
            self.bitrate = path.split("=", 1)[1]
            return httpx.Response(200, json={"success": "1"})

        if path.startswith("/settings/users/user_add/"):
            return httpx.Response(200, json={"success": "1"})

        if path == "/screenshot/ChanGuid1":
            return httpx.Response(
                200,
                content=b"\xff\xd8\xff\xe0MOCKJPEG",
                headers={"content-type": "image/jpeg"},
            )

        if path == "/get_video":
            return httpx.Response(200, json={"success": 1, "token": "tok123"})

        if path == "/archive_status":
            st = params.get("type")
            if st == "calendar":
                return httpx.Response(200, json=[{"token": "tok123", "calendar": ["2026-12-05", "2026-12-06"]}])
            if st == "timeline":
                return httpx.Response(
                    200,
                    json=[{"token": "tok123", "day_start": "2026-12-06", "timeline": [{"begin": "3600", "end": "3660"}]}],
                )
            return httpx.Response(200, json=[{"token": "tok123", "state": "1", "speed": "0.000000"}])

        if path == "/archive_command":
            return httpx.Response(200, json={"success": "1"})

        if path == "/archive_events":
            return httpx.Response(
                200,
                json=[
                    {"event_name": "TimelineEvent", "day_start": "2026-12-06", "timeline": "F0"},
                    {"event_name": "ActivityLevelEvent", "day_start": "2026-12-06", "activities": "80"},
                    {"event_name": "SoundActivityLevelEvent", "day_start": "2026-12-06", "sound_activities": "CA"},
                ],
            )

        if path == "/export_tasks":
            return httpx.Response(200, json=[{"id": "exp1", "state": 2, "state_desc": "completed", "created_ts": "1700000000000000"}])

        if path == "/export_cancel":
            return httpx.Response(200, json={"success": "1"})

        if path == "/jit-export-create-task":
            return httpx.Response(200, json={"success": "1", "task_id": "jit1"})

        if path == "/jit-export-task-status":
            return httpx.Response(200, json={"success": 1, "active": False, "done": True, "progress": 100, "sended": 12})

        if path == "/jit-export-download":
            return httpx.Response(200, content=b"\x00\x00\x00\x18ftypmp42MOCK", headers={"content-type": "video/mp4"})

        if path == "/jit-export-cancel-task":
            return httpx.Response(200, json={"success": "1"})

        if path == "/events":
            self.events_poll_count += 1
            if self.events_poll_count >= 2:
                raise httpx.ReadTimeout("no new events")
            return httpx.Response(200, json=[{"timestamp": "1700000000000000", "type": "Motion Start", "origin": "ChanGuid1"}])

        if path == "/fr_events":
            return httpx.Response(
                200,
                json=[{"channel_guid": "ChanGuid1", "liveness": "1", "persons": [{"name": "Alice", "score": 9100}], "ts_appeared": "1700000000000000"}],
            )

        if path == "/deep_detector":
            if params.get("channel_guid") == "NoDetCh1":
                return httpx.Response(200, json={"error_code": "No detections exist", "success": 0})
            return httpx.Response(
                200,
                json=[{"channel_guid": "ChanGuid1", "zones": [{"zone_name": "Gate", "objects_inside": [{"class_id": "person", "confidence": "0.95"}]}]}],
            )

        if path == "/ptz":
            return httpx.Response(200, json={"success": "1"})

        return httpx.Response(404, json={"success": "0", "error_code": f"unhandled {path}"})


@pytest.fixture
def client_and_backend() -> tuple[TrassirClient, FakeTrassirBackend]:
    backend = FakeTrassirBackend()
    cfg = TrassirServerConfig(
        name="test",
        host="192.168.1.200",
        port=8080,
        username="Admin",
        password="user-pass",
        sdk_password="sdk-pass",
    )
    client = TrassirClient(
        cfg,
        transport=httpx.MockTransport(backend.handler),
        login_cooldown_sec=0.0,
    )
    return client, backend


async def test_dual_session_refresh_and_discovery(
    client_and_backend: tuple[TrassirClient, FakeTrassirBackend],
) -> None:
    client, backend = client_and_backend
    try:
        health = await client.get_health(include_detailed=True)
        assert health["health"]["channels_online"] == "2"
        assert health["detailed_health"]["cpu_usage"] == "12.5"

        # /objects/ triggers a 401 once and automatically refreshes sdk_sid
        objs = await client.get_objects()
        assert len(objs) == 2
        assert backend.sdk_sid == "sdk-sid-2"

        # /channels uses user_sid
        ch = await client.get_channels()
        assert ch["channels"][0]["guid"] == "ChanGuid1"

        # Resolve by name
        guid, name = await client.resolve_channel_guid("camera 01")
        assert guid == "ChanGuid1"
        assert name == "Camera 01"

        cls = await client.get_class("Channel")
        assert cls["methods"][0]["name"] == "manual_record_start"

        res = await client.call_object_method("ChanGuid1", "manual_record_start")
        assert res["success"] == "1"
    finally:
        await client.aclose()


async def test_settings_users_screenshot_and_streams(
    client_and_backend: tuple[TrassirClient, FakeTrassirBackend],
) -> None:
    client, _ = client_and_backend
    try:
        updated = await client.set_setting("ip_cameras/Dev1/channel00_video_bitrate", 8192)
        assert updated["readback"]["value"] == "8192"

        grp = await client.create_group("Operators")
        assert grp["step2"]["success"] == "1"
        usr = await client.create_user("op1", "pass123")
        assert usr["step3"]["success"] == "1"
        deleted = await client.delete_user("u1")
        assert deleted["response"]["success"] == "1"

        shot = await client.get_screenshot("Camera 01", timestamp="2026-12-06T12:00:00", figures=True)
        assert shot["bytes"].startswith(b"\xff\xd8\xff\xe0")
        assert shot["channel_guid"] == "ChanGuid1"

        stream = await client.open_video_stream("ChanGuid1", stream="main", container="rtsp")
        assert stream["token"] == "tok123"
        assert stream["urls"]["rtsp_stream"] == "rtsp://192.168.1.200:555/tok123"
    finally:
        await client.aclose()


async def test_archive_jit_export_events_and_ptz(
    client_and_backend: tuple[TrassirClient, FakeTrassirBackend],
    tmp_path: Path,
) -> None:
    client, _ = client_and_backend
    try:
        cal = await client.archive_status(status_type="calendar", channel="Camera 01")
        assert cal["entries"][0]["calendar"] == ["2026-12-05", "2026-12-06"]

        tl = await client.archive_status(status_type="timeline", channel="ChanGuid1")
        assert tl["entries"][0]["timeline_readable"][0]["start"] == "01:00:00"

        cmd = await client.archive_command("play", channel="ChanGuid1", start="2026-12-06T01:00:00", stop="2026-12-06T01:01:00", speed=1)
        assert cmd["response"]["success"] == "1"

        aev = await client.archive_events(channel="ChanGuid1")
        assert aev["events"][0]["timeline_decoded"]["total_active_seconds"] == 4
        assert aev["events"][1]["activities_decoded"]["total_active_seconds"] == 1
        assert aev["events"][2]["sound_activities_decoded"]["total_active_seconds"] == 2
        assert aev["events"][2]["sound_activities_decoded"]["intervals"][0]["peak_level"] == 12

        local_exp = await client.local_archive_export("ChanGuid1", "2026-12-06T01:00:00", "2026-12-06T01:05:00", "clip.avi")
        assert local_exp["response"]["success"] == "1"

        # >30 min JIT export rejected before hitting server
        with pytest.raises(TrassirApiError, match="30 minutes"):
            await client.jit_export_create("ChanGuid1", "2026-12-06T01:00:00", "2026-12-06T02:00:00")

        created = await client.jit_export_create("ChanGuid1", "2026-12-06T01:00:00", "2026-12-06T01:05:00")
        assert created["task_id"] == "jit1"
        out_mp4 = tmp_path / "clip.mp4"
        dl = await client.jit_export_download("jit1", out_mp4)
        assert dl["bytes_written"] > 0
        assert out_mp4.is_file()

        # Events: recent vs poll timeout
        recent = await client.get_events(mode="recent")
        assert len(recent["events"]) == 2
        poll1 = await client.get_events(mode="poll")
        assert len(poll1["events"]) == 1
        poll2 = await client.get_events(mode="poll")
        assert poll2["timed_out"] is True
        assert poll2["events"] == []

        lpr = await client.get_lpr_events()
        assert "LPR_UP" in lpr["events"][0]["flags_decoded"]["labels"]
        backend_ref = client._transport.handler.__self__  # type: ignore[attr-defined]
        backend_ref.lpr_empty = True
        lpr_empty = await client.get_lpr_events()
        assert lpr_empty["events"] == []
        assert lpr_empty["timed_out"] is False
        pos = await client.get_pos_events()
        assert pos["events"][0]["text"] == "Coffee"
        fr = await client.get_fr_events()
        assert fr["events"][0]["persons"][0]["name"] == "Alice"
        deep = await client.get_deep_detector("ChanGuid1")
        assert deep["zones_by_channel"][0]["zones"][0]["zone_name"] == "Gate"
        deep_empty = await client.get_deep_detector("NoDetCh1")
        assert deep_empty["zones_by_channel"] == []
        assert deep_empty["note"] == "No detections exist"

        ptz = await client.ptz_control("preset_goto", channel="Camera 01", preset=1)
        assert ptz["auto_opened"] is True
        assert ptz["response"]["success"] == "1"
    finally:
        await client.aclose()


async def test_concurrent_sid_refresh_single_login() -> None:
    login_calls = 0
    current_sid = "sid-1"

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal login_calls, current_sid
        if request.url.path == "/login":
            login_calls += 1
            current_sid = f"sid-{login_calls}"
            return httpx.Response(200, json={"success": 1, "sid": current_sid})
        if request.url.path == "/health":
            sid = request.url.params.get("sid")
            if sid == "sid-1":
                return httpx.Response(401, json={"success": "0", "error_code": "invalid sid"})
            return httpx.Response(200, json={"disks": "1"})
        return httpx.Response(404)

    cfg = TrassirServerConfig(name="race", host="192.168.1.200", sdk_password="sdk")
    client = TrassirClient(cfg, transport=httpx.MockTransport(handler), login_cooldown_sec=0.0)
    try:
        # Prime sid-1
        await client.login("sdk")
        assert login_calls == 1

        # Both concurrent calls fail on sid-1; only ONE extra /login should occur (total=2)
        r1, r2 = await asyncio.gather(client.get_health(), client.get_health())
        assert r1["health"]["disks"] == "1"
        assert r2["health"]["disks"] == "1"
        assert login_calls == 2
    finally:
        await client.aclose()
