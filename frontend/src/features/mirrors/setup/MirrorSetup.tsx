"use client";

import { Badge, Button, Code, Drawer, Group, Stack, Text } from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState } from "react";
import { sourceRecordAdapter } from "@/components/form/recordPickerAdapters";
import { RecordPicker } from "@/components/form/RecordPicker";
import { TextField } from "@/components/form/TextField";
import {
  CheckIcon,
  CopyIcon,
  EyeIcon,
  NavCollapseIcon,
  NavExpandIcon,
} from "@/components/icons";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleLocation, useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { getSource } from "@/features/sources/api/sources";
import { selectedEngine } from "@/features/sources/engineLabel";
import type { Engine, SourceAccess } from "@/features/sources/types";
import { copyText } from "@/lib/copy-text";
import { ApiError } from "@/lib/api";
import { getMirrorSetup, listMirrorInventory } from "../api";
import { OperationsNavigation, operationsHref } from "../OperationsNavigation";
import classes from "./MirrorSetup.module.css";
import { SetupSourcePrecheck } from "./SetupSourcePrecheck";
import { setupHref, type SetupStep } from "./setupLinks";
import {
  acceptSiteValue,
  acceptedSite,
  agentInstruction,
  directoryTreePreview,
  endpointText,
  gatewayObserverInputs,
  gatewayPreview,
  instructionVariables,
  resolveActiveStep,
  runtimeConfig,
  siteInputMeta,
  stepInputStats,
  stepSiteInputs,
  transportPreview,
  type SetupGuide,
  type SetupInputKind,
  type SetupSelection,
} from "./setupModel";

type LoadStatus = "loading" | "ready" | "forbidden" | "unloaded";
type LoadedSource = {
  engine: Engine | null;
  name: string;
  access: SourceAccess | null;
  canWrite: boolean;
  captureCredentialSet: boolean;
  captureCredentialUpdatedAt: string | null;
  tables: string[];
  truncated: boolean;
};

