import { useSessionStore } from "@/providers/session-store";
import type { Job } from "./types";

export function useJobCancellation() {
  const run = useSessionStore((state) => state.user?.permissions.includes("jobs:run") ?? false);
  const author = useSessionStore(
    (state) => state.user?.permissions.includes("channel:write") ?? false,
  );
  return (job: Job) =>
    run ||
    (author &&
      job.kind === "channel_run" &&
      typeof job.input.channel_id === "string" &&
      job.input.channel_id !== "");
}
