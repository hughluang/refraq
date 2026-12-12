import type { Tone } from "@/components/display/statusTone";
import { toneMantineColor } from "@/components/display/statusTone";

import type { OutcomeClass, PillarName, PillarStatus } from "./types";

export const PILLAR_ORDER: readonly PillarName[] = [
  "service",
  "freshness",
  "volume",
  "structure",
  "quality",
  "lineage",
];

export function pillarTone(status: PillarStatus): Tone {
  if (status === "unhealthy") return "danger";
  if (status === "attention") return "warning";
  if (status === "healthy") return "success";
  return "neutral";
}

export function pillarColor(status: PillarStatus): string {
  return toneMantineColor(pillarTone(status));
}

export function pillarLabelKey(pillar: PillarName): string {
  return `entityMonitoring.pillar.${pillar}`;
}

export function pillarStatusLabelKey(status: PillarStatus): string {
  return `entityMonitoring.status.${status}`;
}

export function outcomeClassColor(classification: OutcomeClass): string {
  return classification === "caller" ? "orange" : "red";
}

export function outcomeClassLabelKey(classification: OutcomeClass): string {
  return classification === "caller"
    ? "entityMonitoring.classification.caller"
    : "entityMonitoring.classification.service";
}

export function formatDurationMs(ms: number | null | undefined): string {
  if (ms == null) return "—";
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}
