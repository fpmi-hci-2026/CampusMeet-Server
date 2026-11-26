"""Built-in CampusMeet assistant (Lab 8).

A deterministic intent-based chat bot that answers questions over the same data layer the MCP
server exposes (catalogue, capacity, own tickets, personal schedule). It never performs
write operations itself: for registration it returns event cards, and the user confirms the
action with a regular UI button. This keeps the "human confirms side effects" rule from the
MCP design (Lab 4) and works without any external LLM key. For free-form conversations users
can connect an LLM client (Claude Desktop, Cursor, MCP Inspector) to ``campusmeet.mcp_server``.
"""
import re

TYPE_WORDS = {
    "хакатон": "hackathon", "hackathon": "hackathon", "митап": "meetup", "meetup": "meetup",
    "воркшоп": "workshop", "мастер-класс": "workshop", "workshop": "workshop", "практикум": "workshop",
    "лекци": "lecture", "lecture": "lecture", "нетворкинг": "networking", "карьер": "networking",
}
TAG_WORDS = {
    "ии": "ai", "ai": "ai", "искусствен": "ai", "llm": "llm", "дизайн": "design", "ux": "ux", "ui": "design",
    "мобил": "mobile", "expo": "expo", "react": "react-native", "данн": "data", "data": "data",
    "безопасн": "security", "ctf": "ctf", "mcp": "mcp", "web": "web", "веб": "web", "команд": "teams",
}
STOP = {"найди", "найти", "покажи", "какие", "есть", "мне", "про", "по", "на", "в", "и", "о", "об", "что", "где", "когда",
        "мероприятия", "мероприятие", "события", "событие", "пожалуйста", "хочу", "можно", "ли", "сколько", "мест", "места",
        "свободных", "свободные", "осталось", "запиши", "записаться", "зарегистрируй", "зарегистрироваться", "меня", "ближайшие"}

HELP = ("Я помощник CampusMeet. Могу: найти мероприятия по теме или типу («найди хакатон», «что есть про ИИ»), "
        "показать свободные места («сколько мест на Data Science»), ваши билеты и личную программу, "
        "а также подсказать, как подключить внешнего ИИ-агента через MCP.")
SUGGESTIONS = ["Найди хакатон", "Что есть про ИИ?", "Мои билеты", "Моя программа", "Как подключить ИИ-агента?"]
MCP_HELP = ("CampusMeet предоставляет MCP-сервер (stdio, протокол 2025-11-25): инструменты list_events, get_event_details, "
            "check_event_capacity, get_event_schedule, list_my_tickets, get_ticket, register_for_event, cancel_ticket, "
            "add_to_my_schedule. Запуск: `python -m campusmeet.mcp_server --token <ваш access-token>`. "
            "Готовые конфигурации для Claude Desktop, Cursor и MCP Inspector — на странице «Ассистент» → «Подключить агента».")


def _card(event):
    return {"kind": "event", "id": event["id"], "title": event["title"], "start_time": event["start_time"],
            "event_type": event["event_type"], "status": event["status"], "free_spots": event["free_spots"],
            "waitlist_enabled": event["waitlist_enabled"], "venue_name": event.get("venue_name", "")}


def _keywords(text):
    words = re.findall(r"[\w-]+", text.lower())
    return [w for w in words if w not in STOP and len(w) > 2]


def _match(store, text):
    lowered = text.lower()
    event_type = next((v for k, v in TYPE_WORDS.items() if k in lowered), "")
    tag = next((v for k, v in TAG_WORDS.items() if re.search(r"(^|\W)" + re.escape(k), lowered)), "")
    items = store.catalogue(event_type=event_type, tag=tag, include_past=False)
    if not items and (event_type or tag):
        items = store.catalogue(event_type=event_type, include_past=False) if event_type else []
    if not event_type and not tag:
        words = _keywords(text)
        scored = []
        for event in store.catalogue(include_past=False):
            haystack = (event["title"] + " " + event["description"] + " " + " ".join(event["tags"])).lower()
            score = sum(word[:5] in haystack for word in words)
            if score:
                scored.append((score, event))
        items = [event for _, event in sorted(scored, key=lambda pair: -pair[0])]
    return items


