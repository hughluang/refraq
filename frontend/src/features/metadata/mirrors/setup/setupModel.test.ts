import { expect, it } from "vitest";
import { draftError, transportPatch, validBrokers, validOrigin, type Site } from "./setupModel";

it("rejects invalid or credential-bearing addresses", () => {
  for (const address of ["https://connect.example:", "http://insecure", "https://user@host", "https://host/path",
    "https://host:65536", "https://" + "a".repeat(505)]) expect(validOrigin(address)).toBe(false);
  expect(validOrigin("https://connect.example:8083")).toBe(true);
  for (const broker of ["-:9093", "broker:0", "broker:65536", "a".repeat(4092) + ":9093"])
    expect(validBrokers(broker)).toBe(false);
});

it("copies only TLS material to Connect when requested", () => {
  const draft = { kafka: { ca_id: "ca", cert: "cert", key: "key", username: "sample", password: "sample" } };
  expect(transportPatch(draft, false)).toEqual(draft);
  expect(transportPatch({ ...draft, connect: {} }, true)).toEqual({
    ...draft, connect: { ca_id: "ca", cert: "cert", key: "key" },
  });
});

it("allows a partial site draft but never forwards stored credentials to a different endpoint", () => {
  const site: Site = { revision: 1, enabled: false, bootstrap_servers: "one:9093",
    identities: { kafka: { ca: true, client: false } }, agent: { paired: false, online: false }, runtime_online: false };
  const addresses = { bootstrap_servers: "two:9093", connect_origin: "" };
  expect(draftError(site, addresses, {})).toBe("problems.MIRROR_REPLACE_IDENTITY");
  expect(draftError(site, addresses, { kafka: { ca: "pending" } })).toBe("cdc.chooseValidPem");
  expect(draftError(site, addresses, { kafka: { ca_id: "ca" } })).toBeUndefined();
  expect(draftError(site, { ...addresses, bootstrap_servers: "one:9093" }, { connect: { ca_id: "ca" } }))
    .toBe("mirrorGuide.pairRequired");
});
