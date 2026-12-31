"""Automatic mails: something happens, then a series of steps follows.

A flow has a trigger and a tree of steps. For every contact who starts, there is one run. It
remembers its next step and when to wake up, so a restart of the program loses nobody.
"""

from __future__ import annotations

import logging
import zlib
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from pymysql.connections import Connection

from email_marketing import contacts, mails, queue, segments
from email_marketing.database import execute, from_json, now, row, rows, to_json, update
from email_marketing.render import RenderError
from email_marketing.segments import SegmentError
from email_marketing.settings import Settings

STEPS = {"wait", "mail", "split", "property", "list"}
UNITS = {"minutes": 1, "hours": 60, "days": 1440}
BATCH = 500
MAX_STEPS = 60

log = logging.getLogger(__name__)


class FlowError(Exception):
    """The flow is not complete. The message is shown to the author."""


# Definition


def validate(connection: Connection, definition: Any, complete: bool = True) -> None:
    """Checks the form of a flow. complete also requires that it could go live."""
    if not isinstance(definition, dict):
        raise FlowError("The flow is empty")
    trigger = definition.get("trigger") or {}
    kind = trigger.get("type")
    if kind == "event":
        if not isinstance(trigger.get("event"), str) or not trigger["event"]:
            raise FlowError("The event of the trigger is missing")
        _check_conditions(trigger.get("conditions"))
    elif kind == "segment":
        if not row(connection, "SELECT 1 FROM segments WHERE id = %s", trigger.get("segment_id")):
            raise FlowError("The segment of the trigger is missing")
    elif kind == "date":
        if not trigger.get("property") or type(trigger.get("days", 0)) is not int:
            raise FlowError("The date of the trigger is missing")
    elif complete or kind:
        raise FlowError("The trigger is missing")
    repeat = definition.get("repeat") or {}
    if repeat.get("mode", "once") not in ("once", "days", "always"):
        raise FlowError("Unknown repetition")
    if repeat.get("mode") == "days" and (type(repeat.get("days")) is not int or repeat["days"] < 1):
        raise FlowError("The number of days until a repetition is missing")
    if not all(isinstance(name, str) for name in definition.get("exit") or []):
        raise FlowError("The end of the flow is wrong")
    if definition.get("audience"):
        _check_segment(definition["audience"])
    seen: set[str] = set()
    _check_steps(connection, definition.get("steps"), seen, complete)
    if complete and not any(step["type"] == "mail" for step, _ in _index(definition["steps"]).values()):
        raise FlowError("The flow sends no mail")


def _check_segment(definition: Any) -> None:
    try:
        segments.compile_definition(definition)
    except SegmentError as error:
        raise FlowError(str(error)) from None


def _check_conditions(conditions: Any) -> None:
    for condition in conditions or []:
        if (
            not isinstance(condition, dict)
            or not condition.get("property")
            or condition.get("operator") not in CONDITIONS
        ):
            raise FlowError("A condition is not complete")


