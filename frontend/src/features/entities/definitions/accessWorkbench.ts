import { pageToOffset } from "@/lib/pagination";
import {
  copyProfile,
  createGrant,
  createProfile,
  createRestriction,
  deleteGrant,
  deleteProfile,
  deleteRestriction,
  getAccessSummary,
  patchGrant,
  patchProfile,
  patchProfiles,
  patchRestriction,
  previewAccess,
  putLadder,
} from "@/features/entities/definitions/accessApi";
import {
  levelModeKind,
  literalOperand,
  operandText,
  validateLadder,
  type LadderLevel,
  type MaskMode,
  type RuleOp,
  type RuleOperand,
  type RuleOperandKind,
} from "@/features/entities/definitions/accessLogic";
import type {
  AccessGrant,
  AccessLadder,
  AccessProfile,
  ProfileCellChange,
  AccessRestriction,
  AccessSubject,
  AccessSummary,
  PreviewAccessResponse,
  PreviewIdentity,
} from "@/features/entities/definitions/accessTypes";

export const RULE_LEAF_MAX = 20;
export const RULE_DEPTH_MAX = 8;

export type RuleTreeNode =
  | { id: string; kind: "group"; op: "and" | "or"; children: RuleTreeNode[] }
  | { id: string; kind: "not"; child: RuleTreeNode }
  | { id: string; kind: "leaf"; op: RuleOp; attributeId: string; operand: RuleOperand };

export type NarrowSelection =
  | { kind: "none" }
  | { kind: "user" }
  | { kind: "role"; id: string }
  | { kind: "group"; id: string };

export type WorkbenchSelection =
  | null
  | { kind: "grant"; id: string }
  | { kind: "grant_new"; profileId?: string }
  | { kind: "profile"; id: string }
  | { kind: "profile_new" }
  | { kind: "profile_copy" }
  | { kind: "ladder"; attributeId: string }
  | { kind: "restriction"; id: string }
  | { kind: "restriction_new" };

export type SpecimenPin =
  | { kind: "idle" }
  | { kind: "profiles" }
  | {
      kind: "user";
      user: AccessSubject;
      narrow: NarrowSelection;
      includeRows: boolean;
      page: number;
      pageSize: 25 | 50;
    };

export type HoverTarget =
  | null
  | { kind: "grant"; id: string }
  | { kind: "profile"; id: string }
  | { kind: "restriction"; id: string }
  | { kind: "cell"; rowIndex: number; attributeName: string; sources: string[]; withheld: boolean };

export type WorkbenchProblem = {
  id: number;
  channel: "notification" | "field";
  error: unknown;
  retryable: boolean;
  savedKey?: string;
};

