# Domains and DNS for Email

## The four records that matter

| Record | Purpose | Where |
|---|---|---|
| MX | where inbound mail is delivered | the receiving domain or subdomain |
| TXT SPF | which servers may send as this domain | sending domain |
| TXT or CNAME DKIM | cryptographic signature key | sending domain, one or more records |
| TXT DMARC | policy plus reporting address | `_dmarc.<domain>` |

A domain that only sends mail still needs SPF and DKIM, because receivers check
them for authenticity. Without them, mail lands in spam or is rejected outright
by strict providers.

## Subdomain strategy

Send from a subdomain, keep the root for humans:

- `mail.example.com` or `notifications.example.com` for product email.
- `example.com` untouched, so a bad campaign never poisons the reputation of
  the address your company actually uses.

Each name is verified independently. Verifying `mail.example.com` lets you send
from `anything@mail.example.com` but not from `anything@example.com`. A 403
"domain mismatch" is nearly always this.

For receiving, the MX record decides. If the root already has MX records for a
real mailbox, do not add a second MX at the same priority. Use
`inbound.example.com` for Resend receiving instead. Mail follows the lowest
priority number, and equal priorities make delivery random.

## Verification commands

```bash
dig +short MX mail.example.com
dig +short TXT mail.example.com          # SPF and DKIM
dig +short TXT _dmarc.example.com        # DMARC
dig +short CNAME resend._domainkey.mail.example.com
```

Then confirm with a public resolver view (`https://dns.email/` or a phone on
mobile data). The DNS host's own UI can cache a state that the internet does not
share.

Failure modes, in order of frequency:

1. A value was copied with a truncation or a missing quote.
2. The record was added as proxied, so the CNAME resolves through a CDN instead
   of returning the target.
3. Records were added to the root while the domain being verified is a
   subdomain.
4. Propagation is still running. Up to 72 hours is documented; 15 minutes is
   typical.
5. Someone added the domain twice and is looking at the stale entry.

## DMARC

Start permissive, then tighten:

```
v=DMARC1; p=none; rua=mailto:dmarc@example.com; adkim=r; aspf=r
```

- `p=none` collects reports without rejecting anything.
- Once the reports show only your own senders passing, move to
  `p=quarantine`, then `p=reject`.
- `rua` should be a mailbox you actually read, or omit it.
- A DMARC record on the root domain covers subdomains unless they publish their
  own.

## Multi-tenant sending

Two shapes, both supported:

- **One shared domain.** All customers send from `yourapp.com`, with the
  customer name in the From display name and `reply_to` set to their address.
  Simple, one verification, but your reputation is shared.
- **Customer-owned domains.** Each tenant adds their own domain, you create it
  through the API, and they add the DNS records. Isolated reputation, more
  onboarding friction.

Pick shared for a prototype, customer-owned when tenants send to their own
customers at volume.

## Key handling

- Keep the API key server-side only. Never in a browser bundle or a static site.
- Use a separate key per environment and name them so revocation is obvious.
- A leaked key can send as your domain, which is a reputational and legal
  problem, not just a billing one.
- Store the key in an environment file or secret manager, and read it at
  startup so a missing key fails loudly.
