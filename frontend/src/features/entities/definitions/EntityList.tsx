"use client";

import {
  Anchor,
  Badge,
  Button,
  Checkbox,
  Group,
  MultiSelect,
  Select,
  Stack,
  Table,
  Tabs,
  Text,
  Tooltip,
} from "@mantine/core";
import { useCan, useNotification, usePermissions, useTranslate } from "@refinedev/core";
import { useSearchParams } from "next/navigation";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
} from "react";

import { CreateListAction } from "@/components/access/CreateListAction";
import {
  DirectionBadges,
  type DirectionBadgeItem,
} from "@/components/display/DirectionBadges";
import { ListTable } from "@/components/display/ListTable";
import { StatusBadge } from "@/components/display/StatusBadge";
import { presentEntityStatus } from "@/components/display/statusTone";
import { ListToolbar } from "@/components/display/ListToolbar";
import { RecordReference } from "@/components/display/RecordReference";
import { SelectionActionBar } from "@/components/display/SelectionActionBar";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { PageChrome } from "@/components/layout/PageChrome";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { fetchDomainTree } from "@/features/domains/api";
import { DomainAssignModal } from "@/features/domains/DomainAssignModal";
import { DomainIcon } from "@/features/domains/DomainIcon";
import { DomainTreeSelect } from "@/features/domains/DomainTreeSelect";
import { truncateMiddlePath } from "@/features/domains/treeUtils";
import type { DomainTreeResponse } from "@/features/domains/types";
import {
  EntityLifecycleStatus,
  EntityLifecycleVersion,
} from "@/features/entities/definitions/EntityLifecycleCell";
import { EntityRowActions } from "@/features/entities/definitions/EntityRowActions";
import { bulkTagFailureMessage } from "@/features/tags/bulkTagFailure";
import { canCreateEntity } from "@/features/identity/roles/permissionDependencies";
import {
  addEntityTags,
  bulkSetEntityDomain,
  fetchEntityFacets,
  listEntities,
  listEntitySummaries,
  removeEntityTags,
  setEntityDomain,
} from "@/features/entities/definitions/api";
import {
  DEFAULT_ENTITY_LIST_STATUSES,
  createEntitySavedFilter,
  deleteEntitySavedFilter,
  entityListIsFiltered,
  entityListRequest,
  loadEntitySavedFilters,
  patchEntitySavedFilter,
  rememberEntitySavedFilter,
  type EntitySavedFilter,
  type EntitySavedQuery,
} from "@/features/entities/definitions/entityListFilter";
import type { EntitySummary } from "@/features/entities/definitions/api";
import type {
  BusinessEntity,
  EntityChannelLinkTarget,
  EntityFacets,
} from "@/features/entities/definitions/types";
import { listTags } from "@/features/tags/api";
import { SavedViewsBar } from "@/features/tags/SavedViewsBar";
import { TagFacetPopover } from "@/features/tags/TagFacetPopover";
import { TagNameBadge } from "@/features/tags/TagNameBadge";
import { useConsolePagedList } from "@/hooks/useConsolePagedList";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { useListQuery } from "@/hooks/useListQuery";
import type { ListPresentation } from "@/lib/list-state";
import type { PageQuery } from "@/lib/pagination";

const PAGE_SIZE = 50;
const NO_TAG_IDS: readonly string[] = [];
const NO_PUB_STATUSES: readonly string[] = [];

function channelDirectionItems(
  entity: BusinessEntity,
  labelFor: (key: string) => string,
): DirectionBadgeItem[] {
  const item = (
    target: EntityChannelLinkTarget,
    direction: "write" | "read",
  ): DirectionBadgeItem => {
    const inaccessible = target.inaccessible === true || !target.name;
    return {
      id: `${direction}:${target.channel_id}`,
      direction,
      label: inaccessible
        ? labelFor("entities.channelRestricted")
        : target.name!,
      href: inaccessible ? undefined : `/console/channels/${target.channel_id}`,
    };
  };
  return [
    ...(entity.channel_links?.writes ?? []).map((target) => item(target, "write")),
    ...(entity.channel_links?.reads ?? []).map((target) => item(target, "read")),
  ];
}

type Gate = "reading" | "ready" | "failed";
type BulkVerb = "add" | "remove";
type TriageTab = "working" | "serving" | "drafts" | "uncategorized" | "deprecated";

