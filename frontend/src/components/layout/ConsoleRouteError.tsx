"use client";

import { Button, Group, Stack, Text, Title } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { usePathname } from "next/navigation";

import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { matchPath, useModuleIdentityStore } from "@/features/console/module-identity";

type ConsoleRouteErrorProps = {
  reset: () => void;
};

export function ConsoleRouteError({ reset }: ConsoleRouteErrorProps) {
  const t = useTranslate();
  const pathname = usePathname();
  const modules = useModuleIdentityStore((state) => state.modules);
  const matched = matchPath(pathname, modules);
  const listHref = modules.find((module) => module.id === matched?.resource)?.routes.list ?? "/console";

  return (
    <Stack gap="md" maw={480} py="md">
      <Title order={2} data-page-heading="" tabIndex={-1}>
        {t("layout.error.title")}
      </Title>
      <Text c="dimmed">{t("layout.error.description")}</Text>
      <Group>
        <Button size="sm" onClick={reset}>
          {t("common.retry")}
        </Button>
        <Button component={ConsoleLink} href={listHref} variant="light" size="sm">
          {t("layout.error.moduleList")}
        </Button>
      </Group>
    </Stack>
  );
}
