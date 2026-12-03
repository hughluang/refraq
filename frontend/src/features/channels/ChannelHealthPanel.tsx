"use client";

import { Select, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  MeterList,
  SignalList,
  StatStrip,
  TrendChart,
} from "@/components/observation";

import { fetchChannelHealth } from "./api";
import {
  errorSignals,
  failedNodeSignals,
  healthStats,
  healthTrend,
  inboundBreakdown,
  triggerMix,
  watchStats,
} from "./health";
import type { ChannelHealthWindow } from "./types";

export function ChannelHealthPanel({ channelId }: { channelId: string }) {
  const t = useTranslate();
  const [healthWindow, setHealthWindow] = useState<ChannelHealthWindow>("24h");
  const query = useQuery({
    queryKey: ["channel-health", channelId, healthWindow],
    queryFn: ({ signal }) =>
      fetchChannelHealth({ channelId, window: healthWindow, signal }),
  });
  const data = query.data;
  const checkpoint = data?.channel?.checkpoint_advanced_at;

  return (
    <Stack gap="sm">
      <Select
        label={t("dashboard.edit.field.window")}
        value={healthWindow}
        onChange={(value) =>
          setHealthWindow(value === "7d" || value === "30d" ? value : "24h")
        }
        data={[
          { value: "24h", label: t("dashboard.edit.option.window24h") },
          { value: "7d", label: t("dashboard.edit.option.window7d") },
          { value: "30d", label: t("dashboard.edit.option.window30d") },
        ]}
      />
      {query.isError ? <Text size="sm">{t("channels.health.unavailable")}</Text> : null}
      {data ? (
        <>
          <StatStrip items={healthStats(data, t)} />
          <StatStrip items={watchStats(data, t)} />
          <TrendChart series={healthTrend(data, t)} dividedTop />
          <MeterList items={triggerMix(data, t)} dividedTop />
          <SignalList
            dividedTop
            items={failedNodeSignals(data, channelId)}
          />
          <SignalList dividedTop items={errorSignals(data, channelId)} />
          <MeterList items={inboundBreakdown(data, t)} dividedTop />
          <Text size="sm">
            {t("channels.health.checkpoint", {
              time: checkpoint ? checkpoint.replace("T", " ").slice(0, 16) : "—",
            })}
          </Text>
        </>
      ) : null}
    </Stack>
  );
}
