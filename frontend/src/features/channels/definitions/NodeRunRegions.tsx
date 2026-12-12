"use client";

import { Button, Group, Stack, Text, UnstyledButton } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import { StatusBadge } from "@/components/display/StatusBadge";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { listRounds, nodeSample } from "@/features/channels/definitions/api";
import { BatchRoundRows } from "@/features/channels/definitions/BatchRoundRows";
import { batchReadRound, listItemProperties, readBatchOutput } from "@/features/channels/definitions/datasetView";
import { NodeRegion } from "@/features/channels/definitions/NodeRegion";
import { RunExecutionOutput, type OutputPick, type PathSegment } from "@/features/channels/definitions/RunExecutionOutput";
import { roundControlIds } from "@/features/channels/definitions/runSession";
import { ApiError } from "@/lib/api";
import { presentConsoleNotification } from "@/providers/notification-provider";
import type {
  ChannelRun,
  ChannelRunDetail,
  ContainerDeclaration,
  Graph,
  NodeExecution,
  NodeSample,
  NodeSampleScopeInput,
  NodeSampleUpstream,
  NodeTypeSpec,
  OutputView,
  RefinedPort,
} from "@/features/channels/definitions/types";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { problemMessage } from "@/lib/problem";

const GRAPH_DEBOUNCE_MS = 400;

export type RunNodeInfo = {
  id: string;
  name: string;
  ref: string;
  type: string;
  parent?: string;
  container: ContainerDeclaration | null;
};

type Translate = (key: string, options?: Record<string, unknown>) => string;

let reportedOutputFailure: unknown;
let sampleRetry: (() => void) | null = null;

function UnloadedStatus() {
  return (
    <UnstyledButton type="button" onClick={() => sampleRetry?.()}>
      <StatusBadge tone="danger" labelKey="status.unloaded" />
    </UnstyledButton>
  );
}

function showUnloaded(
  failure: unknown,
  sample: NodeSample | null,
  sentence: string | null,
  errorText: string | null,
): boolean {
  return failure != null && sample == null && errorText != null && sentence === errorText;
}

function reportOutputFailure(t: Translate, failure: unknown) {
  if (failure == null) {
    reportedOutputFailure = null;
    return;
  }
  if (Object.is(reportedOutputFailure, failure)) return;
  reportedOutputFailure = failure;
  const onRetry = () => sampleRetry?.();
  if (failure instanceof ApiError) {
    presentProblemNotification(t, failure, { onRetry });
    return;
  }
  presentConsoleNotification({
    type: "error",
    title: t("channels.run.outputFailed"),
    message: (
      <Button type="button" size="compact-xs" variant="subtle" onClick={onRetry}>
        {t("common.retry")}
      </Button>
    ),
  });
}

export function useNodeSample({
  channelId,
  jobId,
  nodeId,
  graph,
  scope,
  recordedKey = "",
  containerRound,
  enabled,
}: {
  channelId: string;
  jobId: string | null;
  nodeId: string | null;
  graph: Graph;
  scope: readonly NodeSampleScopeInput[] | undefined;
  /** `recordedKey` of the live run. A change refetches without waiting for a graph edit. */
  recordedKey?: string;
  /** Selected round of a Container that declares Round Templates. Projects that round into `node.input`. */
  containerRound?: number;
  enabled: boolean;
}): { sample: NodeSample | null; loading: boolean; failure: unknown } {
  const [sample, setSample] = useState<NodeSample | null>(null);
  const [loading, setLoading] = useState(false);
  const [failure, setFailure] = useState<unknown>(null);
  const graphRef = useRef(graph);
  graphRef.current = graph;
  const scopeRef = useRef(scope);
  scopeRef.current = scope;
  const graphKey = JSON.stringify(graph);
  const scopeKey = JSON.stringify(scope ?? null);
  const request = useRef(0);
  const previous = useRef<{ graphKey: string; other: string } | null>(null);
  const seenIdentity = useRef<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    sampleRetry = () => setAttempt((value) => value + 1);
    return () => {
      sampleRetry = null;
    };
  }, []);

  useEffect(() => {
    if (!enabled || !channelId || !jobId || !nodeId) {
      request.current += 1;
      setSample(null);
      setLoading(false);
      setFailure(null);
      seenIdentity.current = null;
      previous.current = null;
      return;
    }
    const identity = `${channelId}:${jobId}:${nodeId}`;
    const other = `${identity}:${scopeKey}:${recordedKey}:${containerRound ?? ""}`;
    const prior = previous.current;
    const graphChanged = prior != null && prior.graphKey !== graphKey;
    const otherChanged = prior == null || prior.other !== other;
    const delay = graphChanged && !otherChanged ? GRAPH_DEBOUNCE_MS : 0;
    previous.current = { graphKey, other };
    if (seenIdentity.current !== identity) {
      seenIdentity.current = identity;
      setSample(null);
      setFailure(null);
    }
    const id = ++request.current;
    setLoading(true);
    const timer = window.setTimeout(() => {
      const nextScope = scopeRef.current;
      void nodeSample(channelId, jobId, {
        graph: graphRef.current,
        node_id: nodeId,
        ...(nextScope && nextScope.length > 0 ? { scope: [...nextScope] } : {}),
        ...(typeof containerRound === "number" ? { container_round: containerRound } : {}),
      })
        .then((body) => {
          if (request.current !== id) return;
          setSample(body);
          setFailure(null);
        })
        .catch((reason: unknown) => {
          if (request.current !== id) return;
          setFailure(reason);
        })
        .finally(() => {
          if (request.current === id) setLoading(false);
        });
    }, delay);
    return () => {
      window.clearTimeout(timer);
      if (request.current === id) request.current += 1;
    };
  }, [enabled, channelId, jobId, nodeId, graphKey, scopeKey, recordedKey, containerRound, attempt]);

  return { sample, loading, failure };
}

