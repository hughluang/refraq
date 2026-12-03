import { apiClient } from "@/lib/api";

import type { MetadataServiceHealth, MetadataServiceWindow } from "./types";

export function fetchMetadataServiceHealth(
  window: MetadataServiceWindow = "1h",
  signal?: AbortSignal,
): Promise<MetadataServiceHealth> {
  const params = new URLSearchParams({ window });
  return apiClient<MetadataServiceHealth>(
    `/metadata/service-health?${params.toString()}`,
    { signal },
  );
}
