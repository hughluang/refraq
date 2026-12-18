import { useEffect, useRef, useState } from "react";

import { inspectNode } from "./api";
import { useLoadFailureNotice } from "./RunLoadFeedback";
import type { InspectionFocus, NodeInspection, NodeSample } from "./types";

/** Adapt the stored record to the presentation shared with the draft editor. */
function present(body: NodeInspection, changed: boolean): NodeSample {
  const item = body.execution;
  const status = item?.status;
  const state = status === "succeeded" ? "ok" : status ?? "not_recorded";
  return {
    scope: body.scope,
    upstream: body.upstream,
    config_changed: changed,
    node: {
      state,
      seq: item?.seq ?? null,
      status: status ?? null,
      output: item?.output_preview ?? null,
      output_truncated: Boolean(item?.output_truncated || item?.preview_only),
      totals: body.output_totals,
      input: body.round_input
        ? { ...item?.input_preview, ...body.round_input }
        : item?.input_preview ?? null,
      input_totals: item?.input_totals ?? null,
      error_detail: item?.error_detail,
      error: item?.error_code || item?.error_message
        ? { code: item.error_code ?? "", message: item.error_message ?? "" }
        : null,
      preview_only: item?.preview_only ?? false,
    },
  };
}

export function useNodeInspection(
  channelId: string | undefined,
  jobId: string | undefined,
  focus: InspectionFocus | null,
  recordedKey: string,
  changed: boolean,
  onResolved?: (token: number, seq: number) => void,
) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{
    key: string;
    body?: NodeInspection;
    failure?: unknown;
  } | null>(null);
  const { nodeId, token, seq, container_seq, round, container_round } = focus ?? {};
  // Resolving a latest/round request to its seq retains the same gesture token.
  const key = JSON.stringify([channelId, jobId, nodeId, token, container_round]);
  const request = useRef({ seq, container_seq, round });
  request.current = { seq, container_seq, round };
  const resolved = useRef(onResolved);
  resolved.current = onResolved;
  useEffect(() => {
    if (!channelId || !jobId || !nodeId || token == null) {
      setResult(null);
      return;
    }
    let active = true;
    const selector = request.current;
    void inspectNode(channelId, jobId, nodeId, { ...selector, container_round })
      .then((body) => {
        if (!active) return;
        const selected = body.execution?.seq;
        if (selected != null && selector.seq == null && resolved.current) {
          resolved.current(token, selected);
        }
        setResult({ key, body });
      })
      .catch((failure: unknown) => {
        if (active) setResult({ key, failure });
      });
    return () => { active = false; };
  }, [channelId, jobId, nodeId, token, container_round, key, recordedKey, attempt]);
  const current = result?.key === key ? result : null;
  const currentKey = useRef(key);
  currentKey.current = key;
  const retry = () => {
    if (key === currentKey.current) setAttempt((n) => n + 1);
  };
  const failure = current?.failure ?? null;
  useLoadFailureNotice(failure, "channels.run.outputFailed", retry);
  return {
    sample: current?.body ? present(current.body, changed) : null,
    loading: Boolean(focus && !current),
    failure,
    retry,
  };
}
