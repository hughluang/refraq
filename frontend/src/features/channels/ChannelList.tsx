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
  ThemeIcon,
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
import { StatusBadge } from "@/components/display/StatusBadge";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import {
  ChevronDownIcon,
  ChevronUpIcon,
  CloseIcon,
  VersionsIcon,
} from "@/components/icons";
import { PageChrome } from "@/components/layout/PageChrome";
import { ChannelRowActions } from "@/features/channels/ChannelRowActions";
import {
  addChannelTags,
  bulkSetChannelDomain,
  fetchChannelFacets,
  listChannels,
  removeChannelTags,
  setChannelDomain,
} from "@/features/channels/api";
import {
  channelListRequest,
  createChannelSavedFilter,
  deleteChannelSavedFilter,
  loadChannelSavedFilters,
  patchChannelSavedFilter,
  rememberChannelSavedFilter,
  type ChannelSavedFilter,
  type ChannelSavedQuery,
} from "@/features/channels/channelListFilter";
import { familyTint, nodeTypeIcon } from "@/features/channels/nodeVisual";
import type { Channel, ChannelFacets } from "@/features/channels/types";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { fetchDomainTree } from "@/features/domains/api";
import { DomainAssignModal } from "@/features/domains/DomainAssignModal";
import { DomainTreeSelect } from "@/features/domains/DomainTreeSelect";
import type { DomainTreeResponse } from "@/features/domains/types";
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

type Gate = "reading" | "ready" | "failed";
type BulkVerb = "add" | "remove";
type TriageTab =
  | "all"
  | "active"
  | "failing"
  | "drafts"
  | "uncategorized"
  | "inactive";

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

function triggerLabelKey(triggerType: string): string {
  switch (triggerType) {
    case "trigger.scheduled":
      return "channels.trigger.scheduled";
    case "trigger.inbound":
      return "channels.trigger.inbound";
    case "trigger.subchannel":
      return "channels.trigger.subchannel";
    case "trigger.manual":
      return "channels.trigger.manual";
    case "trigger.error":
      return "channels.trigger.error";
    default:
      return "channels.trigger.none";
  }
}

