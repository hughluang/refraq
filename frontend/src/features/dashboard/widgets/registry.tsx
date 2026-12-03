"use client";

import { useTranslate } from "@refinedev/core";

import { WidgetFrame } from "@/components/observation";
import { isConfigurable } from "@/features/dashboard/catalog";
import type { LayoutItem } from "@/features/dashboard/types";

import { AdminGovernanceFeedWindow } from "./AdminGovernanceFeedWindow";
import { AttentionSignalsWindow } from "./AttentionSignalsWindow";
import { BizChannelWatchWindow } from "./BizChannelWatchWindow";
import { BizChannelsOverviewWindow } from "./BizChannelsOverviewWindow";
import { BizDomainLandscapeWindow } from "./BizDomainLandscapeWindow";
import { BizEntityChangesWindow } from "./BizEntityChangesWindow";
import { BizEntityDataWindow } from "./BizEntityDataWindow";
import { EntityServingHealthWindow } from "./EntityServingHealthWindow";
import { MetadataMcpHealthWindow } from "./MetadataMcpHealthWindow";
import { OpsHostVitalsWindow } from "./OpsHostVitalsWindow";
import { OpsJobsSchedulesWindow } from "./OpsJobsSchedulesWindow";
import { OpsMirrorReplicationWindow } from "./OpsMirrorReplicationWindow";
import { OpsServiceHealthWindow } from "./OpsServiceHealthWindow";
import { RecentRecordsWindow } from "./RecentRecordsWindow";
import { SourceCollectionHealthWindow } from "./SourceCollectionHealthWindow";
import type { WindowChrome } from "./widgetKit";

const WINDOWS = {
  entity_serving_health: EntityServingHealthWindow,
  metadata_mcp_health: MetadataMcpHealthWindow,
  source_collection_health: SourceCollectionHealthWindow,
  attention_signals: AttentionSignalsWindow,
  recent_records: RecentRecordsWindow,
  biz_entity_data: BizEntityDataWindow,
  biz_entity_changes: BizEntityChangesWindow,
  biz_channels_overview: BizChannelsOverviewWindow,
  biz_channel_watch: BizChannelWatchWindow,
  biz_domain_landscape: BizDomainLandscapeWindow,
  ops_jobs_schedules: OpsJobsSchedulesWindow,
  ops_mirror_replication: OpsMirrorReplicationWindow,
  ops_host_vitals: OpsHostVitalsWindow,
  ops_service_health: OpsServiceHealthWindow,
  admin_governance_feed: AdminGovernanceFeedWindow,
} as const;

export function DashboardWindow({
  item,
  editMode,
  dragging,
  dragHandleProps,
  title,
  onConfigure,
  onRemove,
}: {
  item: LayoutItem;
  editMode: boolean;
  dragging: boolean;
  dragHandleProps: WindowChrome["dragHandleProps"];
  title: string;
  onConfigure?: () => void;
  onRemove?: () => void;
}) {
  const t = useTranslate();
  const chrome: WindowChrome = {
    title,
    editMode,
    dragging,
    dragHandleProps,
    configurable: isConfigurable(item.kind),
    onConfigure,
    onRemove,
  };
  const Window = WINDOWS[item.kind as keyof typeof WINDOWS];
  if (!Window) {
    return (
      <WidgetFrame {...chrome} state="empty" emptyMessage={t("dashboard.edit.empty")} />
    );
  }
  return <Window item={item} chrome={chrome} />;
}
