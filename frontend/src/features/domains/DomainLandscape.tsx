"use client";

import {
  Box,
  Button,
  Select,
  Text,
  type OptionsFilter,
} from "@mantine/core";
import { useGetLocale, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useMemo, useState } from "react";

import { EmptyState } from "@/components/feedback/EmptyState";
import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { PageError } from "@/components/feedback/PageError";
import { FilterIcon, SearchIcon } from "@/components/icons";
import { ApiError } from "@/lib/api";
import { problemMessage } from "@/lib/problem";

import { fetchDomainLandscape } from "./api";
import { DomainIcon } from "./DomainIcon";
import styles from "./DomainLandscape.module.css";
import { LandscapeMap } from "./landscape/LandscapeMap";
import type { Edge, LandscapeCopy, LandscapeData } from "./landscape/types";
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

function mapLandscape({ domains, assets, edges }: DomainLandscapeResponse): LandscapeData {
  return {
    domains: domains.map(({ parent_id, ...domain }) => ({ ...domain, parentId: parent_id })),
    assets: assets.map(({ domain_id, ...asset }) => ({ ...asset, domainId: domain_id })),
    edges: edges.map((edge) => ({
      ...edge,
      id: JSON.stringify([edge.source, edge.kind, edge.target]),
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
  const [{ assetId: selectedId, edge: selectedEdge }, setSelection] = useState<{
    assetId: string | null;
    edge: Edge | null;
  }>({
    assetId: null,
    edge: null,
  });
  const [search, setSearch] = useState("");
  const [crossOnly, setCrossOnly] = useState(false);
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
    verb: {
      read: t("domains.graph.roleRead"),
      write: t("domains.graph.roleWrite"),
      reference: t("domains.graph.legendReference"),
      call: t("domains.landscape.call"),
    },
    uncategorized: t("domains.uncategorized"),
    loading: t("domains.landscape.arranging"),
    loadError: t("domains.landscape.layoutFailed"),
    retry: t("common.retry"),
    crossDomainOnly: t("domains.landscape.crossDomainOnly"),
    crossDomainRelation: t("domains.landscape.crossDomainRelation"),
    crossDomainBridgeUnit: t("domains.landscape.crossDomainBridgeUnit"),
    mapHint: t("domains.landscape.mapHint"),
    layerLabel: t("domains.landscape.layerLabel"),
    openDomain: t("domains.landscape.openDomain"),
    openAsset: t("domains.landscape.openAsset"),
    previousNode: t("domains.landscape.previousNode"),
    closeInspector: t("domains.landscape.closeInspector"),
    relationSummary: t("domains.landscape.relationSummary"),
    crossRelationSummary: t("domains.landscape.crossRelationSummary"),
    referenceFields: t("domains.landscape.referenceFields"),
  }), [t]);

  const { assets, domains, edges } = data;
  const byId = useMemo(() => new Map(assets.map((asset) => [asset.id, asset])), [assets]);
  const domainsById = useMemo(() => new Map(domains.map((domain) => [domain.id, domain])), [domains]);
  const format = useMemo(() => new Intl.NumberFormat(locale), [locale]);

  // Compute root domain id per asset for cross-domain filtering
  const { crossEdgeCount, crossAssetIds, crossEdgeIds } = useMemo(() => {
    const rootOfDomain = (domainId: string | null): string | null => {
      if (!domainId || !domainsById.has(domainId)) return null;
      let cur = domainsById.get(domainId)!;
      while (cur.parentId && domainsById.has(cur.parentId)) {
        cur = domainsById.get(cur.parentId)!;
      }
      return cur.id;
    };
    const rootOfAsset = new Map<string, string | null>();
    for (const asset of assets) {
      rootOfAsset.set(asset.id, rootOfDomain(asset.domainId));
    }
    const cEdges = new Set<string>();
    const cAssets = new Set<string>();
    for (const edge of edges) {
      const rs = rootOfAsset.get(edge.source) ?? null;
      const rt = rootOfAsset.get(edge.target) ?? null;
      if (rs !== null && rt !== null && rs !== rt) {
        cEdges.add(edge.id);
        cAssets.add(edge.source);
        cAssets.add(edge.target);
      }
    }
    return { crossEdgeCount: cEdges.size, crossAssetIds: cAssets, crossEdgeIds: cEdges };
  }, [assets, domainsById, edges]);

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
        .filter((a) => !crossOnly || crossAssetIds.has(a.id))
        .map(({ id, name }) => ({ value: id, label: name })),
    [assets, crossOnly, crossAssetIds],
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
    setSelection({ assetId: id, edge: null });
    setFocusRevision((revision) => revision + 1);
  }, []);

  const selectEdge = useCallback((edge: Edge | null) => {
    setSelection({ assetId: null, edge });
    if (edge) setFocusRevision((revision) => revision + 1);
  }, []);

  const toggleCrossOnly = () => {
    const next = !crossOnly;
    setCrossOnly(next);
    if (next) {
      setSelection((prev) => {
        const assetOutside = prev.assetId !== null && !crossAssetIds.has(prev.assetId);
        const edgeOutside = prev.edge !== null && !crossEdgeIds.has(prev.edge.id);
        if (assetOutside || edgeOutside) {
          return { assetId: null, edge: null };
        }
        return prev;
      });
    }
  };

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
        <Button
          size="xs"
          variant={crossOnly ? "light" : "default"}
          color={crossOnly ? "orange" : "gray"}
          leftSection={<FilterIcon size={14} aria-hidden />}
          aria-pressed={crossOnly}
          disabled={crossEdgeCount === 0}
          onClick={toggleCrossOnly}
        >
          {copy.crossDomainOnly}
        </Button>
        <Text className={styles.counts} size="xs" c="dimmed">
          {crossOnly
            ? t("domains.landscape.crossDomainStats", {
                assets: format.format(crossAssetIds.size),
                relations: format.format(crossEdgeCount),
              })
            : t("domains.landscape.counts", {
                assets: format.format(assets.length),
                relations: format.format(edges.length),
              })}
        </Text>
      </div>
      <div className={styles.stage}>
        <LandscapeMap
          {...data}
          copy={copy}
          crossOnly={crossOnly}
          selectedId={selectedId}
          selectedEdge={selectedEdge}
          focusRevision={focusRevision}
          onSelect={selectAsset}
          onSelectEdge={selectEdge}
          onOpenDomain={onSelectDomain}
          onOpenUncategorized={onSelectUncategorized}
        />
      </div>
    </section>
  );
}
