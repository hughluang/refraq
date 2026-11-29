"use client";

import {
  ActionIcon,
  Anchor,
  Badge,
  Button,
  Checkbox,
  Group,
  MultiSelect,
  SegmentedControl,
  Select,
  Stack,
  Table,
  Tabs,
  Text,
  Tooltip,
  UnstyledButton,
} from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
} from "react";

import { CreateListAction } from "@/components/access/CreateListAction";
import { ListTable } from "@/components/display/ListTable";
import { ListToolbar } from "@/components/display/ListToolbar";
import { RecordReference } from "@/components/display/RecordReference";
import { SelectionActionBar } from "@/components/display/SelectionActionBar";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import {
  ChevronDownIcon,
  ChevronUpIcon,
  SubchannelIcon,
  VersionsIcon,
} from "@/components/icons";
import { PageChrome } from "@/components/layout/PageChrome";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { fetchDomainTree } from "@/features/domains/api";
import { DomainAssignModal } from "@/features/domains/DomainAssignModal";
import { DomainTreeSelect } from "@/features/domains/DomainTreeSelect";
import type { DomainTreeResponse } from "@/features/domains/types";
import { EntityLifecycleCell } from "@/features/entities/EntityLifecycleCell";
import { EntityRowActions } from "@/features/entities/EntityRowActions";
import {
  addEntityTags,
  bulkSetEntityDomain,
  fetchEntityFacets,
  listEntities,
  removeEntityTags,
  setEntityDomain,
} from "@/features/entities/api";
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
} from "@/features/entities/entityListFilter";
import type { BusinessEntity, EntityFacets } from "@/features/entities/types";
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

