# Luna own-mail Worker

Receives Discord verification mail on your own domain, stores the message in KV, and exposes an authenticated endpoint the automation polls.

## Deploy

```powershell
cd cloudflare-mail-worker
npm install
npx wrangler login
npx wrangler kv namespace create MAIL_KV
```

Paste the returned namespace id into `wrangler.toml`, set `MAIL_DOMAINS` to your domain(s), then:

```powershell
npx wrangler secret put MAIL_API_KEY   # long random string
npx wrangler deploy
```

## Route mail to the Worker

Cloudflare dashboard → your zone → **Email** → **Email Routing**:

1. Enable Email Routing (adds the MX/SPF records).
2. Verify the destination mailbox if you also want forwarding.
3. **Catch-all** → *Send to a Worker* → `luna-own-mail`.

The catch-all is what makes every `random@yourdomain` address valid without creating anything.

## DNS

- MX → Cloudflare Email Routing (automatic).
- SPF: `v=spf1 include:_spf.mx.cloudflare.net ~all`.
- Add DKIM/DMARC. DMARC at minimum: `v=DMARC1; p=none; rua=mailto:dmarc@yourdomain`.
- Put a simple page on the domain; avoid "temp mail" in the name.

## API

All `/inbox` calls need `Authorization: Bearer $MAIL_API_KEY` (or `X-API-KEY`).

```http
GET /inbox?address=abc@yourdomain
DELETE /inbox?address=abc@yourdomain
GET /health
```

Records expire after 15 minutes. Only the latest message is kept, and an existing verification link is not overwritten by later non-link mail.

## App / CI env

```
LUNA_OWN_MAIL_BASE_URL=https://luna-own-mail.<subdomain>.workers.dev
LUNA_OWN_MAIL_API_KEY=<the secret>
LUNA_OWN_MAIL_DOMAINS=yourdomain.com,otherdomain.com
```

Prefer a custom route (`mail.yourdomain.com`) over `workers.dev` so the endpoint is on the same domain family.
