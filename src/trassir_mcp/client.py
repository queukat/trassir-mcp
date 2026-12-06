"""Async HTTP client for the DSSL TRASSIR SDK API with dual-session lifecycle management."""

from __future__ import annotations

import asyncio
import json
import ssl
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import httpx

from .config import TrassirConfigStore, TrassirServerConfig
from .formatters import (
    decode_archive_state,
    decode_channel_rights,
    decode_hex_activity_levels,
    decode_hex_second_bitmap,
    decode_lpr_flags,
    format_seconds_of_day,
    format_us_timestamp,
    parse_timestamp_to_export_str,
    parse_timestamp_to_trassir,
    parse_timestamp_to_us,
)

AuthMode = Literal["auto", "sdk", "user"]


class TrassirError(RuntimeError):
    """Base error for TRASSIR SDK operations."""


class TrassirConfigError(TrassirError):
    """Raised when required server configuration or credentials are missing."""


class TrassirAuthError(TrassirError):
    """Raised when authentication fails or is rejected by TRASSIR."""


class TrassirApiError(TrassirError):
    """Raised when TRASSIR returns an API-level error."""

    def __init__(
        self,
        message: str,
        *,
        endpoint: str = "",
        status_code: int | None = None,
        error_code: str | None = None,
        payload: Any = None,
    ) -> None:
        super().__init__(message)
        self.endpoint = endpoint
        self.status_code = status_code
        self.error_code = error_code
        self.payload = payload


@dataclass
class SessionState:
    sid: str
    kind: Literal["sdk", "user"]
    acquired_at: float
    last_used_at: float


@dataclass
class CachedArchiveToken:
    token: str
    channel_guid: str
    stream: str
    container: str
    created_at: float
    last_used_at: float


