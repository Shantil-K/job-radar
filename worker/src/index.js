// Fetches Indian government careers pages from a Cloudflare data centre near
// Mumbai (see placement in cloudflare.config.ts). These sites refuse
// connections from GitHub's US servers. Only allow-listed hosts are fetched,
// and every request must carry the shared token, so this is not an open proxy.

const ALLOWED_HOSTS = new Set([
  "www.drdo.gov.in",
  "drdo.gov.in",
  "careers.bhel.in",
  "careers.ntpc.co.in",
  "ongcindia.com",
  "www.ongcindia.com",
]);

const BROWSER_HEADERS = {
  "User-Agent":
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
  Accept: "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
  "Accept-Language": "en-IN,en;q=0.9",
};

export default {
  async fetch(request, env) {
    if (!env.TOKEN || request.headers.get("x-token") !== env.TOKEN) {
      return new Response("forbidden", { status: 403 });
    }
    const url = new URL(request.url);

    if (url.pathname === "/trace") {
      // Where this Worker's outbound requests come from (colo, country, IP).
      const r = await fetch("https://www.cloudflare.com/cdn-cgi/trace");
      return new Response(await r.text(), { headers: { "content-type": "text/plain" } });
    }

    if (url.pathname === "/fetch") {
      const target = url.searchParams.get("url") || "";
      let t;
      try {
        t = new URL(target);
      } catch {
        return new Response("bad url", { status: 400 });
      }
      if (t.protocol !== "https:" && t.protocol !== "http:") {
        return new Response("bad scheme", { status: 400 });
      }
      if (!ALLOWED_HOSTS.has(t.hostname)) {
        return new Response("host not allowed", { status: 403 });
      }
      try {
        const upstream = await fetch(t.toString(), { headers: BROWSER_HEADERS, redirect: "follow" });
        return new Response(upstream.body, {
          status: upstream.status,
          headers: {
            "content-type": upstream.headers.get("content-type") || "text/html",
            "x-upstream-status": String(upstream.status),
          },
        });
      } catch (e) {
        return new Response(`upstream error: ${e}`, { status: 502 });
      }
    }

    return new Response("not found", { status: 404 });
  },
};
