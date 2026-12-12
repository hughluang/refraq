"use client";

import {
  Badge,
  Button,
  Checkbox,
  Group,
  Stack,
  Switch,
  Table,
  Tabs,
  Text,
  ThemeIcon,
  Tooltip,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type MouseEvent,
} from "react";

import { ListTable } from "@/components/display/ListTable";
import { ListToolbar } from "@/components/display/ListToolbar";
import { RecordReference } from "@/components/display/RecordReference";
import { SelectionActionBar } from "@/components/display/SelectionActionBar";
import { StatusBadge } from "@/components/display/StatusBadge";
import { Callout } from "@/components/feedback/Callout";
import { useConsoleMutation } from "@/components/feedback/useConsoleMutation";
import { PlusIcon } from "@/components/icons";
import { FillColumn } from "@/components/layout/FillColumn";
import {
  bulkSetChannelDomain,
  listChannels,
} from "@/features/channels/definitions/api";
import { familyTint, nodeTypeIcon } from "@/features/channels/definitions/nodeVisual";
import type { Channel } from "@/features/channels/definitions/types";
import { DomainAddAssetModal } from "@/features/domains/DomainAddAssetModal";
import { DomainAssignModal } from "@/features/domains/DomainAssignModal";
import type { DomainTreeNode } from "@/features/domains/types";
import { EntityLifecycleCell } from "@/features/entities/definitions/EntityLifecycleCell";
import {
  bulkSetEntityDomain,
  listEntities,
} from "@/features/entities/definitions/api";
import type { BusinessEntity } from "@/features/entities/definitions/types";
import { useConsolePagedList } from "@/hooks/useConsolePagedList";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { useListQuery } from "@/hooks/useListQuery";

const PAGE_SIZE = 50;
export const BULK_ASSIGN_CHUNK_SIZE = 200;

