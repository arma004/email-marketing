"""Segments and flows. Both arrive as drafts, with a list of what a person has to check."""

from __future__ import annotations

import math
from typing import Any

from email_marketing import flows, segments
from email_marketing.database import insert
from email_marketing.flows import FlowError
from email_marketing.importers.klaviyo.base import MAIL_METRICS, SHOP_METRICS, SIGNUP_METRICS, SOURCE, Job, event_name
from email_marketing.importers.klaviyo.content import Mails
from email_marketing.importers.klaviyo.rules import DAYS, NOBODY, Translator
from email_marketing.segments import SegmentError

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
UNITS = {"minutes": 1 / 1440, "hours": 1 / 24, "days": 1}
_COMPARISONS = {
    "equals": "equals", "not-equals": "not_equals", "contains": "contains", "not-contains": "not_contains",
    "greater-than": "more", "greater-than-or-equal": "at_least", "less-than": "less", "less-than-or-equal": "at_most",
}  # fmt: skip
# Names for values of an event that have another name here
_VALUES = {"$value": "total", "Items": "products", "Item Names": "products", "OrderId": "number"}


def import_segments(job: Job) -> None:
    known = job.known("segments")
    for entry in job.client.all("/api/segments", {"page[size]": 10}):
        name = str(entry["attributes"].get("name") or entry["id"])
        if entry["id"] in known:
            job.report.count("segments", "known already, not changed")
            continue
        translator = Translator(job)
        definition = translator.definition(entry["attributes"].get("definition"))
        problems = list(dict.fromkeys(translator.problems))
        try:
            if not definition["groups"]:
                raise SegmentError("The segment has no groups")
            segments.compile_definition(definition)
        except SegmentError as error:
            definition = {"match": "all", "groups": [{"match": "any", "rules": [dict(NOBODY)]}]}
            problems.append(f"This segment is empty until you describe it again: {error}")
        known[entry["id"]] = insert(
            job.connection,
            "segments",
            name=name[:191],
            definition=definition,
            source=SOURCE,
            external_id=entry["id"],
            notes="\n".join(problems)[:20000] or None,
        )
        job.report.count("segments", "segments")
        if problems:
            job.report.count("segments", "of them with points to check")
            job.report.remark("segments", f"{name}: {len(problems)} points to check")
        job.commit()


def import_flows(job: Job, content: Mails) -> None:
    known = job.known("flows")
    for entry in list(job.client.all("/api/flows", {"page[size]": 50})):
        details = entry["attributes"]
        name = str(details.get("name") or entry["id"])
        if entry["id"] in known:
            job.report.count("flows", "known already, not changed")
            continue
        if details.get("archived"):
            job.report.count("flows", "left out: archived in the old tool")
            continue
        answer = job.client.get(f"/api/flows/{entry['id']}", {"additional-fields[flow]": "definition"})
        source = answer["data"]["attributes"].get("definition") or {}
        builder = Builder(job, content, name, source)
        definition = builder.build()
        problems = list(dict.fromkeys(builder.problems))
        try:
            flows.validate(job.connection, definition, complete=False)
        except FlowError as error:
            problems.append(f"The steps have to be built again: {error}")
            definition = {**definition, "steps": []}
        try:
            flows.validate(job.connection, definition)
        except FlowError as error:
            problems.append(f"Cannot be switched on yet: {error}")
        notes = [
            *problems,
            "",
            f"The flow in the old tool (it was {details.get('status') or 'unknown'}):",
            *builder.outline(),
        ]
        known[entry["id"]] = insert(
            job.connection,
            "flows",
            name=name[:191],
            definition=definition,
            source=SOURCE,
            external_id=entry["id"],
            notes="\n".join(notes).strip()[:20000],
        )
        job.report.count("flows", "flows, all of them switched off")
        if problems:
            job.report.count("flows", "of them with points to check")
            job.report.remark("flows", f"{name}: {len(problems)} points to check")
        job.commit()


