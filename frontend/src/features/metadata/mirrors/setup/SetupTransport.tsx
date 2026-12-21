"use client";

import { Anchor, Button, Code, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { CopyIcon } from "@/components/icons";
import { engineLabel } from "@/features/metadata/sources/engineLabel";
import classes from "./MirrorSetup.module.css";
import { TransportActions, type TransportActionsProps } from "./TransportActions";
import { stepSiteInputs, transportCommands, transportPreview, type SetupSelection } from "./setupModel";

type TransportProps = {
  selection: SetupSelection;
  onCopy: (text: string) => void;
};

function TransportPreparation({ selection, onCopy }: TransportProps) {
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
      {steps.map(({ title, body }) => (
        <Text key={title} size="sm">
          <Text span fw={600}>{title}</Text>
          {" "}
          <Text span c="dimmed">{body}</Text>
        </Text>
      ))}
      <Button size="xs" variant="default" w="fit-content" leftSection={<CopyIcon />} onClick={copyChecklist}>
        {t("mirrorSetup.transport.copyChecklist")}
      </Button>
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

export function TransportReview({ selection, onCopy, transport, writable }: TransportProps & TransportActionsProps) {
  const t = useTranslate();
  const { guide, engine, site, tables } = selection;
  const missing = stepSiteInputs(guide, "transport")
    .filter(({ token }) => !site[token])
    .map(({ token }) => t(`mirrorSetup.input.${token}`));
  const facts = transportPreview(selection);
  const { statusUrl, dataTopic, historyTopic, connectTls } = facts;
  const commands = transportCommands(site, facts);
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

  const missingDatabase = engine === "mssql" && tables.length > 0 && site.TOPIC_PREFIX && !dataTopic;
  return (
    <Stack gap="xs" className={classes.transportReview}>
      {missing.length > 0 && (
        <Text size="sm" role="status">{t("mirrorSetup.transport.missing", { missing: missing.join(" · ") })}</Text>
      )}
      <TransportActions selection={selection} transport={transport} writable={writable} />
      {!engine && <Text size="sm" c="dimmed">{t("mirrorSetup.transport.selectSource")}</Text>}
      {missingDatabase && <Text size="sm">{t("mirrorSetup.transport.needDatabase")}</Text>}
      <details className={classes.disclosure}>
        <summary className={classes.disclosureSummary}>{t("mirrorSetup.transport.guideTitle")}</summary>
        <Stack gap="xs" pt="sm">
          <TransportPreparation selection={selection} onCopy={onCopy} />
          {preview && (
            <>
              <Code block>{preview}</Code>
              {connectTls && <Text size="xs" c="dimmed">{t("mirrorSetup.transport.bounds", {
                timeoutMax: guide.bounds.timeout_seconds_max,
                responseMax: guide.bounds.max_response_bytes_max,
              })}</Text>}
              <Button size="xs" variant="default" w="fit-content" leftSection={<CopyIcon />} onClick={() => onCopy(preview)}>
                {t("mirrorSetup.transport.previewCopy")}
              </Button>
            </>
          )}
          {commands && (
            <>
              <Text size="sm">{t("mirrorSetup.transport.checkTools")}</Text>
              <Text size="sm">{t("mirrorSetup.transport.before", {
                engine: engine ? engineLabel(t, engine) : t("mirrorSetup.transport.sourceEngine"),
                connectorVersion: guide.connector_version,
              })}</Text>
              <Code block>{commands.before}</Code>
              <Button size="xs" variant="default" w="fit-content" leftSection={<CopyIcon />} onClick={() => onCopy(commands.before)}>
                {t("mirrorSetup.transport.copyBefore")}
              </Button>
              {commands.after && (
                <>
                  <Text size="sm">{t("mirrorSetup.transport.after", { partition: guide.transport.data_partition })}</Text>
                  <Code block>{commands.after}</Code>
                  <Button size="xs" variant="default" w="fit-content" leftSection={<CopyIcon />} onClick={() => onCopy(commands.after)}>
                    {t("mirrorSetup.transport.copyAfter")}
                  </Button>
                </>
              )}
            </>
          )}
        </Stack>
      </details>
    </Stack>
  );
}
