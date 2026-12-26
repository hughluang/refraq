import { describe, expect, it } from "vitest";

import type { AccessLadder, AccessSummary } from "@/features/entities/definitions/accessTypes";
import {
  availableOperandKinds,
  formatMaskSample,
  openAccessWorkbench,
  parseRuleTree,
  ruleTreeMetrics,
  serializeRuleTree,
  summarizeRuleCompact,
  type RuleTreeNode,
} from "@/features/entities/definitions/accessWorkbench";
import { manualLiveSchedule, memoryAccessPort } from "./accessWorkbench.fixtures";

function makeSummary(overrides: Partial<AccessSummary> = {}): AccessSummary {
  return {
    entity_id: "ent_1",
    head_version_id: "ver_1",
    policy_revision: 1,
    views: {
      state: "ready",
      revision: 1,
      single_profile_views: 1,
      combinations: 1,
      combination_limit: 64,
      subjects_over_limit: 0,
      latest_job_id: null,
    },
    ladders: [
      {
        attribute_id: "att_email",
        attribute_name: "email",
        attribute_display_name: "Email",
        type: "string",
        value_type: "string",
        accepted_masks: ["clear", "partial", "email", "hash", "redact", "null"],
        operators: ["eq", "neq", "in", "not_in", "contains", "starts_with", "is_null", "is_not_null"],
        compatible_subject_attributes: [{ key: "team", name: "Team", value_type: "string", multi_value: false }],
        levels: [
          { key: "clear", mode: "clear" },
          { key: "masked", mode: { type: "email" } },
          { key: "hidden", mode: { type: "redact" } },
        ],
      },
      {
        attribute_id: "att_age",
        attribute_name: "age",
        attribute_display_name: "Age",
        type: "integer",
        value_type: "integer",
        accepted_masks: ["clear", "bucket", "redact", "null"],
        operators: ["eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "is_null", "is_not_null"],
        compatible_subject_attributes: [],
        levels: [
          { key: "clear", mode: "clear" },
          { key: "decade", mode: { type: "bucket", width: 10 } },
        ],
      },
    ],
    profiles: [
      {
        id: "prf_1",
        entity_id: "ent_1",
        key: "analyst",
        name: "Analyst",
        description: null,
        columns: [
          { attribute_id: "att_email", attribute_name: "email", level: "masked" },
          { attribute_id: "att_age", attribute_name: "age", level: "clear" },
        ],
        broken: false,
        broken_reasons: [],
      },
    ],
    grants: [
      {
        id: "grt_1",
        subject: { type: "user", id: "usr_ada", display_name: "Ada" },
        profile_id: "prf_1",
        row_rule: {
          and: [
            { gte: { attr: "att_age", value: 18 } },
            { not: { eq: { attr: "att_email", value: "blocked@example.com" } } },
          ],
        },
        actions: ["read"],
        status: "active",
        valid_until: null,
        locked: false,
        broken: false,
        broken_reasons: [],
        warnings: [],
      },
    ],
    restrictions: [],
    ...overrides,
  };
}

describe("accessWorkbench rule codec & mask samples", () => {
  it("round-trips nested AND/OR/NOT trees and computes leaf/depth metrics", () => {
    const raw = {
      and: [
        { gte: { attr: "att_age", value: 21 } },
        {
          or: [
            { contains: { attr: "att_email", value: "@acme.io" } },
            { not: { eq: { attr: "att_email", subject_attr: "team" } } },
          ],
        },
      ],
    };
    const parsed = parseRuleTree(raw);
    expect(parsed).not.toBeNull();
    const metrics = ruleTreeMetrics(parsed as RuleTreeNode);
    expect(metrics.leaves).toBe(3);
    expect(metrics.depth).toBe(4);
    expect(serializeRuleTree(parsed!)).toEqual(raw);
    expect(summarizeRuleCompact(parsed!, (k) => k, (id) => id, () => "string")).toContain("@acme.io");
  });

  it("derives available operand kinds from server-projected ladder capabilities", () => {
    const ladders = makeSummary().ladders;
    expect(availableOperandKinds(ladders[0], "eq")).toEqual(["value"]);
    expect(availableOperandKinds(ladders[0], "in")).toEqual(["value", "subject_attr"]);
    expect(availableOperandKinds(ladders[1], "gte")).toEqual(["value"]);
    const dateLadder: AccessLadder = {
      attribute_id: "att_dt",
      attribute_name: "created_at",
      attribute_display_name: "Created",
      type: "date",
      value_type: "date",
      operators: ["eq", "gte", "lte"],
      compatible_subject_attributes: [],
      levels: [{ key: "clear", mode: "clear" }],
    };
    expect(availableOperandKinds(dateLadder, "gte")).toEqual(["value", "rel_time"]);
  });

  it("formats deterministic mask samples for every mask mode", () => {
    const emailLadder = makeSummary().ladders[0];
    const ageLadder = makeSummary().ladders[1];
    expect(formatMaskSample(emailLadder, "clear")).toBe("ada@refraq.io");
    expect(formatMaskSample(emailLadder, { type: "email" })).toBe("a***@refraq.io");
    expect(
      formatMaskSample(emailLadder, { type: "partial", keep_first: 2, keep_last: 3 }, "13800138000"),
    ).toBe("13******000");
    expect(formatMaskSample(ageLadder, { type: "bucket", width: 10 }, "27")).toBe("20");
    expect(formatMaskSample(emailLadder, { type: "redact" })).toBe("[redacted]");
    expect(formatMaskSample(emailLadder, { type: "null" })).toBe("NULL");
  });
});

describe("openAccessWorkbench session", () => {
  it("keeps the retry action when reloading after a successful write fails", async () => {
    const port = memoryAccessPort(makeSummary());
    const session = openAccessWorkbench({ entityId: "ent_1", canPreviewRows: false, port, schedule: manualLiveSchedule() });
    await session.dispatch({ kind: "reload" });
    const error = new Error("Unavailable");
    port.failNext("loadSummary", error);
    const saved = await session.dispatch({
      kind: "toggle_grant_status", grant: session.snapshot().summary!.grants[0]!,
    });
    expect(saved).toBe(true);
    expect(session.snapshot()).toMatchObject({
      busyId: null, freshness: "stale", lastNotification: { type: "error", error, retry: "load" },
    });
    await session.dispatch({ kind: "reload" });
    expect(session.snapshot().freshness).toBe("current");
    expect(session.snapshot().summary?.grants[0].status).toBe("disabled");
    session.dispose();
  });

  it("saves 20 edits across three profiles together and keeps drafts during polling", async () => {
    const base = makeSummary();
    base.views.state = "pending";
    base.profiles = ["a", "b", "c"].map((id) => ({ ...base.profiles[0], id }));
    base.ladders.push(...Array.from({ length: 7 }, (_, i) => ({
      ...base.ladders[0], attribute_id: "field_" + i, attribute_name: "field_" + i,
    })));
    const port = memoryAccessPort(base);
    const schedule = manualLiveSchedule();
    const session = openAccessWorkbench({ entityId: "ent_1", canPreviewRows: false, port, schedule });
    const { dispatch, snapshot } = session;
    await dispatch({ kind: "reload" });
    for (let i = 0; i < 20; i++) {
      await dispatch({
        kind: "set_profile_cell", profileId: base.profiles[i % 3].id,
        attributeId: "field_" + Math.floor(i / 3), level: "clear",
      });
    }
    await schedule.tick();
    expect(snapshot().matrixChanges).toHaveLength(20);
    expect(port.commands).toHaveLength(0);
    const save = dispatch({ kind: "save_matrix" });
    expect(await dispatch({ kind: "save_matrix" })).toBe(false);
    expect(await save).toBe(true);
    expect(port.commands).toHaveLength(1);
    expect(snapshot().summary?.policy_revision).toBe(2);
    expect(snapshot().matrixChanges).toHaveLength(0);
    expect(snapshot().summary?.profiles.map((p) => p.columns.length)).toEqual([9, 9, 8]);
    const edit = { kind: "set_profile_cell", profileId: "a", attributeId: "att_email" } as const;
    await dispatch({ ...edit, level: "clear" });
    await dispatch({ ...edit, level: "hidden" });
    expect(snapshot().matrixChanges).toHaveLength(1);
    await dispatch({ ...edit, level: "masked" });
    expect(await dispatch({ kind: "save_matrix" })).toBe(false);
    await dispatch({ ...edit, level: "" });
    port.completeViews();
    await schedule.tick();
    expect(snapshot().matrixChanges[0].level).toBeNull();
    await dispatch({ kind: "discard_matrix" });
    expect(snapshot().matrixChanges).toHaveLength(0);
    expect(port.commands).toHaveLength(1);
    session.dispose();
  });

  it("retains the draft on a failed save and only retries the read after a failed refresh", async () => {
    const port = memoryAccessPort(makeSummary());
    const schedule = manualLiveSchedule();
    const session = openAccessWorkbench({ entityId: "ent_1", canPreviewRows: true, port, schedule });

    await session.dispatch({ kind: "reload" });
    expect(session.snapshot().summary?.profiles[0].columns[0].level).toBe("masked");

    await session.dispatch({
      kind: "set_profile_cell",
      profileId: "prf_1",
      attributeId: "att_email",
      level: "clear",
    });
    port.failNext("patchProfiles", new Error("Write rejected"));
    expect(await session.dispatch({ kind: "save_matrix" })).toBe(false);
    expect(session.snapshot().matrixChanges).toHaveLength(1);
    expect(session.snapshot().summary?.profiles[0].columns[0].level).toBe("masked");
    port.failNext("loadSummary", new Error("Read failed"));
    expect(await session.dispatch({ kind: "save_matrix" })).toBe(true);
    expect(session.snapshot()).toMatchObject({
      matrixChanges: [], freshness: "stale", lastNotification: { retry: "load" },
    });
    expect(session.snapshot().summary?.profiles[0].columns[0].level).toBe("clear");
    await session.dispatch({ kind: "reload" });
    expect(port.commands).toHaveLength(1);
    expect(session.snapshot().summary?.profiles[0].columns[0].level).toBe("clear");

    const grant = session.snapshot().summary!.grants[0];
    await session.dispatch({ kind: "toggle_grant_status", grant });
    expect(session.snapshot().summary?.grants[0].status).toBe("disabled");
    session.dispose();
  });

  it("polls while views.state is pending and stops when ready", async () => {
    let polls = 0;
    const base = makeSummary({
      views: {
        state: "pending",
        revision: 1,
        single_profile_views: 1,
        combinations: 1,
        combination_limit: 64,
        subjects_over_limit: 0,
        latest_job_id: "job_9",
      },
    });
    const port = memoryAccessPort(base);
    const origLoad = port.loadSummary;
    port.loadSummary = async (entityId) => {
      polls += 1;
      const res = await origLoad(entityId);
      if (polls >= 3) {
        return { ...res, views: { ...res.views, state: "ready" } };
      }
      return res;
    };

    const schedule = manualLiveSchedule();
    const session = openAccessWorkbench({ entityId: "ent_1", canPreviewRows: false, port, schedule });
    await session.dispatch({ kind: "reload" });
    expect(session.snapshot().summary?.views.state).toBe("pending");

    await schedule.tick();
    expect(session.snapshot().summary?.views.state).toBe("ready");
    expect(polls).toBe(3);
    session.dispose();
  });

  it("pins a user, narrows identities, and tracks cell __sources hover attribution", async () => {
    const port = memoryAccessPort(makeSummary(), {
      policy_revision: 1,
      effective_grants: [],
      schema: {
        entity: { table_name: "entity", writable: false, name: "Entity" },
        attributes: [{ name: "email", level: "masked", value_type: "string" }],
        withheld_field: null,
        business_key: null,
      },
      rows: {
        items: [{ row_id: 1, email: "a***@example.com", __sources: { email: ["grt_1"] } }],
        total: 1,
      },
      identities: [
        { type: "user", id: null, display_name: "Ada" },
        { type: "role", id: "role_op", display_name: "Operator" },
        { type: "group", id: "grp_1", display_name: "Analytics" },
      ],
    });
    const session = openAccessWorkbench({
      entityId: "ent_1",
      canPreviewRows: true,
      port,
      schedule: manualLiveSchedule(),
    });

    await session.dispatch({ kind: "reload" });
    await session.dispatch({
      kind: "pin_user",
      user: { type: "user", id: "usr_ada", display_name: "Ada" },
    });
    expect(session.snapshot().pin.kind).toBe("user");
    expect(session.snapshot().preview?.identities).toHaveLength(3);

    await session.dispatch({ kind: "set_narrow", narrow: { kind: "role", id: "role_op" } });
    expect(session.snapshot().pin).toMatchObject({
      kind: "user",
      narrow: { kind: "role", id: "role_op" },
    });

    await session.dispatch({
      kind: "hover",
      hover: { kind: "cell", rowIndex: 0, attributeName: "email", sources: ["grt_1"], withheld: false },
    });
    expect(session.snapshot().hover).toMatchObject({ kind: "cell", sources: ["grt_1"] });
    session.dispose();
  });
});

it("only publishes the current preview, even after a late error, retry or exit", async () => {
  const port = memoryAccessPort(makeSummary());
  type Result = Awaited<ReturnType<typeof port.preview>>;
  const pending: { finish(): void; fail(): void }[] = [];
  port.preview = (_, body) => new Promise<Result>((resolve, reject) => {
    pending.push({
      finish: () => resolve({
        policy_revision: 1,
        effective_grants: [body.subject.id],
        schema: { entity: { table_name: "demo", name: "Demo", writable: false },
          attributes: [], business_key: null, withheld_field: null },
        rows: null,
      }),
      fail: () => reject(new Error("Old preview")),
    });
  });
  const session = openAccessWorkbench({ entityId: "ent_1", canPreviewRows: true, port, schedule: manualLiveSchedule() });
  await session.dispatch({ kind: "reload" });
  const pick = (name: string) => session.dispatch({ kind: "pin_user", user: { type: "user", id: name, display_name: name } });
  const first = pick("A");
  const second = pick("B");
  pending[1]!.finish();
  await second;
  pending[0]!.finish();
  await first;
  expect(session.snapshot().preview?.effective_grants).toEqual(["B"]);
  const retry = session.dispatch({ kind: "refresh_preview" });
  expect(session.snapshot().preview).toBeNull();
  const next = pick("C");
  pending[2]!.fail();
  await retry;
  expect(session.snapshot()).toMatchObject({ previewBusy: true, lastNotification: null });
  await session.dispatch({ kind: "pin_profiles" });
  expect(session.snapshot().previewBusy).toBe(false);
  pending[3]!.finish();
  await next;
  expect(session.snapshot()).toMatchObject({ preview: null, previewBusy: false, pin: { kind: "profiles" } });
  session.dispose();
});

it("reconciles a pinned user's label and account on summary reload", async () => {
  const initial = makeSummary();
  const user = { type: "user" as const, id: "user_1", display_name: "Lee", account: "ec001" };
  const port = memoryAccessPort(initial);
  const session = openAccessWorkbench({ entityId: "ent_1", canPreviewRows: false, port, schedule: manualLiveSchedule() });
  await session.dispatch({ kind: "reload" });
  await session.dispatch({ kind: "pin_user", user });
  const fresh = { type: "user" as const, id: user.id, display_name: "Lee Smith" };
  port.setSummary({ ...initial, grants: [{ ...initial.grants[0]!, subject: fresh }] });
  await session.dispatch({ kind: "reload" });
  const pin = session.snapshot().pin;
  expect(pin.kind === "user" && pin.user).toEqual(fresh);
  session.dispose();
});

it("resets audited pages on identity changes and never requests rows without permission", async () => {
  for (const allowed of [true, false]) {
    const port = memoryAccessPort(makeSummary());
    const session = openAccessWorkbench({ entityId: "ent_1", canPreviewRows: allowed, port, schedule: manualLiveSchedule() });
    await session.dispatch({ kind: "reload" });
    await session.dispatch({ kind: "pin_user", user: { type: "user", id: "user_1" } });
    await session.dispatch({ kind: "set_include_rows", includeRows: true });
    await session.dispatch({ kind: "preview_page", page: 1, pageSize: 50 });
    await session.dispatch({ kind: "preview_page", page: 3 });
    if (allowed) {
      expect(port.commands.at(-1)?.payload).toMatchObject({ limit: 50, offset: 100, resolve_references: true });
    } else {
      for (const command of port.commands) expect(command.payload).toMatchObject({ include_rows: false });
    }
    await session.dispatch({ kind: "set_narrow", narrow: { kind: "role", id: "manager" } });
    expect(port.commands.at(-1)?.payload).toEqual({
      subject: { type: "user", id: "user_1" }, narrow: { type: "role", id: "manager" }, include_rows: false,
    });
    expect(session.snapshot().pin).toMatchObject({ page: 1, includeRows: false });
    session.dispose();
  }
});