function ExistingTagPicker({
  label,
  emptyLabel,
  value,
  onChange,
}: {
  label: string;
  emptyLabel: string;
  value: string[];
  onChange: (ids: string[]) => void;
}) {
  const [search, setSearch] = useState("");
  const [matches, setMatches] = useState<{ id: string; name: string }[]>([]);
  const [labels, setLabels] = useState<Map<string, string>>(() => new Map());

  useEffect(() => {
    const needle = search.trim();
    if (needle === "") {
      setMatches([]);
      return;
    }
    let cancelled = false;
    void listTags({ q: needle, limit: 8 })
      .then((page) => {
        if (cancelled) return;
        const found = page.items.map((item) => ({
          id: item.id,
          name: item.name,
        }));
        setMatches(found);
        setLabels((current) => {
          const next = new Map(current);
          for (const tag of found) next.set(tag.id, tag.name);
          return next;
        });
      })
      .catch(() => {
        if (!cancelled) setMatches([]);
      });
    return () => {
      cancelled = true;
    };
  }, [search]);

  const data = useMemo(() => {
    const byId = new Map<string, string>();
    for (const id of value) byId.set(id, labels.get(id) ?? id);
    for (const tag of matches) byId.set(tag.id, tag.name);
    return [...byId].map(([id, name]) => ({ value: id, label: name }));
  }, [labels, matches, value]);

  return (
    <MultiSelect
      aria-label={label}
      placeholder={value.length === 0 ? label : undefined}
      data={data}
      value={value}
      onChange={onChange}
      searchValue={search}
      onSearchChange={setSearch}
      searchable
      hidePickedOptions
      filter={({ options }) => options}
      nothingFoundMessage={search.trim() === "" ? undefined : emptyLabel}
    />
  );
}

function entityRecordTab(
  entityId: string,
  canData: boolean,
): string {
  return canData
    ? `/console/entities/${entityId}?tab=data`
    : `/console/entities/${entityId}?tab=access`;
}

function EntitySummaryList({
  canData,
  membership,
  accessPolicy,
  showBack,
}: {
  canData: boolean;
  membership: boolean;
  accessPolicy: boolean;
  showBack?: boolean;
}) {
  const t = useTranslate();
  const query = useListQuery();
  const purpose = membership ? "membership" : accessPolicy ? "access_policy" : "browse";
  const search = query.search;
  const list = useConsolePagedList<EntitySummary>({
    pageSize: PAGE_SIZE,
    page: query.page,
    onPageChange: query.setPage,
    filtered: query.isFiltered,
    resetDeps: [purpose, search],
    fetch: useCallback(
      async ({ limit, offset }: PageQuery) =>
        listEntitySummaries({
          limit,
          offset,
          purpose,
          q: search.trim() || undefined,
        }),
      [purpose, search],
    ),
  });
  return (
    <PageChrome
      title={t("entities.title")}
      actions={
        showBack ? (
          <Button component={ConsoleLink} href="/console/entities" size="sm" variant="default">
            {t("entities.backToList")}
          </Button>
        ) : undefined
      }
    >
      <ListToolbar query={query} searchPlaceholder={t("entities.search")} />
      <ListTable
        list={list}
        columnCount={3}
        emptyMessage={t("entities.list.empty")}
        head={
          <Table.Tr>
            <Table.Th>{t("entities.fields.name")}</Table.Th>
            <Table.Th>{t("entities.columns.status")}</Table.Th>
            <Table.Th>{t("entities.fields.tableName")}</Table.Th>
          </Table.Tr>
        }
      >
        {list.items.map((entity) => {
          const status = presentEntityStatus(entity.status);
          const href = membership
            ? `/console/entities/${entity.id}?tab=memberships`
            : accessPolicy
              ? `/console/entities/${entity.id}?tab=access`
              : entityRecordTab(entity.id, canData);
          return (
            <Table.Tr key={entity.id}>
              <Table.Td>
                <RecordReference
                  href={href}
                  name={entity.name}
                  recordKey={entity.table_name}
                />
              </Table.Td>
              <Table.Td>
                <StatusBadge tone={status.tone} labelKey={status.labelKey} />
              </Table.Td>
              <Table.Td>{entity.table_name}</Table.Td>
            </Table.Tr>
          );
        })}
      </ListTable>
    </PageChrome>
  );
}

export function EntityList() {
  const { data: permissions, isLoading } = usePermissions<string[]>({});
  const searchParams = useSearchParams();
  if (isLoading || !Array.isArray(permissions)) return null;
  const membership = permissions.includes("entity:membership_manage");
  const membershipView = membership && searchParams.get("view") === "memberships";
  if (!permissions.includes("entity:read") || membershipView) {
    return (
      <EntitySummaryList
        canData={permissions.includes("entity:data_read")}
        membership={membership}
        accessPolicy={
          permissions.includes("entity:access_manage") ||
          permissions.includes("entity:access_manage_assigned")
        }
        showBack={membershipView && permissions.includes("entity:read")}
      />
    );
  }
  return (
    <EntityDefinitionList
      membership={membership}
      permissions={permissions}
    />
  );
}

