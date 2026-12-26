import type {
  AccessGrant,
  AccessProfile,
  AccessRestriction,
  AccessSubject,
  AccessSummary,
  PreviewAccessResponse,
} from "./accessTypes";
import { applyProfileChanges, type AccessPort, type LiveSchedulePort } from "./accessWorkbench";
import { ApiError } from "@/lib/api";

/** In-memory AccessPort adapter for fast, deterministic tests without vi.mock. */
export type MemoryAccessPort = AccessPort & {
  commands: { op: string; payload: unknown }[];
  setSummary(next: AccessSummary): void;
  setPreview(next: PreviewAccessResponse): void;
  failNext(method: keyof AccessPort, error: unknown): void;
  completeViews(): void;
};

export function memoryAccessPort(
  initialSummary: AccessSummary,
  initialPreview?: PreviewAccessResponse,
): MemoryAccessPort {
  let currentSummary: AccessSummary = structuredClone(initialSummary);
  let currentPreview: PreviewAccessResponse = initialPreview ?? {
    policy_revision: initialSummary.policy_revision,
    identities: [{ type: "user", id: null, display_name: "User" }],
    effective_grants: [],
    schema: {
      entity: { table_name: "entity", writable: false, name: "Entity" },
      attributes: [],
      withheld_field: null,
      business_key: null,
    },
    rows: null,
  };
  const failures = new Map<keyof AccessPort, unknown>();
  const commands: { op: string; payload: unknown }[] = [];
  let seq = 0;

  function subjectFor(ref: { type: string; id: string }): AccessSubject {
    const known = [
      ...currentSummary.grants.map(g => g.subject),
      ...currentSummary.restrictions.flatMap(r => r.applies_to.subjects),
    ].find(s => s.type === ref.type && s.id === ref.id);
    return known ?? { type: ref.type as AccessSubject["type"], id: ref.id, missing: true, display_name: null };
  }

  function checkFail(method: keyof AccessPort) {
    if (failures.has(method)) {
      const err = failures.get(method);
      failures.delete(method);
      throw err;
    }
  }

  function bumpRevision() {
    currentSummary = {
      ...currentSummary,
      policy_revision: currentSummary.policy_revision + 1,
    };
  }

  return {
    commands,
    setSummary(next) {
      currentSummary = structuredClone(next);
    },
    setPreview(next) {
      currentPreview = structuredClone(next);
    },
    failNext(method, error) {
      failures.set(method, error);
    },
    completeViews() {
      currentSummary = {
        ...currentSummary,
        views: {
          ...currentSummary.views,
          state: "ready",
          revision: currentSummary.policy_revision,
        },
      };
    },
    async loadSummary() {
      checkFail("loadSummary");
      return structuredClone(currentSummary);
    },
    async putLadder(_entityId, attributeId, levels) {
      checkFail("putLadder");
      commands.push({ op: "putLadder", payload: { attributeId, levels } });
      currentSummary = {
        ...currentSummary,
        ladders: currentSummary.ladders.map((l) =>
          l.attribute_id === attributeId ? { ...l, levels: structuredClone(levels) } : l,
        ),
      };
      bumpRevision();
      return { policy_revision: currentSummary.policy_revision };
    },
    async createProfile(_entityId, body) {
      checkFail("createProfile");
      commands.push({ op: "createProfile", payload: body });
      const created: AccessProfile = {
        id: `eap_mem_${++seq}`,
        entity_id: currentSummary.entity_id,
        key: body.key,
        name: body.name,
        description: body.description ?? null,
        columns: body.columns.map((c) => ({ ...c })),
        broken: false,
        broken_reasons: [],
      };
      currentSummary = { ...currentSummary, profiles: [...currentSummary.profiles, created] };
      bumpRevision();
      return { profile: structuredClone(created), policy_revision: currentSummary.policy_revision };
    },
    async patchProfiles(_entityId, changes) {
      checkFail("patchProfiles");
      commands.push({ op: "patchProfiles", payload: { changes } });
      currentSummary.profiles = applyProfileChanges(currentSummary.profiles, changes);
      bumpRevision();
      return { policy_revision: currentSummary.policy_revision };
    },
    async patchProfile(_entityId, profileId, body) {
      checkFail("patchProfile");
      commands.push({ op: "patchProfile", payload: { profileId, body } });
      let updated: AccessProfile | undefined;
      currentSummary = {
        ...currentSummary,
        profiles: currentSummary.profiles.map((p) => {
          if (p.id !== profileId) return p;
          updated = {
            ...p,
            name: body.name ?? p.name,
            description: body.description !== undefined ? body.description : p.description,
            columns: body.columns ? body.columns.map((c) => ({ ...c })) : p.columns,
          };
          return updated;
        }),
      };
      if (!updated) throw new ApiError(404, "ENTITY_ACCESS_PROFILE_NOT_FOUND", "missing");
      bumpRevision();
      return { profile: structuredClone(updated), policy_revision: currentSummary.policy_revision };
    },
    async copyProfile(_entityId, body) {
      checkFail("copyProfile");
      commands.push({ op: "copyProfile", payload: body });
      const created: AccessProfile = {
        id: `eap_mem_${++seq}`,
        entity_id: currentSummary.entity_id,
        key: body.key,
        name: body.name,
        description: null,
        columns: [],
        broken: false,
        broken_reasons: [],
      };
      currentSummary = { ...currentSummary, profiles: [...currentSummary.profiles, created] };
      bumpRevision();
      return {
        profile: structuredClone(created),
        dropped_columns: [],
        policy_revision: currentSummary.policy_revision,
      };
    },
    async deleteProfile(_entityId, profileId) {
      checkFail("deleteProfile");
      commands.push({ op: "deleteProfile", payload: { profileId } });
      currentSummary = {
        ...currentSummary,
        profiles: currentSummary.profiles.filter((p) => p.id !== profileId),
      };
      bumpRevision();
    },
    async createGrant(_entityId, body) {
      checkFail("createGrant");
      commands.push({ op: "createGrant", payload: body });
      const created: AccessGrant = {
        id: `eag_mem_${++seq}`,
        subject: subjectFor(body.subject),
        profile_id: body.profile_id,
        row_rule: body.row_rule,
        actions: [...body.actions],
        status: body.status ?? "active",
        locked: false,
        valid_until: body.valid_until ?? null,
        broken: false,
      };
      currentSummary = { ...currentSummary, grants: [created, ...currentSummary.grants] };
      bumpRevision();
      return { grant: structuredClone(created), policy_revision: currentSummary.policy_revision };
    },
    async patchGrant(_entityId, grantId, body) {
      checkFail("patchGrant");
      commands.push({ op: "patchGrant", payload: { grantId, body } });
      let updated: AccessGrant | undefined;
      currentSummary = {
        ...currentSummary,
        grants: currentSummary.grants.map((g) => {
          if (g.id !== grantId) return g;
          updated = {
            ...g,
            profile_id: body.profile_id ?? g.profile_id,
            row_rule: body.row_rule !== undefined ? body.row_rule : g.row_rule,
            actions: body.actions ? [...body.actions] : g.actions,
            status: body.status ?? g.status,
            valid_until: body.valid_until !== undefined ? body.valid_until : g.valid_until,
          };
          return updated;
        }),
      };
      if (!updated) throw new ApiError(404, "ENTITY_ACCESS_GRANT_NOT_FOUND", "missing");
      bumpRevision();
      return { grant: structuredClone(updated), policy_revision: currentSummary.policy_revision };
    },
    async deleteGrant(_entityId, grantId) {
      checkFail("deleteGrant");
      commands.push({ op: "deleteGrant", payload: { grantId } });
      currentSummary = {
        ...currentSummary,
        grants: currentSummary.grants.filter((g) => g.id !== grantId),
      };
      bumpRevision();
    },
    async createRestriction(_entityId, body) {
      checkFail("createRestriction");
      commands.push({ op: "createRestriction", payload: body });
      const created: AccessRestriction = {
        id: `ear_mem_${++seq}`,
        applies_to: {
          mode: body.applies_to.mode,
          subjects: (body.applies_to.subjects ?? []).map(subjectFor),
        },
        row_rule: body.row_rule,
        deny_columns: [...body.deny_columns],
        ceilings: body.ceilings.map((c) => ({ ...c })),
        actions: [...body.actions],
      };
      currentSummary = {
        ...currentSummary,
        restrictions: [created, ...currentSummary.restrictions],
      };
      bumpRevision();
      return { restriction: structuredClone(created), policy_revision: currentSummary.policy_revision };
    },
    async patchRestriction(_entityId, restrictionId, body) {
      checkFail("patchRestriction");
      commands.push({ op: "patchRestriction", payload: { restrictionId, body } });
      let updated: AccessRestriction | undefined;
      currentSummary = {
        ...currentSummary,
        restrictions: currentSummary.restrictions.map((r) => {
          if (r.id !== restrictionId) return r;
          updated = {
            ...r,
            applies_to: body.applies_to
              ? {
                  mode: body.applies_to.mode,
                  subjects: (body.applies_to.subjects ?? []).map(subjectFor),
                }
              : r.applies_to,
            row_rule: body.row_rule !== undefined ? body.row_rule : r.row_rule,
            deny_columns: body.deny_columns ? [...body.deny_columns] : r.deny_columns,
            ceilings: body.ceilings ? body.ceilings.map((c) => ({ ...c })) : r.ceilings,
            actions: body.actions ? [...body.actions] : r.actions,
          };
          return updated;
        }),
      };
      if (!updated) throw new ApiError(404, "ENTITY_ACCESS_RESTRICTION_NOT_FOUND", "missing");
      bumpRevision();
      return { restriction: structuredClone(updated), policy_revision: currentSummary.policy_revision };
    },
    async deleteRestriction(_entityId, restrictionId) {
      checkFail("deleteRestriction");
      commands.push({ op: "deleteRestriction", payload: { restrictionId } });
      currentSummary = {
        ...currentSummary,
        restrictions: currentSummary.restrictions.filter((r) => r.id !== restrictionId),
      };
      bumpRevision();
    },
    async preview(_entityId, body) {
      checkFail("preview");
      commands.push({ op: "preview", payload: body });
      const result = structuredClone(currentPreview);
      if (!body.include_rows) result.rows = null;
      if (result.rows) {
        const { offset = 0, limit = 50 } = body;
        result.rows = { ...result.rows, offset, limit, items: result.rows.items.slice(offset, offset + limit) };
      }
      return result;
    },
  };
}

export type ManualLiveSchedule = LiveSchedulePort & {
  tick(): Promise<void>;
  setHidden(next: boolean): void;
  pendingCount(): number;
};

export function manualLiveSchedule(intervalMs = 2000): ManualLiveSchedule {
  let isHidden = false;
  let timerSeq = 0;
  const timers = new Map<number, () => void>();
  const visListeners = new Set<() => void>();

  return {
    intervalMs,
    hidden: () => isHidden,
    subscribeVisibility: (onVisible) => {
      visListeners.add(onVisible);
      return () => visListeners.delete(onVisible);
    },
    setTimeout: (cb) => {
      const id = ++timerSeq;
      timers.set(id, cb);
      return id as unknown as ReturnType<typeof setTimeout>;
    },
    clearTimeout: (id) => {
      timers.delete(id as unknown as number);
    },
    setHidden(next) {
      isHidden = next;
      if (!next) {
        for (const fn of [...visListeners]) fn();
      }
    },
    pendingCount: () => timers.size,
    async tick() {
      const batch = [...timers.entries()];
      timers.clear();
      for (const [, cb] of batch) {
        cb();
      }
      await Promise.resolve();
      await Promise.resolve();
    },
  };
}
