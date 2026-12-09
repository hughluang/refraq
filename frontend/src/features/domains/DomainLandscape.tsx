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

import { fetchDomainLandscape } from "./api";
import { DomainIcon } from "./DomainIcon";
import styles from "./DomainLandscape.module.css";
import { LandscapeMap } from "./landscape/LandscapeMap";
import { visibleLandscape } from "./landscape/lens";
import type {
  LandscapeCopy,
  LandscapeData,
  LandscapeFilter,
  LandscapeLens,
  LandscapeSelection,
} from "./landscape/types";
import type { DomainLandscapeResponse, DomainTreeResponse } from "./types";

type Props = {
  treeSnapshot: DomainTreeResponse | null;
  onSelectDomain: (id: string) => void;
  onSelectUncategorized: () => void;
};

type LoadResult = {
  treeSnapshot: Props["treeSnapshot"];
  attempt: number;
} & ({ data: LandscapeData } | { error: unknown });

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

function mapLandscape({ domains, assets, edges }: DomainLandscapeResponse): LandscapeData {
  return {
    domains: domains.map(({ parent_id, ...domain }) => ({ ...domain, parentId: parent_id })),
    assets: assets.map((asset) => ({
      id: asset.id,
      name: asset.name,
      description: asset.description,
      kind: asset.kind,
      domainId: asset.domain_id,
      status: asset.status,
      calls7d: asset.calls_7d,
      rowEstimate: asset.row_estimate,
      runs7d: asset.runs_7d,
      rowsWritten7d: asset.rows_written_7d,
    })),
    edges: edges.map(({ source, target, kind, attributes }) => ({
      id: JSON.stringify([source, kind, target]),
      source,
      target,
      kind,
      attributes,
    })),
  };
}

export function DomainLandscape({
  treeSnapshot,
  onSelectDomain,
  onSelectUncategorized,
}: Props) {
  const t = useTranslate();
  const [result, setResult] = useState<LoadResult>();
  const [attempt, setAttempt] = useState(0);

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

  if (!result || result.treeSnapshot !== treeSnapshot || result.attempt !== attempt) {
    return (
      <Box role="status" aria-label={t("common.loading")}>
        <PageBodySkeleton rows={2} />
      </Box>
    );
  }

  if ("error" in result) {
    const { error } = result;
    return (
      <PageError
        message={problemMessage(t, error, t("domains.landscape.loadFailed"))}
        requestId={error instanceof ApiError ? error.requestId : undefined}
        onRetry={() => setAttempt((value) => value + 1)}
      />
    );
  }

  if (result.data.assets.length === 0) {
    return (
      <EmptyState
        icon={<DomainIcon size={28} aria-hidden />}
        message={t(result.data.domains.length === 0 ? "domains.empty" : "domains.landscape.empty")}
      />
    );
  }

  return (
    <DomainLandscapeView
      data={result.data}
      onSelectDomain={onSelectDomain}
      onSelectUncategorized={onSelectUncategorized}
    />
  );
}

