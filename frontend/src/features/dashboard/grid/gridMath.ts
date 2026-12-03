export const GRID_COLS = 12;
export const GRID_MAX_ROWS = 192;

export type GridBounds = {
  minW: number;
  minH: number;
  maxW: number;
  maxH: number;
};

export type GridRect = {
  id: string;
  x: number;
  y: number;
  w: number;
  h: number;
};

export function sortGridItems<T extends GridRect>(items: readonly T[]): T[] {
  return [...items].sort((a, b) => {
    if (a.y !== b.y) return a.y - b.y;
    if (a.x !== b.x) return a.x - b.x;
    return a.id.localeCompare(b.id);
  });
}

export function overlaps(a: GridRect, b: GridRect): boolean {
  if (a.id === b.id) return false;
  return (
    a.x < b.x + b.w &&
    a.x + a.w > b.x &&
    a.y < b.y + b.h &&
    a.y + a.h > b.y
  );
}

export function clampRect<T extends GridRect>(
  item: T,
  bounds: GridBounds,
): T {
  const w = Math.max(
    bounds.minW,
    Math.min(bounds.maxW, GRID_COLS, Math.round(item.w)),
  );
  const h = Math.max(bounds.minH, Math.min(bounds.maxH, Math.round(item.h)));
  const x = Math.max(0, Math.min(GRID_COLS - w, Math.round(item.x)));
  const y = Math.max(0, Math.min(GRID_MAX_ROWS - h, Math.round(item.y)));
  return { ...item, x, y, w, h };
}

export function compactVertically<T extends GridRect>(
  items: readonly T[],
  lockedId?: string,
): T[] {
  const placed: T[] = [];
  if (lockedId) {
    const locked = items.find((item) => item.id === lockedId);
    if (locked) {
      placed.push({ ...locked });
    }
  }

  for (const item of sortGridItems(items)) {
    if (lockedId && item.id === lockedId) continue;
    let candidateY = 0;
    while (candidateY < item.y) {
      const probe: T = { ...item, y: candidateY };
      if (!placed.some((other) => overlaps(probe, other))) {
        break;
      }
      candidateY += 1;
    }
    let finalY = Math.min(candidateY, item.y);
    while (placed.some((other) => overlaps({ ...item, y: finalY }, other))) {
      finalY += 1;
    }
    placed.push({ ...item, y: finalY });
  }

  return sortGridItems(placed);
}

export function resolveCollisions<T extends GridRect>(
  items: readonly T[],
  activeId: string,
): T[] {
  const active = items.find((item) => item.id === activeId);
  if (!active) return compactVertically(items);

  const others = sortGridItems(items.filter((item) => item.id !== activeId));
  const placed: T[] = [{ ...active }];

  for (const item of others) {
    let nextY = item.y;
    while (placed.some((other) => overlaps({ ...item, y: nextY }, other))) {
      nextY += 1;
    }
    placed.push({ ...item, y: nextY });
  }

  return compactVertically(placed, activeId);
}

export function findFirstFreeSlot(
  items: readonly GridRect[],
  w: number,
  h: number,
): { x: number; y: number } | null {
  const clampedW = Math.max(1, Math.min(GRID_COLS, w));
  const maxStartY = GRID_MAX_ROWS - h;

  for (let y = 0; y <= maxStartY; y += 1) {
    for (let x = 0; x <= GRID_COLS - clampedW; x += 1) {
      const probe: GridRect = { id: "__probe__", x, y, w: clampedW, h };
      if (!items.some((item) => overlaps(probe, item))) {
        return { x, y };
      }
    }
  }
  return null;
}

export type KeyboardMode = "move" | "resize";
export type KeyboardDir = "left" | "right" | "up" | "down";

export function applyKeyboardStep<T extends GridRect>(
  items: readonly T[],
  id: string,
  mode: KeyboardMode,
  dir: KeyboardDir,
  bounds: GridBounds,
): T[] {
  const current = items.find((item) => item.id === id);
  if (!current) return items.map((item) => ({ ...item }));
  const dx = dir === "left" ? -1 : dir === "right" ? 1 : 0;
  const dy = dir === "up" ? -1 : dir === "down" ? 1 : 0;
  const next =
    mode === "resize"
      ? { ...current, w: current.w + dx, h: current.h + dy }
      : { ...current, x: current.x + dx, y: current.y + dy };
  const clamped = clampRect(next, bounds);
  const updated = items.map((item) => (item.id === id ? clamped : item));
  return resolveCollisions(updated, id);
}

/** Rows that fit a window of height `h` without an inner scrollbar. */
export function maxSignalRowsForHeight(h: number, hasHeaderStrip = false): number {
  const headerPx = 40;
  const stripPx = hasHeaderStrip ? 72 : 0;
  return Math.max(2, Math.floor((h * 84 - headerPx - stripPx) / 34));
}
