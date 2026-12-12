/** Floors for the run-detail workspace, in rem. 64 = 16 (index) + 48 (three-column stage). */
export const RUN_DETAIL_INDEX_MIN_REM = 16;
export const RUN_DETAIL_STAGE_MIN_REM = 48;
export const RUN_DETAIL_COLUMNS_MIN_REM = RUN_DETAIL_INDEX_MIN_REM + RUN_DETAIL_STAGE_MIN_REM;

export type RunDetailArrangement = "columns" | "band";

/**
 * Choose how the execution index and the main stage (graph overview or full-width
 * node inspector) share the workspace. `widthPx` is the workspace's own width,
 * not the viewport. A non-positive root font falls back to 16px.
 */
export function runDetailArrangement(widthPx: number, rootFontPx: number): RunDetailArrangement {
  const rem = rootFontPx > 0 ? rootFontPx : 16;
  const widthRem = widthPx / rem;
  if (widthRem >= RUN_DETAIL_COLUMNS_MIN_REM) return "columns";
  return "band";
}