export function chunkIds(
  ids: readonly string[],
  size = BULK_ASSIGN_CHUNK_SIZE,
): string[][] {
  if (ids.length === 0) return [];
  const chunks: string[][] = [];
  for (let i = 0; i < ids.length; i += size) {
    chunks.push(ids.slice(i, i + size));
  }
  return chunks;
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

function useRowSelection(visibleIds: readonly string[]) {
  const [checked, setChecked] = useState<Set<string>>(() => new Set());
  const [lastClickedIndex, setLastClickedIndex] = useState<number | null>(null);

  const visibleIdKey = visibleIds.join(",");
  useEffect(() => {
    setChecked(new Set());
    setLastClickedIndex(null);
  }, [visibleIdKey]);

  const allSelected =
    visibleIds.length > 0 && visibleIds.every((id) => checked.has(id));
  const someSelected =
    !allSelected && visibleIds.some((id) => checked.has(id));

  const toggleAll = () => {
    if (allSelected) {
      setChecked(new Set());
    } else {
      setChecked(new Set(visibleIds));
    }
  };

  const toggleRow = (
    id: string,
    index: number,
    event: MouseEvent<HTMLInputElement>,
  ) => {
    setChecked((prev) => {
      const next = new Set(prev);
      if (event.shiftKey && lastClickedIndex !== null) {
        const start = Math.min(lastClickedIndex, index);
        const end = Math.max(lastClickedIndex, index);
        const shouldSelect = !prev.has(id);
        for (let i = start; i <= end; i += 1) {
          const targetId = visibleIds[i];
          if (targetId) {
            if (shouldSelect) next.add(targetId);
            else next.delete(targetId);
          }
        }
      } else {
        if (next.has(id)) next.delete(id);
        else next.add(id);
      }
      return next;
    });
    setLastClickedIndex(index);
  };

  const clear = useCallback(() => {
    setChecked(new Set());
    setLastClickedIndex(null);
  }, []);

  return {
    checked,
    allSelected,
    someSelected,
    toggleAll,
    toggleRow,
    clear,
  };
}

function EntityAssetTable({
  mode,
  domainId,
  domainName,
  tree,
  canWriteEntities,
  includeSubdomains,
  onIncludeSubdomainsChange,
  searchQueryKey,
  pageQueryKey,
  emptyAction,
  onRefreshTree,
}: {
  mode: "domain" | "uncategorized";
  domainId?: string;
  domainName?: string;
  tree: DomainTreeNode[];
  canWriteEntities: boolean;
  includeSubdomains: boolean;
  onIncludeSubdomainsChange?: (next: boolean) => void;
  searchQueryKey: string;
  pageQueryKey: string;
  emptyAction?: React.ReactNode;
  onRefreshTree: () => void;
}) {
  const t = useTranslate();
  const showInstant = useShowInstant();
  const mutation = useConsoleMutation();
  const query = useListQuery({
    search: searchQueryKey,
    pageKey: pageQueryKey,
  });

  const [assignModalOpen, setAssignModalOpen] = useState(false);
  const [addModalOpen, setAddModalOpen] = useState(false);
  const search = query.search;

  const fetchEntities = useCallback(
    ({ offset, limit }: { offset: number; limit: number }) =>
      listEntities(
        mode === "uncategorized"
          ? {
              uncategorized: true,
              q: search || undefined,
              limit,
              offset,
            }
          : {
              domain_id: domainId,
              include_subdomains: includeSubdomains,
              q: search || undefined,
              limit,
              offset,
            },
      ),
    [mode, domainId, includeSubdomains, search],
  );

  const list = useConsolePagedList<BusinessEntity>({
    pageSize: PAGE_SIZE,
    page: query.page,
    onPageChange: query.setPage,
    filtered: query.isFiltered,
    resetDeps: [
      mode,
      domainId ?? null,
      includeSubdomains,
      search,
    ],
    fetch: fetchEntities,
  });

  const visibleIds = useMemo(
    () => list.items.map((item) => item.id),
    [list.items],
  );
  const selection = useRowSelection(visibleIds);

  const showOwningDomain = mode === "domain" && includeSubdomains;
  const columnCount =
    (canWriteEntities ? 1 : 0) + 3 + (showOwningDomain ? 1 : 0);

  const runBulkAssign = (
    ids: string[],
    targetDomainId: string | null,
    outcome: string,
    onDone?: () => void,
  ) => {
    mutation.run({
      key: `domain-entities-bulk-${mode}-${domainId ?? "uncat"}`,
      safety: "immediate",
      outcome,
      recordName: domainName ?? t("domains.uncategorized"),
      execute: async () => {
        for (const chunk of chunkIds(ids)) {
          await bulkSetEntityDomain(chunk, targetDomainId);
        }
        onDone?.();
        selection.clear();
        await list.reload();
        onRefreshTree();
      },
    });
  };

  return (
    <FillColumn gap="sm">
      <Group justify="space-between" wrap="wrap" gap="sm">
        <ListToolbar
          query={query}
          extra={
            mode === "domain" && onIncludeSubdomainsChange ? (
              <Switch
                size="xs"
                label={t("domains.includeSubdomains")}
                checked={includeSubdomains}
                onChange={(e) =>
                  onIncludeSubdomainsChange(e.currentTarget.checked)
                }
              />
            ) : null
          }
        />
        {mode === "domain" && canWriteEntities && (
          <Button
            size="xs"
            variant="light"
            leftSection={<PlusIcon size={14} />}
            onClick={() => setAddModalOpen(true)}
          >
            {t("domains.addEntities")}
          </Button>
        )}
      </Group>

      {canWriteEntities && (
        <SelectionActionBar
          selectedCount={selection.checked.size}
          onMoveDomain={
            tree.length > 0 ? () => setAssignModalOpen(true) : undefined
          }
          onRemoveDomain={
            mode === "domain"
              ? () => {
                  const ids = [...selection.checked];
                  runBulkAssign(
                    ids,
                    null,
                    t("domains.removedFromDomain", { count: ids.length }),
                  );
                }
              : undefined
          }
          onClear={selection.clear}
        />
      )}

      <ListTable
        list={list}
        columnCount={columnCount}
        emptyMessage={
          mode === "uncategorized"
            ? t("domains.emptyUncategorizedEntities")
            : t("domains.emptyDomainEntities")
        }
        emptyAction={emptyAction}
        onClearFilters={query.isFiltered ? query.clear : undefined}
        head={
          <Table.Tr>
            {canWriteEntities && (
              <Table.Th w={36}>
                <Checkbox
                  size="xs"
                  aria-label={t("selection.selectAll")}
                  checked={selection.allSelected}
                  indeterminate={selection.someSelected}
                  onChange={selection.toggleAll}
                />
              </Table.Th>
            )}
            <Table.Th>{t("domains.columns.name")}</Table.Th>
            <Table.Th>{t("domains.columns.state")}</Table.Th>
            {showOwningDomain && (
              <Table.Th>{t("domains.columns.domain")}</Table.Th>
            )}
            <Table.Th>{t("domains.columns.updatedAt")}</Table.Th>
          </Table.Tr>
        }
      >
        {list.items.map((entity, index) => (
          <Table.Tr key={entity.id}>
            {canWriteEntities && (
              <Table.Td>
                <Checkbox
                  size="xs"
                  aria-label={entity.name}
                  checked={selection.checked.has(entity.id)}
                  onChange={() => {}}
                  onClick={(e) => selection.toggleRow(entity.id, index, e)}
                />
              </Table.Td>
            )}
            <Table.Td>
              <Stack gap={2}>
                <RecordReference
                  href={`/console/entities/${entity.id}`}
                  name={entity.name}
                  recordKey={entity.table_name}
                />
                {entity.description && (
                  <Text size="xs" c="dimmed" lineClamp={1} maw={360}>
                    {entity.description}
                  </Text>
                )}
              </Stack>
            </Table.Td>
            <Table.Td>
              <EntityLifecycleCell entity={entity} />
            </Table.Td>
            {showOwningDomain && (
              <Table.Td>
                {entity.domain ? (
                  <Badge size="xs" variant="light" color="gray" tt="none">
                    {entity.domain.path.map((p) => p.name).join(" / ")}
                  </Badge>
                ) : (
                  <Text size="xs" c="dimmed">
                    —
                  </Text>
                )}
              </Table.Td>
            )}
            <Table.Td>
              <Text size="xs" c="dimmed">
                {showInstant(entity.updated_at)}
              </Text>
            </Table.Td>
          </Table.Tr>
        ))}
      </ListTable>

      {canWriteEntities && (
        <DomainAssignModal
          opened={assignModalOpen}
          count={selection.checked.size}
          tree={tree}
          initialDomainId={undefined}
          countKind="entity"
          saving={mutation.submitting}
          onClose={() => setAssignModalOpen(false)}
          onConfirm={(targetId) => {
            const ids = [...selection.checked];
            runBulkAssign(
              ids,
              targetId,
              t("domains.assignSaved", { count: ids.length }),
              () => setAssignModalOpen(false),
            );
          }}
        />
      )}

      {mode === "domain" && canWriteEntities && domainId && domainName && (
        <DomainAddAssetModal
          opened={addModalOpen}
          kind="entity"
          domainId={domainId}
          domainName={domainName}
          saving={mutation.submitting}
          onClose={() => setAddModalOpen(false)}
          onConfirm={(ids) => {
            runBulkAssign(
              ids,
              domainId,
              t("domains.assignSaved", { count: ids.length }),
              () => setAddModalOpen(false),
            );
          }}
        />
      )}

      {mutation.dialog}
    </FillColumn>
  );
}

function ChannelAssetTable({
  mode,
  domainId,
  domainName,
  tree,
  canWriteChannels,
  includeSubdomains,
  onIncludeSubdomainsChange,
  searchQueryKey,
  pageQueryKey,
  emptyAction,
  onRefreshTree,
}: {
  mode: "domain" | "uncategorized";
  domainId?: string;
  domainName?: string;
  tree: DomainTreeNode[];
  canWriteChannels: boolean;
  includeSubdomains: boolean;
  onIncludeSubdomainsChange?: (next: boolean) => void;
  searchQueryKey: string;
  pageQueryKey: string;
  emptyAction?: React.ReactNode;
  onRefreshTree: () => void;
}) {
  const t = useTranslate();
  const showInstant = useShowInstant();
  const mutation = useConsoleMutation();
  const query = useListQuery({
    search: searchQueryKey,
    pageKey: pageQueryKey,
  });

  const [assignModalOpen, setAssignModalOpen] = useState(false);
  const [addModalOpen, setAddModalOpen] = useState(false);
  const search = query.search;

  const fetchChannels = useCallback(
    ({ offset, limit }: { offset: number; limit: number }) =>
      listChannels(
        mode === "uncategorized"
          ? {
              uncategorized: true,
              q: search || undefined,
              limit,
              offset,
            }
          : {
              domain_id: domainId,
              include_subdomains: includeSubdomains,
              q: search || undefined,
              limit,
              offset,
            },
      ),
    [mode, domainId, includeSubdomains, search],
  );

  const list = useConsolePagedList<Channel>({
    pageSize: PAGE_SIZE,
    page: query.page,
    onPageChange: query.setPage,
    filtered: query.isFiltered,
    resetDeps: [
      mode,
      domainId ?? null,
      includeSubdomains,
      search,
    ],
    fetch: fetchChannels,
  });

  const visibleIds = useMemo(
    () => list.items.map((item) => item.id),
    [list.items],
  );
  const selection = useRowSelection(visibleIds);

  const showOwningDomain = mode === "domain" && includeSubdomains;
  const columnCount =
    (canWriteChannels ? 1 : 0) + 4 + (showOwningDomain ? 1 : 0);

  const runBulkAssign = (
    ids: string[],
    targetDomainId: string | null,
    outcome: string,
    onDone?: () => void,
  ) => {
    mutation.run({
      key: `domain-channels-bulk-${mode}-${domainId ?? "uncat"}`,
      safety: "immediate",
      outcome,
      recordName: domainName ?? t("domains.uncategorized"),
      execute: async () => {
        for (const chunk of chunkIds(ids)) {
          await bulkSetChannelDomain(chunk, targetDomainId);
        }
        onDone?.();
        selection.clear();
        await list.reload();
        onRefreshTree();
      },
    });
  };

  return (
    <FillColumn gap="sm">
      <Group justify="space-between" wrap="wrap" gap="sm">
        <ListToolbar
          query={query}
          extra={
            mode === "domain" && onIncludeSubdomainsChange ? (
              <Switch
                size="xs"
                label={t("domains.includeSubdomains")}
                checked={includeSubdomains}
                onChange={(e) =>
                  onIncludeSubdomainsChange(e.currentTarget.checked)
                }
              />
            ) : null
          }
        />
        {mode === "domain" && canWriteChannels && (
          <Button
            size="xs"
            variant="light"
            leftSection={<PlusIcon size={14} />}
            onClick={() => setAddModalOpen(true)}
          >
            {t("domains.addChannels")}
          </Button>
        )}
      </Group>

      {canWriteChannels && (
        <SelectionActionBar
          selectedCount={selection.checked.size}
          onMoveDomain={
            tree.length > 0 ? () => setAssignModalOpen(true) : undefined
          }
          onRemoveDomain={
            mode === "domain"
              ? () => {
                  const ids = [...selection.checked];
                  runBulkAssign(
                    ids,
                    null,
                    t("domains.removedFromDomain", { count: ids.length }),
                  );
                }
              : undefined
          }
          onClear={selection.clear}
        />
      )}

      <ListTable
        list={list}
        columnCount={columnCount}
        emptyMessage={
          mode === "uncategorized"
            ? t("domains.emptyUncategorizedChannels")
            : t("domains.emptyDomainChannels")
        }
        emptyAction={emptyAction}
        onClearFilters={query.isFiltered ? query.clear : undefined}
        head={
          <Table.Tr>
            {canWriteChannels && (
              <Table.Th w={36}>
                <Checkbox
                  size="xs"
                  aria-label={t("selection.selectAll")}
                  checked={selection.allSelected}
                  indeterminate={selection.someSelected}
                  onChange={selection.toggleAll}
                />
              </Table.Th>
            )}
            <Table.Th>{t("domains.columns.name")}</Table.Th>
            <Table.Th>{t("domains.columns.trigger")}</Table.Th>
            <Table.Th>{t("domains.columns.state")}</Table.Th>
            {showOwningDomain && (
              <Table.Th>{t("domains.columns.domain")}</Table.Th>
            )}
            <Table.Th>{t("domains.columns.updatedAt")}</Table.Th>
          </Table.Tr>
        }
      >
        {list.items.map((channel, index) => {
          const effTrigger = channel.effective_trigger_type ?? "";
          const TriggerIcon = nodeTypeIcon(effTrigger, "trigger");
          const triggerLabel = effTrigger
            ? t(triggerLabelKey(effTrigger))
            : t("channels.trigger.none");

          return (
            <Table.Tr key={channel.id}>
              {canWriteChannels && (
                <Table.Td>
                  <Checkbox
                    size="xs"
                    aria-label={channel.name}
                    checked={selection.checked.has(channel.id)}
                    onChange={() => {}}
                    onClick={(e) => selection.toggleRow(channel.id, index, e)}
                  />
                </Table.Td>
              )}
              <Table.Td>
                <Stack gap={2}>
                  <RecordReference
                    href={`/console/channels/${channel.id}`}
                    name={channel.name}
                    recordKey={channel.id}
                  />
                  {channel.description && (
                    <Text size="xs" c="dimmed" lineClamp={1} maw={360}>
                      {channel.description}
                    </Text>
                  )}
                </Stack>
              </Table.Td>
              <Table.Td>
                <Group gap="xs" wrap="nowrap">
                  <Tooltip label={triggerLabel} withArrow>
                    <ThemeIcon
                      size="sm"
                      radius="sm"
                      variant="light"
                      color={effTrigger ? familyTint("trigger") : "gray"}
                    >
                      <TriggerIcon size={13} />
                    </ThemeIcon>
                  </Tooltip>
                  <Text size="xs">{triggerLabel}</Text>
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
                      {t("channels.failingStreak", {
                        count: channel.failure_streak,
                      })}
                    </Badge>
                  )}
                </Group>
              </Table.Td>
              {showOwningDomain && (
                <Table.Td>
                  {channel.domain ? (
                    <Badge size="xs" variant="light" color="gray" tt="none">
                      {channel.domain.path.map((p) => p.name).join(" / ")}
                    </Badge>
                  ) : (
                    <Text size="xs" c="dimmed">
                      —
                    </Text>
                  )}
                </Table.Td>
              )}
              <Table.Td>
                <Text size="xs" c="dimmed">
                  {showInstant(channel.updated_at)}
                </Text>
              </Table.Td>
            </Table.Tr>
          );
        })}
      </ListTable>

      {canWriteChannels && (
        <DomainAssignModal
          opened={assignModalOpen}
          count={selection.checked.size}
          tree={tree}
          initialDomainId={undefined}
          countKind="channel"
          saving={mutation.submitting}
          onClose={() => setAssignModalOpen(false)}
          onConfirm={(targetId) => {
            const ids = [...selection.checked];
            runBulkAssign(
              ids,
              targetId,
              t("domains.assignSaved", { count: ids.length }),
              () => setAssignModalOpen(false),
            );
          }}
        />
      )}

      {mode === "domain" && canWriteChannels && domainId && domainName && (
        <DomainAddAssetModal
          opened={addModalOpen}
          kind="channel"
          domainId={domainId}
          domainName={domainName}
          saving={mutation.submitting}
          onClose={() => setAddModalOpen(false)}
          onConfirm={(ids) => {
            runBulkAssign(
              ids,
              domainId,
              t("domains.assignSaved", { count: ids.length }),
              () => setAddModalOpen(false),
            );
          }}
        />
      )}

      {mutation.dialog}
    </FillColumn>
  );
}

