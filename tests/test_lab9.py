"""Lab 9 regression tests for server-side defects found by the automated test suite.

BUG-01: catalogue search treated ``%`` and ``_`` as SQL LIKE wildcards, so searching for "%"
returned the whole catalogue and "100%" matched "1000".
BUG-05 (server part): a zero-length programme item was reported as "окончание раньше начала".
"""
import pytest
from fastapi.testclient import TestClient

import campusmeet.app as app_module
from campusmeet.store import Store

API = "/api/v1"
MAXIM = {"Authorization": "Bearer demo-maxim"}


@pytest.fixture
def client(tmp_path):
    instance = Store(tmp_path / "lab9.db")
    instance.initialize()
    instance.seed_demo_events()
    original = app_module.store
    app_module.store = instance
    yield TestClient(app_module.app)
    app_module.store = original


def create_event(client, title, slug, start="2027-05-10T10:00:00Z", end="2027-05-10T12:00:00Z"):
    payload = {"title": title, "slug": slug, "event_type": "meetup", "status": "registration_open", "venue_id": "ven-bsu-01",
               "start_time": start, "end_time": end, "capacity_limit": 10, "description": "", "tags": ["lab9"]}
    res = client.post(API + "/events", json=payload, headers=MAXIM)
    assert res.status_code == 201, res.text
    return res.json()


@pytest.mark.parametrize("query", ["%", "_", "%%", "_%_"])
def test_bug01_wildcards_do_not_match_everything(client, query):
    res = client.get(API + "/events", params={"q": query})
    assert res.status_code == 200
    assert res.json()["total"] == 0


def test_bug01_percent_and_underscore_are_searched_literally(client):
    create_event(client, "Скидка 100% для студентов", "discount-100")
    create_event(client, "Скидка 1000 для студентов", "discount-1000")
    create_event(client, "Секция snake_case", "snake-case")

    def titles(query):
        return [e["title"] for e in client.get(API + "/events", params={"q": query}).json()["items"]]

    assert titles("100%") == ["Скидка 100% для студентов"]
    assert titles("snake_case") == ["Секция snake_case"]
    assert titles("snake case") == []


def test_bug01_regular_search_still_case_insensitive_for_latin(client):
    items = client.get(API + "/events", params={"q": "hackathon"}).json()["items"]
    assert [e["id"] for e in items] == ["ev-hackathon-2026"]


def test_bug05_zero_length_programme_item_message(client):
    event = create_event(client, "Программа для проверки", "schedule-zero")
    item = {"title": "Открытие", "room": "512", "start_time": event["start_time"], "end_time": event["start_time"]}
    res = client.put(API + f"/events/{event['id']}/schedule", json={"items": [item]}, headers=MAXIM)
    assert res.status_code == 422
    assert res.json()["message"] == "«Открытие»: окончание должно быть позже начала"


# BUG-10: deleting a draft that has a programme or tickets crashed with 500 (FOREIGN KEY constraint failed).
def test_bug10_draft_with_programme_is_deleted_together_with_it(client):
    event = create_event(client, "Черновик с программой", "draft-with-programme")
    item = {"title": "Открытие", "room": "512", "start_time": event["start_time"], "end_time": event["end_time"]}
    assert client.put(API + f"/events/{event['id']}/schedule", json={"items": [item]}, headers=MAXIM).status_code == 200
    payload = {**{k: event[k] for k in ("title", "slug", "event_type", "venue_id", "start_time", "end_time", "capacity_limit")}, "status": "draft"}
    assert client.put(API + f"/events/{event['id']}", json=payload, headers={**MAXIM, "If-Match": '"1"'}).status_code == 200

    res = client.delete(API + f"/events/{event['id']}", headers=MAXIM)
    assert res.status_code == 204
    assert client.get(API + f"/events/{event['id']}/schedule").status_code == 404


def test_bug10_draft_with_tickets_is_a_conflict_not_a_crash(client):
    event = create_event(client, "Черновик с билетами", "draft-with-tickets")
    reg = client.post(API + f"/events/{event['id']}/registrations", json={"join_waitlist": True}, headers={"Authorization": "Bearer demo-artem"})
    assert reg.status_code == 201
    payload = {**{k: event[k] for k in ("title", "slug", "event_type", "venue_id", "start_time", "end_time", "capacity_limit")}, "status": "draft"}
    assert client.put(API + f"/events/{event['id']}", json=payload, headers={**MAXIM, "If-Match": '"1"'}).status_code == 200

    res = client.delete(API + f"/events/{event['id']}", headers=MAXIM)
    assert res.status_code == 409
    assert res.json()["code"] == "HAS_TICKETS"
