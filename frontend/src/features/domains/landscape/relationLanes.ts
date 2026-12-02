import type { Edge } from "./types";

export function relationLanes(edges: Edge[]) {
  const pairs = new Map<string, Edge[]>();
  for (const edge of edges) {
    const key = JSON.stringify([edge.source, edge.target].sort());
    const pair = pairs.get(key) ?? [];
    pair.push(edge);
    pairs.set(key, pair);
  }
  const laneByEdge = new Map<Edge, number>();
  for (const pair of pairs.values()) {
    pair.forEach((edge, index) => {
      const lane = index - (pair.length - 1) / 2;
      laneByEdge.set(edge, edge.source > edge.target ? -lane : lane);
    });
  }
  return laneByEdge;
}