/** The sample bar names the stop node. It does not say whether execution halted. */
function stopNodeKey(stopAt: string | null | undefined, nodeId: string): string {
  if (stopAt == null) return "channels.run.noStopNode";
  return stopAt === nodeId ? "channels.run.stoppedAtThis" : "channels.run.notStoppedHere";
}

export function SampleBar({
  run,
  nodeId,
  nodes,
  sample,
  loading,
  channelId,
  jobId,
  roundOf,
  totalOf,
  onRound,
}: {
  run: Pick<ChannelRun, "target" | "started_at" | "stop_at_node_id">;
  nodeId: string;
  nodes: readonly RunNodeInfo[];
  sample: NodeSample | null;
  loading: boolean;
  channelId: string;
  jobId: string;
  roundOf: (containerId: string) => number;
  totalOf: (containerId: string) => number;
  onRound: (containerId: string, round: number) => void;
}) {
  const t = useTranslate();
  const showInstant = useShowInstant();
  const controls = roundControlIds(nodes, nodeId);
  return (
    <div className="channel-sample-bar" aria-busy={loading || undefined}>
      <Text size="xs">
        {t(run.target === "published" ? "channels.run.target.published" : "channels.run.target.draft")}
      </Text>
      <Text size="xs" c="dimmed">
        {t("channels.run.startedAt", { time: showInstant(run.started_at) })}
      </Text>
      <Text size="xs">{t(stopNodeKey(run.stop_at_node_id, nodeId))}</Text>
      {sample?.config_changed ? (
        <Text size="xs">{t("channels.run.configChanged")}</Text>
      ) : null}
      {loading ? (
        <Text size="xs" c="dimmed">
          {t("channels.run.sampleLoading")}
        </Text>
      ) : null}
      {controls.map((containerId) => (
        <RoundControl
          key={containerId}
          containerId={containerId}
          name={nodes.find((node) => node.id === containerId)?.name || containerId}
          round={roundOf(containerId)}
          total={totalOf(containerId)}
          seq={controlSeq(containerId, nodeId, sample)}
          channelId={channelId}
          jobId={jobId}
          onRound={onRound}
        />
      ))}
    </div>
  );
}

