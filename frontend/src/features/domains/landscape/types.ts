export type Domain = {
  id: string;
  name: string;
  parentId: string | null;
};

export type AssetStatus = "serving" | "not_serving" | "active" | "inactive" | "draft";

export type Asset = {
  id: string;
  name: string;
  description: string | null;
  kind: "entity" | "channel";
  domainId: string | null;
  status: AssetStatus;
  calls7d: number;
  rowEstimate: number | null;
  runs7d: number;
  rowsWritten7d: number;
};

export type EdgeKind = "reference" | "read" | "write" | "call";

export type Edge = {
  id: string;
  source: string;
  target: string;
  kind: EdgeKind;
  attributes: string[];
};

export type LandscapeData = {
  domains: Domain[];
  assets: Asset[];
  edges: Edge[];
};

export type LandscapeLens = "lineage" | "heat" | "volume";

export type LandscapeFilter =
  | "all"
  | EdgeKind
  | "hot"
  | "cold"
  | "isolated"
  | "unready";

export type LandscapeSelection =
  | { kind: "asset"; id: string }
  | { kind: "edge"; id: string }
  | null;

export type LandscapeCopy = {
  graphTitle: string;
  zoomIn: string;
  zoomOut: string;
  fitView: string;
  controls: string;
  kind: Record<Asset["kind"], string>;
  edgeKind: Record<EdgeKind, string>;
  status: Record<AssetStatus, string>;
  uncategorized: string;
  loading: string;
  loadError: string;
  retry: string;
  lensLabel: string;
  lens: Record<LandscapeLens, string>;
  filterLabel: string;
  filter: Record<LandscapeFilter, string>;
  legendHot: string;
  legendCold: string;
  mapHint: string;
  layerLabel: string;
  openDomain: string;
  openAsset: string;
  previousNode: string;
  closeInspector: string;
  relationSummary: string;
  writers: string;
  readers: string;
  outboundReferences: string;
  channelInputs: string;
  channelOutputs: string;
  noRelations: string;
  referenceFields: string;
  focusSource: string;
  focusTarget: string;
  calls7d: string;
  rowEstimate: string;
  noRowEstimate: string;
  runs7d: string;
  rowsWritten7d: string;
};