export function EntityList() {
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
      { key: "group_by", type: "select", defaultValue: "none" },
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
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(
    () => new Set(),
  );

  const queryRef = useRef(query);
  queryRef.current = query;

  const statusQuery = query.multi("status");
  const tagIds = query.multi("tag_id");
  const tagMatch = query.select("tag_match") === "any" ? "any" : "all";
  const domainId = query.select("domain_id") || null;
  const uncategorized = query.select("uncategorized") === "true";
  const untagged = query.select("untagged") === "true";
  const publishStatus = query.multi("publish_status");
  const groupBy = query.select("group_by") === "domain" ? "domain" : "none";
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
      group_by: groupBy,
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
      groupBy,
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
    if (uncategorized) return "uncategorized";
    if (publishStatus.length === 1 && publishStatus[0] === "unpublished") {
      return "drafts";
    }
    if (statusQuery.length === 1 && statusQuery[0] === "deprecated") {
      return "deprecated";
    }
    if (statusQuery.length === 1 && statusQuery[0] === "serving") {
      return "serving";
    }
    if (
      statusQuery.length === 2 &&
      statusQuery.includes("not_serving") &&
      statusQuery.includes("serving") &&
      !domainId
    ) {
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
  const [domainModalInitial, setDomainModalInitial] = useState<string | null>(
    null,
  );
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
    queryRef.current.setFilter(
      "group_by",
      saved.group_by === "domain" ? "domain" : "none",
    );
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

  const handleTabChange = (val: string | null) => {
    if (!val) return;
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
    } else if (val === "uncategorized") {
      query.setFilter("status", DEFAULT_ENTITY_LIST_STATUSES);
      query.setFilter("domain_id", "");
      query.setFilter("uncategorized", "true");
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

  const allOnPageSelected =
    list.items.length > 0 && list.items.every((item) => checked.has(item.id));
  const someOnPageSelected =
    !allOnPageSelected && list.items.some((item) => checked.has(item.id));

  const toggleAllOnPage = () => {
    setChecked((prev) => {
      const next = new Set(prev);
      if (allOnPageSelected) {
        for (const item of list.items) next.delete(item.id);
      } else {
        for (const item of list.items) next.add(item.id);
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
      presentProblemNotification(t, err);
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

  const groupedRows = useMemo(() => {
    if (groupBy !== "domain") return null;
    const groups = new Map<
      string,
      { key: string; label: string; items: BusinessEntity[] }
    >();
    for (const item of list.items) {
      const key = item.domain?.id ?? "__uncategorized__";
      const label = item.domain
        ? item.domain.path.map((p) => p.name).join(" / ")
        : t("domains.uncategorized");
      const existing = groups.get(key);
      if (existing) {
        existing.items.push(item);
      } else {
        groups.set(key, {
          key,
          label,
          items: [item],
        });
      }
    }
    return [...groups.values()];
  }, [groupBy, list.items, t]);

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

  const columnCount = canEdit ? 7 : 6;

  const workingCount =
    (facets?.by_status?.not_serving ?? 0) + (facets?.by_status?.serving ?? 0);

  const renderEntityRow = (entity: BusinessEntity, index: number) => {
    const attrCount = entity.current_version?.attribute_count;
    const writerCount = entity.channel_links?.writer_count ?? 0;
    const readerCount = entity.channel_links?.reader_count ?? 0;
    const totalChannels = writerCount + readerCount;
    const visibleTags = entity.tags.slice(0, 3);
    const extraTags = entity.tags.slice(3);

    return (
      <Table.Tr key={entity.id}>
        {canEdit && (
          <Table.Td>
            <Checkbox
              size="xs"
              aria-label={entity.name}
              checked={checked.has(entity.id)}
              onChange={() => {}}
              onClick={(e) => toggleRow(entity.id, index, e)}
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
                (canOpenDomain ? (
                  <Anchor
                    href={`/console/domains/${entity.domain.id}`}
                    size="xs"
                    c="dimmed"
                  >
                    <Badge
                      size="xs"
                      variant="light"
                      color="gray"
                      tt="none"
                      leftSection={<VersionsIcon size={11} />}
                    >
                      {entity.domain.path.map((p) => p.name).join(" / ")}
                    </Badge>
                  </Anchor>
                ) : (
                  <Badge
                    size="xs"
                    variant="light"
                    color="gray"
                    tt="none"
                    leftSection={<VersionsIcon size={11} />}
                  >
                    {entity.domain.path.map((p) => p.name).join(" / ")}
                  </Badge>
                ))}
            </Group>
            {entity.description && (
              <Text size="xs" c="dimmed" lineClamp={1} maw={420}>
                {entity.description}
              </Text>
            )}
          </Stack>
        </Table.Td>
        <Table.Td>
          <EntityLifecycleCell entity={entity} />
        </Table.Td>
        <Table.Td>
          <Group gap={6} wrap="nowrap">
            {attrCount !== undefined && (
              <Badge size="xs" variant="outline" color="gray" tt="none">
                {t("entities.attrsCount", { count: attrCount })}
              </Badge>
            )}
            {totalChannels > 0 ? (
              <Anchor href={`/console/channels?entity_id=${entity.id}`}>
                <Badge
                  size="xs"
                  variant="light"
                  color="blue"
                  tt="none"
                  leftSection={<SubchannelIcon size={11} />}
                >
                  {t("entities.channelsCount", { count: totalChannels })}
                </Badge>
              </Anchor>
            ) : (
              <Text size="xs" c="dimmed">
                —
              </Text>
            )}
          </Group>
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
            canWrite={canEdit}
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
        <CreateListAction
          resource={ModuleId.entities}
          href="/console/entities/new"
        >
          {t("entities.create")}
        </CreateListAction>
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
                  {t("domains.uncategorized")} (
                  {facets?.uncategorized_count ?? 0})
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
                uncategorizedCount={
                  domainTree?.uncategorized_entity_count ??
                  facets?.uncategorized_count ??
                  0
                }
                countKind="entity"
                onChange={(next) => {
                  setAppliedId(null);
                  query.setFilter("domain_id", next.domainId ?? "");
                  query.setFilter(
                    "uncategorized",
                    next.uncategorized ? "true" : "",
                  );
                }}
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
              <SegmentedControl
                size="xs"
                value={groupBy}
                onChange={(val) =>
                  query.setFilter("group_by", val === "domain" ? "domain" : "none")
                }
                data={[
                  { value: "none", label: t("list.groupFlat") },
                  { value: "domain", label: t("list.groupByDomain") },
                ]}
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
              setDomainModalInitial(null);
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
            <CreateListAction
              resource={ModuleId.entities}
              href="/console/entities/new"
            >
              {t("entities.create")}
            </CreateListAction>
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
              <Table.Th>{t("entities.columns.lifecycle")}</Table.Th>
              <Table.Th>{t("entities.columns.structureLinks")}</Table.Th>
              <Table.Th>{t("entities.fields.tags")}</Table.Th>
              <Table.Th>{t("entities.fields.updatedAt")}</Table.Th>
              <Table.Th w={48} />
            </Table.Tr>
          }
        >
          {groupedRows
            ? groupedRows.map((group) => {
                const collapsed = collapsedGroups.has(group.key);
                return (
                  <Fragment key={group.key}>
                    <Table.Tr>
                      <Table.Td colSpan={columnCount}>
                        <UnstyledButton
                          w="100%"
                          onClick={() =>
                            setCollapsedGroups((prev) => {
                              const next = new Set(prev);
                              if (next.has(group.key)) next.delete(group.key);
                              else next.add(group.key);
                              return next;
                            })
                          }
                        >
                          <Group gap="xs" wrap="nowrap">
                            <ActionIcon size="xs" variant="subtle" color="gray">
                              {collapsed ? (
                                <ChevronDownIcon size={13} />
                              ) : (
                                <ChevronUpIcon size={13} />
                              )}
                            </ActionIcon>
                            <VersionsIcon size={14} />
                            <Text size="xs" fw={600}>
                              {group.label}
                            </Text>
                            <Badge size="xs" variant="light" color="gray">
                              {group.items.length}
                            </Badge>
                          </Group>
                        </UnstyledButton>
                      </Table.Td>
                    </Table.Tr>
                    {!collapsed &&
                      group.items.map((entity) =>
                        renderEntityRow(
                          entity,
                          list.items.findIndex((i) => i.id === entity.id),
                        ),
                      )}
                  </Fragment>
                );
              })
            : list.items.map((entity, index) => renderEntityRow(entity, index))}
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
