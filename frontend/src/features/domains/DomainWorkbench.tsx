"use client";

import { Anchor, Breadcrumbs, Button, Drawer, Text } from "@mantine/core";
import { useCan, usePermissions, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { useConsoleMutation } from "@/components/feedback/useConsoleMutation";
import { PlusIcon } from "@/components/icons";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { confirmLeave, navigationNeedsConfirm } from "@/components/navigation/leaveGuard";
import { useConsoleLocation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { deleteDomain, fetchDomainTree, reorderDomains } from "@/features/domains/api";
import {
  DomainFormDialog,
  MoveDomainDialog,
  TransferDomainDialog,
  type DomainDialogMode,
} from "@/features/domains/DomainDialogs";
import { AssetTabs } from "./DomainAssetTabs";
import { DomainAssignModal } from "./DomainAssignModal";
import { setEntityDomain } from "@/features/entities/definitions/api";
import { setChannelDomain } from "@/features/channels/definitions/api";
import type { Asset } from "./landscape/types";
import { DomainLandscape } from "@/features/domains/DomainLandscape";
import { DomainMenu, DomainTreeRail } from "./DomainTreeRail";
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
import type { DomainTreeNode, DomainTreeResponse } from "@/features/domains/types";

function domainUrl(scope?: string | null, asset?: string) {
  const params = new URLSearchParams();
  if (scope === null) params.set("view", "uncategorized");
  if (asset) params.set("asset", asset);
  const base = scope ? `/console/domains/${scope}` : "/console/domains";
  return params.size ? `${base}?${params}` : base;
}

// Both routes host the same client-side map. Next synchronizes pathname and
// search params for native history entries without fetching a new route.
async function selectLocation(url: string, replace = false) {
  if (navigationNeedsConfirm(url) && !(await confirmLeave())) return;
  if (url === window.location.pathname + window.location.search) return;
  if (replace) window.history.replaceState(null, "", url);
  else window.history.pushState(null, "", url);
}

export function DomainWorkbench() {
  const t = useTranslate();
  const translateRef = useRef(t);
  translateRef.current = t;
  const { pathname, search } = useConsoleLocation();
  const domainId = pathname.split("/")[3] || undefined;
  const isUncategorized = !domainId && search.get("view") === "uncategorized";

  const { data: canWriteDomain } = useCan({
    resource: ModuleId.domains,
    action: ModuleAction.create,
  });
  // The entity catalogue also admits data-only readers. This drawer lists definitions.
  const { data: permissions } = usePermissions<string[]>({});
  const canReadEntities = permissions?.includes("entity:read") ?? false;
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

  const [scopeRevision, setScopeRevision] = useState(0);
  const [assign, setAssign] = useState<Asset | null>(null);
  const [treeData, setTreeData] = useState<DomainTreeResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [dialogMode, setDialogMode] = useState<DomainDialogMode>({
    kind: "closed",
  });
  const [railOpen, setRailOpen] = useState(true);

  const [workbench, setWorkbench] = useState<HTMLDivElement | null>(null);
  const [arrangement, setArrangement] = useState<DomainWorkbenchArrangement>("columns");
  const prevArrangementRef = useRef<DomainWorkbenchArrangement>("columns");

  useLayoutEffect(() => {
    const el = workbench;
    if (!el || typeof ResizeObserver === "undefined") return;
    const measure = () => {
      if (!el.clientWidth) return;
      const rootFont = Number.parseFloat(
        getComputedStyle(document.documentElement).fontSize || "16",
      );
      const next = domainWorkbenchArrangement(el.clientWidth, rootFont);
      setArrangement(next);
      if (prevArrangementRef.current !== next) {
        prevArrangementRef.current = next;
        setRailOpen(next === "columns");
      }
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [workbench]);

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
          presentProblemNotification(translateRef.current, err, {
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
    [],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadTree(controller.signal);
    return () => controller.abort();
  }, [loadTree]);

  const tree = treeData?.domains ?? [];
  const uncategorizedEntityCount = treeData?.uncategorized_entity_count ?? 0;
  const uncategorizedChannelCount = treeData?.uncategorized_channel_count ?? 0;
  const uncategorizedTotal = uncategorizedEntityCount + uncategorizedChannelCount;

  const activeDomain = useMemo(
    () => (domainId ? findDomainInTree(tree, domainId) : null),
    [tree, domainId],
  );

  const handleReorder = (domain: DomainTreeNode, direction: "up" | "down") => {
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
          void selectLocation(domainUrl(domain.parent_id ?? undefined), true);
        }
      },
    });
  };

  const scope = isUncategorized ? null : domainId;
  const assetId = search.get("asset");
  const tab = search.get("tab");
  const firstTab = canReadEntities ? "entities" : canReadChannels?.can ? "channels" : null;
  const drawerOpen = Boolean(
    (activeDomain || isUncategorized) && firstTab && (tab === "entities" || tab === "channels"),
  );
  const canManage =
    (canReadEntities && canWriteEntities?.can) || (canReadChannels?.can && canWriteChannels?.can);
  const manageLabel = t(
    !canManage
      ? "domains.actions.viewAssets"
      : isUncategorized
        ? "domains.actions.classify"
        : "domains.actions.manageAssets",
  );
  const changeTab = (value: string) => {
    const params = new URLSearchParams(search.toString());
    params.delete("asset");
    params.set("tab", value);
    void selectLocation(`${domainUrl(domainId)}?${params}`, true);
  };
  const selectScope = (id?: string | null) => {
    if (arrangement === "band") setRailOpen(false);
    if (id === scope && !assetId) setScopeRevision((n) => n + 1);
    else void selectLocation(domainUrl(id));
  };
  const menuActions = {
    onCreateSubdomain: (parent: DomainTreeNode) => setDialogMode({ kind: "create", parent }),
    onEditDomain: (domain: DomainTreeNode) => setDialogMode({ kind: "edit", domain }),
    onMoveDomain: (domain: DomainTreeNode) => setDialogMode({ kind: "move", domain }),
    onTransferDomain: (domain: DomainTreeNode) => setDialogMode({ kind: "transfer", domain }),
    onReorderDomain: handleReorder,
    onDeleteDomain: handleDelete,
  };

  let pageStatus: "ready" | "loading" | "unloaded" | "notFound" = "ready";
  if (loading && !treeData) {
    pageStatus = "loading";
  } else if (failed && !treeData) {
    pageStatus = "unloaded";
  } else if (domainId && treeData && !activeDomain) {
    pageStatus = "notFound";
  }

  const rail = (
    <DomainTreeRail
      tree={tree}
      activeDomainId={domainId ?? null}
      isUncategorized={isUncategorized}
      uncategorizedCount={uncategorizedTotal}
      canWrite={canWrite}
      open={railOpen}
      inDrawer={arrangement === "band"}
      assetId={assetId}
      onToggleOpen={() => setRailOpen((prev) => !prev)}
      onSelectOverview={() => selectScope()}
      onSelectUncategorized={() => selectScope(null)}
      onSelectDomain={selectScope}
      {...menuActions}
    />
  );

  const headerActions = (
    <HeaderActions
      standard={
        <>
          {canWrite && (
            <HeaderAction>
              <Button
                leftSection={<PlusIcon size={14} />}
                onClick={() => setDialogMode({ kind: "create", parent: null })}
              >
                {t("domains.create")}
              </Button>
            </HeaderAction>
          )}
          {firstTab && (activeDomain || isUncategorized) && (
            <HeaderAction primary>
              <Button onClick={() => changeTab(firstTab)}>{manageLabel}</Button>
            </HeaderAction>
          )}
          {canWrite && activeDomain && (
            <DomainMenu tree={tree} domain={activeDomain} {...menuActions} />
          )}
        </>
      }
    />
  );

  return (
    <>
      <PageChrome
        title={t(isUncategorized ? "domains.uncategorized" : "domains.title")}
        recordTitle={activeDomain?.name}
        breadcrumbLabel={isUncategorized ? t("domains.uncategorized") : undefined}
        description={activeDomain?.description ?? undefined}
        actions={headerActions}
        fill
        status={pageStatus}
        onRetry={() => void loadTree()}
      >
        <div
          ref={setWorkbench}
          className={`domain-workbench domain-workbench--${arrangement}`}
          data-rail={railOpen ? "true" : "false"}
        >
          {railOpen && <div className="domain-workbench__rail">
            {arrangement === "band" ? (
              <Drawer
                opened
                onClose={() => setRailOpen(false)}
                size="min(22rem, 100%)"
                title={t("domains.title")}
                styles={{
                  content: { display: "flex", flexDirection: "column" },
                  body: { display: "flex", flex: 1, minHeight: 0 },
                }}
              >
                {rail}
              </Drawer>
            ) : (
              rail
            )}
          </div>}

          <div className="domain-workbench__stage">
            {activeDomain && activeDomain.path.length > 1 && (
              <Breadcrumbs fz="xs" data-testid="domain-path-breadcrumbs">
                {activeDomain.path.map((crumb, index) =>
                  index === activeDomain.path.length - 1 ? (
                    <Text key={crumb.id} size="xs" fw={600}>
                      {crumb.name}
                    </Text>
                  ) : (
                    <Anchor
                      key={crumb.id}
                      onClick={(event) => {
                        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
                        event.preventDefault();
                        selectScope(crumb.id);
                      }}
                      href={`/console/domains/${crumb.id}`}
                      size="xs"
                    >
                      {crumb.name}
                    </Anchor>
                  ),
                )}
              </Breadcrumbs>
            )}
            <DomainLandscape
              treeSnapshot={treeData}
              treeTrigger={!railOpen ? rail : null}
              scope={scope}
              scopeRevision={scopeRevision}
              assetId={assetId}
              onSelectDomain={selectScope}
              onSelectUncategorized={() => selectScope(null)}
              onNavigate={(asset, correct) => {
                if (drawerOpen && correct) return;
                const url = asset ? domainUrl(asset.domainId, asset.id) : domainUrl(scope);
                void selectLocation(url, correct || !asset);
              }}
              renderAction={(asset) =>
                tree.length > 0 &&
                (asset.kind === "entity" ? canWriteEntities?.can : canWriteChannels?.can) && (
                  <Button variant="light" size="compact-xs" onClick={() => setAssign(asset)}>
                    {t(asset.domainId ? "domains.actions.reassign" : "domains.actions.assign")}
                  </Button>
                )
              }
            />
          </div>
        </div>
      </PageChrome>

      <Drawer
        opened={drawerOpen}
        onClose={() => void selectLocation(domainUrl(scope, assetId ?? undefined), true)}
        position="right"
        size="min(62rem, 100%)"
        title={`${manageLabel} · ${activeDomain?.path.map((item) => item.name).join(" / ") ?? t("domains.uncategorized")}`}
        styles={{
          content: { display: "flex", flexDirection: "column" },
          body: { display: "flex", flexDirection: "column", flex: 1, minHeight: 0 },
        }}
      >
        {drawerOpen && (
          <AssetTabs
            key={scope ?? "uncategorized"}
            domain={activeDomain}
            tree={tree}
            tab={tab}
            onTabChange={changeTab}
            canReadEntities={canReadEntities}
            canReadChannels={Boolean(canReadChannels?.can)}
            uncategorizedEntityCount={uncategorizedEntityCount}
            uncategorizedChannelCount={uncategorizedChannelCount}
            canWriteEntities={Boolean(canWriteEntities?.can)}
            canWriteChannels={Boolean(canWriteChannels?.can)}
            onCreateDomain={
              canWrite ? () => setDialogMode({ kind: "create", parent: null }) : undefined
            }
            onRefreshTree={() => void loadTree()}
          />
        )}
      </Drawer>

      {assign && (
        <DomainAssignModal
          opened
          count={1}
          assetName={assign.name}
          tree={tree}
          countKind={assign.kind}
          initialDomainId={assign.domainId}
          saving={mutation.submitting}
          onClose={() => setAssign(null)}
          onConfirm={(target) =>
            mutation.run({
              key: `assign-${assign.id}`,
              safety: "immediate",
              outcome: t("domains.assignSaved", { count: 1 }),
              recordName: assign.name,
              execute: async () => {
                const update = assign.kind === "entity" ? setEntityDomain : setChannelDomain;
                await update(assign.id, target);
              },
              onSuccess: async () => {
                setAssign(null);
                await loadTree();
                void selectLocation(domainUrl(target, assign.id), true);
              },
            })
          }
        />
      )}

      <DomainFormDialog
        mode={dialogMode.kind === "create" || dialogMode.kind === "edit" ? dialogMode : null}
        mutation={mutation}
        onClose={() => setDialogMode({ kind: "closed" })}
        onSaved={async (savedId, isCreate) => {
          await loadTree();
          if (isCreate && !drawerOpen) {
            void selectLocation(`/console/domains/${savedId}`);
          }
        }}
      />

      <MoveDomainDialog
        domain={dialogMode.kind === "move" ? dialogMode.domain : null}
        tree={tree}
        mutation={mutation}
        onClose={() => setDialogMode({ kind: "closed" })}
        onMoved={loadTree}
      />

      <TransferDomainDialog
        domain={dialogMode.kind === "transfer" ? dialogMode.domain : null}
        tree={tree}
        mutation={mutation}
        onClose={() => setDialogMode({ kind: "closed" })}
        onTransferred={async ({ deleted, targetDomainId, sourceDomainId }) => {
          await loadTree();
          if (deleted && domainId === sourceDomainId) {
            void selectLocation(targetDomainId ? `/console/domains/${targetDomainId}` : "/console/domains", true);
          }
        }}
      />

      {mutation.dialog}
    </>
  );
}
