"""Lab 8 domain services mixed into :class:`campusmeet.store.Store`.

Contains the schema migration for Lab 8, demo catalogue seed, account/session management,
event schedule, personal schedule ("избранное" — аналог корзины), organizer statistics and
offline check-in batch sync. Every method opens its own transaction; SQL uses bound parameters only.
"""
import re
import uuid
from datetime import timedelta

import jwt

from . import auth
from .validation import Problem

LAB8_TABLES = ("user_sessions",)
EVENT_EXTRA_COLUMNS = {
    "description": "TEXT NOT NULL DEFAULT ''",
    "tags": "TEXT NOT NULL DEFAULT ''",
    "cover": "TEXT NOT NULL DEFAULT ''",
}
EVENT_FIELDS = ("title", "slug", "event_type", "status", "venue_id", "start_time", "end_time",
                "capacity_limit", "waitlist_enabled", "description", "tags", "cover")
DEMO_PASSWORD = "campusmeet2026"
_demo_hash_cache = {}

VENUES = [
    ("ven-bsu-04", "Актовый зал ГУК БГУ", "Минск, пр-т Независимости, 4", 53.893700, 27.547400, 400),
    ("ven-bsu-05", "IT-коворкинг «Цех»", "Минск, ул. Октябрьская, 16", 53.889500, 27.571600, 80),
]

CATALOGUE = [
    # id, slug, title, type, status, venue, start, end, capacity, description, tags, cover
    ("ev-campusmeet-2026", None, None, None, None, None, None, None, None,
     "Открытый митап сообщества ФПМИ: генеративный ИИ во фронтенде, MCP-агенты и опыт команд, "
     "которые уже выкатили ИИ-функции в продакшн. Два места — специально, чтобы показать лист ожидания.",
     "ai,web,mcp", "ai"),
    ("ev-hackathon-2026", None, None, None, None, None, None, None, None,
     "36 часов командной работы над задачами от партнёров факультета: компьютерное зрение, "
     "умный кампус и сервисы для студентов. Команды 3–5 человек, менторы и финальный питч.",
     "ai,hackathon,teams", "hackathon"),
    ("ev-ux-workshop-2026", None, None, None, None, None, None, None, None,
     "Практикум по дизайн-системам: токены, компоненты, доступность WCAG 2.2 и передача макетов "
     "из Figma в код. Нужен ноутбук с браузером.",
     "design,ux,a11y", "design"),
    ("ev-career-day-2027", "fpmi-career-day-2027", "День карьеры ФПМИ 2027", "networking", "registration_open",
     "ven-bsu-04", "2027-02-18T10:00:00Z", "2027-02-18T16:00:00Z", 300,
     "Стенды IT-компаний, экспресс-собеседования, разбор резюме и панельная дискуссия выпускников. "
     "Билет нужен для прохода в главный корпус.",
     "career,networking", "career"),
    ("ev-mobile-lecture-2027", "react-native-expo-2027", "Мобильная разработка на Expo: от идеи до стора", "lecture",
     "registration_open", "ven-bsu-02", "2027-01-22T15:00:00Z", "2027-01-22T17:00:00Z", 45,
     "Открытая лекция: Expo Router, офлайн-режим, push-уведомления и публикация через EAS. "
     "Разбираем мобильный клиент CampusMeet.",
     "mobile,react-native,expo", "mobile"),
    ("ev-data-meetup-2027", "data-science-meetup-2027", "Data Science Meetup: LLM на табличных данных", "meetup",
     "registration_open", "ven-bsu-05", "2027-03-04T16:00:00Z", "2027-03-04T19:00:00Z", 60,
     "Три доклада о применении LLM для аналитики: text-to-SQL, оценка качества и приватность данных. "
     "После докладов — нетворкинг.",
     "ai,data,llm", "data"),
    ("ev-security-ctf-2026", "bsu-ctf-winter-2026", "Зимний CTF ФПМИ", "hackathon", "registration_closed",
     "ven-bsu-03", "2026-12-19T09:00:00Z", "2026-12-19T21:00:00Z", 40,
     "Командные соревнования по информационной безопасности в формате Jeopardy. Регистрация команд закрыта, "
     "следите за анонсами весеннего этапа.",
     "security,ctf", "security"),
    ("ev-alumni-2026", "fpmi-alumni-evening-2026", "Вечер выпускников ФПМИ", "networking", "completed",
     "ven-bsu-04", "2026-10-15T17:00:00Z", "2026-10-15T20:00:00Z", 200,
     "Встреча выпускников разных лет: истории карьеры, менторство и неформальное общение.",
     "networking,alumni", "networking"),
    ("ev-draft-ml-school-2027", "ml-school-2027-draft", "Весенняя школа машинного обучения (черновик)", "workshop",
     "draft", "ven-bsu-01", "2027-04-06T09:00:00Z", "2027-04-10T17:00:00Z", 80,
     "Черновик: программа уточняется.", "ai,ml", "ai"),
]