export type AccessPort = {
  loadSummary(entityId: string): Promise<AccessSummary>;
  putLadder(
    entityId: string,
    attributeId: string,
    levels: AccessLadder["levels"],
  ): Promise<{ policy_revision: number }>;
  createProfile(
    entityId: string,
    body: { key: string; name: string; description?: string | null; columns: { attribute_id: string; level: string }[] },
  ): Promise<{ profile: AccessProfile; policy_revision: number }>;
  patchProfiles(entityId: string, changes: ProfileCellChange[]): Promise<{ policy_revision: number }>;
  patchProfile(
    entityId: string,
    profileId: string,
    body: { name?: string; description?: string | null; columns?: { attribute_id: string; level: string }[] },
  ): Promise<{ profile: AccessProfile; policy_revision: number }>;
  copyProfile(
    entityId: string,
    body: { source_entity_id: string; source_profile_id: string; key: string; name: string },
  ): Promise<{ profile: AccessProfile; dropped_columns: { attribute_name: string; reason: string }[]; policy_revision: number }>;
  deleteProfile(entityId: string, profileId: string): Promise<void>;
  createGrant(
    entityId: string,
    body: {
      subject: { type: string; id: string };
      profile_id: string;
      row_rule: Record<string, unknown> | null;
      actions: string[];
      status?: "active" | "disabled";
      valid_until?: string | null;
    },
  ): Promise<{ grant: AccessGrant; policy_revision: number }>;
  patchGrant(
    entityId: string,
    grantId: string,
    body: {
      profile_id?: string;
      row_rule?: Record<string, unknown> | null;
      actions?: string[];
      status?: "active" | "disabled";
      valid_until?: string | null;
    },
  ): Promise<{ grant: AccessGrant; policy_revision: number }>;
  deleteGrant(entityId: string, grantId: string): Promise<void>;
  createRestriction(
    entityId: string,
    body: {
      applies_to: { mode: string; subjects?: { type: string; id: string }[] };
      row_rule: Record<string, unknown> | null;
      deny_columns: string[];
      ceilings: { attribute_id: string; level: string }[];
      actions: string[];
    },
  ): Promise<{ restriction: AccessRestriction; policy_revision: number }>;
  patchRestriction(
    entityId: string,
    restrictionId: string,
    body: {
      applies_to?: { mode: string; subjects?: { type: string; id: string }[] };
      row_rule?: Record<string, unknown> | null;
      deny_columns?: string[];
      ceilings?: { attribute_id: string; level: string }[];
      actions?: string[];
    },
  ): Promise<{ restriction: AccessRestriction; policy_revision: number }>;
  deleteRestriction(entityId: string, restrictionId: string): Promise<void>;
  preview: typeof previewAccess;
};

export type LiveSchedulePort = {
  intervalMs: number;
  hidden(): boolean;
  subscribeVisibility(onVisible: () => void): () => void;
  setTimeout(cb: () => void, ms: number): ReturnType<typeof setTimeout>;
  clearTimeout(id: ReturnType<typeof setTimeout>): void;
};

export type WorkbenchNotification = {
  id: number;
  type: "success" | "error";
  savedKey?: string;
  error?: unknown;
  retry?: "load" | "preview";
};

export type AccessWorkbenchSnapshot = {
  entityId: string;
  canPreviewRows: boolean;
  phase: "loading" | "ready" | "unloaded";
  summary: AccessSummary | null;
  freshness: "current" | "stale";
  busyId: string | null;
  matrixChanges: ProfileCellChange[];
  selection: WorkbenchSelection;
  pin: SpecimenPin;
  hover: HoverTarget;
  preview: PreviewAccessResponse | null;
  previewBusy: boolean;
  lastCopyDropped: { attribute_name: string; reason: string }[];
  lastNotification: WorkbenchNotification | null;
};

export type WorkbenchIntent =
  | { kind: "reload" }
  | { kind: "select"; selection: WorkbenchSelection }
  | { kind: "hover"; hover: HoverTarget }
  | { kind: "clear_user" }
  | { kind: "pin_profiles" }
  | { kind: "pin_user"; user: AccessSubject }
  | { kind: "set_narrow"; narrow: NarrowSelection }
  | { kind: "set_include_rows"; includeRows: boolean }
  | { kind: "preview_page"; page: number; pageSize?: 25 | 50 }
  | { kind: "refresh_preview" }
  | { kind: "mutate"; busyId: string; savedKey: string; work: (port: AccessPort) => Promise<void> }
  | { kind: "save_matrix" }
  | { kind: "discard_matrix" }
  | { kind: "set_profile_cell"; profileId: string; attributeId: string; level: string }
  | { kind: "toggle_grant_status"; grant: AccessGrant }
  | { kind: "copy_profile"; sourceEntityId: string; sourceProfileId: string; key: string; name: string };

export const httpAccessPort: AccessPort = {
  loadSummary: getAccessSummary,
  putLadder,
  createProfile,
  patchProfile,
  patchProfiles,
  copyProfile,
  deleteProfile,
  createGrant,
  patchGrant,
  deleteGrant,
  createRestriction,
  patchRestriction,
  deleteRestriction,
  preview: previewAccess,
};

