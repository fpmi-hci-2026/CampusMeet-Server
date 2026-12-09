"""Lab 8 tests: accounts & JWT sessions, validation, catalogue filters, event CRUD, schedule,
personal schedule, organizer statistics, offline check-in sync, assistant and MCP tools."""
import json
import uuid

import jwt
import pytest
from fastapi.testclient import TestClient

import campusmeet.app as app_module
from campusmeet import auth
from campusmeet.mcp_server import MCPServer
from campusmeet.store import Store

API = "/api/v1"
MAXIM = {"Authorization": "Bearer demo-maxim"}
DARIA = {"Authorization": "Bearer demo-daria"}
ARTEM = {"Authorization": "Bearer demo-artem"}


@pytest.fixture
def store(tmp_path):
    instance = Store(tmp_path / "lab8.db")
    instance.initialize()
    instance.seed_demo_events()
    original = app_module.store
    app_module.store = instance
    yield instance
    app_module.store = original


@pytest.fixture
def client(store):
    return TestClient(app_module.app)


def signup(client, email=None, password="secret123", name="Тест Тестов"):
    email = email or f"user-{uuid.uuid4().hex[:8]}@example.com"
    res = client.post(API + "/auth/register", json={"email": email, "password": password, "full_name": name})
    assert res.status_code == 201, res.text
    return email, res.json()


def bearer(token):
    return {"Authorization": "Bearer " + token}


# ------------------------------------------------------------------ passwords & JWT
def test_password_hash_roundtrip():
    encoded = auth.hash_password("correct horse 1", iterations=1000)
    assert encoded.startswith("pbkdf2_sha256$1000$")
    assert auth.verify_password("correct horse 1", encoded)
    assert not auth.verify_password("wrong", encoded)
    assert not auth.verify_password("x", "garbage")


def test_register_login_and_profile(client):
    email, data = signup(client)
    assert data["token_type"] == "Bearer" and data["expires_in"] == 900
    assert data["user"]["role"] == "attendee" and data["user"]["email"] == email
    claims = jwt.decode(data["access_token"], options={"verify_signature": False})
    assert claims["sid"] == data["session_id"] and claims["iss"] == "campusmeet-api"

    login = client.post(API + "/auth/login", json={"email": email.upper(), "password": "secret123"})
    assert login.status_code == 200
    me = client.get(API + "/me", headers=bearer(login.json()["access_token"]))
    assert me.status_code == 200 and me.json()["full_name"] == "Тест Тестов"


def test_register_validation_and_duplicates(client):
    bad = client.post(API + "/auth/register", json={"email": "not-an-email", "password": "short", "full_name": "A"})
    assert bad.status_code == 422
    body = bad.json()
    assert body["code"] == "VALIDATION_ERROR" and {"email", "password", "full_name"} <= set(body["errors"])
    weak = client.post(API + "/auth/register", json={"email": "a@b.by", "password": "onlyletters", "full_name": "Ann"})
    assert weak.status_code == 422 and "цифр" in weak.json()["message"]
    email, _ = signup(client)
    dup = client.post(API + "/auth/register", json={"email": email, "password": "secret123", "full_name": "Other"})
    assert dup.status_code == 409 and dup.json()["code"] == "EMAIL_TAKEN"


def test_login_rejects_wrong_password_without_enumeration(client):
    email, _ = signup(client)
    wrong = client.post(API + "/auth/login", json={"email": email, "password": "nope12345"})
    missing = client.post(API + "/auth/login", json={"email": "ghost@example.com", "password": "nope12345"})
    assert wrong.status_code == missing.status_code == 401
    assert wrong.json()["message"] == missing.json()["message"]


def test_demo_accounts_have_passwords(client):
    res = client.post(API + "/auth/login", json={"email": "maxim@example.invalid", "password": "campusmeet2026"})
    assert res.status_code == 200 and res.json()["user"]["role"] == "organizer"


def test_refresh_rotation_and_logout_revokes_tokens(client):
    _, data = signup(client)
    first_refresh = data["refresh_token"]
    rotated = client.post(API + "/auth/refresh", json={"refresh_token": first_refresh})
    assert rotated.status_code == 200
    assert client.post(API + "/auth/refresh", json={"refresh_token": first_refresh}).status_code == 401
    access = rotated.json()["access_token"]
    sessions = client.get(API + "/me/sessions", headers=bearer(access)).json()
    assert len(sessions) == 1 and sessions[0]["current"]
    assert client.post(API + "/auth/logout", headers=bearer(access)).status_code == 204
    after = client.get(API + "/me", headers=bearer(access))
    assert after.status_code == 401 and after.json()["code"] == "SESSION_REVOKED"


