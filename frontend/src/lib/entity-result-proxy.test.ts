import { afterEach, describe, expect, it, vi } from "vitest";

import { proxyEntityResult } from "./entity-result-proxy";

const path = "/mcp/entity/results/eq_" + "a".repeat(32);
const ticket = "t".repeat(43);
const sig = "f".repeat(64);
const base = "https://example.org" + path;
const url = base + "?ticket=" + ticket + "&sig=" + sig;

describe("signed Entity download", () => {
  afterEach(() => { vi.unstubAllGlobals(); });

  it("streams a range and sends only the ticket and download headers upstream", async () => {
    const mock = vi.fn(async (_url: URL, _init: RequestInit) =>
      new Response(new Uint8Array([8, 9]), {
        status: 206,
        headers: { "content-range": "bytes 8-9/20", etag: '"hash"', "set-cookie": "unsafe=1" },
      }),
    );
    vi.stubGlobal("fetch", mock);
    const response = await proxyEntityResult(new Request(url, {
      headers: {
        authorization: "Bearer not-for-upstream",
        cookie: "refraq_sid=ignored",
        "x-refraq-download-signature": "spoof",
        range: "bytes=8-9",
        "if-range": '"hash"',
      },
    }));
    const [target, init] = mock.mock.calls[0];
    expect(target.pathname).toBe(path);
    expect(target.search).toBe("");
    const headers = new Headers(init.headers);
    expect(headers.has("authorization")).toBe(false);
    expect(headers.has("cookie")).toBe(false);
    expect(headers.get("range")).toBe("bytes=8-9");
    expect(headers.get("if-range")).toBe('"hash"');
    expect(headers.get("x-refraq-download-ticket")).toBe(ticket);
    expect(headers.get("x-refraq-download-signature")).toBe(sig);
    expect(init.redirect).toBe("error");
    expect(response.status).toBe(206);
    expect(response.headers.get("cache-control")).toContain("no-store");
    expect(response.headers.has("set-cookie")).toBe(false);
    expect(response.headers.get("content-range")).toBe("bytes 8-9/20");
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(new Uint8Array([8, 9]));
  });

  it("refuses malformed and duplicate parameters before contacting the service", async () => {
    const mock = vi.fn();
    vi.stubGlobal("fetch", mock);
    for (const bad of [base, url + "&ticket=another", url.replace(sig, "bad"), url.replace(path, "/readyz")]) {
      expect((await proxyEntityResult(new Request(bad))).status).toBe(404);
    }
    expect(mock).not.toHaveBeenCalled();
  });
});
