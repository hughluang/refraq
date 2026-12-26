"use client";

import { Button, Stack, Text } from "@mantine/core";
import { useCan, useTranslate } from "@refinedev/core";
import { usePathname } from "next/navigation";
import { Suspense, type ReactNode } from "react";
import { ForbiddenState } from "@/components/feedback/ForbiddenState";
import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { useMirrorService } from "@/features/metadata/mirrors/ServiceStatus";
import { MirrorSetup } from "@/features/metadata/mirrors/setup/MirrorSetup";

export default function MirrorsLayout({ children }: { children: ReactNode }) {
  const { enabled, loading, failed, refresh } = useMirrorService();
  const path = usePathname();
  const admin = useCan({ resource: "settings", action: "edit" });
  const t = useTranslate();
  if (loading || admin.isLoading) return <PageBodySkeleton />;
  if (failed) return <Stack align="start">
    <Text role="alert">{t("mirrorConfig.loadFailed")}</Text>
    <Button onClick={refresh}>{t("common.retry")}</Button>
  </Stack>;
  if (enabled) return children;
  if (admin.data?.can && (path === "/console/mirrors" || path === "/console/mirrors/setup"))
    return <Suspense fallback={<PageBodySkeleton />}><MirrorSetup /></Suspense>;
  return <ForbiddenState />;
}
