import { isEntityResultPath } from "./mcp-paths";
import { entityMcpUpstreamUrl } from "./mcp-proxy";

const privateHeaders = {
  "cache-control": "private, no-store",
  "referrer-policy": "no-referrer",
  "x-accel-buffering": "no",
  "x-content-type-options": "nosniff",
};

export async function proxyEntityResult(request: Request): Promise<Response> {
  const { origin, pathname, searchParams } = new URL(request.url);
  const ticket = searchParams.get("ticket") ?? "";
  const signature = searchParams.get("sig") ?? "";
  if (
    !isEntityResultPath(pathname) ||
    !["GET", "HEAD"].includes(request.method) ||
    searchParams.size !== 2 ||
    !/^[A-Za-z0-9_-]{43}$/.test(ticket) ||
    !/^[0-9a-f]{64}$/.test(signature)
  ) {
    return new Response(null, { status: 404, headers: privateHeaders });
  }

  // Never forward the public query string, cookies or caller-supplied internal headers.
  const upstream = new URL(entityMcpUpstreamUrl(origin));
  upstream.pathname = pathname;
  upstream.search = "";
  const headers = new Headers({
    "x-refraq-download-ticket": ticket,
    "x-refraq-download-signature": signature,
    "accept-encoding": "identity",
  });
  for (const key of ["range", "if-range"]) {
    const value = request.headers.get(key);
    if (value) headers.set(key, value);
  }
  try {
    const response = await fetch(upstream, {
      method: request.method,
      headers,
      cache: "no-store",
      redirect: "error",
      signal: request.signal,
    });
    const out = new Headers(privateHeaders);
    for (const key of ["accept-ranges", "content-range", "etag", "last-modified", "content-type", "content-disposition", "content-length"]) {
      const value = response.headers.get(key);
      if (value) out.set(key, value);
    }
    return new Response(response.body, { status: response.status, headers: out });
  } catch {
    return new Response(null, { status: 502, headers: privateHeaders });
  }
}
