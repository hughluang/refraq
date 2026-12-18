"use client";

import { Suspense, type ReactNode } from "react";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { DomainWorkbench } from "@/features/domains/DomainWorkbench";

export default function DomainsLayout({ children }: { children: ReactNode }) {
  return (
    <Suspense fallback={<PageBodySkeleton />}>
      {children}
      <DomainWorkbench />
    </Suspense>
  );
}