function RoundControl({
  containerId,
  name,
  round,
  total,
  seq,
  channelId,
  jobId,
  onRound,
}: {
  containerId: string;
  name: string;
  round: number;
  total: number;
  seq: number | null;
  channelId: string;
  jobId: string;
  onRound: (containerId: string, round: number) => void;
}) {
  const t = useTranslate();
  const [note, setNote] = useState<string | null>(null);
  const go = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const entered = Number(data.get("round"));
    if (!Number.isInteger(entered) || entered < 1) return;
    let next = entered - 1;
    if (total > 0) next = Math.min(next, total - 1);
    onRound(containerId, next);
  };
  return (
    <Group gap={4} wrap="nowrap" className="channel-round-control" aria-label={name}>
      <Text size="xs">{name}</Text>
      <Text size="xs">
        {total > 0 ? t("channels.run.round", { n: round + 1, total }) : t("channels.run.roundEmpty")}
      </Text>
      <Button
        size="compact-xs"
        variant="default"
        aria-label={t("channels.run.roundPrevious")}
        disabled={round <= 0}
        onClick={() => onRound(containerId, round - 1)}
      >
        {t("channels.run.roundPrevious")}
      </Button>
      <Button
        size="compact-xs"
        variant="default"
        aria-label={t("channels.run.roundNext")}
        disabled={total <= 0 || round >= total - 1}
        onClick={() => onRound(containerId, round + 1)}
      >
        {t("channels.run.roundNext")}
      </Button>
      <form onSubmit={go}>
        <input
          name="round"
          type="number"
          min={1}
          aria-label={t("channels.run.roundGo")}
          className="channel-round-go"
        />
      </form>
      <Button
        size="compact-xs"
        variant="default"
        disabled={seq == null || !channelId || !jobId}
        onClick={() => {
          if (seq == null || !channelId || !jobId) return;
          setNote(null);
          void firstFailedRound(channelId, jobId, seq)
            .then((found) => {
              if (found == null) setNote(t("channels.run.roundNoneFailed"));
              else onRound(containerId, found);
            })
            .catch(() => {
              setNote(t("channels.run.roundLookupFailed"));
            });
        }}
      >
        {t("channels.run.roundFirstFailed")}
      </Button>
      {note ? (
        <Text size="xs" c="dimmed">
          {note}
        </Text>
      ) : null}
    </Group>
  );
}

function controlSeq(containerId: string, nodeId: string, sample: NodeSample | null): number | null {
  if (!sample) return null;
  if (containerId === nodeId) return sample.node.seq;
  return sample.scope.find((level) => level.container_node_id === containerId)?.container_seq ?? null;
}

async function firstFailedRound(channelId: string, jobId: string, seq: number): Promise<number | null> {
  const limit = 200;
  let offset = 0;
  for (;;) {
    const page = await listRounds(channelId, jobId, seq, { limit, offset });
    const found = page.items.find((item) => (item.status_counts.failed ?? 0) > 0);
    if (found) return found.round;
    offset += page.items.length;
    if (page.items.length === 0 || offset >= page.total) return null;
  }
}

export function UpstreamRegion({
  channelId,
  jobId,
  hasUpstream,
  detail,
  sample,
  loading,
  failure,
  catalog,
  ports,
  roundOf,
  onOpenNode,
  onPick,
  onInsert,
  insertReady = false,
}: {
  channelId: string;
  jobId: string | null;
  hasUpstream: boolean;
  detail: ChannelRunDetail | null;
  sample: NodeSample | null;
  loading: boolean;
  failure: unknown;
  catalog: readonly NodeTypeSpec[];
  ports: readonly RefinedPort[];
  roundOf: (containerId: string) => number;
  onOpenNode?: (nodeId: string) => void;
  onPick?: OutputPick;
  /** Inserts a path into the template field that last had focus. */
  onInsert?: (ref: string, path: PathSegment[]) => void;
  /** False until a template field has been focused. */
  insertReady?: boolean;
}) {
  const t = useTranslate();
  const errorText = failure == null ? null : problemMessage(t, failure, t("channels.run.outputFailed"));
  const sentence = upstreamSentence(t, hasUpstream, detail, channelId, jobId, sample, loading, errorText);
  useEffect(() => {
    reportOutputFailure(t, failure);
  }, [failure, t]);
  const unloaded = showUnloaded(failure, sample, sentence, errorText);
  return (
    <NodeRegion title={t("channels.run.upstream")} tone="run">
      {onInsert && !insertReady ? (
        <Text size="xs" c="dimmed">
          {t("channels.template.focusRequired")}
        </Text>
      ) : null}
      {unloaded ? (
        <UnloadedStatus />
      ) : sentence || !sample ? (
        <Text size="sm" c="dimmed">
          {sentence}
        </Text>
      ) : (
        <UpstreamList
          channelId={channelId}
          jobId={jobId ?? ""}
          sample={sample}
          catalog={catalog}
          ports={ports}
          roundOf={roundOf}
          onOpenNode={onOpenNode}
          onPick={onPick}
          onInsert={onInsert}
          insertReady={insertReady}
        />
      )}
    </NodeRegion>
  );
}