export function MirrorSetup() {
  const t = useTranslate();
  const translate = useRef(t);
  translate.current = t;
  const { open } = useNotification();
  const { data: canWriteSources } = useCan({ resource: ModuleId.sources, action: ModuleAction.edit });
  const { search } = useConsoleLocation();
  const { push, replace } = useConsoleNavigation();
  const sourceId = search.get("source_id") ?? "";
  const rawStep = search.get("step") ?? "";
  const [guide, setGuide] = useState<SetupGuide | null>(null);
  const [status, setStatus] = useState<LoadStatus>("loading");
  const [attempt, setAttempt] = useState(0);
  const [source, setSource] = useState<LoadedSource | null>(null);
  const [sourceStatus, setSourceStatus] = useState<LoadStatus>("ready");
  const [sourceAttempt, setSourceAttempt] = useState(0);
  const [values, setValues] = useState<Record<string, string>>({});
  const [localStep, setLocalStep] = useState<SetupStep | null>(null);
  const [promptOpen, setPromptOpen] = useState(false);

  useEffect(() => {
    setLocalStep(null);
  }, [rawStep]);

  useEffect(() => {
    const controller = new AbortController();
    setStatus("loading");
    void getMirrorSetup(controller.signal).then(value => {
      if (!controller.signal.aborted) {
        setGuide(value);
        setStatus("ready");
      }
    }).catch(error => {
      if (controller.signal.aborted) return;
      if (error instanceof ApiError && (error.status === 401 || error.status === 403)) setStatus("forbidden");
      else {
        setStatus("unloaded");
        presentProblemNotification(translate.current, error, { onRetry: () => setAttempt(value => value + 1) });
      }
    });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    if (!sourceId) {
      setSource(null);
      setSourceStatus("ready");
      return;
    }
    const controller = new AbortController();
    setSource(null);
    setSourceStatus("loading");
    void Promise.all([
      getSource(sourceId, { signal: controller.signal }),
      listMirrorInventory({ source_id: sourceId, limit: 100, offset: 0 }),
    ]).then(([record, page]) => {
      if (controller.signal.aborted) return;
      const tables = page.items.map(item => item.qualified_table);
      setSource({
        engine: selectedEngine(record.source.engine ?? "") ?? null,
        name: record.source.name,
        access: record.source.access ?? null,
        canWrite: Boolean(record.source.can_write),
        captureCredentialSet: Boolean(record.source.capture_credential_set),
        captureCredentialUpdatedAt: record.source.capture_credential_updated_at ?? null,
        tables,
        truncated: page.total > tables.length,
      });
      setSourceStatus("ready");
    }).catch(error => {
      if (controller.signal.aborted) return;
      setSource(null);
      if (error instanceof ApiError && (error.status === 401 || error.status === 403)) setSourceStatus("forbidden");
      else {
        setSourceStatus("unloaded");
        presentProblemNotification(translate.current, error, { onRetry: () => setSourceAttempt(value => value + 1) });
      }
    });
    return () => controller.abort();
  }, [sourceId, sourceAttempt]);

  const activeStep: SetupStep = guide ? (localStep ?? resolveActiveStep(rawStep, guide.steps)) : "source";

  useEffect(() => {
    if (!rawStep || status !== "ready") return;
    document.getElementById(`setup-${activeStep}`)?.scrollIntoView?.({ block: "nearest" });
  }, [rawStep, activeStep, status]);

  const site = guide ? acceptedSite(guide, values) : {};
  const selection: SetupSelection | null = guide ? {
    guide,
    engine: source?.engine ?? null,
    access: source?.access ?? null,
    tables: source?.tables ?? [],
    tablesTruncated: source?.truncated ?? false,
    sourceId,
    sourceName: source?.name ?? "",
    site,
  } : null;
  const built = selection ? instructionVariables(t, selection) : null;
  const instruction = selection ? agentInstruction(t, selection) : "";
  const configuration = selection ? JSON.stringify(runtimeConfig(selection), null, 2) : "";

  function selectSource(id: string | null) {
    push(setupHref(id, search.get("step")));
  }

  function selectStep(next: SetupStep) {
    setLocalStep(next);
    replace(setupHref(sourceId || null, next));
  }

  async function copy(text: string) {
    try {
      await copyText(text);
      open?.({ type: "success", message: t("common.copy.success") });
    } catch {
      open?.({ type: "error", message: t("common.copy.failed") });
    }
  }

  function renderInput(input: { token: string; kind: SetupInputKind }) {
    if (!guide) return null;
    const raw = values[input.token] ?? "";
    const invalid = raw.trim() !== "" && !acceptSiteValue(input.kind, raw, guide.patterns);
    const meta = siteInputMeta(input.token);
    return (
      <div key={input.token} className={classes.fieldWrap}>
        <Badge size="xs" variant="light" className={classes.fieldOriginBadge}>
          {t(meta.originTagKey)}
        </Badge>
        <TextField
          editable
          label={t(`mirrorSetup.input.${input.token}`)}
          placeholder={meta.placeholder || undefined}
          value={raw}
          error={invalid ? t(input.kind === "https_origin" ? "mirrorSetup.inputs.invalidOrigin" : "mirrorSetup.inputs.invalid") : undefined}
          onChange={event => setValues(current => ({ ...current, [input.token]: event.currentTarget.value }))}
        />
      </div>
    );
  }

  const activeIndex = guide ? Math.max(0, guide.steps.indexOf(activeStep)) : 0;
  const prevStep = guide && activeIndex > 0 ? (guide.steps[activeIndex - 1] as SetupStep) : null;
  const nextStep = guide && activeIndex < guide.steps.length - 1 ? (guide.steps[activeIndex + 1] as SetupStep) : null;
  const activeEngine = guide ? guide.engines.find(item => item.code === selection?.engine) : undefined;
  const observerInputs = guide ? gatewayObserverInputs(guide) : [];
  const observerOpen = observerInputs.some(item => (values[item.token] ?? "").trim() !== "");

  const sourceScopeText = selection && built
    ? JSON.stringify(
        {
          source_id: selection.sourceId || "<SOURCE_ID>",
          engine: selection.engine || "<ENGINE>",
          endpoint: endpointText(selection.access) || "<ENDPOINT>",
          tables: selection.tables.length > 0 ? selection.tables : ["<QUALIFIED_TABLE>"],
        },
        null,
        2,
      )
    : "";

  const endpointValue = source ? endpointText(source.access) || t("mirrorSetup.endpointUnknown") : t("mirrorSetup.noSource");
  const transportNodeValue = site.CONNECT_ORIGIN || site.KAFKA_BOOTSTRAP_SERVERS || "<CONNECT_ORIGIN>";
  const gatewayNodeValue = site.GATEWAY_ORIGIN || "<GATEWAY_ORIGIN>";
  const runtimeNodeValue = site.CONFIG_DIRECTORY || site.RUNTIME_INSTANCE_ID || "<CONFIG_DIRECTORY>";
  const targetNodeValue = guide ? `${guide.target.schemas.join(", ")} · v${guide.target.schema_version}` : "";

  return (
    <PageChrome
      title={t("mirrorSetup.title")}
      description={t("mirrorSetup.description")}
      status={status}
      forbiddenReason="mirror:read"
      onRetry={() => setAttempt(value => value + 1)}
      actions={
        <HeaderActions
          standard={
            <>
              <HeaderAction>
                <Button variant="default" leftSection={<EyeIcon />} onClick={() => setPromptOpen(true)}>
                  {t("mirrorSetup.prompt.preview")}
                </Button>
              </HeaderAction>
              <HeaderAction primary>
                <Button leftSection={<CopyIcon />} onClick={() => void copy(instruction)}>
                  {t("mirrorSetup.prompt.copy")}
                </Button>
              </HeaderAction>
            </>
          }
        />
      }
      tabs={<OperationsNavigation view="setup" scope={sourceId ? { source_id: sourceId } : {}} />}
    >
      {guide && selection && built && (
        <Stack gap="lg">
          <div className={classes.overviewCard}>
            <Stack gap="sm">
              <Group justify="space-between" align="flex-end" wrap="wrap" gap="md">
                <div style={{ flex: "1 1 260px", maxWidth: 420 }}>
                  <RecordPicker
                    editable
                    clearable
                    label={t("mirrorSetup.source")}
                    placeholder={t("mirrorSetup.noSource")}
                    adapter={sourceRecordAdapter()}
                    value={sourceId || null}
                    onChange={id => selectSource(id)}
                  />
                </div>
                <Group gap="xs" wrap="wrap">
                  <Badge variant="light" color={built.vars.remainingInputs === 0 ? "green" : "blue"}>
                    {t("mirrorSetup.handover.progress", built.vars)}
                  </Badge>
                  <Text size="xs" c="dimmed">
                    {t("mirrorSetup.inputs.help")}
                  </Text>
                </Group>
              </Group>

              {sourceId && sourceStatus === "loading" && <Text size="sm">{t("common.loading")}</Text>}
              {sourceStatus === "forbidden" && (
                <Text size="sm" role="status">
                  {t("mirrorSetup.sourceForbidden")}
                </Text>
              )}
              {sourceStatus === "unloaded" && (
                <Button
                  variant="subtle"
                  size="xs"
                  w="fit-content"
                  onClick={() => setSourceAttempt(value => value + 1)}
                >
                  {t("common.retry")}
                </Button>
              )}
              {source && (
                <Group gap="xs" wrap="wrap">
                  <Badge variant="outline">
                    {t("mirrorSetup.overview.engine")}: {source.engine ?? t("mirrorSetup.noSource")}
                  </Badge>
                  <Badge variant="outline">
                    {t("mirrorSetup.overview.endpoint")}: {endpointText(source.access) || t("mirrorSetup.endpointUnknown")}
                  </Badge>
                  <Badge variant="outline">
                    {t("mirrorSetup.overview.tables")}: {built.vars.tables}
                  </Badge>
                  {source.tables.length === 0 && sourceId && (
                    <ConsoleLink href={`/console/catalog?source=${encodeURIComponent(sourceId)}`}>
                      {t("mirrorSetup.openCatalog")}
                    </ConsoleLink>
                  )}
                </Group>
              )}
            </Stack>
          </div>

          <div className={classes.topologyCard}>
            <Stack gap="sm">
              <Group justify="space-between" wrap="wrap" gap="xs">
                <Text fw={600} size="sm">
                  {t("mirrorSetup.topology.title")}
                </Text>
                <Text size="xs" c="dimmed">
                  {t("mirrorSetup.topology.hint")}
                </Text>
              </Group>

              <div className={classes.controlPlane}>
                <div className={classes.controlPlaneSlot}>
                  <button
                    type="button"
                    className={classes.topologyNode}
                    data-active={activeStep === "gateway" ? "true" : undefined}
                    aria-current={activeStep === "gateway" ? "step" : undefined}
                    onClick={() => selectStep("gateway")}
                  >
                    <Group justify="space-between" gap="xs" wrap="nowrap">
                      <Text size="xs" c="dimmed" fw={500}>
                        {t("mirrorSetup.topology.node.gateway.step")}
                      </Text>
                      <Badge size="xs" variant="light">
                        {t("mirrorSetup.step.gateway.owner")}
                      </Badge>
                    </Group>
                    <Text size="sm" fw={600}>
                      {t("mirrorSetup.topology.node.gateway.title")}
                    </Text>
                    <span className={classes.nodeValue} data-filled={site.GATEWAY_ORIGIN ? "true" : undefined}>
                      {gatewayNodeValue}
                    </span>
                  </button>
                  <span className={classes.controlLink}>↕ {t("mirrorSetup.topology.mtls")}</span>
                </div>
              </div>

              <div className={classes.dataPlane}>
                <button
                  type="button"
                  className={classes.topologyNode}
                  data-active={activeStep === "source" ? "true" : undefined}
                  aria-current={activeStep === "source" ? "step" : undefined}
                  onClick={() => selectStep("source")}
                >
                  <Group justify="space-between" gap="xs" wrap="nowrap">
                    <Text size="xs" c="dimmed" fw={500}>
                      {t("mirrorSetup.topology.node.source.step")}
                    </Text>
                    <Badge size="xs" variant="light">
                      {t("mirrorSetup.step.source.owner")}
                    </Badge>
                  </Group>
                  <Text size="sm" fw={600}>
                    {t("mirrorSetup.topology.node.source.title")}
                  </Text>
                  <span className={classes.nodeValue} data-filled={source ? "true" : undefined}>
                    {endpointValue}
                  </span>
                </button>

                <span className={classes.pipeArrow} aria-hidden="true">
                  →
                </span>

                <button
                  type="button"
                  className={classes.topologyNode}
                  data-active={activeStep === "transport" ? "true" : undefined}
                  aria-current={activeStep === "transport" ? "step" : undefined}
                  onClick={() => selectStep("transport")}
                >
                  <Group justify="space-between" gap="xs" wrap="nowrap">
                    <Text size="xs" c="dimmed" fw={500}>
                      {t("mirrorSetup.topology.node.transport.step")}
                    </Text>
                    <Badge size="xs" variant="light">
                      {t("mirrorSetup.step.transport.owner")}
                    </Badge>
                  </Group>
                  <Text size="sm" fw={600}>
                    {t("mirrorSetup.topology.node.transport.title")}
                  </Text>
                  <span
                    className={classes.nodeValue}
                    data-filled={site.CONNECT_ORIGIN || site.KAFKA_BOOTSTRAP_SERVERS ? "true" : undefined}
                  >
                    {transportNodeValue}
                  </span>
                </button>

                <span className={classes.pipeArrow} aria-hidden="true">
                  →
                </span>

                <button
                  type="button"
                  className={classes.topologyNode}
                  data-active={activeStep === "config" || activeStep === "runtime" ? "true" : undefined}
                  aria-current={activeStep === "config" || activeStep === "runtime" ? "step" : undefined}
                  onClick={() => selectStep(activeStep === "runtime" ? "runtime" : "config")}
                >
                  <Group justify="space-between" gap="xs" wrap="nowrap">
                    <Text size="xs" c="dimmed" fw={500}>
                      {t("mirrorSetup.topology.node.runtime.step")}
                    </Text>
                    <Badge size="xs" variant="light">
                      {t("mirrorSetup.step.config.owner")}
                    </Badge>
                  </Group>
                  <Text size="sm" fw={600}>
                    {t("mirrorSetup.topology.node.runtime.title")}
                  </Text>
                  <span
                    className={classes.nodeValue}
                    data-filled={site.CONFIG_DIRECTORY || site.RUNTIME_INSTANCE_ID ? "true" : undefined}
                  >
                    {runtimeNodeValue}
                  </span>
                </button>

                <span className={classes.pipeArrow} aria-hidden="true">
                  →
                </span>

                <button
                  type="button"
                  className={classes.topologyNode}
                  data-active={activeStep === "target" ? "true" : undefined}
                  aria-current={activeStep === "target" ? "step" : undefined}
                  onClick={() => selectStep("target")}
                >
                  <Group justify="space-between" gap="xs" wrap="nowrap">
                    <Text size="xs" c="dimmed" fw={500}>
                      {t("mirrorSetup.topology.node.target.step")}
                    </Text>
                    <Badge size="xs" variant="light">
                      {t("mirrorSetup.step.target.owner")}
                    </Badge>
                  </Group>
                  <Text size="sm" fw={600}>
                    {t("mirrorSetup.topology.node.target.title")}
                  </Text>
                  <span className={classes.nodeValue}>{targetNodeValue}</span>
                </button>

                <span className={classes.pipeArrow} aria-hidden="true">
                  →
                </span>

                <button
                  type="button"
                  className={classes.topologyNode}
                  data-active={activeStep === "verify" ? "true" : undefined}
                  aria-current={activeStep === "verify" ? "step" : undefined}
                  onClick={() => selectStep("verify")}
                >
                  <Group justify="space-between" gap="xs" wrap="nowrap">
                    <Text size="xs" c="dimmed" fw={500}>
                      {t("mirrorSetup.topology.node.verify.step")}
                    </Text>
                    <Badge size="xs" variant="light">
                      {t("mirrorSetup.step.verify.owner")}
                    </Badge>
                  </Group>
                  <Text size="sm" fw={600}>
                    {t("mirrorSetup.topology.node.verify.title")}
                  </Text>
                  <span className={classes.nodeValue} data-filled={sourceId ? "true" : undefined}>
                    {sourceId || t("mirrorSetup.noSource")}
                  </span>
                </button>
              </div>
            </Stack>
          </div>

          <div className={classes.stepper} role="tablist" aria-label={t("mirrorSetup.title")}>
            {guide.steps.map((id, index) => {
              const stepId = id as SetupStep;
              const stats = stepInputStats(guide, site, stepId);
              const isActive = activeStep === stepId;
              return (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  className={classes.stepButton}
                  data-active={isActive ? "true" : undefined}
                  onClick={() => selectStep(stepId)}
                >
                  <Group justify="space-between" gap={4} wrap="nowrap">
                    <Text size="xs" c="dimmed" fw={600}>
                      {index + 1}
                    </Text>
                    {stats.total > 0 && (
                      <Badge
                        size="xs"
                        variant="light"
                        color={stats.filled === stats.total ? "green" : "gray"}
                      >
                        {`${stats.filled}/${stats.total}`}
                      </Badge>
                    )}
                  </Group>
                  <Text size="xs" fw={600} truncate>
                    {t(`mirrorSetup.step.${id}.short`)}
                  </Text>
                </button>
              );
            })}
          </div>

          <section id={`setup-${activeStep}`} className={classes.workbench}>
            <Stack gap="lg">
              <Stack gap={4}>
                <Group gap="sm" align="center" wrap="wrap">
                  <Text fw={700} size="lg">
                    {t(`mirrorSetup.step.${activeStep}.title`)}
                  </Text>
                  <Badge variant="light">{t(`mirrorSetup.step.${activeStep}.owner`)}</Badge>
                </Group>
                <Text size="sm" c="dimmed">
                  {t(`mirrorSetup.step.${activeStep}.goal`, built.vars)}
                </Text>
              </Stack>

              <div className={classes.workbenchGrid}>
                <Stack gap="md" miw={0}>
                  {activeStep === "source" && (
                    <>
                      {activeEngine ? (
                        <Stack gap="xs">
                          {[...activeEngine.prerequisites, activeEngine.snapshot_prerequisite].map(name => (
                            <div key={name} className={classes.checkRow}>
                              <CheckIcon size={16} />
                              <Text size="sm">{t(`mirrorSetup.prerequisite.${activeEngine.code}.${name}`)}</Text>
                            </div>
                          ))}
                        </Stack>
                      ) : (
                        <Text size="sm" c="dimmed">
                          {t("mirrorSetup.source.selectHint")}
                        </Text>
                      )}
                      {sourceId && source?.engine && (
                        <SetupSourcePrecheck
                          sourceId={sourceId}
                          sourceName={source.name}
                          engine={source.engine}
                          access={source.access}
                          credentialSet={source.captureCredentialSet}
                          credentialUpdatedAt={source.captureCredentialUpdatedAt}
                          writable={Boolean(canWriteSources?.can && source.canWrite)}
                          onSaved={() => setSourceAttempt(value => value + 1)}
                        />
                      )}
                    </>
                  )}

                  {activeStep === "transport" && (
                    <Stack gap="md">
                      {stepSiteInputs(guide, "transport").map(renderInput)}
                    </Stack>
                  )}

                  {activeStep === "target" && (
                    <Stack gap="xs">
                      <div className={classes.checkRow}>
                        <CheckIcon size={16} />
                        <Text size="sm">{t("mirrorSetup.target.item1", built.vars)}</Text>
                      </div>
                      <div className={classes.checkRow}>
                        <CheckIcon size={16} />
                        <Text size="sm">{t("mirrorSetup.target.item2", built.vars)}</Text>
                      </div>
                      <div className={classes.checkRow}>
                        <CheckIcon size={16} />
                        <Text size="sm">{t("mirrorSetup.target.item3", built.vars)}</Text>
                      </div>
                    </Stack>
                  )}

                  {activeStep === "gateway" && (
                    <Stack gap="md">
                      {stepSiteInputs(guide, "gateway").map(renderInput)}
                      {observerInputs.length > 0 && (
                        <details className={classes.disclosure} open={observerOpen}>
                          <summary className={classes.disclosureSummary}>
                            {t("mirrorSetup.gateway.observersTitle")}
                          </summary>
                          <Stack gap="md" pt="sm">
                            {observerInputs.map(renderInput)}
                          </Stack>
                        </details>
                      )}
                    </Stack>
                  )}

                  {activeStep === "config" && (
                    <Stack gap="md">
                      {stepSiteInputs(guide, "config").map(renderInput)}
                      <Stack gap="xs">
                        <Text fw={500} size="sm">
                          {t("mirrorSetup.config.treeTitle")}
                        </Text>
                        <Code block style={{ whiteSpace: "pre" }}>
                          {directoryTreePreview(site)}
                        </Code>
                      </Stack>
                      <details className={classes.disclosure}>
                        <summary className={classes.disclosureSummary}>
                          {t("mirrorSetup.config.ownedDetails")}
                        </summary>
                        <Stack gap="xs" pt="sm">
                          {guide.deployment_owned.map(key => (
                            <Text size="sm" key={key}>
                              {t(`mirrorSetup.owned.${key}`)}
                            </Text>
                          ))}
                        </Stack>
                      </details>
                    </Stack>
                  )}

                  {activeStep === "runtime" && (
                    <Stack gap="md">
                      <div className={classes.checkRow}>
                        <CheckIcon size={16} />
                        <Stack gap={2}>
                          <Text size="sm" fw={600}>
                            {t("mirrorSetup.runtime.stage1Title")}
                          </Text>
                          <Text size="sm" c="dimmed">
                            {t("mirrorSetup.runtime.stage1Body", built.vars)}
                          </Text>
                        </Stack>
                      </div>
                      <div className={classes.checkRow}>
                        <CheckIcon size={16} />
                        <Stack gap={2}>
                          <Text size="sm" fw={600}>
                            {t("mirrorSetup.runtime.stage2Title")}
                          </Text>
                          <Text size="sm" c="dimmed">
                            {t("mirrorSetup.runtime.stage2Body")}
                          </Text>
                        </Stack>
                      </div>
                      <details className={classes.disclosure}>
                        <summary className={classes.disclosureSummary}>
                          {t("mirrorSetup.runtime.faultDetails")}
                        </summary>
                        <Stack gap="xs" pt="sm">
                          {guide.runtime.fault_codes.map(code => (
                            <Text size="sm" key={code}>
                              <Text component="span" ff="monospace" size="sm">
                                {code}
                              </Text>{" "}
                              {t(`mirrorSetup.fault.${code}`)}
                            </Text>
                          ))}
                        </Stack>
                      </details>
                    </Stack>
                  )}

                  {activeStep === "verify" && (
                    <Stack gap="sm">
                      <div className={classes.checkRow}>
                        <CheckIcon size={16} />
                        <Stack gap={4}>
                          <Text size="sm">{t("mirrorSetup.verify.step1")}</Text>
                          {sourceId && (
                            <ConsoleLink href={`/console/sources/${encodeURIComponent(sourceId)}`}>
                              {t("mirrorSetup.openSource")}
                            </ConsoleLink>
                          )}
                        </Stack>
                      </div>
                      <div className={classes.checkRow}>
                        <CheckIcon size={16} />
                        <Stack gap={4}>
                          <Text size="sm">{t("mirrorSetup.verify.step2")}</Text>
                          {sourceId && (
                            <ConsoleLink href={`/console/catalog?source=${encodeURIComponent(sourceId)}`}>
                              {t("mirrorSetup.openCatalog")}
                            </ConsoleLink>
                          )}
                        </Stack>
                      </div>
                      <div className={classes.checkRow}>
                        <CheckIcon size={16} />
                        <Stack gap={4}>
                          <Text size="sm">{t("mirrorSetup.verify.step3")}</Text>
                          {sourceId && (
                            <ConsoleLink href={operationsHref("inventory", { source_id: sourceId })}>
                              {t("mirrorSetup.openInventory")}
                            </ConsoleLink>
                          )}
                        </Stack>
                      </div>
                    </Stack>
                  )}
                </Stack>

                <Stack gap="md" miw={0}>
                  {activeStep === "source" && (
                    <Copyable
                      label={t("mirrorSetup.source.scopeTitle")}
                      text={sourceScopeText}
                      copyLabel={t("mirrorSetup.config.copy")}
                      onCopy={() => void copy(sourceScopeText)}
                    />
                  )}

                  {activeStep === "transport" && (
                    <Copyable
                      label={t("mirrorSetup.transport.previewTitle")}
                      text={transportPreview(selection)}
                      copyLabel={t("mirrorSetup.transport.previewCopy")}
                      onCopy={() => void copy(transportPreview(selection))}
                    />
                  )}

                  {activeStep === "target" && (
                    <Stack gap="md">
                      <Copyable
                        label={t("mirrorSetup.target.bootstrapCommand")}
                        text={built.commands.bootstrap ?? ""}
                        copyLabel={t("mirrorSetup.command.copy")}
                        onCopy={() => void copy(built.commands.bootstrap ?? "")}
                      />
                      <Copyable
                        label={t("mirrorSetup.target.settingLabel", built.vars)}
                        text={built.setting}
                        copyLabel={t("mirrorSetup.target.settingCopy")}
                        onCopy={() => void copy(built.setting)}
                      />
                    </Stack>
                  )}

                  {activeStep === "gateway" && (
                    <Stack gap="md">
                      <Copyable
                        label={t("mirrorSetup.gateway.previewTitle")}
                        text={gatewayPreview(selection)}
                        copyLabel={t("mirrorSetup.gateway.previewCopy")}
                        onCopy={() => void copy(gatewayPreview(selection))}
                      />
                      <details className={classes.disclosure}>
                        <summary className={classes.disclosureSummary}>
                          {t("mirrorSetup.gateway.contractDetails")}
                        </summary>
                        <Stack gap="xs" pt="sm">
                          <Text size="sm">{t("mirrorSetup.gateway.requiredChecks", built.vars)}</Text>
                          <Text size="sm">{t("mirrorSetup.gateway.pathsLabel", built.vars)}</Text>
                        </Stack>
                      </details>
                    </Stack>
                  )}

                  {activeStep === "config" && (
                    <Stack gap="md">
                      <Copyable
                        label={t("mirrorSetup.config.dirCommand")}
                        text={built.commands.directories ?? ""}
                        copyLabel={t("mirrorSetup.command.copy")}
                        onCopy={() => void copy(built.commands.directories ?? "")}
                      />
                      <Copyable
                        label={t("mirrorSetup.config.title")}
                        help={t("mirrorSetup.config.help")}
                        text={configuration}
                        copyLabel={t("mirrorSetup.config.copy")}
                        onCopy={() => void copy(configuration)}
                      />
                    </Stack>
                  )}

                  {activeStep === "runtime" && (
                    <Stack gap="md">
                      <Copyable
                        label={t("mirrorSetup.runtime.checkCommand")}
                        text={built.commands.check ?? ""}
                        copyLabel={t("mirrorSetup.command.copy")}
                        onCopy={() => void copy(built.commands.check ?? "")}
                      />
                      <Copyable
                        label={t("mirrorSetup.runtime.startCommand")}
                        text={built.commands.start ?? ""}
                        copyLabel={t("mirrorSetup.command.copy")}
                        onCopy={() => void copy(built.commands.start ?? "")}
                      />
                    </Stack>
                  )}

                  {activeStep === "verify" && (
                    <Stack gap="md">
                      <Text fw={600} size="sm">
                        {t("mirrorSetup.handover.title")}
                      </Text>
                      <Stack gap="xs">
                        <Text size="xs" c="dimmed" fw={500}>
                          {t("mirrorSetup.handover.entered")}
                        </Text>
                        <Code block style={{ whiteSpace: "pre-wrap" }}>
                          {built.vars.siteValues}
                        </Code>
                      </Stack>
                      <Stack gap="xs">
                        <Text size="xs" c="dimmed" fw={500}>
                          {t("mirrorSetup.handover.missing", built.vars)}
                        </Text>
                        <Code block style={{ whiteSpace: "pre-wrap" }}>
                          {built.vars.missing}
                        </Code>
                      </Stack>
                      <Button variant="default" leftSection={<EyeIcon />} w="fit-content" onClick={() => setPromptOpen(true)}>
                        {t("mirrorSetup.prompt.preview")}
                      </Button>
                    </Stack>
                  )}
                </Stack>
              </div>

              <div className={classes.workbenchFooter}>
                <Button
                  variant="default"
                  size="sm"
                  leftSection={<NavCollapseIcon />}
                  disabled={!prevStep}
                  onClick={() => prevStep && selectStep(prevStep)}
                >
                  {t("mirrorSetup.nav.prev")}
                </Button>
                <Text size="sm" c="dimmed" fw={500}>
                  {`${activeIndex + 1} / ${guide.steps.length}`}
                </Text>
                <Button
                  variant="default"
                  size="sm"
                  rightSection={<NavExpandIcon />}
                  disabled={!nextStep}
                  onClick={() => nextStep && selectStep(nextStep)}
                >
                  {t("mirrorSetup.nav.next")}
                </Button>
              </div>
            </Stack>
          </section>
        </Stack>
      )}

      <Drawer
        opened={promptOpen}
        onClose={() => setPromptOpen(false)}
        position="right"
        size="xl"
        title={t("mirrorSetup.prompt.title")}
      >
        <Stack gap="md">
          <Text size="sm" c="dimmed">
            {t("mirrorSetup.prompt.help")}
          </Text>
          {built && (
            <Text size="sm">
              {t("mirrorSetup.prompt.missing", built.vars)}
            </Text>
          )}
          <Copyable
            label={t("mirrorSetup.prompt.title")}
            text={instruction}
            copyLabel={t("mirrorSetup.prompt.copy")}
            onCopy={() => void copy(instruction)}
          />
        </Stack>
      </Drawer>
    </PageChrome>
  );
}

function Copyable({ label, help, text, copyLabel, onCopy }: {
  label: string;
  help?: string;
  text: string;
  copyLabel: string;
  onCopy: () => void;
}) {
  return (
    <Stack gap="xs" miw={0}>
      <Group justify="space-between" wrap="wrap">
        <Text fw={500} size="sm">
          {label}
        </Text>
        <Button size="xs" variant="default" onClick={onCopy}>
          {copyLabel}
        </Button>
      </Group>
      {help && (
        <Text size="sm" c="dimmed">
          {help}
        </Text>
      )}
      <Code block style={{ maxWidth: "100%", overflowX: "auto", whiteSpace: "pre-wrap" }}>
        {text}
      </Code>
    </Stack>
  );
}
