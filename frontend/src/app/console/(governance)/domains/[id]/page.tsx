"use client";

import { useParams } from "next/navigation";
import { Suspense } from "react";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { DomainWorkbench } from "@/features/domains/DomainWorkbench";

export default function DomainDetailPage() {
  const params = useParams<{ id: string }>();
  return (
    <Suspense fallback={<PageBodySkeleton />}>
      <DomainWorkbench domainId={params.id} />
    </Suspense>
  );
}