SCHEDULE = {
    "ev-campusmeet-2026": [
        ("sch-cm-01", "Открытие и правила митапа", "Ауд. 512", "2026-11-05T14:00:00Z", "2026-11-05T14:20:00Z", "usr-maxim-003"),
        ("sch-cm-02", "MCP-агенты поверх собственного API", "Ауд. 512", "2026-11-05T14:30:00Z", "2026-11-05T15:30:00Z", "usr-viktor-005"),
        ("sch-cm-03", "Генеративный UI: где он полезен", "Ауд. 512", "2026-11-05T15:45:00Z", "2026-11-05T16:45:00Z", None),
        ("sch-cm-04", "Нетворкинг", "Холл 5 этажа", "2026-11-05T17:00:00Z", "2026-11-05T18:00:00Z", None),
    ],
    "ev-hackathon-2026": [
        ("sch-hk-01", "Регистрация и формирование команд", "Коворкинг", "2026-12-05T09:00:00Z", "2026-12-05T10:00:00Z", None),
        ("sch-hk-02", "Презентация задач партнёров", "Коворкинг", "2026-12-05T10:00:00Z", "2026-12-05T11:00:00Z", "usr-maxim-003"),
        ("sch-hk-03", "Чекпоинт с менторами", "Переговорная 2", "2026-12-05T18:00:00Z", "2026-12-05T19:00:00Z", "usr-viktor-005"),
        ("sch-hk-04", "Финальные питчи", "Коворкинг", "2026-12-06T17:00:00Z", "2026-12-06T20:00:00Z", None),
    ],
    "ev-ux-workshop-2026": [
        ("sch-ux-01", "Дизайн-токены и темы", "Ауд. 609", "2026-12-12T11:00:00Z", "2026-12-12T12:00:00Z", "usr-viktor-005"),
        ("sch-ux-02", "Доступность: контраст, фокус, скринридеры", "Ауд. 609", "2026-12-12T12:15:00Z", "2026-12-12T13:30:00Z", None),
        ("sch-ux-03", "Практика: компонент карточки события", "Ауд. 609", "2026-12-12T13:45:00Z", "2026-12-12T15:00:00Z", None),
    ],
    "ev-career-day-2027": [
        ("sch-cd-01", "Открытие ярмарки", "Актовый зал", "2027-02-18T10:00:00Z", "2027-02-18T10:30:00Z", None),
        ("sch-cd-02", "Панель выпускников: первый год в IT", "Актовый зал", "2027-02-18T11:00:00Z", "2027-02-18T12:00:00Z", None),
        ("sch-cd-03", "Разбор резюме", "Ауд. 512", "2027-02-18T13:00:00Z", "2027-02-18T15:00:00Z", None),
    ],
    "ev-mobile-lecture-2027": [
        ("sch-mb-01", "Expo Router и навигация", "Ауд. 609", "2027-01-22T15:00:00Z", "2027-01-22T15:50:00Z", "usr-viktor-005"),
        ("sch-mb-02", "Офлайн-режим и синхронизация", "Ауд. 609", "2027-01-22T16:00:00Z", "2027-01-22T17:00:00Z", None),
    ],
    "ev-data-meetup-2027": [
        ("sch-dm-01", "Text-to-SQL без галлюцинаций", "Цех, зал A", "2027-03-04T16:00:00Z", "2027-03-04T16:45:00Z", None),
        ("sch-dm-02", "Оценка качества LLM-аналитики", "Цех, зал A", "2027-03-04T17:00:00Z", "2027-03-04T17:45:00Z", None),
        ("sch-dm-03", "Приватность данных и локальные модели", "Цех, зал A", "2027-03-04T18:00:00Z", "2027-03-04T18:45:00Z", None),
    ],
}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def _demo_password_hash():
    if "hash" not in _demo_hash_cache:
        _demo_hash_cache["hash"] = auth.hash_password(DEMO_PASSWORD)
    return _demo_hash_cache["hash"]


