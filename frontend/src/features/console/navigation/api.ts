import { apiClient, ApiError, isSessionExpiredError } from "@/lib/api";
import type { NavigationResponse } from "./types";

export type NavigationResult =
  | { status: "ready"; navigation: NavigationResponse }
  | { status: "forbidden" }
  | { status: "expired" }
  | { status: "failed"; error: unknown };

export async function fetchConsoleNavigation(): Promise<NavigationResult> {
  try {
    const navigation = await apiClient<NavigationResponse>("/console/navigation");
    return { status: "ready", navigation };
  } catch (error) {
    if (isSessionExpiredError(error)) return { status: "expired" };
    if (error instanceof ApiError && error.status === 403) return { status: "forbidden" };
    return { status: "failed", error };
  }
}
