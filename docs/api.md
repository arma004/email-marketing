# API and commands

## Commands

| Command | What it does |
|---|---|
| `email-marketing check` | Checks settings, credentials, database and shop |
| `email-marketing migrate` | Creates the tables or brings them up to date |
| `email-marketing sync [--full]` | Reads the shop once |
| `email-marketing web` | Starts the web pages |
| `email-marketing worker [--once]` | Reads the shop, moves flows and sends |
| `email-marketing user <mail> [--role] [--url]` | Prints an invitation link |
| `email-marketing stats` | Counts contacts |
| `email-marketing secret` | Prints a random value for `.env` |
| `email-marketing demo` | Invents results for the sample shop |
| `email-marketing import SOURCE [--dry-run] [--only] [--export]` | Copies everything out of a previous tool, see [guide](moving.md) |

`--settings <path>` before the command chooses another settings file.

## Report an event

Other programs can tell the tool what a person did. The event can start flows and be used in segments.

Set `EMAIL_MARKETING_API_KEY` in `.env` first (at least 20 characters). Without it, the address does not exist.

```sh
curl https://mail.example.com/api/events \
  -H "Authorization: Bearer $EMAIL_MARKETING_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"email": "ada@example.com", "event": "review_written", "id": "4711", "properties": {"stars": 5}}'
```

| Field | |
|---|---|
| `email` | Required. An unknown person is created, without consent |
| `event` | Required. Small letters, digits and `_`. The names of the tool itself, such as `order_placed`, are refused |
| `id` | Optional. The same `id` is only counted once, so a report can be repeated safely |
| `happened_at` | Optional, for example `2026-01-31T12:00:00Z`. Events older than two days do not start flows |
| `properties` | Optional object. Flows can compare its values |

The answer is `{"saved": true}`, or `false` if the event was known already or the person asked to be deleted.

## Notices of the shop

`POST /hooks/shop` starts the next sync within seconds instead of minutes. The content is ignored, only the signature
counts. For Shopify, point webhooks for orders, checkouts and customers to it, see [connectors](connectors.md).

## Monitoring

`GET /health` answers with 200 while the worker runs, and with 503 if it has been silent for too long.
