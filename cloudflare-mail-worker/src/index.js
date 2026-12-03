import PostalMime from "postal-mime";

const LINK_RE =
  /https?:\/\/(?:click\.discord\.com\/[^\s"'<>]+|discord(?:app)?\.com\/verify[^\s"'<>]+)/i;
const MAX_BODY = 200_000;
const TTL_SECONDS = 900;

const LANDING_HTML = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>The Tennants</title>
<style>
  :root { color-scheme: dark; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; font: 16px/1.6 system-ui, sans-serif; background: #0b0c10; color: #e8e8ea; }
  main { max-width: 34rem; padding: 2rem; }
  h1 { font-size: 1.6rem; margin: 0 0 .5rem; letter-spacing: -.02em; }
  p { margin: 0; color: #a7a9b4; }
  code { color: #e8e8ea; }
</style>
</head>
<body><main><h1>The Tennants</h1><p>A small independent project. Reach us at <code>hello@the-tennants.com</code>.</p></main></body>
</html>`;

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
    },
  });
}

function normalizeAddress(value) {
  return String(value || "").trim().toLowerCase();
}

function allowedDomains(env) {
  return String(env.MAIL_DOMAINS || "")
    .split(",")
    .map((item) => item.trim().toLowerCase().replace(/^@/, ""))
    .filter(Boolean);
}

function addressAllowed(address, env) {
  const domains = allowedDomains(env);
  if (!domains.length) return true;
  const domain = address.split("@")[1] || "";
  return domains.includes(domain);
}

function extractLink(...blobs) {
  for (const blob of blobs) {
    const match = LINK_RE.exec(String(blob || ""));
    if (match) {
      return match[0].replace(/&amp;/g, "&").replace(/[.,;)]+$/, "");
    }
  }
  return "";
}

function authorized(request, env) {
  if (!env.MAIL_API_KEY) return false;
  const auth = request.headers.get("authorization") || "";
  const key = auth.toLowerCase().startsWith("bearer ")
    ? auth.slice(7).trim()
    : (request.headers.get("x-api-key") || "").trim();
  return key === env.MAIL_API_KEY;
}

export default {
  async email(message, env) {
    const to = normalizeAddress(message.to);
    if (!addressAllowed(to, env)) return;

    const raw = await new Response(message.raw).arrayBuffer();
    const parsed = await PostalMime.parse(raw);
    const link = extractLink(parsed.text, parsed.html, parsed.subject);

    const record = {
      id: crypto.randomUUID(),
      address: to,
      from: parsed.from?.address || message.from || "",
      subject: parsed.subject || "",
      text: String(parsed.text || "").slice(0, MAX_BODY),
      html: String(parsed.html || "").slice(0, MAX_BODY),
      verificationLink: link,
      receivedAt: new Date().toISOString(),
    };

    // Keep an earlier verification mail if a later non-link mail arrives.
    if (!link) {
      const existing = await env.MAIL_KV.get(`inbox:${to}`);
      if (existing) {
        try {
          if (JSON.parse(existing).verificationLink) return;
        } catch {
          // overwrite malformed records
        }
      }
    }

    await env.MAIL_KV.put(`inbox:${to}`, JSON.stringify(record), {
      expirationTtl: TTL_SECONDS,
    });
  },

  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/") {
      return new Response(LANDING_HTML, {
        headers: {
          "content-type": "text/html; charset=utf-8",
          "cache-control": "public, max-age=3600",
        },
      });
    }

    if (url.pathname === "/health") {
      return json({ ok: true, service: "luna-own-mail" });
    }

    if (url.pathname !== "/inbox") {
      return json({ error: "not found" }, 404);
    }

    if (!authorized(request, env)) {
      return json({ error: "unauthorized" }, 401);
    }

    const address = normalizeAddress(url.searchParams.get("address"));
    if (!address.includes("@")) {
      return json({ error: "address required" }, 400);
    }
    if (!addressAllowed(address, env)) {
      return json({ error: "domain not allowed" }, 403);
    }

    if (request.method === "GET") {
      const raw = await env.MAIL_KV.get(`inbox:${address}`);
      if (!raw) return json({ hasMessage: false });
      try {
        return json({ hasMessage: true, message: JSON.parse(raw) });
      } catch {
        return json({ hasMessage: false });
      }
    }

    if (request.method === "DELETE") {
      await env.MAIL_KV.delete(`inbox:${address}`);
      return json({ ok: true });
    }

    return json({ error: "method not allowed" }, 405);
  },
};
