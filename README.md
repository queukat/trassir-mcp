# TRASSIR MCP Server (`trassir-mcp`)

[![CI](https://github.com/queukat/trassir-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/queukat/trassir-mcp/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![MCP](https://img.shields.io/badge/MCP-2.0%2B-purple.svg)](https://modelcontextprotocol.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Полноценный [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) сервер для **DSSL TRASSIR VMS HTTP/Web SDK**. Позволяет AI-ассистентам диагностировать сервер, просматривать каналы и дерево объектов, получать живые и архивные скриншоты (напрямую как изображения), управлять PTZ, работать с архивом и экспортировать фрагменты в `.mp4`, а также читать события сервера и видеоаналитики.

---

## Ключевые особенности

- **Двухсессионная авторизация (`sdk` + `user`)**:
  - `TRASSIR_SDK_PASSWORD` (права `Script`) автоматически используется для `/objects/`, `/classes/`, `/events`, `/lpr_events`, `/pos_events`, `/fr_events`, `/deep_detector`, `/screenshot`, `/ptz`, `/settings/users/user_add/`.
  - `TRASSIR_USERNAME` + `TRASSIR_PASSWORD` автоматически используются для `/channels`, `/get_video`, `/archive_status`, `/archive_command`, `/archive_events`.
- **Защита от блокировок и совместимость с TLS**:
  - Кэширование `sid`, проактивное обновление до истечения 15-минутного TTL, авто-перелогин при `invalid sid` / `401` и встроенный 5-секундный cooldown на `/login`.
  - Поддержка self-signed сертификатов и `SECLEVEL=1` для встроенного HTTPS-сервера TRASSIR (при `TRASSIR_VERIFY_TLS=false`).
- **Мультисерверность**: переключение между несколькими серверами через `servers.json` / `TRASSIR_SERVERS_JSON` или одиночный сервер через `.env`.
- **Визуальный анализ**: `trassir_get_screenshot` возвращает JPEG-кадр как `ImageContent` (модель видит кадр) + JSON-метаданные + опциональное сохранение на диск.
- **Удобный архив и события**:
  - Декодирование 16-битной маски прав каналов, флагов AutoTRASSIR LPR, `TimelineEvent` (посекундная карта записи) и `ActivityLevelEvent` / `SoundActivityLevelEvent` (уровни активности по секундам).
  - События поддерживают режимы `recent` (последние 100 событий без блокировки) и `poll` (инкрементальный long-poll с безопасным таймаутом).
- **Безопасность мутаций**: запись настроек (`trassir_set_setting`), вызов методов объектов (`trassir_call_object_method`) и управление пользователями (`trassir_manage_users`) требуют явного `confirm=True`.

---

## Подготовка сервера TRASSIR

В настройках сервера (**Веб-сервер -> SDK**):
1. Включите **TRASSIR SDK** и нужные разрешения: *Дерево объектов, Вызов методов, События, События POS, События AutoTRASSIR, Deep Events, Чтение настроек, Скриншоты, Управление PTZ, FLV/JPEG/MJPEG*.
2. Укажите **Пароль к SDK** (использует права служебного пользователя `Script`).
3. Для работы с `/channels`, `/get_video` и архивом включите у пользователя (или отдельной учётной записи вроде `mcp_viewer`) право **Разрешить подключение с мобильного/из браузера** и права на нужные каналы/архив.

---

## Установка и настройка

### 1. Конфигурация (один сервер или несколько)

Скопируйте [.env.example](.env.example) в `.env`:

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

Для нескольких серверов скопируйте [servers.example.json](servers.example.json) в `servers.json` (или задайте путь в `TRASSIR_SERVERS_FILE` / JSON в `TRASSIR_SERVERS_JSON`).

### 2. Локальная установка (`uv` или `pip`)

```bash
git clone https://github.com/queukat/trassir-mcp.git
cd trassir-mcp

# Через uv:
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -e ".[dev]"

# Или через pip:
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Запуск вручную (`stdio` по умолчанию, либо `streamable-http` / `sse`):

```bash
trassir-mcp
# или:
python -m trassir_mcp --transport streamable-http --host 127.0.0.1 --port 8000
```

---

## Подключение к MCP-клиентам

### Antigravity / Claude Desktop / Cursor (`mcp_config.json`)

Если заполнили `.env` в корне репозитория:

```json
{
  "mcpServers": {
    "trassir": {
      "command": "/path/to/trassir-mcp/.venv/bin/python",
      "args": ["-m", "trassir_mcp"]
    }
  }
}
```

Либо передайте параметры напрямую через `env` (удобно с `uvx`):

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

- **Resources**:
  - `trassir://servers` — список настроенных профилей (секреты скрыты)
  - `trassir://{server}/channels` — каналы сервера
  - `trassir://{server}/health` — состояние здоровья сервера
  - `trassir://{server}/objects` — дерево объектов
- **Prompts**:
  - `investigate_incident` — пошаговый разбор инцидента на камере (события, таймлайн архива, скриншоты, экспорт клипа)
  - `server_health_audit` — аудит дисков, БД, каналов, скриптов и последних ошибок

---

## Разработка и проверка

```bash
ruff check .
pytest -v
uv build
```

## Лицензия

[MIT](LICENSE)
