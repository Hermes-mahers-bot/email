# Receiving Email

## Two products, one MX record

- **Receiving webhooks.** Every message to any address at a verified receiving
  domain is parsed and delivered as an `email.received` event to your endpoint.
  You own storage and logic.
- **Inboxes.** Resend hosts a mailbox: threads, folders (`inbox`, `sent`,
  `archive`, `trash`, `spam`), labels, drafts, assignment. Good when a human or
  an agent reads and replies in a UI.

Both need the same DNS precondition: an MX record on the receiving domain
pointing at Resend's inbound host. The exact host varies by region, so copy it
from the domain page instead of from a guide.

Test without owning a domain: every account has a managed `<id>.resend.app`
receiving subdomain. Send anything to `test@<id>.resend.app` and it appears in
the Receiving tab. Useful for a first end-to-end test before touching DNS.

## Webhook setup

1. Create a `POST` route in your app. It must accept JSON and return 2xx fast.
2. Dashboard, Webhooks, Add Webhook, paste the URL.
3. Select `email.received` (and any send events you need).
4. Copy the signing secret when it is shown. Treat it like a password.

For local development, expose localhost with a tunnel and register the tunnel
URL. Re-register after the tunnel URL changes.

## Payload shape

```json
{
  "type": "email.received",
  "created_at": "2026-02-22T23:41:12.126Z",
  "data": {
    "email_id": "56761188-7520-42d8-8898-ff6fc54ce618",
    "created_at": "2026-02-22T23:41:11.894Z",
    "from": "person@example.net",
    "to": ["support@mail.example.com"],
    "cc": [],
    "bcc": [],
    "received_for": ["forwarded@example.com"],
    "message_id": "<111-222-333@email.example.com>",
    "subject": "Pricing question",
    "attachments": [
      {
        "id": "2a0c9ce0-3112-4728-976e-47ddcd16a318",
        "filename": "quote.pdf",
        "content_type": "application/pdf",
        "content_disposition": "attachment",
        "content_id": null
      }
    ]
  }
}
```

The payload is metadata only. No body, no headers, no file bytes. This is
deliberate: large attachments would break serverless request limits.

## Fetch the content

```bash
curl -s https://api.resend.com/emails/receiving/$EMAIL_ID \
  -H "Authorization: Bearer $RESEND_API_KEY"
```

The response includes:

- `html` and `text`
- `headers` (use these for loop guards: `Auto-Submitted`, `Precedence`,
  `List-Id`, `X-Auto-Response-Suppress`, `Return-Path`)
- `message_id` (needed for `In-Reply-To`)
- `authentication` with `spf`, `dkim`, `dmarc` results computed by the receiving
  server, so they cannot be forged by the sender
- `received_for` for forwarded mail

Inline images arrive as `data:` URIs by default. Request `?html_format=cid` to
get `cid:` references instead, then match them to attachments by `content_id`.
Very large HTML is always returned as `cid:` regardless of what you asked; check
the `html_format` field instead of assuming.

## Attachments

```bash
curl -s https://api.resend.com/emails/receiving/$EMAIL_ID/attachments
curl -s https://api.resend.com/emails/receiving/$EMAIL_ID/attachments/$ATTACHMENT_ID
```

The download endpoint returns a temporary URL. Fetch it right away; do not store
the URL as a permanent link. Validate `content_type` and filename before writing
to disk, and never execute or serve an uploaded file from the same origin as your
app.

## Signature verification

Headers `svix-id`, `svix-timestamp`, `svix-signature`, secret starting
`whsec_`. Algorithm:

1. Strip the `whsec_` prefix and base64 decode the rest to get the key.
2. Build `signed = svix-id + "." + svix-timestamp + "." + raw_body`.
3. Compute HMAC-SHA256 with the key.
4. Compare against each space separated `v1,<sig>` value in `svix-signature`,
   in constant time.
5. Reject if `svix-timestamp` is older than about five minutes.

Use the raw body bytes. Frameworks that parse and re-serialize JSON break the
signature, which is the most common false "invalid webhook" bug.

A forged request should get 400. A valid one should get 200. Test both before
connecting a real domain.

## Retries and ordering

- Non-2xx or a timeout means the event is retried. Assume at least one duplicate
  delivery and dedupe on `email_id`.
- Events can arrive out of order. Do not depend on `email.sent` arriving before
  `email.delivered`.
- Keep the handler fast. Do slow work in a queue.

## Forwarding

Forwarding is a send with the original attachments and a body that says it was
forwarded. There is no magic header that preserves the original thread across
mailboxes, so a forwarded message starts a new thread unless you copy the
original `References` and `In-Reply-To` headers yourself.

## Quota reminder

Received messages count as emails against the daily and monthly quota, exactly
like sent ones. A busy support address on a free plan can exhaust 100/day with
inbound traffic alone.