export const domLiveSchedule: LiveSchedulePort = {
  intervalMs: 2000,
  hidden: () => document.visibilityState === "hidden",
  subscribeVisibility: (onVisible) => {
    const handler = () => {
      if (document.visibilityState === "visible") onVisible();
    };
    document.addEventListener("visibilitychange", handler);
    return () => document.removeEventListener("visibilitychange", handler);
  },
  setTimeout: (cb, ms) => globalThis.setTimeout(cb, ms),
  clearTimeout: (id) => globalThis.clearTimeout(id),
};

export type AccessWorkbenchSession = {
  snapshot(): AccessWorkbenchSnapshot;
  subscribe(listener: () => void): () => void;
  dispatch(intent: WorkbenchIntent): Promise<boolean>;
  dispose(): void;
};

export type AccessWorkbenchOptions = {
  entityId: string;
  canPreviewRows: boolean;
  port: AccessPort;
  schedule: LiveSchedulePort;
};

export function profileMatrix(profiles: AccessProfile[], changes: ProfileCellChange[]) {
  const edits = new Map<string, Map<string, string | null>>();
  for (const { profile_id, attribute_id, level } of changes) {
    const cells = edits.get(profile_id) ?? new Map<string, string | null>();
    cells.set(attribute_id, level);
    edits.set(profile_id, cells);
  }
  return profiles.map((profile) => {
    const columns = new Map(profile.columns.map((c) => [c.attribute_id, c]));
    const dirty = edits.get(profile.id);
    for (const [attribute_id, level] of dirty ?? []) {
      if (level === null) columns.delete(attribute_id);
      else columns.set(attribute_id, { ...columns.get(attribute_id), attribute_id, level });
    }
    return { profile, columns, dirty };
  });
}

export function applyProfileChanges(profiles: AccessProfile[], changes: ProfileCellChange[]): AccessProfile[] {
  return profileMatrix(profiles, changes).map(({ profile, columns, dirty }) =>
    dirty ? { ...profile, columns: [...columns.values()] } : profile,
  );
}

