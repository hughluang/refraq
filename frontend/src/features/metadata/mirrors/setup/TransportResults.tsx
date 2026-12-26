import { Badge, Group, SimpleGrid, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import type { SiteCheck } from "./setupModel";

export function Results({ report }: { report: SiteCheck }) {
  const t = useTranslate();
  const checks = ["kafka", "connect", "cluster", "agent", "runtime", "storage"] as const;
  return <Stack gap="sm" aria-live="polite">
    <Text fw={600} c={report.ready ? "teal" : "orange"}>{t(report.ready ? "cdc.ready" : "cdc.failed")}</Text>
    <SimpleGrid cols={{ base: 1, sm: 2, md: 3 }} spacing="xs">
      {checks.map(key => <Group key={key} gap="xs">
        <Badge color={report[key] ? "teal" : "red"}>{t(report[key] ? "cdc.pass" : "cdc.fail")}</Badge>
        <Text size="sm">{t("cdc.check." + key)}</Text>
      </Group>)}
    </SimpleGrid>
    <Group gap="xs">
      <Text size="sm">{t("cdc.plugins")}</Text>
      {Object.entries(report.plugins).map(([name, installed]) => <Badge key={name} color={installed ? "teal" : "gray"}>
        {name} · {t(installed ? "cdc.available" : "cdc.unavailable")}
      </Badge>)}
    </Group>
    {checks.filter(key => !report[key]).map(key => <Text key={key} size="sm">{t("cdc.fix." + key)}</Text>)}
    {report.storage_error && <Text size="sm">{t("cdc.storageError", { reason: report.storage_error })}</Text>}
  </Stack>;
}