function InsertPicks({ ready, children }: { ready: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const root = ref.current;
    if (!root) return;
    const apply = () => {
      for (const button of root.querySelectorAll<HTMLButtonElement>("button.channel-view-pick")) {
        // The batch row expander only toggles rows. It does not insert a path.
        const disabled = button.hasAttribute("aria-expanded") ? false : !ready;
        if (button.disabled !== disabled) button.disabled = disabled;
      }
    };
    apply();
    // Round rows, the next page, and an expanded batch arrive after this commit.
    const observer = new MutationObserver(apply);
    observer.observe(root, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ["class", "aria-expanded", "disabled"],
    });
    return () => observer.disconnect();
  }, [ready]);
  return (
    <div
      ref={ref}
      className="channel-upstream-picks"
      onMouseDown={(event) => {
        if (ready) event.preventDefault();
      }}
    >
      {children}
    </div>
  );
}

function upstreamSentence(
  t: Translate,
  hasUpstream: boolean,
  detail: ChannelRunDetail | null,
  channelId: string,
  jobId: string | null,
  sample: NodeSample | null,
  loading: boolean,
  error: string | null,
): string | null {
  if (!hasUpstream) return t("channels.run.noUpstream");
  if (detail == null) return t("channels.run.idle");
  if (!channelId || !jobId) return t("channels.run.empty");
  if (error && !sample) return error;
  if (loading && !sample) return t("channels.run.sampleLoading");
  if (!sample) return t("channels.run.empty");
  if (sample.upstream.length === 0) return t("channels.run.empty");
  return null;
}

function UpstreamList({
  channelId,
  jobId,
  sample,
  catalog,
  ports,
  roundOf,
  onOpenNode,
  onPick,
  onInsert,
  insertReady,
}: {
  channelId: string;
  jobId: string;
  sample: NodeSample;
  catalog: readonly NodeTypeSpec[];
  ports: readonly RefinedPort[];
  roundOf: (containerId: string) => number;
  onOpenNode?: (nodeId: string) => void;
  onPick?: OutputPick;
  onInsert?: (ref: string, path: PathSegment[]) => void;
  insertReady: boolean;
}) {
  const t = useTranslate();
  const referenced = sample.upstream.filter((item) => item.referenced);
  const others = sample.upstream.filter((item) => !item.referenced);
  return (
    <Stack gap="sm">
      {referenced.map((entry) => (
        <UpstreamEntry
          key={entry.node_id}
          channelId={channelId}
          jobId={jobId}
          entry={entry}
          catalog={catalog}
          ports={ports}
          round={roundOf(entry.node_id)}
          onOpenNode={onOpenNode}
          onPick={onPick}
          onInsert={onInsert}
          insertReady={insertReady}
        />
      ))}
      {others.length > 0 ? (
        <details className="channel-upstream-other">
          <summary>{t("channels.run.otherUpstream")}</summary>
          <Stack gap="sm">
            {others.map((entry) => (
              <UpstreamEntry
                key={entry.node_id}
                channelId={channelId}
                jobId={jobId}
                entry={entry}
                catalog={catalog}
                ports={ports}
                round={roundOf(entry.node_id)}
                onOpenNode={onOpenNode}
                onPick={onPick}
                onInsert={onInsert}
                insertReady={insertReady}
              />
            ))}
          </Stack>
        </details>
      ) : null}
    </Stack>
  );
}