export type DomainEntitiesTabProps = {
  domainId: string;
  domain: DomainTreeNode;
  tree: DomainTreeNode[];
  canWriteEntities: boolean;
  onRefreshTree: () => void;
};

export function DomainEntitiesTab({
  domainId,
  domain,
  tree,
  canWriteEntities,
  onRefreshTree,
}: DomainEntitiesTabProps) {
  const [includeSubdomains, setIncludeSubdomains] = useState(true);

  return (
    <EntityAssetTable
      mode="domain"
      domainId={domainId}
      domainName={domain.name}
      tree={tree}
      canWriteEntities={canWriteEntities}
      includeSubdomains={includeSubdomains}
      onIncludeSubdomainsChange={setIncludeSubdomains}
      searchQueryKey="eq"
      pageQueryKey="ep"
      onRefreshTree={onRefreshTree}
    />
  );
}

export type DomainChannelsTabProps = {
  domainId: string;
  domain: DomainTreeNode;
  tree: DomainTreeNode[];
  canWriteChannels: boolean;
  onRefreshTree: () => void;
};

export function DomainChannelsTab({
  domainId,
  domain,
  tree,
  canWriteChannels,
  onRefreshTree,
}: DomainChannelsTabProps) {
  const [includeSubdomains, setIncludeSubdomains] = useState(true);

  return (
    <ChannelAssetTable
      mode="domain"
      domainId={domainId}
      domainName={domain.name}
      tree={tree}
      canWriteChannels={canWriteChannels}
      includeSubdomains={includeSubdomains}
      onIncludeSubdomainsChange={setIncludeSubdomains}
      searchQueryKey="cq"
      pageQueryKey="cp"
      onRefreshTree={onRefreshTree}
    />
  );
}

