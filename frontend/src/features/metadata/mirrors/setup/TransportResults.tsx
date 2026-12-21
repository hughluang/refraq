"use client";

import { Paper, Stack, Text, UnstyledButton } from "@mantine/core";
import { IconChevronDown, IconChevronUp } from "@tabler/icons-react";
import { useTranslate } from "@refinedev/core";
import { Fragment, useId, useState } from "react";
import { Instant } from "@/components/display/Instant";
import type { TransportCheck, TransportEvidence } from "../../sources/types";
import classes from "./MirrorSetup.module.css";

const checks = ["kafka_tls", "kafka", "connect_tls", "connect", "plugin", "connector", "topic", "cluster"] as const;
type Check = typeof checks[number];

function Evidence({ item, data }: { item: Check; data: TransportEvidence }) {
  const t = useTranslate();
  const label = (key: string) => t("mirrorEvidence." + key);
  const { kafka, connect } = data;
  const rows: [string, string | number][] = [];
  const request = (path: string, result: typeof connect.root) => {
    rows.push(["target", "GET " + data.connect_origin + path]);
    if (result.status != null) rows.push(["response", "HTTP " + result.status]);
    if (result.issue) rows.push(["issue", label(result.issue)]);
    if (result.issue === "skipped") {
      if (connect.root.status != null) rows.push(["root", "HTTP " + connect.root.status]);
      if (connect.root.issue) rows.push(["root", label(connect.root.issue)]);
    }
  };
  if (item === "kafka_tls" || item === "connect_tls") {
    const settings = item === "kafka_tls" ? kafka : connect;
    if (settings.verify_certificate != null) rows.push(["certificate", label(settings.verify_certificate ? "on" : "off")]);
    if (settings.verify_hostname != null) rows.push(["hostname", label(settings.verify_hostname ? "on" : "off")]);
  }
  switch (item) {
    case "kafka_tls":
    case "kafka":
    case "topic":
      rows.push(["target", data.bootstrap_servers]);
      if (kafka.brokers != null) rows.push(["brokers", kafka.brokers]);
      if (kafka.issue) rows.push(["issue", label(kafka.issue)]);
      if (item === "topic") rows.push(["matches", kafka.matches ?? label("noMetadata")]);
      break;
    case "connect_tls":
    case "connect":
      request("/", connect.root);
      if (item === "connect") {
        if (connect.valid_version != null) rows.push(["version", connect.version ?? label(connect.valid_version ? "valid" : "badField")]);
        if (connect.valid_cluster_field != null) rows.push(["clusterField", label(connect.valid_cluster_field ? "valid" : "badField")]);
      }
      break;
    case "plugin":
      request("/connector-plugins", connect.plugins);
      if (connect.matched_plugins != null) rows.push(["plugins", connect.matched_plugins]);
      if (connect.matched_plugins) rows.push(["versions", connect.versions.join(", ") || label("noVersion")]);
      break;
    case "connector":
      request("/connectors/" + data.connector_name + "/status", connect.status);
      if (connect.connector_state) rows.push(["state", connect.connector_state]);
      if (connect.tasks) {
        rows.push(["tasks", Object.values(connect.tasks).reduce((a, b) => a + b, 0)]);
        for (const [state, count] of Object.entries(connect.tasks)) rows.push(["taskState", state + " × " + count]);
      }
      break;
    case "cluster":
      rows.push(["kafkaId", label(kafka.cluster_id_present ? "present" : "absent")],
        ["connectId", label(connect.cluster_id_present ? "present" : "absent")]);
      if (kafka.issue) rows.push(["kafka", label(kafka.issue)]);
      if (connect.root.issue) rows.push(["root", label(connect.root.issue)]);
      if (connect.root.status != null) rows.push(["root", "HTTP " + connect.root.status]);
      break;
  }
  return <dl className={classes.evidence}>
    <dt>{label("criterion")}</dt>
    <dd>{t("mirrorEvidence.rule." + item, { prefix: data.topic_prefix + ".", plugin: data.expected_class ?? label("absent"),
      version: data.expected_version })}</dd>
    {rows.map(([key, value], index) => <Fragment key={index}><dt>{label(key)}</dt><dd>{value}</dd></Fragment>)}
  </dl>;
}

export function Results({ report, version }: { report: TransportCheck; version: string }) {
  const t = useTranslate();
  const [selected, select] = useState<Check>();
  const id = useId();
  const title = (k: Check) => t("mirrorSetup.check." + k, { connectorVersion: report.evidence?.expected_version ?? version });
  const result = (k: Check) => t("mirrorSetup.check." + (report[k] ?? "unknown"));
  return <Stack gap="xs" aria-live="polite">
    <Text size="xs" c="dimmed"><Instant value={report.checked_at} /></Text>
    <div className={classes.results}>
      {checks.map(k => {
        const value = report[k] ?? "unknown";
        const color = ["reachable", "verified", "installed", "running", "prefixSeen", "match"].includes(value)
          ? "teal" : ["unknown", "notCreated", "notApplicable"].includes(value) ? "gray" : "red";
        const open = selected === k;
        return <UnstyledButton key={k} aria-expanded={open} aria-controls={open ? id : undefined}
          onClick={() => select(open ? undefined : k)}>
          <span>
            <Text component="span" display="block" size="xs" c="dimmed">{title(k)}</Text>
            <Text component="span" display="block" fw={600} size="sm" c={color}>{result(k)}</Text>
          </span>
          {open ? <IconChevronUp aria-hidden size={16} /> : <IconChevronDown aria-hidden size={16} />}
        </UnstyledButton>;
      })}
    </div>
    {selected && <Paper id={id} role="region" aria-label={title(selected)} withBorder p="sm">
      <Text size="sm" fw={600} mb="xs">{title(selected)} · {result(selected)}</Text>
      {report.evidence ? <Evidence item={selected} data={report.evidence} />
        : <Text size="sm">{t("mirrorEvidence.legacy")}</Text>}
    </Paper>}
    {(report.connector === "notApplicable" || report.topic === "notApplicable"
      || report.connector === "notCreated") &&
      <Text size="xs" c="dimmed">{t("mirrorSetup.check.initial")}</Text>}
  </Stack>;
}
