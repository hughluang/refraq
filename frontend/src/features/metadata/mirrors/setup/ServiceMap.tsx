import { useId } from "react";
import { useTranslate } from "@refinedev/core";
import { AlertIcon, ArrowRightIcon, BoltIcon, CheckIcon, CircleDashedIcon, ClockIcon, DatabaseIcon,
  LoaderIcon, PlugConnectedIcon, VersionsIcon, WarehouseIcon } from "@/components/icons";
import { Results, formatIssue } from "./TransportResults";
import { siteTodos, type Site, type SiteCheck } from "./setupModel";
import css from "./ServiceMap.module.css";

const icons = { connect: PlugConnectedIcon, kafka: VersionsIcon, runtime: BoltIcon, storage: WarehouseIcon };
export type NodeKey = keyof typeof icons;
export function selectedNode(value: string | null): NodeKey | undefined {
  if (value === "history") return "kafka";
  return value && Object.hasOwn(icons, value) ? value as NodeKey : undefined;
}
type State = "missing" | "pending" | "checking" | "pass" | "fail" | "unknown";
const marks = { missing: CircleDashedIcon, pending: ClockIcon, checking: LoaderIcon, pass: CheckIcon,
  fail: AlertIcon, unknown: CircleDashedIcon };

export function ServiceMap({ active, select, report, checking, kafka, connect, site }: {
  active: NodeKey; select: (node: NodeKey) => void; report?: SiteCheck; checking: boolean;
  kafka: boolean; connect: boolean; site: Site;
}) {
  const t = useTranslate();
  const detailsId = useId();
  const items = checking ? [] : siteTodos(site, report).map(item => formatIssue(t, item, site.connector_version));
  const issuesFor = (key: NodeKey) => items.filter(item => item.node === key);
  function state(key: NodeKey): State {
    if (checking) return "checking";
    const issues = issuesFor(key);
    if (issues.length) {
      const unverified = issues.every(item => item.key === "credential_store" || item.key === "credential_read"
        ? (report ?? site)[item.key] === "unknown"
        : report?.unverified?.includes(item.key === "plugin" ? "plugins" : item.key));
      return unverified ? "unknown" : "fail";
    }
    if (report || key === "runtime") return "pass";
    if (key === "storage") return "unknown";
    return (key === "connect" ? connect : kafka) ? "pending" : "missing";
  }
  function node(key: NodeKey) {
    const status = state(key);
    const issues = issuesFor(key);
    const name = t("cdc.check." + key);
    const titles = issues.map(item => item.title).filter(title => title !== name);
    const label = [name, t("cdc.map." + status), ...titles].join(" ");
    const Icon = icons[key], Mark = marks[status];
    return <button type="button" className={css.node} aria-controls={detailsId} aria-label={label}
      aria-pressed={active === key} onClick={() => select(key)}>
      <Icon size={22} aria-hidden />
      <strong>{name}</strong>
      <small data-state={status}>
        <Mark size={14} aria-hidden />{t("cdc.map." + status)}
        {issues.length > 0 && <b className={css.count}>{issues.length}</b>}
      </small>
      {titles.map(title => <span className={css.issue} key={title}>{title}</span>)}
    </button>;
  }
  const cluster = report?.kafka && report.connect;
  const unknown = report?.unverified?.includes("cluster");
  return <div className={css.map}>
    <div className={css.stream}>
      <span className={css.upstream}><DatabaseIcon size={21} aria-hidden />{t("cdc.map.upstream")}</span>
      <ArrowRightIcon aria-hidden />
      {node("connect")}
      <span className={css.edge} data-state={cluster && !unknown ? report.cluster ? "pass" : "fail" : undefined}>
        <ArrowRightIcon aria-hidden />
        {cluster && <small>{t(unknown ? "cdc.map.clusterUnknown" : report.cluster ? "cdc.check.cluster" : "cdc.map.cluster")}</small>}
      </span>
      {node("kafka")}
      <ArrowRightIcon aria-hidden />
      {node("runtime")}
      <ArrowRightIcon aria-hidden />
      {node("storage")}
    </div>
    <Results id={detailsId} active={active} status={t("cdc.map." + state(active))}
      items={items} report={checking ? undefined : report} version={site.connector_version} />
  </div>;
}
