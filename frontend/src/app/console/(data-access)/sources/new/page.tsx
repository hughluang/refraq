"use client";

import { Suspense } from "react";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { SourceRecord } from "@/features/metadata/sources/SourceRecord";

export default function SourceCreatePage() {
  return (
    <Suspense fallback={<PageBodySkeleton />}>
      <SourceRecord mode="create" />
    </Suspense>
  );
}
