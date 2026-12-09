import type { Asset, Edge, LandscapeFilter, LandscapeLens } from "./types";

export type LensGlyph = {
  metric: number;
  cold: boolean;
};

export function assetIsHot(asset: Asset): boolean {
  if (asset.kind === "entity") {
    return asset.calls7d > 0 || (asset.rowEstimate ?? 0) > 0;
  }
  return asset.runs7d > 0 || asset.rowsWritten7d > 0;
}

export function assetIsUnready(asset: Asset): boolean {
  return asset.status !== "serving" && asset.status !== "active";
}

export function normalizeLensMetrics(
  assets: Asset[],
  lens: LandscapeLens,
): Map<string, LensGlyph> {
  const raws = assets.map(asset => rawActivity(asset, lens));
  const peak = raws.reduce((max, value) => Math.max(max, value), 0);
  const scale = Math.log1p(Math.max(peak, 1));
  return new Map(
    assets.map((asset, index) => {
      const raw = raws[index];
      return [
        asset.id,
        {
          metric: Math.log1p(raw) / scale,
          cold: lens !== "lineage" && raw <= 0,
        },
      ];
    }),
  );
}

function rawActivity(asset: Asset, lens: LandscapeLens): number {
  if (lens === "lineage") return 0;
  if (lens === "heat") return asset.kind === "entity" ? asset.calls7d : asset.runs7d;
  return asset.kind === "entity" ? (asset.rowEstimate ?? 0) : asset.rowsWritten7d;
}

export function visibleLandscape(
  assets: Asset[],
  edges: Edge[],
  filter: LandscapeFilter,
): { assetIds: Set<string> | null; edgeIds: Set<string> | null } {
  if (filter === "all") return { assetIds: null, edgeIds: null };

  if (filter === "write" || filter === "read" || filter === "reference" || filter === "call") {
    const edgeIds = new Set(edges.filter(edge => edge.kind === filter).map(edge => edge.id));
    const assetIds = new Set<string>();
    for (const edge of edges) {
      if (!edgeIds.has(edge.id)) continue;
      assetIds.add(edge.source);
      assetIds.add(edge.target);
    }
    return { assetIds, edgeIds };
  }

  const assetIds = new Set(
    assets.filter(asset => {
      if (filter === "hot") return assetIsHot(asset);
      if (filter === "cold") return !assetIsHot(asset);
      if (filter === "unready") return assetIsUnready(asset);
      return !edges.some(edge => edge.source === asset.id || edge.target === asset.id);
    }).map(asset => asset.id),
  );
  const edgeIds = new Set(
    edges
      .filter(edge => assetIds.has(edge.source) && assetIds.has(edge.target))
      .map(edge => edge.id),
  );
  return { assetIds, edgeIds };
}