export function openAccessWorkbench(deps: AccessWorkbenchOptions): AccessWorkbenchSession {
  const { port, schedule } = deps;
  const listeners = new Set<() => void>();
  let disposed = false;
  let generation = 0;
  let previewSequence = 0;
  let notifySeq = 0;
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let unsubVisibility: (() => void) | null = null;

  let state: AccessWorkbenchSnapshot = {
    entityId: deps.entityId,
    canPreviewRows: deps.canPreviewRows,
    phase: "loading",
    summary: null,
    freshness: "current",
    busyId: null,
    matrixChanges: [],
    selection: null,
    pin: { kind: "idle" },
    hover: null,
    preview: null,
    previewBusy: false,
    lastCopyDropped: [],
    lastNotification: null,
  };

  function emit() {
    if (disposed) return;
    for (const listener of listeners) listener();
  }

  function clearPoll() {
    if (pollTimer !== null) {
      schedule.clearTimeout(pollTimer);
      pollTimer = null;
    }
    if (unsubVisibility) {
      unsubVisibility();
      unsubVisibility = null;
    }
  }

  function schedulePoll(summary: AccessSummary | null) {
    clearPoll();
    if (disposed || !summary || summary.head_version_id == null || summary.views.state !== "pending") {
      return;
    }
    if (schedule.hidden()) {
      unsubVisibility = schedule.subscribeVisibility(() => {
        unsubVisibility?.();
        unsubVisibility = null;
        void pollOnce();
      });
      return;
    }
    pollTimer = schedule.setTimeout(() => {
      pollTimer = null;
      void pollOnce();
    }, schedule.intervalMs);
  }

  function refreshedPin(summary: AccessSummary): SpecimenPin {
    const pin = state.pin;
    if (pin.kind !== "user") return pin;
    const matches = (subject: AccessSubject) => subject.type === "user" && subject.id === pin.user.id;
    const user = summary.grants.find(grant => matches(grant.subject))?.subject
      ?? summary.restrictions.flatMap(rule => rule.applies_to.subjects).find(matches);
    return user ? { ...pin, user } : pin;
  }

  function acceptSummary(summary: AccessSummary) {
    state = {
      ...state,
      phase: "ready",
      summary,
      pin: refreshedPin(summary),
      freshness: "current",
    };
    emit();
    schedulePoll(summary);
  }

  async function pollOnce() {
    if (disposed) return;
    const gen = generation;
    try {
      const next = await port.loadSummary(deps.entityId);
      if (disposed || gen !== generation) return;
      acceptSummary(next);
    } catch {
      if (disposed || gen !== generation) return;
      state = { ...state, freshness: "stale" };
      emit();
      schedulePoll(state.summary);
    }
  }

  async function loadSummaryNow(): Promise<boolean> {
    const gen = ++generation;
    const sequence = ++previewSequence;
    clearPoll();
    if (state.pin.kind === "user") {
      state = { ...state, preview: null, previewBusy: true, hover: null };
      emit();
    }
    if (state.summary == null) {
      state = { ...state, phase: "loading" };
      emit();
    }
    try {
      const next = await port.loadSummary(deps.entityId);
      if (disposed || gen !== generation) return false;
      acceptSummary(next);
      if (state.pin.kind === "user" && sequence === previewSequence) {
        void runPreview(state.pin);
      }
      return true;
    } catch (err) {
      if (disposed || gen !== generation) return false;
      state = {
        ...state,
        previewBusy: sequence === previewSequence ? false : state.previewBusy,
        phase: state.summary == null ? "unloaded" : "ready",
        freshness: "stale",
        lastNotification: {
          id: ++notifySeq,
          type: "error",
          error: err,
          retry: "load",
        },
      };
      emit();
      return false;
    }
  }

  async function runPreview(pin: Extract<SpecimenPin, { kind: "user" }>): Promise<boolean> {
    const sequence = ++previewSequence;
    state = { ...state, pin, preview: null, previewBusy: true, hover: null };
    emit();
    try {
      const narrow =
        pin.narrow.kind === "none"
          ? null
          : pin.narrow.kind === "user"
            ? { type: "user" as const }
            : { type: pin.narrow.kind, id: pin.narrow.id };
      const res = await port.preview(deps.entityId, {
        subject: { type: "user", id: pin.user.id },
        narrow,
        include_rows: pin.includeRows,
        ...(pin.includeRows ? {
          limit: pin.pageSize, offset: pageToOffset(pin.page, pin.pageSize), resolve_references: true,
        } : {}),
      });
      if (disposed || sequence !== previewSequence) return false;
      state = { ...state, preview: res, previewBusy: false };
      emit();
      return true;
    } catch (err) {
      if (disposed || sequence !== previewSequence) return false;
      state = {
        ...state,
        preview: null,
        previewBusy: false,
        lastNotification: {
          id: ++notifySeq,
          type: "error",
          error: err,
          retry: "preview",
        },
      };
      emit();
      return false;
    }
  }

  async function runMutation(
    busyId: string,
    savedKey: string,
    work: () => Promise<void>,
  ): Promise<boolean> {
    if (state.busyId !== null) return false;
    state = { ...state, busyId };
    emit();
    try {
      await work();
      if (disposed) return false;
      const loaded = await loadSummaryNow();
      if (disposed) return false;
      if (!loaded) {
        // The write succeeded. Keep the reload error and retry only the read.
        state = { ...state, busyId: null };
        emit();
        return true;
      }
      state = {
        ...state,
        busyId: null,
        lastNotification: {
          id: ++notifySeq,
          type: "success",
          savedKey,
        },
      };
      emit();
      return true;
    } catch (err) {
      if (disposed) return false;
      state = {
        ...state,
        busyId: null,
        lastNotification: {
          id: ++notifySeq,
          type: "error",
          error: err,
        },
      };
      emit();
      return false;
    }
  }

  void loadSummaryNow();

  return {
    snapshot: () => state,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    dispose: () => {
      disposed = true;
      clearPoll();
      listeners.clear();
    },
    dispatch: async (intent) => {
      if (disposed) return false;
      switch (intent.kind) {
        case "reload":
          return loadSummaryNow();
        case "select":
          state = { ...state, selection: intent.selection, lastCopyDropped: [] };
          emit();
          return true;
        case "hover":
          state = { ...state, hover: intent.hover };
          emit();
          return true;
        case "clear_user":
        case "pin_profiles":
          ++previewSequence;
          state = {
            ...state,
            pin: { kind: intent.kind === "clear_user" ? "idle" : "profiles" },
            preview: null, previewBusy: false, hover: null,
          };
          emit();
          return true;
        case "pin_user": {
          const pin: Extract<SpecimenPin, { kind: "user" }> = {
            kind: "user",
            user: intent.user,
            narrow: { kind: "none" },
            includeRows: false,
            page: 1,
            pageSize: 25,
          };
          return runPreview(pin);
        }
        case "set_narrow": {
          if (state.pin.kind !== "user") return false;
          const pin = { ...state.pin, narrow: intent.narrow, page: 1, includeRows: false };
          return runPreview(pin);
        }
        case "set_include_rows": {
          if (state.pin.kind !== "user") return false;
          const pin = { ...state.pin, page: 1, includeRows: intent.includeRows && deps.canPreviewRows };
          if (!pin.includeRows && state.preview) {
            state = { ...state, pin, preview: { ...state.preview, rows: null }, hover: null };
            emit();
            return true;
          }
          return runPreview(pin);
        }
        case "preview_page": {
          if (state.pin.kind !== "user" || !state.pin.includeRows || !deps.canPreviewRows) return false;
          return runPreview({
            ...state.pin,
            pageSize: intent.pageSize ?? state.pin.pageSize,
            page: intent.pageSize ? 1 : intent.page,
          });
        }
        case "refresh_preview":
          if (state.pin.kind !== "user") return false;
          return runPreview(state.pin);
        case "mutate":
          return runMutation(intent.busyId, intent.savedKey, () => intent.work(port));
        case "set_profile_cell": {
          if (state.busyId === "matrix-save") return false;
          const { profileId, attributeId } = intent;
          const profile = state.summary?.profiles.find((p) => p.id === profileId);
          if (!profile) return false;
          const original = profile.columns.find((c) => c.attribute_id === attributeId)?.level ?? null;
          const level = intent.level || null;
          const matrixChanges = state.matrixChanges.filter(
            (c) => c.profile_id !== profileId || c.attribute_id !== attributeId,
          );
          if (level !== original) matrixChanges.push({ profile_id: profileId, attribute_id: attributeId, level });
          state = { ...state, matrixChanges };
          emit();
          return true;
        }
        case "discard_matrix":
          if (state.busyId === "matrix-save") return false;
          state = { ...state, matrixChanges: [] };
          emit();
          return true;
        case "save_matrix": {
          const changes = state.matrixChanges;
          if (!changes.length) return false;
          return runMutation("matrix-save", "entities.access.saved.profiles", async () => {
            const result = await port.patchProfiles(deps.entityId, changes);
            if (disposed) return;
            // Keep the acknowledged cells even if the following summary read fails.
            const summary = state.summary!;
            state = {
              ...state,
              matrixChanges: [],
              summary: result.policy_revision < summary.policy_revision ? summary : {
                ...summary,
                policy_revision: result.policy_revision,
                views: summary.head_version_id && result.policy_revision > summary.policy_revision
                  ? { ...summary.views, state: "pending" }
                  : summary.views,
                profiles: applyProfileChanges(summary.profiles, changes),
              },
            };
          });
        }
        case "toggle_grant_status": {
          if (intent.grant.locked) return false;
          const nextStatus = intent.grant.status === "active" ? "disabled" : "active";
          return runMutation(`grant-status:${intent.grant.id}`, "entities.access.saved.grants", async () => {
            await port.patchGrant(deps.entityId, intent.grant.id, { status: nextStatus });
          });
        }
        case "copy_profile":
          return runMutation("profile-copy", "entities.access.saved.copied", async () => {
            const res = await port.copyProfile(deps.entityId, {
              source_entity_id: intent.sourceEntityId,
              source_profile_id: intent.sourceProfileId,
              key: intent.key,
              name: intent.name,
            });
            state = { ...state, lastCopyDropped: res.dropped_columns ?? [] };
          });
      }
    },
  };
}

