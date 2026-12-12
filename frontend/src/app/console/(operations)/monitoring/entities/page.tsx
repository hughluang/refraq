import { Suspense } from "react";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { EntityMonitoringPage } from "@/features/entities/monitoring/EntityMonitoringPage";

export default function ConsoleEntityMonitoringPage() {
  return (
    <Suspense fallback={<PageBodySkeleton />}>
      <EntityMonitoringPage />
    </Suspense>
  );
}
