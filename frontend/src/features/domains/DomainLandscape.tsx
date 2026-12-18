"use client";

import {
  Box,
  Button,
  SegmentedControl,
  Select,
  Text,
  type OptionsFilter,
} from "@mantine/core";
import { useGetLocale, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useMemo, useState } from "react";

import { EmptyState } from "@/components/feedback/EmptyState";
import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { PageError } from "@/components/feedback/PageError";
import { SearchIcon } from "@/components/icons";
import { ApiError } from "@/lib/api";
import { problemMessage } from "@/lib/problem";

import { fetchDomainLandscape, fetchDomainLandscapeActivity } from "./api";
import { DomainIcon } from "./DomainIcon";
import styles from "./DomainLandscape.module.css";
import { LandscapeMap } from "./landscape/LandscapeMap";
import { visibleLandscape } from "./landscape/lens";
import type {
  Asset,
  AssetActivity,
  LandscapeCopy,
  LandscapeData,
  LandscapeFilter,
  LandscapeLens,
  LandscapeSelection,
} from "./landscape/types";
import type {
  DomainLandscapeActivityResponse,
  DomainLandscapeResponse,
  DomainTreeResponse,
} from "./types";

type Props = {
  treeSnapshot: DomainTreeResponse | null;
  treeTrigger?: React.ReactNode;
  scope?: string | null;
  scopeRevision: number;
  assetId: string | null;
  onNavigate: (asset: Asset | null, correct?: boolean) => void;
  renderAction: (asset: Asset) => React.ReactNode;
  onSelectDomain: (id: string) => void;
  onSelectUncategorized: () => void;
};

type LoadResult = {
  treeSnapshot: Props["treeSnapshot"];
  attempt: number;
} & ({ data: LandscapeData } | { error: unknown });

type ActivityResult = {
  treeSnapshot: Props["treeSnapshot"];
  attempt: number;
  activityAttempt: number;
} & ({ byId: Map<string, AssetActivity> } | { error: unknown });

const LENSES: LandscapeLens[] = ["lineage", "heat", "volume"];
const FILTERS: LandscapeFilter[] = [
  "all",
  "write",
  "read",
  "reference",
  "call",
  "hot",
  "cold",
  "isolated",
  "unready",
];

export function mapLandscape({ domains, assets, edges }: DomainLandscapeResponse): LandscapeData {
  return {
    domains: domains.map(({ parent_id, ...domain }) => ({ ...domain, parentId: parent_id })),
    assets: assets.map((asset) => ({
      id: asset.id,
      name: asset.name,
      description: asset.description,
      kind: asset.kind,
      domainId: asset.domain_id,
      status: asset.status,
      calls7d: 0,
      rowEstimate: null,
      runs7d: 0,
      rowsWritten7d: 0,
    })),
    edges: edges.map(({ source, target, kind, attributes }) => ({
      id: JSON.stringify([source, kind, target]),
      // API edges start at the actor. Draw reads and references from their data source.
      source: kind === "read" || kind === "reference" ? target : source,
      target: kind === "read" || kind === "reference" ? source : target,
      kind,
      attributes,
    })),
  };
}

function mapActivity({ assets }: DomainLandscapeActivityResponse): Map<string, AssetActivity> {
  return new Map(
    assets.map((item) => [
      item.id,
      {
        calls7d: item.calls_7d,
        rowEstimate: item.row_estimate,
        runs7d: item.runs_7d,
        rowsWritten7d: item.rows_written_7d,
      },
    ]),
  );
}