let ruleSeq = 0;
function nextRuleId(): string {
  ruleSeq += 1;
  return `r_${ruleSeq}`;
}

export function parseRuleTree(raw: Record<string, unknown> | null): RuleTreeNode | null {
  if (raw == null) return null;
  const entries = Object.entries(raw);
  if (entries.length !== 1) return null;
  const [key, body] = entries[0] ?? [];
  if (key === "and" || key === "or") {
    if (!Array.isArray(body) || body.length === 0) return null;
    const children = body
      .map((item) =>
        typeof item === "object" && item !== null && !Array.isArray(item)
          ? parseRuleTree(item as Record<string, unknown>)
          : null,
      )
      .filter((item): item is RuleTreeNode => item !== null);
    if (children.length === 0) return null;
    return { id: nextRuleId(), kind: "group", op: key, children };
  }
  if (key === "not") {
    if (typeof body !== "object" || body === null || Array.isArray(body)) return null;
    const child = parseRuleTree(body as Record<string, unknown>);
    if (!child) return null;
    return { id: nextRuleId(), kind: "not", child };
  }
  if (typeof body !== "object" || body === null || Array.isArray(body)) return null;
  const record = body as Record<string, unknown>;
  if (typeof record.attr !== "string") return null;
  const operand = parseRuleOperand(record);
  if (!operand) return null;
  return {
    id: nextRuleId(),
    kind: "leaf",
    op: key as RuleOp,
    attributeId: record.attr,
    operand,
  };
}