export type UncategorizedAssetsViewProps = {
  tree: DomainTreeNode[];
  uncategorizedEntityCount: number;
  uncategorizedChannelCount: number;
  canWriteEntities: boolean;
  canWriteChannels: boolean;
  canWriteDomains?: boolean;
  onCreateDomain?: () => void;
  onRefreshTree: () => void;
};

export function UncategorizedAssetsView({
  tree,
  uncategorizedEntityCount,
  uncategorizedChannelCount,
  canWriteEntities,
  canWriteChannels,
  canWriteDomains = false,
  onCreateDomain,
  onRefreshTree,
}: UncategorizedAssetsViewProps) {
  const t = useTranslate();

  const createDomainAction =
    tree.length === 0 && canWriteDomains && onCreateDomain ? (
      <Button
        size="xs"
        leftSection={<PlusIcon size={14} />}
        onClick={onCreateDomain}
      >
        {t("domains.create")}
      </Button>
    ) : undefined;

  return (
    <FillColumn gap="sm" data-testid="uncategorized-assets-view">
      {tree.length === 0 && (
        <Callout tone="info">
          <Group justify="space-between" wrap="wrap" gap="xs">
            <Text size="xs">{t("domains.uncategorizedNoDomainsHint")}</Text>
            {createDomainAction}
          </Group>
        </Callout>
      )}

      <Tabs
        defaultValue="entities"
        keepMounted={false}
        style={{
          flex: "1 1 auto",
          minHeight: 0,
          display: "flex",
          flexDirection: "column",
        }}
      >
        <Tabs.List mb="sm">
          <Tabs.Tab value="entities">
            {t("domains.tabs.entities")} ({uncategorizedEntityCount})
          </Tabs.Tab>
          <Tabs.Tab value="channels">
            {t("domains.tabs.channels")} ({uncategorizedChannelCount})
          </Tabs.Tab>
        </Tabs.List>

        <Tabs.Panel
          value="entities"
          style={{
            flex: "1 1 auto",
            minHeight: 0,
            display: "flex",
            flexDirection: "column",
          }}
        >
          <EntityAssetTable
            mode="uncategorized"
            tree={tree}
            canWriteEntities={canWriteEntities}
            includeSubdomains={false}
            searchQueryKey="ueq"
            pageQueryKey="uep"
            emptyAction={createDomainAction}
            onRefreshTree={onRefreshTree}
          />
        </Tabs.Panel>

        <Tabs.Panel
          value="channels"
          style={{
            flex: "1 1 auto",
            minHeight: 0,
            display: "flex",
            flexDirection: "column",
          }}
        >
          <ChannelAssetTable
            mode="uncategorized"
            tree={tree}
            canWriteChannels={canWriteChannels}
            includeSubdomains={false}
            searchQueryKey="ucq"
            pageQueryKey="ucp"
            emptyAction={createDomainAction}
            onRefreshTree={onRefreshTree}
          />
        </Tabs.Panel>
      </Tabs>
    </FillColumn>
  );
}