function UpstreamEntry({
  channelId,
  jobId,
  entry,
  catalog,
  ports,
  round,
  onOpenNode,
  onPick,
  onInsert,
  insertReady = false,
}: {
  channelId: string;
  jobId: string;
  entry: NodeSampleUpstream;
  catalog: readonly NodeTypeSpec[];
  ports: readonly RefinedPort[];
  round: number;
  onOpenNode?: (nodeId: string) => void;
  onPick?: OutputPick;
  onInsert?: (ref: string, path: PathSegment[]) => void;
  insertReady?: boolean;
}) {
  const t = useTranslate();
  const view = viewFor(catalog, entry.type_id);
  const level = entry.source === "round_step";
  const ref = entry.ref;
  const pick =
    onInsert && ref && insertReady ? (path: PathSegment[]) => onInsert(ref, path) : onPick;
  const output =
    entry.state !== "not_recorded" && entry.value != null ? (
      <RunExecutionOutput
        channelId={channelId}
        jobId={jobId}
        nodeType={entry.type_id}
        value={entry.value}
        view={view}
        truncated={entry.truncated}
        totals={entry.totals}
        seq={entry.seq}
        previewOnly={entry.preview_only}
        onPick={pick}
        rowProperties={rowProperties(ports, entry.node_id, view)}
        stepItem={level ? (view?.item ?? null) : null}
        iterations={isForIterations(entry)}
        last={isUntilLast(entry)}
        metricsOnly={isBatchDone(entry)}
      />
    ) : null;
  return (
    <Stack gap={4} className="channel-upstream-entry">
      <Group gap={6} wrap="nowrap">
        <Text size="xs" fw={600}>
          {entry.name || entry.ref || entry.node_id}
        </Text>
        {level ? (
          <button type="button" className="channel-view-pick" onClick={() => onOpenNode?.(entry.node_id)}>
            {t("channels.run.roundBadge", { n: round + 1 })}
          </button>
        ) : null}
      </Group>
      {entry.ref ? (
        <Text size="xs" c="dimmed">
          {`self.${entry.ref}.output`}
        </Text>
      ) : null}
      {entry.state === "not_recorded" ? (
        <Text size="xs" c="dimmed">
          {t("channels.run.notRecorded")}
        </Text>
      ) : null}
      {entry.state === "failed" ? (
        <Text size="xs" c="red">
          {t("channels.run.upstreamFailed")}
        </Text>
      ) : null}
      {entry.state === "cancelled" ? (
        <Text size="xs">{t("channels.editor.status.cancelled")}</Text>
      ) : null}
      {entry.error ? (
        <Text size="xs" c="red">
          {entry.error.message || entry.error.code}
        </Text>
      ) : null}
      {onInsert && output ? (
        <InsertPicks ready={Boolean(ref) && insertReady}>{output}</InsertPicks>
      ) : (
        output
      )}
    </Stack>
  );
}

export function ResultRegion({
  channelId,
  jobId,
  nodeId,
  nodeType,
  nodes,
  detail,
  sample,
  loading,
  failure,
  catalog,
  ports,
  graph,
  selectedRound,
  onRound,
  onRoundsTotal,
  onPick,
  recordedKey = "",
}: {
  channelId: string;
  jobId: string | null;
  nodeId: string;
  nodeType: string;
  nodes: readonly RunNodeInfo[];
  detail: ChannelRunDetail | null;
  sample: NodeSample | null;
  loading: boolean;
  failure: unknown;
  catalog: readonly NodeTypeSpec[];
  ports: readonly RefinedPort[];
  graph: Graph | null;
  selectedRound: number | null;
  onRound: (containerId: string, round: number) => void;
  onRoundsTotal: (containerId: string, total: number) => void;
  onPick?: OutputPick;
  recordedKey?: string;
}) {
  const t = useTranslate();
  const errorText = failure == null ? null : problemMessage(t, failure, t("channels.run.outputFailed"));
  const sentence = resultSentence(t, detail, channelId, jobId, sample, loading, errorText);
  useEffect(() => {
    reportOutputFailure(t, failure);
  }, [failure, t]);
  const unloaded = showUnloaded(failure, sample, sentence, errorText);
  const bodyStopId =
    sample?.node.error?.code === "CHANNEL_LOOP_BODY_STOPPED" ? detail?.run.failed_node_id : null;
  const bodyStopName = bodyStopId
    ? nodes.find((node) => node.id === bodyStopId)?.name.trim() || bodyStopId
    : null;
  const view = viewFor(catalog, nodeType);
  const output = sample?.node.output;
  const batch = readBatchOutput(output);
  const batchExecution = sample && graph ? batchChildExecution(nodeId, nodes, sample, graph) : null;
  return (
    <NodeRegion title={t("channels.run.result")} tone="run">
      {unloaded ? (
        <UnloadedStatus />
      ) : sentence ? (
        <Text size="sm" c="dimmed">
          {sentence}
        </Text>
      ) : sample ? (
        <Stack gap={4}>
          {sample.node.state === "failed" ||
          sample.node.state === "skipped" ||
          sample.node.state === "cancelled" ? (
            <Text size="xs">
              {t(
                sample.node.state === "failed"
                  ? "channels.run.upstreamFailed"
                  : sample.node.state === "skipped"
                    ? "channels.run.skipped"
                    : "channels.editor.status.cancelled",
              )}
            </Text>
          ) : null}
          {bodyStopName ? (
            <Text size="xs">{t("channels.run.bodyStoppedBy", { name: bodyStopName })}</Text>
          ) : null}
          <RunExecutionOutput
          channelId={channelId}
          jobId={jobId ?? ""}
          nodeType={nodes.find((node) => node.id === nodeId)?.type ?? null}
          value={output}
          view={view}
          error={
            sample.node.state === "failed" || sample.node.state === "skipped" ? sample.node.error : null
          }
          truncated={sample.node.output_truncated}
          totals={sample.node.totals}
          seq={sample.node.seq}
          previewOnly={sample.node.preview_only}
          onPick={onPick}
          rowProperties={
            view?.kind === "container"
              ? currentProperties(ports, nodeId)
              : rowProperties(ports, nodeId, view)
          }
          graph={graph}
          selectedRound={selectedRound}
          onSelectRound={(round) => onRound(nodeId, round)}
          onRoundsTotal={(total) => onRoundsTotal(nodeId, total)}
          batchChildId={nodes.find((node) => node.parent === nodeId)?.id ?? null}
          batchSize={batch?.batchSize ?? null}
          recordedKey={recordedKey}
        />
        {batchExecution && jobId && graph ? (
          <BatchRoundRows
            channelId={channelId}
            jobId={jobId}
            graph={graph}
            execution={batchExecution}
          />
        ) : null}
        </Stack>
      ) : null}
    </NodeRegion>
  );
}