def test_tampered_and_expired_jwt_rejected(client, monkeypatch):
    _, data = signup(client)
    header, payload, signature = data["access_token"].split(".")
    tampered = ".".join([header, payload, signature[::-1]])
    assert client.get(API + "/me", headers=bearer(tampered)).json()["code"] == "INVALID_TOKEN"
    expired = jwt.encode({"iss": auth.JWT_ISSUER, "sub": data["user"]["id"], "sid": data["session_id"], "role": "attendee",
                          "iat": 1, "exp": 2}, auth.JWT_SECRET, algorithm="HS256")
    assert client.get(API + "/me", headers=bearer(expired)).json()["code"] == "TOKEN_EXPIRED"


def test_change_password_revokes_other_sessions(client):
    email, first = signup(client)
    second = client.post(API + "/auth/login", json={"email": email, "password": "secret123"}).json()
    res = client.post(API + "/me/password", headers=bearer(first["access_token"]),
                      json={"current_password": "secret123", "new_password": "newsecret456"})
    assert res.status_code == 204
    assert client.get(API + "/me", headers=bearer(second["access_token"])).status_code == 401
    assert client.get(API + "/me", headers=bearer(first["access_token"])).status_code == 200
    assert client.post(API + "/auth/login", json={"email": email, "password": "newsecret456"}).status_code == 200


def test_demo_tokens_can_be_disabled(client, monkeypatch):
    monkeypatch.setenv("CAMPUSMEET_ALLOW_DEMO_TOKENS", "0")
    assert client.get(API + "/me", headers=ARTEM).status_code == 401


# ------------------------------------------------------------------ catalogue
def test_catalogue_filters_and_rich_fields(client):
    everything = client.get(API + "/events").json()
    assert everything["total"] >= 8
    assert all(item["status"] != "draft" for item in everything["items"])
    first = everything["items"][0]
    assert {"description", "tags", "venue_name", "registered_count", "cover"} <= set(first)
    ai = client.get(API + "/events", params={"tag": "ai"}).json()["items"]
    assert ai and all("ai" in item["tags"] for item in ai)
    found = client.get(API + "/events", params={"q": "Expo"}).json()["items"]
    assert [item["id"] for item in found] == ["ev-mobile-lecture-2027"]
    available = client.get(API + "/events", params={"only_available": True}).json()["items"]
    assert all(item["status"] == "registration_open" for item in available)
    assert client.get(API + "/events", params={"sort": "bogus"}).status_code == 422


def test_event_details_with_my_ticket(client):
    client.post(API + "/events/ev-hackathon-2026/registrations", headers=ARTEM, json={"join_waitlist": True})
    detail = client.get(API + "/events/ev-hackathon-2026", headers=ARTEM)
    assert detail.status_code == 200 and detail.headers["etag"] == '"1"'
    assert detail.json()["my_ticket"]["status"] == "registered"
    assert client.get(API + "/events/ev-draft-ml-school-2027").status_code == 404


# ------------------------------------------------------------------ event CRUD
def event_payload(**overrides):
    payload = {"title": "Kotlin Night", "slug": "kotlin-night-" + uuid.uuid4().hex[:6], "event_type": "meetup",
               "status": "draft", "venue_id": "ven-bsu-01", "start_time": "2027-05-01T15:00:00Z",
               "end_time": "2027-05-01T18:00:00Z", "capacity_limit": 40, "description": "Вечер Kotlin",
               "tags": ["Kotlin", "mobile", "kotlin"], "cover": "mobile"}
    payload.update(overrides)
    return payload


def test_event_crud_with_optimistic_locking(client):
    created = client.post(API + "/events", headers=MAXIM, json=event_payload())
    assert created.status_code == 201 and created.headers["location"].endswith(created.json()["id"])
    event = created.json()
    assert event["tags"] == ["kotlin", "mobile"] and event["status"] == "draft"
    url = API + "/events/" + event["id"]
    update = event_payload(slug=event["slug"], title="Kotlin Night 2.0", status="registration_open")
    assert client.put(url, headers=MAXIM, json=update).status_code == 428
    ok = client.put(url, headers={**MAXIM, "If-Match": '"1"'}, json=update)
    assert ok.status_code == 200 and ok.json()["version"] == 2 and ok.headers["etag"] == '"2"'
    stale = client.put(url, headers={**MAXIM, "If-Match": '"1"'}, json=update)
    assert stale.status_code == 412
    assert client.delete(url, headers=MAXIM).status_code == 409  # not a draft any more
    mine = client.get(API + "/me/events", headers=MAXIM).json()
    assert any(item["id"] == event["id"] for item in mine) and any(item["status"] == "draft" for item in mine)


