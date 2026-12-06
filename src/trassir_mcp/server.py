"""Full-featured MCP Server for DSSL TRASSIR VMS HTTP/Web SDK."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import wraps
import json
from pathlib import Path
from typing import Any, Literal, TypeVar

import mcp.types as types
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .client import TrassirClientPool, TrassirError
from .config import load_config
from .formatters import filter_objects

_READ_ONLY = types.ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
_WRITE_ACTION = types.ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
_DESTRUCTIVE = types.ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)


def _json_text(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


_F = TypeVar("_F", bound=Callable[..., Any])


def _mcp_tool(mcp: MCPServer, **tool_kwargs: Any) -> Callable[[_F], _F]:
    """Register an MCP tool and surface Trassir/config errors cleanly via ToolError."""

    def decorator(fn: _F) -> _F:
        @wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(*args, **kwargs)
            except (TrassirError, KeyError, ValueError) as exc:
                raise ToolError(str(exc)) from exc

        return mcp.tool(**tool_kwargs)(wrapper)  # type: ignore[return-value]

    return decorator


def create_server(pool: TrassirClientPool | None = None) -> MCPServer:
    """Build and configure the TRASSIR MCPServer instance."""
    active_pool = pool or TrassirClientPool(load_config())

    @asynccontextmanager
    async def _lifespan(_server: MCPServer) -> AsyncIterator[dict[str, Any]]:
        try:
            yield {"pool": active_pool}
        finally:
            await active_pool.close_all()

    mcp = MCPServer(
        name="trassir-mcp",
        title="TRASSIR VMS SDK",
        instructions=(
            "MCP server for DSSL TRASSIR VMS HTTP/Web SDK. Supports multi-server management, "
            "dual-session auth (SDK password + user account), server health, object tree & classes, "
            "settings read/write, users/groups, channels, live/archive JPEG screenshots (returned as images), "
            "video/audio stream tokens, PTZ control, archive calendar/timeline/playback/events, "
            "local and remote JIT MP4 archive export, and real-time/recent events "
            "(server, AutoTRASSIR LPR, ActivePOS, Face Recognition, Deep Detector)."
        ),
        lifespan=_lifespan,
    )

    # ------------------------------------------------------------------
    # 1. Servers, Authentication & Health
    # ------------------------------------------------------------------
    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_list_servers() -> dict[str, Any]:
        """List configured TRASSIR server profiles (credentials redacted) and active session states."""
        return active_pool.list_servers()

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_login(
        auth_type: Literal["both", "sdk", "user"] = "both",
        force: bool = False,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Authenticate against TRASSIR /login and verify available SDK and/or user session capabilities."""
        client = active_pool.get_client(server)
        results: dict[str, Any] = {"server": client.config.name, "base_url": client.config.base_url}

        if auth_type in ("both", "sdk") and client.config.has_sdk_password:
            st = await client.login("sdk", force=force)
            results["sdk_session"] = {"ok": True, "kind": st.kind}
        elif auth_type == "sdk":
            results["sdk_session"] = {"ok": False, "reason": "TRASSIR_SDK_PASSWORD not configured"}

        if auth_type in ("both", "user") and client.config.has_user_credentials:
            st = await client.login("user", force=force)
            results["user_session"] = {"ok": True, "kind": st.kind, "username": client.config.username}
        elif auth_type == "user":
            results["user_session"] = {
                "ok": False,
                "reason": "TRASSIR_USERNAME / TRASSIR_PASSWORD not configured",
            }

        return results

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_server_health(
        include_detailed: bool = False,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Get TRASSIR server health metrics (/health), optionally including /settings/health/ indicators."""
        client = active_pool.get_client(server)
        return await client.get_health(include_detailed=include_detailed)

    # ------------------------------------------------------------------
    # 2. Channels, Object Tree, Classes & Object Methods
    # ------------------------------------------------------------------
    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_list_channels(
        search: str | None = None,
        include_zombies: bool = True,
        include_templates: bool = True,
        use_cache: bool = False,
        server: str | None = None,
    ) -> dict[str, Any]:
        """List TRASSIR channels, remote channels, zombies, and templates (/channels) with decoded rights."""
        client = active_pool.get_client(server)
        raw = await client.get_channels(use_cache=use_cache)
        return client.format_channels_payload(
            raw,
            search=search,
            include_zombies=include_zombies,
            include_templates=include_templates,
        )

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_get_objects(
        search: str | None = None,
        class_filter: str | None = None,
        parent_guid: str | None = None,
        max_items: int = 200,
        use_cache: bool = False,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Inspect the TRASSIR object tree (/objects/) with optional search, class_filter, and parent_guid."""
        client = active_pool.get_client(server)
        objects = await client.get_objects(use_cache=use_cache)
        return filter_objects(
            objects,
            search=search,
            class_filter=class_filter,
            parent_guid=parent_guid,
            max_items=max_items,
        )

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_get_object(
        object_guid: str,
        server: str | None = None,
    ) -> Any:
        """Inspect a single TRASSIR object's current state and properties (/objects/{guid})."""
        client = active_pool.get_client(server)
        return await client.get_object(object_guid)

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_get_class(
        class_name: str,
        server: str | None = None,
    ) -> Any:
        """Get possible states and callable methods for a TRASSIR object class (/classes/{class_name}, case-sensitive, e.g. 'Channel', 'OperatorGUI', 'Server')."""
        client = active_pool.get_client(server)
        return await client.get_class(class_name)

    @_mcp_tool(mcp, annotations=_DESTRUCTIVE)
    async def trassir_call_object_method(
        object_guid: str,
        method_name: str,
        params: dict[str, Any] | None = None,
        confirm: bool = False,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Execute a method on a TRASSIR object (/objects/{guid}/{method}). Set confirm=True to execute."""
        if not confirm:
            return {
                "executed": False,
                "reason": "Confirmation required: pass confirm=True to invoke an object method on TRASSIR.",
                "planned": {
                    "object_guid": object_guid,
                    "method_name": method_name,
                    "params": params or {},
                },
            }
        client = active_pool.get_client(server)
        res = await client.call_object_method(object_guid, method_name, params=params)
        return {
            "executed": True,
            "object_guid": object_guid,
            "method_name": method_name,
            "params": params or {},
            "response": res,
        }

    # ------------------------------------------------------------------
    # 3. Settings (Read & Write) & User Management
    # ------------------------------------------------------------------
    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_get_settings(
        path: str = "",
        include_values: bool = False,
        max_values: int = 100,
        server: str | None = None,
    ) -> Any:
        """Read TRASSIR settings folder or parameter (/settings/{path}). Set include_values=True to resolve leaf values in a folder."""
        client = active_pool.get_client(server)
        return await client.get_settings(
            path, include_values=include_values, max_values=max_values
        )

    @_mcp_tool(mcp, annotations=_DESTRUCTIVE)
    async def trassir_set_setting(
        path: str,
        value: str | int | float | bool,
        confirm: bool = False,
        verify: bool = True,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Write a TRASSIR server setting (/settings/{path}={value}). Set confirm=True to apply."""
        if not confirm:
            return {
                "applied": False,
                "reason": "Confirmation required: pass confirm=True to modify a TRASSIR setting.",
                "planned": {"path": path, "value": value},
            }
        client = active_pool.get_client(server)
        res = await client.set_setting(path, value, verify=verify)
        res["applied"] = True
        return res

    @_mcp_tool(mcp, annotations=_DESTRUCTIVE)
    async def trassir_manage_users(
        action: Literal["list", "inspect", "create_group", "create_user", "delete_user"],
        target_id: str | None = None,
        name: str | None = None,
        password: str | None = None,
        confirm: bool = False,
        server: str | None = None,
    ) -> dict[str, Any]:
        """List/inspect TRASSIR users & groups, or create/delete users and groups (confirm=True required for mutations)."""
        client = active_pool.get_client(server)
        if action == "list":
            return await client.list_users()
        if action == "inspect":
            if not target_id:
                raise TrassirError("action='inspect' requires 'target_id' (user/group GUID or name like 'Admin').")
            return await client.get_settings(f"users/{target_id.strip()}/", include_values=True)

        if not confirm:
            return {
                "executed": False,
                "reason": "Confirmation required: pass confirm=True for user/group mutations.",
                "planned": {"action": action, "target_id": target_id, "name": name},
            }

        if action == "create_group":
            if not name:
                raise TrassirError("action='create_group' requires 'name'.")
            return await client.create_group(name)
        if action == "create_user":
            if not name or not password:
                raise TrassirError("action='create_user' requires both 'name' and non-empty 'password'.")
            return await client.create_user(name, password)
        if action == "delete_user":
            if not target_id:
                raise TrassirError("action='delete_user' requires 'target_id' (user GUID).")
            return await client.delete_user(target_id)
        raise TrassirError(f"Unsupported action: {action}")

    # ------------------------------------------------------------------
    # 4. Screenshots & Live/Archive Video Streams
    # ------------------------------------------------------------------
    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_get_screenshot(
        channel: str,
        timestamp: str | int | float | None = None,
        figures: bool = False,
        server_guid: str | None = None,
        save_path: str | None = None,
        return_image: bool = True,
        server: str | None = None,
    ) -> list[types.TextContent | types.ImageContent]:
        """Capture a live or archived JPEG frame from a channel (by name or GUID). Returns visual ImageContent plus metadata."""
        client = active_pool.get_client(server)
        shot = await client.get_screenshot(
            channel,
            timestamp=timestamp,
            figures=figures,
            server_guid=server_guid,
        )
        raw_bytes: bytes = shot["bytes"]
        saved_to: str | None = None
        if save_path:
            dest = Path(save_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw_bytes)
            saved_to = str(dest.resolve())

        meta = {
            "channel_guid": shot["channel_guid"],
            "channel_name": shot["channel_name"],
            "timestamp": shot["timestamp"],
            "figures": shot["figures"],
            "content_type": shot["content_type"],
            "size_bytes": len(raw_bytes),
            "saved_to": saved_to,
        }
        blocks: list[types.TextContent | types.ImageContent] = [
            types.TextContent(type="text", text=_json_text(meta))
        ]
        if return_image:
            blocks.append(Image(data=raw_bytes, format="jpeg").to_image_content())
        return blocks

    @_mcp_tool(mcp, annotations=_WRITE_ACTION)
    async def trassir_open_video_stream(
        channel: str,
        stream: Literal["main", "sub", "archive_main", "archive_sub"] = "main",
        container: Literal["mjpeg", "flv", "jpeg", "rtsp", "hls", "custom"] = "mjpeg",
        quality: int | None = None,
        framerate: int | None = None,
        audio: str | None = None,
        hw: bool | None = None,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Request a live or archive video/audio stream token (/get_video) and return playable HTTP/RTSP/HLS URLs."""
        client = active_pool.get_client(server)
        return await client.open_video_stream(
            channel,
            stream=stream,
            container=container,
            quality=quality,
            framerate=framerate,
            audio=audio,
            hw=hw,
        )

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_ping_stream(
        token: str,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Keep a TRASSIR stream token alive (?ping on stream port 555)."""
        client = active_pool.get_client(server)
        return await client.ping_stream(token)

    # ------------------------------------------------------------------
    # 5. Archive Status, Navigation, Events & Export
    # ------------------------------------------------------------------
    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_archive_status(
        status_type: Literal["state", "calendar", "timeline"] = "calendar",
        channel: str | None = None,
        token: str | None = None,
        stream: Literal["archive_main", "archive_sub"] = "archive_main",
        day: str | None = None,
        hw: bool | None = None,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Query archive state, available calendar dates, or recorded timeline fragments (/archive_status)."""
        client = active_pool.get_client(server)
        return await client.archive_status(
            status_type=status_type,
            channel=channel,
            token=token,
            stream=stream,
            day=day,
            hw=hw,
        )

    @_mcp_tool(mcp, annotations=_WRITE_ACTION)
    async def trassir_archive_command(
        command: Literal[
            "play",
            "stop",
            "seek",
            "next",
            "prev",
            "frame_first",
            "frame_last",
            "frame_next",
            "frame_prev",
        ],
        channel: str | None = None,
        token: str | None = None,
        stream: Literal["archive_main", "archive_sub"] = "archive_main",
        start: str | int | float | None = None,
        stop: str | int | float | None = None,
        speed: float | None = None,
        timestamp: str | int | float | None = None,
        direction: int | None = None,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Control archive playback (/archive_command: play, stop, seek, frame_next, frame_prev, etc.)."""
        client = active_pool.get_client(server)
        return await client.archive_command(
            command,
            channel=channel,
            token=token,
            stream=stream,
            start=start,
            stop=stop,
            speed=speed,
            timestamp=timestamp,
            direction=direction,
        )

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_archive_events(
        channel: str | None = None,
        token: str | None = None,
        stream: Literal["archive_main", "archive_sub"] = "archive_main",
        decode_bitmaps: bool = True,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Fetch archive events (/archive_events), decoding TimelineEvent and ActivityLevelEvent bitmaps into readable time ranges."""
        client = active_pool.get_client(server)
        return await client.archive_events(
            channel=channel,
            token=token,
            stream=stream,
            decode_bitmaps=decode_bitmaps,
        )

    @_mcp_tool(mcp, annotations=_WRITE_ACTION)
    async def trassir_local_archive_export(
        channel: str,
        start_time: str | int | float,
        end_time: str | int | float,
        filename: str,
        is_hardware: bool = False,
        want_substream: bool = False,
        video_codec: str = "",
        video_resolution: str = "",
        video_bitrate: int | None = None,
        audio_codec: str = "",
        audio_bitrate: int | None = None,
        need_channel_name_watermark: bool = False,
        need_timestamp_watermark: bool = False,
        watermark_align: int = 1,
        need_fliprotate: bool = False,
        watermark_need_figures: bool = False,
        operator_gui_guid: str | None = None,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Start a local server-side archive export into TRASSIR's Screenshots folder (/objects/{guid}/export_archive)."""
        client = active_pool.get_client(server)
        return await client.local_archive_export(
            channel,
            start_time,
            end_time,
            filename,
            is_hardware=is_hardware,
            want_substream=want_substream,
            video_codec=video_codec,
            video_resolution=video_resolution,
            video_bitrate=video_bitrate,
            audio_codec=audio_codec,
            audio_bitrate=audio_bitrate,
            need_channel_name_watermark=need_channel_name_watermark,
            need_timestamp_watermark=need_timestamp_watermark,
            watermark_align=watermark_align,
            need_fliprotate=need_fliprotate,
            watermark_need_figures=watermark_need_figures,
            operator_gui_guid=operator_gui_guid,
        )

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_local_export_tasks(server: str | None = None) -> Any:
        """List local archive export tasks and progress (/export_tasks)."""
        client = active_pool.get_client(server)
        return await client.local_export_tasks()

    @_mcp_tool(mcp, annotations=_DESTRUCTIVE)
    async def trassir_local_export_cancel(
        task_id: str,
        server: str | None = None,
    ) -> Any:
        """Cancel a local archive export task (/export_cancel)."""
        client = active_pool.get_client(server)
        return await client.local_export_cancel(task_id)

    @_mcp_tool(mcp, annotations=_WRITE_ACTION)
    async def trassir_jit_export_create(
        channel: str,
        start_time: str | int | float,
        end_time: str | int | float,
        is_hardware: bool = False,
        prefer_substream: bool = False,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Create a remote MP4 archive export task (/jit-export-create-task, max 30 min window)."""
        client = active_pool.get_client(server)
        return await client.jit_export_create(
            channel,
            start_time,
            end_time,
            is_hardware=is_hardware,
            prefer_substream=prefer_substream,
        )

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_jit_export_status(
        task_id: str,
        server: str | None = None,
    ) -> Any:
        """Check status/progress of a remote JIT export task (/jit-export-task-status)."""
        client = active_pool.get_client(server)
        return await client.jit_export_status(task_id)

    @_mcp_tool(mcp, annotations=_WRITE_ACTION)
    async def trassir_jit_export_download(
        task_id: str,
        output_path: str,
        timeout_sec: float = 120.0,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Download an active remote JIT export MP4 (/jit-export-download) to output_path."""
        client = active_pool.get_client(server)
        return await client.jit_export_download(task_id, output_path, timeout=timeout_sec)

    @_mcp_tool(mcp, annotations=_DESTRUCTIVE)
    async def trassir_jit_export_cancel(
        task_id: str,
        server: str | None = None,
    ) -> Any:
        """Cancel a remote JIT export task (/jit-export-cancel-task)."""
        client = active_pool.get_client(server)
        return await client.jit_export_cancel(task_id)

    @_mcp_tool(mcp, annotations=_WRITE_ACTION)
    async def trassir_jit_export_clip(
        channel: str,
        start_time: str | int | float,
        end_time: str | int | float,
        output_path: str,
        is_hardware: bool = False,
        prefer_substream: bool = False,
        timeout_sec: float = 120.0,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Create a remote JIT export task and immediately download the MP4 clip to output_path."""
        client = active_pool.get_client(server)
        created = await client.jit_export_create(
            channel,
            start_time,
            end_time,
            is_hardware=is_hardware,
            prefer_substream=prefer_substream,
        )
        task_id = str(created.get("task_id") or "")
        if not task_id:
            return {"created": created, "downloaded": False}

        downloaded = await client.jit_export_download(
            task_id, output_path, timeout=timeout_sec
        )
        status: Any = None
        try:
            status = await client.jit_export_status(task_id)
        except TrassirError:
            pass
        return {
            "channel_guid": created["channel_guid"],
            "channel_name": created["channel_name"],
            "task_id": task_id,
            "output_path": downloaded["output_path"],
            "bytes_written": downloaded["bytes_written"],
            "status": status,
        }

    # ------------------------------------------------------------------
    # 6. Events & Video Analytics
    # ------------------------------------------------------------------
    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_get_events(
        mode: Literal["recent", "poll"] = "recent",
        timeout_sec: float = 3.0,
        origin: str | None = None,
        event_type: str | None = None,
        limit: int = 100,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Get TRASSIR server/motion/system events (/events). Use mode='recent' for last 100 events or 'poll' for incremental events."""
        client = active_pool.get_client(server)
        return await client.get_events(
            mode=mode,
            timeout_sec=timeout_sec,
            origin=origin,
            event_type=event_type,
            limit=limit,
        )

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_get_lpr_events(
        mode: Literal["recent", "poll"] = "recent",
        timeout_sec: float = 3.0,
        track_points: bool = False,
        dedup_timeout_sec: int | None = None,
        plate_filter: str | None = None,
        limit: int = 100,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Get AutoTRASSIR license plate recognition events (/lpr_events) with decoded lane/direction/list flags."""
        client = active_pool.get_client(server)
        return await client.get_lpr_events(
            mode=mode,
            timeout_sec=timeout_sec,
            track_points=track_points,
            dedup_timeout_sec=dedup_timeout_sec,
            plate_filter=plate_filter,
            limit=limit,
        )

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_get_pos_events(
        mode: Literal["recent", "poll"] = "recent",
        timeout_sec: float = 3.0,
        terminal_filter: str | None = None,
        limit: int = 100,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Get ActivePOS cash register transaction events (/pos_events)."""
        client = active_pool.get_client(server)
        return await client.get_pos_events(
            mode=mode,
            timeout_sec=timeout_sec,
            terminal_filter=terminal_filter,
            limit=limit,
        )

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_get_fr_events(
        filter_mode: Literal["all", "no_duplicates"] = "no_duplicates",
        timeout_sec: float = 3.0,
        limit: int = 100,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Get TRASSIR Face Recognition / Tracker events (/fr_events)."""
        client = active_pool.get_client(server)
        return await client.get_fr_events(
            filter_mode=filter_mode,
            timeout_sec=timeout_sec,
            limit=limit,
        )

    @_mcp_tool(mcp, annotations=_READ_ONLY)
    async def trassir_get_deep_detector(
        channel: str | None = None,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Get Neural Object Detector zone states and detected objects (/deep_detector)."""
        client = active_pool.get_client(server)
        return await client.get_deep_detector(channel=channel)

    # ------------------------------------------------------------------
    # 7. PTZ Camera Control
    # ------------------------------------------------------------------
    @_mcp_tool(mcp, annotations=_WRITE_ACTION)
    async def trassir_ptz_control(
        command: Literal[
            "open",
            "close",
            "turn",
            "zoom",
            "focus",
            "autofocus",
            "iris",
            "autoiris",
            "position_set",
            "stop",
            "preset_goto",
            "preset_save",
            "preset_delete",
            "preset_patrol_start",
            "menu_on",
            "menu_off",
            "menu_up",
            "menu_down",
            "menu_left",
            "menu_right",
            "menu_zoom_in",
            "menu_zoom_out",
            "menu_escape",
            "menu_enter",
        ],
        channel: str | None = None,
        speed: int | None = None,
        speed_x: int | None = None,
        speed_y: int | None = None,
        pan: float | None = None,
        tilt: float | None = None,
        zoom: float | None = None,
        preset: int | None = None,
        auto_session: bool = True,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Control PTZ camera (/ptz): turn, zoom, focus, presets, absolute positioning, patrol, or OSD menu."""
        client = active_pool.get_client(server)
        return await client.ptz_control(
            command,
            channel=channel,
            speed=speed,
            speed_x=speed_x,
            speed_y=speed_y,
            pan=pan,
            tilt=tilt,
            zoom=zoom,
            preset=preset,
            auto_session=auto_session,
        )

    # ------------------------------------------------------------------
    # 8. Raw SDK Escape Hatch
    # ------------------------------------------------------------------
    @_mcp_tool(mcp, annotations=_DESTRUCTIVE)
    async def trassir_raw_request(
        path: str,
        method: Literal["GET", "POST"] = "GET",
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        auth_mode: Literal["auto", "sdk", "user"] = "auto",
        server: str | None = None,
    ) -> dict[str, Any]:
        """Send an arbitrary authenticated TRASSIR SDK HTTP request for endpoints not covered by dedicated tools."""
        client = active_pool.get_client(server)
        resp = await client.request_raw(
            method,
            path,
            params=params,
            json_body=json_body,
            auth_mode=auth_mode,
            allow_error_payload=True,
        )
        ctype = (resp.headers.get("content-type") or "").lower()
        body: Any
        try:
            body = resp.json()
        except ValueError:
            body = resp.text[:4000] if ("text" in ctype or "json" in ctype or not resp.content.startswith(b"\xff\xd8")) else f"<binary {len(resp.content)} bytes>"
        return {
            "status_code": resp.status_code,
            "content_type": ctype,
            "body": body,
        }

    # ------------------------------------------------------------------
    # MCP Resources
    # ------------------------------------------------------------------
    @mcp.resource("trassir://servers", mime_type="application/json")
    async def resource_servers() -> str:
        """List configured TRASSIR server profiles."""
        return _json_text(active_pool.list_servers())

    @mcp.resource("trassir://{server}/channels", mime_type="application/json")
    async def resource_channels(server: str) -> str:
        """Channels configured on a TRASSIR server."""
        client = active_pool.get_client(server)
        raw = await client.get_channels()
        return _json_text(client.format_channels_payload(raw))

    @mcp.resource("trassir://{server}/health", mime_type="application/json")
    async def resource_health(server: str) -> str:
        """Health summary of a TRASSIR server."""
        client = active_pool.get_client(server)
        return _json_text(await client.get_health(include_detailed=False))

    @mcp.resource("trassir://{server}/objects", mime_type="application/json")
    async def resource_objects(server: str) -> str:
        """Object tree of a TRASSIR server."""
        client = active_pool.get_client(server)
        return _json_text(await client.get_objects())

    # ------------------------------------------------------------------
    # MCP Prompts
    # ------------------------------------------------------------------
    @mcp.prompt(
        name="investigate_incident",
        description="Investigate a camera incident around a timestamp using events, archive timeline, and screenshots.",
    )
    def prompt_investigate_incident(channel: str, timestamp: str = "now") -> str:
        return (
            f"Investigate activity on TRASSIR channel '{channel}' around '{timestamp}':\n"
            "1. Resolve the channel with trassir_list_channels (or trassir_get_objects) and check its current state.\n"
            "2. Call trassir_get_events(mode='recent', origin=<channel_guid>) to inspect recent motion/system events.\n"
            "3. Call trassir_archive_status(status_type='calendar', channel=<channel_guid>) and "
            "trassir_archive_status(status_type='timeline', channel=<channel_guid>) plus trassir_archive_events.\n"
            "4. Capture visual frames via trassir_get_screenshot around the target timestamp (with figures=True if helpful).\n"
            "5. Summarize findings and offer to export an MP4 clip with trassir_jit_export_clip."
        )

    @mcp.prompt(
        name="server_health_audit",
        description="Run a complete TRASSIR server health, storage, channel, and script audit.",
    )
    def prompt_server_health_audit(server: str = "default") -> str:
        return (
            f"Perform a comprehensive health audit of TRASSIR server '{server}':\n"
            "1. Call trassir_server_health(include_detailed=True, server=...) to check disks, DB, CPU/GPU, archive depth, license, and automation scripts.\n"
            "2. Call trassir_list_channels(server=...) and check for offline/zombie channels or unexpected states.\n"
            "3. Call trassir_get_events(mode='recent', limit=50, server=...) to spot recent errors, disconnects, or alarms.\n"
            "4. Summarize issues, warnings, and recommended actions."
        )

    return mcp
