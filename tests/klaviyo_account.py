"""An invented Klaviyo account that answers like the real one."""

import json
from urllib.parse import parse_qs, urlsplit

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


def consent(state="SUBSCRIBED", double=True, blocked=(), at="2026-01-02T03:04:05+00:00", **more):
    return {
        "email": {
            "marketing": {
                "consent": state,
                "consent_timestamp": at if state != "NEVER_SUBSCRIBED" else None,
                "double_optin": double,
                "can_receive_email_marketing": not blocked and state != "UNSUBSCRIBED",
                "suppression": [{"reason": reason, "timestamp": "2026-02-02T03:04:05+00:00"} for reason in blocked],
                "list_suppressions": [],
                **more,
            }
        }
    }


def entry(kind, number, relations=None, **attributes):
    result = {"type": kind, "id": number, "attributes": attributes}
    if relations:
        result["relationships"] = {name: {"data": data} for name, data in relations.items()}
    return result


def profile(number, email, subscriptions=None, **attributes):
    subscriptions = subscriptions or consent()
    return entry("profile", number, email=email, subscriptions=subscriptions, **attributes)


def event(number, person, metric, at, **properties):
    relations = {"profile": {"type": "profile", "id": person}, "metric": {"type": "metric", "id": metric}}
    return entry("event", number, relations, datetime=at, event_properties=properties)


def metric_condition(metric, operator="greater-than-or-equal", value=1, period=None, **more):
    return {
        "type": "profile-metric",
        "metric_id": metric,
        "measurement": "count",
        "measurement_filter": {"type": "numeric", "operator": operator, "value": value},
        "timeframe_filter": period or {"type": "date", "operator": "alltime"},
        "metric_filters": None,
        **more,
    }


def groups(*conditions):
    """Every argument is a group: one condition or a list of alternatives."""
    return {"condition_groups": [{"conditions": c if isinstance(c, list) else [c]} for c in conditions]}


def email(number, following=None, subject="Hello", template="T1", status="live", **message):
    data = {"message": {"subject_line": subject, "template_id": template, **message}, "status": status}
    return {"id": number, "type": "send-email", "links": {"next": following}, "data": data}


def delay(number, following, value=1, unit="days", **more):
    return {
        "id": number,
        "type": "time-delay",
        "links": {"next": following},
        "data": {"value": value, "unit": unit, **more},
    }


def split(number, yes, no, condition):
    links = {"next_if_true": yes, "next_if_false": no}
    return {"id": number, "type": "conditional-split", "links": links, "data": {"profile_filter": groups(condition)}}