def _check_steps(connection: Connection, steps: Any, seen: set[str], complete: bool, depth: int = 0) -> None:
    if not isinstance(steps, list):
        raise FlowError("The flow has no steps")
    if depth > 6:
        raise FlowError("Too many splits inside of each other")
    for step in steps:
        if not isinstance(step, dict) or step.get("type") not in STEPS:
            raise FlowError("The flow contains an unknown step")
        number = step.get("id")
        if not isinstance(number, str) or not 0 < len(number) <= 50 or number in seen:
            raise FlowError("The steps need different ids")
        seen.add(number)
        if len(seen) > MAX_STEPS:
            raise FlowError(f"More than {MAX_STEPS} steps")
        kind = step["type"]
        if kind == "wait":
            if type(step.get("amount")) is not int or step["amount"] < 0 or step.get("unit") not in UNITS:
                raise FlowError("The time of a pause is missing")
            if step["amount"] * UNITS[step["unit"]] > 366 * 1440:
                raise FlowError("A pause is longer than a year")
            try:
                time.fromisoformat(step.get("at") or "00:00")
            except (TypeError, ValueError):
                raise FlowError("The time of day of a pause is wrong") from None
            days = step.get("weekdays") or []
            if not all(type(day) is int and 0 <= day <= 6 for day in days):
                raise FlowError("The weekdays of a pause are wrong")
        elif kind == "mail":
            for name in ("mail_id", "mail_b_id"):
                if name == "mail_b_id" and not step.get(name):
                    continue
                if not step.get(name) and not complete:
                    continue
                if not row(connection, "SELECT 1 FROM mails WHERE id = %s", step.get(name)):
                    raise FlowError("A mail is missing")
        elif kind == "split":
            if step.get("conditions"):
                _check_conditions(step["conditions"])
            else:
                _check_segment(step.get("definition"))
            _check_steps(connection, step.get("yes", []), seen, complete, depth + 1)
            _check_steps(connection, step.get("no", []), seen, complete, depth + 1)
        elif kind == "property":
            if not isinstance(step.get("name"), str) or not step["name"]:
                raise FlowError("The name of a property is missing")
        elif kind == "list":
            if step.get("action") not in ("add", "remove") or not row(
                connection, "SELECT 1 FROM lists WHERE id = %s", step.get("list_id")
            ):
                raise FlowError("A list is missing")


def _index(steps: list[dict[str, Any]], after: str | None = None) -> dict[str, tuple[dict[str, Any], str | None]]:
    """Every step with the id of the one that follows. After a split, both branches meet again."""
    result: dict[str, tuple[dict[str, Any], str | None]] = {}
    for position, step in enumerate(steps):
        following = steps[position + 1]["id"] if position + 1 < len(steps) else after
        result[step["id"]] = (step, following)
        if step["type"] == "split":
            for branch in ("yes", "no"):
                result.update(_index(step.get(branch) or [], following))
    return result


CONDITIONS = {
    "equals": lambda have, want: have == want,
    "not_equals": lambda have, want: have != want,
    "contains": lambda have, want: want in have,
    "not_contains": lambda have, want: want not in have,
}
_NUMBERS = {
    "more": lambda have, want: have > want,
    "at_least": lambda have, want: have >= want,
    "less": lambda have, want: have < want,
    "at_most": lambda have, want: have <= want,
}
CONDITIONS |= _NUMBERS


def holds(conditions: list[dict[str, Any]] | None, properties: dict[str, Any]) -> bool:
    """Whether the data of an event fulfils all conditions."""
    for condition in conditions or []:
        have, want = properties.get(condition["property"]), condition.get("value")
        if condition["operator"] in _NUMBERS:
            try:
                have, want = float(have), float(want)
            except (TypeError, ValueError):
                return False
        else:
            have, want = (str("" if value is None else value).casefold() for value in (have, want))
        if not CONDITIONS[condition["operator"]](have, want):
            return False
    return True


# On and off


def activate(connection: Connection, settings: Settings, flow_id: int) -> None:
    flow = row(connection, "SELECT * FROM flows WHERE id = %s FOR UPDATE", flow_id)
    if flow is None:
        raise FlowError("The flow does not exist any more")
    definition = from_json(flow["definition"])
    validate(connection, definition)
    for step, _ in _index(definition["steps"]).values():
        for name in ("mail_id", "mail_b_id"):
            if step["type"] == "mail" and step.get(name):
                _try_mail(connection, settings, step[name])
    changes: dict[str, Any] = {"state": "live"}
    if flow["state"] == "draft":
        newest = row(connection, "SELECT COALESCE(MAX(id), 0) AS id FROM events")
        changes |= {"live_since": now(), "last_event_id": newest["id"], "checked_at": None}
        execute(connection, "DELETE FROM flow_seen WHERE flow_id = %s", flow_id)
        if definition["trigger"]["type"] == "segment" and not definition["trigger"].get("include_existing"):
            # Whoever is in the segment already is known. Only new members start.
            condition, values = _segment(connection, settings, definition["trigger"]["segment_id"])
            execute(
                connection,
                f"INSERT INTO flow_seen (flow_id, contact_id) SELECT %s, c.id FROM contacts c WHERE {condition}",
                flow_id,
                *values,
            )
    elif flow["state"] == "paused":
        # What happened during the break is not mailed later
        newest = row(connection, "SELECT COALESCE(MAX(id), 0) AS id FROM events")
        changes["last_event_id"] = newest["id"]
    update(connection, "flows", flow_id, **changes)


