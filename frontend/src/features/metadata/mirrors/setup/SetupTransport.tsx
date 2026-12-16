"use client";

import { Anchor, Button, Code, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { CopyIcon } from "@/components/icons";
import { engineLabel } from "@/features/metadata/sources/engineLabel";
import classes from "./MirrorSetup.module.css";
import { stepSiteInputs, transportPreview, type SetupSelection } from "./setupModel";

type TransportProps = {
  selection: SetupSelection;
  onCopy: (text: string) => void;
};

export function TransportPreparation({ selection, onCopy }: TransportProps) {
  const t = useTranslate();
  const { guide, engine, site, sourceName } = selection;
  const connector = {
    connectorVersion: guide.connector_version,
    engine: engine ? engineLabel(t, engine) : t("mirrorSetup.transport.sourceEngine"),
  };
  const steps = [
    { title: t("mirrorSetup.transport.kafkaTitle"), body: t("mirrorSetup.transport.kafka") },
    {
      title: t("mirrorSetup.transport.connectTitle"),
      body: t("mirrorSetup.transport.connect", connector),
    },
    { title: t("mirrorSetup.transport.accessTitle"), body: t("mirrorSetup.transport.access") },
  ];

  function copyChecklist() {
    const values = stepSiteInputs(guide, "transport").map(({ token }) =>
      `- ${t(`mirrorSetup.input.${token}`)} — ${site[token] || t("mirrorSetup.transport.requestValue")}`
    );
    onCopy([
      sourceName ? t("mirrorSetup.transport.request", { source: sourceName }) : t("mirrorSetup.transport.genericRequest"),
      ...steps.map(({ body }, index) => `${index + 1}. ${body}`),
      t("mirrorSetup.transport.topicRule", { partition: guide.transport.data_partition }),
      ...values,
      t("mirrorSetup.transport.privateFiles"),
    ].join("\n"));
  }

  return (
    <Stack gap="xs">
      <div className={classes.transportTools}>
        <Text className={classes.transportLead} size="xs" c="dimmed">
          {t("mirrorSetup.transport.prepare")}
        </Text>
        <Button size="xs" variant="default" leftSection={<CopyIcon />} onClick={copyChecklist}>
          {t("mirrorSetup.transport.copyChecklist")}
        </Button>
      </div>
      <details className={classes.disclosure}>
        <summary className={classes.disclosureSummary}>
          {steps.map(step => step.title).join(" · ")}
        </summary>
        <Stack gap="xs" pt="sm">
          {steps.map(({ title, body }) => (
            <Text key={title} size="sm">
              <Text span fw={600}>{title}</Text>
              {" "}
              <Text span c="dimmed">{body}</Text>
            </Text>
          ))}
        </Stack>
      </details>
      <details className={classes.disclosure}>
        <summary className={classes.disclosureSummary}>{t("mirrorSetup.transport.installTitle")}</summary>
        <Stack component="ol" gap="xs" mt="xs" mb="xs" pl="lg">
          <Text component="li" size="sm">{t("mirrorSetup.transport.installKafka")}</Text>
          <Text component="li" size="sm">{t("mirrorSetup.transport.installConnect", connector)}</Text>
          <Text component="li" size="sm">{t("mirrorSetup.transport.checkPlugin", connector)}</Text>
        </Stack>
        <div className={classes.transportLinks}>
          <Anchor size="sm" href="https://kafka.apache.org/quickstart/" target="_blank" rel="noopener noreferrer">
            {t("mirrorSetup.transport.kafkaDocs")}
          </Anchor>
          <Anchor size="sm" href="https://debezium.io/documentation/" target="_blank" rel="noopener noreferrer">
            {t("mirrorSetup.transport.connectorDocs")}
          </Anchor>
        </div>
      </details>
    </Stack>
  );
}

export function TransportReview({ selection, onCopy }: TransportProps) {
  const t = useTranslate();
  const { guide, engine, site, tables } = selection;
  const missing = stepSiteInputs(guide, "transport")
    .filter(({ token }) => !site[token])
    .map(({ token }) => t(`mirrorSetup.input.${token}`));
  const { statusUrl, dataTopic, historyTopic, connectTls } = transportPreview(selection);
  const topicRule = t("mirrorSetup.transport.topicRule", { partition: guide.transport.data_partition });
  const history = historyTopic && t("mirrorSetup.transport.history", { historyTopic });
  const tlsPreview = connectTls ? JSON.stringify({ connect_tls: connectTls }, null, 2) : "";
  const preview = [
    site.KAFKA_BOOTSTRAP_SERVERS && `${t("mirrorSetup.input.KAFKA_BOOTSTRAP_SERVERS")} — ${site.KAFKA_BOOTSTRAP_SERVERS}`,
    dataTopic && `${t("mirrorSetup.transport.topicTitle")} — ${dataTopic}`,
    dataTopic && topicRule,
    history,
    statusUrl && `GET ${statusUrl}`,
    tlsPreview,
  ].filter(Boolean).join("\n");

  function topicHint() {
    if (!engine) return t("mirrorSetup.transport.selectSource");
    if (!tables.length) return t("mirrorSetup.transport.noTable");
    return t("mirrorSetup.transport.needDatabase");
  }

  const showHint = !dataTopic && (!engine || missing.length === 0);
  return (
    <Stack gap="xs" className={classes.transportReview}>
      <Text size="sm" role="status">
        {missing.length ? t("mirrorSetup.transport.missing", { missing: missing.join(" · ") })
          : t(engine ? "mirrorSetup.transport.next" : "mirrorSetup.transport.formatOnly")}
      </Text>
      {showHint && <Text size="sm" c="dimmed">{topicHint()}</Text>}
      {(dataTopic || statusUrl) && (
        <div className={classes.transportFacts}>
          {dataTopic && (
            <Stack gap={2}>
              <Text size="xs" c="dimmed">{t("mirrorSetup.transport.topicTitle")}</Text>
              <Code className={classes.transportFact}>{dataTopic}</Code>
              {history && <Text size="xs" c="dimmed">{history}</Text>}
            </Stack>
          )}
          {statusUrl && (
            <Stack gap={2}>
              <Text size="xs" c="dimmed">{t("mirrorSetup.transport.statusTitle")}</Text>
              <Code className={classes.transportFact}>{`GET ${statusUrl}`}</Code>
            </Stack>
          )}
        </div>
      )}
      <details className={classes.disclosure}>
        <summary className={classes.disclosureSummary}>{t("mirrorSetup.transport.previewTitle")}</summary>
        <Stack gap="xs" pt="sm">
          <Text size="sm">{topicRule}</Text>
          {statusUrl
            ? <Text size="sm">{t("mirrorSetup.transport.verify")}</Text>
            : <Text size="sm" c="dimmed">{t("mirrorSetup.transport.needAddress")}</Text>}
          <Text size="sm">{t("mirrorSetup.transport.tls")}</Text>
          <Text size="sm">{t("mirrorSetup.transport.bounds", {
            timeoutMax: guide.bounds.timeout_seconds_max,
            responseMax: guide.bounds.max_response_bytes_max,
          })}</Text>
          <Text size="sm">{t("mirrorSetup.transport.delivery")}</Text>
          {preview && (
            <>
              <Code block>{preview}</Code>
              <Button size="xs" variant="default" w="fit-content" onClick={() => onCopy(preview)}>
                {t("mirrorSetup.transport.previewCopy")}
              </Button>
            </>
          )}
        </Stack>
      </details>
    </Stack>
  );
}
