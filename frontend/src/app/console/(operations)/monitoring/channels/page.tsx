import { Suspense } from "react";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { ChannelMonitoringPage } from "@/features/channels/monitoring/ChannelMonitoringPage";

export default function ConsoleChannelMonitoringPage() {
  return (
    <Suspense fallback={<PageBodySkeleton />}>
      <ChannelMonitoringPage />
    </Suspense>
  );
}
