"""FastAPI server for CampusMeet (Lab 7 core, completed in Lab 8).

Lab 8 additions: real accounts (PBKDF2 passwords), JWT access tokens bound to refresh sessions,
logout / session list, rich catalogue with filters, event CRUD with optimistic locking,
schedule & personal schedule, organizer statistics, offline check-in sync and a built-in assistant.
Demo tokens ``demo-*`` from Lab 4 are still accepted for MCP/tests unless
``CAMPUSMEET_ALLOW_DEMO_TOKENS=0``.
"""
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import assistant
from .schemas import (
    Attendee,
    AuthResponse,
    ChatRequest,
    ChatResponse,
    CheckInBatch,
    CheckInRequest,
    CheckInResponse,
    EventDetails,
    EventDetailsList,
    EventInput,
    EventStats,
    HealthResponse,
    LoginRequest,
    MyScheduleItem,
    MyScheduleReplace,
    PasswordChange,
    ProfileResponse,
    ProfileUpdate,
    RefreshRequest,
    RegisterRequest,
    RegistrationRequest,
    ScheduleItem,
    ScheduleReplace,
    SessionResponse,
    TicketDetailsList,
    TicketResponse,
    TokenRequest,
    TokenResponse,
    VenueResponse,
)
from .store import ROOT, USERS, Store
from .validation import Problem

VERSION = "1.1.0-lab8"
API = "/api/v1"
DB_PATH = Path(os.getenv("CAMPUSMEET_DB", ROOT / "database/campusmeet.db"))
store = Store(DB_PATH)
store.initialize()
store.seed_demo_events()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    store.initialize()
    yield


app = FastAPI(
    title="CampusMeet API",
    version=VERSION,
    description=(
        "REST API платформы CampusMeet (ФПМИ БГУ). Аутентификация: `POST /api/v1/auth/login` → "
        "`Authorization: Bearer <access_token>` (JWT HS256, 15 минут) + ротация `refresh_token`. "
        "Ошибки возвращаются в формате `{status, code, message, detail}`."
    ),
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url=API + "/openapi.json",
)

_origins = [origin.strip() for origin in os.getenv("CAMPUSMEET_CORS_ORIGINS", "*").split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=False,  # bearer tokens only, no cookies
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "If-Match"],
    expose_headers=["ETag", "Location"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if request.url.path.startswith(API) and request.method != "GET":
        response.headers.setdefault("Cache-Control", "no-store")
    return response


def problem(status_code: int, code: str, message: str, extra: Optional[Dict[str, Any]] = None):
    body = {"status": status_code, "code": code, "message": message, "detail": message}
    if extra:
        body["errors"] = extra
    return JSONResponse(status_code=status_code, content=body)


@app.exception_handler(Problem)
async def problem_exception_handler(_request: Request, exc: Problem):
    return problem(exc.status, exc.code, exc.detail)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, exc: RequestValidationError):
    errors = {}
    for error in exc.errors():
        field = ".".join(str(part) for part in error["loc"] if part not in ("body", "query", "path", "header"))
        errors[field or "body"] = error["msg"].removeprefix("Value error, ")
    first = next(iter(errors.values()), "Некорректные данные")
    return problem(422, "VALIDATION_ERROR", first, errors)