function resultSentence(
  t: Translate,
  detail: ChannelRunDetail | null,
  channelId: string,
  jobId: string | null,
  sample: NodeSample | null,
  loading: boolean,
  error: string | null,
): string | null {
  if (detail == null) return t("channels.run.idle");
  if (!channelId || !jobId) return t("channels.run.absent");
  if (error && !sample) return error;
  if (loading && !sample) return t("channels.run.sampleLoading");
  if (!sample || sample.node.state === "not_recorded") return t("channels.run.absent");
  if (sample.node.state === "running") return t("channels.run.running");
  return null;
}

function viewFor(catalog: readonly NodeTypeSpec[], typeId: string): OutputView | null {
  return catalog.find((item) => item.type === typeId)?.output_view ?? null;
}

function rowProperties(
  ports: readonly RefinedPort[],
  nodeId: string,
  view: OutputView | null,
): string[] {
  if (!view || (view.kind !== "rows" && view.kind !== "container")) return [];
  const key = view.kind === "rows" ? (view.rows ?? "rows") : (view.item ?? "");
  if (!key) return [];
  const schema = ports.find(
    (port) => port.node_id === nodeId && port.direction === "output" && port.port === "main",
  )?.schema;
  return listItemProperties(schema, key);
}

function currentProperties(ports: readonly RefinedPort[], nodeId: string): string[] {
  const schema = ports.find(
    (port) => port.node_id === nodeId && port.direction === "output" && port.port === "each",
  )?.schema;
  const current = schema?.properties?.current;
  if (!current || Array.isArray(current)) return [];
  return Object.keys(current.properties ?? {});
}

function isBatchDone(entry: NodeSampleUpstream): boolean {
  return entry.source === "execution" && entry.type_id === "volume.batch_read";
}

function isForIterations(entry: NodeSampleUpstream): boolean {
  return (
    entry.source === "execution" &&
    entry.type_id === "volume.for" &&
    isPlainRecord(entry.value) &&
    Array.isArray(entry.value.iterations)
  );
}

function isUntilLast(entry: NodeSampleUpstream): boolean {
  return (
    entry.source === "execution" &&
    entry.type_id === "volume.until" &&
    isPlainRecord(entry.value) &&
    isPlainRecord(entry.value.last)
  );
}

function batchChildExecution(
  nodeId: string,
  nodes: readonly RunNodeInfo[],
  sample: NodeSample,
  graph: Graph,
): Pick<NodeExecution, "node_id" | "round" | "container_seq"> | null {
  const parentId = nodes.find((node) => node.id === nodeId)?.parent;
  if (!parentId) return null;
  const level = sample.scope.find((item) => item.container_node_id === parentId);
  if (!level || level.container_seq == null) return null;
  const execution = {
    node_id: nodeId,
    container_seq: level.container_seq,
    round: level.round,
  };
  if (!batchReadRound(graph, execution)) return null;
  return execution;
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
