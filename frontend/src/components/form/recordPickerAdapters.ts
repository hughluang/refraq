import { ApiError } from "@/lib/api";
import {
  dictionaryOptions,
  listDictionaries,
  getDictionary,
} from "@/features/entities/dictionaries/api";
import type { Dictionary } from "@/features/entities/dictionaries/types";
import {
  getEntity,
  getEntitySummary,
  listEntities,
  listEntitySummaries,
} from "@/features/entities/definitions/api";
import type { EntityStatus } from "@/features/entities/definitions/publishStatus";
import type { BusinessEntity } from "@/features/entities/definitions/types";
import { getRole, listRoles } from "@/features/identity/roles/api";
import type { RoleRow } from "@/features/identity/roles/types";
import { listCatalogSources } from "@/features/metadata/catalog/api/catalog";
import { getSource, listSources } from "@/features/metadata/sources/api/sources";
import type { Source } from "@/features/metadata/sources/types";
import { getUserGroup, listUserGroups } from "@/features/identity/subjects/api";
import type { UserGroup } from "@/features/identity/subjects/types";
import { listUsers, loadUserLabels, type UserLabel } from "@/features/identity/users/api";
import type { UserRow } from "@/features/identity/users/types";

export const RECORD_PICKER_LIMIT = 20;

export type RecordOption = {
  id: string;
  name: string;
  key: string;
};

export type Resolution = RecordOption | {
  id: string;
  error: "missing" | "forbidden" | "unavailable";
  retry?: boolean;
};

export type RecordPickerAdapter = {
  search: (q: string, signal: AbortSignal) => Promise<RecordOption[]>;
  resolve: (ids: readonly string[], signal: AbortSignal) => Promise<Resolution[]>;
};

export type PagedRecordPickerAdapter = {
  searchPage(q: string, offset: number, signal: AbortSignal): Promise<{
    items: RecordOption[];
    nextOffset: number | null;
  }>;
  resolve: RecordPickerAdapter["resolve"];
};

function trimmed(q: string): string | undefined {
  const value = q.trim();
  return value === "" ? undefined : value;
}

export function resolutionFailure(id: string, error: unknown): Resolution {
  if (error instanceof ApiError) {
    if (error.status === 403) return { id, error: "forbidden" };
    if (error.status === 404 && [
      "ROLE_NOT_FOUND", "USER_GROUP_NOT_FOUND", "DICTIONARY_NOT_FOUND",
    ].includes(error.code)) return { id, error: "missing" };
    return { id, error: "unavailable", retry: error.status >= 500 || error.status === 429 };
  }
  return { id, error: "unavailable", retry: true };
}

export function resolveEach(
  ids: readonly string[],
  load: (id: string) => Promise<Resolution>,
): Promise<Resolution[]> {
  return Promise.all([...new Set(ids)].map(async (id): Promise<Resolution> => {
    try {
      return await load(id);
    } catch (error) {
      return resolutionFailure(id, error);
    }
  }));
}

function userOption(user: UserLabel): RecordOption {
  return {
    id: user.id,
    name: user.display_name.trim() || user.account,
    key: user.account,
  };
}

function roleOption(role: RoleRow): RecordOption {
  return { id: role.id, name: role.name, key: role.key };
}

function sourceOption(source: Source): RecordOption {
  return { id: source.id, name: source.name, key: source.key };
}

function groupOption(group: UserGroup): RecordOption {
  return { id: group.id, name: group.name, key: group.key };
}

function entityOption(entity: BusinessEntity): RecordOption {
  return {
    id: entity.id,
    name: entity.name.trim() || entity.table_name,
    key: entity.table_name,
  };
}

function dictionaryOption(
  dictionary: Pick<Dictionary, "id" | "display_name" | "name">,
): RecordOption {
  return {
    id: dictionary.id,
    name: dictionary.display_name,
    key: dictionary.name,
  };
}

const userAdapters = new Map<string, RecordPickerAdapter>();
const entityAdapters = new Map<string, RecordPickerAdapter>();

export function userRecordAdapter(filter?: {
  identitySource?: UserRow["identity_source"];
}): RecordPickerAdapter {
  const key = filter?.identitySource ?? "";
  const existing = userAdapters.get(key);
  if (existing) return existing;
  const identitySource = filter?.identitySource;
  const adapter: RecordPickerAdapter = {
    async search(q, signal) {
      const result = await listUsers({
        q: trimmed(q),
        identity_source: identitySource,
        limit: RECORD_PICKER_LIMIT,
        offset: 0,
        signal,
      });
      return result.items.map(userOption);
    },
    async resolve(ids, signal) {
      const { found, errors } = await loadUserLabels(ids, signal);
      return ids.map((id): Resolution => {
        const user = found.get(id);
        if (user) return userOption(user);
        if (errors.has(id)) return resolutionFailure(id, errors.get(id));
        return { id, error: "missing" };
      });
    },
  };
  userAdapters.set(key, adapter);
  return adapter;
}

