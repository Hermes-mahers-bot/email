# Auto-Reply Design

An auto-reply is three things at once: a webhook handler, a mail-loop hazard,
and a quota consumer. Design all three before writing code.

## Architecture

```
webhook POST
  verify signature            -> 400 on failure
  dedupe email_id (insert)    -> 200 and stop if already seen
  enqueue job                 -> 200 immediately
worker
  fetch content
  apply loop guards           -> skip, no send
  rate limit per sender       -> skip if replied recently
  render answer
  POST /emails with In-Reply-To + Auto-Submitted
  store result
```

The handler returns before doing slow work. Model calls, PDF parsing, and
database writes belong in the worker. A webhook that takes 30 seconds will be
retried and you will answer twice.

## Loop guards

A mailbox that answers everything will answer another autoresponder. The two
then exchange messages until a quota, a rate limit, or a human stops it. Cheap
guards prevent all of it.

| Signal | Where | Action |
|---|---|---|
| `From` on your own domain | payload | skip |
| `Auto-Submitted` header, value != `no` | fetched headers | skip |
| `Precedence: bulk`, `list`, `junk` | fetched headers | skip |
| `List-Id` present | fetched headers | skip |
| `X-Auto-Response-Suppress` present | fetched headers | skip |
| local part `no-reply`, `noreply`, `do-not-reply`, `mailer-daemon`, `postmaster`, `bounce` | payload `from` | skip |
| subject starts with `Re:` or `Automatic reply` | payload | skip |
| empty envelope return path | fetched headers | skip |
| `authentication.dmarc == fail` | fetched content | skip |
| replied to this sender within the window | your database | skip |

Even with all of these, keep a per-sender window (24 hours) and a per-thread
cap (one automatic reply). Two well-behaved systems can still loop through
aliases that hide the original sender.

## Dedupe

Store `email_id` with a unique constraint and insert it before sending:

```sql
CREATE TABLE handled (
  email_id TEXT PRIMARY KEY,
  sender TEXT NOT NULL,
  replied_at TEXT NOT NULL
);
```

If the insert conflicts, the event is a duplicate: return 200 and do nothing.
Doing the insert first also means a crash after a successful send cannot produce
a second reply on retry. That trade, occasionally missing a reply instead of
duplicating one, is the right direction for automated mail.

## Threading

- `In-Reply-To: <received message_id>`
- `References: <every message id in the thread, space separated>`
- `subject: "Re: " + original subject`, without doubling an existing `Re:`
- `Auto-Submitted: auto-replied`
- send from the same address that received the message, otherwise clients show
  a different sender and some spam filters object

A reply with no `In-Reply-To` is a new conversation, which reads like a form
letter and breaks ticket systems that rely on threading.

## Throttling and quota

- Free plan: 100 emails per UTC day, sent plus received. An auto-reply doubles
  the cost of every inbound message: one in, one out.
- Rate limit: 10 requests per second per team. A burst of inbound mail can hit
  it. Queue and pace sends instead of firing one request per event.
- Per sender: 1 automatic reply per 24 hours is a safe default.
- Per thread: 1 automatic reply total, unless a human is involved.
- On 429, read `retry-after` and requeue. Do not retry in a loop.

## Content

- Say it is automatic. A short line such as "This is an automated reply" plus a
  human contact path prevents frustration and satisfies expectations set by
  RFC 3834.
- Answer the common case, not everything. A fixed reply with a link to docs is
  better than a model that invents policy.
- If a model writes the reply, cap its length, strip HTML it invents, and never
  let it include prices, legal terms, or credentials that are not in a fixed
  template.
- Include the original subject or a ticket reference so the human can find the
  thread.

## Testing

1. Send a signed payload to the handler: expect 200 and one send.
2. Send the same payload again: expect 200 and no second send.
3. Send with a bad signature: expect 400.
4. Send from `no-reply@example.net`: expect no reply.
5. Send with `Auto-Submitted: auto-replied`: expect no reply.
6. Send with `List-Id`: expect no reply.
7. Send from your own domain: expect no reply.
8. Send twice from the same human within the window: expect one reply.
9. Point the send client at a mock API and assert the exact JSON, especially
   `In-Reply-To` and `Auto-Submitted`.

`scripts/autoreply_webhook.py` is a working reference implementation with all of
the guards above, a `--dry-run` mode, and a `--api-base` flag so the whole flow
can be tested against a local mock without a Resend account.