def _uid(prefix):
    return prefix + "-" + uuid.uuid4().hex[:24]


def like_pattern(text):
    """Substring pattern for ``LIKE ? ESCAPE '\\'``: user input is matched literally (BUG-01).

    Without escaping, ``%`` and ``_`` from the search box act as wildcards: "%" returned the whole
    catalogue and "100%" also matched "1000".
    """
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return "%" + escaped + "%"


def _utc(value):
    from datetime import datetime, timezone
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise Problem(422, "VALIDATION_ERROR", "Время должно содержать часовой пояс")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class Lab8Services:
    # ------------------------------------------------------------------ migration & seed
    def migrate(self):
        """Idempotent Lab 8 migration applied on every start (SQLite)."""
        with self.transaction(True) as conn:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(events)")}
            for name, ddl in EVENT_EXTRA_COLUMNS.items():
                if name not in columns:
                    # name/ddl come from the EVENT_EXTRA_COLUMNS constant above, not from user input.
                    conn.execute(f"ALTER TABLE events ADD COLUMN {name} {ddl}")  # nosemgrep
            conn.execute("""CREATE TABLE IF NOT EXISTS user_sessions (
                id varchar(36) PRIMARY KEY,
                user_id varchar(36) NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
                refresh_token_hash varchar(64) NOT NULL UNIQUE,
                user_agent varchar(200) NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                last_used_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                revoked_at TEXT
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions(user_id)")
            conn.execute("UPDATE users SET password_hash=? WHERE password_hash='!demo-disabled'", (_demo_password_hash(),))

    def seed_catalogue(self):
        """Rich demo catalogue for Lab 8 clients (idempotent)."""
        with self.transaction(True) as conn:
            for venue in VENUES:
                conn.execute("INSERT OR IGNORE INTO venues(id,name,address,latitude,longitude,total_capacity) VALUES(?,?,?,?,?,?)", venue)
            for row in CATALOGUE:
                event_id, slug, title, kind, status, venue, start, end, capacity, description, tags, cover = row
                if conn.execute("SELECT 1 FROM events WHERE id=?", (event_id,)).fetchone():
                    conn.execute("UPDATE events SET description=?, tags=?, cover=? WHERE id=? AND description=''",
                                 (description, tags, cover, event_id))
                    continue
                if slug is None:
                    continue
                conn.execute(
                    "INSERT INTO events(id,slug,title,event_type,status,venue_id,organizer_user_id,start_time,end_time,"
                    "capacity_limit,waitlist_enabled,version,description,tags,cover) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (event_id, slug, title, kind, status, venue, "usr-maxim-003", start, end, capacity, True, 1, description, tags, cover))
                conn.execute("INSERT OR IGNORE INTO event_staff VALUES(?,?,?)", (event_id, "usr-daria-002", "volunteer"))
            for event_id, items in SCHEDULE.items():
                if not conn.execute("SELECT 1 FROM events WHERE id=?", (event_id,)).fetchone():
                    continue
                for item_id, title, room, start, end, speaker in items:
                    conn.execute("INSERT OR IGNORE INTO schedule_items(id,event_id,speaker_user_id,title,room,start_time,end_time) VALUES(?,?,?,?,?,?,?)",
                                 (item_id, event_id, speaker, title, room, start, end))

    # ------------------------------------------------------------------ accounts
    @staticmethod
    def public_user(row):
        return {"id": row["id"], "email": row["email"], "full_name": row["full_name"], "role": row["role"], "created_at": row["created_at"]}

    def register_user(self, email, password, full_name, user_agent=""):
        email = email.strip().lower()
        if not EMAIL_RE.match(email):
            raise Problem(422, "VALIDATION_ERROR", "Некорректный email")
        password_hash = auth.hash_password(password)
        user_id = _uid("usr")
        with self.transaction(True) as conn:
            if conn.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                raise Problem(409, "EMAIL_TAKEN", "Пользователь с таким email уже зарегистрирован")
            conn.execute("INSERT INTO users(id,email,password_hash,full_name,role,created_at) VALUES(?,?,?,?,?,?)",
                         (user_id, email, password_hash, full_name.strip(), "attendee", auth.iso(auth.utcnow())))
        return self.open_session(user_id, user_agent)

    def login(self, email, password, user_agent=""):
        email = email.strip().lower()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        # Same error for unknown email and wrong password: no account enumeration.
        if row is None or not auth.verify_password(password, row["password_hash"]):
            raise Problem(401, "INVALID_CREDENTIALS", "Неверный email или пароль")
        if not row["is_active"]:
            raise Problem(403, "ACCOUNT_DISABLED", "Учетная запись отключена")
        return self.open_session(row["id"], user_agent)

    def open_session(self, user_id, user_agent=""):
        refresh = auth.new_refresh_token()
        now = auth.utcnow()
        session_id = _uid("ses")
        with self.transaction(True) as conn:
            user = dict(self.get(conn, "users", user_id))
            conn.execute("INSERT INTO user_sessions(id,user_id,refresh_token_hash,user_agent,created_at,last_used_at,expires_at) VALUES(?,?,?,?,?,?,?)",
                         (session_id, user_id, auth.hash_refresh_token(refresh), (user_agent or "")[:200],
                          auth.iso(now), auth.iso(now), auth.iso(now + auth.REFRESH_TTL)))
        return self._token_pair(user, session_id, refresh)

    def _token_pair(self, user, session_id, refresh):
        return {
            "access_token": auth.create_access_token(user["id"], user["role"], session_id),
            "refresh_token": refresh,
            "token_type": "Bearer",
            "expires_in": int(auth.ACCESS_TTL.total_seconds()),
            "session_id": session_id,
            "user": self.public_user(user),
        }

    def refresh_session(self, refresh_token):
        now = auth.utcnow()
        with self.transaction(True) as conn:
            session = conn.execute("SELECT * FROM user_sessions WHERE refresh_token_hash=?", (auth.hash_refresh_token(refresh_token),)).fetchone()
            if session is None or session["revoked_at"] or session["expires_at"] <= auth.iso(now):
                raise Problem(401, "INVALID_REFRESH_TOKEN", "Сессия истекла, войдите снова")
            user = dict(self.get(conn, "users", session["user_id"]))
            if not user["is_active"]:
                raise Problem(403, "ACCOUNT_DISABLED", "Учетная запись отключена")
            rotated = auth.new_refresh_token()
            conn.execute("UPDATE user_sessions SET refresh_token_hash=?, last_used_at=?, expires_at=? WHERE id=?",
                         (auth.hash_refresh_token(rotated), auth.iso(now), auth.iso(now + auth.REFRESH_TTL), session["id"]))
        return self._token_pair(user, session["id"], rotated)

    def revoke_session(self, actor, session_id):
        with self.transaction(True) as conn:
            conn.execute("UPDATE user_sessions SET revoked_at=? WHERE id=? AND user_id=? AND revoked_at IS NULL",
                         (auth.iso(auth.utcnow()), session_id, actor["id"]))

    def sessions(self, actor):
        with self.transaction() as conn:
            rows = conn.execute("SELECT id,user_agent,created_at,last_used_at,expires_at FROM user_sessions "
                                "WHERE user_id=? AND revoked_at IS NULL AND expires_at>? ORDER BY last_used_at DESC",
                                (actor["id"], auth.iso(auth.utcnow()))).fetchall()
        return [dict(row) | {"current": row["id"] == actor.get("session_id")} for row in rows]

    def actor_from_jwt(self, token):
        try:
            claims = auth.decode_access_token(token)
        except jwt.ExpiredSignatureError as exc:
            raise Problem(401, "TOKEN_EXPIRED", "Срок действия токена истек") from exc
        except jwt.PyJWTError as exc:
            raise Problem(401, "INVALID_TOKEN", "Недействительный токен") from exc
        with self.transaction() as conn:
            session = conn.execute("SELECT revoked_at, expires_at FROM user_sessions WHERE id=? AND user_id=?", (claims["sid"], claims["sub"])).fetchone()
            if session is None or session["revoked_at"]:
                raise Problem(401, "SESSION_REVOKED", "Сессия завершена")
        actor = self.user(claims["sub"])
        return {**actor, "session_id": claims["sid"]}

    def profile(self, actor):
        with self.transaction() as conn:
            row = self.get(conn, "users", actor["id"])
            stats = conn.execute("SELECT count(*) AS total, sum(status IN ('registered','checked_in')) AS active "
                                 "FROM tickets WHERE user_id=?", (actor["id"],)).fetchone()
            favourites = conn.execute("SELECT count(*) FROM personal_schedule WHERE user_id=?", (actor["id"],)).fetchone()[0]
        return {**self.public_user(row), "tickets_total": stats["total"] or 0, "tickets_active": stats["active"] or 0, "favourites": favourites}

    def update_profile(self, actor, full_name):
        with self.transaction(True) as conn:
            conn.execute("UPDATE users SET full_name=? WHERE id=?", (full_name.strip(), actor["id"]))
        return self.profile(actor)

    def change_password(self, actor, current, new):
        with self.transaction(True) as conn:
            row = self.get(conn, "users", actor["id"])
            if not auth.verify_password(current, row["password_hash"]):
                raise Problem(401, "INVALID_CREDENTIALS", "Текущий пароль неверен")
            conn.execute("UPDATE users SET password_hash=? WHERE id=?", (auth.hash_password(new), actor["id"]))
            # Revoke all other sessions after password change.
            conn.execute("UPDATE user_sessions SET revoked_at=? WHERE user_id=? AND id<>? AND revoked_at IS NULL",
                         (auth.iso(auth.utcnow()), actor["id"], actor.get("session_id", "")))

    # ------------------------------------------------------------------ catalogue (rich views)
    @staticmethod
    def rich_event(conn, event):
        counts = conn.execute(
            "SELECT sum(status IN ('registered','checked_in')) AS taken, sum(status='waitlisted') AS waiting, sum(status='checked_in') AS inside "
            "FROM tickets WHERE event_id=?", (event["id"],)).fetchone()
        venue = conn.execute("SELECT name,address FROM venues WHERE id=?", (event["venue_id"],)).fetchone()
        taken = counts["taken"] or 0
        return {
            **event,
            "waitlist_enabled": bool(event["waitlist_enabled"]),
            "free_spots": max(0, event["capacity_limit"] - taken),
            "registered_count": taken,
            "waitlist_count": counts["waiting"] or 0,
            "checked_in_count": counts["inside"] or 0,
            "tags": [tag for tag in (event.get("tags") or "").split(",") if tag],
            "description": event.get("description") or "",
            "cover": event.get("cover") or "",
            "venue_name": venue["name"] if venue else "",
            "venue_address": venue["address"] if venue else "",
        }

    def catalogue(self, q="", status="", event_type="", tag="", only_available=False, sort="date", include_past=True):
        sql = "SELECT * FROM events WHERE status != 'draft'"
        params = []
        if q:
            sql += " AND (title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\')"
            params += [like_pattern(q)] * 3
        if status:
            sql += " AND status=?"
            params.append(status)
        if event_type:
            sql += " AND event_type=?"
            params.append(event_type)
        if tag:
            sql += " AND (',' || tags || ',') LIKE ? ESCAPE '\\'"
            params.append(like_pattern("," + tag + ","))
        if not include_past:
            sql += " AND end_time > ?"
            params.append(auth.iso(auth.utcnow()))
        sql += " ORDER BY start_time DESC, id" if sort == "date_desc" else " ORDER BY start_time, id"
        with self.transaction() as conn:
            items = [self.rich_event(conn, dict(row)) for row in conn.execute(sql, params)]
        if only_available:
            items = [item for item in items if item["status"] == "registration_open" and (item["free_spots"] > 0 or item["waitlist_enabled"])]
        if sort == "popular":
            items.sort(key=lambda item: item["registered_count"], reverse=True)
        return items

    def event_details(self, event_id, actor=None):
        self.event(event_id, actor)  # visibility rules for drafts
        with self.transaction() as conn:
            result = self.rich_event(conn, dict(self.get(conn, "events", event_id)))
            if actor:
                ticket = conn.execute("SELECT id,status FROM tickets WHERE event_id=? AND user_id=?", (event_id, actor["id"])).fetchone()
                result["my_ticket"] = dict(ticket) if ticket and ticket["status"] != "cancelled" else None
                result["can_manage"] = actor["role"] == "admin" or actor["id"] == result["organizer_user_id"]
        return result

    def save_event_full(self, actor, data, event_id=None, expected=None):
        data = {**data, "tags": ",".join(sorted({t.strip().lower() for t in data.get("tags", []) if t.strip()}))}
        description, tags, cover = data.get("description", ""), data["tags"], data.get("cover", "")
        try:
            saved = self.save_event(actor, data, event_id, expected)
        except Exception as exc:  # sqlite trigger: capacity above venue limit
            if exc.__class__.__name__ == "IntegrityError":
                raise Problem(409, "CAPACITY_CONFLICT", "Вместимость превышает лимит площадки или меньше числа выданных билетов") from exc
            raise
        with self.transaction(True) as conn:
            conn.execute("UPDATE events SET description=?, tags=?, cover=? WHERE id=?", (description, tags, cover, saved["id"]))
        return self.event_details(saved["id"], actor)

    def organizer_events(self, actor):
        if actor["role"] not in ("organizer", "admin"):
            raise Problem(403, "FORBIDDEN", "Требуются права организатора")
        with self.transaction() as conn:
            if actor["role"] == "admin":
                rows = conn.execute("SELECT * FROM events ORDER BY start_time").fetchall()
            else:
                rows = conn.execute("SELECT * FROM events WHERE organizer_user_id=? ORDER BY start_time", (actor["id"],)).fetchall()
            return [self.rich_event(conn, dict(row)) for row in rows]

    def staff_events(self, actor):
        with self.transaction() as conn:
            rows = conn.execute("SELECT e.* FROM events e JOIN event_staff s ON s.event_id=e.id "
                                "WHERE s.user_id=? ORDER BY e.start_time", (actor["id"],)).fetchall()
            return [self.rich_event(conn, dict(row)) for row in rows]

    def event_stats(self, actor, event_id):
        with self.transaction() as conn:
            event = self.event_access(conn, actor, event_id, staff=True)
            rows = conn.execute("SELECT status, count(*) AS n FROM tickets WHERE event_id=? GROUP BY status", (event_id,)).fetchall()
            by_status = {row["status"]: row["n"] for row in rows}
            scans = conn.execute("SELECT verdict, count(*) AS n FROM check_in_logs WHERE event_id=? GROUP BY verdict", (event_id,)).fetchall()
            timeline = conn.execute("SELECT substr(scanned_at,1,13) AS hour, count(*) AS n FROM check_in_logs "
                                    "WHERE event_id=? AND verdict='GRANTED' GROUP BY hour ORDER BY hour", (event_id,)).fetchall()
        taken = by_status.get("registered", 0) + by_status.get("checked_in", 0)
        return {
            "event_id": event_id,
            "capacity_limit": event["capacity_limit"],
            "registered": by_status.get("registered", 0),
            "checked_in": by_status.get("checked_in", 0),
            "waitlisted": by_status.get("waitlisted", 0),
            "cancelled": by_status.get("cancelled", 0),
            "free_spots": max(0, event["capacity_limit"] - taken),
            "fill_rate": round(taken / event["capacity_limit"], 3),
            "scans": {row["verdict"]: row["n"] for row in scans},
            "checkins_by_hour": [{"hour": row["hour"] + ":00Z", "count": row["n"]} for row in timeline],
        }

    def attendees(self, actor, event_id):
        with self.transaction() as conn:
            self.event_access(conn, actor, event_id, staff=True)
            rows = conn.execute("SELECT t.id, t.ticket_code, t.status, t.created_at, u.full_name, u.email FROM tickets t JOIN users u ON u.id=t.user_id "
                                "WHERE t.event_id=? ORDER BY t.created_at, t.id", (event_id,)).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ tickets (rich)
    def tickets_detailed(self, actor, status=""):
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT t.*, e.title AS event_title, e.start_time AS event_start_time, e.end_time AS event_end_time, e.cover AS event_cover, "
                "v.name AS venue_name, (SELECT count(*) FROM waitlist_entries w2 JOIN tickets t2 ON t2.id=w2.ticket_id "
                "WHERE t2.event_id=t.event_id AND t2.status='waitlisted' AND w2.queued_at <= coalesce(w.queued_at,'')) AS waitlist_position "
                "FROM tickets t JOIN events e ON e.id=t.event_id JOIN venues v ON v.id=e.venue_id LEFT JOIN waitlist_entries w ON w.ticket_id=t.id "
                "WHERE t.user_id=? AND (?='' OR t.status=?) ORDER BY e.start_time, t.id", (actor["id"], status, status)).fetchall()
        result = []
        for row in rows:
            view = self.ticket_view(row)
            view.update({key: row[key] for key in ("event_title", "event_start_time", "event_end_time", "event_cover", "venue_name")})
            view["waitlist_position"] = row["waitlist_position"] if row["status"] == "waitlisted" else None
            result.append(view)
        return result

    # ------------------------------------------------------------------ schedule
    def schedule(self, event_id, actor=None):
        self.event(event_id, actor)
        with self.transaction() as conn:
            rows = conn.execute("SELECT s.id, s.event_id, s.title, s.room, s.start_time, s.end_time, s.speaker_user_id, u.full_name AS speaker_name "
                                "FROM schedule_items s LEFT JOIN users u ON u.id=s.speaker_user_id "
                                "WHERE s.event_id=? ORDER BY s.start_time, s.id", (event_id,)).fetchall()
            mine = set()
            if actor:
                mine = {row[0] for row in conn.execute("SELECT schedule_item_id FROM personal_schedule WHERE user_id=?", (actor["id"],))}
        return [dict(row) | {"in_my_schedule": row["id"] in mine} for row in rows]

    def replace_schedule(self, actor, event_id, items):
        with self.transaction(True) as conn:
            event = self.event_access(conn, actor, event_id)
            normalized = []
            for item in items:
                start, end = _utc(item["start_time"]), _utc(item["end_time"])
                if end <= start:
                    raise Problem(422, "INVALID_INTERVAL", f"«{item['title']}»: окончание должно быть позже начала")
                if start < event["start_time"] or end > event["end_time"]:
                    raise Problem(422, "OUTSIDE_EVENT", f"«{item['title']}» выходит за рамки мероприятия")
                normalized.append({**item, "start_time": start, "end_time": end, "id": item.get("id") or _uid("sch")})
            keep = [item["id"] for item in normalized]
            existing = [row[0] for row in conn.execute("SELECT id FROM schedule_items WHERE event_id=?", (event_id,))]
            for item_id in existing:
                if item_id not in keep:
                    conn.execute("DELETE FROM personal_schedule WHERE schedule_item_id=?", (item_id,))
                    conn.execute("DELETE FROM schedule_items WHERE id=?", (item_id,))
            for item in normalized:
                owner = conn.execute("SELECT event_id FROM schedule_items WHERE id=?", (item["id"],)).fetchone()
                if owner and owner[0] != event_id:
                    raise Problem(409, "FOREIGN_ITEM", "Пункт программы принадлежит другому мероприятию")
                conn.execute("INSERT INTO schedule_items(id,event_id,speaker_user_id,title,room,start_time,end_time) VALUES(?,?,?,?,?,?,?) "
                             "ON CONFLICT(id) DO UPDATE SET title=excluded.title, room=excluded.room, start_time=excluded.start_time, "
                             "end_time=excluded.end_time, speaker_user_id=excluded.speaker_user_id",
                             (item["id"], event_id, item.get("speaker_user_id"), item["title"], item["room"], item["start_time"], item["end_time"]))
        return self.schedule(event_id, actor)

    def my_schedule(self, actor):
        with self.transaction() as conn:
            rows = conn.execute("SELECT s.id, s.event_id, s.title, s.room, s.start_time, s.end_time, e.title AS event_title, u.full_name AS speaker_name "
                                "FROM personal_schedule p JOIN schedule_items s ON s.id=p.schedule_item_id JOIN events e ON e.id=s.event_id "
                                "LEFT JOIN users u ON u.id=s.speaker_user_id WHERE p.user_id=? ORDER BY s.start_time, s.id", (actor["id"],)).fetchall()
        items = [dict(row) for row in rows]
        for i, item in enumerate(items):
            item["conflicts_with"] = [other["id"] for j, other in enumerate(items)
                                      if j != i and other["start_time"] < item["end_time"] and item["start_time"] < other["end_time"]]
        return items

    def set_favourite(self, actor, item_id, add):
        with self.transaction(True) as conn:
            item = self.get(conn, "schedule_items", item_id)
            event = self.get(conn, "events", item["event_id"])
            if event["status"] == "draft":
                raise Problem(404, "NOT_FOUND", "Объект не найден")
            if add:
                conn.execute("INSERT OR IGNORE INTO personal_schedule(user_id,schedule_item_id) VALUES(?,?)", (actor["id"], item_id))
            else:
                conn.execute("DELETE FROM personal_schedule WHERE user_id=? AND schedule_item_id=?", (actor["id"], item_id))
        return self.my_schedule(actor)

    def replace_my_schedule(self, actor, item_ids):
        with self.transaction(True) as conn:
            for item_id in item_ids:
                self.get(conn, "schedule_items", item_id)
            conn.execute("DELETE FROM personal_schedule WHERE user_id=?", (actor["id"],))
            for item_id in dict.fromkeys(item_ids):
                conn.execute("INSERT INTO personal_schedule(user_id,schedule_item_id) VALUES(?,?)", (actor["id"], item_id))
        return self.my_schedule(actor)

    # ------------------------------------------------------------------ offline check-in sync
    def check_in_batch(self, actor, event_id, scans):
        results = []
        for scan in scans:
            try:
                record = self.check_in(actor, event_id, scan["scanned_payload"], scan["client_scan_id"])
                with self.transaction(True) as conn:
                    conn.execute("UPDATE check_in_logs SET verification_mode='offline_sync' WHERE id=?", (record["id"],))
                results.append({"client_scan_id": scan["client_scan_id"], "verdict": "GRANTED", "ticket_id": record["ticket_id"]})
            except Problem as exc:
                results.append({"client_scan_id": scan["client_scan_id"], "verdict": exc.code, "ticket_id": None})
        return {"received": len(scans), "granted": sum(r["verdict"] == "GRANTED" for r in results), "results": results}

    def offline_manifest(self, actor, event_id):
        """Signed payloads of valid tickets so a volunteer device can verify scans offline."""
        with self.transaction() as conn:
            self.event_access(conn, actor, event_id, staff=True)
            rows = conn.execute("SELECT * FROM tickets WHERE event_id=? AND status IN ('registered','checked_in')", (event_id,)).fetchall()
        return {"event_id": event_id, "generated_at": auth.iso(auth.utcnow()), "valid_until": auth.iso(auth.utcnow() + timedelta(hours=12)),
                "tickets": [{"ticket_id": row["id"], "ticket_code": row["ticket_code"], "status": row["status"],
                             "qr_payload": self.ticket_view(row)["qr_payload"]} for row in rows]}
