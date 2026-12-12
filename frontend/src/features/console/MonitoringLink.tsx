"use client";

import { Button } from "@mantine/core";
import { useCan, useTranslate } from "@refinedev/core";

import { ChartBarIcon } from "@/components/icons";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { ModuleAction } from "@/features/console/module-identity/constants";
import type { MonitoringRoutes } from "@/features/console/monitoringRoutes";

type MonitoringLinkProps = {
  routes: MonitoringRoutes;
  recordId: string;
  size?: "sm" | "compact-sm";
};

export function MonitoringLink({ routes, recordId, size = "sm" }: MonitoringLinkProps) {
  const t = useTranslate();
  const { data } = useCan({ resource: routes.id, action: ModuleAction.show });
  if (!data?.can) return null;
  return (
    <Button
      component={ConsoleLink}
      href={routes.show(recordId)}
      variant="subtle"
      size={size}
      color="gray"
      leftSection={<ChartBarIcon size={14} />}
    >
      {t(routes.labelKey)}
    </Button>
  );
}