def _reply(reply, intent, items=None, suggestions=None, tool=None):
    return {"reply": reply, "intent": intent, "items": items or [], "suggestions": suggestions or [], "tool": tool}


def _plural(count):
    if count % 10 == 1 and count % 100 != 11:
        return "мероприятие"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "мероприятия"
    return "мероприятий"


def _tickets(store, actor):
    if not actor:
        return _reply("Чтобы показать билеты, войдите в аккаунт.", "auth_required", suggestions=SUGGESTIONS[:2])
    tickets = [t for t in store.tickets_detailed(actor) if t["status"] != "cancelled"]
    if not tickets:
        return _reply("У вас пока нет активных билетов. Хотите подобрать мероприятие?", "my_tickets",
                      suggestions=SUGGESTIONS[:2], tool="list_my_tickets")
    labels = {"registered": "место подтверждено", "waitlisted": "в листе ожидания", "checked_in": "проход выполнен"}
    lines = [f"• {t['event_title']} — {labels.get(t['status'], t['status'])}" for t in tickets]
    items = [{"kind": "ticket", "id": t["id"], "title": t["event_title"], "status": t["status"], "start_time": t["event_start_time"]}
             for t in tickets]
    return _reply("Ваши билеты:\n" + "\n".join(lines), "my_tickets", items, ["Моя программа"], "list_my_tickets")


def _schedule(store, actor):
    if not actor:
        return _reply("Личная программа доступна после входа.", "auth_required", suggestions=SUGGESTIONS[:2])
    sessions = store.my_schedule(actor)
    if not sessions:
        return _reply("В личной программе пока пусто — отметьте доклады звёздочкой на странице мероприятия.", "my_schedule",
                      suggestions=["Найди митап"], tool="get_my_schedule")
    conflicts = sum(bool(i["conflicts_with"]) for i in sessions)
    reply = f"В вашей программе пунктов: {len(sessions)}" + (f", из них {conflicts} пересекаются по времени." if conflicts else ".")
    items = [{"kind": "session", **{k: i[k] for k in ("id", "title", "event_title", "start_time", "room")}} for i in sessions]
    return _reply(reply, "my_schedule", items, ["Мои билеты"], "get_my_schedule")


def answer(store, message, actor=None):
    text = message.strip()
    lowered = text.lower()
    if re.search(r"mcp|агент|claude|cursor|подключ", lowered):
        return _reply(MCP_HELP, "mcp_help", suggestions=["Найди хакатон", "Мои билеты"])
    if re.search(r"(мои|мой)\s+билет|билеты|ticket", lowered):
        return _tickets(store, actor)
    if re.search(r"программ|расписани|избранн", lowered) and re.search(r"мо[яюей]|my", lowered):
        return _schedule(store, actor)
    if re.search(r"привет|здравств|помощ|help|умеешь|что ты", lowered):
        return _reply(HELP, "help", suggestions=SUGGESTIONS)
    items = _match(store, text)
    if not items:
        return _reply("Не нашёл подходящих предстоящих мероприятий. Попробуйте другую тему: ИИ, дизайн, мобильная разработка, карьера.",
                      "search", suggestions=SUGGESTIONS[:3], tool="list_events")
    if re.search(r"мест|capacity|свобод", lowered):
        event = items[0]
        if event["free_spots"]:
            spots = f"свободно {event['free_spots']} из {event['capacity_limit']}"
        else:
            spots = "мест нет" + (", но работает лист ожидания" if event["waitlist_enabled"] else "")
        return _reply(f"«{event['title']}»: {spots}.", "capacity", [_card(event)], ["Мои билеты"], "check_event_capacity")
    wants_register = bool(re.search(r"запиш|зарегистр|регистрац", lowered))
    reply = f"Нашёл {len(items)} {_plural(len(items))}:"
    if wants_register:
        reply += " выберите событие и подтвердите регистрацию кнопкой — я не записываю без вашего подтверждения."
    return _reply(reply, "register" if wants_register else "search", [_card(e) for e in items[:4]],
                  ["Сколько мест на хакатоне?", "Мои билеты"], "list_events")
