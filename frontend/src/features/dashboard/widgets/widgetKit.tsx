"use client";

import { useQuery } from "@tanstack/react-query";
import type { HTMLAttributes } from "react";

import type { WidgetFrameState } from "@/components/observation";

import type { LayoutItem } from "../types";

export type WindowChrome = {
  title: string;
  editMode: boolean;
  dragging: boolean;
  dragHandleProps: HTMLAttributes<HTMLDivElement>;
  configurable: boolean;
  onConfigure?: () => void;
  onRemove?: () => void;
};

export type WindowProps = {
  item: LayoutItem;
  chrome: WindowChrome;
};

export function useWidgetQuery<T>(
  key: readonly unknown[],
  queryFn: (signal: AbortSignal) => Promise<T>,
  enabled = true,
) {
  return useQuery({
    queryKey: ["dashboard", ...key],
    enabled,
    queryFn: ({ signal }) => queryFn(signal),
  });
}

export function frameState(
  query: { isPending: boolean; isError: boolean; data: unknown },
  empty = false,
): WidgetFrameState {
  if (query.data == null && query.isPending) return "loading";
  if (query.data == null && query.isError) return "unloaded";
  if (empty) return "empty";
  return "ready";
}

export function textConfig(config: Record<string, unknown>, key: string): string {
  const value = config[key];
  return typeof value === "string" ? value.trim() : "";
}

export function shortInstant(value: string | null | undefined): string | null {
  if (!value) return null;
  return value.replace("T", " ").slice(0, 16);
}

export function capacityTone(ratio: number): "info" | "warning" | "danger" {
  if (ratio >= 0.95) return "danger";
  if (ratio >= 0.8) return "warning";
  return "info";
}
