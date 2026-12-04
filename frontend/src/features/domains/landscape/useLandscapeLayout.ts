import { useEffect, useMemo, useState } from "react";

import type { AtlasLayoutResult } from "./atlasLayout";
import type { LandscapeData } from "./types";

type Outcome = {
  request: LandscapeData;
  layout: AtlasLayoutResult | null;
};

export function useLandscapeLayout({ domains, assets, edges }: LandscapeData) {
  const request = useMemo(() => ({ domains, assets, edges }), [domains, assets, edges]);
  const [outcome, setOutcome] = useState<Outcome>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let worker: Worker | undefined;
    let active = true;
    const fail = () => {
      if (active) setOutcome({ request, layout: null });
      worker?.terminate();
    };
    try {
      worker = new Worker(new URL("./layout.worker.ts", import.meta.url), { type: "module" });
      worker.onmessage = ({ data }: MessageEvent<AtlasLayoutResult>) => {
        if (active) setOutcome({ request, layout: data });
        worker?.terminate();
      };
      worker.onerror = fail;
      worker.onmessageerror = fail;
      worker.postMessage(request);
    } catch {
      fail();
    }
    return () => {
      active = false;
      worker?.terminate();
    };
  }, [request, attempt]);

  function retry() {
    setOutcome(undefined);
    setAttempt(value => value + 1);
  }

  return { layout: outcome?.request === request ? outcome.layout : undefined, retry };
}
