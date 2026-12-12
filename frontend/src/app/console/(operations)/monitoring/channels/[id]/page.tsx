"use client";

import { Suspense } from "react";
import { useParams } from "next/navigation";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { ChannelMonitoringDetailPage } from "@/features/channels/monitoring/ChannelMonitoringDetailPage";

export default function ConsoleChannelMonitoringDetailPage() {
  const params = useParams<{ id: string }>();
  return (
    <Suspense fallback={<PageBodySkeleton />}>
      <ChannelMonitoringDetailPage channelId={params.id} />
    </Suspense>
  );
}
