import { expect, it } from "vitest";
import { draftError, identityChanges, siteTodos, transportPatch, validBrokers, validOrigin, type Site, type SiteCheck } from "./setupModel";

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
  const site: Site = { connector_version: "fixture", revision: 1, configured: false, bootstrap_servers: "one:9093",
    identities: { kafka: { ca: true, client: false } }, credential_store: "unknown", runtime_online: false };
  const addresses = { bootstrap_servers: "two:9093", connect_origin: "" };
  expect(draftError(site, addresses, {})).toBe("problems.MIRROR_REPLACE_IDENTITY");
  expect(draftError(site, addresses, { kafka: { ca: "pending" } })).toBe("cdc.chooseValidPem");
  expect(draftError(site, addresses, { kafka: { ca_id: "ca" } })).toBeUndefined();
  expect(draftError(site, { ...addresses, bootstrap_servers: "one:9093" }, { connect: { ca_id: "ca" } }))
    .toBe("mirrorGuide.pairRequired");
});

it("separates CA rotation from full identity replacement", () => {
  expect(identityChanges({ connect: { rotate: "ca", ca_id: "new" }, history: null })).toEqual({
    identities: { history: null }, rotate_ca: { connect: { ca_id: "new" } },
  });
});

it("lists every blocking site check and folds an offline credential directory into the capture process", () => {
  const site: Site = { connector_version: "fixture", revision: 1, configured: false,
    identities: {}, credential_store: "unknown", runtime_online: false, runtime_reason: "never_seen" };
  expect(siteTodos(site).map(item => item.key)).toEqual(["runtime"]);
  const report: SiteCheck = {
    ready: false, kafka: true, connect: true, cluster: true, credential_store: "unknown",
    runtime: false, storage: false, plugins: { postgresql: true },
    runtime_reason: "stale", storage_reason: "not_provisioned",
  };
  expect(siteTodos(site, report).map(item => item.key)).toEqual(["runtime", "storage"]);
  expect(siteTodos(site, report)[0].title).toBe("cdc.runtime.stale.title");
  expect(siteTodos({ ...site, runtime_online: true, credential_store: "fail" }, {
    ...report, runtime: true, storage: true, credential_store: "fail",
  }).map(item => item.key)).toEqual(["credential_store"]);
});

it("lists Refraq services before Kafka and Connect, and names the measured cause", () => {
  const site: Site = { connector_version: "fixture", revision: 1, configured: false,
    identities: {}, credential_store: "unknown", runtime_online: false, runtime_reason: "stale" };
  const report: SiteCheck = {
    ready: false, kafka: false, connect: false, cluster: false, credential_store: "unknown",
    runtime: false, storage: true, plugins: { postgresql: true }, runtime_reason: "stale",
    causes: {
      kafka: { code: "permission_denied", missing: ["topic", "group"], topic_prefix: "refraq_",
        group_prefix: "refraq-", principal: "CN=fixture" },
      connect: { code: "connector_paths_denied", paths: ["status", "config", "offsets"], status: 403 },
    },
  };
  const items = siteTodos(site, report);
  expect(items.map(item => item.key)).toEqual(["runtime", "kafka", "connect"]);
  expect(items[1]).toMatchObject({
    owner: "deployer", title: "cdc.cause.kafka.permission_denied.title",
    params: { missing: "cdc.cause.kafka.missing.both", principal: "CN=fixture" },
  });
  expect(items[2]).toMatchObject({
    owner: "deployer", title: "cdc.cause.connect.connector_paths_denied.title",
    params: { status: "403", paths: "status|config|offsets" },
  });
});
