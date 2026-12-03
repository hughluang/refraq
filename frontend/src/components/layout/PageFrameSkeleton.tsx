"use client";

import { Skeleton, Stack } from "@mantine/core";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";

/**
 * Route fallback shaped like PageChrome: a breadcrumb line, the h2 title, then the body.
 * sm text is 14px at 1.45 line height; the h2 title is 26px at 1.35.
 */
export function PageFrameSkeleton() {
  return (
    <Stack gap="md" aria-busy="true">
      <Skeleton height={20} width="18%" radius="sm" />
      <Skeleton height={35} width="36%" radius="sm" />
      <PageBodySkeleton />
    </Stack>
  );
}
