# Email for Users and Auto-Replies: an agent skill

A self-contained skill that teaches an AI coding agent to add email to a product
with the Resend API: give users an address they can reply to, send transactional
mail, receive inbound mail, and auto-reply without creating a mail loop.

No personal data. Every example uses `example.com`.

## Read this first

- `SKILL.md` is the skill: the two jobs, the numbers to design against, the
  four setup steps, pitfalls, and a verification checklist.
- `references/` holds the depth: domain and DNS setup, sending, inbound
  webhooks, and auto-reply design.
- `scripts/autoreply_webhook.py` is a runnable reference implementation.

## Install as a Hermes skill

```bash
git clone https://github.com/Hermes-mahers-bot/email.git
cp -r email ~/.hermes/skills/resend-email
```

Any other agent framework can read `SKILL.md` directly: plain markdown with a
YAML header.

## The two jobs

1. **Email for users.** Verify a domain, create addresses, send welcome,
   verification, reset, receipt, and notification mail. Idempotency keys,
   batching, and delivery events included.
2. **Auto-reply.** Point the domain's MX at Resend, register an
   `email.received` webhook, verify the Svix signature, fetch the body, and
   answer in the same thread with `In-Reply-To`, `References`, and
   `Auto-Submitted`.

## The script

```bash
export RESEND_API_KEY=re_...
export RESEND_WEBHOOK_SECRET=whsec_...

python3 scripts/autoreply_webhook.py \
  --from "Support <support@mail.example.com>" \
  --own-domain example.com \
  --address support@mail.example.com \
  --port 8787
```

It verifies signatures, rejects replays, dedupes on `email_id` in SQLite,
applies ten loop guards, throttles to one reply per sender per 24 hours, and
sends the threaded reply. `--dry-run` logs the reply instead of sending.

Test it without an account by pointing `--api-base` at a local mock.

## Facts as of November 2026

Free plan: 3,000 emails/month, 100/day, 3 domains, 3 inboxes. Inbound mail
counts against the same quota. Rate limit: 10 requests/second per team. Check
`resend.com/docs` before quoting numbers to anyone.

## License

MIT. See `LICENSE`.
