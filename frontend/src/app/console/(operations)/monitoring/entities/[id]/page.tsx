"use client";

import { Suspense } from "react";
import { useParams } from "next/navigation";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { EntityMonitoringDetailPage } from "@/features/entities/monitoring/EntityMonitoringDetailPage";

export default function ConsoleEntityMonitoringDetailPage() {
  const params = useParams<{ id: string }>();
  return (
    <Suspense fallback={<PageBodySkeleton />}>
      <EntityMonitoringDetailPage entityId={params.id} />
    </Suspense>
  );
}
