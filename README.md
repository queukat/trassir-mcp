# TRASSIR MCP Server (`trassir-mcp`)

[![TRASSIR SDK](https://img.shields.io/badge/TRASSIR_SDK-HTTP%2FHTTPS_REST-0A66C2?style=flat-square)](https://trassir.com/)
[![MCP](https://img.shields.io/badge/MCP-2.0%2B_(_stdio_%7C_HTTP_)-6D28D9?style=flat-square)](https://modelcontextprotocol.io/)
[![Tools](https://img.shields.io/badge/Capabilities-32_Tools_%C2%B7_4_Resources_%C2%B7_2_Prompts-059669?style=flat-square)](#справочник-возможностей)
[![Auth](https://img.shields.io/badge/Auth-Dual--Session_(SDK_%2B_User)-D97706?style=flat-square)](#ключевые-особенности)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/Tests-13_passed_(Mock_%2B_Live)-16A34A?style=flat-square)](#разработка-и-проверка)
[![Ruff](https://img.shields.io/badge/Code_Style-Ruff-D7FF64?style=flat-square&logo=ruff&logoColor=black)](https://docs.astral.sh/ruff/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue?style=flat-square)](LICENSE)

Полноценный [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) сервер для **DSSL TRASSIR VMS HTTP/Web SDK**. Позволяет AI-ассистентам диагностировать сервер, просматривать каналы и дерево объектов, получать живые и архивные скриншоты напрямую как изображения, управлять PTZ, работать с архивом и экспортировать фрагменты, а также читать события сервера и видеоаналитики.

---

## Ключевые особенности

- **Двухсессионная авторизация (`sdk` + `user`)**:
  - `TRASSIR_SDK_PASSWORD` (права `Script`) автоматически используется для `/objects/`, `/classes/`, `/events`, `/lpr_events`, `/pos_events`, `/fr_events`, `/deep_detector`, `/screenshot`, `/ptz`, `/settings/users/user_add/`.
  - `TRASSIR_USERNAME` + `TRASSIR_PASSWORD` автоматически используются для `/channels`, `/get_video`, `/archive_status`, `/archive_command`, `/archive_events`.
- **Защита от блокировок, гонок и TLS-сюрпризов**:
  - Single-flight обновление `sid` под `asyncio.Lock` до истечения 15-минутного TTL и при `401` / `invalid sid`, плюс соблюдение 5-секундного cooldown на `/login`.
  - Поддержка self-signed сертификатов и `DEFAULT@SECLEVEL=1` для встроенного HTTPS-сервера TRASSIR (при `TRASSIR_VERIFY_TLS=false`).
- **Мультисерверность и универсальный поиск конфигов**:
  - Поиск `.env` / `servers.json` в корне проекта, текущей директории и `~/.config/trassir-mcp/`, либо через переменные окружения / `TRASSIR_SERVERS_JSON`.
- **Визуальный анализ**: `trassir_get_screenshot` возвращает JSON-метаданные первым блоком и JPEG-кадр вторым (`ImageContent`), чтобы работали и мультимодальные, и текстовые клиенты (`return_image=false`).
- **Умный разбор данных TRASSIR**:
  - Декодирование 16-битной маски прав каналов, флагов AutoTRASSIR LPR, `TimelineEvent` (посекундная карта записи) и `ActivityLevelEvent` / `SoundActivityLevelEvent` (уровень активности 0..15 по секундам).
  - События поддерживают `mode="recent"` (последние 100 событий без блокировки) и `mode="poll"` (инкрементальный long-poll с безопасным таймаутом).
- **Безопасность мутаций**: запись настроек (`trassir_set_setting`), вызов методов объектов (`trassir_call_object_method`) и управление пользователями (`trassir_manage_users`) требуют явного `confirm=True`.

---

## Форматы видео, потоков и экспорта

| Сценарий | Инструмент | Поддерживаемые форматы |
| :--- | :--- | :--- |
| **Удалённый экспорт архива (JIT)** | `trassir_jit_export_clip` / `trassir_jit_export_create` | **`.mp4`** (скачивается по HTTP, до 30 минут за задачу) |
| **Локальный экспорт на сервер TRASSIR** | `trassir_local_archive_export` | **`.avi`** (`out_format=0`) или проприетарный **`.travi`** (`out_format=1`) в папку `Screenshots` сервера; видеокодеки `""` (без перекодирования), `MPEG4`, `WMV` (Windows); аудио `""`, `No audio`, `PCM`, `WMA` (Windows) |
| **Потоки live / archive** | `trassir_open_video_stream` | `mjpeg`, `flv`, `rtsp`, `hls`, `jpeg`, `custom` (аудио `ogg`/`aac`) |
| **Скриншоты (live / archive)** | `trassir_get_screenshot` | **JPEG** (`image/jpeg`, с фигурами или без) |

---

## Подготовка сервера TRASSIR

В настройках сервера (**Веб-сервер -> SDK**):
1. Включите **TRASSIR SDK** и нужные разрешения: *Дерево объектов, Вызов методов, События, События POS, События AutoTRASSIR, Deep Events, Чтение настроек, Скриншоты, Управление PTZ, FLV/JPEG/MJPEG*.
2. Укажите **Пароль к SDK** (использует права служебного пользователя `Script`).
3. Для `/channels`, `/get_video` и архива включите у пользователя (например, отдельной учётной записи `mcp_viewer`) флаг **Разрешить подключение с мобильного/из браузера** и нужные права на каналы/архив.

---

## Установка и конфиг

### Вариант 1: Локальная установка (`uv` или `pip`)

```bash
git clone https://github.com/queukat/trassir-mcp.git
cd trassir-mcp

uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
```

### Конфигурация

Создайте `.env` в корне репозитория или в `~/.config/trassir-mcp/.env` (либо передавайте переменные напрямую в конфиге MCP-клиента):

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

Для нескольких серверов используйте [servers.example.json](servers.example.json) → `~/.config/trassir-mcp/servers.json` (или `TRASSIR_SERVERS_FILE` / `TRASSIR_SERVERS_JSON`).

> **Важно про приватный репозиторий и `uvx`**: пока репозиторий приватный, `uvx --from git+https://github.com/queukat/trassir-mcp.git` сработает только при настроенной Git-авторизации на машине (SSH-ключ / Git Credential Manager / `gh auth`). Без авторизации используйте локальный клон (ниже).

---

## Подключение в разных MCP-клиентах

### 1. Antigravity / Claude Desktop / Cursor (JSON)

- Antigravity: `~/.gemini/config/mcp_config.json`
- Cursor: `.cursor/mcp.json` (в проекте) или `~/.cursor/mcp.json`
- Claude Desktop: `claude_desktop_config.json`

```json
{
  "mcpServers": {
    "trassir": {
      "command": "/path/to/trassir-mcp/.venv/bin/python",
      "args": ["-m", "trassir_mcp"],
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
*(На Windows укажите `C:\\path\\to\\trassir-mcp\\.venv\\Scripts\\python.exe`. Блок `"env"` можно опустить, если заполнен `~/.config/trassir-mcp/.env`.)*

### 2. OpenAI Codex CLI (`~/.codex/config.toml`)

```toml
[mcp_servers.trassir]
command = "/path/to/trassir-mcp/.venv/bin/python"
args = ["-m", "trassir_mcp"]

[mcp_servers.trassir.env]
TRASSIR_HOST = "192.168.1.200"
TRASSIR_PORT = "8080"
TRASSIR_USERNAME = "Admin"
TRASSIR_PASSWORD = "your_user_password"
TRASSIR_SDK_PASSWORD = "your_sdk_password"
```

### 3. Claude Code CLI

```bash
claude mcp add trassir \
  -e TRASSIR_HOST=192.168.1.200 \
  -e TRASSIR_PORT=8080 \
  -e TRASSIR_USERNAME=Admin \
  -e TRASSIR_PASSWORD=your_user_password \
  -e TRASSIR_SDK_PASSWORD=your_sdk_password \
  -- /path/to/trassir-mcp/.venv/bin/python -m trassir_mcp
```

---

## Справочник возможностей

### Инструменты (32 tools)

| Категория | Инструменты |
| :--- | :--- |
| **Сервер и здоровье** | `trassir_list_servers`, `trassir_login`, `trassir_server_health` |
| **Каналы и дерево объектов** | `trassir_list_channels`, `trassir_get_objects`, `trassir_get_object`, `trassir_get_class`, `trassir_call_object_method` |
| **Настройки и пользователи** | `trassir_get_settings`, `trassir_set_setting`, `trassir_manage_users` |
| **Скриншоты и видеопотоки** | `trassir_get_screenshot`, `trassir_open_video_stream`, `trassir_ping_stream` |
| **Архив и экспорт** | `trassir_archive_status`, `trassir_archive_command`, `trassir_archive_events`, `trassir_local_archive_export`, `trassir_local_export_tasks`, `trassir_local_export_cancel`, `trassir_jit_export_create`, `trassir_jit_export_status`, `trassir_jit_export_download`, `trassir_jit_export_cancel`, `trassir_jit_export_clip` |
| **События и видеоаналитика** | `trassir_get_events`, `trassir_get_lpr_events`, `trassir_get_pos_events`, `trassir_get_fr_events`, `trassir_get_deep_detector` |
| **PTZ и Raw SDK** | `trassir_ptz_control`, `trassir_raw_request` |

### MCP Resources и Prompts

- **Resources**: `trassir://servers`, `trassir://{server}/channels`, `trassir://{server}/health`, `trassir://{server}/objects`
- **Prompts**: `investigate_incident`, `server_health_audit`

---

## Разработка и проверка

```bash
ruff check .
pytest -v
uv build
```

## Лицензия

[MIT](LICENSE)