function parseRuleOperand(record: Record<string, unknown>): RuleOperand | null {
  if ("value" in record) return { kind: "value", value: record.value };
  if (typeof record.subject_attr === "string") {
    return { kind: "subject_attr", key: record.subject_attr };
  }
  if (record.subject_id === true) return { kind: "subject_id" };
  if (typeof record.rel_time === "string") {
    return { kind: "rel_time", duration: record.rel_time };
  }
  return null;
}

export function serializeRuleTree(node: RuleTreeNode | null): Record<string, unknown> | null {
  if (!node) return null;
  if (node.kind === "group") {
    const items = node.children
      .map((child) => serializeRuleTree(child))
      .filter((item): item is Record<string, unknown> => item !== null);
    if (items.length === 0) return null;
    return { [node.op]: items };
  }
  if (node.kind === "not") {
    const inner = serializeRuleTree(node.child);
    if (!inner) return null;
    return { not: inner };
  }
  const body: Record<string, unknown> = { attr: node.attributeId };
  const op = node.operand;
  if (op.kind === "value") body.value = op.value;
  if (op.kind === "subject_attr") body.subject_attr = op.key;
  if (op.kind === "subject_id") body.subject_id = true;
  if (op.kind === "rel_time") body.rel_time = op.duration;
  return { [node.op]: body };
}

export function ruleTreeMetrics(node: RuleTreeNode | null): {
  leaves: number;
  depth: number;
  overCap: boolean;
} {
  if (!node) return { leaves: 0, depth: 0, overCap: false };
  const walk = (item: RuleTreeNode, depth: number): { leaves: number; maxDepth: number } => {
    if (item.kind === "leaf") return { leaves: 1, maxDepth: depth };
    if (item.kind === "not") return walk(item.child, depth + 1);
    let leaves = 0;
    let maxDepth = depth;
    for (const child of item.children) {
      const sub = walk(child, depth + 1);
      leaves += sub.leaves;
      if (sub.maxDepth > maxDepth) maxDepth = sub.maxDepth;
    }
    return { leaves, maxDepth };
  };
  const { leaves, maxDepth } = walk(node, 1);
  return {
    leaves,
    depth: maxDepth,
    overCap: leaves > RULE_LEAF_MAX || maxDepth > RULE_DEPTH_MAX,
  };
}

