---
name: resend-email
description: "Use when setting up user email or auto-replies with Resend."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [email, resend, transactional-email, inbound, autoreply, webhooks, dns]
    related_skills: [web-hosting]
---

# Email for Users and Auto-Replies with Resend

## Overview

Resend is an email API. It sends mail from a domain you own, and it can receive
mail at that domain and notify your server with a webhook. That covers two jobs
most products actually need:

1. **Email for users.** Every user gets an address on your domain that they can
   reply to, and you send them transactional mail (welcome, verify, reset,
   receipt, notification).
2. **Auto-reply.** An inbound message arrives, your webhook reads it, and your
   app answers in the same thread, either with a fixed message or model output.

Do not build a mail server for this. SMTP deliverability, DKIM rotation, and
spam filtering are a full time job. Use the API and spend your time on the
product.

## When to Use

- Adding signup, verification, password reset, or notification email.
- Giving each user or team an address like `user@mail.example.com`.
- Building a support or contact inbox that answers automatically.
- Wiring an inbound email into an agent, a ticket system, or a database.

Do not use for: cold outreach, scraping inboxes, or bulk mail to people who did
not opt in. Resend's terms forbid unsolicited bulk mail, and a high bounce rate
pauses the whole account.

## Facts to design against

Verified against `resend.com/docs` in November 2026. Re-check pricing and limits
before quoting them to a user.

| Item | Value |
|---|---|
| Free plan | 3,000 emails/month, 100/day (UTC calendar day) |
| Paid entry | Pro $20/mo, 50,000 emails, overage about $0.90 per 1,000 |
| Domains | 3 free, 10 on Pro, 1,000 on Scale |
| Inboxes | 3 included on every plan, about $1/inbox/month after that on paid plans |
| Rate limit | 10 requests/second per team, shared across all API keys |
| Batch | up to 100 emails per API call |
| Recipients | up to 50 addresses in `to` |
| Attachments | 40 MB per email after base64 |
| Quota rule | **received emails count against the same quota as sent ones** |
| Health rule | bounce rate must stay under 4% or sending is paused |

Two consequences that surprise people:

- An inbound-heavy product pays the same quota for receiving as for sending.
  On the free plan, 100 inbound messages in a day is the ceiling.
- The rate limit is per team, not per key. Two services sharing one account
  share the same 10 requests per second.

## Step 1: verify a sending domain

```bash
curl -s https://api.resend.com/domains \
  -H "Authorization: Bearer $RESEND_API_KEY"
```

Add the domain in the dashboard (or with the API), then copy the DNS records
Resend shows into your DNS host:

- One or more **DKIM** records, usually `TXT` or `CNAME`.
- One **SPF** record for the sending subdomain, a `TXT` with
  `v=spf1 include:...`.
- Optionally a custom Return-Path `CNAME`.

Rules that prevent a failed verification:

- Do not proxy these records. A proxied CNAME on Cloudflare breaks verification.
- Copy values exactly. One wrong character fails silently until you read the
  domain status.
- Send from a subdomain such as `mail.example.com` or `notifications.example.com`
  so a deliverability problem never touches your root domain's reputation. If
  you verify only the subdomain, the `from` address must be at that subdomain,
  otherwise the API returns a 403 domain mismatch.
- Add **DMARC** after verification. Start with `v=DMARC1; p=none; rua=mailto:...`
  and only tighten to `quarantine` once reports are clean.

Verification is usually done within 15 minutes, but DNS can take up to 72 hours.
`https://dns.email/` shows what the world actually sees, which is the only view
that matters. If it stalls, use Restart verification once instead of adding the
domain again.

## Step 2: give users an address

Resend has two different receiving products. Pick deliberately.

| | Inboxes | Receiving webhooks |
|---|---|---|
| What it is | hosted mailbox on your domain | inbound messages delivered to your endpoint |
| Storage and threads | Resend stores and threads them | your app stores them |
| Use when | humans or an agent read and reply in a UI | you only need to react programmatically |
| Limits | 3 included, about $1/month each after | same quota as sending |

Create an inbox in the dashboard, or:

```bash
curl -s -X POST https://api.resend.com/inboxes \
  -H "Authorization: Bearer $RESEND_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"address":"support@mail.example.com"}'
```

An inbox address needs the domain to have receiving enabled: an `MX` record
pointing at Resend's inbound host. Always copy the MX value from your own domain
page, because it varies by region.

