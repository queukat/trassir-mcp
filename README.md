<!-- mcp-name: io.github.queukat/trassir-mcp -->

# TRASSIR MCP Server (`trassir-mcp`)

> **Language:** **English** | [Русский](README.ru.md)

[![TRASSIR SDK](https://img.shields.io/badge/TRASSIR_SDK-HTTP%2FHTTPS_REST-0A66C2?style=flat-square)](https://trassir.com/)
[![MCP](https://img.shields.io/badge/MCP-2.0%2B_(stdio_%7C_HTTP)-6D28D9?style=flat-square)](https://modelcontextprotocol.io/)
[![Tools](https://img.shields.io/badge/Capabilities-32_Tools_%C2%B7_4_Resources_%C2%B7_2_Prompts-059669?style=flat-square)](#tool-reference)
[![Auth](https://img.shields.io/badge/Auth-Dual--Session_(SDK_%2B_User)-D97706?style=flat-square)](#key-features)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/Tests-13_passed_(Mock_%2B_Live)-16A34A?style=flat-square)](#development--testing)
[![Ruff](https://img.shields.io/badge/Code_Style-Ruff-D7FF64?style=flat-square&logo=ruff&logoColor=black)](https://docs.astral.sh/ruff/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue?style=flat-square)](LICENSE)

A full-featured [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server for the **DSSL TRASSIR VMS HTTP/Web SDK**. Enables AI assistants (Claude, Codex, Cursor, Antigravity, etc.) to inspect server health, browse channels and object trees, capture live/archived JPEG frames directly as visual images, control PTZ cameras, navigate and export archive footage, and read real-time server & video analytics events.

---

## Key Features

- **Automatic Dual-Session Auth (`sdk` + `user`)**:
  - `TRASSIR_SDK_PASSWORD` (`Script` user rights) is automatically used for `/objects/`, `/classes/`, `/events`, `/lpr_events`, `/pos_events`, `/fr_events`, `/deep_detector`, `/screenshot`, `/ptz`, and `/settings/users/user_add/`.
  - `TRASSIR_USERNAME` + `TRASSIR_PASSWORD` are automatically used for `/channels`, `/get_video`, `/archive_status`, `/archive_command`, and `/archive_events`.
- **Resilient Session Lifecycle & TLS Compatibility**:
  - Single-flight `sid` refresh under `asyncio.Lock` before TRASSIR's 15-minute idle TTL and on `401` / `invalid sid`, while respecting the 5-second `/login` cooldown.
  - Works out of the box with TRASSIR's self-signed HTTPS certificates and older TLS ciphers (`DEFAULT@SECLEVEL=1` when `TRASSIR_VERIFY_TLS=false`).
- **Multi-Server & Portable Config Discovery**:
  - Supports multiple TRASSIR servers via `servers.json` / `TRASSIR_SERVERS_JSON` or a single server via `.env` / environment variables.
  - Automatically checks project root, current working directory, and `~/.config/trassir-mcp/`.
- **Visual Camera Inspection**: `trassir_get_screenshot` returns structured JSON metadata first (`TextContent`) and the raw JPEG frame second (`ImageContent`), supporting both multimodal and text-only clients (`return_image=false`).
- **Human-Readable TRASSIR Decoders**:
  - Decodes 16-bit channel rights bitmasks, AutoTRASSIR LPR flags, `TimelineEvent` (per-second recording bitmaps), and `ActivityLevelEvent` / `SoundActivityLevelEvent` (per-second intensity 0..15).
  - Event endpoints support both `mode="recent"` (non-blocking last 100 events) and `mode="poll"` (incremental long-poll with bounded timeout).
- **Mutation Safety Gates**: modifying settings (`trassir_set_setting`), invoking object methods (`trassir_call_object_method`), and creating/deleting users (`trassir_manage_users`) require explicit `confirm=True`.

---

## Supported Media & Export Formats

| Workflow | Tool | Formats |
| :--- | :--- | :--- |
| **Remote Archive Export (JIT)** | `trassir_jit_export_clip` / `trassir_jit_export_create` | **`.mp4`** (downloaded over HTTP, up to 30 min per task) |
| **Local Server Archive Export** | `trassir_local_archive_export` | **`.avi`** (`out_format=0`) or proprietary **`.travi`** (`out_format=1`) saved to TRASSIR's `Screenshots` folder; video codecs `""` (passthrough), `MPEG4`, `WMV` (Windows); audio `""`, `No audio`, `PCM`, `WMA` (Windows) |
| **Live & Archive Streams** | `trassir_open_video_stream` | `mjpeg`, `flv`, `rtsp`, `hls`, `jpeg`, `custom` (audio `ogg`/`aac`) |
| **Snapshots (Live / Archive)** | `trassir_get_screenshot` | **JPEG** (`image/jpeg`, optional analytics overlays via `figures=true`) |

---

## TRASSIR Server Prerequisites

In TRASSIR **Server Settings → Web Server → SDK**:
1. Enable **TRASSIR SDK** and the required permission flags (*Object tree, Call methods, Events, POS events, AutoTRASSIR events, Deep Events, Read settings, Screenshots, PTZ, FLV/JPEG/MJPEG*).
2. Set an **SDK Password** (uses the built-in `Script` user permissions).
3. For `/channels`, `/get_video`, and archive endpoints, enable **Allow connection from mobile/browser** on a dedicated user account with the required channel/archive permissions.

---

## Installation & Configuration

### Quick Run with `uvx`

```bash
uvx --from git+https://github.com/queukat/trassir-mcp.git trassir-mcp
```

*(Once published to PyPI, you can also run `uvx trassir-mcp` directly.)*

### Local Installation (`uv` or `pip`)

```bash
git clone https://github.com/queukat/trassir-mcp.git
cd trassir-mcp

uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
```

### Environment Variables

Create `.env` in the repository root or `~/.config/trassir-mcp/.env` (see [.env.example](.env.example)), or pass variables in your MCP client config:

```env
TRASSIR_HOST=192.168.1.200
TRASSIR_PORT=8080
TRASSIR_STREAM_PORT=555
TRASSIR_SCHEME=https
TRASSIR_VERIFY_TLS=false
TRASSIR_TIMEOUT=15

TRASSIR_USERNAME=Admin
TRASSIR_PASSWORD=your_user_password
TRASSIR_SDK_PASSWORD=your_sdk_password
```

For multiple servers, copy [servers.example.json](servers.example.json) to `~/.config/trassir-mcp/servers.json` (or set `TRASSIR_SERVERS_FILE` / `TRASSIR_SERVERS_JSON`).

---

## Connecting to MCP Clients

### Antigravity / Claude Desktop / Cursor (JSON)

- Antigravity: `~/.gemini/config/mcp_config.json`
- Cursor: `.cursor/mcp.json` or `~/.cursor/mcp.json`
- Claude Desktop: `claude_desktop_config.json`

```json
{
  "mcpServers": {
    "trassir": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/queukat/trassir-mcp.git", "trassir-mcp"],
      "env": {
        "TRASSIR_HOST": "192.168.1.200",
        "TRASSIR_PORT": "8080",
        "TRASSIR_USERNAME": "Admin",
        "TRASSIR_PASSWORD": "your_user_password",
        "TRASSIR_SDK_PASSWORD": "your_sdk_password"
      }
    }
  }
}
```

### OpenAI Codex CLI (`~/.codex/config.toml`)

```toml
[mcp_servers.trassir]
command = "uvx"
args = ["--from", "git+https://github.com/queukat/trassir-mcp.git", "trassir-mcp"]

[mcp_servers.trassir.env]
TRASSIR_HOST = "192.168.1.200"
TRASSIR_PORT = "8080"
TRASSIR_USERNAME = "Admin"
TRASSIR_PASSWORD = "your_user_password"
TRASSIR_SDK_PASSWORD = "your_sdk_password"
```

### Claude Code CLI

```bash
claude mcp add trassir \
  -e TRASSIR_HOST=192.168.1.200 \
  -e TRASSIR_PORT=8080 \
  -e TRASSIR_USERNAME=Admin \
  -e TRASSIR_PASSWORD=your_user_password \
  -e TRASSIR_SDK_PASSWORD=your_sdk_password \
  -- uvx --from git+https://github.com/queukat/trassir-mcp.git trassir-mcp
```

---

## Tool Reference

### Tools (32)

| Category | Tools |
| :--- | :--- |
| **Server & Health** | `trassir_list_servers`, `trassir_login`, `trassir_server_health` |
| **Channels & Object Tree** | `trassir_list_channels`, `trassir_get_objects`, `trassir_get_object`, `trassir_get_class`, `trassir_call_object_method` |
| **Settings & Users** | `trassir_get_settings`, `trassir_set_setting`, `trassir_manage_users` |
| **Screenshots & Streams** | `trassir_get_screenshot`, `trassir_open_video_stream`, `trassir_ping_stream` |
| **Archive & Export** | `trassir_archive_status`, `trassir_archive_command`, `trassir_archive_events`, `trassir_local_archive_export`, `trassir_local_export_tasks`, `trassir_local_export_cancel`, `trassir_jit_export_create`, `trassir_jit_export_status`, `trassir_jit_export_download`, `trassir_jit_export_cancel`, `trassir_jit_export_clip` |
| **Events & Analytics** | `trassir_get_events`, `trassir_get_lpr_events`, `trassir_get_pos_events`, `trassir_get_fr_events`, `trassir_get_deep_detector` |
| **PTZ & Raw SDK** | `trassir_ptz_control`, `trassir_raw_request` |

### Resources & Prompts

- **Resources**: `trassir://servers`, `trassir://{server}/channels`, `trassir://{server}/health`, `trassir://{server}/objects`
- **Prompts**: `investigate_incident`, `server_health_audit`

---

## Development & Testing

```bash
ruff check .
pytest -v
uv build
```

## License

[MIT](LICENSE)