export function makeDefaultLeaf(ladder: AccessLadder): Extract<RuleTreeNode, { kind: "leaf" }> {
  const ops = ladder.operators?.length ? (ladder.operators as RuleOp[]) : (["eq"] as RuleOp[]);
  const op = ops[0] ?? "eq";
  return {
    id: nextRuleId(),
    kind: "leaf",
    op,
    attributeId: ladder.attribute_id,
    operand: { kind: "value", value: op === "is_null" ? true : "" },
  };
}

export function availableOperandKinds(
  ladder: AccessLadder | undefined,
  op: RuleOp,
): RuleOperandKind[] {
  const kinds: RuleOperandKind[] = ["value"];
  if (!ladder) return kinds;
  const valueType = ladder.value_type ?? ladder.type;
  if (op === "in" && (ladder.compatible_subject_attributes?.length ?? 0) > 0) {
    kinds.push("subject_attr");
  }
  if ((op === "eq" || op === "ne") && valueType === "user") {
    kinds.push("subject_id");
  }
  if (
    ["lt", "lte", "gt", "gte"].includes(op) &&
    (valueType === "date" || valueType === "timestamp")
  ) {
    kinds.push("rel_time");
  }
  return kinds;
}

export function formatRelTimeDuration(
  direction: "past" | "future",
  amount: number,
  unit: "Y" | "M" | "D" | "H" | "MI" | "S",
): string {
  const safe = Math.max(1, Math.floor(amount || 1));
  const prefix = direction === "past" ? "-P" : "P";
  if (unit === "H" || unit === "MI" || unit === "S") {
    const code = unit === "MI" ? "M" : unit;
    return `${prefix}T${safe}${code}`;
  }
  return `${prefix}${safe}${unit}`;
}

export function parseRelTimeDuration(raw: string): {
  direction: "past" | "future";
  amount: number;
  unit: "Y" | "M" | "D" | "H" | "MI" | "S";
} {
  const match = /^(-)?P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$/.exec(
    raw.trim(),
  );
  if (!match) return { direction: "past", amount: 30, unit: "D" };
  const direction = match[1] ? "past" : "future";
  if (match[2]) return { direction, amount: Number(match[2]), unit: "Y" };
  if (match[3]) return { direction, amount: Number(match[3]), unit: "M" };
  if (match[4]) return { direction, amount: Number(match[4]), unit: "D" };
  if (match[5]) return { direction, amount: Number(match[5]), unit: "H" };
  if (match[6]) return { direction, amount: Number(match[6]), unit: "MI" };
  if (match[7]) return { direction, amount: Number(match[7]), unit: "S" };
  return { direction, amount: 30, unit: "D" };
}

export function sampleRawValue(ladder: AccessLadder): string {
  const name = ladder.attribute_name.toLowerCase();
  const valueType = ladder.value_type ?? ladder.type;
  if (valueType === "date") return "2026-11-26";
  if (valueType === "timestamp") return "2026-11-26T14:30:00Z";
  if (valueType === "integer") return "128450";
  if (valueType === "decimal" || valueType === "number") return "12845.75";
  if (valueType === "boolean") return "true";
  if (valueType === "dictionary") return ladder.codes?.[0] ?? "active";
  if (valueType === "user") return "usr_ada_01";
  if (name.includes("mail")) return "ada@refraq.io";
  if (name.includes("phone") || name.includes("mobile") || name.includes("tel")) return "13800138000";
  if (name.includes("id_card") || name.includes("ssn") || name.includes("card")) return "310101199001011234";
  return "SampleValue";
}

