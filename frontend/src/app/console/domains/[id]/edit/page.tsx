"use client";

import { useParams } from "next/navigation";
import { Suspense } from "react";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { DomainRecord } from "@/features/domains/DomainRecord";

export default function EditDomainPage() {
  const params = useParams<{ id: string }>();
  return (
    <Suspense fallback={<PageBodySkeleton />}>
      <DomainRecord mode="edit" domainId={params.id} />
    </Suspense>
  );
}