If the root domain already has MX records for a real mail service, put Resend's
MX on a subdomain such as `inbound.example.com`. Mail is delivered to the MX
with the lowest priority, so two providers on one name split traffic
unpredictably.

Address allocation pattern for a product: `support@`, `billing@`, `no-reply@`
for shared addresses, and `u-<id>@` or `<slug>@mail.example.com` per user when
each user needs a reply address. Treat the address as a routing key in your
database, not as a separate mailbox per user, unless the user really needs a
threaded inbox.

## Step 3: send mail to users

```bash
curl -s -X POST https://api.resend.com/emails \
  -H "Authorization: Bearer $RESEND_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "from": "Acme <hello@mail.example.com>",
    "to": ["user@example.net"],
    "subject": "Confirm your address",
    "html": "<p>Click <a href=\"https://example.com/confirm?t=abc\">here</a>.</p>",
    "text": "Confirm: https://example.com/confirm?t=abc",
    "reply_to": "support@mail.example.com"
  }'
```

Response is `{"id": "..."}`. That id is what webhooks later reference.

Rules:

- **Idempotency key per logical send**, not per attempt. Send
  `Idempotency-Key: verify-user-42` as a header so a retry after a timeout does
  not create a second email. Keys expire after 24 hours and are limited to 256
  characters.
- Always send both `html` and `text`. If you omit `text`, Resend derives it from
  the HTML, which is usually fine but not always readable.
- Set `reply_to` when replies should reach a monitored inbox.
- Use the batch endpoint for more than a handful of messages. 100 per call, one
  request against the rate limit.
- Use Resend's test addresses rather than fake ones: `delivered@resend.dev`,
  `bounced@resend.dev`, `complained@resend.dev`. Fake addresses count against
  the bounce rate.
- Check `ratelimit-remaining` and `x-resend-daily-quota` headers and back off on
  429 instead of retrying in a tight loop.

Transactional templates: a published template can be sent with a `template`
object holding `id` and `variables`. You cannot send `html`, `text`, or `react`
in the same call. `from`, `subject`, and `reply_to` in the payload override the
template defaults.

## Step 4: auto-reply to inbound mail

The flow:

```
sender -> MX at Resend -> email.received webhook -> your endpoint
       -> GET /emails/receiving/{id}  (body, headers, attachments)
       -> POST /emails  (reply with In-Reply-To)
```

### 4a. Receive the event

Register a webhook for the `email.received` event pointing at a `POST` route.
The payload carries metadata only:

```json
{
  "type": "email.received",
  "created_at": "2026-02-22T23:41:12.126Z",
  "data": {
    "email_id": "56761188-7520-42d8-8898-ff6fc54ce618",
    "message_id": "<111-222-333@email.example.com>",
    "from": "person@example.net",
    "to": ["support@mail.example.com"],
    "subject": "Pricing question",
    "attachments": [{"id": "...", "filename": "q.pdf", "content_type": "application/pdf"}]
  }
}
```

No body, no headers. Fetch them:

```bash
curl -s https://api.resend.com/emails/receiving/$EMAIL_ID \
  -H "Authorization: Bearer $RESEND_API_KEY"
```

That response has `html`, `text`, `headers`, `message_id`, and an
`authentication` object with SPF, DKIM, and DMARC results computed by the
receiving server. Use it: a `dmarc: fail` message is spoofed and should not get
an automatic reply.

### 4b. Verify the webhook signature

Resend signs webhooks with Svix. Never skip this: the endpoint is public and
anyone can POST to it.

- Headers: `svix-id`, `svix-timestamp`, `svix-signature`.
- Signed content: `"{svix-id}.{svix-timestamp}.{raw body}"`.
- Secret: base64, usually prefixed `whsec_`.
- Signature header holds one or more space separated values, each `v1,<base64>`.
- Use the **raw** request body. Parsing JSON and re-serializing breaks the
  signature.
- Reject timestamps older than a few minutes to stop replays.

`scripts/autoreply_webhook.py` implements this with the standard library only.

### 4c. Reply in the same thread

```json
{
  "from": "Acme Support <support@mail.example.com>",
  "to": ["person@example.net"],
  "subject": "Re: Pricing question",
  "html": "<p>Thanks, here is the answer.</p>",
  "headers": {
    "In-Reply-To": "<111-222-333@email.example.com>",
    "References": "<111-222-333@email.example.com>",
    "Auto-Submitted": "auto-replied"
  }
}
```

