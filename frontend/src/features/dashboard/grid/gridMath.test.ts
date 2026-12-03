import { describe, expect, it } from "vitest";

import {
  GRID_MAX_ROWS,
  applyKeyboardStep,
  clampRect,
  compactVertically,
  findFirstFreeSlot,
  maxSignalRowsForHeight,
  overlaps,
  resolveCollisions,
  type GridRect,
} from "./gridMath";

describe("dashboard gridMath", () => {
  it("detects rectangle overlap accurately", () => {
    const a: GridRect = { id: "a", x: 0, y: 0, w: 4, h: 2 };
    const b: GridRect = { id: "b", x: 3, y: 1, w: 4, h: 2 };
    const c: GridRect = { id: "c", x: 4, y: 0, w: 4, h: 2 };

    expect(overlaps(a, b)).toBe(true);
    expect(overlaps(a, c)).toBe(false);
    expect(overlaps(a, a)).toBe(false);
  });

  it("clamps position and size within 12 columns and widget bounds", () => {
    const clamped = clampRect(
      { id: "w1", x: 10, y: -2, w: 5, h: 1 },
      { minW: 3, minH: 2, maxW: 6, maxH: 6 },
    );
    expect(clamped).toEqual({ id: "w1", x: 7, y: 0, w: 5, h: 2 });

    const bottomClamped = clampRect(
      { id: "w2", x: 0, y: GRID_MAX_ROWS, w: 4, h: 5 },
      { minW: 3, minH: 2, maxW: 6, maxH: 6 },
    );
    expect(bottomClamped.y).toBe(GRID_MAX_ROWS - 5);
    expect(bottomClamped.y + bottomClamped.h).toBe(GRID_MAX_ROWS);
  });

  it("pushes colliding items downward while keeping active item locked", () => {
    const items: GridRect[] = [
      { id: "a", x: 0, y: 0, w: 6, h: 2 },
      { id: "b", x: 0, y: 0, w: 6, h: 2 },
      { id: "c", x: 6, y: 0, w: 6, h: 3 },
    ];
    const resolved = resolveCollisions(items, "a");
    const a = resolved.find((it) => it.id === "a")!;
    const b = resolved.find((it) => it.id === "b")!;
    const c = resolved.find((it) => it.id === "c")!;

    expect(a.y).toBe(0);
    expect(b.y).toBe(2);
    expect(c.y).toBe(0);
    expect(overlaps(a, b)).toBe(false);
  });

  it("compacts vertical gaps deterministically", () => {
    const items: GridRect[] = [
      { id: "a", x: 0, y: 0, w: 6, h: 2 },
      { id: "b", x: 0, y: 5, w: 6, h: 2 },
    ];
    const compacted = compactVertically(items);
    expect(compacted.find((it) => it.id === "b")?.y).toBe(2);
  });

  it("finds first free slot across rows and returns null when full", () => {
    const items: GridRect[] = [
      { id: "a", x: 0, y: 0, w: 8, h: 2 },
    ];
    expect(findFirstFreeSlot(items, 4, 2)).toEqual({ x: 8, y: 0 });
    expect(findFirstFreeSlot(items, 6, 2)).toEqual({ x: 0, y: 2 });

    const fullGrid: GridRect[] = [
      { id: "full", x: 0, y: 0, w: 12, h: GRID_MAX_ROWS },
    ];
    expect(findFirstFreeSlot(fullGrid, 4, 2)).toBeNull();
  });

  it("steps a focused window by one cell and clamps the resize", () => {
    const items: GridRect[] = [
      { id: "a", x: 0, y: 0, w: 4, h: 2 },
      { id: "b", x: 4, y: 0, w: 4, h: 2 },
    ];
    const bounds = { minW: 3, minH: 2, maxW: 8, maxH: 6 };
    const moved = applyKeyboardStep(items, "a", "move", "down", bounds);
    expect(moved.find((item) => item.id === "a")).toMatchObject({ x: 0, y: 1 });
    const resized = applyKeyboardStep(items, "a", "resize", "left", bounds);
    expect(resized.find((item) => item.id === "a")?.w).toBe(3);
  });

  it("computes bounded signal list rows from height", () => {
    expect(maxSignalRowsForHeight(2, false)).toBe(3);
    expect(maxSignalRowsForHeight(3, true)).toBe(4);
    expect(maxSignalRowsForHeight(4, false)).toBe(8);
  });
});
