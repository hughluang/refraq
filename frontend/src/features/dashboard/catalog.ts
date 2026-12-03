import type { GridBounds } from "@/features/dashboard/grid/gridMath";

import type { LayoutItem, WindowSpec } from "./types";

export const CONFIGURABLE_KINDS = new Set([
  "entity_serving_health",
  "metadata_mcp_health",
  "source_collection_health",
  "biz_entity_data",
  "biz_entity_changes",
  "biz_channels_overview",
  "biz_channel_watch",
  "ops_jobs_schedules",
  "ops_mirror_replication",
  "ops_host_vitals",
  "ops_service_health",
  "admin_governance_feed",
]);

export function isConfigurable(kind: string): boolean {
  return CONFIGURABLE_KINDS.has(kind);
}

export function boundsFor(
  item: LayoutItem,
  catalog: readonly WindowSpec[],
): GridBounds {
  const spec = catalog.find((entry) => entry.kind === item.kind);
  if (!spec) return { minW: 3, minH: 2, maxW: 12, maxH: 8 };
  return {
    minW: spec.min_w,
    minH: spec.min_h,
    maxW: spec.max_w,
    maxH: spec.max_h,
  };
}

export function categoryLabelKey(category: WindowSpec["category"]): string {
  if (category === "health") return "dashboard.edit.category.health";
  if (category === "signals") return "dashboard.edit.category.signals";
  if (category === "business") return "dashboard.edit.category.business";
  return "dashboard.edit.category.operations";
}
