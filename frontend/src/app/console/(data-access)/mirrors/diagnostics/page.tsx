"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";

function Redirect() {
  const router = useRouter();
  const search = useSearchParams();
  useEffect(() => {
    const query = search.toString();
    router.replace("/console/mirrors" + (query ? `?${query}` : ""));
  }, [router, search]);
  return <PageBodySkeleton />;
}

export default function DiagnosticsPage() {
  return <Suspense fallback={<PageBodySkeleton />}><Redirect /></Suspense>;
}
