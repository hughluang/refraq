"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { DomainRecord } from "@/features/domains/DomainRecord";

function NewDomainInner() {
  const searchParams = useSearchParams();
  const parentId = searchParams.get("parent_id");
  return <DomainRecord mode="create" initialParentId={parentId} />;
}

export default function NewDomainPage() {
  return (
    <Suspense fallback={<PageBodySkeleton />}>
      <NewDomainInner />
    </Suspense>
  );
}