export function DomainLandscape({
  treeSnapshot,
  ...navigation
}: Props) {
  const t = useTranslate();
  const [result, setResult] = useState<LoadResult>();
  const [activityResult, setActivityResult] = useState<ActivityResult>();
  const [attempt, setAttempt] = useState(0);
  const [activityAttempt, setActivityAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const request = { treeSnapshot, attempt };
    void fetchDomainLandscape({ signal: controller.signal }).then(
      (response) => {
        if (!controller.signal.aborted) {
          setResult({ ...request, data: mapLandscape(response) });
        }
      },
      (error: unknown) => {
        if (!controller.signal.aborted) {
          setResult({ ...request, error });
        }
      },
    );
    return () => controller.abort();
  }, [treeSnapshot, attempt]);

  useEffect(() => {
    const controller = new AbortController();
    const request = { treeSnapshot, attempt, activityAttempt };
    void fetchDomainLandscapeActivity({ signal: controller.signal }).then(
      (response) => {
        if (!controller.signal.aborted) {
          setActivityResult({ ...request, byId: mapActivity(response) });
        }
      },
      (error: unknown) => {
        if (!controller.signal.aborted) {
          setActivityResult({ ...request, error });
        }
      },
    );
    return () => controller.abort();
  }, [treeSnapshot, attempt, activityAttempt]);

  if (!result || result.treeSnapshot !== treeSnapshot || result.attempt !== attempt) {
    return (
      <>
        {navigation.treeTrigger}
        <Box role="status" aria-label={t("common.loading")}>
          <PageBodySkeleton rows={2} />
        </Box>
      </>
    );
  }

  if ("error" in result) {
    const { error } = result;
    return (
      <>
        {navigation.treeTrigger}
        <PageError
          message={problemMessage(t, error, t("domains.landscape.loadFailed"))}
          requestId={error instanceof ApiError ? error.requestId : undefined}
          onRetry={() => setAttempt((value) => value + 1)}
        />
      </>
    );
  }

  if (result.data.assets.length === 0) {
    return (
      <>
        {navigation.treeTrigger}
        <EmptyState
          icon={<DomainIcon size={28} aria-hidden />}
          message={t(result.data.domains.length === 0 ? "domains.empty" : "domains.landscape.empty")}
        />
      </>
    );
  }

  const currentActivity =
    activityResult &&
    activityResult.treeSnapshot === treeSnapshot &&
    activityResult.attempt === attempt &&
    activityResult.activityAttempt === activityAttempt
      ? activityResult
      : undefined;

  const activityState:
    | { status: "loading" }
    | { status: "ready"; byId: Map<string, AssetActivity> }
    | { status: "error" } = !currentActivity
    ? { status: "loading" }
    : "error" in currentActivity
      ? { status: "error" }
      : { status: "ready", byId: currentActivity.byId };

  return (
    <DomainLandscapeView
      data={result.data}
      activityState={activityState}
      onRetryActivity={() => setActivityAttempt((value) => value + 1)}
      {...navigation}
    />
  );
}

