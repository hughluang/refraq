"use client";

import { Suspense } from "react";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { DomainWorkbench } from "@/features/domains/DomainWorkbench";

export default function DomainsPage() {
  return (
    <Suspense fallback={<PageBodySkeleton />}>
      <DomainWorkbench />
    </Suspense>
  );
}