# ------------------------------------------------------------------ dependencies
def get_actor(authorization: Optional[str] = Header(None)) -> Optional[Dict[str, Any]]:
    """Optional authentication: anonymous on missing/invalid token."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    try:
        return store.actor(authorization.removeprefix("Bearer ").strip())
    except Problem:
        return None


def require_actor(authorization: Optional[str] = Header(None)) -> Dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise Problem(401, "MISSING_TOKEN", "Требуется Bearer-токен авторизации")
    return store.actor(authorization.removeprefix("Bearer ").strip())


def require_session(actor: Dict[str, Any] = Depends(require_actor)) -> Dict[str, Any]:
    if not actor.get("session_id"):
        raise Problem(400, "SESSION_REQUIRED", "Операция доступна только для входа по паролю (JWT)")
    return actor


def paged(items, page, limit):
    start = (page - 1) * limit
    return {"items": items[start:start + limit], "total": len(items), "page": page, "limit": limit}


# ================================================================== 1. SYSTEM & AUTH
@app.get(API + "/health", response_model=HealthResponse, tags=["System"])
def health_check():
    """Проверка доступности API и подключения к базе данных."""
    with store.transaction() as conn:
        conn.execute("SELECT 1").fetchone()
    return {"status": "ok", "version": VERSION, "database": "connected",
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}


@app.post(API + "/auth/register", response_model=AuthResponse, status_code=201, tags=["Auth"])
def register_account(payload: RegisterRequest, user_agent: str = Header("", alias="User-Agent")):
    """Регистрация участника (роль attendee) и открытие сессии."""
    return store.register_user(payload.email, payload.password, payload.full_name, user_agent)


@app.post(API + "/auth/login", response_model=AuthResponse, tags=["Auth"])
def login(payload: LoginRequest, user_agent: str = Header("", alias="User-Agent")):
    """Вход по email и паролю. Возвращает JWT access token и refresh token."""
    return store.login(payload.email, payload.password, user_agent)


@app.post(API + "/auth/refresh", response_model=AuthResponse, tags=["Auth"])
def refresh(payload: RefreshRequest):
    """Ротация refresh-токена: старый становится недействительным."""
    return store.refresh_session(payload.refresh_token)


@app.post(API + "/auth/logout", status_code=204, tags=["Auth"])
def logout(actor: Dict[str, Any] = Depends(require_session)):
    """Завершение текущей сессии; связанные access-токены перестают приниматься."""
    store.revoke_session(actor, actor["session_id"])
    return Response(status_code=204)


@app.post(API + "/auth/token", response_model=TokenResponse, tags=["Auth"], deprecated=True)
def login_for_token(payload: TokenRequest):
    """Демо-вход ЛР4/ЛР7 по имени персоны или роли (возвращает `demo-*`)."""
    target_alias = payload.username or payload.role or "artem"
    found = next((user for user in USERS if target_alias in (user[3], user[2], user[0])
                  or (payload.username and payload.username.lower().startswith(user[3]))), USERS[0])
    uid, name, role, alias = found
    return {"access_token": f"demo-{alias}", "token_type": "Bearer", "user_id": uid, "role": role, "full_name": name}


@app.get(API + "/me", response_model=ProfileResponse, tags=["Profile"])
def get_profile(actor: Dict[str, Any] = Depends(require_actor)):
    return store.profile(actor)


@app.patch(API + "/me", response_model=ProfileResponse, tags=["Profile"])
def update_profile(payload: ProfileUpdate, actor: Dict[str, Any] = Depends(require_actor)):
    return store.update_profile(actor, payload.full_name)


@app.post(API + "/me/password", status_code=204, tags=["Profile"])
def change_password(payload: PasswordChange, actor: Dict[str, Any] = Depends(require_session)):
    """Смена пароля; все остальные сессии пользователя завершаются."""
    store.change_password(actor, payload.current_password, payload.new_password)
    return Response(status_code=204)


@app.get(API + "/me/sessions", response_model=List[SessionResponse], tags=["Profile"])
def list_sessions(actor: Dict[str, Any] = Depends(require_session)):
    return store.sessions(actor)


@app.delete(API + "/me/sessions/{session_id}", status_code=204, tags=["Profile"])
def revoke_session(session_id: str, actor: Dict[str, Any] = Depends(require_session)):
    store.revoke_session(actor, session_id)
    return Response(status_code=204)


# ================================================================== 2. EVENTS
@app.get(API + "/events", response_model=EventDetailsList, tags=["Events"])
def list_events(
    q: str = Query("", max_length=100, description="Поиск по названию, описанию и тегам"),
    status: str = Query("", description="registration_open | registration_closed | completed ..."),
    event_type: str = Query("", description="meetup | hackathon | workshop | lecture | networking"),
    tag: str = Query("", max_length=30),
    only_available: bool = Query(False, description="Только с открытой регистрацией"),
    upcoming: bool = Query(False, description="Скрыть прошедшие"),
    sort: str = Query("date", pattern="^(date|date_desc|popular)$"),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
):
    """Каталог опубликованных мероприятий с поиском, фильтрами, сортировкой и пагинацией."""
    items = store.catalogue(q=q, status=status, event_type=event_type, tag=tag, only_available=only_available,
                            sort=sort, include_past=not upcoming)
    return paged(items, page, limit)


@app.get(API + "/events/{event_id}", response_model=EventDetails, tags=["Events"])
def get_event(event_id: str, response: Response, actor: Optional[Dict[str, Any]] = Depends(get_actor)):
    event = store.event_details(event_id, actor)
    response.headers["ETag"] = f'"{event["version"]}"'
    return event


@app.post(API + "/events", response_model=EventDetails, status_code=201, tags=["Events"])
def create_event(data: EventInput, response: Response, actor: Dict[str, Any] = Depends(require_actor)):
    """Создание мероприятия организатором (по умолчанию — черновик)."""
    event = store.save_event_full(actor, data.model_dump())
    response.headers["Location"] = f"{API}/events/{event['id']}"
    response.headers["ETag"] = f'"{event["version"]}"'
    return event


@app.put(API + "/events/{event_id}", response_model=EventDetails, tags=["Events"])
def replace_event(event_id: str, data: EventInput, response: Response,
                  if_match: Optional[str] = Header(None, alias="If-Match"),
                  actor: Dict[str, Any] = Depends(require_actor)):
    """Полное обновление с оптимистической блокировкой (`If-Match: "<version>"`)."""
    if not if_match:
        raise Problem(428, "PRECONDITION_REQUIRED", "Передайте заголовок If-Match с версией мероприятия")
    event = store.save_event_full(actor, data.model_dump(), event_id, if_match)
    response.headers["ETag"] = f'"{event["version"]}"'
    return event


@app.delete(API + "/events/{event_id}", status_code=204, tags=["Events"])
def delete_draft(event_id: str, actor: Dict[str, Any] = Depends(require_actor)):
    """Удаление черновика (опубликованные мероприятия удалить нельзя)."""
    store.delete_event(actor, event_id)
    return Response(status_code=204)


@app.get(API + "/me/events", response_model=List[EventDetails], tags=["Organizer"])
def organizer_events(actor: Dict[str, Any] = Depends(require_actor)):
    """Мероприятия организатора, включая черновики."""
    return store.organizer_events(actor)


@app.get(API + "/me/staff-events", response_model=List[EventDetails], tags=["CheckIn"])
def staff_events(actor: Dict[str, Any] = Depends(require_actor)):
    """Мероприятия, на которые волонтёр назначен для контроля входа."""
    return store.staff_events(actor)


@app.get(API + "/events/{event_id}/stats", response_model=EventStats, tags=["Organizer"])
def event_stats(event_id: str, actor: Dict[str, Any] = Depends(require_actor)):
    return store.event_stats(actor, event_id)


@app.get(API + "/events/{event_id}/attendees", response_model=List[Attendee], tags=["Organizer"])
def event_attendees(event_id: str, actor: Dict[str, Any] = Depends(require_actor)):
    return store.attendees(actor, event_id)


# ================================================================== 3. SCHEDULE
@app.get(API + "/events/{event_id}/schedule", response_model=List[ScheduleItem], tags=["Schedule"])
def get_schedule(event_id: str, actor: Optional[Dict[str, Any]] = Depends(get_actor)):
    return store.schedule(event_id, actor)


@app.put(API + "/events/{event_id}/schedule", response_model=List[ScheduleItem], tags=["Schedule"])
def replace_schedule(event_id: str, data: ScheduleReplace, actor: Dict[str, Any] = Depends(require_actor)):
    return store.replace_schedule(actor, event_id, [item.model_dump() for item in data.items])


@app.get(API + "/me/schedule", response_model=List[MyScheduleItem], tags=["Schedule"])
def get_my_schedule(actor: Dict[str, Any] = Depends(require_actor)):
    """Личная программа («Моя программа») с флагами пересечений."""
    return store.my_schedule(actor)


@app.put(API + "/me/schedule", response_model=List[MyScheduleItem], tags=["Schedule"])
def replace_my_schedule(data: MyScheduleReplace, actor: Dict[str, Any] = Depends(require_actor)):
    return store.replace_my_schedule(actor, data.schedule_item_ids)


@app.put(API + "/me/schedule/{item_id}", response_model=List[MyScheduleItem], tags=["Schedule"])
def add_to_my_schedule(item_id: str, actor: Dict[str, Any] = Depends(require_actor)):
    return store.set_favourite(actor, item_id, True)


@app.delete(API + "/me/schedule/{item_id}", response_model=List[MyScheduleItem], tags=["Schedule"])
def remove_from_my_schedule(item_id: str, actor: Dict[str, Any] = Depends(require_actor)):
    return store.set_favourite(actor, item_id, False)


# ================================================================== 4. REGISTRATION & TICKETS
@app.post(API + "/events/{event_id}/registrations", response_model=TicketResponse, status_code=201, tags=["Registration"])
def register_attendee(
    event_id: str,
    data: Optional[RegistrationRequest] = None,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key", max_length=80),
    actor: Dict[str, Any] = Depends(require_actor),
):
    """Регистрация; при исчерпании квоты — лист ожидания. Идемпотентность через `Idempotency-Key`."""
    join_waitlist = data.join_waitlist if data else True
    key = idempotency_key or f"auto-{actor['id']}-{event_id}"
    return store.register(actor, event_id, join_waitlist, key)


@app.get(API + "/me/tickets", response_model=TicketDetailsList, tags=["Tickets"])
def get_my_tickets(status: str = Query("", pattern="^(|registered|waitlisted|checked_in|cancelled|no_show)$"),
                   actor: Dict[str, Any] = Depends(require_actor)):
    items = store.tickets_detailed(actor, status)
    return {"items": items, "total": len(items)}


@app.get(API + "/tickets/{ticket_id}", response_model=TicketResponse, tags=["Tickets"])
def get_ticket(ticket_id: str, actor: Dict[str, Any] = Depends(require_actor)):
    return store.ticket(actor, ticket_id)


@app.delete(API + "/tickets/{ticket_id}", status_code=204, tags=["Tickets"])
def cancel_ticket(ticket_id: str, actor: Dict[str, Any] = Depends(require_actor)):
    """Отмена; освободившееся место получает первый из листа ожидания."""
    store.cancel(actor, ticket_id)
    return Response(status_code=204)


# ================================================================== 5. CHECK-IN
@app.post(API + "/events/{event_id}/check-ins", response_model=CheckInResponse, status_code=201, tags=["CheckIn"])
def check_in_ticket(event_id: str, data: CheckInRequest, actor: Dict[str, Any] = Depends(require_actor)):
    return store.check_in(actor, event_id, data.scanned_payload or data.payload, data.client_scan_id)


@app.get(API + "/events/{event_id}/check-ins", response_model=List[CheckInResponse], tags=["CheckIn"])
def list_event_check_ins(event_id: str, actor: Dict[str, Any] = Depends(require_actor)):
    return store.check_ins(actor, event_id)


@app.post(API + "/events/{event_id}/check-in-batches", tags=["CheckIn"])
def sync_check_ins(event_id: str, data: CheckInBatch, actor: Dict[str, Any] = Depends(require_actor)):
    """Синхронизация офлайн-сканов волонтёра после восстановления сети."""
    return store.check_in_batch(actor, event_id, [scan.model_dump() for scan in data.scans])


@app.get(API + "/events/{event_id}/offline-manifest", tags=["CheckIn"])
def offline_manifest(event_id: str, actor: Dict[str, Any] = Depends(require_actor)):
    """Список действительных QR-payload для офлайн-проверки на входе (только staff)."""
    return store.offline_manifest(actor, event_id)


# ================================================================== 6. VENUES
@app.get(API + "/venues", response_model=List[VenueResponse], tags=["Venues"])
def list_venues():
    return store.venues()


@app.get(API + "/venues/{venue_id}", response_model=VenueResponse, tags=["Venues"])
def get_venue(venue_id: str):
    return store.venue(venue_id)


# ================================================================== 7. ASSISTANT
@app.post(API + "/assistant/chat", response_model=ChatResponse, tags=["Assistant"])
def assistant_chat(data: ChatRequest, actor: Optional[Dict[str, Any]] = Depends(get_actor)):
    """Встроенный чат-бот поверх того же слоя данных, что и MCP-сервер (только чтение)."""
    return assistant.answer(store, data.message, actor)


# ================================================================== 8. STATIC LEGACY CLIENTS (Lab 7)
WEB_DIR = ROOT / "web"
MOBILE_DIR = ROOT / "mobile"
if WEB_DIR.exists():
    app.mount("/web", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
if MOBILE_DIR.exists():
    app.mount("/mobile", StaticFiles(directory=str(MOBILE_DIR), html=True), name="mobile")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/docs")