function DomainLandscapeView({
  data,
  activityState,
  onRetryActivity,
  onSelectDomain,
  onSelectUncategorized,
  assetId, scope, scopeRevision, onNavigate, renderAction, treeTrigger,
}: Omit<Props, "treeSnapshot"> & {
  data: LandscapeData;
  activityState:
    | { status: "loading" }
    | { status: "ready"; byId: Map<string, AssetActivity> }
    | { status: "error" };
  onRetryActivity: () => void;
}) {
  const t = useTranslate();
  const locale = useGetLocale()() ?? "en-US";
  const [lens, setLens] = useState<LandscapeLens>("lineage");
  const [relationFilter, setRelationFilter] = useState<LandscapeFilter>("all");
  const [search, setSearch] = useState("");
  const [focusRevision, setFocusRevision] = useState(0);

  const copy = useMemo<LandscapeCopy>(() => ({
    graphTitle: t("domains.landscape.graphTitle"),
    zoomIn: t("domains.graph.a11y.zoomIn"),
    zoomOut: t("domains.graph.a11y.zoomOut"),
    fitView: t("domains.landscape.fitView"),
    controls: t("domains.graph.a11y.controls"),
    kind: {
      entity: t("domains.landscape.kindEntity"),
      channel: t("domains.landscape.kindChannel"),
    },
    status: {
      serving: t("domains.landscape.statusServing"),
      not_serving: t("domains.landscape.statusNotServing"),
      active: t("domains.landscape.statusActive"),
      inactive: t("domains.landscape.statusInactive"),
      draft: t("domains.landscape.statusDraft"),
    },
    uncategorized: t("domains.uncategorized"),
    loading: t("domains.landscape.arranging"),
    loadError: t("domains.landscape.layoutFailed"),
    retry: t("common.retry"),
    lensLabel: t("domains.landscape.lensLabel"),
    lens: {
      lineage: t("domains.landscape.lensLineage"),
      heat: t("domains.landscape.lensHeat"),
      volume: t("domains.landscape.lensVolume"),
    },
    filterLabel: t("domains.landscape.filterLabel"),
    filter: {
      all: t("domains.landscape.filterAll"),
      write: t("domains.landscape.filterWrite"),
      read: t("domains.landscape.filterRead"),
      reference: t("domains.landscape.filterReference"),
      call: t("domains.landscape.filterCall"),
      hot: t("domains.landscape.filterHot"),
      cold: t("domains.landscape.filterCold"),
      isolated: t("domains.landscape.filterIsolated"),
      unready: t("domains.landscape.filterUnready"),
    },
    legendHot: t("domains.landscape.legendHot"),
    legendCold: t("domains.landscape.legendCold"),
    legendIntra: t("domains.landscape.legendIntra"),
    legendCross: t("domains.landscape.legendCross"),
    mapHint: t("domains.landscape.mapHint"),
    layerLabel: t("domains.landscape.layerLabel"),
    openDomain: t("domains.landscape.openDomain"),
    openAsset: t("domains.landscape.openAsset"),
    previousNode: t("domains.landscape.previousNode"),
    closeInspector: t("domains.landscape.closeInspector"),
    relationSummary: t("domains.landscape.relationSummary"),
    calls7d: t("domains.landscape.calls7d"),
    rowEstimate: t("domains.landscape.rowEstimate"),
    noRowEstimate: t("domains.landscape.noRowEstimate"),
    runs7d: t("domains.landscape.runs7d"),
    rowsWritten7d: t("domains.landscape.rowsWritten7d"),
  }), [t]);

  const { domains, edges } = data;
  const activityReady = activityState.status === "ready";
  const activityById = activityState.status === "ready" ? activityState.byId : null;
  const assets = useMemo(
    () =>
      activityById
        ? data.assets.map((asset) => {
            const metrics = activityById.get(asset.id);
            return metrics ? { ...asset, ...metrics } : asset;
          })
        : data.assets,
    [data.assets, activityById],
  );
  const effectiveLens: LandscapeLens = activityReady ? lens : "lineage";
  const effectiveFilter: LandscapeFilter =
    !activityReady && (relationFilter === "hot" || relationFilter === "cold")
      ? "all"
      : relationFilter;
  const byId = useMemo(() => new Map(assets.map((asset) => [asset.id, asset])), [assets]);
  const domainsById = useMemo(() => new Map(domains.map((domain) => [domain.id, domain])), [domains]);
  const scopeIds = useMemo(() => {
    if (scope === undefined) return undefined;
    const owners = new Set<string | null>([scope]);
    if (scope !== null) {
      for (const domain of domains) {
        let current = domain.parentId;
        while (current !== null) {
          if (current === scope) {
            owners.add(domain.id);
            break;
          }
          current = domainsById.get(current)?.parentId ?? null;
        }
      }
    }
    return new Set(data.assets.filter(asset => owners.has(asset.domainId)).map(asset => asset.id));
  }, [scope, domains, domainsById, data.assets]);
  const selection: LandscapeSelection = assetId && byId.has(assetId) ? { kind: "asset", id: assetId } : null;
  const format = useMemo(() => new Intl.NumberFormat(locale), [locale]);
  const visibility = useMemo(
    () => visibleLandscape(assets, edges, effectiveFilter),
    [assets, edges, effectiveFilter],
  );

  useEffect(() => {
    if (!assetId) return;
    const asset = byId.get(assetId);
    if (!asset || asset.domainId !== scope) onNavigate(asset ?? null, true);
  }, [assetId, byId, scope, onNavigate]);

  // A history entry may restore a selection hidden by the current filter.
  useEffect(() => {
    if (assetId && visibility.assetIds && !visibility.assetIds.has(assetId)) setRelationFilter("all");
    // Filter edits deliberately clear the selection through navigation.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [assetId]);

  const searchIndex = useMemo(() => {
    const paths = new Map<string, string>();
    const index = new Map<string, { path: string; text: string }>();
    for (const asset of assets) {
      let path = copy.uncategorized;
      if (asset.domainId !== null) {
        const cached = paths.get(asset.domainId);
        if (cached !== undefined) {
          path = cached;
        } else {
          const names: string[] = [];
          let owner = domainsById.get(asset.domainId);
          while (owner) {
            names.push(owner.name);
            owner = owner.parentId === null ? undefined : domainsById.get(owner.parentId);
          }
          path = names.reverse().join(" / ") || copy.uncategorized;
          paths.set(asset.domainId, path);
        }
      }
      index.set(asset.id, {
        path,
        text: `${asset.name} ${path} ${copy.kind[asset.kind]}`.toLocaleLowerCase(locale),
      });
    }
    return index;
  }, [assets, copy, domainsById, locale]);

  const options = useMemo(
    () =>
      assets
        .slice()
        .sort((a, b) => Number(scopeIds?.has(b.id) ?? false) - Number(scopeIds?.has(a.id) ?? false))
        .map(({ id, name }) => ({ value: id, label: name })),
    [assets, scopeIds],
  );

  const filter = useCallback<OptionsFilter>(
    ({ options, search, limit }) => {
      const query = search.trim().toLocaleLowerCase(locale);
      const matches = [];
      for (const option of options) {
        if ("value" in option && searchIndex.get(option.value)?.text.includes(query)) {
          matches.push(option);
          if (matches.length >= limit) break;
        }
      }
      return matches;
    },
    [locale, searchIndex],
  );

  const selectAsset = useCallback((id: string | null) => {
    if (id && visibility.assetIds && !visibility.assetIds.has(id)) setRelationFilter("all");
    onNavigate(id ? byId.get(id) ?? null : null);
    if (id === assetId) setFocusRevision((revision) => revision + 1);
  }, [assetId, onNavigate, byId, visibility]);

  const applyFilter = (next: LandscapeFilter) => {
    setRelationFilter(next);
    const nextVisibility = visibleLandscape(assets, edges, next);
    if (selection && nextVisibility.assetIds && !nextVisibility.assetIds.has(selection.id)) {
      selectAsset(null);
    }
  };

  const shownAssets = assets.filter(({ id }) =>
    (!scopeIds || scopeIds.has(id)) && (!visibility.assetIds || visibility.assetIds.has(id)));
  const shownEdges = edges.filter(({ source, target, id }) =>
    (!scopeIds || scopeIds.has(source) || scopeIds.has(target)) &&
    (!visibility.edgeIds || visibility.edgeIds.has(id))).length;
  const entityCalls = shownAssets.reduce(
    (sum, asset) => sum + (asset.kind === "entity" ? asset.calls7d : 0),
    0,
  );
  const channelRuns = shownAssets.reduce(
    (sum, asset) => sum + (asset.kind === "channel" ? asset.runs7d : 0),
    0,
  );
  const estimatedRows = shownAssets.reduce(
    (sum, asset) => sum + (asset.kind === "entity" ? (asset.rowEstimate ?? 0) : 0),
    0,
  );
  const rowsWritten = shownAssets.reduce(
    (sum, asset) => sum + (asset.kind === "channel" ? asset.rowsWritten7d : 0),
    0,
  );
  const coldAssets = shownAssets.filter((asset) => {
    if (effectiveLens === "heat") {
      return asset.kind === "entity" ? asset.calls7d <= 0 : asset.runs7d <= 0;
    }
    if (effectiveLens === "volume") {
      return asset.kind === "entity" ? (asset.rowEstimate ?? 0) <= 0 : asset.rowsWritten7d <= 0;
    }
    return false;
  }).length;
  const summary = effectiveLens === "heat"
    ? t("domains.landscape.heatSummary", {
        calls: format.format(entityCalls),
        runs: format.format(channelRuns),
        cold: format.format(coldAssets),
      })
    : effectiveLens === "volume"
      ? t("domains.landscape.volumeSummary", {
          rows: format.format(estimatedRows),
          written: format.format(rowsWritten),
          cold: format.format(coldAssets),
        })
      : t("domains.landscape.counts", {
          assets: format.format(shownAssets.length),
          relations: format.format(shownEdges),
        });

  return (
    <section className={styles.landscape} aria-label={copy.graphTitle} data-testid="domain-landscape">
      <div className={styles.toolbar}>
        {treeTrigger}
        <Select
          className={styles.search}
          aria-label={t("domains.landscape.search")}
          placeholder={t("domains.landscape.search")}
          nothingFoundMessage={t("domains.landscape.noResults")}
          searchable
          selectFirstOptionOnChange
          leftSection={<SearchIcon size={15} aria-hidden />}
          size="sm"
          data={options}
          limit={35}
          filter={filter}
          value={null}
          searchValue={search}
          onSearchChange={setSearch}
          onChange={(id) => {
            if (id === null) return;
            selectAsset(id);
            setSearch("");
          }}
          onDropdownClose={() => setSearch("")}
          renderOption={({ option }) => {
            const asset = byId.get(option.value)!;
            return (
              <span className={styles.option}>
                <span className={styles.glyph} data-kind={asset.kind} role="img" aria-label={copy.kind[asset.kind]} />
                <span className={styles.optionName}>{asset.name}</span>
                <Text className={styles.optionPath} component="span" size="xs" c="dimmed">
                  {searchIndex.get(asset.id)?.path}
                </Text>
              </span>
            );
          }}
        />
        <SegmentedControl
          className={styles.lens}
          size="xs"
          aria-label={copy.lensLabel}
          value={effectiveLens}
          onChange={(value) => setLens(value as LandscapeLens)}
          data={LENSES.map((value) => ({
            value,
            label: copy.lens[value],
            disabled: !activityReady && value !== "lineage",
          }))}
        />
        <Select
          className={styles.relationFilter}
          aria-label={copy.filterLabel}
          size="xs"
          allowDeselect={false}
          value={effectiveFilter}
          onChange={(value) => applyFilter((value as LandscapeFilter | null) ?? "all")}
          data={FILTERS.map((value) => ({
            value,
            label: copy.filter[value],
            disabled: !activityReady && (value === "hot" || value === "cold"),
          }))}
        />
        <div className={styles.counts}>
          <Text size="xs" c="dimmed">
            {scopeIds?.size === 0 ? t("domains.landscape.scopeEmpty")
              : !shownAssets.length ? t("domains.landscape.noResults") : summary}
          </Text>
          {activityState.status === "loading" && (
            <Text size="xs" c="dimmed" role="status">
              {t("domains.landscape.activityLoading")}
            </Text>
          )}
          {activityState.status === "error" && (
            <>
              <Text size="xs" c="red" role="status">
                {t("domains.landscape.activityFailed")}
              </Text>
              <Button size="compact-xs" variant="subtle" onClick={onRetryActivity}>
                {copy.retry}
              </Button>
            </>
          )}
        </div>
      </div>
      <div className={styles.stage}>
        <LandscapeMap
          scope={scope}
          scopeIds={scopeIds}
          renderAction={renderAction}
          gpuMessage={t("domains.landscape.noGpu")}
          layoutAssets={data.assets}
          domains={domains}
          assets={assets}
          edges={edges}
          copy={copy}
          lens={effectiveLens}
          relationFilter={effectiveFilter}
          activityPending={!activityReady}
          selection={selection}
          focusRevision={scopeRevision + focusRevision}
          onSelect={(next) => selectAsset(next?.id ?? null)}
          onOpenDomain={onSelectDomain}
          onOpenUncategorized={onSelectUncategorized}
        />
      </div>
    </section>
  );
}