class Builder:
    """Turns the chain of actions into a tree. After a split, both branches meet again if they did before."""

    def __init__(self, job: Job, content: Mails, name: str, source: dict[str, Any]) -> None:
        self.job, self.content, self.name, self.source = job, content, name, source
        self.actions = {str(action.get("id")): action for action in source.get("actions") or []}
        self.problems: list[str] = []
        self.numbers = 0
        self.reach: dict[str, list[str]] = {}

    def build(self) -> dict[str, Any]:
        trigger = self.trigger()
        audience, ends = self.audience()
        first = self.source.get("entry_action_id")
        definition = {
            "trigger": trigger,
            "repeat": self.repeat(trigger),
            "exit": ends,
            "steps": self.steps(str(first) if first else None, set(), 0),
        }
        if audience["groups"]:
            definition["audience"] = audience
        return definition

    # How it starts

    def trigger(self) -> dict[str, Any]:
        triggers = self.source.get("triggers") or []
        found = triggers[0] if triggers else {}
        kind = found.get("type")
        if kind == "list" and found.get("id") in self.job.known("lists"):
            number = self.job.known("lists")[found["id"]]
            condition = {"property": "list_id", "operator": "equals", "value": number}
            return {"type": "event", "event": "list_joined", "conditions": [condition]}
        if kind == "segment" and found.get("id") in self.job.known("segments"):
            return {"type": "segment", "segment_id": self.job.known("segments")[found["id"]]}
        if kind == "metric" and self.job.metrics.get(found.get("id")):
            metric = self.job.metrics[found["id"]]
            event = event_name(metric)
            if metric not in SHOP_METRICS and metric not in SIGNUP_METRICS and metric not in MAIL_METRICS:
                self.problems.append(f"Another program has to report the event {event}, see docs/api.md.")
            return {"type": "event", "event": event, "conditions": self.conditions(found.get("trigger_filter"))}
        if kind == "date" and found.get("date_field_type") == "profile-property":
            before = found.get("timedelta_value_before_date") or 0
            unit = {"days": 1, "weeks": 7, "months": 30}[found.get("timedelta_unit_before_date") or "days"]
            if found.get("recurrence_frequency") != "annually":
                self.problems.append("Here, a flow with a date starts every year.")
            name = str(found.get("date_profile_property") or "").lstrip("$")
            return {"type": "date", "property": name, "days": -before * unit}
        self.problems.append(f"The trigger has to be chosen again: {kind or 'none'}")
        return {}

    def conditions(self, source: dict[str, Any] | None) -> list[dict[str, Any]]:
        """Conditions on the event. Here, all of them have to be true."""
        result = []
        for group in (source or {}).get("condition_groups") or []:
            alternatives = group.get("conditions") or []
            for condition in alternatives:
                name, test = (
                    str(condition.get("field") or condition.get("property") or ""),
                    condition.get("filter") or {},
                )
                operator, value = _COMPARISONS.get(test.get("operator")), test.get("value")
                if len(alternatives) == 1 and operator and isinstance(value, (str, int, float)) and name:
                    value = str(value).lower() if isinstance(value, bool) else value
                    result.append({"property": self.value_name(name), "operator": operator, "value": value})
                    continue
                described = " or ".join(Translator(self.job).describe(entry) for entry in alternatives)
                self.problems.append(f"Nothing fulfils this condition until you replace it: {described}")
                result.append({"property": name or "?", "operator": "equals", "value": "please check"})
                break
        return result

    def value_name(self, name: str) -> str:
        triggers = self.source.get("triggers") or [{}]
        metric = self.job.metrics.get(triggers[0].get("id"), "") if triggers[0].get("type") == "metric" else ""
        if metric not in SHOP_METRICS:
            return name
        if name not in _VALUES:
            self.problems.append(f"The shop delivers no value {name}. Please choose another one.")
        return _VALUES.get(name, name)

    def repeat(self, trigger: dict[str, Any]) -> dict[str, Any]:
        rule = self.source.get("reentry_criteria")
        if not rule:
            return {
                "mode": "always" if trigger.get("type") == "event" and trigger["event"] != "list_joined" else "once"
            }
        if rule.get("unit") == "alltime":
            return {"mode": "once" if rule.get("duration") else "always"}
        return {"mode": "days", "days": max(1, math.ceil(rule["duration"] * DAYS[rule["unit"]]))}

    def audience(self) -> tuple[dict[str, Any], list[str]]:
        """Filters on people. "Has not ordered since the start of the flow" is the end of the flow here."""
        groups, ends = [], []
        translator = Translator(self.job)
        for group in (self.source.get("profile_filter") or {}).get("condition_groups") or []:
            conditions = group.get("conditions") or []
            event = self.end(conditions[0]) if len(conditions) == 1 else None
            if event:
                ends.append(event)
            elif len(conditions) == 1 and conditions[0].get("type") == "profile-not-in-flow":
                self.problems.append("The old tool skipped contacts who were in this flow before. See: how often.")
            else:
                groups += translator.group(conditions)
        self.problems += translator.problems
        return {"match": "all", "groups": groups}, list(dict.fromkeys(ends))

    def end(self, condition: dict[str, Any]) -> str | None:
        test = condition.get("measurement_filter") or {}
        never = (test.get("operator"), test.get("value")) in (("equals", 0), ("less-than", 1))
        since = (condition.get("timeframe_filter") or {}).get("operator") == "flow-start"
        if condition.get("type") != "profile-metric" or not never or not since or condition.get("metric_filters"):
            return None
        return event_name(self.job.metrics.get(condition.get("metric_id"), "")) or None

    # Steps

    def id(self) -> str:
        self.numbers += 1
        return f"k{self.numbers}"

    def following(self, action: dict[str, Any]) -> list[str]:
        """The ids after this action, in the order of the branches."""
        links = action.get("links") or {}
        if action.get("type") == "multi-branch-split":
            return [number for _, number in self.branches(action) if number]
        names = ("next_if_true", "next_if_false") if "next_if_true" in links or "next_if_false" in links else ("next",)
        return [str(links[name]) for name in names if links.get(name)]

    def branches(self, action: dict[str, Any]) -> list[tuple[dict[str, Any], str | None]]:
        found = sorted(
            (action.get("data") or {}).get("branches") or [],
            key=lambda branch: (bool(branch.get("is_else")), branch.get("order") or 0),
        )
        return [(branch, _text((branch.get("links") or {}).get("next"))) for branch in found]

    def after(self, start: str | None) -> list[str]:
        """Everything that can follow, nearest first. A loop does not matter."""
        if start is None:
            return []
        if start not in self.reach:
            found, waiting = [], [start]
            while waiting:
                number = waiting.pop(0)
                if number in found or number not in self.actions:
                    continue
                found.append(number)
                waiting += self.following(self.actions[number])
            self.reach[start] = found
        return self.reach[start]

    def meeting(self, starts: list[str | None]) -> str | None:
        paths = [self.after(start) for start in starts]
        return next((number for number in paths[0] if all(number in path for path in paths[1:])), None)

    def steps(
        self, number: str | None, seen: set[str], elapsed: float, stop: str | None = None
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        seen = set(seen)
        while number and number != stop:
            action = self.actions.get(number)
            if action is None or number in seen:
                self.problems.append("The end of a branch was not clear.")
                break
            seen.add(number)
            kind, data = str(action.get("type")), action.get("data") or {}
            if kind in ("conditional-split", "trigger-split", "action-output-split", "multi-branch-split"):
                if kind == "multi-branch-split":
                    options = self.branches(action)
                else:
                    links = action.get("links") or {}
                    options = [(data, _text(links.get("next_if_true"))), ({}, _text(links.get("next_if_false")))]
                if not options:
                    self.problems.append("A split without branches was left out.")
                    break
                meeting = self.meeting([target for _, target in options]) or stop
                result += self.split(kind, options, seen, elapsed, meeting)
                number = meeting
                continue
            result += self.step(kind, {**data, "_id": number}, elapsed)
            if kind == "time-delay":
                elapsed += (data.get("value") or 0) * UNITS.get(data.get("unit") or "days", 1)
                elapsed += 7 if data.get("delay_until_weekdays") else 1 if data.get("delay_until_time") else 0
            number = next(iter(self.following(action)), None)
        return result

    def split(
        self,
        kind: str,
        options: list[tuple[dict[str, Any], str | None]],
        seen: set[str],
        elapsed: float,
        stop: str | None,
    ) -> list[dict[str, Any]]:
        """Several branches become splits inside of each other, because a split here has two."""
        (data, target), rest = options[0], options[1:]
        yes = self.steps(target, seen, elapsed, stop)
        if not rest or data.get("is_else"):
            return yes
        step: dict[str, Any] = {"id": self.id(), "type": "split"}
        if kind == "trigger-split":
            step["conditions"] = self.conditions(data.get("trigger_filter"))
        if not step.get("conditions"):
            translator = Translator(self.job, elapsed)
            source = data.get("profile_filter") or data.get("branch_filter")
            if source:
                step["definition"] = translator.definition(source)
            else:
                translator.problems.append(
                    "A split has to be described again. Until then, everybody takes the path No."
                )
            if not (step.get("definition") or {}).get("groups"):
                step["definition"] = {"match": "all", "groups": [{"match": "any", "rules": [dict(NOBODY)]}]}
            self.problems += translator.problems
        if len(rest) == 1:
            no = self.steps(rest[0][1], seen, elapsed, stop)
        else:
            no = self.split(kind, rest, seen, elapsed, stop)
        return [{**step, "yes": yes, "no": no}]

    def step(self, kind: str, data: dict[str, Any], elapsed: float) -> list[dict[str, Any]]:
        if kind == "send-email":
            return self.mail([data], elapsed)
        if kind == "ab-test":
            return self.test(data, elapsed)
        if kind == "time-delay":
            return [self.wait(data)]
        if kind == "target-date":
            return [self.wait({**data, "value": 0, "delay_until_time": data.get("target_time"),
                               "delay_until_weekdays": data.get("target_days")})]  # fmt: skip
        if kind == "update-profile":
            return self.properties(data)
        if kind == "list-update" and data.get("list_id") in self.job.known("lists"):
            action = "add" if data.get("on_execution") else "remove"
            number = self.job.known("lists")[data["list_id"]]
            return [{"id": self.id(), "type": "list", "action": action, "list_id": number}]
        self.problems.append(f"This step does not exist here and was left out: {kind}")
        return []

    def wait(self, data: dict[str, Any]) -> dict[str, Any]:
        amount, unit = data.get("value") or 0, data.get("unit") or "days"
        if data.get("secondary_value") and unit in ("days", "hours"):
            # For example 1 day and 6 hours
            factor, unit = (24, "hours") if unit == "days" else (60, "minutes")
            amount = amount * factor + data["secondary_value"]
        step: dict[str, Any] = {"id": self.id(), "type": "wait", "amount": amount, "unit": unit}
        if data.get("delay_until_time"):
            step["at"] = str(data["delay_until_time"])[:5]
        days = [WEEKDAYS.index(day) for day in data.get("delay_until_weekdays") or [] if day in WEEKDAYS]
        if days and len(days) < 7:
            step["weekdays"] = sorted(days)
        return step

    def mail(self, versions: list[dict[str, Any]], elapsed: float) -> list[dict[str, Any]]:
        numbers = []
        for position, data in enumerate(versions):
            message = data.get("message") or {}
            subject = str(message.get("subject_line") or "")
            title = str(message.get("name") or subject or "Mail")
            title += f" ({chr(65 + position)})" if len(versions) > 1 else ""
            key = f"flow:{data['_id']}"
            template, preview = message.get("template_id"), str(message.get("preview_text") or "")
            numbers.append(self.content.create(key, f"{self.name}: {title}", subject, preview, template))
        first = versions[0]
        if first.get("status") in ("draft", "disabled"):
            self.problems.append(f"This mail was switched off in the old tool, so the step was left out: {title}")
            return []
        if first.get("status") == "manual":
            self.problems.append(f"The old tool waited for a release by hand. Here, this mail is sent at once: {title}")
        message = first.get("message") or {}
        if message.get("transactional"):
            self.problems.append(f"The old tool sent this mail without consent, here only subscribers get it: {title}")
        step: dict[str, Any] = {"id": self.id(), "type": "mail", "mail_id": numbers[0]}
        if len(numbers) > 1:
            step["mail_b_id"] = numbers[1]
        if message.get("smart_sending_enabled") is False:
            step["ignore_limit"] = True
        if not (message.get("additional_filters") or {}).get("condition_groups"):
            return [step]
        translator = Translator(self.job, elapsed)
        definition = translator.definition(message["additional_filters"])
        self.problems += translator.problems
        return [{"id": self.id(), "type": "split", "definition": definition, "yes": [step], "no": []}]

    def test(self, data: dict[str, Any], elapsed: float) -> list[dict[str, Any]]:
        main = data.get("main_action") or {}
        variations = (data.get("current_experiment") or {}).get("variations") or []
        if data.get("experiment_status") == "completed" or not variations:
            variations = [main]
        elif len(variations) == 1:
            variations = [main, *variations]
        if any(entry.get("type") != "send-email" for entry in variations):
            self.problems.append("A test with text messages was left out.")
            return []
        if len(variations) > 2:
            self.problems.append(f"A test had {len(variations)} versions, here it has the first two.")
        versions = [{**(entry.get("data") or {}), "_id": entry.get("id")} for entry in variations[:2]]
        versions[0]["status"] = data.get("status")
        return self.mail(versions, elapsed)

    def properties(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        if data.get("status") in ("draft", "disabled"):
            self.problems.append("A change of the profile was switched off in the old tool and left out.")
            return []
        result = []
        for change in data.get("profile_operations") or []:
            name, value = str(change.get("property_key") or "").lstrip("$"), change.get("property_value")
            if change.get("operator") not in ("create", "update") or change.get("property_type") == "list" or not name:
                self.problems.append(f"This change of the profile was left out: {change.get('operator')} {name}")
            elif change.get("property_type") == "date" and value == "today":
                self.problems.append(f"The property {name} cannot be set to the current date, so it was left out.")
            else:
                result.append({"id": self.id(), "type": "property", "name": name, "value": value})
        return result

    # The original, to compare

    def outline(self) -> list[str]:
        describe = Translator(self.job).describe
        lines = [f"Trigger: {describe(trigger)}" for trigger in self.source.get("triggers") or []]
        if self.source.get("profile_filter"):
            lines.append(f"Filter: {describe(self.source['profile_filter'])}")
        done: set[str] = set()

        def walk(number: str | None, depth: int) -> None:
            while number and number in self.actions:
                space = "\u2003" * depth
                if number in done:
                    lines.append(f"{space}goes on like above")
                    return
                done.add(number)
                action = self.actions[number]
                lines.append(f"{space}{action.get('type')}: {self.summary(action, describe)}".rstrip(": "))
                if action.get("type") == "multi-branch-split":
                    for position, (_, target) in enumerate(self.branches(action), 1):
                        lines.append(f"{space}Branch {position}:")
                        walk(target, depth + 1)
                    return
                links = action.get("links") or {}
                if "next_if_true" in links or "next_if_false" in links:
                    for word, name in (("Yes", "next_if_true"), ("No", "next_if_false")):
                        lines.append(f"{space}{word}:")
                        walk(_text(links.get(name)), depth + 1)
                    return
                number = _text(links.get("next"))

        first = self.source.get("entry_action_id")
        walk(str(first) if first else None, 0)
        return lines

    @staticmethod
    def summary(action: dict[str, Any], describe: Any) -> str:
        data = action.get("data") or {}
        if action.get("type") == "send-email":
            return str((data.get("message") or {}).get("subject_line") or "")
        if action.get("type") == "ab-test":
            return str(
                (((data.get("main_action") or {}).get("data") or {}).get("message") or {}).get("subject_line") or ""
            )
        if action.get("type") == "time-delay":
            parts = [data.get("value"), data.get("unit"), data.get("delay_until_time")]
            days = data.get("delay_until_weekdays") or []
            return " ".join(str(part) for part in [*parts, *(days if len(days) < 7 else [])] if part is not None)
        if action.get("type") == "multi-branch-split":
            return ""
        return describe({key: value for key, value in data.items() if key != "status"})


def _text(value: Any) -> str | None:
    return str(value) if value else None
