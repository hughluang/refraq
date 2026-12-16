import { entityMonitoringRoutes } from "@/features/console/monitoringRoutes";

import type { MonitoringWindow } from "./types";

export function monitoringHref(
  path: string,
  window: MonitoringWindow,
  params = new URLSearchParams(),
) {
  if (window !== "1h") params.set("window", window);
  return params.size ? `${path}?${params}` : path;
}

export function monitoringDetailHref(entityId: string, window: MonitoringWindow) {
  return monitoringHref(entityMonitoringRoutes.show(entityId), window);
}

export function accessLogsHref(entityId: string, window: MonitoringWindow, outcome?: string | null) {
  const params = new URLSearchParams({ tab: "logs", entity_id: entityId });
  if (outcome) params.set("outcome", outcome);
  return monitoringHref(entityMonitoringRoutes.list, window, params);
}
