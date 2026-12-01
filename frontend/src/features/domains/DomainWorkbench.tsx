"use client";

import {
  Anchor,
  Breadcrumbs,
  Button,
  Menu,
  Stack,
  Text,
} from "@mantine/core";
import { useCan, useTranslate } from "@refinedev/core";
import { useSearchParams } from "next/navigation";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { useConsoleMutation } from "@/components/feedback/useConsoleMutation";
import {
  ChevronDownIcon,
  PencilIcon,
  PlusIcon,
  RouteIcon,
  TrashIcon,
} from "@/components/icons";
import {
  HeaderAction,
  HeaderActions,
} from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { PageTabs, useConsoleTab } from "@/components/layout/consoleTabs";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import {
  deleteDomain,
  fetchDomainTree,
  reorderDomains,
} from "@/features/domains/api";
import {
  DomainFormDialog,
  MoveDomainDialog,
  TransferDomainDialog,
  type DomainDialogMode,
} from "@/features/domains/DomainDialogs";
import { DomainIcon } from "@/features/domains/DomainIcon";
import {
  DomainChannelsTab,
  DomainEntitiesTab,
  UncategorizedAssetsView,
} from "@/features/domains/DomainAssetTabs";
import { DomainLandscape } from "@/features/domains/DomainLandscape";
import { DomainRelationsTab } from "@/features/domains/DomainRelationGraph";
import { DomainTreeRail } from "@/features/domains/DomainTreeRail";
import {
  domainWorkbenchArrangement,
  type DomainWorkbenchArrangement,
} from "@/features/domains/domainWorkbenchArrangement";
import "@/features/domains/DomainWorkbench.css";
import {
  findDomainInTree,
  findSiblingsInTree,
  reorderSiblingIds,
} from "@/features/domains/treeUtils";
import type {
  DomainTreeNode,
  DomainTreeResponse,
} from "@/features/domains/types";