def _try_mail(connection: Connection, settings: Settings, mail_id: int) -> None:
    mail = row(connection, "SELECT name, kind, content FROM mails WHERE id = %s", mail_id)
    content = from_json(mail["content"])
    for language in content or [None]:
        try:
            mails.build(connection, settings, mail["kind"], content, mails.SAMPLE_CONTACT, language=language)
        except RenderError as error:
            raise FlowError(f"{mail['name']}: {error}") from None


def stop(connection: Connection, flow_id: int) -> None:
    """Back to a draft. All running contacts leave."""
    execute(
        connection,
        "UPDATE flow_runs SET state = 'left', reason = 'flow stopped', finished_at = %s"
        " WHERE flow_id = %s AND state = 'active'",
        now(),
        flow_id,
    )
    execute(
        connection,
        "UPDATE messages SET state = 'skipped', detail = 'flow stopped' WHERE flow_id = %s AND state = 'queued'",
        flow_id,
    )
    update(connection, "flows", flow_id, state="draft", live_since=None)


def _segment(connection: Connection, settings: Settings, segment_id: int) -> tuple[str, list[Any]]:
    segment = row(connection, "SELECT definition FROM segments WHERE id = %s", segment_id)
    if segment is None:
        raise SegmentError("The segment does not exist any more")
    return segments.compile_definition(from_json(segment["definition"]), settings.consent.require_double_opt_in)


# Starting


def start_runs(connection: Connection, settings: Settings) -> int:
    started = 0
    for flow in rows(connection, "SELECT * FROM flows WHERE state = 'live' ORDER BY id"):
        definition = from_json(flow["definition"])
        starter = {"event": _from_events, "segment": _from_segment, "date": _from_dates}[definition["trigger"]["type"]]
        try:
            started += starter(connection, settings, flow, definition)
            connection.commit()
        except SegmentError as error:
            connection.rollback()
            log.error("Flow %s cannot start anybody: %s", flow["id"], error)
    return started


def _from_events(connection: Connection, settings: Settings, flow: dict[str, Any], definition: dict[str, Any]) -> int:
    trigger = definition["trigger"]
    started = 0
    while True:
        # A few seconds of distance, because an event with a lower number can be saved a moment later
        found = rows(
            connection,
            "SELECT * FROM events WHERE id > %s AND type = %s AND imported = 0"
            " AND recorded_at < UTC_TIMESTAMP() - INTERVAL %s SECOND ORDER BY id LIMIT %s",
            flow["last_event_id"],
            trigger["event"],
            DISTANCE,
            BATCH,
        )
        for event in found:
            properties = from_json(event["properties"])
            if holds(trigger.get("conditions"), properties):
                context = event_context(connection, event, properties)
                key = f"event:{event['id']}"
                person = event["contact_id"]
                started += _start(connection, settings, flow, definition, person, key, context, event["id"])
            flow["last_event_id"] = event["id"]
        if found:
            execute(connection, "UPDATE flows SET last_event_id = %s WHERE id = %s", flow["last_event_id"], flow["id"])
            connection.commit()
        if len(found) < BATCH:
            return started


DISTANCE = 5


