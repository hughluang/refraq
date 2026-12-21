"use client";

import { Badge } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import type { Health } from "./diagnosticTypes";
import "./diagnostics.css";

const colors = { healthy: "green", failed: "red", stale: "orange", unobserved: "gray" };

export function HealthLabel({ health }: { health: Health }) {
  const t = useTranslate();
  return (
    <Badge className="diagnostic-health" data-health={health} color={colors[health]} variant="light">
      {t(`diagnostics.health.${health}`)}
    </Badge>
  );
}
