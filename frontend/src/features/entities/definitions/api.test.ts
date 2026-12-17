import { afterEach, describe, expect, it, vi } from "vitest";

import { previewEntityPublish, publishVersion } from "./api";

const publishPath = "/api/entities/ent_1/versions/v2/publish";

function captureRequests() {
  const requests: Request[] = [];
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    requests.push(new Request(new URL(url, "https://console.test"), init));
    return Response.json({});
  });
  return requests;
}

describe("entity publication requests", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it.each([false, true])("sends preserve_rows=%s as JSON", async (preserveRows) => {
    const requests = captureRequests();
    await publishVersion("ent_1", "v2", preserveRows);

    expect(requests).toHaveLength(1);
    const [request] = requests;
    expect(new URL(request.url).pathname).toBe(publishPath);
    expect(request.method).toBe("POST");
    expect(request.headers.get("Content-Type")).toBe("application/json");
    expect(await request.json()).toEqual({ preserve_rows: preserveRows });
  });

  it("keeps previews and retries without a selection bodyless", async () => {
    const requests = captureRequests();
    await previewEntityPublish("ent_1", "v2");
    await publishVersion("ent_1", "v2");

    expect(requests.map((request) => new URL(request.url).pathname)).toEqual([
      `${publishPath}/preview`,
      publishPath,
    ]);
    for (const request of requests) {
      expect(request.method).toBe("POST");
      expect(request.body).toBeNull();
      expect(request.headers.has("Content-Type")).toBe(false);
    }
  });
});
