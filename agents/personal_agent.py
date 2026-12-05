"""PERSONAL ASSISTANT AGENT – tasks, reminders, notes, calendar, briefings, memory, email, calls."""
from __future__ import annotations

from backend.services import briefing, personal
from core.orchestration.registry import registry
from memory import store

P = "personal"
STR = {"type": "string"}
INT = {"type": "integer"}


def _p(required=(), **props):
    return {"type": "object", "properties": props, "required": list(required)}


@registry.tool(P, "add_task", "Add a task to the to-do list.",
               _p(["title"], title=STR, notes=STR, due={"type": "string", "description": "ISO date/time, e.g. 2026-12-06 17:00"},
                  priority={"type": "integer", "description": "1 high, 2 normal, 3 low"}))
def add_task(a, ctx):
    return personal.add_task(a["title"], a.get("notes", ""), a.get("due"), a.get("priority", 2), ctx.principal.client)


@registry.tool(P, "list_tasks", "List tasks.", _p(status={"type": "string", "enum": ["open", "done", "all"]}))
def list_tasks(a):
    return personal.list_tasks(a.get("status", "open"))


@registry.tool(P, "update_task", "Update or complete a task (status 'done' completes it).",
               _p(["task_id"], task_id=INT, title=STR, status={"type": "string", "enum": ["open", "done"]}, notes=STR,
                  due=STR, priority=INT))
def update_task(a):
    return personal.update_task(int(a["task_id"]), title=a.get("title"), status=a.get("status"), notes=a.get("notes"),
                                due_at=a.get("due"), priority=a.get("priority"))


@registry.tool(P, "delete_task", "Delete a task.", _p(["task_id"], task_id=INT))
def delete_task(a):
    return personal.delete_task(int(a["task_id"]))


@registry.tool(P, "add_reminder", "Create a reminder at a specific time; channel 'speak' says it aloud, 'call' phones the owner.",
               _p(["text", "when"], text=STR, when={"type": "string", "description": "ISO date/time"},
                  repeat={"type": "string", "enum": ["daily", "weekly", "hourly"]},
                  channel={"type": "string", "enum": ["notify", "speak", "call"]}))
def add_reminder(a):
    return personal.add_reminder(a["text"], a["when"], a.get("repeat"), a.get("channel", "notify"))


@registry.tool(P, "list_reminders", "List upcoming reminders.")
def list_reminders(a):
    return personal.list_reminders()


@registry.tool(P, "delete_reminder", "Delete a reminder.", _p(["reminder_id"], reminder_id=INT))
def delete_reminder(a):
    return personal.delete_reminder(int(a["reminder_id"]))


@registry.tool(P, "add_note", "Save a note.", _p(["body"], body=STR, title=STR))
def add_note(a):
    return personal.add_note(a["body"], a.get("title", ""))


@registry.tool(P, "search_notes", "Search or list notes.", _p(query=STR))
def search_notes(a):
    return personal.list_notes(a.get("query", ""))


@registry.tool(P, "add_calendar_event", "Add an event to the calendar.",
               _p(["title", "start"], title=STR, start=STR, end=STR, location=STR, description=STR))
def add_calendar_event(a):
    return personal.add_event(a["title"], a["start"], a.get("end"), a.get("location", ""), a.get("description", ""))


@registry.tool(P, "list_calendar", "List calendar events for the next N days.", _p(days=INT))
def list_calendar(a):
    return personal.list_events(int(a.get("days") or 7))


@registry.tool(P, "morning_briefing", "Generate (and speak) the morning briefing now.", _p(speak={"type": "boolean"}))
def morning_briefing(a):
    item = briefing.deliver(a.get("speak"))
    return {"briefing": item["content"], "speech": item.get("speech")}


@registry.tool(P, "remember", "Save a long-term memory: a fact, preference, instruction, project detail or person.",
               _p(["content"], content=STR, kind={"type": "string", "enum": sorted(store.KINDS)}, tags=STR))
def remember(a, ctx):
    return store.add(a["content"], a.get("kind", "fact"), a.get("tags", ""), source=ctx.principal.client)


@registry.tool(P, "recall", "Search long-term memory.", _p(query=STR))
def recall(a):
    return store.search(a.get("query", ""), limit=30)


@registry.tool(P, "forget", "Delete a memory by id.", _p(["memory_id"], memory_id=INT), risk="moderate")
def forget(a):
    return store.delete(int(a["memory_id"]))


@registry.tool(P, "check_email", "Summarise unread emails (read-only, IMAP).", _p(limit=INT))
def check_email(a):
    from backend.integrations import info
    return info.unread_emails(int(a.get("limit") or 10))


@registry.tool(P, "draft_email", "Draft an email reply or new email text (does not send).",
               _p(["instructions"], instructions=STR, original=STR))
def draft_email(a):
    from core.intelligence.engine import complete
    return complete(f"Draft an email. Instructions: {a['instructions']}\n\nOriginal message (if replying):\n{a.get('original', '')}",
                    purpose="email", system="Write clear, polite, concise emails. Return subject line and body.")


@registry.tool(P, "speak", "Say something aloud through the owner's devices using the JARVIS voice.",
               _p(["text"], text=STR), risk="moderate")
def speak(a):
    from voice.fish_audio import speak_anywhere
    return speak_anywhere(a["text"])


@registry.tool(P, "phone_call", "Place a real outbound phone call (Twilio) to a number (default: owner) and speak a message.",
               _p(["message"], message=STR, to={"type": "string", "description": "E.164 number; default owner"}),
               risk="dangerous")
def phone_call(a):
    from backend.integrations.telephony import telephony
    if a.get("to"):
        return telephony.call(a["to"], a["message"], "agent")
    return telephony.call_owner(a["message"], "agent")


@registry.tool(P, "send_notification", "Send a notification to all the owner's devices.",
               _p(["title"], title=STR, body=STR, level={"type": "string", "enum": ["info", "warning", "critical"]}))
def send_notification(a):
    from backend.services.notifications import notify
    return notify(a["title"], a.get("body", ""), a.get("level", "info"), category="agent")
