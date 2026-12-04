export type Domain = {
  id: string;
  name: string;
  parentId: string | null;
};

export type Asset = {
  id: string;
  name: string;
  description: string | null;
  kind: "entity" | "channel";
  domainId: string | null;
};

export type Edge = {
  id: string;
  source: string;
  target: string;
  kind: "reference" | "read" | "write" | "call";
  attributes: string[];
};

export type LandscapeData = {
  domains: Domain[];
  assets: Asset[];
  edges: Edge[];
};

export type LandscapeCopy = {
  graphTitle: string;
  zoomIn: string;
  zoomOut: string;
  fitView: string;
  controls: string;
  kind: Record<Asset["kind"], string>;
  verb: Record<Edge["kind"], string>;
  uncategorized: string;
  loading: string;
  loadError: string;
  retry: string;
  crossDomainOnly: string;
  crossDomainRelation: string;
  crossDomainBridgeUnit: string;
  mapHint: string;
  layerLabel: string;
  openDomain: string;
  openAsset: string;
  previousNode: string;
  closeInspector: string;
  relationSummary: string;
  crossRelationSummary: string;
  referenceFields: string;
};