def _due(connection: Connection, flow: dict[str, Any], every: timedelta) -> bool:
    if flow["checked_at"] is not None and flow["checked_at"] > now() - every:
        return False
    execute(connection, "UPDATE flows SET checked_at = %s WHERE id = %s", now(), flow["id"])
    return True


def _from_segment(connection: Connection, settings: Settings, flow: dict[str, Any], definition: dict[str, Any]) -> int:
    if not _due(connection, flow, timedelta(minutes=30)):
        return 0
    condition, values = _segment(connection, settings, definition["trigger"]["segment_id"])
    if (definition.get("repeat") or {}).get("mode", "once") != "once":
        # Whoever left the segment may start again when coming back
        execute(
            connection,
            f"DELETE FROM flow_seen WHERE flow_id = %s AND contact_id NOT IN"
            f" (SELECT id FROM (SELECT c.id FROM contacts c WHERE {condition}) AS inside)",
            flow["id"],
            *values,
        )
    started = 0
    found = rows(
        connection,
        f"SELECT c.id FROM contacts c WHERE {condition} AND NOT EXISTS"
        " (SELECT 1 FROM flow_seen f WHERE f.flow_id = %s AND f.contact_id = c.id) ORDER BY c.id",
        *values,
        flow["id"],
    )
    for contact in found:
        execute(connection, "INSERT INTO flow_seen (flow_id, contact_id) VALUES (%s, %s)", flow["id"], contact["id"])
        started += _start(connection, settings, flow, definition, contact["id"], f"segment:{now():%Y%m%d%H%M%S}", {})
    return started


def _from_dates(connection: Connection, settings: Settings, flow: dict[str, Any], definition: dict[str, Any]) -> int:
    """For example birthdays: once a year, some days before or after a date that the contact gave."""
    if not _due(connection, flow, timedelta(hours=1)):
        return 0
    today = datetime.now(ZoneInfo(settings.shop.timezone)).date()
    # days = -3 means three days before the date
    wanted = today - timedelta(days=definition["trigger"].get("days", 0))
    days = [wanted.strftime("%m-%d")]
    if days == ["02-28"] and not _leap(wanted.year):
        days.append("02-29")
    path = "$." + to_json(str(definition["trigger"]["property"]))
    started = 0
    for contact in rows(
        connection,
        "SELECT id FROM contacts WHERE JSON_UNQUOTE(JSON_EXTRACT(properties, %s))"
        f" REGEXP '^([0-9]{{4}}-)?({'|'.join(days)})(T.*)?$'",
        path,
    ):
        started += _start(connection, settings, flow, definition, contact["id"], f"date:{wanted.year}", {})
    return started


def _leap(year: int) -> bool:
    try:
        return bool(date(year, 2, 29))
    except ValueError:
        return False


def _start(
    connection: Connection,
    settings: Settings,
    flow: dict[str, Any],
    definition: dict[str, Any],
    contact_id: int,
    key: str,
    context: dict[str, Any],
    event_id: int | None = None,
) -> int:
    double = settings.consent.require_double_opt_in
    if not contacts.may_receive_marketing(connection, contact_id, double):
        return 0
    if definition.get("audience") and not segments.matches(connection, definition["audience"], contact_id, double):
        return 0
    last = row(
        connection,
        "SELECT * FROM flow_runs WHERE flow_id = %s AND contact_id = %s"
        " ORDER BY started_at DESC, id DESC LIMIT 1",
        flow["id"],
        contact_id,
    )
    if last:
        repeat = definition.get("repeat") or {}
        mode = repeat.get("mode", "once")
        if mode == "once" and not key.startswith("date:"):
            return 0
        # Never two runs of the same flow at the same time, that would double every mail
        if last["state"] == "active":
            reason = _reason_to_leave(connection, last, definition, double)
            if reason is None:
                return 0
            # The old run only sleeps on, for example until half a year after an earlier order
            _end(connection, last, "left", reason)
        if mode == "days" and last["started_at"] > now() - timedelta(days=repeat["days"]):
            return 0
    steps = definition["steps"]
    return execute(
        connection,
        "INSERT INTO flow_runs (flow_id, contact_id, trigger_key, event_id, context, step_id, started_at, wake_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE flow_runs.id = flow_runs.id",
        flow["id"],
        contact_id,
        key,
        event_id,
        to_json(context),
        steps[0]["id"],
        now(),
        now(),
    )


