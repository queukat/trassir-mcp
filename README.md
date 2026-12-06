# TRASSIR MCP Server (`trassir-mcp`)

Полноценный Model Context Protocol (MCP) сервер для **DSSL TRASSIR VMS HTTP/Web SDK**, построенный по актуальной официальной спецификации `TRASSIR SDK`.

## Возможности

- **Двухсессионная авторизация (`sdk` + `user`)**: автоматически использует `SDK Password` для `/objects/`, `/classes/`, `/events`, `/lpr_events`, `/pos_events`, `/fr_events`, `/deep_detector`, `/screenshot`, `/ptz`, `/settings/users/user_add/...` и учётную запись пользователя (`username`/`password`) для `/channels`, `/get_video`, `/archive_status`, `/archive_command`, `/archive_events`.
- **Управление сессиями и защита от блокировок**: кэширование `sid`, проактивное обновление до истечения 15-минутного TTL, авто-перелогин при `invalid sid`/401, соблюдение 5-секундного rate-limit на `/login`.
- **Мультисерверность**: профили серверов через `servers.json` / `TRASSIR_SERVERS_JSON` или одиночный сервер через `.env` / переменные окружения.
- **Визуальный контроль**: `trassir_get_screenshot` возвращает JPEG-кадр напрямую как MCP `ImageContent` (LLM видит картинку) + метаданные + опциональное сохранение на диск.
- **Полная работа с архивом**: календарь, шкала времени, управление воспроизведением, декодирование битовых карт `TimelineEvent` и `ActivityLevelEvent`, локальный экспорт на сервер (`export_archive` / `archive_export_ex`) и удалённый JIT-экспорт в `.mp4` (`trassir_jit_export_clip`).
- **События и аналитика**: общие события сервера (`/events`), AutoTRASSIR LPR (`/lpr_events` с расшифровкой битовой маски флагов), ActivePOS (`/pos_events`), распознавание лиц (`/fr_events`), нейронный детектор (`/deep_detector`). Режимы `recent` (последние 100 событий без ожидания) и `poll` (инкрементальный опрос с безопасным таймаутом).
- **Безопасность**: мутации настроек (`trassir_set_setting`), вызов методов объектов (`trassir_call_object_method`) и управление пользователями (`trassir_manage_users`) защищены параметром `confirm=True`.

## Инструменты (32 tools)

- **Сервер и здоровье**: `trassir_list_servers`, `trassir_login`, `trassir_server_health`
- **Каналы и объекты**: `trassir_list_channels`, `trassir_get_objects`, `trassir_get_object`, `trassir_get_class`, `trassir_call_object_method`
- **Настройки и пользователи**: `trassir_get_settings`, `trassir_set_setting`, `trassir_manage_users`
- **Скриншоты и потоки**: `trassir_get_screenshot`, `trassir_open_video_stream`, `trassir_ping_stream`
- **Архив и экспорт**: `trassir_archive_status`, `trassir_archive_command`, `trassir_archive_events`, `trassir_local_archive_export`, `trassir_local_export_tasks`, `trassir_local_export_cancel`, `trassir_jit_export_create`, `trassir_jit_export_status`, `trassir_jit_export_download`, `trassir_jit_export_cancel`, `trassir_jit_export_clip`
- **События и аналитика**: `trassir_get_events`, `trassir_get_lpr_events`, `trassir_get_pos_events`, `trassir_get_fr_events`, `trassir_get_deep_detector`
- **PTZ и Raw SDK**: `trassir_ptz_control`, `trassir_raw_request`

Также доступны MCP Resources (`trassir://servers`, `trassir://{server}/channels`, `trassir://{server}/health`, `trassir://{server}/objects`) и Prompts (`investigate_incident`, `server_health_audit`).

## Настройка сервера TRASSIR

В настройках сервера TRASSIR (**Веб-сервер -> SDK**):
1. Включите **TRASSIR SDK** и нужные флаги: *Дерево объектов, Вызов методов, События, События POS, События AutoTRASSIR, Deep Events, Чтение настроек, Скриншоты, Управление PTZ, FLV/JPEG/MJPEG*.
2. Задайте **Пароль к SDK** (использует права служебного пользователя `Script`).
3. Для работы с `/channels`, `/get_video` и архивом включите у пользователя (например `Admin` или отдельного оператора) право **Разрешить подключение с мобильного/из браузера**.

## Быстрый старт

1. Скопируйте `.env.example` в `.env` (или `servers.example.json` в `servers.json`) и заполните параметры подключения и пароли.
2. Установите зависимости в `.venv`:

```powershell
uv venv --python 3.13 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
```

3. Запуск вручную (`stdio` или `streamable-http`):

```powershell
.venv\Scripts\trassir-mcp.exe
# или:
.venv\Scripts\python.exe -m trassir_mcp --transport streamable-http --port 8000
```

4. Подключение в Antigravity (`~/.gemini/config/mcp_config.json`):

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
        "TRASSIR_PASSWORD": "<USER_PASSWORD>",
        "TRASSIR_SDK_PASSWORD": "<SDK_PASSWORD>"
      }
    }
  }
}
```

## Тесты

```powershell
.venv\Scripts\pytest.exe -v
```
