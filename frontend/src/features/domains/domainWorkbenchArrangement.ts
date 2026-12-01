/** Floors for the domain workbench, in rem. 64 = 18 (rail) + 46 (workspace). */
export const DOMAIN_WORKBENCH_RAIL_MIN_REM = 18;
export const DOMAIN_WORKBENCH_STAGE_MIN_REM = 46;
export const DOMAIN_WORKBENCH_COLUMNS_MIN_REM =
  DOMAIN_WORKBENCH_RAIL_MIN_REM + DOMAIN_WORKBENCH_STAGE_MIN_REM;

export type DomainWorkbenchArrangement = "columns" | "band";

/**
 * Choose how the domain tree rail and the right workspace share the container.
 * `widthPx` is the workspace container's own width, not the viewport.
 */
export function domainWorkbenchArrangement(
  widthPx: number,
  rootFontPx: number,
): DomainWorkbenchArrangement {
  const rem = rootFontPx > 0 ? rootFontPx : 16;
  const widthRem = widthPx / rem;
  if (widthRem >= DOMAIN_WORKBENCH_COLUMNS_MIN_REM) return "columns";
  return "band";
}
