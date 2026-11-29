"use client";

import { useParams } from "next/navigation";
import { Suspense } from "react";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { DomainPanoramaWorkbench } from "@/features/domains/DomainPanoramaWorkbench";

export default function DomainPanoramaPage() {
  const params = useParams<{ id: string }>();
  return (
    <Suspense fallback={<PageBodySkeleton />}>
      <DomainPanoramaWorkbench domainId={params.id} />
    </Suspense>
  );
}