- `In-Reply-To` is the received `message_id`, angle brackets included.
- `References` accumulates every message id in the thread, space separated.
  Needed for the second and later replies.
- Subject starts with `Re: ` so clients group it.
- `Auto-Submitted: auto-replied` marks the message as automatic, per RFC 3834.
  It is the standard signal that stops two autoresponders from talking forever.

### 4d. Do not create a mail loop

An auto-reply that answers everything will eventually answer another auto-reply,
and the two accounts ping-pong until a quota or a human stops it. Skip the reply
when any of these is true:

- `From` is on your own domain, or equals the address you are replying from.
- Headers contain `Auto-Submitted` with any value other than `no`.
- Headers contain `Precedence: bulk`, `list`, or `junk`, or a `List-Id`.
- Headers contain `X-Auto-Response-Suppress`.
- Sender local part is `no-reply`, `noreply`, `do-not-reply`, `mailer-daemon`,
  `postmaster`, or `bounce`.
- The subject already starts with `Re:` or looks like an auto-reply.
- The envelope return path is empty, which marks a bounce.
- `authentication.dmarc` is `fail`.
- You already replied to this sender in the last N hours. Store
  `(sender, last_replied_at)` and enforce a window, 24 hours is a sane default.
- You already processed this `email_id`. Store it before sending, so a webhook
  retry cannot double-send.

### 4e. Respond fast, work async

Webhook senders retry on non-2xx and on timeouts. A handler that does model
inference inline will time out and get the same message again. Correct shape:

1. Verify the signature.
2. Insert `email_id` into a processed table. If the insert collides, return 200
   and stop.
3. Enqueue the job.
4. Return 200 immediately.

A worker then fetches the content, applies the loop guards, generates the answer,
and sends it. If the worker fails, retry with backoff, not by letting the webhook
fire again.

## Common Pitfalls

1. **Sending from an unverified domain.** 403 domain mismatch. Check the `from`
   field against the verified domains list, not against what you think you
   verified.
2. **Verifying a root domain but sending from a subdomain, or the reverse.**
   Each name is verified independently.
3. **Proxied DNS records.** Cloudflare's orange cloud on DKIM or Return-Path
   records breaks verification.
4. **No MX record on the receiving domain.** Resend accepts the domain for
   sending, receives nothing, and the webhook never fires.
5. **Two MX records with the same priority.** Delivery becomes random between
   two providers. Use a subdomain for Resend receiving.
6. **Expecting the body in the webhook.** It is not there. Fetch it by
   `email_id`; also the reason large attachments work.
7. **Verifying the signature against a parsed body.** Must be the raw bytes.
8. **Replying without `In-Reply-To`.** The reply creates a new thread and looks
   like a form letter.
9. **No loop guard.** Two autoresponders can generate hundreds of emails before
   anyone notices, and inbound plus outbound both drain the quota.
10. **Ignoring the daily quota on the free plan.** 100 per day covers both
    directions and resets at midnight UTC, not 24 hours after first send.
11. **Retrying a send without an idempotency key.** Timeouts plus retries equal
    duplicate emails.
12. **Trusting a dashboard "sent" state.** Delivery is a separate event. Listen
    for `email.delivered`, `email.bounced`, and `email.complained` if delivery
    matters to the product.

## Verification Checklist

- [ ] `GET /domains` shows the sending domain as verified, not pending
- [ ] DMARC record published, starting at `p=none`
- [ ] `dig +short MX <receiving-domain>` returns Resend's host
- [ ] a real send returns an `id`, and `/emails/{id}` shows `last_event` moving
      to `delivered`
- [ ] an inbound test message appears in the dashboard Receiving tab
- [ ] the webhook returns 200 to a signed test payload and 400 to a forged one
- [ ] the auto-reply lands in the same thread in a normal mail client
- [ ] a message from `no-reply@`, a `List-Id` message, and your own address each
      produce no reply
- [ ] `ratelimit-remaining` is respected and 429 is handled with backoff

## References

- `references/domains-and-dns.md`: records, subdomain strategy, DMARC, verification.
- `references/sending.md`: send API, batch, idempotency, test addresses, events.
- `references/inbound.md`: receiving setup, webhook payload, content fetch,
  attachments, threads.
- `references/autoreply-design.md`: loop prevention, dedupe, throttling, queueing.
- `scripts/autoreply_webhook.py`: runnable signed webhook with loop guards and
  Resend reply, stdlib only.