export function roleRecordAdapter(): RecordPickerAdapter {
  return roleAdapter;
}

const roleAdapter: RecordPickerAdapter = {
  async search(q, signal) {
    const page = await listRoles({
      q: trimmed(q),
      limit: RECORD_PICKER_LIMIT,
      offset: 0,
      signal,
    });
    return page.items.map(roleOption);
  },
  resolve(ids, signal) {
    return resolveEach(ids, async id => {
      const { role } = await getRole(id, { signal });
      return roleOption(role);
    });
  },
};

export function sourceRecordAdapter(): RecordPickerAdapter {
  return sourceAdapter;
}

const sourceAdapter: RecordPickerAdapter = {
  async search(q, signal) {
    const page = await listSources({
      q: trimmed(q),
      limit: RECORD_PICKER_LIMIT,
      offset: 0,
      signal,
    });
    return page.items.map(sourceOption);
  },
  resolve(ids, signal) {
    return resolveEach(ids, async id => {
      const { source } = await getSource(id, { signal });
      return sourceOption(source);
    });
  },
};

export function userGroupRecordAdapter(): RecordPickerAdapter {
  return groupAdapter;
}

const groupAdapter: RecordPickerAdapter = {
  async search(q, signal) {
    const page = await listUserGroups({
      q: trimmed(q),
      limit: RECORD_PICKER_LIMIT,
      offset: 0,
      signal,
    });
    return page.items.map(groupOption);
  },
  resolve(ids, signal) {
    return resolveEach(ids, async id => {
      const { group } = await getUserGroup(id, { signal });
      return groupOption(group);
    });
  },
};

export function entityRecordAdapter(
  status?: readonly EntityStatus[],
): RecordPickerAdapter {
  const key = (status ?? []).join("\0");
  const existing = entityAdapters.get(key);
  if (existing) return existing;
  const adapter: RecordPickerAdapter = {
    async search(q, signal) {
      const page = await listEntities({
        q: trimmed(q),
        status,
        limit: RECORD_PICKER_LIMIT,
        offset: 0,
        signal,
      });
      return page.items.map(entityOption);
    },
    resolve(ids, signal) {
      return resolveEach(ids, async id => {
        const { entity } = await getEntity(id, { signal });
        return entityOption(entity);
      });
    },
  };
  entityAdapters.set(key, adapter);
  return adapter;
}

export function entitySummaryRecordAdapter(
  purpose: "browse" | "membership" | "access_policy" = "browse",
): RecordPickerAdapter {
  return {
    async search(q, signal) {
      const page = await listEntitySummaries({
        q: trimmed(q),
        purpose,
        limit: RECORD_PICKER_LIMIT,
        offset: 0,
        signal,
      });
      return page.items.map((item) => ({
        id: item.id,
        name: item.name,
        key: item.table_name,
      }));
    },
    resolve(ids, signal) {
      return resolveEach(ids, async (id) => {
        const item = await getEntitySummary(id, { signal, purpose });
        return { id: item.id, name: item.name, key: item.table_name };
      });
    },
  };
}

export function dictionaryBindingAdapter(
  purpose: "entity" | "subject",
  entityId?: string,
): RecordPickerAdapter {
  return {
    async search(q, signal) {
      const result = await dictionaryOptions(
        purpose,
        entityId,
        { q: trimmed(q), limit: RECORD_PICKER_LIMIT },
        signal,
      );
      return result.items.map(dictionaryOption);
    },
    resolve(ids, signal) {
      return resolveEach(ids, async (dictionary_id) => {
        const result = await dictionaryOptions(purpose, entityId, { dictionary_id }, signal);
        return dictionaryOption(result.items[0]);
      });
    },
  };
}

export function dictionaryRecordAdapter(): RecordPickerAdapter {
  return dictionaryAdapter;
}

const dictionaryAdapter: RecordPickerAdapter = {
  async search(q, signal) {
    const page = await listDictionaries({
      q: trimmed(q),
      status: ["available"],
      limit: RECORD_PICKER_LIMIT,
      offset: 0,
      signal,
    });
    return page.items.map(dictionaryOption);
  },
  resolve(ids, signal) {
    return resolveEach(ids, async id => {
      const { dictionary } = await getDictionary(id, { signal });
      return dictionaryOption(dictionary);
    });
  },
};

export const catalogSourceAdapter: RecordPickerAdapter = {
  async search(q, signal) {
    return (await listCatalogSources({ q, limit: RECORD_PICKER_LIMIT, signal })).items;
  },
  resolve(ids, signal) {
    return resolveEach(ids, async source_id => {
      const page = await listCatalogSources({ source_id, signal });
      return page.items.find(item => item.id === source_id) ?? { id: source_id, error: "unavailable" };
    });
  },
};
