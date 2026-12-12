"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { OAuthClientRecord } from "@/features/identity/oauth-clients/OAuthClientRecord";

function OAuthClientCreateInner() {
  const searchParams = useSearchParams();
  const initialProviderId = searchParams.get("provider_id") ?? undefined;
  return (
    <OAuthClientRecord mode="create" initialProviderId={initialProviderId} />
  );
}

export default function OAuthClientCreatePage() {
  return (
    <Suspense fallback={<PageBodySkeleton />}>
      <OAuthClientCreateInner />
    </Suspense>
  );
}
