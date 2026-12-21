import { expect, it } from "vitest";
import { transportPatch, validOrigin, validTransport } from "./setupModel";

it("rejects invalid or credential-bearing addresses", () => {
  for (const address of ["https://connect.example:", "http://insecure", "https://user@host", "https://host/path",
    "https://host:65536", "https://" + "a".repeat(505)]) expect(validOrigin(address)).toBe(false);
  expect(validOrigin("https://connect.example:8083")).toBe(true);
  for (const broker of ["-:9093", "broker:0", "broker:65536", "a".repeat(4092) + ":9093"])
    expect(validTransport({ bootstrap_servers: broker, connect_origin: "https://connect", connector_name: "a", topic_prefix: "b" })).toBe(false);
});

const transport = { bootstrap_servers: "broker:9093", connect_origin: "https://connect", connector_name: "a", topic_prefix: "b" };

it("copies only TLS material to Connect when requested", () => {
  const draft = { kafka: { ca_id: "ca", cert: "cert", key: "key", username: "sample", password: "sample" } };
  const saved = { identities: {} };
  expect(transportPatch(draft, false, saved, transport)).toEqual(draft);
  expect(transportPatch({ ...draft, connect: {} }, true, saved, transport)).toEqual({
    ...draft, connect: { ca_id: "ca", cert: "cert", key: "key" },
  });
});

it("clears old API credentials only when their endpoint changes", () => {
  const summary = { ca: true, client: true };
  const saved = { transport, identities: { api_connect: summary, api_kafka: summary } };
  expect(transportPatch({}, false, saved, transport)).toEqual({});
  expect(transportPatch({}, false, saved, { ...transport, connect_origin: "https://other" })).toEqual({ api_connect: null });
  expect(transportPatch({}, false, saved, { ...transport, bootstrap_servers: "other:9093" })).toEqual({ api_kafka: null });
});