/** Deterministic in-process specimen sample formatter for live mask tuning. */
export function formatMaskSample(
  ladder: AccessLadder,
  mode: MaskMode | "clear" | { type: string; [key: string]: unknown },
  rawOverride?: string,
): string {
  const raw = rawOverride ?? sampleRawValue(ladder);
  if (mode === "clear") return raw;
  switch (mode.type) {
    case "null":
      return "NULL";
    case "redact":
      return "[redacted]";
    case "hash": {
      let acc = 2166136261;
      for (let i = 0; i < raw.length; i += 1) {
        acc ^= raw.charCodeAt(i);
        acc = Math.imul(acc, 16777619);
      }
      const hex = (acc >>> 0).toString(16).padStart(8, "0");
      return `h_${hex}…`;
    }
    case "email": {
      const at = raw.indexOf("@");
      if (at <= 0) return `${raw.slice(0, 1)}***`;
      return `${raw.slice(0, 1)}***@${raw.slice(at + 1)}`;
    }
    case "partial": {
      const kfRaw = typeof mode.keep_first === "number" ? mode.keep_first : 0;
      const klRaw = typeof mode.keep_last === "number" ? mode.keep_last : 0;
      const kf = Math.max(0, Math.min(64, Math.floor(kfRaw)));
      const kl = Math.max(0, Math.min(64, Math.floor(klRaw)));
      if (raw.length <= kf + kl) return "*".repeat(raw.length);
      const mid = Math.max(2, raw.length - kf - kl);
      return `${raw.slice(0, kf)}${"*".repeat(mid)}${kl > 0 ? raw.slice(-kl) : ""}`;
    }
    case "truncate_date": {
      const day = raw.slice(0, 10);
      if (mode.unit === "year") return `${day.slice(0, 4)}-01-01`;
      if (mode.unit === "month") return `${day.slice(0, 7)}-01`;
      return day;
    }
    case "bucket": {
      const num = Number(raw);
      const widthRaw = typeof mode.width === "number" ? mode.width : 10;
      const w = widthRaw > 0 ? widthRaw : 10;
      if (!Number.isFinite(num)) return raw;
      return String(Math.floor(num / w) * w);
    }
    default:
      return raw;
  }
}

export function levelRevealRank(ladder: AccessLadder, levelKey: string): number {
  const idx = ladder.levels.findIndex((item) => item.key === levelKey);
  return idx === -1 ? Number.POSITIVE_INFINITY : idx;
}

export function effectiveCeilingForColumn(
  restrictions: AccessRestriction[],
  attributeId: string,
): { denied: boolean; ceilingLevel: string | null } {
  const denied = restrictions.some((r) => r.deny_columns.includes(attributeId));
  const ceiling = restrictions.find((r) => r.ceilings.some((c) => c.attribute_id === attributeId))
    ?.ceilings.find((c) => c.attribute_id === attributeId)?.level ?? null;
  return { denied, ceilingLevel: ceiling };
}

export function summarizeRuleCompact(
  node: RuleTreeNode | null,
  t: (key: string, options?: Record<string, unknown>) => string,
  attributeName: (id: string) => string,
  attributeType: (id: string) => string | null,
): string {
  if (!node) return t("entities.access.grants.allRows");
  if (node.kind === "leaf") {
    const opKey =
      attributeType(node.attributeId) &&
      ["date", "timestamp"].includes(attributeType(node.attributeId) ?? "") &&
      ["lt", "lte", "gt", "gte"].includes(node.op)
        ? `entities.access.rule.op.${node.op}.time`
        : `entities.access.rule.op.${node.op}`;
    const target =
      node.operand.kind === "subject_id"
        ? t("entities.access.rule.subjectId")
        : operandText(node.operand);
    return `${attributeName(node.attributeId)} ${t(opKey)} ${target}`.trim();
  }
  if (node.kind === "not") {
    return `NOT (${summarizeRuleCompact(node.child, t, attributeName, attributeType)})`;
  }
  const joiner = node.op === "and" ? ` ${t("entities.access.summary.and")} ` : ` ${t("entities.access.summary.or")} `;
  return node.children
    .map((child) => summarizeRuleCompact(child, t, attributeName, attributeType))
    .join(joiner);
}

export {
  levelModeKind,
  literalOperand,
  validateLadder,
  type LadderLevel,
  type MaskMode,
  type PreviewIdentity,
};