BUYER = metric_condition("M1")
ACCOUNT = {
    "/api/profiles": [
        profile(
            "P1",
            "Ada@Example.com",
            consent(method="FORM", method_detail="Newsletter"),
            first_name="Ada",
            locale="de-DE",
            created="2024-05-06T07:08:09+00:00",
            location={"country": "Germany", "city": "Berlin", "address1": "Secret Street 1", "ip": "192.0.2.1"},
            phone_number="+4900000",
            properties={"plan": "gold", "$consent": ["email"], "empty": ""},
        ),
        profile("P2", "bob@example.com", consent(double=False)),
        profile("P3", "cy@example.com", consent("UNSUBSCRIBED", blocked=["UNSUBSCRIBE"])),
        profile("P4", "dee@example.com", consent(blocked=["HARD_BOUNCE"])),
        profile("P5", "eve@example.com", consent(blocked=["SPAM_COMPLAINT"])),
        profile("P6", "fay@example.com", consent("NEVER_SUBSCRIBED", double=None)),
        profile("P7", None),
        profile("P8", "gus@example.com", consent("NEVER_SUBSCRIBED", blocked=["USER_SUPPRESSED"])),
    ],
    "/api/lists": [entry("list", "L1", name="Newsletter"), entry("list", "L2", name="VIP")],
    "/api/lists/L1/profiles": [
        entry("profile", "P1", joined_group_at="2026-01-02T03:04:05+00:00"),
        entry("profile", "P7", joined_group_at="2026-01-02T03:04:05+00:00"),
    ],
    "/api/lists/L2/profiles": [],
    "/api/metrics": [
        entry("metric", "M1", name="Placed Order"),
        entry("metric", "M2", name="Opened Email"),
        entry("metric", "M3", name="Viewed Product"),
        entry("metric", "M4", name="Checkout Started"),
    ],
    "/api/events": [
        event("E1", "P1", "M2", "2026-03-01T10:00:00+00:00", Subject="Spring", ip="192.0.2.1", nested={"a": 1}),
        event("E2", "P1", "M3", "2026-03-02T10:00:00+00:00", ProductName="Shoe", Categories=["a", "b"]),
        event("E3", "P7", "M3", "2026-03-03T10:00:00+00:00"),
        event("E4", "P2", "M1", "2026-03-04T10:00:00+00:00", **{"$value": 12.5, "$extra": {"address": "x"}}),
    ],
    "/api/templates": [
        entry(
            "template",
            "T1",
            name="Base",
            html=(
                "<html><body><h1>Hi {{ first_name|default:'friend' }}</h1>"
                '<img src="https://d3k81ch9hvuctc.cloudfront.net/company/a.png?x=1&amp;y=2">'
                '<img src="https://pictures.example.com/b.png">'
                "{% unsubscribe 'Stop' %}{{ organization.full_address }}{% magic 1 %}</body></html>"
            ),
            text="",
        ),
    ],
    "/api/templates/T2": entry("template", "T2", name="Copy", html="<p>{{ event.extra.checkout_url }}</p>", text=None),
    "/api/segments": [
        entry(
            "segment",
            "S1",
            name="Good customers",
            definition=groups(
                metric_condition(
                    "M1", value=2, period={"type": "date", "operator": "in-the-last", "unit": "week", "quantity": 4}
                ),
                [
                    {"type": "profile-group-membership", "is_member": True, "group_ids": ["L1"]},
                    {
                        "type": "profile-property",
                        "property": "properties['plan']",
                        "filter": {"type": "string", "operator": "equals", "value": "gold"},
                    },
                ],
                {
                    "type": "profile-marketing-consent",
                    "consent": {
                        "channel": "email",
                        "can_receive_marketing": True,
                        "consent_status": {"subscription": "any"},
                    },
                },
            ),
        ),
        entry(
            "segment",
            "S2",
            name="Likely to leave",
            definition=groups({"type": "profile-predictive-analytics", "dimension": "churn_probability"}),
        ),
    ],
    "/api/flows": [
        entry("flow", "F1", name="Checkout", status="live", archived=False),
        entry("flow", "F2", name="Old", status="draft", archived=True),
        entry("flow", "F3", name="Welcome", status="live", archived=False),
    ],
    "/api/flows/F1": entry(
        "flow",
        "F1",
        name="Checkout",
        status="live",
        definition={
            "triggers": [
                {
                    "type": "metric",
                    "id": "M4",
                    "trigger_filter": groups(
                        {
                            "type": "metric-property",
                            "metric_id": "M4",
                            "field": "$value",
                            "filter": {"type": "numeric", "operator": "greater-than", "value": 10},
                        }
                    ),
                }
            ],
            "profile_filter": groups(
                metric_condition("M1", "equals", 0, {"type": "date", "operator": "flow-start"}),
                {"type": "profile-not-in-flow", "timeframe_filter": {"operator": "in-the-last"}},
            ),
            "reentry_criteria": {"duration": 30, "unit": "day"},
            "entry_action_id": "1",
            "actions": [
                delay("1", "2", 4, "hours", delay_until_time="10:00:00", delay_until_weekdays=["monday", "friday"]),
                split("2", "3", "4", BUYER),
                email("3", "5", "For you", "T2", smart_sending_enabled=False),
                email("4", "5", "First time?", "T2"),
                {"id": "5", "type": "send-sms", "links": {"next": "6"}, "data": {}},
                delay("6", "7", 1, "days", secondary_value=6),
                email("7", "8", "Last call", "T2", status="draft"),
                email("8", None, "Bye", "T2"),
            ],
        },
    ),
    "/api/flows/F3": entry(
        "flow",
        "F3",
        name="Welcome",
        status="live",
        definition={
            "triggers": [{"type": "list", "id": "L1"}],
            "profile_filter": None,
            "entry_action_id": "1",
            "actions": [
                {
                    "id": "1",
                    "type": "ab-test",
                    "links": {"next": "2"},
                    "data": {
                        "status": "live",
                        "experiment_status": "live",
                        "main_action": email("10", None, "A"),
                        "current_experiment": {"variations": [email("11", None, "A"), email("12", None, "B")]},
                    },
                },
                {
                    "id": "2",
                    "type": "multi-branch-split",
                    "data": {
                        "branches": [
                            {"branch_id": "c", "order": 3, "is_else": True, "links": {"next": None}},
                            {
                                "branch_id": "a",
                                "order": 1,
                                "is_else": False,
                                "links": {"next": "3"},
                                "branch_filter": groups(BUYER),
                            },
                            {
                                "branch_id": "b",
                                "order": 2,
                                "is_else": False,
                                "links": {"next": "4"},
                                "branch_filter": groups(metric_condition("M3")),
                            },
                        ]
                    },
                },
                {
                    "id": "3",
                    "type": "update-profile",
                    "links": {"next": None},
                    "data": {
                        "status": "live",
                        "profile_operations": [
                            {
                                "operator": "update",
                                "property_type": "string",
                                "property_key": "level",
                                "property_value": "buyer",
                            }
                        ],
                    },
                },
                {
                    "id": "4",
                    "type": "list-update",
                    "links": {"next": None},
                    "data": {"list_id": "L2", "on_execution": True},
                },
            ],
        },
    ),
    "/api/campaigns": [
        entry(
            "campaign",
            "C1",
            {"campaign-audiences": [{"type": "campaign-audience", "id": "A1"}]},
            definition={"name": "Spring sale"},
        ),
        entry("campaign", "C2", definition={"name": "Unfinished"}),
    ],
    "/api/campaigns/C1/campaign-messages": [
        entry(
            "campaign-message",
            "N1",
            definition={"status": "sent", "send_options": {"send_time": "2026-03-01T09:00:00+00:00"}},
        )
    ],
    "/api/campaigns/C2/campaign-messages": [entry("campaign-message", "N2", definition={"status": "draft"})],
}


