"use client";

import { useCan, useTranslate } from "@refinedev/core";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import type { OperationsScope } from "./fleetTypes";
import classes from "./Operations.module.css";

export type OperationsView = "overview" | "setup";
const paths: Record<OperationsView, string> = {
  overview: "/console/mirrors",
  setup: "/console/mirrors/setup",
};

export function operationsScope(search: Pick<URLSearchParams, "get">): OperationsScope {
  const source_id = search.get("source_id") || undefined;
  return source_id ? { source_id } : {};
}

export function operationsHref(view: OperationsView, scope: OperationsScope = {}, extra?: URLSearchParams | Record<string, string>) {
  const query = new URLSearchParams(extra);
  query.delete("source_id");
  query.delete("runtime_id");
  if (scope.source_id) query.set("source_id", scope.source_id);
  return paths[view] + (query.size ? `?${query}` : "");
}

export function OperationsNavigation({ view, scope }: { view: OperationsView; scope: OperationsScope }) {
  const t = useTranslate();
  const metadata = useCan({ resource: "catalog", action: "list" }).data?.can;
  const source = useCan({ resource: "sources", action: "edit" }).data?.can;
  const read = useCan({ resource: "settings", action: "list" }).data?.can;
  const write = useCan({ resource: "settings", action: "edit" }).data?.can;
  return <nav aria-label={t("fleet.navigation")} className={classes.navigation}>
    {(["overview", "setup"] as const).filter(item => item === "setup" ? source || read || write : metadata).map(item => <ConsoleLink key={item}
      href={operationsHref(item, scope)} aria-current={item === view ? "page" : undefined}>{t(item === "overview" ? "sync.title" : "fleet.setup")}</ConsoleLink>)}
  </nav>;
}