def test_event_validation_errors(client):
    bad = client.post(API + "/events", headers=MAXIM, json=event_payload(slug="Bad Slug", event_type="party"))
    assert bad.status_code == 422 and {"slug", "event_type"} <= set(bad.json()["errors"])
    interval = client.post(API + "/events", headers=MAXIM, json=event_payload(end_time="2027-05-01T14:00:00Z"))
    assert interval.status_code == 422 and interval.json()["code"] == "INVALID_INTERVAL"
    capacity = client.post(API + "/events", headers=MAXIM, json=event_payload(capacity_limit=1000))
    assert capacity.status_code == 409 and capacity.json()["code"] == "CAPACITY_CONFLICT"
    assert client.post(API + "/events", headers=ARTEM, json=event_payload()).status_code == 403


def test_delete_draft(client):
    event = client.post(API + "/events", headers=MAXIM, json=event_payload()).json()
    assert client.delete(API + "/events/" + event["id"], headers=MAXIM).status_code == 204
    assert client.get(API + "/events/" + event["id"], headers=MAXIM).status_code == 404


# ------------------------------------------------------------------ schedule & favourites
def test_schedule_and_personal_schedule_with_conflicts(client):
    schedule = client.get(API + "/events/ev-ux-workshop-2026/schedule", headers=ARTEM).json()
    assert len(schedule) == 3 and not any(item["in_my_schedule"] for item in schedule)
    mine = client.put(API + "/me/schedule/sch-ux-01", headers=ARTEM).json()
    assert [item["id"] for item in mine] == ["sch-ux-01"]
    client.put(API + "/me/schedule/sch-ux-01", headers=ARTEM)  # idempotent
    assert len(client.get(API + "/me/schedule", headers=ARTEM).json()) == 1
    assert client.get(API + "/events/ev-ux-workshop-2026/schedule", headers=ARTEM).json()[0]["in_my_schedule"]
    # Organizer adds an overlapping session; the attendee sees the conflict.
    items = [dict(id=i["id"], title=i["title"], room=i["room"], start_time=i["start_time"], end_time=i["end_time"]) for i in schedule]
    items.append({"title": "Параллельный трек", "room": "Ауд. 610", "start_time": "2026-12-12T11:30:00Z", "end_time": "2026-12-12T12:30:00Z"})
    replaced = client.put(API + "/events/ev-ux-workshop-2026/schedule", headers=MAXIM, json={"items": items})
    assert replaced.status_code == 200 and len(replaced.json()) == 4
    parallel = next(item for item in replaced.json() if item["title"] == "Параллельный трек")
    mine = client.put(API + "/me/schedule/" + parallel["id"], headers=ARTEM).json()
    assert all(item["conflicts_with"] for item in mine)
    assert client.delete(API + "/me/schedule/sch-ux-01", headers=ARTEM).status_code == 200
    assert len(client.get(API + "/me/schedule", headers=ARTEM).json()) == 1


def test_schedule_replace_rules(client):
    outside = [{"title": "Слишком рано", "room": "A", "start_time": "2026-12-12T08:00:00Z", "end_time": "2026-12-12T09:00:00Z"}]
    res = client.put(API + "/events/ev-ux-workshop-2026/schedule", headers=MAXIM, json={"items": outside})
    assert res.status_code == 422 and res.json()["code"] == "OUTSIDE_EVENT"
    assert client.put(API + "/events/ev-ux-workshop-2026/schedule", headers=ARTEM, json={"items": []}).status_code == 403
    assert client.put(API + "/me/schedule/sch-missing", headers=ARTEM).status_code == 404


# ------------------------------------------------------------------ tickets, stats, offline sync
def test_rich_tickets_and_waitlist_position(client):
    for token in ("demo-artem", "demo-vlad", "demo-kirill", "demo-viktor"):
        client.post(API + "/events/ev-campusmeet-2026/registrations", headers=bearer(token), json={"join_waitlist": True})
    viktor = client.get(API + "/me/tickets", headers=bearer("demo-viktor")).json()["items"][0]
    assert viktor["status"] == "waitlisted" and viktor["waitlist_position"] == 2
    assert viktor["event_title"] == "CampusMeet: AI & Web" and viktor["venue_name"]
    only = client.get(API + "/me/tickets", params={"status": "waitlisted"}, headers=bearer("demo-kirill")).json()
    assert only["total"] == 1