def variation(number, subject):
    details = {"channel": "email", "subject": subject, "preview_text": "", "template_id": "T1"}
    return entry("campaign-variation", number, definition={"name": number, "details": details})


INCLUDED = {
    "/api/campaigns": [
        entry("campaign-audience", "A1", definition={"included": ["L1", "S1", "gone"], "excluded": ["S2"]})
    ],
    "/api/campaigns/C1/campaign-messages": [variation("V1", "Sale for {{ person.first_name }}")],
    "/api/campaigns/C2/campaign-messages": [variation("V2", "Later")],
}


class Answer:
    def __init__(self, status=200, data=None, content=b"", headers=None):
        self.status_code, self.data, self.content, self.headers = status, data, content, headers or {}
        self.text = json.dumps(data)

    def json(self):
        return self.data

    def iter_content(self, size):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *details):
        return None


class Session:
    """Stands in for requests. Two entries fit on a page, so that every test turns pages."""

    def __init__(self, account=None):
        self.account = json.loads(json.dumps(account or ACCOUNT))
        self.calls, self.before = [], []

    def get(self, url, params=None, headers=None, **options):
        self.calls.append((url, params, headers))
        if self.before:
            answer = self.before.pop(0)
            if isinstance(answer, Exception):
                raise answer
            if answer:
                return answer
        parts = urlsplit(url)
        if parts.netloc != "a.klaviyo.com":
            return Answer(content=PNG)
        found = self.account.get(parts.path)
        if found is None:
            return Answer(404, {"errors": [{"detail": "not found"}]})
        if isinstance(found, dict):
            return Answer(data={"data": found})
        start = int(parse_qs(parts.query).get("page[cursor]", ["0"])[0])
        wanted = (params or {}).get("filter") or ""
        if wanted.startswith("greater-or-equal(datetime,"):
            found = [e for e in found if e["attributes"]["datetime"][:19] >= wanted[26:45]]
        following = f"https://a.klaviyo.com{parts.path}?page[cursor]={start + 2}" if start + 2 < len(found) else None
        data = {"data": found[start : start + 2], "links": {"next": following}}
        return Answer(data={**data, "included": INCLUDED.get(parts.path, [])})
