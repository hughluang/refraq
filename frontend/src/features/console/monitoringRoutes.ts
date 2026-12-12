import { GENERATED_MODULE_CATALOG } from "@/features/console/module-identity/generated-catalog";
import { ModuleId, type ModuleIdName } from "@/features/console/module-identity/generated-ids";

function monitoringRoutes(monitoringId: ModuleIdName, recordId: ModuleIdName) {
  const monitoring = GENERATED_MODULE_CATALOG.find(({ id }) => id === monitoringId);
  const record = GENERATED_MODULE_CATALOG.find(({ id }) => id === recordId);
  const show = monitoring?.routes.show;
  const recordShow = record?.routes.show;
  if (!monitoring?.routes.list || !show || !recordShow) {
    throw new Error(`Missing console routes for ${monitoringId} or ${recordId}`);
  }
  return {
    id: monitoring.id,
    labelKey: monitoring.label_key,
    list: monitoring.routes.list,
    show: (id: string) => show.replace(":id", encodeURIComponent(id)),
    record: (id: string) => recordShow.replace(":id", encodeURIComponent(id)),
  };
}

export type MonitoringRoutes = ReturnType<typeof monitoringRoutes>;

export const entityMonitoringRoutes = monitoringRoutes(
  ModuleId.entityMonitoring,
  ModuleId.entities,
);
export const channelMonitoringRoutes = monitoringRoutes(
  ModuleId.channelMonitoring,
  ModuleId.channels,
);