def _is_auth_error_payload(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    success = str(payload.get("success", "")).strip()
    err = str(payload.get("error_code") or payload.get("error") or "").lower()
    return success == "0" and any(
        needle in err
        for needle in (
            "sid",
            "session",
            "auth",
            "login",
            "password",
            "access denied",
            "unauthorized",
            "permission",
            "rights",
        )
    )


def _is_error_payload(payload: Any) -> tuple[bool, str]:
    if not isinstance(payload, dict):
        return False, ""
    success = payload.get("success")
    if success is not None and str(success).strip() == "0":
        err = str(
            payload.get("error_code")
            or payload.get("error")
            or payload.get("message")
            or "TRASSIR returned success=0"
        )
        return True, err
    if "error_code" in payload and payload.get("error_code"):
        return True, str(payload["error_code"])
    return False, ""


def _build_verify_param(verify_tls: bool) -> bool | ssl.SSLContext:
    """Build an httpx verify parameter compatible with older TRASSIR TLS ciphers."""
    if verify_tls:
        return True
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        ctx.set_ciphers("DEFAULT@SECLEVEL=1")
    except ssl.SSLError:
        ctx.set_ciphers("DEFAULT")
    return ctx


class TrassirClient:
    """Async client encapsulating TRASSIR Web/SDK HTTP API semantics."""

    SESSION_TTL_SEC = 12 * 60.0  # Refresh proactively before TRASSIR's 15-min timeout
    ARCHIVE_TOKEN_TTL_SEC = 8.0  # Refresh proactively before TRASSIR's 10-sec token TTL

    def __init__(
        self,
        config: TrassirServerConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        login_cooldown_sec: float = 5.1,
    ) -> None:
        self.config = config
        self._transport = transport
        self._login_cooldown_sec = login_cooldown_sec
        self._http = httpx.AsyncClient(
            base_url=config.base_url,
            verify=True if transport is not None else _build_verify_param(config.verify_tls),
            timeout=httpx.Timeout(config.timeout),
            transport=transport,
        )
        self._sessions: dict[str, SessionState] = {}
        self._login_lock = asyncio.Lock()
        self._last_login_at: float = 0.0
        self._archive_tokens: dict[tuple[str, str], CachedArchiveToken] = {}
        self._channels_cache: tuple[float, dict[str, Any]] | None = None
        self._objects_cache: tuple[float, list[dict[str, Any]]] | None = None

    async def aclose(self) -> None:
        await self._http.aclose()

    def session_summary(self) -> dict[str, Any]:
        now = time.monotonic()
        summary: dict[str, Any] = {}
        for key, st in self._sessions.items():
            summary[key] = {
                "active": True,
                "kind": st.kind,
                "age_sec": round(now - st.acquired_at, 1),
                "idle_sec": round(now - st.last_used_at, 1),
            }
        return summary

    def _pick_auth_kind(self, auth_mode: AuthMode) -> Literal["sdk", "user"]:
        if auth_mode == "sdk":
            if not self.config.has_sdk_password:
                raise TrassirConfigError(
                    f"Server {self.config.name!r} requires TRASSIR_SDK_PASSWORD for this endpoint."
                )
            return "sdk"
        if auth_mode == "user":
            if not self.config.has_user_credentials:
                raise TrassirConfigError(
                    f"Server {self.config.name!r} requires TRASSIR_USERNAME and TRASSIR_PASSWORD for this endpoint."
                )
            return "user"
        if self.config.has_sdk_password:
            return "sdk"
        if self.config.has_user_credentials:
            return "user"
        raise TrassirConfigError(
            f"Server {self.config.name!r} has neither TRASSIR_SDK_PASSWORD nor TRASSIR_USERNAME/TRASSIR_PASSWORD configured."
        )

    async def login(
        self,
        kind: Literal["sdk", "user"],
        *,
        session_slot: str | None = None,
        force: bool = False,
        refresh_if_sid: str | None = None,
    ) -> SessionState:
        """Obtain (or reuse) a TRASSIR session id (sid), respecting 5-second login rate limit."""
        slot = session_slot or kind
        now = time.monotonic()
        existing = self._sessions.get(slot)
        if refresh_if_sid is not None:
            if existing and existing.sid != refresh_if_sid:
                return existing
        elif not force and existing and (now - existing.last_used_at) < self.SESSION_TTL_SEC:
            return existing

        async with self._login_lock:
            now = time.monotonic()
            existing = self._sessions.get(slot)
            if refresh_if_sid is not None:
                if existing and existing.sid != refresh_if_sid:
                    return existing
            elif not force and existing and (now - existing.last_used_at) < self.SESSION_TTL_SEC:
                return existing

            if self._login_cooldown_sec > 0 and self._last_login_at > 0:
                elapsed = now - self._last_login_at
                if elapsed < self._login_cooldown_sec:
                    await asyncio.sleep(self._login_cooldown_sec - elapsed)

            if kind == "sdk":
                if not self.config.has_sdk_password:
                    raise TrassirConfigError(
                        f"Server {self.config.name!r} is missing sdk_password."
                    )
                params = {"password": self.config.sdk_password}
            else:
                if not self.config.has_user_credentials:
                    raise TrassirConfigError(
                        f"Server {self.config.name!r} is missing username/password."
                    )
                params = {
                    "username": self.config.username,
                    "password": self.config.password,
                }

            self._last_login_at = time.monotonic()
            try:
                resp = await self._http.get("/login", params=params)
            except httpx.HTTPError as exc:
                raise TrassirAuthError(
                    f"Failed to connect to TRASSIR /login on {self.config.base_url}: {exc}"
                ) from exc

            if resp.status_code >= 400:
                raise TrassirAuthError(
                    f"TRASSIR /login failed with HTTP {resp.status_code}: {resp.text[:300]}"
                )

            try:
                data = resp.json()
            except ValueError as exc:
                raise TrassirAuthError(
                    f"TRASSIR /login returned non-JSON response: {resp.text[:300]}"
                ) from exc

            if str(data.get("success", "")).strip() != "1" or not data.get("sid"):
                err = data.get("error_code") or data.get("error") or str(data)
                raise TrassirAuthError(f"TRASSIR /login ({kind}) rejected: {err}")

            ts = time.monotonic()
            state = SessionState(
                sid=str(data["sid"]),
                kind=kind,
                acquired_at=ts,
                last_used_at=ts,
            )
            self._sessions[slot] = state
            return state

    async def request_raw(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        auth_mode: AuthMode = "auto",
        session_slot: str | None = None,
        use_direct_sdk_password: bool = False,
        timeout: float | None = None,
        allow_error_payload: bool = False,
    ) -> httpx.Response:
        """Execute an authenticated TRASSIR SDK request with automatic sid refresh."""
        clean_path = path if path.startswith("/") else f"/{path}"
        req_params: dict[str, Any] = {
            k: v for k, v in (params or {}).items() if v is not None
        }

        if use_direct_sdk_password:
            if not self.config.has_sdk_password:
                raise TrassirConfigError(
                    f"Server {self.config.name!r} requires TRASSIR_SDK_PASSWORD."
                )
            req_params["password"] = self.config.sdk_password
            try:
                resp = await self._http.request(
                    method.upper(),
                    clean_path,
                    params=req_params,
                    json=json_body,
                    timeout=timeout,
                )
            except httpx.HTTPError as exc:
                raise TrassirApiError(
                    f"HTTP error calling {clean_path}: {exc}", endpoint=clean_path
                ) from exc
            return resp

        kind = self._pick_auth_kind(auth_mode)
        slot = session_slot or kind

        failed_sid: str | None = None
        for attempt in range(2):
            session = await self.login(
                kind,
                session_slot=slot,
                refresh_if_sid=failed_sid if attempt > 0 else None,
            )
            call_params = dict(req_params)
            call_params["sid"] = session.sid
            try:
                resp = await self._http.request(
                    method.upper(),
                    clean_path,
                    params=call_params,
                    json=json_body,
                    timeout=timeout,
                )
            except httpx.ReadTimeout:
                raise
            except httpx.HTTPError as exc:
                raise TrassirApiError(
                    f"HTTP error calling {clean_path}: {exc}", endpoint=clean_path
                ) from exc

            session.last_used_at = time.monotonic()

            if resp.status_code in (401, 403) and attempt == 0:
                failed_sid = session.sid
                if self._sessions.get(slot) is session:
                    self._sessions.pop(slot, None)
                continue

            content_type = (resp.headers.get("content-type") or "").lower()
            if "json" in content_type or resp.text.lstrip().startswith("{"):
                try:
                    parsed = resp.json()
                except ValueError:
                    parsed = None
                if _is_auth_error_payload(parsed) and attempt == 0:
                    failed_sid = session.sid
                    if self._sessions.get(slot) is session:
                        self._sessions.pop(slot, None)
                    continue
                if not allow_error_payload:
                    is_err, err_msg = _is_error_payload(parsed)
                    if is_err:
                        raise TrassirApiError(
                            f"TRASSIR {clean_path} error: {err_msg}",
                            endpoint=clean_path,
                            status_code=resp.status_code,
                            error_code=err_msg,
                            payload=parsed,
                        )

            if resp.status_code >= 400:
                raise TrassirApiError(
                    f"TRASSIR {clean_path} returned HTTP {resp.status_code}: {resp.text[:400]}",
                    endpoint=clean_path,
                    status_code=resp.status_code,
                )
            return resp

        raise TrassirAuthError(f"TRASSIR {clean_path} authentication failed after retry.")

    async def request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        auth_mode: AuthMode = "auto",
        session_slot: str | None = None,
        use_direct_sdk_password: bool = False,
        timeout: float | None = None,
        allow_error_payload: bool = False,
    ) -> Any:
        resp = await self.request_raw(
            method,
            path,
            params=params,
            json_body=json_body,
            auth_mode=auth_mode,
            session_slot=session_slot,
            use_direct_sdk_password=use_direct_sdk_password,
            timeout=timeout,
            allow_error_payload=allow_error_payload,
        )
        try:
            return resp.json()
        except ValueError as exc:
            raise TrassirApiError(
                f"TRASSIR {path} returned invalid JSON: {resp.text[:300]}",
                endpoint=path,
                status_code=resp.status_code,
            ) from exc

    # ------------------------------------------------------------------
    # Health & Server Info
    # ------------------------------------------------------------------
    async def get_health(self, include_detailed: bool = False) -> dict[str, Any]:
        data = await self.request_json("GET", "/health", auth_mode="auto")
        result: dict[str, Any] = {"health": data}
        if include_detailed and self.config.has_sdk_password:
            try:
                folder = await self.get_settings("health/")
                details: dict[str, Any] = {}
                for key in folder.get("values") or []:
                    try:
                        val_obj = await self.get_settings(f"health/{key}")
                        if isinstance(val_obj, dict) and "value" in val_obj:
                            details[key] = val_obj["value"]
                    except TrassirError:
                        continue
                result["detailed_health"] = details
            except TrassirError as exc:
                result["detailed_health_error"] = str(exc)
        return result

    # ------------------------------------------------------------------
    # Objects & Classes & Methods
    # ------------------------------------------------------------------
    async def get_objects(self, *, use_cache: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        if use_cache and self._objects_cache and (now - self._objects_cache[0]) < 30.0:
            return self._objects_cache[1]
        data = await self.request_json("GET", "/objects/", auth_mode="sdk")
        if not isinstance(data, list):
            raise TrassirApiError(
                f"Unexpected /objects/ response type: {type(data).__name__}",
                endpoint="/objects/",
                payload=data,
            )
        self._objects_cache = (now, data)
        return data

    async def get_object(self, object_guid: str) -> Any:
        guid = object_guid.strip().strip("/")
        return await self.request_json("GET", f"/objects/{guid}", auth_mode="sdk")

    async def get_class(self, class_name: str) -> Any:
        cls = class_name.strip().strip("/")
        return await self.request_json("GET", f"/classes/{cls}", auth_mode="sdk")

    async def call_object_method(
        self,
        object_guid: str,
        method_name: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        guid = object_guid.strip().strip("/")
        method = method_name.strip().strip("/")
        return await self.request_json(
            "GET",
            f"/objects/{guid}/{method}",
            params=params or {},
            auth_mode="sdk",
        )

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    async def get_settings(
        self,
        path: str = "",
        *,
        include_values: bool = False,
        max_values: int = 100,
    ) -> Any:
        clean = path.strip().lstrip("/")
        if not clean:
            target = "/settings/"
            data = await self.request_json("GET", target, auth_mode="auto")
        elif clean.endswith("/"):
            target = f"/settings/{clean}"
            data = await self.request_json("GET", target, auth_mode="auto")
        else:
            # Caller may pass a folder without trailing '/' or a leaf value name.
            # Try exact path first, and fall back to folder path with trailing '/' if needed.
            try:
                data = await self.request_json(
                    "GET", f"/settings/{clean}", auth_mode="auto", allow_error_payload=True
                )
                is_err, _ = _is_error_payload(data)
                if is_err:
                    data = await self.request_json("GET", f"/settings/{clean}/", auth_mode="auto")
            except TrassirApiError:
                data = await self.request_json("GET", f"/settings/{clean}/", auth_mode="auto")

        if include_values and isinstance(data, dict) and isinstance(data.get("values"), list):
            base_dir = clean.rstrip("/")
            resolved_values: dict[str, Any] = {}
            for key in data["values"][:max_values]:
                sub_path = f"{base_dir}/{key}" if base_dir else key
                try:
                    item = await self.request_json(
                        "GET", f"/settings/{sub_path}", auth_mode="auto"
                    )
                    resolved_values[key] = item.get("value", item) if isinstance(item, dict) else item
                except TrassirError as exc:
                    resolved_values[key] = f"<error: {exc}>"
            data = dict(data)
            data["resolved_values"] = resolved_values
            if len(data["values"]) > max_values:
                data["resolved_values_truncated"] = True
        return data

    async def set_setting(
        self,
        path: str,
        value: str | int | float | bool,
        *,
        verify: bool = True,
    ) -> dict[str, Any]:
        clean = path.strip().strip("/")
        if not clean or "=" in clean:
            raise TrassirApiError(
                "Setting path must be a non-empty relative path without '=' (e.g. 'ip_cameras/<guid>/channel00_video_bitrate')."
            )
        val_str = ("1" if value else "0") if isinstance(value, bool) else str(value)

        encoded_val = quote(val_str, safe="")
        write_res = await self.request_json(
            "GET", f"/settings/{clean}={encoded_val}", auth_mode="auto"
        )
        result: dict[str, Any] = {
            "path": clean,
            "requested_value": val_str,
            "write_response": write_res,
        }
        if verify:
            try:
                result["readback"] = await self.request_json(
                    "GET", f"/settings/{clean}", auth_mode="auto"
                )
            except TrassirError as exc:
                result["readback_error"] = str(exc)
        return result

    # ------------------------------------------------------------------
    # Users & Groups
    # ------------------------------------------------------------------
    async def list_users(self) -> dict[str, Any]:
        return await self.get_settings("users/", include_values=False)

    async def create_group(self, group_name: str) -> dict[str, Any]:
        name = quote(group_name.strip(), safe="")
        r1 = await self.request_json(
            "GET", f"/settings/users/user_add/new_group_name={name}", auth_mode="sdk"
        )
        r2 = await self.request_json(
            "GET", "/settings/users/user_add/create_group_now=1", auth_mode="sdk"
        )
        return {"group_name": group_name, "step1": r1, "step2": r2}

    async def create_user(self, username: str, password: str) -> dict[str, Any]:
        if not password:
            raise TrassirApiError("User password cannot be empty in TRASSIR.")
        u = quote(username.strip(), safe="")
        p = quote(password, safe="")
        r1 = await self.request_json(
            "GET", f"/settings/users/user_add/new_user_name={u}", auth_mode="sdk"
        )
        r2 = await self.request_json(
            "GET", f"/settings/users/user_add/new_user_password={p}", auth_mode="sdk"
        )
        r3 = await self.request_json(
            "GET", "/settings/users/user_add/create_now=1", auth_mode="sdk"
        )
        return {"username": username, "step1": r1, "step2": r2, "step3": r3}

    async def delete_user(self, user_id: str) -> dict[str, Any]:
        uid = quote(user_id.strip(), safe="")
        res = await self.request_json(
            "GET", f"/settings/users/user_add/delete_user_id={uid}", auth_mode="sdk"
        )
        return {"deleted_user_id": user_id, "response": res}

    # ------------------------------------------------------------------
    # Channels & Resolution
    # ------------------------------------------------------------------
    async def get_channels(self, *, use_cache: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if use_cache and self._channels_cache and (now - self._channels_cache[0]) < 30.0:
            return self._channels_cache[1]
        data = await self.request_json("GET", "/channels", auth_mode="user")
        if not isinstance(data, dict):
            raise TrassirApiError(
                f"Unexpected /channels response type: {type(data).__name__}",
                endpoint="/channels",
                payload=data,
            )
        self._channels_cache = (now, data)
        return data

    async def resolve_channel_guid(self, channel_or_name: str) -> tuple[str, str | None]:
        """Resolve a channel GUID or name to (guid, resolved_name)."""
        target = channel_or_name.strip()
        if not target:
            raise TrassirApiError("Channel name or GUID must not be empty.")

        candidates: list[tuple[str, str]] = []
        if self.config.has_user_credentials:
            try:
                ch_data = await self.get_channels(use_cache=True)
                for group in ("channels", "remote_channels", "zombies"):
                    for item in ch_data.get(group) or []:
                        if isinstance(item, dict) and item.get("guid"):
                            candidates.append((str(item["guid"]), str(item.get("name") or "")))
            except TrassirError:
                pass

        if not candidates and self.config.has_sdk_password:
            try:
                objs = await self.get_objects(use_cache=True)
                for obj in objs:
                    if (
                        isinstance(obj, dict)
                        and str(obj.get("class") or "").lower() == "channel"
                        and obj.get("guid")
                    ):
                        candidates.append((str(obj["guid"]), str(obj.get("name") or "")))
            except TrassirError:
                pass

        if not candidates:
            return target, None

        for guid, name in candidates:
            if guid == target:
                return guid, name or None

        lowered = target.lower()
        exact_names = [(g, n) for g, n in candidates if n.lower() == lowered]
        if len(exact_names) == 1:
            return exact_names[0]
        if len(exact_names) > 1:
            choices = ", ".join(f"{n} ({g})" for g, n in exact_names[:10])
            raise TrassirApiError(
                f"Multiple channels match exact name {channel_or_name!r}: {choices}. Use a GUID."
            )

        partial = [(g, n) for g, n in candidates if lowered in n.lower()]
        if len(partial) == 1:
            return partial[0]
        if len(partial) > 1:
            choices = ", ".join(f"{n} ({g})" for g, n in partial[:10])
            raise TrassirApiError(
                f"Ambiguous channel query {channel_or_name!r}; matches: {choices}. Specify exact name or GUID."
            )

        # If target looks like an explicit GUID not in cache, allow passthrough
        if " " not in target and len(target) >= 6 and target.isalnum():
            return target, None

        raise TrassirApiError(f"Channel {channel_or_name!r} not found on {self.config.name!r}.")

    def format_channels_payload(
        self,
        raw: dict[str, Any],
        *,
        search: str | None = None,
        include_zombies: bool = True,
        include_templates: bool = True,
    ) -> dict[str, Any]:
        q = (search or "").strip().lower()

        def _enrich(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for ch in items:
                if not isinstance(ch, dict):
                    continue
                if q:
                    hay = f"{ch.get('name', '')} {ch.get('guid', '')} {ch.get('server_name', '')}".lower()
                    if q not in hay:
                        continue
                copy = dict(ch)
                if "rights" in copy:
                    copy["rights_decoded"] = decode_channel_rights(copy.get("rights"))
                out.append(copy)
            return out

        channels = _enrich(raw.get("channels") or [])
        remote_channels = _enrich(raw.get("remote_channels") or [])
        result: dict[str, Any] = {
            "channels_count": len(channels),
            "channels": channels,
            "remote_channels_count": len(remote_channels),
            "remote_channels": remote_channels,
        }
        if include_zombies:
            zombies = _enrich(raw.get("zombies") or [])
            result["zombies_count"] = len(zombies)
            result["zombies"] = zombies
        if include_templates:
            templates = raw.get("templates") or []
            if q:
                templates = [
                    t
                    for t in templates
                    if q in f"{t.get('name', '')} {t.get('guid', '')}".lower()
                ]
            result["templates_count"] = len(templates)
            result["templates"] = templates
        return result

    # ------------------------------------------------------------------
    # Screenshots & Video Streams
    # ------------------------------------------------------------------
    async def get_screenshot(
        self,
        channel: str,
        *,
        timestamp: str | int | float | None = None,
        figures: bool = False,
        server_guid: str | None = None,
    ) -> dict[str, Any]:
        guid, resolved_name = await self.resolve_channel_guid(channel)
        ts_param = parse_timestamp_to_trassir(timestamp)
        params: dict[str, Any] = {}
        if ts_param != "0":
            params["timestamp"] = ts_param
        if figures:
            params["figures"] = 1
        if server_guid:
            params["server"] = server_guid.strip()
            params["channel"] = guid
            path = "/screenshot"
        else:
            path = f"/screenshot/{guid}"

        resp = await self.request_raw("GET", path, params=params, auth_mode="sdk")
        ctype = (resp.headers.get("content-type") or "").lower()
        if "json" in ctype or resp.content.startswith(b"{"):
            try:
                err_payload = resp.json()
            except ValueError:
                err_payload = resp.text[:300]
            raise TrassirApiError(
                f"Screenshot failed for channel {guid}: {err_payload}",
                endpoint=path,
                payload=err_payload,
            )
        if not resp.content:
            raise TrassirApiError(
                f"Empty screenshot returned for channel {guid} (timestamp={ts_param}).",
                endpoint=path,
            )
        return {
            "channel_guid": guid,
            "channel_name": resolved_name,
            "timestamp": ts_param,
            "figures": figures,
            "content_type": ctype or "image/jpeg",
            "bytes": resp.content,
        }

    async def open_video_stream(
        self,
        channel: str,
        *,
        stream: Literal["main", "sub", "archive_main", "archive_sub"] = "main",
        container: Literal["mjpeg", "flv", "jpeg", "rtsp", "hls", "custom"] = "mjpeg",
        quality: int | None = None,
        framerate: int | None = None,
        audio: str | None = None,
        hw: bool | None = None,
        activate_stream: bool = False,
    ) -> dict[str, Any]:
        guid, resolved_name = await self.resolve_channel_guid(channel)
        params: dict[str, Any] = {
            "channel": guid,
            "stream": stream,
            "container": container,
        }
        if quality is not None:
            params["quality"] = quality
        if framerate is not None:
            params["framerate"] = framerate
        if audio:
            params["audio"] = audio
        if hw is not None:
            params["hw"] = "true" if hw else "false"

        data = await self.request_json("GET", "/get_video", params=params, auth_mode="user")
        token = str(data.get("token") or "")
        if not token:
            raise TrassirApiError(
                f"TRASSIR /get_video did not return a token: {data}",
                endpoint="/get_video",
                payload=data,
            )

        if stream.startswith("archive_"):
            now = time.monotonic()
            self._archive_tokens[(guid, stream)] = CachedArchiveToken(
                token=token,
                channel_guid=guid,
                stream=stream,
                container=container,
                created_at=now,
                last_used_at=now,
            )

        if activate_stream and self._transport is None:
            await self._touch_stream_token(token)

        return {
            "channel_guid": guid,
            "channel_name": resolved_name,
            "stream": stream,
            "container": container,
            "token": token,
            "urls": {
                "http_stream": f"{self.config.stream_base_url}/{token}",
                "rtsp_stream": f"{self.config.rtsp_base_url}/{token}",
                "hls_master": f"{self.config.base_url}/hls/{token}/master.m3u8",
                "audio_stream": f"{self.config.stream_base_url}/media/{token}?stream=audio&container=ogg",
                "ping": f"{self.config.stream_base_url}/{token}?ping",
            },
            "ttl_note": "Stream tokens expire after 10 seconds without activity; call ping URL or trassir_ping_stream to keep alive.",
        }

    async def _touch_stream_token(self, token: str) -> None:
        """Open/ping the stream endpoint briefly so TRASSIR activates archive readers."""
        url = f"{self.config.stream_base_url}/{token}"
        try:
            async with (
                httpx.AsyncClient(timeout=httpx.Timeout(1.5)) as stream_client,
                stream_client.stream("GET", url) as resp,
            ):
                async for _ in resp.aiter_bytes():
                    break
        except httpx.HTTPError:
            # Non-fatal: stream port 555 may be firewalled while 8080 works.
            pass

    async def ping_stream(self, token: str) -> dict[str, Any]:
        url = f"{self.config.stream_base_url}/{token.strip()}"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as stream_client:
                resp = await stream_client.get(url, params={"ping": ""})
                return {
                    "token": token,
                    "status_code": resp.status_code,
                    "ok": resp.status_code < 400,
                }
        except httpx.HTTPError as exc:
            raise TrassirApiError(f"Failed to ping stream token {token}: {exc}", endpoint=url) from exc

    async def _ensure_archive_token(
        self,
        channel: str | None = None,
        *,
        token: str | None = None,
        stream: Literal["archive_main", "archive_sub"] = "archive_main",
        hw: bool | None = None,
    ) -> tuple[str, str | None]:
        if token:
            return token.strip(), None
        if not channel:
            raise TrassirApiError("Provide either 'channel' or an existing archive 'token'.")
        guid, _ = await self.resolve_channel_guid(channel)
        now = time.monotonic()
        cached = self._archive_tokens.get((guid, stream))
        if cached and (now - cached.last_used_at) < self.ARCHIVE_TOKEN_TTL_SEC:
            cached.last_used_at = now
            return cached.token, guid
        opened = await self.open_video_stream(
            guid,
            stream=stream,
            container="mjpeg",
            hw=hw,
            activate_stream=True,
        )
        return opened["token"], guid

    # ------------------------------------------------------------------
    # Archive Navigation, Status, Events & Export
    # ------------------------------------------------------------------
    async def archive_status(
        self,
        *,
        status_type: Literal["state", "calendar", "timeline"] = "state",
        channel: str | None = None,
        token: str | None = None,
        stream: Literal["archive_main", "archive_sub"] = "archive_main",
        day: str | None = None,
        hw: bool | None = None,
    ) -> dict[str, Any]:
        tok, guid = await self._ensure_archive_token(channel, token=token, stream=stream, hw=hw)
        params: dict[str, Any] = {"type": status_type}
        if day:
            params["day"] = day
        raw = await self.request_json("GET", "/archive_status", params=params, auth_mode="user")
        items = raw if isinstance(raw, list) else [raw]
        matched = [it for it in items if isinstance(it, dict) and it.get("token") == tok]
        selected = matched or items

        formatted: list[dict[str, Any]] = []
        for entry in selected:
            if not isinstance(entry, dict):
                continue
            copy = dict(entry)
            if "state" in copy:
                copy["state_label"] = decode_archive_state(copy.get("state"))
            if "timeline" in copy and isinstance(copy["timeline"], list):
                copy["timeline_readable"] = [
                    {
                        "start": format_seconds_of_day(seg.get("begin", 0)),
                        "end": format_seconds_of_day(seg.get("end", 0)),
                        "begin_sec": int(seg.get("begin", 0)),
                        "end_sec": int(seg.get("end", 0)),
                    }
                    for seg in copy["timeline"]
                    if isinstance(seg, dict)
                ]
            formatted.append(copy)

        return {
            "channel_guid": guid,
            "token": tok,
            "type": status_type,
            "entries": formatted,
        }

    async def archive_command(
        self,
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
        *,
        channel: str | None = None,
        token: str | None = None,
        stream: Literal["archive_main", "archive_sub"] = "archive_main",
        start: str | int | float | None = None,
        stop: str | int | float | None = None,
        speed: float | None = None,
        timestamp: str | int | float | None = None,
        direction: int | None = None,
    ) -> dict[str, Any]:
        tok, guid = await self._ensure_archive_token(channel, token=token, stream=stream)
        params: dict[str, Any] = {"command": command, "token": tok}
        if start is not None:
            params["start"] = parse_timestamp_to_trassir(start)
        if stop is not None:
            params["stop"] = parse_timestamp_to_trassir(stop)
        if speed is not None:
            params["speed"] = speed
        if timestamp is not None:
            params["timestamp"] = parse_timestamp_to_trassir(timestamp)
        if direction is not None:
            params["direction"] = direction
        res = await self.request_json("GET", "/archive_command", params=params, auth_mode="user")
        return {"channel_guid": guid, "token": tok, "command": command, "response": res}

    async def archive_events(
        self,
        *,
        channel: str | None = None,
        token: str | None = None,
        stream: Literal["archive_main", "archive_sub"] = "archive_main",
        decode_bitmaps: bool = True,
    ) -> dict[str, Any]:
        tok, guid = await self._ensure_archive_token(channel, token=token, stream=stream)
        raw = await self.request_json(
            "GET", "/archive_events", params={"token": tok}, auth_mode="user"
        )
        events_out: list[dict[str, Any]] = []
        if isinstance(raw, list):
            for ev in raw:
                if not isinstance(ev, dict):
                    continue
                copy = dict(ev)
                if decode_bitmaps and ev.get("event_name") == "TimelineEvent" and "timeline" in ev:
                    copy["timeline_decoded"] = decode_hex_second_bitmap(str(ev["timeline"]))
                    copy.pop("timeline", None)
                elif (
                    decode_bitmaps
                    and ev.get("event_name") == "ActivityLevelEvent"
                    and "activities" in ev
                ):
                    copy["activities_decoded"] = decode_hex_activity_levels(str(ev["activities"]))
                    copy.pop("activities", None)
                elif (
                    decode_bitmaps
                    and ev.get("event_name") == "SoundActivityLevelEvent"
                    and "sound_activities" in ev
                ):
                    copy["sound_activities_decoded"] = decode_hex_activity_levels(
                        str(ev["sound_activities"])
                    )
                    copy.pop("sound_activities", None)
                events_out.append(copy)
        return {"channel_guid": guid, "token": tok, "events": events_out}

    async def local_archive_export(
        self,
        channel: str,
        start_time: str | int | float,
        end_time: str | int | float,
        filename: str,
        *,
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
    ) -> dict[str, Any]:
        guid, resolved_name = await self.resolve_channel_guid(channel)
        start_str = parse_timestamp_to_export_str(start_time)
        end_str = parse_timestamp_to_export_str(end_time)

        options: dict[str, Any] = {
            "is_hardware": 1 if is_hardware else 0,
            "want_ss": 1 if want_substream else 0,
        }
        if video_codec:
            options["video_codec"] = video_codec
        if video_resolution:
            options["video_resolution"] = video_resolution
        if video_bitrate is not None:
            options["video_bitrate"] = video_bitrate
        if audio_codec:
            options["audio_codec"] = audio_codec
        if audio_bitrate is not None:
            options["audio_bitrate"] = audio_bitrate
        if need_channel_name_watermark:
            options["need_channel_name_watermark"] = 1
        if need_timestamp_watermark:
            options["need_timestamp_watermark"] = 1
        if watermark_align != 1:
            options["watermark_align"] = watermark_align
        if need_fliprotate:
            options["need_fliprotate"] = 1
        if watermark_need_figures:
            options["watermark_need_figures"] = 1

        if operator_gui_guid:
            params = {
                "channel_name_or_guid": guid,
                "start_time_YYYYMMDD_HHMMSS": start_str,
                "end_time_YYYYMMDD_HHMMSS": end_str,
                "filename": filename,
                "options": json.dumps(options, ensure_ascii=False),
            }
            path = f"/objects/{operator_gui_guid.strip()}/archive_export_ex"
        else:
            params = {
                "start_time_YYYYMMDD_HHMMSS": start_str,
                "end_time_YYYYMMDD_HHMMSS": end_str,
                "filename": filename,
                "options": json.dumps(options, ensure_ascii=False),
            }
            path = f"/objects/{guid}/export_archive"

        res = await self.request_json("GET", path, params=params, auth_mode="sdk")
        return {
            "channel_guid": guid,
            "channel_name": resolved_name,
            "start_time": start_str,
            "end_time": end_str,
            "filename": filename,
            "options": options,
            "response": res,
        }

    async def local_export_tasks(self) -> Any:
        raw = await self.request_json("GET", "/export_tasks", auth_mode="auto")
        if isinstance(raw, list):
            for task in raw:
                if isinstance(task, dict):
                    for key in ("created_ts", "export_start_ts", "export_finish_ts"):
                        if task.get(key) and str(task[key]) != "0":
                            task[f"{key}_iso"] = format_us_timestamp(task[key])
        return raw

    async def local_export_cancel(self, task_id: str) -> Any:
        return await self.request_json(
            "GET", "/export_cancel", params={"task_id": task_id.strip()}, auth_mode="auto"
        )

    async def jit_export_create(
        self,
        channel: str,
        start_time: str | int | float,
        end_time: str | int | float,
        *,
        is_hardware: bool = False,
        prefer_substream: bool = False,
    ) -> dict[str, Any]:
        guid, resolved_name = await self.resolve_channel_guid(channel)
        start_us = parse_timestamp_to_us(start_time)
        end_us = parse_timestamp_to_us(end_time)
        if end_us <= start_us:
            raise TrassirApiError("end_time must be strictly after start_time.")
        if (end_us - start_us) > 30 * 60 * 1_000_000:
            raise TrassirApiError(
                "TRASSIR remote JIT export supports intervals up to 30 minutes maximum."
            )

        body = {
            "resource_guid": guid,
            "start_ts": start_us,
            "end_ts": end_us,
            "is_hardware": 1 if is_hardware else 0,
            "prefer_substream": 1 if prefer_substream else 0,
        }
        res = await self.request_json(
            "POST", "/jit-export-create-task", json_body=body, auth_mode="auto"
        )
        return {
            "channel_guid": guid,
            "channel_name": resolved_name,
            "start_ts": start_us,
            "end_ts": end_us,
            "task_id": res.get("task_id"),
            "response": res,
            "note": "Start /jit-export-download within 10 seconds or the temporary task will be purged.",
        }

    async def jit_export_status(self, task_id: str) -> Any:
        return await self.request_json(
            "POST",
            "/jit-export-task-status",
            json_body={"task_id": task_id.strip()},
            auth_mode="auto",
        )

    async def jit_export_cancel(self, task_id: str) -> Any:
        return await self.request_json(
            "GET",
            "/jit-export-cancel-task",
            params={"task_id": task_id.strip()},
            auth_mode="auto",
        )

    async def jit_export_download(
        self,
        task_id: str,
        output_path: str | Path,
        *,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        resp = await self.request_raw(
            "GET",
            "/jit-export-download",
            params={"task_id": task_id.strip()},
            auth_mode="auto",
            timeout=timeout,
        )
        dest.write_bytes(resp.content)
        return {
            "task_id": task_id,
            "output_path": str(dest.resolve()),
            "bytes_written": len(resp.content),
            "content_type": resp.headers.get("content-type"),
        }

    # ------------------------------------------------------------------
    # Events & Analytics
    # ------------------------------------------------------------------
    async def _fetch_event_stream(
        self,
        endpoint: str,
        *,
        mode: Literal["recent", "poll"] = "recent",
        timeout_sec: float = 3.0,
        extra_params: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        params = dict(extra_params or {})
        use_direct = mode == "recent"
        slot = f"events:{endpoint}"
        try:
            resp = await self.request_raw(
                "GET",
                endpoint,
                params=params,
                auth_mode="sdk",
                session_slot=slot if not use_direct else None,
                use_direct_sdk_password=use_direct,
                timeout=timeout_sec,
            )
        except httpx.ReadTimeout:
            return [], True

        if not resp.content.strip():
            return [], False

        try:
            raw = resp.json()
        except ValueError as exc:
            raise TrassirApiError(
                f"TRASSIR {endpoint} returned invalid JSON: {resp.text[:300]}",
                endpoint=endpoint,
                status_code=resp.status_code,
            ) from exc

        if not isinstance(raw, list):
            return ([raw] if isinstance(raw, dict) else []), False
        return raw, False

    async def get_events(
        self,
        *,
        mode: Literal["recent", "poll"] = "recent",
        timeout_sec: float = 3.0,
        origin: str | None = None,
        event_type: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        raw, timed_out = await self._fetch_event_stream(
            "/events", mode=mode, timeout_sec=timeout_sec
        )
        origin_filter = (origin or "").strip().lower()
        type_filter = (event_type or "").strip().lower()
        filtered: list[dict[str, Any]] = []
        for ev in raw:
            if not isinstance(ev, dict):
                continue
            if origin_filter and origin_filter not in str(ev.get("origin") or "").lower():
                continue
            if type_filter and type_filter not in str(ev.get("type") or "").lower():
                continue
            copy = dict(ev)
            if copy.get("timestamp"):
                copy["timestamp_iso"] = format_us_timestamp(copy["timestamp"])
            filtered.append(copy)
        return {
            "mode": mode,
            "timed_out": timed_out,
            "total_received": len(raw),
            "returned_count": min(len(filtered), limit),
            "events": filtered[-limit:] if limit > 0 else filtered,
        }

    async def get_lpr_events(
        self,
        *,
        mode: Literal["recent", "poll"] = "recent",
        timeout_sec: float = 3.0,
        track_points: bool = False,
        dedup_timeout_sec: int | None = None,
        plate_filter: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if track_points:
            params["track_points"] = "true"
        if dedup_timeout_sec is not None and mode == "poll":
            params["dedup_timeout_sec"] = dedup_timeout_sec
        raw, timed_out = await self._fetch_event_stream(
            "/lpr_events", mode=mode, timeout_sec=timeout_sec, extra_params=params
        )
        pf = (plate_filter or "").strip().lower()
        out: list[dict[str, Any]] = []
        for ev in raw:
            if not isinstance(ev, dict):
                continue
            if pf:
                hay = f"{ev.get('plate', '')} {ev.get('best_guess', '')}".lower()
                if pf not in hay:
                    continue
            copy = dict(ev)
            copy["flags_decoded"] = decode_lpr_flags(copy.get("flags"))
            for tk in ("time_bestview", "time_enter", "time_leave"):
                if copy.get(tk):
                    copy[f"{tk}_iso"] = format_us_timestamp(copy[tk])
            out.append(copy)
        return {
            "mode": mode,
            "timed_out": timed_out,
            "total_received": len(raw),
            "returned_count": min(len(out), limit),
            "events": out[-limit:] if limit > 0 else out,
        }

    async def get_pos_events(
        self,
        *,
        mode: Literal["recent", "poll"] = "recent",
        timeout_sec: float = 3.0,
        terminal_filter: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        raw, timed_out = await self._fetch_event_stream(
            "/pos_events", mode=mode, timeout_sec=timeout_sec
        )
        tf = (terminal_filter or "").strip().lower()
        out: list[dict[str, Any]] = []
        for ev in raw:
            if not isinstance(ev, dict):
                continue
            if tf:
                hay = f"{ev.get('pos_terminal', '')} {ev.get('pos_terminal_name', '')}".lower()
                if tf not in hay:
                    continue
            copy = dict(ev)
            for tk in ("event_timestamp", "receipt_timestamp"):
                if copy.get(tk):
                    copy[f"{tk}_iso"] = format_us_timestamp(copy[tk])
            out.append(copy)
        return {
            "mode": mode,
            "timed_out": timed_out,
            "total_received": len(raw),
            "returned_count": min(len(out), limit),
            "events": out[-limit:] if limit > 0 else out,
        }

    async def get_fr_events(
        self,
        *,
        filter_mode: Literal["all", "no_duplicates"] = "no_duplicates",
        timeout_sec: float = 3.0,
        limit: int = 100,
    ) -> dict[str, Any]:
        # /fr_events requires sid according to SDK spec
        raw, timed_out = await self._fetch_event_stream(
            "/fr_events",
            mode="poll",
            timeout_sec=timeout_sec,
            extra_params={"filter": filter_mode},
        )
        out: list[dict[str, Any]] = []
        for ev in raw:
            if not isinstance(ev, dict):
                continue
            copy = dict(ev)
            for tk in ("ts_appeared", "ts_best_view", "ts_disappeared"):
                if copy.get(tk):
                    copy[f"{tk}_iso"] = format_us_timestamp(copy[tk])
            out.append(copy)
        return {
            "filter": filter_mode,
            "timed_out": timed_out,
            "total_received": len(raw),
            "returned_count": min(len(out), limit),
            "events": out[-limit:] if limit > 0 else out,
        }

    async def get_deep_detector(self, channel: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {}
        guid: str | None = None
        if channel:
            guid, _ = await self.resolve_channel_guid(channel)
            params["channel_guid"] = guid
        raw = await self.request_json(
            "GET",
            "/deep_detector",
            params=params,
            auth_mode="sdk",
            allow_error_payload=True,
        )
        if isinstance(raw, dict) and str(raw.get("success", "")).strip() == "0":
            err = str(raw.get("error_code") or "")
            if "no detections" in err.lower():
                return {"channel_guid": guid, "zones_by_channel": [], "note": err}
            raise TrassirApiError(
                f"TRASSIR /deep_detector error: {err or raw}",
                endpoint="/deep_detector",
                error_code=err,
                payload=raw,
            )
        return {"channel_guid": guid, "zones_by_channel": raw}

    # ------------------------------------------------------------------
    # PTZ Control
    # ------------------------------------------------------------------
    async def ptz_control(
        self,
        command: str,
        *,
        channel: str | None = None,
        speed: int | None = None,
        speed_x: int | None = None,
        speed_y: int | None = None,
        pan: float | None = None,
        tilt: float | None = None,
        zoom: float | None = None,
        preset: int | None = None,
        auto_session: bool = True,
    ) -> dict[str, Any]:
        cmd = command.strip()
        guid: str | None = None
        if channel:
            guid, _ = await self.resolve_channel_guid(channel)

        if cmd == "open":
            if not guid:
                raise TrassirApiError("PTZ 'open' command requires 'channel'.")
            res = await self.request_json(
                "GET", "/ptz", params={"command": "open", "channel": guid}, auth_mode="sdk"
            )
            return {"command": cmd, "channel_guid": guid, "response": res}

        if cmd == "close":
            res = await self.request_json(
                "GET", "/ptz", params={"command": "close"}, auth_mode="sdk"
            )
            return {"command": cmd, "response": res}

        opened_here = False
        if auto_session and guid:
            await self.request_json(
                "GET", "/ptz", params={"command": "open", "channel": guid}, auth_mode="sdk"
            )
            opened_here = True

        params: dict[str, Any] = {"command": cmd}
        if speed is not None:
            params["speed"] = speed
        if speed_x is not None:
            params["speed_x"] = speed_x
        if speed_y is not None:
            params["speed_y"] = speed_y
        if pan is not None:
            params["pan"] = pan
        if tilt is not None:
            params["tilt"] = tilt
        if zoom is not None:
            params["zoom"] = zoom
        if preset is not None:
            params["preset"] = preset

        try:
            res = await self.request_json("GET", "/ptz", params=params, auth_mode="sdk")
        finally:
            if opened_here and cmd not in {"turn", "zoom", "focus", "iris"}:
                with suppress(TrassirError):
                    await self.request_json(
                        "GET", "/ptz", params={"command": "close"}, auth_mode="sdk"
                    )

        return {
            "command": cmd,
            "channel_guid": guid,
            "auto_opened": opened_here,
            "response": res,
        }


class TrassirClientPool:
    """Manages one TrassirClient per configured server profile."""

    def __init__(
        self,
        store: TrassirConfigStore,
        *,
        transport_factory: Any = None,
        login_cooldown_sec: float = 5.1,
    ) -> None:
        self.store = store
        self._transport_factory = transport_factory
        self._login_cooldown_sec = login_cooldown_sec
        self._clients: dict[str, TrassirClient] = {}

    def get_client(self, server: str | None = None) -> TrassirClient:
        cfg = self.store.get(server)
        if cfg.name not in self._clients:
            transport = self._transport_factory(cfg) if self._transport_factory else None
            self._clients[cfg.name] = TrassirClient(
                cfg,
                transport=transport,
                login_cooldown_sec=self._login_cooldown_sec,
            )
        return self._clients[cfg.name]

    def list_servers(self) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        for name, cfg in self.store.servers.items():
            entry = cfg.redacted_dict()
            entry["is_default"] = name == self.store.default_server
            client = self._clients.get(name)
            entry["sessions"] = client.session_summary() if client else {}
            items.append(entry)
        return {
            "default_server": self.store.default_server,
            "count": len(items),
            "servers": items,
        }

    async def close_all(self) -> None:
        for client in self._clients.values():
            await client.aclose()
        self._clients.clear()