function EntityDefinitionList({
  membership,
  permissions,
}: {
  membership: boolean;
  permissions: string[];
}) {
  const t = useTranslate();
  const { open } = useNotification();
  const showInstant = useShowInstant();
  const { data: canWrite } = useCan({
    resource: ModuleId.entities,
    action: ModuleAction.edit,
  });
  const { data: canReadDomains } = useCan({
    resource: ModuleId.domains,
    action: ModuleAction.list,
  });
  const canEdit = Boolean(canWrite?.can);
  const canCreate = canCreateEntity(permissions);
  const canOpenDomain = Boolean(canReadDomains?.can);

  const query = useListQuery({
    filters: [
      {
        key: "status",
        type: "multi",
        defaultValue: DEFAULT_ENTITY_LIST_STATUSES,
      },
      { key: "tag_id", type: "multi", defaultValue: NO_TAG_IDS },
      { key: "tag_match", type: "select", defaultValue: "all" },
      { key: "domain_id", type: "select", defaultValue: "" },
      { key: "uncategorized", type: "select", defaultValue: "" },
      { key: "untagged", type: "select", defaultValue: "" },
      { key: "publish_status", type: "multi", defaultValue: NO_PUB_STATUSES },
      { key: "sort", type: "select", defaultValue: "updated_desc" },
    ],
  });

  const arrivedWithQuery = useRef(query.initialSearch !== "").current;
  const [gate, setGate] = useState<Gate>(arrivedWithQuery ? "ready" : "reading");
  const [attempt, setAttempt] = useState(0);
  const [filters, setFilters] = useState<EntitySavedFilter[]>([]);
  const [rememberedId, setRememberedId] = useState<string | null>(null);
  const [appliedId, setAppliedId] = useState<string | null>(null);
  const [savingView, setSavingView] = useState(false);

  const [facets, setFacets] = useState<EntityFacets | null>(null);
  const [domainTree, setDomainTree] = useState<DomainTreeResponse | null>(null);

  const queryRef = useRef(query);
  queryRef.current = query;

  const statusQuery = query.multi("status");
  const tagIds = query.multi("tag_id");
  const tagMatch = query.select("tag_match") === "any" ? "any" : "all";
  const domainId = query.select("domain_id") || null;
  const uncategorized = query.select("uncategorized") === "true";
  const untagged = query.select("untagged") === "true";
  const publishStatus = query.multi("publish_status");
  const sort = (query.select("sort") || "updated_desc") as
    | "created_desc"
    | "updated_desc"
    | "name_asc";

  const currentSavedQuery = useMemo<EntitySavedQuery>(
    () => ({
      q: query.search.trim(),
      status: statusQuery as EntitySavedQuery["status"],
      tag_ids: [...tagIds],
      tag_match: tagMatch,
      domain_id: domainId,
      uncategorized,
      untagged,
      publish_status: [...publishStatus],
      sort,
    }),
    [
      query.search,
      statusQuery,
      tagIds,
      tagMatch,
      domainId,
      uncategorized,
      untagged,
      publishStatus,
      sort,
    ],
  );

  const hasActiveFilters = useMemo(
    () =>
      entityListIsFiltered(query.search, statusQuery, tagIds) ||
      Boolean(domainId) ||
      uncategorized ||
      untagged ||
      publishStatus.length > 0,
    [
      query.search,
      statusQuery,
      tagIds,
      domainId,
      uncategorized,
      untagged,
      publishStatus.length,
    ],
  );

  const activeTriageTab: TriageTab | null = useMemo(() => {
    const isDefaultStatus =
      statusQuery.length === DEFAULT_ENTITY_LIST_STATUSES.length &&
      DEFAULT_ENTITY_LIST_STATUSES.every((status) => statusQuery.includes(status));
    if (uncategorized && !domainId && publishStatus.length === 0 && isDefaultStatus) {
      return "uncategorized";
    }
    if (publishStatus.length === 1 && publishStatus[0] === "unpublished") {
      return "drafts";
    }
    if (statusQuery.length === 1 && statusQuery[0] === "deprecated") {
      return "deprecated";
    }
    if (statusQuery.length === 1 && statusQuery[0] === "serving") {
      return "serving";
    }
    if (isDefaultStatus && !domainId && !uncategorized) {
      return "working";
    }
    return null;
  }, [uncategorized, publishStatus, statusQuery, domainId]);

  const selectionScope = `${query.page}\0${query.search}\0${statusQuery.join("\0")}\0${tagIds.join("\0")}\0${domainId ?? ""}\0${uncategorized}\0${untagged}`;
  const [checked, setChecked] = useState<ReadonlySet<string>>(() => new Set());
  const [selectionScopeSeen, setSelectionScopeSeen] = useState(selectionScope);
  const lastClickedIndex = useRef<number | null>(null);

  if (selectionScope !== selectionScopeSeen) {
    setSelectionScopeSeen(selectionScope);
    if (checked.size > 0) setChecked(new Set());
    lastClickedIndex.current = null;
  }

  const [bulkTagVerb, setBulkTagVerb] = useState<BulkVerb | null>(null);
  const [bulkTagIds, setBulkTagIds] = useState<string[]>([]);
  const [applying, setApplying] = useState(false);

  const [domainModalTargets, setDomainModalTargets] = useState<
    string[] | null
  >(null);
  const [domainModalInitial, setDomainModalInitial] = useState<
    string | null | undefined
  >(undefined);
  const [savingDomain, setSavingDomain] = useState(false);

  const applySavedQuery = useCallback((saved: EntitySavedQuery) => {
    queryRef.current.setSearch(saved.q ?? "");
    queryRef.current.setFilter(
      "status",
      saved.status?.length ? saved.status : DEFAULT_ENTITY_LIST_STATUSES,
    );
    queryRef.current.setFilter("tag_id", saved.tag_ids ?? []);
    queryRef.current.setFilter(
      "tag_match",
      saved.tag_match === "any" ? "any" : "all",
    );
    queryRef.current.setFilter("domain_id", saved.domain_id ?? "");
    queryRef.current.setFilter(
      "uncategorized",
      saved.uncategorized ? "true" : "",
    );
    queryRef.current.setFilter("untagged", saved.untagged ? "true" : "");
    queryRef.current.setFilter("publish_status", saved.publish_status ?? []);
    queryRef.current.setFilter("sort", saved.sort ?? "updated_desc");
  }, []);

  const loadAux = useCallback(
    async (signal?: AbortSignal) => {
      const [fRes, tRes] = await Promise.allSettled([
        fetchEntityFacets({ signal }),
        fetchDomainTree({ signal }),
      ]);
      if (signal?.aborted) return;
      if (fRes.status === "fulfilled") {
        setFacets(fRes.value);
      } else {
        presentProblemNotification(t, fRes.reason);
      }
      if (tRes.status === "fulfilled") {
        setDomainTree(tRes.value);
      } else {
        presentProblemNotification(t, tRes.reason);
      }
    },
    [t],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadAux(controller.signal);
    return () => controller.abort();
  }, [loadAux]);

  useEffect(() => {
    let active = true;
    void loadEntitySavedFilters()
      .then((loaded) => {
        if (!active) return;
        setFilters(loaded.filters);
        setRememberedId(loaded.rememberedId);
        if (!arrivedWithQuery && loaded.rememberedId) {
          const remembered = loaded.filters.find(
            (item) => item.id === loaded.rememberedId,
          );
          if (remembered) {
            setAppliedId(remembered.id);
            applySavedQuery(remembered.query);
          }
        }
        setGate("ready");
      })
      .catch(() => {
        if (!active) return;
        setGate("failed");
      });
    return () => {
      active = false;
    };
  }, [arrivedWithQuery, attempt, applySavedQuery]);

  const list = useConsolePagedList<BusinessEntity>({
    pageSize: PAGE_SIZE,
    page: query.page,
    onPageChange: query.setPage,
    enabled: gate === "ready",
    filtered: hasActiveFilters,
    resetDeps: [
      gate,
      query.search,
      statusQuery,
      tagIds,
      tagMatch,
      domainId,
      uncategorized,
      untagged,
      publishStatus,
      sort,
    ],
    fetch: useCallback(
      async ({ limit, offset }: PageQuery) => {
        const request = entityListRequest({
          q: query.search,
          statuses: statusQuery,
          tagIds,
          tagMatch,
          domainId,
          uncategorized,
          untagged,
          publishStatus,
          sort,
          limit,
          offset,
        });
        if (!request) return { items: [], total: 0, limit, offset };
        return listEntities(request);
      },
      [
        query.search,
        statusQuery,
        tagIds,
        tagMatch,
        domainId,
        uncategorized,
        untagged,
        publishStatus,
        sort,
      ],
    ),
  });

  const reloadAll = useCallback(() => {
    void list.reload();
    void loadAux();
  }, [list, loadAux]);

  const selectDomainFilter = (next: {
    domainId: string | null;
    uncategorized: boolean;
  }) => {
    setAppliedId(null);
    if (next.uncategorized) {
      query.setFilter("status", DEFAULT_ENTITY_LIST_STATUSES);
      query.setFilter("publish_status", []);
      query.setFilter("domain_id", "");
      query.setFilter("uncategorized", "true");
      return;
    }
    query.setFilter("domain_id", next.domainId ?? "");
    query.setFilter("uncategorized", "");
  };

  const handleTabChange = (val: string | null) => {
    if (!val) return;
    if (val === "uncategorized") {
      selectDomainFilter({ domainId: null, uncategorized: true });
      return;
    }
    setAppliedId(null);
    query.setFilter("uncategorized", "");
    query.setFilter("publish_status", []);
    if (val === "working") {
      query.setFilter("status", DEFAULT_ENTITY_LIST_STATUSES);
      query.setFilter("domain_id", "");
    } else if (val === "serving") {
      query.setFilter("status", ["serving"]);
    } else if (val === "drafts") {
      query.setFilter("status", DEFAULT_ENTITY_LIST_STATUSES);
      query.setFilter("publish_status", ["unpublished"]);
    } else if (val === "deprecated") {
      query.setFilter("status", ["deprecated"]);
    }
  };

  const resetAllFilters = () => {
    setAppliedId(null);
    query.setSearch("");
    query.setFilter("status", DEFAULT_ENTITY_LIST_STATUSES);
    query.setFilter("tag_id", []);
    query.setFilter("tag_match", "all");
    query.setFilter("domain_id", "");
    query.setFilter("uncategorized", "");
    query.setFilter("untagged", "");
    query.setFilter("publish_status", []);
  };

  const toggleRow = (
    id: string,
    index: number,
    e?: MouseEvent<HTMLInputElement>,
  ) => {
    setChecked((prev) => {
      const next = new Set(prev);
      if (e?.shiftKey && lastClickedIndex.current !== null) {
        const start = Math.min(lastClickedIndex.current, index);
        const end = Math.max(lastClickedIndex.current, index);
        const shouldSelect = !prev.has(id);
        for (let i = start; i <= end; i += 1) {
          const row = list.items[i];
          if (!row) continue;
          if (shouldSelect) next.add(row.id);
          else next.delete(row.id);
        }
      } else {
        if (next.has(id)) next.delete(id);
        else next.add(id);
      }
      return next;
    });
    lastClickedIndex.current = index;
  };

  const selectableOnPage = list.items.filter(
    (item) => item.management_capabilities?.definition,
  );
  const allOnPageSelected =
    selectableOnPage.length > 0 &&
    selectableOnPage.every((item) => checked.has(item.id));
  const someOnPageSelected =
    !allOnPageSelected && selectableOnPage.some((item) => checked.has(item.id));

  const toggleAllOnPage = () => {
    setChecked((prev) => {
      const next = new Set(prev);
      if (allOnPageSelected) {
        for (const item of selectableOnPage) next.delete(item.id);
      } else {
        for (const item of selectableOnPage) next.add(item.id);
      }
      return next;
    });
  };

  const confirmBulkTags = async () => {
    if (!bulkTagVerb || bulkTagIds.length === 0 || checked.size === 0) return;
    setApplying(true);
    try {
      const payload = {
        entity_ids: [...checked],
        tag_ids: bulkTagIds,
      };
      if (bulkTagVerb === "add") {
        await addEntityTags(payload);
      } else {
        await removeEntityTags(payload);
      }
      open?.({
        type: "success",
        message:
          bulkTagVerb === "add"
            ? t("entities.bulk.added")
            : t("entities.bulk.removed"),
      });
      setBulkTagVerb(null);
      setBulkTagIds([]);
      setChecked(new Set());
      reloadAll();
    } catch (err) {
      const namesById = new Map(list.items.map((item) => [item.id, item.name]));
      open?.({
        type: "error",
        message: bulkTagFailureMessage(t, err, namesById),
      });
    } finally {
      setApplying(false);
    }
  };

  const confirmDomainAssign = async (targetDomainId: string | null) => {
    if (!domainModalTargets || domainModalTargets.length === 0) return;
    setSavingDomain(true);
    try {
      if (domainModalTargets.length === 1) {
        await setEntityDomain(domainModalTargets[0]!, targetDomainId);
      } else {
        await bulkSetEntityDomain(domainModalTargets, targetDomainId);
      }
      open?.({
        type: "success",
        message: t("domains.assignSaved", { count: domainModalTargets.length }),
      });
      setDomainModalTargets(null);
      setChecked(new Set());
      reloadAll();
    } catch (err) {
      presentProblemNotification(t, err);
    } finally {
      setSavingDomain(false);
    }
  };

  const effectiveList = useMemo(
    () =>
      gate === "reading"
        ? {
            ...list,
            presentation: {
              state: "loading",
              refreshing: false,
            } satisfies ListPresentation,
          }
        : list,
    [gate, list],
  );

  const columnCount = canEdit ? 9 : 8;

  const workingCount =
    (facets?.by_status?.not_serving ?? 0) + (facets?.by_status?.serving ?? 0);
  const uncategorizedCount =
    facets?.uncategorized_count ?? domainTree?.uncategorized_entity_count ?? 0;

  const renderEntityRow = (entity: BusinessEntity, index: number) => {
    const attrCount = entity.current_version?.attribute_count;
    const channelItems = channelDirectionItems(entity, t);
    const visibleTags = entity.tags.slice(0, 3);
    const extraTags = entity.tags.slice(3);

    return (
      <Table.Tr key={entity.id}>
        {canEdit && (
          <Table.Td>
            <Checkbox
              size="xs"
              aria-label={t("entities.bulk.select", { name: entity.name })}
              checked={checked.has(entity.id)}
              disabled={!entity.management_capabilities?.definition}
              onChange={() => {}}
              onClick={(e) => {
                if (!entity.management_capabilities?.definition) return;
                toggleRow(entity.id, index, e);
              }}
            />
          </Table.Td>
        )}
        <Table.Td>
          <Stack gap={2}>
            <Group gap="xs" wrap="nowrap">
              <RecordReference
                href={`/console/entities/${entity.id}`}
                name={entity.name}
                recordKey={entity.table_name}
              />
              {entity.domain &&
                (() => {
                  const fullPath = entity.domain.path
                    .map((p) => p.name)
                    .join(" / ");
                  const displayPath = truncateMiddlePath(fullPath);
                  const badge = (
                    <Badge
                      size="xs"
                      variant="light"
                      color="gray"
                      tt="none"
                      leftSection={<DomainIcon size={11} />}
                    >
                      {displayPath}
                    </Badge>
                  );
                  const badgeWithTooltip =
                    displayPath !== fullPath ? (
                      <Tooltip label={fullPath} withArrow>
                        {badge}
                      </Tooltip>
                    ) : (
                      badge
                    );
                  return canOpenDomain ? (
                    <Anchor
                      href={`/console/domains/${entity.domain.id}`}
                      size="xs"
                      c="dimmed"
                    >
                      {badgeWithTooltip}
                    </Anchor>
                  ) : (
                    badgeWithTooltip
                  );
                })()}
            </Group>
            {entity.description && (
              <Text size="xs" c="dimmed" lineClamp={1} maw={420}>
                {entity.description}
              </Text>
            )}
          </Stack>
        </Table.Td>
        <Table.Td>
          <EntityLifecycleStatus entity={entity} />
        </Table.Td>
        <Table.Td>
          <EntityLifecycleVersion entity={entity} />
        </Table.Td>
        <Table.Td>
          {attrCount === undefined ? (
            <Text size="xs" c="dimmed">
              —
            </Text>
          ) : (
            <Text size="xs">{attrCount}</Text>
          )}
        </Table.Td>
        <Table.Td>
          <DirectionBadges items={channelItems} />
        </Table.Td>
        <Table.Td>
          {entity.tags.length === 0 ? (
            <Text size="xs" c="dimmed">
              —
            </Text>
          ) : (
            <Group gap={4} wrap="wrap">
              {visibleTags.map((tag) => (
                <TagNameBadge key={tag.id} name={tag.name} />
              ))}
              {extraTags.length > 0 && (
                <Tooltip
                  label={extraTags.map((item) => item.name).join(", ")}
                  withArrow
                >
                  <Badge size="xs" variant="light" color="gray">
                    +{extraTags.length}
                  </Badge>
                </Tooltip>
              )}
            </Group>
          )}
        </Table.Td>
        <Table.Td>
          <Text size="xs" c="dimmed" style={{ whiteSpace: "nowrap" }}>
            {showInstant(entity.updated_at)}
          </Text>
        </Table.Td>
        <Table.Td>
          <EntityRowActions
            entity={entity}
            canWrite={Boolean(entity.management_capabilities?.definition)}
            onChanged={reloadAll}
            onMoveDomain={() => {
              setDomainModalInitial(entity.domain?.id ?? null);
              setDomainModalTargets([entity.id]);
            }}
          />
        </Table.Td>
      </Table.Tr>
    );
  };

  return (
    <PageChrome
      title={t("entities.title")}
      actions={
        <Group gap="xs">
          {membership ? (
            <Button
              component={ConsoleLink}
              href="/console/entities?view=memberships"
              size="sm"
              variant="light"
            >
              {t("entities.list.manageMembers")}
            </Button>
          ) : null}
          {canCreate ? (
            <CreateListAction
              resource={ModuleId.entities}
              href="/console/entities/new"
            >
              {t("entities.create")}
            </CreateListAction>
          ) : null}
        </Group>
      }
    >
      <Stack gap="xs">
        {gate === "failed" ? (
          <Group justify="space-between" wrap="wrap">
            <Text size="sm" c="red">
              {t("savedFilters.loadFailed")}
            </Text>
            <Button
              size="xs"
              variant="default"
              onClick={() => {
                setGate("reading");
                setAttempt((value) => value + 1);
              }}
            >
              {t("common.retry")}
            </Button>
          </Group>
        ) : (
          <Group justify="space-between" wrap="wrap" gap="xs">
            <Tabs
              value={activeTriageTab}
              onChange={handleTabChange}
              variant="pills"
            >
              <Tabs.List>
                <Tabs.Tab value="working">
                  {t("entities.triage.working")} ({workingCount})
                </Tabs.Tab>
                <Tabs.Tab value="serving">
                  {t("entities.triage.serving")} (
                  {facets?.by_status?.serving ?? 0})
                </Tabs.Tab>
                <Tabs.Tab value="drafts">
                  {t("entities.triage.drafts")} (
                  {facets?.by_publish_status?.unpublished ?? 0})
                </Tabs.Tab>
                <Tabs.Tab value="uncategorized">
                  {t("domains.uncategorized")} ({uncategorizedCount})
                </Tabs.Tab>
                <Tabs.Tab value="deprecated">
                  {t("entities.triage.deprecated")} (
                  {facets?.by_status?.deprecated ?? 0})
                </Tabs.Tab>
              </Tabs.List>
            </Tabs>

            <SavedViewsBar
              views={filters.map((f) => ({
                id: f.id,
                name: f.name,
                isDefault: f.id === rememberedId,
              }))}
              activeViewId={appliedId}
              hasActiveFilters={hasActiveFilters}
              saving={savingView}
              onSelect={(id) => {
                const found = filters.find((item) => item.id === id);
                if (!found) return;
                setAppliedId(found.id);
                applySavedQuery(found.query);
              }}
              onSaveNew={async (name) => {
                setSavingView(true);
                try {
                  const res = await createEntitySavedFilter(
                    name,
                    currentSavedQuery,
                  );
                  setFilters((prev) => [
                    ...prev,
                    {
                      id: res.saved_filter.id,
                      name: res.saved_filter.name,
                      query: res.saved_filter.query,
                    },
                  ]);
                  setAppliedId(res.saved_filter.id);
                } catch (err) {
                  presentProblemNotification(t, err);
                } finally {
                  setSavingView(false);
                }
              }}
              onRename={async (id, name) => {
                const target = filters.find((item) => item.id === id);
                if (!target) return;
                try {
                  const res = await patchEntitySavedFilter(id, {
                    name,
                    query: target.query,
                  });
                  setFilters((prev) =>
                    prev.map((item) =>
                      item.id === id
                        ? { ...item, name: res.saved_filter.name }
                        : item,
                    ),
                  );
                } catch (err) {
                  presentProblemNotification(t, err);
                }
              }}
              onSetDefault={async (id) => {
                try {
                  await rememberEntitySavedFilter(id);
                  setRememberedId(id);
                } catch (err) {
                  presentProblemNotification(t, err);
                }
              }}
              onDelete={async (id) => {
                try {
                  await deleteEntitySavedFilter(id);
                  setFilters((prev) => prev.filter((item) => item.id !== id));
                  if (appliedId === id) setAppliedId(null);
                  if (rememberedId === id) setRememberedId(null);
                } catch (err) {
                  presentProblemNotification(t, err);
                }
              }}
            />
          </Group>
        )}

        <ListToolbar
          query={query}
          searchPlaceholder={t("entities.search")}
          extra={
            <Group gap="xs" wrap="wrap">
              <DomainTreeSelect
                tree={domainTree?.domains ?? []}
                value={domainId}
                uncategorized={uncategorized}
                uncategorizedCount={uncategorizedCount}
                countKind="entity"
                onChange={selectDomainFilter}
              />
              <TagFacetPopover
                facetTags={facets?.top_tags ?? []}
                selectedTagIds={[...tagIds]}
                tagMatch={tagMatch}
                untagged={untagged}
                untaggedCount={facets?.untagged_count ?? 0}
                onChangeTags={(next) => {
                  setAppliedId(null);
                  query.setFilter("tag_id", next);
                }}
                onChangeMatch={(next) => {
                  setAppliedId(null);
                  query.setFilter("tag_match", next);
                }}
                onChangeUntagged={(next) => {
                  setAppliedId(null);
                  query.setFilter("untagged", next ? "true" : "");
                }}
              />
              <Select
                size="xs"
                w={150}
                value={sort}
                onChange={(val) =>
                  query.setFilter("sort", val ?? "updated_desc")
                }
                data={[
                  { value: "updated_desc", label: t("list.sortUpdatedDesc") },
                  { value: "created_desc", label: t("list.sortCreatedDesc") },
                  { value: "name_asc", label: t("list.sortNameAsc") },
                ]}
              />
            </Group>
          }
        />

        {canEdit && (
          <SelectionActionBar
            selectedCount={checked.size}
            onMoveDomain={() => {
              setDomainModalInitial(undefined);
              setDomainModalTargets([...checked]);
            }}
            onAddTags={() => {
              setBulkTagIds([]);
              setBulkTagVerb("add");
            }}
            onRemoveTags={() => {
              setBulkTagIds([]);
              setBulkTagVerb("remove");
            }}
            onClear={() => setChecked(new Set())}
          />
        )}

        <ListTable
          list={effectiveList}
          columnCount={columnCount}
          emptyMessage={t("entities.list.empty")}
          emptyAction={
            canCreate ? (
              <CreateListAction
                resource={ModuleId.entities}
                href="/console/entities/new"
              >
                {t("entities.create")}
              </CreateListAction>
            ) : null
          }
          noMatchMessage={t("entities.list.noMatch")}
          onClearFilters={resetAllFilters}
          head={
            <Table.Tr>
              {canEdit && (
                <Table.Th w={36}>
                  <Checkbox
                    size="xs"
                    aria-label={t("entities.bulk.selectPage")}
                    checked={allOnPageSelected}
                    indeterminate={someOnPageSelected}
                    onChange={toggleAllOnPage}
                    disabled={list.items.length === 0}
                  />
                </Table.Th>
              )}
              <Table.Th>{t("entities.fields.name")}</Table.Th>
              <Table.Th>{t("entities.columns.status")}</Table.Th>
              <Table.Th>{t("entities.columns.version")}</Table.Th>
              <Table.Th>{t("entities.columns.attributes")}</Table.Th>
              <Table.Th>{t("entities.columns.channels")}</Table.Th>
              <Table.Th>{t("entities.fields.tags")}</Table.Th>
              <Table.Th>{t("entities.fields.updatedAt")}</Table.Th>
              <Table.Th w={48} />
            </Table.Tr>
          }
        >
          {list.items.map((entity, index) => renderEntityRow(entity, index))}
        </ListTable>
      </Stack>

      <ConfirmActionModal
        opened={bulkTagVerb !== null}
        onClose={() => {
          setBulkTagVerb(null);
          setBulkTagIds([]);
        }}
        title={
          bulkTagVerb === "add"
            ? t("entities.bulk.addTitle")
            : t("entities.bulk.removeTitle")
        }
        confirmLabel={
          bulkTagVerb === "add"
            ? t("entities.bulk.confirmAdd")
            : t("entities.bulk.confirmRemove")
        }
        confirmDisabled={bulkTagIds.length === 0}
        loading={applying}
        onConfirm={confirmBulkTags}
      >
        <ExistingTagPicker
          label={t("entities.bulk.tags")}
          emptyLabel={t("entities.list.tagNone")}
          value={bulkTagIds}
          onChange={setBulkTagIds}
        />
      </ConfirmActionModal>

      <DomainAssignModal
        opened={domainModalTargets !== null}
        count={domainModalTargets?.length ?? 0}
        tree={domainTree?.domains ?? []}
        initialDomainId={domainModalInitial}
        countKind="entity"
        saving={savingDomain}
        onClose={() => setDomainModalTargets(null)}
        onConfirm={confirmDomainAssign}
      />
    </PageChrome>
  );
}