export function DomainWorkbench({ domainId }: { domainId?: string }) {
  const t = useTranslate();
  const { push } = useConsoleNavigation();
  const searchParams = useSearchParams();
  const isUncategorized =
    !domainId && searchParams.get("view") === "uncategorized";

  const { data: canWriteDomain } = useCan({
    resource: ModuleId.domains,
    action: ModuleAction.create,
  });
  const { data: canReadEntities } = useCan({
    resource: ModuleId.entities,
    action: ModuleAction.list,
  });
  const { data: canWriteEntities } = useCan({
    resource: ModuleId.entities,
    action: ModuleAction.edit,
  });
  const { data: canReadChannels } = useCan({
    resource: ModuleId.channels,
    action: ModuleAction.list,
  });
  const { data: canWriteChannels } = useCan({
    resource: ModuleId.channels,
    action: ModuleAction.edit,
  });

  const canWrite = Boolean(canWriteDomain?.can);
  const mutation = useConsoleMutation();

  const [treeData, setTreeData] = useState<DomainTreeResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [dialogMode, setDialogMode] = useState<DomainDialogMode>({
    kind: "closed",
  });
  const [railOpen, setRailOpen] = useState(true);

  const workbenchRef = useRef<HTMLDivElement>(null);
  const [arrangement, setArrangement] =
    useState<DomainWorkbenchArrangement>("columns");
  const prevArrangementRef = useRef<DomainWorkbenchArrangement>("columns");

  useLayoutEffect(() => {
    const el = workbenchRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const measure = () => {
      const rootFont = Number.parseFloat(
        getComputedStyle(document.documentElement).fontSize || "16",
      );
      const next = domainWorkbenchArrangement(el.clientWidth, rootFont);
      setArrangement(next);
      if (el.clientWidth > 0 && prevArrangementRef.current !== next) {
        prevArrangementRef.current = next;
        setRailOpen(next === "columns");
      }
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const loadTree = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setFailed(false);
      try {
        const res = await fetchDomainTree({ signal });
        if (!signal?.aborted) {
          setTreeData(res);
        }
      } catch (err) {
        if (!signal?.aborted) {
          setFailed(true);
          presentProblemNotification(t, err, {
            onRetry: () => {
              void loadTree();
            },
          });
        }
      } finally {
        if (!signal?.aborted) {
          setLoading(false);
        }
      }
    },
    [t],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadTree(controller.signal);
    return () => controller.abort();
  }, [loadTree]);

  const tree = treeData?.domains ?? [];
  const uncategorizedEntityCount = treeData?.uncategorized_entity_count ?? 0;
  const uncategorizedChannelCount = treeData?.uncategorized_channel_count ?? 0;
  const uncategorizedTotal =
    uncategorizedEntityCount + uncategorizedChannelCount;

  const activeDomain = useMemo(
    () => (domainId ? findDomainInTree(tree, domainId) : null),
    [tree, domainId],
  );

  const handleReorder = (
    domain: DomainTreeNode,
    direction: "up" | "down",
  ) => {
    const siblings = findSiblingsInTree(tree, domain.parent_id);
    const orderedIds = reorderSiblingIds(siblings, domain.id, direction);
    if (!orderedIds) return;
    mutation.run({
      key: `domain-reorder-${domain.id}`,
      safety: "immediate",
      outcome: t("domains.reordered"),
      recordName: domain.name,
      execute: async () => {
        await reorderDomains({
          parent_id: domain.parent_id,
          ordered_ids: orderedIds,
        });
      },
      onSuccess: () => loadTree(),
    });
  };

  const handleDelete = (domain: DomainTreeNode) => {
    mutation.run({
      key: `domain-delete-${domain.id}`,
      safety: "confirm",
      title: t("domains.deleteConfirmTitle"),
      consequence: t("domains.deleteConfirmBody", { name: domain.name }),
      confirmLabel: t("domains.actions.delete"),
      confirmColor: "red",
      outcome: t("domains.deleted", { name: domain.name }),
      recordName: domain.name,
      execute: async () => {
        await deleteDomain(domain.id);
      },
      onSuccess: async () => {
        await loadTree();
        if (domainId === domain.id) {
          push("/console/domains");
        }
      },
    });
  };

  const tabItems = useMemo(() => {
    if (!activeDomain) return [];
    return [
      {
        value: "entities",
        label: `${t("domains.tabs.entities")} (${activeDomain.entity_count})`,
        panel: (
          <DomainEntitiesTab
            domainId={activeDomain.id}
            domain={activeDomain}
            tree={tree}
            canWriteEntities={Boolean(canWriteEntities?.can)}
            onRefreshTree={() => void loadTree()}
          />
        ),
      },
      {
        value: "channels",
        label: `${t("domains.tabs.channels")} (${activeDomain.channel_count})`,
        panel: (
          <DomainChannelsTab
            domainId={activeDomain.id}
            domain={activeDomain}
            tree={tree}
            canWriteChannels={Boolean(canWriteChannels?.can)}
            onRefreshTree={() => void loadTree()}
          />
        ),
      },
      {
        value: "relations",
        label: t("domains.tabs.relations"),
        panel: (
          <DomainRelationsTab
            domainId={activeDomain.id}
            domain={activeDomain}
            tree={tree}
            canReadEntities={Boolean(canReadEntities?.can)}
            canReadChannels={Boolean(canReadChannels?.can)}
          />
        ),
      },
    ];
  }, [
    activeDomain,
    tree,
    canWriteEntities?.can,
    canWriteChannels?.can,
    canReadEntities?.can,
    canReadChannels?.can,
    loadTree,
    t,
  ]);

  const tabState = useConsoleTab(tabItems);

  let pageStatus: "ready" | "loading" | "unloaded" | "notFound" = "ready";
  if (loading && !treeData) {
    pageStatus = "loading";
  } else if (failed && !treeData) {
    pageStatus = "unloaded";
  } else if (domainId && treeData && !activeDomain) {
    pageStatus = "notFound";
  }

  let pageTitle = t("domains.title");
  let recordTitle: string | undefined;
  let breadcrumbLabel: string | undefined;
  let pageDescription: string | undefined;
  let headerActions: React.ReactNode = null;

  if (isUncategorized) {
    pageTitle = t("domains.uncategorized");
    breadcrumbLabel = t("domains.uncategorized");
  } else if (activeDomain) {
    recordTitle = activeDomain.name;
    pageDescription = activeDomain.description ?? undefined;
    if (canWrite) {
      headerActions = (
        <HeaderActions
          standard={
            <>
              <HeaderAction>
                <Button
                  variant="default"
                  leftSection={<PlusIcon size={14} />}
                  onClick={() =>
                    setDialogMode({ kind: "create", parent: activeDomain })
                  }
                >
                  {t("domains.actions.addSubdomain")}
                </Button>
              </HeaderAction>
              <HeaderAction>
                <Button
                  variant="default"
                  leftSection={<PencilIcon size={14} />}
                  onClick={() =>
                    setDialogMode({ kind: "edit", domain: activeDomain })
                  }
                >
                  {t("domains.actions.edit")}
                </Button>
              </HeaderAction>
              <Menu position="bottom-end" withinPortal>
                <Menu.Target>
                  <Button
                    size="sm"
                    variant="default"
                    rightSection={<ChevronDownIcon size={14} />}
                  >
                    {t("domains.actions.more")}
                  </Button>
                </Menu.Target>
                <Menu.Dropdown>
                  <Menu.Item
                    leftSection={<RouteIcon size={14} />}
                    onClick={() =>
                      setDialogMode({ kind: "move", domain: activeDomain })
                    }
                  >
                    {t("domains.actions.move")}
                  </Menu.Item>
                  <Menu.Item
                    leftSection={<DomainIcon size={14} />}
                    onClick={() =>
                      setDialogMode({ kind: "transfer", domain: activeDomain })
                    }
                  >
                    {t("domains.actions.transfer")}
                  </Menu.Item>
                  <Menu.Divider />
                  <Menu.Item
                    color="red"
                    leftSection={<TrashIcon size={14} />}
                    onClick={() => handleDelete(activeDomain)}
                  >
                    {t("domains.actions.delete")}
                  </Menu.Item>
                </Menu.Dropdown>
              </Menu>
            </>
          }
        />
      );
    }
  } else if (canWrite) {
    headerActions = (
      <HeaderActions
        standard={
          <HeaderAction primary>
            <Button
              leftSection={<PlusIcon size={14} />}
              onClick={() => setDialogMode({ kind: "create", parent: null })}
            >
              {t("domains.create")}
            </Button>
          </HeaderAction>
        }
      />
    );
  }

  return (
    <>
      <PageChrome
        title={pageTitle}
        recordTitle={recordTitle}
        breadcrumbLabel={breadcrumbLabel}
        description={pageDescription}
        actions={headerActions}
        fill
        status={pageStatus}
        onRetry={() => void loadTree()}
      >
        <div
          ref={workbenchRef}
          className={`domain-workbench domain-workbench--${arrangement}`}
          data-rail={railOpen ? "true" : "false"}
        >
          <div className="domain-workbench__rail">
            <DomainTreeRail
              tree={tree}
              activeDomainId={domainId ?? null}
              isUncategorized={isUncategorized}
              uncategorizedCount={uncategorizedTotal}
              canWrite={canWrite}
              open={railOpen}
              onToggleOpen={() => setRailOpen((prev) => !prev)}
              onSelectOverview={() => push("/console/domains")}
              onSelectUncategorized={() =>
                push("/console/domains?view=uncategorized")
              }
              onSelectDomain={(id) => push(`/console/domains/${id}`)}
              onCreateSubdomain={(parent) =>
                setDialogMode({ kind: "create", parent })
              }
              onEditDomain={(domain) =>
                setDialogMode({ kind: "edit", domain })
              }
              onMoveDomain={(domain) =>
                setDialogMode({ kind: "move", domain })
              }
              onReorderDomain={handleReorder}
              onTransferDomain={(domain) =>
                setDialogMode({ kind: "transfer", domain })
              }
              onDeleteDomain={handleDelete}
            />
          </div>

          <div className="domain-workbench__stage">
            {isUncategorized ? (
              <UncategorizedAssetsView
                tree={tree}
                uncategorizedEntityCount={uncategorizedEntityCount}
                uncategorizedChannelCount={uncategorizedChannelCount}
                canWriteEntities={Boolean(canWriteEntities?.can)}
                canWriteChannels={Boolean(canWriteChannels?.can)}
                canWriteDomains={canWrite}
                onCreateDomain={() =>
                  setDialogMode({ kind: "create", parent: null })
                }
                onRefreshTree={() => void loadTree()}
              />
            ) : activeDomain ? (
              <Stack
                gap="sm"
                style={{ flex: "1 1 auto", minHeight: 0, overflow: "hidden" }}
              >
                {activeDomain.path.length > 1 && (
                  <Breadcrumbs fz="xs" data-testid="domain-path-breadcrumbs">
                    {activeDomain.path.map((crumb, index) =>
                      index === activeDomain.path.length - 1 ? (
                        <Text key={crumb.id} size="xs" fw={600}>
                          {crumb.name}
                        </Text>
                      ) : (
                        <Anchor
                          key={crumb.id}
                          component={ConsoleLink}
                          href={`/console/domains/${crumb.id}`}
                          size="xs"
                        >
                          {crumb.name}
                        </Anchor>
                      ),
                    )}
                  </Breadcrumbs>
                )}
                <PageTabs
                  tabs={tabItems}
                  value={tabState.value}
                  onChange={tabState.setTab}
                  fill
                >
                  {({ list, panels }) => (
                    <Stack
                      gap={0}
                      style={{ flex: "1 1 auto", minHeight: 0, overflow: "hidden" }}
                    >
                      {list}
                      {panels}
                    </Stack>
                  )}
                </PageTabs>
              </Stack>
            ) : (
              <DomainLandscape
                tree={tree}
                uncategorizedEntityCount={uncategorizedEntityCount}
                uncategorizedChannelCount={uncategorizedChannelCount}
                canWrite={canWrite}
                onCreateDomain={() =>
                  setDialogMode({ kind: "create", parent: null })
                }
                onSelectDomain={(id) => push(`/console/domains/${id}`)}
                onSelectUncategorized={() =>
                  push("/console/domains?view=uncategorized")
                }
              />
            )}
          </div>
        </div>
      </PageChrome>

      <DomainFormDialog
        opened={
          dialogMode.kind === "create" || dialogMode.kind === "edit"
        }
        mode={
          dialogMode.kind === "create" || dialogMode.kind === "edit"
            ? dialogMode
            : null
        }
        mutation={mutation}
        onClose={() => setDialogMode({ kind: "closed" })}
        onSaved={async (savedId, isCreate) => {
          await loadTree();
          if (isCreate) {
            push(`/console/domains/${savedId}`);
          }
        }}
      />

      <MoveDomainDialog
        opened={dialogMode.kind === "move"}
        domain={dialogMode.kind === "move" ? dialogMode.domain : null}
        tree={tree}
        mutation={mutation}
        onClose={() => setDialogMode({ kind: "closed" })}
        onMoved={async () => {
          await loadTree();
        }}
      />

      <TransferDomainDialog
        opened={dialogMode.kind === "transfer"}
        domain={dialogMode.kind === "transfer" ? dialogMode.domain : null}
        tree={tree}
        mutation={mutation}
        onClose={() => setDialogMode({ kind: "closed" })}
        onTransferred={async ({ deleted, targetDomainId, sourceDomainId }) => {
          await loadTree();
          if (deleted && domainId === sourceDomainId) {
            push(
              targetDomainId
                ? `/console/domains/${targetDomainId}`
                : "/console/domains",
            );
          }
        }}
      />

      {mutation.dialog}
    </>
  );
}