function DomainLandscapeView({
  data,
  onSelectDomain,
  onSelectUncategorized,
}: Omit<Props, "treeSnapshot"> & { data: LandscapeData }) {
  const t = useTranslate();
  const locale = useGetLocale()() ?? "en-US";
  const [selection, setSelection] = useState<LandscapeSelection>(null);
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
    edgeKind: {
      write: t("domains.landscape.kindWrite"),
      read: t("domains.landscape.kindRead"),
      reference: t("domains.landscape.kindReference"),
      call: t("domains.landscape.kindCall"),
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
    mapHint: t("domains.landscape.mapHint"),
    layerLabel: t("domains.landscape.layerLabel"),
    openDomain: t("domains.landscape.openDomain"),
    openAsset: t("domains.landscape.openAsset"),
    previousNode: t("domains.landscape.previousNode"),
    closeInspector: t("domains.landscape.closeInspector"),
    relationSummary: t("domains.landscape.relationSummary"),
    writers: t("domains.landscape.writers"),
    readers: t("domains.landscape.readers"),
    outboundReferences: t("domains.landscape.outboundReferences"),
    channelInputs: t("domains.landscape.channelInputs"),
    channelOutputs: t("domains.landscape.channelOutputs"),
    noRelations: t("domains.landscape.noRelations"),
    referenceFields: t("domains.landscape.referenceFields"),
    focusSource: t("domains.landscape.focusSource"),
    focusTarget: t("domains.landscape.focusTarget"),
    calls7d: t("domains.landscape.calls7d"),
    rowEstimate: t("domains.landscape.rowEstimate"),
    noRowEstimate: t("domains.landscape.noRowEstimate"),
    runs7d: t("domains.landscape.runs7d"),
    rowsWritten7d: t("domains.landscape.rowsWritten7d"),
  }), [t]);

  const { assets, domains, edges } = data;
  const byId = useMemo(() => new Map(assets.map((asset) => [asset.id, asset])), [assets]);
  const domainsById = useMemo(() => new Map(domains.map((domain) => [domain.id, domain])), [domains]);
  const format = useMemo(() => new Intl.NumberFormat(locale), [locale]);
  const visibility = useMemo(
    () => visibleLandscape(assets, edges, relationFilter),
    [assets, edges, relationFilter],
  );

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
        .filter((asset) => !visibility.assetIds || visibility.assetIds.has(asset.id))
        .map(({ id, name }) => ({ value: id, label: name })),
    [assets, visibility.assetIds],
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
    setSelection(id === null ? null : { kind: "asset", id });
    setFocusRevision((revision) => revision + 1);
  }, []);

  const applyFilter = (next: LandscapeFilter) => {
    setRelationFilter(next);
    const nextVisibility = visibleLandscape(assets, edges, next);
    setSelection((current) => {
      if (!current) return current;
      if (current.kind === "asset" && nextVisibility.assetIds && !nextVisibility.assetIds.has(current.id)) {
        return null;
      }
      if (current.kind === "edge" && nextVisibility.edgeIds && !nextVisibility.edgeIds.has(current.id)) {
        return null;
      }
      return current;
    });
  };

  const shownAssets = visibility.assetIds
    ? assets.filter((asset) => visibility.assetIds?.has(asset.id))
    : assets;
  const shownEdges = visibility.edgeIds ? visibility.edgeIds.size : edges.length;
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
    if (lens === "heat") {
      return asset.kind === "entity" ? asset.calls7d <= 0 : asset.runs7d <= 0;
    }
    if (lens === "volume") {
      return asset.kind === "entity" ? (asset.rowEstimate ?? 0) <= 0 : asset.rowsWritten7d <= 0;
    }
    return false;
  }).length;
  const summary = lens === "heat"
    ? t("domains.landscape.heatSummary", {
        calls: format.format(entityCalls),
        runs: format.format(channelRuns),
        cold: format.format(coldAssets),
      })
    : lens === "volume"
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
          value={lens}
          onChange={(value) => setLens(value as LandscapeLens)}
          data={LENSES.map((value) => ({ value, label: copy.lens[value] }))}
        />
        <Select
          className={styles.relationFilter}
          aria-label={copy.filterLabel}
          size="xs"
          allowDeselect={false}
          value={relationFilter}
          onChange={(value) => applyFilter((value as LandscapeFilter | null) ?? "all")}
          data={FILTERS.map((value) => ({ value, label: copy.filter[value] }))}
        />
        <Text className={styles.counts} size="xs" c="dimmed">
          {summary}
        </Text>
      </div>
      <div className={styles.stage}>
        <LandscapeMap
          {...data}
          copy={copy}
          lens={lens}
          relationFilter={relationFilter}
          selection={selection}
          focusRevision={focusRevision}
          onSelect={(next) => {
            setSelection(next);
            setFocusRevision((revision) => revision + 1);
          }}
          onOpenDomain={onSelectDomain}
          onOpenUncategorized={onSelectUncategorized}
        />
      </div>
    </section>
  );
}
