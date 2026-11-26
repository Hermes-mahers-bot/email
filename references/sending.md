# Sending Email

## The request

```
POST https://api.resend.com/emails
Authorization: Bearer re_...
Content-Type: application/json
Idempotency-Key: verify-user-42
```

```json
{
  "from": "Acme <hello@mail.example.com>",
  "to": ["user@example.net"],
  "subject": "Your receipt",
  "html": "<p>Thanks.</p>",
  "text": "Thanks.",
  "reply_to": "support@mail.example.com",
  "tags": [{"name": "type", "value": "receipt"}]
}
```

Fields worth knowing:

| Field | Notes |
|---|---|
| `from` | must be on a verified domain, `Name <addr>` form supported |
| `to`, `cc`, `bcc` | arrays, max 50 recipients |
| `reply_to` | where replies go; use a monitored inbox |
| `html`, `text` | send both; text is derived from html if omitted |
| `headers` | custom headers, needed for threading and RFC 3834 |
| `attachments` | `{filename, content}` base64 or `{path}`, 40 MB total |
| `scheduled_at` | natural language or ISO 8601 |
| `template` | `{id, variables}`, cannot combine with html/text |

Response: `{"id": "49a3999c-..."}`.

## Idempotency

Send `Idempotency-Key` on every create that must not duplicate: signups, reset
links, receipts. Use a value derived from the business event
(`verify-user-42`, `receipt-order-9182`), not a random value per attempt. A
retry with the same key returns the original result instead of a second email.

Keys expire after 24 hours, max 256 characters.

## Batch

```
POST https://api.resend.com/emails/batch
```

Body is an array of up to 100 email objects. One request counts once against the
rate limit, but each recipient still counts against the monthly quota. Use it for
digests and notification fan-out, not for a single email.

## Test addresses

| Address | Effect |
|---|---|
| `delivered@resend.dev` | accepted and marked delivered |
| `bounced@resend.dev` | simulates a hard bounce |
| `complained@resend.dev` | simulates a spam complaint |

Use these instead of made-up addresses. Fake addresses inflate the bounce rate,
and a bounce rate over 4% pauses sending for the whole account.

## Events

Send events, delivered by webhook:

- `email.sent`
- `email.delivered`
- `email.delivery_delayed`
- `email.bounced`
- `email.complained`
- `email.opened`, `email.clicked` (only with tracking enabled)
- `email.failed`
- `email.scheduled`
- `email.suppressed`

`POST /emails/{id}` object retrieval includes `last_event`. Poll it when
debugging; subscribe to webhooks when the product depends on delivery.

Handle `email.bounced` and `email.complained` by marking the address unusable in
your own database. Sending again to a known bad address is how a bounce rate
climbs.

## Errors and retries

| Status | Meaning | Action |
|---|---|---|
| 401 | bad or missing key | fix configuration, do not retry |
| 403 | domain mismatch or quota/plan restriction | check `from`, check plan |
| 422 | validation error | fix the payload |
| 429 | rate limit or quota exceeded | back off; read `retry-after` |

- `429` with `daily_quota_exceeded` or `monthly_quota_exceeded` means the email
  was not queued. Resend does not retry it. Send again later or upgrade.
- Retry 429 and 5xx with exponential backoff and jitter, and keep the same
  idempotency key.
- Read `ratelimit-limit`, `ratelimit-remaining`, and `ratelimit-reset` to throttle
  proactively. The default is 10 requests per second per team across all keys.
- Both sent and received emails count against the quota, so an inbound product
  has a shared budget.

## Content rules that affect delivery

- Plain, honest subject lines. No all caps, no fake `Re:` on a first message.
- One clear call to action, and a working unsubscribe path for anything that is
  not strictly transactional.
- Keep images small; some clients block remote images by default, so do not put
  essential text inside one.
- Set both `html` and `text`, and keep the text version readable by a human.
- Include a physical address and an unsubscribe link for marketing mail. This is
  law in many jurisdictions, not a style choice.