def event_context(connection: Connection, event: dict[str, Any], properties: dict[str, Any]) -> dict[str, Any]:
    """What the mails of a flow can show about the event."""
    context: dict[str, Any] = {"event": properties}
    if properties.get("order_id"):
        order = row(connection, "SELECT * FROM orders WHERE id = %s", properties["order_id"])
        if order:
            context["order"] = {
                "id": order["id"],
                "number": order["number"],
                "total": str(order["total"]),
                "currency": order["currency"],
                "items": rows(
                    connection,
                    "SELECT title, variant, quantity, unit_price, product_external_id AS product_id"
                    " FROM order_items WHERE order_id = %s ORDER BY id",
                    order["id"],
                ),
            }
    if properties.get("checkout_id"):
        checkout = row(connection, "SELECT * FROM checkouts WHERE id = %s", properties["checkout_id"])
        if checkout:
            context["checkout"] = {
                "id": checkout["id"],
                "url": checkout["recovery_url"],
                "total": str(checkout["total"]),
                "currency": checkout["currency"],
                "items": from_json(checkout["items"]),
            }
    return context


# Going on


def advance(connection: Connection, settings: Settings) -> int:
    """Wakes up all runs that are due."""
    moved = 0
    cache: dict[int, tuple[dict[str, Any], dict[str, tuple[dict[str, Any], str | None]]]] = {}
    while True:
        found = rows(
            connection,
            "SELECT r.* FROM flow_runs r JOIN flows f ON f.id = r.flow_id"
            " WHERE r.state = 'active' AND r.wake_at <= %s AND f.state = 'live' ORDER BY r.wake_at, r.id LIMIT %s",
            now(),
            BATCH,
        )
        for run in found:
            if run["flow_id"] not in cache:
                flow = row(connection, "SELECT definition FROM flows WHERE id = %s", run["flow_id"])
                definition = from_json(flow["definition"])
                cache[run["flow_id"]] = definition, _index(definition["steps"])
            try:
                _advance(connection, settings, run, *cache[run["flow_id"]])
                connection.commit()
            except (RenderError, SegmentError) as error:
                connection.rollback()
                _end(connection, run, "failed", str(error))
                connection.commit()
            moved += 1
        if len(found) < BATCH:
            return moved


def _end(connection: Connection, run: dict[str, Any], state: str, reason: str | None = None) -> None:
    update(connection, "flow_runs", run["id"], state=state, reason=(reason or "")[:191] or None, finished_at=now())


def _advance(
    connection: Connection,
    settings: Settings,
    run: dict[str, Any],
    definition: dict[str, Any],
    index: dict[str, tuple[dict[str, Any], str | None]],
) -> None:
    double = settings.consent.require_double_opt_in
    reason = _reason_to_leave(connection, run, definition, double)
    if reason:
        return _end(connection, run, "left", reason)
    step_id = run["step_id"]
    while step_id is not None:
        if step_id not in index:
            return _end(connection, run, "left", "flow changed")
        step, following = index[step_id]
        kind = step["type"]
        if kind == "wait":
            update(connection, "flow_runs", run["id"], step_id=following, wake_at=wake(settings, step, now()))
            if following is None:
                _end(connection, run, "done")
            return None
        if kind == "mail":
            _mail(connection, run, step)
        elif kind == "split":
            if step.get("conditions"):
                context = from_json(run["context"])
                yes = holds(step["conditions"], context.get("event") or {})
            else:
                yes = segments.matches(connection, step["definition"], run["contact_id"], double)
            branch = step.get("yes" if yes else "no") or []
            following = branch[0]["id"] if branch else following
        elif kind == "property":
            contact = row(connection, "SELECT email FROM contacts WHERE id = %s", run["contact_id"])
            contacts.save(connection, contact["email"], {step["name"]: step.get("value")})
        elif kind == "list":
            change = contacts.join if step["action"] == "add" else contacts.leave
            change(connection, step["list_id"], run["contact_id"])
        step_id = following
    return _end(connection, run, "done")