def test_stats_attendees_and_offline_batch(client):
    ticket = client.post(API + "/events/ev-hackathon-2026/registrations", headers=ARTEM, json={"join_waitlist": True}).json()
    manifest = client.get(API + "/events/ev-hackathon-2026/offline-manifest", headers=DARIA).json()
    assert any(item["qr_payload"] == ticket["qr_payload"] for item in manifest["tickets"])
    batch = {"device_id": "pixel-8", "scans": [
        {"client_scan_id": "off-1", "scanned_payload": ticket["qr_payload"]},
        {"client_scan_id": "off-2", "scanned_payload": ticket["qr_payload"]},
        {"client_scan_id": "off-3", "scanned_payload": "garbage"},
    ]}
    result = client.post(API + "/events/ev-hackathon-2026/check-in-batches", headers=DARIA, json=batch).json()
    assert result["granted"] == 1
    assert [r["verdict"] for r in result["results"]] == ["GRANTED", "DENIED_ALREADY_USED", "TICKET_NOT_FOUND"]
    logs = client.get(API + "/events/ev-hackathon-2026/check-ins", headers=DARIA).json()
    assert logs[0]["verification_mode"] == "offline_sync"
    stats = client.get(API + "/events/ev-hackathon-2026/stats", headers=MAXIM).json()
    assert stats["checked_in"] == 1 and stats["scans"]["GRANTED"] == 1 and stats["checkins_by_hour"]
    attendees = client.get(API + "/events/ev-hackathon-2026/attendees", headers=MAXIM).json()
    assert attendees[0]["full_name"] == "Артём Ковалёв"
    assert client.get(API + "/events/ev-hackathon-2026/stats", headers=ARTEM).status_code == 403
    assert client.get(API + "/me/staff-events", headers=DARIA).json()


# ------------------------------------------------------------------ assistant & headers
def test_assistant_intents(client):
    hack = client.post(API + "/assistant/chat", json={"message": "Найди хакатон"}).json()
    assert hack["intent"] == "search" and all(item["kind"] == "event" for item in hack["items"])
    # Seed dates age: compare with the hackathons that are still upcoming today, not a fixed id.
    upcoming = {e["id"] for e in client.get(API + "/events", params={"event_type": "hackathon", "upcoming": "true"}).json()["items"]}
    assert {item["id"] for item in hack["items"]} <= upcoming
    assert bool(hack["items"]) == bool(upcoming)
    seats = client.post(API + "/assistant/chat", json={"message": "Сколько мест на лекции про Expo?"}).json()
    assert seats["intent"] == "capacity" and seats["items"][0]["id"] == "ev-mobile-lecture-2027"
    assert client.post(API + "/assistant/chat", json={"message": "Мои билеты"}).json()["intent"] == "auth_required"
    assert client.post(API + "/assistant/chat", headers=ARTEM, json={"message": "мои билеты"}).json()["intent"] == "my_tickets"
    assert client.post(API + "/assistant/chat", json={"message": "Как подключить MCP агента?"}).json()["intent"] == "mcp_help"
    assert client.post(API + "/assistant/chat", json={"message": ""}).status_code == 422


def test_security_headers_and_cors(client):
    res = client.get(API + "/health", headers={"Origin": "http://localhost:3000"})
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["access-control-allow-origin"] in ("*", "http://localhost:3000")
    assert res.json()["version"] == "1.1.0-lab8"


# ------------------------------------------------------------------ MCP (Lab 8 tools)
def mcp(store, token="demo-artem"):
    server = MCPServer(store, token)
    params = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "pytest"}}
    server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": params})
    server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return server


def call(server, name, arguments):
    result = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": arguments}})["result"]
    return result, json.loads(result["content"][0]["text"])


def test_mcp_lab8_tools_share_database(store, client):
    server = mcp(store)
    names = {tool["name"] for tool in server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})["result"]["tools"]}
    assert {"get_event_details", "get_event_schedule", "list_my_tickets", "add_to_my_schedule", "get_my_schedule"} <= names
    _, details = call(server, "get_event_details", {"event_id": "ev-ux-workshop-2026"})
    assert details["venue_name"] and details["description"]
    _, schedule = call(server, "get_event_schedule", {"event_id": "ev-ux-workshop-2026"})
    assert len(schedule["items"]) == 3
    call(server, "add_to_my_schedule", {"schedule_item_id": "sch-ux-02"})
    # The REST API sees what the MCP agent changed: one database.
    assert [item["id"] for item in client.get(API + "/me/schedule", headers=ARTEM).json()] == ["sch-ux-02"]
    call(server, "register_for_event", {"event_id": "ev-ux-workshop-2026", "join_waitlist": False, "idempotency_key": "mcp-lab8"})
    _, tickets = call(server, "list_my_tickets", {})
    assert tickets["items"][0]["event_title"].startswith("UI/UX")
    _, found = call(server, "list_events", {"query": "Expo"})
    assert [item["id"] for item in found["items"]] == ["ev-mobile-lecture-2027"]


def test_mcp_accepts_jwt_identity(store, client):
    _, data = signup(client)
    server = mcp(store, data["access_token"])
    _, tickets = call(server, "list_my_tickets", {})
    assert tickets["items"] == []