export function ChannelList() {
  const t = useTranslate();
  const { open } = useNotification();
  const showInstant = useShowInstant();
  const { data: canWrite } = useCan({
    resource: ModuleId.channels,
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
      { key: "active", type: "select", defaultValue: "" },
      { key: "tag_id", type: "multi", defaultValue: NO_TAG_IDS },
      { key: "tag_match", type: "select", defaultValue: "all" },
      { key: "domain_id", type: "select", defaultValue: "" },
      { key: "uncategorized", type: "select", defaultValue: "" },
      { key: "untagged", type: "select", defaultValue: "" },
      { key: "trigger_type", type: "select", defaultValue: "" },
      { key: "health", type: "select", defaultValue: "" },
      { key: "entity_id", type: "select", defaultValue: "" },
      { key: "group_by", type: "select", defaultValue: "none" },
      { key: "sort", type: "select", defaultValue: "updated_desc" },
    ],
  });

  const arrivedWithQuery = useRef(query.initialSearch !== "").current;
  const [gate, setGate] = useState<Gate>(arrivedWithQuery ? "ready" : "reading");
  const [attempt, setAttempt] = useState(0);
  const [filters, setFilters] = useState<ChannelSavedFilter[]>([]);
  const [rememberedId, setRememberedId] = useState<string | null>(null);
  const [appliedId, setAppliedId] = useState<string | null>(null);
  const [savingView, setSavingView] = useState(false);

  const [facets, setFacets] = useState<ChannelFacets | null>(null);
  const [domainTree, setDomainTree] = useState<DomainTreeResponse | null>(null);
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(
    () => new Set(),
  );

  const queryRef = useRef(query);
  queryRef.current = query;

  const activeQuery = query.select("active");
  const tagIds = query.multi("tag_id");
  const tagMatch = query.select("tag_match") === "any" ? "any" : "all";
  const domainId = query.select("domain_id") || null;
  const uncategorized = query.select("uncategorized") === "true";
  const untagged = query.select("untagged") === "true";
  const triggerType = query.select("trigger_type") || null;
  const health = (query.select("health") || null) as
    | "failing"
    | "never_published"
    | "draft_ahead"
    | null;
  const entityId = query.select("entity_id") || null;
  const groupBy = query.select("group_by") === "domain" ? "domain" : "none";
  const sort = (query.select("sort") || "updated_desc") as
    | "updated_desc"
    | "created_desc"
    | "name_asc";

  const currentSavedQuery = useMemo<ChannelSavedQuery>(
    () => ({
      q: query.search.trim(),
      active:
        activeQuery === "true"
          ? true
          : activeQuery === "false"
            ? false
            : null,
      tag_ids: [...tagIds],
      tag_match: tagMatch,
      domain_id: domainId,
      uncategorized,
      untagged,
      trigger_type: triggerType,
      health,
      group_by: groupBy,
      sort,
    }),
    [
      query.search,
      activeQuery,
      tagIds,
      tagMatch,
      domainId,
      uncategorized,
      untagged,
      triggerType,
      health,
      groupBy,
      sort,
    ],
  );

  const hasActiveFilters = Boolean(
    query.search.trim() !== "" ||
      activeQuery !== "" ||
      tagIds.length > 0 ||
      domainId ||
      uncategorized ||
      untagged ||
      triggerType ||
      health ||
      entityId,
  );

  const activeTriageTab: TriageTab | null = useMemo(() => {
    if (uncategorized) return "uncategorized";
    if (health === "failing") return "failing";
    if (health === "draft_ahead") return "drafts";
    if (activeQuery === "true") return "active";
    if (activeQuery === "false") return "inactive";
    if (!domainId && !health) return "all";
    return null;
  }, [uncategorized, health, activeQuery, domainId]);

  const selectionScope = `${query.page}\0${query.search}\0${activeQuery}\0${tagIds.join("\0")}\0${domainId ?? ""}\0${uncategorized}\0${untagged}\0${triggerType ?? ""}\0${health ?? ""}\0${entityId ?? ""}`;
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

  const applySavedQuery = useCallback((saved: ChannelSavedQuery) => {
    queryRef.current.setSearch(saved.q ?? "");
    queryRef.current.setFilter(
      "active",
      saved.active === true ? "true" : saved.active === false ? "false" : "",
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
    queryRef.current.setFilter("trigger_type", saved.trigger_type ?? "");
    queryRef.current.setFilter("health", saved.health ?? "");
    queryRef.current.setFilter(
      "group_by",
      saved.group_by === "domain" ? "domain" : "none",
    );
    queryRef.current.setFilter("sort", saved.sort ?? "updated_desc");
  }, []);

  const loadAux = useCallback(
    async (signal?: AbortSignal) => {
      const [fRes, tRes] = await Promise.allSettled([
        fetchChannelFacets({ signal }),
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
    void loadChannelSavedFilters()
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

  const list = useConsolePagedList<Channel>({
    pageSize: PAGE_SIZE,
    page: query.page,
    onPageChange: query.setPage,
    enabled: gate === "ready",
    filtered: hasActiveFilters,
    resetDeps: [
      gate,
      query.search,
      activeQuery,
      tagIds,
      tagMatch,
      domainId,
      uncategorized,
      untagged,
      triggerType,
      health,
      entityId,
      sort,
    ],
    fetch: useCallback(
      async ({ limit, offset }: PageQuery) => {
        const request = channelListRequest({
          q: query.search,
          active: activeQuery,
          tagIds,
          tagMatch,
          domainId,
          uncategorized,
          untagged,
          triggerType,
          health,
          entityId,
          sort,
          limit,
          offset,
        });
        return listChannels(request);
      },
      [
        query.search,
        activeQuery,
        tagIds,
        tagMatch,
        domainId,
        uncategorized,
        untagged,
        triggerType,
        health,
        entityId,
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
    query.setFilter("active", "");
    query.setFilter("health", "");
    query.setFilter("uncategorized", "");
    if (val === "active") {
      query.setFilter("active", "true");
    } else if (val === "inactive") {
      query.setFilter("active", "false");
    } else if (val === "failing") {
      query.setFilter("health", "failing");
    } else if (val === "drafts") {
      query.setFilter("health", "draft_ahead");
    } else if (val === "uncategorized") {
      query.setFilter("domain_id", "");
      query.setFilter("uncategorized", "true");
    }
  };

  const resetAllFilters = () => {
    setAppliedId(null);
    query.setSearch("");
    query.setFilter("active", "");
    query.setFilter("tag_id", []);
    query.setFilter("tag_match", "all");
    query.setFilter("domain_id", "");
    query.setFilter("uncategorized", "");
    query.setFilter("untagged", "");
    query.setFilter("trigger_type", "");
    query.setFilter("health", "");
    query.setFilter("entity_id", "");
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
        channel_ids: [...checked],
        tag_ids: bulkTagIds,
      };
      if (bulkTagVerb === "add") {
        await addChannelTags(payload);
      } else {
        await removeChannelTags(payload);
      }
      open?.({
        type: "success",
        message:
          bulkTagVerb === "add"
            ? t("channels.bulk.added")
            : t("channels.bulk.removed"),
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
        await setChannelDomain(domainModalTargets[0]!, targetDomainId);
      } else {
        await bulkSetChannelDomain(domainModalTargets, targetDomainId);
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
      { key: string; label: string; items: Channel[] }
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

  const renderChannelRow = (channel: Channel, index: number) => {
    const effTrigger = channel.effective_trigger_type ?? "";
    const TriggerIcon = nodeTypeIcon(effTrigger, "trigger");
    const writes = channel.entity_targets?.writes ?? [];
    const reads = channel.entity_targets?.reads ?? [];
    const visibleWrites = writes.slice(0, 2);
    const visibleReads = reads.slice(0, 2);
    const extraFlowCount =
      Math.max(0, writes.length - 2) + Math.max(0, reads.length - 2);
    const visibleTags = channel.tags.slice(0, 3);
    const extraTags = channel.tags.slice(3);

    return (
      <Table.Tr key={channel.id}>
        {canEdit && (
          <Table.Td>
            <Checkbox
              size="xs"
              aria-label={channel.name}
              checked={checked.has(channel.id)}
              onChange={() => {}}
              onClick={(e) => toggleRow(channel.id, index, e)}
            />
          </Table.Td>
        )}
        <Table.Td>
          <Group gap="sm" wrap="nowrap" align="flex-start">
            <Tooltip
              label={effTrigger ? t(triggerLabelKey(effTrigger)) : t("channels.trigger.none")}
              withArrow
            >
              <ThemeIcon
                size="md"
                radius="md"
                variant="light"
                color={effTrigger ? familyTint("trigger") : "gray"}
              >
                <TriggerIcon size={15} />
              </ThemeIcon>
            </Tooltip>
            <Stack gap={2}>
              <Group gap="xs" wrap="nowrap">
                <RecordReference
                  href={`/console/channels/${channel.id}`}
                  name={channel.name}
                  recordKey={channel.id}
                />
                {channel.domain &&
                  (canOpenDomain ? (
                    <Anchor href={`/console/domains/${channel.domain.id}`}>
                      <Badge
                        size="xs"
                        variant="light"
                        color="gray"
                        tt="none"
                        leftSection={<VersionsIcon size={11} />}
                      >
                        {channel.domain.path.map((p) => p.name).join(" / ")}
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
                      {channel.domain.path.map((p) => p.name).join(" / ")}
                    </Badge>
                  ))}
              </Group>
              {channel.description && (
                <Text size="xs" c="dimmed" lineClamp={1} maw={400}>
                  {channel.description}
                </Text>
              )}
            </Stack>
          </Group>
        </Table.Td>
        <Table.Td>
          <Group gap={6} wrap="nowrap">
            <StatusBadge
              tone={channel.active ? "success" : "neutral"}
              labelKey={
                channel.active
                  ? "channels.status.active"
                  : "channels.status.inactive"
              }
            />
            {channel.persistently_failing && (
              <Badge size="xs" variant="light" color="red" tt="none">
                {t("channels.failingStreak", { count: channel.failure_streak })}
              </Badge>
            )}
            {channel.latest_version ? (
              <Text size="xs" c="dimmed" ff="monospace">
                v{channel.latest_version.number}
              </Text>
            ) : (
              <Badge size="xs" variant="outline" color="gray" tt="none">
                {t("channels.neverPublished")}
              </Badge>
            )}
            {channel.draft_ahead && channel.latest_version && (
              <Badge size="xs" variant="outline" color="gray" tt="none">
                {t("channels.draftAhead")}
              </Badge>
            )}
          </Group>
        </Table.Td>
        <Table.Td>
          {writes.length === 0 && reads.length === 0 ? (
            <Text size="xs" c="dimmed">
              —
            </Text>
          ) : (
            <Group gap={4} wrap="wrap">
              {visibleWrites.map((target) =>
                target.inaccessible ? (
                  <Badge
                    key={`w-${target.entity_id}`}
                    size="xs"
                    variant="light"
                    color="gray"
                    tt="none"
                  >
                    → {t("channels.entityRestricted")}
                  </Badge>
                ) : (
                  <Anchor
                    key={`w-${target.entity_id}`}
                    href={`/console/entities/${target.entity_id}`}
                  >
                    <Badge
                      size="xs"
                      variant="light"
                      color="teal"
                      tt="none"
                    >
                      → {target.name ?? target.table_name ?? target.entity_id}
                    </Badge>
                  </Anchor>
                ),
              )}
              {visibleReads.map((target) =>
                target.inaccessible ? (
                  <Badge
                    key={`r-${target.entity_id}`}
                    size="xs"
                    variant="light"
                    color="gray"
                    tt="none"
                  >
                    ← {t("channels.entityRestricted")}
                  </Badge>
                ) : (
                  <Anchor
                    key={`r-${target.entity_id}`}
                    href={`/console/entities/${target.entity_id}`}
                  >
                    <Badge
                      size="xs"
                      variant="light"
                      color="blue"
                      tt="none"
                    >
                      ← {target.name ?? target.table_name ?? target.entity_id}
                    </Badge>
                  </Anchor>
                ),
              )}
              {extraFlowCount > 0 && (
                <Badge size="xs" variant="light" color="gray">
                  +{extraFlowCount}
                </Badge>
              )}
            </Group>
          )}
        </Table.Td>
        <Table.Td>
          {channel.tags.length === 0 ? (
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
            {showInstant(channel.updated_at)}
          </Text>
        </Table.Td>
        <Table.Td>
          <ChannelRowActions
            channel={channel}
            canWrite={canEdit}
            onChanged={reloadAll}
            onMoveDomain={() => {
              setDomainModalInitial(channel.domain?.id ?? null);
              setDomainModalTargets([channel.id]);
            }}
          />
        </Table.Td>
      </Table.Tr>
    );
  };

  return (
    <PageChrome
      title={t("channels.title")}
      actions={
        <CreateListAction
          resource={ModuleId.channels}
          href="/console/channels/new"
        >
          {t("channels.create")}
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
                <Tabs.Tab value="all">
                  {t("channels.triage.all")} ({facets?.total ?? 0})
                </Tabs.Tab>
                <Tabs.Tab value="active">
                  {t("channels.triage.active")} (
                  {facets?.by_state?.active ?? 0})
                </Tabs.Tab>
                <Tabs.Tab
                  value="failing"
                  color={(facets?.by_state?.failing ?? 0) > 0 ? "red" : undefined}
                >
                  {t("channels.triage.failing")} (
                  {facets?.by_state?.failing ?? 0})
                </Tabs.Tab>
                <Tabs.Tab value="drafts">
                  {t("channels.triage.drafts")} (
                  {facets?.by_state?.draft_ahead ?? 0})
                </Tabs.Tab>
                <Tabs.Tab value="uncategorized">
                  {t("domains.uncategorized")} (
                  {facets?.uncategorized_count ?? 0})
                </Tabs.Tab>
                <Tabs.Tab value="inactive">
                  {t("channels.triage.inactive")} (
                  {facets?.by_state?.inactive ?? 0})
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
                  const res = await createChannelSavedFilter(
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
                  const res = await patchChannelSavedFilter(id, {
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
                  await rememberChannelSavedFilter(id);
                  setRememberedId(id);
                } catch (err) {
                  presentProblemNotification(t, err);
                }
              }}
              onDelete={async (id) => {
                try {
                  await deleteChannelSavedFilter(id);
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

        {entityId && (
          <Group gap="xs">
            <Badge
              size="sm"
              variant="light"
              color="blue"
              tt="none"
              rightSection={
                <ActionIcon
                  size="xs"
                  variant="transparent"
                  color="blue"
                  onClick={() => query.setFilter("entity_id", "")}
                >
                  <CloseIcon size={12} />
                </ActionIcon>
              }
            >
              {t("channels.filteredByEntity", { entityId })}
            </Badge>
          </Group>
        )}

        <ListToolbar
          query={query}
          searchPlaceholder={t("channels.search")}
          extra={
            <Group gap="xs" wrap="wrap">
              <DomainTreeSelect
                tree={domainTree?.domains ?? []}
                value={domainId}
                uncategorized={uncategorized}
                uncategorizedCount={
                  domainTree?.uncategorized_channel_count ??
                  facets?.uncategorized_count ??
                  0
                }
                countKind="channel"
                onChange={(next) => {
                  setAppliedId(null);
                  query.setFilter("domain_id", next.domainId ?? "");
                  query.setFilter(
                    "uncategorized",
                    next.uncategorized ? "true" : "",
                  );
                }}
              />
              <Select
                size="xs"
                w={160}
                clearable
                placeholder={t("channels.triggerFilterPlaceholder")}
                value={triggerType}
                onChange={(val) => {
                  setAppliedId(null);
                  query.setFilter("trigger_type", val ?? "");
                }}
                data={[
                  {
                    value: "trigger.scheduled",
                    label: `${t("channels.trigger.scheduled")} (${facets?.by_trigger?.["trigger.scheduled"] ?? 0})`,
                  },
                  {
                    value: "trigger.inbound",
                    label: `${t("channels.trigger.inbound")} (${facets?.by_trigger?.["trigger.inbound"] ?? 0})`,
                  },
                  {
                    value: "trigger.subchannel",
                    label: `${t("channels.trigger.subchannel")} (${facets?.by_trigger?.["trigger.subchannel"] ?? 0})`,
                  },
                  {
                    value: "trigger.manual",
                    label: `${t("channels.trigger.manual")} (${facets?.by_trigger?.["trigger.manual"] ?? 0})`,
                  },
                  {
                    value: "trigger.error",
                    label: `${t("channels.trigger.error")} (${facets?.by_trigger?.["trigger.error"] ?? 0})`,
                  },
                ]}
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
          emptyMessage={t("channels.list.empty")}
          emptyAction={
            <CreateListAction
              resource={ModuleId.channels}
              href="/console/channels/new"
            >
              {t("channels.create")}
            </CreateListAction>
          }
          noMatchMessage={t("channels.list.noMatch")}
          onClearFilters={resetAllFilters}
          head={
            <Table.Tr>
              {canEdit && (
                <Table.Th w={36}>
                  <Checkbox
                    size="xs"
                    aria-label={t("channels.bulk.selectPage")}
                    checked={allOnPageSelected}
                    indeterminate={someOnPageSelected}
                    onChange={toggleAllOnPage}
                    disabled={list.items.length === 0}
                  />
                </Table.Th>
              )}
              <Table.Th>{t("channels.fields.name")}</Table.Th>
              <Table.Th>{t("channels.columns.healthVersion")}</Table.Th>
              <Table.Th>{t("channels.columns.entityFlows")}</Table.Th>
              <Table.Th>{t("channels.fields.tags")}</Table.Th>
              <Table.Th>{t("channels.fields.updatedAt")}</Table.Th>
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
                      group.items.map((channel) =>
                        renderChannelRow(
                          channel,
                          list.items.findIndex((i) => i.id === channel.id),
                        ),
                      )}
                  </Fragment>
                );
              })
            : list.items.map((channel, index) =>
                renderChannelRow(channel, index),
              )}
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
            ? t("channels.bulk.addTitle")
            : t("channels.bulk.removeTitle")
        }
        confirmLabel={
          bulkTagVerb === "add"
            ? t("channels.bulk.confirmAdd")
            : t("channels.bulk.confirmRemove")
        }
        confirmDisabled={bulkTagIds.length === 0}
        loading={applying}
        onConfirm={confirmBulkTags}
      >
        <ExistingTagPicker
          label={t("channels.bulk.tags")}
          emptyLabel={t("channels.list.tagNone")}
          value={bulkTagIds}
          onChange={setBulkTagIds}
        />
      </ConfirmActionModal>

      <DomainAssignModal
        opened={domainModalTargets !== null}
        count={domainModalTargets?.length ?? 0}
        tree={domainTree?.domains ?? []}
        initialDomainId={domainModalInitial}
        countKind="channel"
        saving={savingDomain}
        onClose={() => setDomainModalTargets(null)}
        onConfirm={confirmDomainAssign}
      />
    </PageChrome>
  );
}