def _reason_to_leave(
    connection: Connection, run: dict[str, Any], definition: dict[str, Any], double: bool
) -> str | None:
    if not contacts.may_receive_marketing(connection, run["contact_id"], double):
        return "no consent"
    names = definition.get("exit") or []
    # Counted from the event itself and not from the start of the run, which is a little later
    trigger = run["event_id"] and row(connection, "SELECT happened_at FROM events WHERE id = %s", run["event_id"])
    begin = trigger["happened_at"] if trigger else run["started_at"]
    if names and row(
        connection,
        f"SELECT 1 FROM events WHERE contact_id = %s AND type IN ({', '.join(['%s'] * len(names))})"
        " AND (happened_at > %s OR happened_at = %s AND id > %s) LIMIT 1",
        run["contact_id"],
        *names,
        begin,
        begin,
        run["event_id"] or 0,
    ):
        return "goal reached"
    checkout = (from_json(run["context"]).get("checkout") or {}).get("id")
    if checkout:
        found = row(connection, "SELECT completed_at FROM checkouts WHERE id = %s", checkout)
        if found is None or found["completed_at"]:
            return "goal reached"
    if definition.get("audience") and not segments.matches(
        connection, definition["audience"], run["contact_id"], double
    ):
        return "not in the target group any more"
    return None


def _mail(connection: Connection, run: dict[str, Any], step: dict[str, Any]) -> None:
    variant = None
    mail_id = step["mail_id"]
    if step.get("mail_b_id"):
        # Fixed per contact, so that everybody stays in the same half
        variant = "b" if zlib.crc32(f"{step['id']}-{run['contact_id']}".encode()) % 2 else "a"
        mail_id = step["mail_b_id"] if variant == "b" else mail_id
    context = from_json(run["context"])
    if run["event_id"]:
        # Read again, because the cart or the order can have changed during a pause
        event = row(connection, "SELECT * FROM events WHERE id = %s", run["event_id"])
        if event:
            context = event_context(connection, event, from_json(event["properties"]))
    queue.enqueue(
        connection,
        run["contact_id"],
        f"flow:{run['flow_id']}:{run['id']}:{step['id']}",
        "flow",
        mails.snapshot(connection, mail_id),
        context=context,
        flow_id=run["flow_id"],
        step_id=step["id"],
        variant=variant,
        ignore_limit=bool(step.get("ignore_limit")),
    )


def wake(settings: Settings, step: dict[str, Any], moment: datetime) -> datetime:
    """The end of a pause. Optionally at a time of day and on certain weekdays (0 is Monday)."""
    result = moment + timedelta(minutes=step["amount"] * UNITS[step["unit"]])
    if not step.get("at") and not step.get("weekdays"):
        return result
    zone = ZoneInfo(settings.shop.timezone)
    local = result.replace(tzinfo=timezone.utc).astimezone(zone)
    if step.get("at"):
        chosen = datetime.combine(local.date(), time.fromisoformat(step["at"]), zone)
        local = chosen if chosen >= local else datetime.combine(local.date() + timedelta(days=1), chosen.time(), zone)
    if step.get("weekdays"):
        while local.weekday() not in step["weekdays"]:
            local = datetime.combine(local.date() + timedelta(days=1), local.time(), zone)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


