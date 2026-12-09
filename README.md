# CampusMeet-Server

[![Server CI](https://github.com/fpmi-hci-2026/CampusMeet-Server/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/fpmi-hci-2026/CampusMeet-Server/actions/workflows/ci.yml)

## Project Name

**CampusMeet / EventHub — серверное приложение, REST API и MCP-сервер.** ПЧМИ, БГУ ФПМИ, 2026–2027. Лабораторные работы №4 (контракт), №7 (FastAPI), №8 (завершение бекенда, интеграция клиентов, MCP с БД) и №9 (автоматизированное тестирование).

## Description

FastAPI-приложение с транзакционным хранилищем SQLite (физическая модель PostgreSQL 16 поставляется отдельно и проверяется в CI). Один слой данных (`campusmeet/store.py` + `campusmeet/services.py`) обслуживает REST API, встроенного ассистента и MCP-сервер, поэтому действия ИИ-агента сразу видны в веб- и мобильном клиенте.

Что реализовано к ЛР8:

| Область | Возможности |
|:--|:--|
| Аутентификация и сессии | регистрация, вход по email/паролю (PBKDF2-SHA256), JWT HS256 на 15 минут с `sid`, refresh-токен с ротацией (в БД хранится только SHA-256), logout отзывает сессию, список и завершение сеансов, смена пароля завершает остальные сессии |
| Мероприятия | каталог с поиском по названию/описанию/тегам, фильтры по типу, теме, доступности, сортировка, пагинация; CRUD с оптимистической блокировкой `If-Match`; черновики видны только организатору |
| Регистрация | квоты, лист ожидания с автопродвижением, `Idempotency-Key`, HMAC-подписанные QR-payload |
| Программа | программа мероприятия (организатор), «Моя программа» (аналог корзины) с флагами пересечений |
| Вход на мероприятие | онлайн-чекин, офлайн-манифест для волонтёра, пакетная синхронизация офлайн-сканов |
| Организатор | мои мероприятия, статистика заполненности и проходов по часам, список участников |
| ИИ | MCP-сервер (11 tools, 4 resources, 2 prompts) на общей БД; `POST /assistant/chat` — встроенный чат-бот только для чтения |
| Качество | 85 тестов (pytest/unittest), покрытие 88 %, Ruff, Flake8, Semgrep, pip-audit, SonarCloud*, k6 smoke |

Ошибки возвращаются как `{status, code, message, detail, errors?}`; ошибки валидации содержат `errors` по полям.

## Демо в облаке

- API на Render: https://campusmeet-api.onrender.com/api/v1/health, Swagger: https://campusmeet-api.onrender.com/docs
- Веб-клиент: https://campusmeet-web.vercel.app, мобильное (web-сборка): https://campusmeet-mobile.vercel.app
- Бесплатный тариф: сервис засыпает через 15 минут без запросов; SQLite на эфемерном диске пересоздаётся с демо-данными при каждом деплое.

## Installation

Python 3.12+ (проверено на 3.12 и 3.14), Docker Compose v2 для контейнеров. Репозиторий CampusMeet-Web должен лежать рядом, если нужен полный стек.

```bash
git clone git@github.com:fpmi-hci-2026/CampusMeet-Server.git
cd CampusMeet-Server
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export CAMPUSMEET_JWT_SECRET="$(python -c 'import secrets;print(secrets.token_hex(32))')"
uvicorn campusmeet.app:app --reload --port 8000
```

Swagger UI: http://127.0.0.1:8000/docs, OpenAPI: http://127.0.0.1:8000/api/v1/openapi.json (выгрузка в [api/openapi.lab8.json](api/openapi.lab8.json)).

Полный стек API + Web в Docker:

```bash
docker compose up --build -d      # API :8000, Web :3000
docker compose --profile database up -d postgres   # PostgreSQL 16 со схемой ЛР4
docker compose down
```

| Переменная | Назначение | По умолчанию |
|:--|:--|:--|
| `CAMPUSMEET_DB` | путь к SQLite | `database/campusmeet.db` |
| `CAMPUSMEET_JWT_SECRET` | секрет подписи JWT | dev-значение с предупреждением в логе |
| `CAMPUSMEET_CORS_ORIGINS` | разрешённые источники через запятую | `*` |
| `CAMPUSMEET_ALLOW_DEMO_TOKENS` | `0` — отключить демо-токены `demo-*` | `1` |
| `CAMPUSMEET_ACCESS_TTL_MIN`, `CAMPUSMEET_REFRESH_TTL_DAYS` | срок жизни токенов | 15 мин / 14 дней |

Схема создаётся при первом запуске, миграция ЛР8 применяется идемпотентно при каждом старте (SQLite) или файлом [database/migrations/008_lab8.postgresql.sql](database/migrations/008_lab8.postgresql.sql) (PostgreSQL).

## Usage

Демо-аккаунты (пароль `campusmeet2026`): `artem@example.invalid` — участник, `maxim@example.invalid` — организатор, `daria@example.invalid` — волонтёр. Учебные токены `demo-artem`, `demo-maxim` и т. д. по-прежнему принимаются для MCP и тестов ЛР4/ЛР7.

```bash
# вход → JWT
curl -s -X POST localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"artem@example.invalid","password":"campusmeet2026"}'
# каталог: ИИ, только с местами
curl -s 'localhost:8000/api/v1/events?tag=ai&only_available=true'
# запись (повтор с тем же ключом вернёт тот же билет)
curl -s -X POST localhost:8000/api/v1/events/ev-hackathon-2026/registrations \
  -H "Authorization: Bearer $TOKEN" -H 'Idempotency-Key: 3f1c…' -H 'Content-Type: application/json' -d '{"join_waitlist":true}'
```

Основные маршруты ЛР8 (полный список — Swagger):

| Метод и путь | Доступ | Назначение |
|:--|:--|:--|
| `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout` | — / JWT | аккаунт и сессии |
| `GET/PATCH /me`, `POST /me/password`, `GET/DELETE /me/sessions[/{id}]` | JWT | профиль и сеансы |
| `GET /events`, `GET /events/{id}` | публично | каталог и карточка (для вошедшего — `my_ticket`) |
| `POST /events`, `PUT /events/{id}` (+`If-Match`), `DELETE /events/{id}` | организатор | управление |
| `GET/PUT /events/{id}/schedule`, `GET/PUT /me/schedule`, `PUT/DELETE /me/schedule/{item}` | — / JWT | программа и «Моя программа» |
| `POST /events/{id}/registrations`, `GET /me/tickets`, `DELETE /tickets/{id}` | JWT | билеты и очередь |
| `POST /events/{id}/check-ins`, `GET /events/{id}/offline-manifest`, `POST /events/{id}/check-in-batches` | волонтёр | вход, офлайн-режим |
| `GET /me/events`, `GET /events/{id}/stats`, `GET /events/{id}/attendees` | организатор | кабинет |
| `POST /assistant/chat` | — / JWT | встроенный ассистент |

Проверки:

```bash
pytest --cov=campusmeet tests/                 # 85 тестов, из них tests/test_lab9.py — регрессия BUG-01, BUG-05, BUG-10
k6 run tests/load/catalogue-smoke.k6.js        # или: docker run --rm -i --network host grafana/k6:2.4.0 run - < tests/load/catalogue-smoke.k6.js
ruff check campusmeet scripts tests
python scripts/smoke_http.py --base-url http://127.0.0.1:8000/api/v1   # на свежей БД
python scripts/mcp_client.py --output evidence/mcp-session.json
bash scripts/inspector_check.sh                # официальный MCP Inspector (CLI)
```

MCP: см. [mcp/README.md](mcp/README.md). Контракт ЛР4, Bruno и Postman: [api/README.md](api/README.md).

## CI/CD и публикация

[.github/workflows/ci.yml](.github/workflows/ci.yml): `quality` (Ruff, Flake8, Semgrep, pip-audit, SonarCloud при наличии `SONAR_TOKEN`) и `test` (pytest с порогом покрытия 80 % и JUnit XML, актуальность контрактов, MCP-клиент, MCP Inspector, схема PostgreSQL + миграция ЛР8) → `build` (Docker-образ, HTTP smoke, нагрузочный smoke k6 с порогами p95 < 500 мс и ошибками < 1 %) → `deploy` на Render из `main`, если задан секрет `RENDER_DEPLOY_HOOK`. Action-ы закреплены по SHA коммитов. [render.yaml](render.yaml) — Blueprint для Render (секрет JWT генерируется платформой).

ЛР9: UI- и API-автотесты всей системы лежат в CampusMeet-Web (`e2e/`, `docs/testing/`). Сервер исправлен по найденным дефектам: BUG-01 (шаблоны `%` и `_` в поиске), BUG-05 (текст ошибки интервала), BUG-10 (500 при удалении черновика). Результаты k6 — `evidence/k6-smoke.txt`.

## Sub modules

- [CampusMeet](https://github.com/fpmi-hci-2026/CampusMeet) — отчёты, Wiki, портал документации.
- [CampusMeet-Web](https://github.com/fpmi-hci-2026/CampusMeet-Web) — веб-приложение (Next.js 16).
- [CampusMeet-Mobile](https://github.com/fpmi-hci-2026/CampusMeet-Mobile) — мобильное приложение (Expo SDK 58).

## Contributing

Команда: Минчук Станислав, Иванова Виктория, Шварцман Дидар. Ветки: `main` — production, `lab*` — работа над лабораторной с Pull Request в `main`. Перед PR: `pytest`, `ruff check`, Semgrep. Распределение работ — в отчёте ЛР8 (репозиторий CampusMeet).
