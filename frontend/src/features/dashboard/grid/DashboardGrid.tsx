"use client";

import { useTranslate } from "@refinedev/core";
import {
  useCallback,
  useRef,
  useState,
  type CSSProperties,
  type HTMLAttributes,
  type KeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";

import classes from "./DashboardGrid.module.css";
import {
  GRID_COLS,
  applyKeyboardStep,
  clampRect,
  resolveCollisions,
  sortGridItems,
  type GridBounds,
  type GridRect,
  type KeyboardDir,
} from "./gridMath";

export type DashboardGridRenderContext<T extends GridRect> = {
  item: T;
  dragging: boolean;
  dragHandleProps: HTMLAttributes<HTMLDivElement>;
};

export type DashboardGridProps<T extends GridRect> = {
  items: T[];
  editMode: boolean;
  boundsFor: (item: T) => GridBounds;
  onChange: (next: T[]) => void;
  renderItem: (ctx: DashboardGridRenderContext<T>) => ReactNode;
};

type InteractionState = {
  id: string;
  mode: "move" | "resize-e" | "resize-s" | "resize-se";
  startClientX: number;
  startClientY: number;
  origin: GridRect;
};

const ROW_PX = 84 + 16; // 5.25rem + md gap approximation; refined via container width

export function DashboardGrid<T extends GridRect>({
  items,
  editMode,
  boundsFor,
  onChange,
  renderItem,
}: DashboardGridProps<T>) {
  const t = useTranslate();
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const interactionRef = useRef<InteractionState | null>(null);

  const ordered = sortGridItems(items);

  const commitMoveOrResize = useCallback(
    (id: string, nextRect: GridRect) => {
      const target = items.find((it) => it.id === id);
      if (!target) return;
      const clamped = clampRect(
        { ...target, ...nextRect },
        boundsFor(target),
      );
      const updated = items.map((it) => (it.id === id ? clamped : it));
      onChange(resolveCollisions(updated, id));
    },
    [boundsFor, items, onChange],
  );

  const startPointer = useCallback(
    (
      event: ReactPointerEvent<HTMLElement>,
      item: T,
      mode: InteractionState["mode"],
    ) => {
      if (!editMode || event.button !== 0) return;
      event.preventDefault();
      event.stopPropagation();

      const canvas = canvasRef.current;
      const colWidth = canvas
        ? Math.max(24, canvas.getBoundingClientRect().width / GRID_COLS)
        : 80;
      const handle = event.currentTarget;
      handle.setPointerCapture(event.pointerId);

      interactionRef.current = {
        id: item.id,
        mode,
        startClientX: event.clientX,
        startClientY: event.clientY,
        origin: { id: item.id, x: item.x, y: item.y, w: item.w, h: item.h },
      };
      setActiveId(item.id);

      const onMove = (moveEvent: PointerEvent) => {
        const cur = interactionRef.current;
        if (!cur) return;
        const dx = Math.round((moveEvent.clientX - cur.startClientX) / colWidth);
        const dy = Math.round((moveEvent.clientY - cur.startClientY) / ROW_PX);

        const next: GridRect = { ...cur.origin };
        if (cur.mode === "move") {
          next.x = cur.origin.x + dx;
          next.y = cur.origin.y + dy;
        } else {
          if (cur.mode === "resize-e" || cur.mode === "resize-se") {
            next.w = cur.origin.w + dx;
          }
          if (cur.mode === "resize-s" || cur.mode === "resize-se") {
            next.h = cur.origin.h + dy;
          }
        }
        commitMoveOrResize(cur.id, next);
      };

      const onUp = () => {
        interactionRef.current = null;
        setActiveId(null);
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
      };

      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    },
    [commitMoveOrResize, editMode],
  );

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLDivElement>, item: T) => {
      if (!editMode) return;
      const dirByKey: Record<string, KeyboardDir> = {
        ArrowLeft: "left",
        ArrowRight: "right",
        ArrowUp: "up",
        ArrowDown: "down",
      };
      const dir = dirByKey[event.key];
      if (!dir) return;

      event.preventDefault();
      const next = applyKeyboardStep(
        items,
        item.id,
        event.shiftKey ? "resize" : "move",
        dir,
        boundsFor(item),
      );
      onChange(next);
      const placed = next.find((entry) => entry.id === item.id) ?? item;
      setAnnouncement(
        t("dashboard.edit.moved", {
          x: placed.x,
          y: placed.y,
          w: placed.w,
          h: placed.h,
        }),
      );
    },
    [boundsFor, editMode, items, onChange, t],
  );

  return (
    <>
      <div ref={canvasRef} className={classes.canvas}>
        {editMode ? (
          <div className={classes.guides} aria-hidden="true">
            {Array.from({ length: GRID_COLS }).map((_, idx) => (
              <div key={idx} className={classes.guideCol} />
            ))}
          </div>
        ) : null}

        {ordered.map((item) => {
          const isDragging = activeId === item.id;
          const smSpan = item.w > 6 ? 6 : Math.max(3, Math.min(6, item.w));
          const style = {
            gridColumn: `${item.x + 1} / span ${item.w}`,
            gridRow: `${item.y + 1} / span ${item.h}`,
            "--dash-col-span-sm": smSpan,
            "--dash-row-span": item.h,
          } as CSSProperties;

          const dragHandleProps: HTMLAttributes<HTMLDivElement> = editMode
            ? {
                tabIndex: 0,
                role: "application",
                "aria-label": t("dashboard.edit.handle"),
                onPointerDown: (event) => startPointer(event, item, "move"),
                onKeyDown: (event) => handleKeyDown(event, item),
              }
            : {};

          return (
            <div
              key={item.id}
              className={
                isDragging ? `${classes.item} ${classes.itemActive}` : classes.item
              }
              style={style}
            >
              {renderItem({
                item,
                dragging: isDragging,
                dragHandleProps,
              })}
              {editMode ? (
                <>
                  <div
                    className={classes.resizeHandleE}
                    onPointerDown={(event) =>
                      startPointer(event, item, "resize-e")
                    }
                  />
                  <div
                    className={classes.resizeHandleS}
                    onPointerDown={(event) =>
                      startPointer(event, item, "resize-s")
                    }
                  />
                  <div
                    className={classes.resizeHandleSE}
                    onPointerDown={(event) =>
                      startPointer(event, item, "resize-se")
                    }
                  />
                  {isDragging ? (
                    <span className={classes.sizePill}>
                      {item.w} × {item.h}
                    </span>
                  ) : null}
                </>
              ) : null}
            </div>
          );
        })}
      </div>
      <div
        role="status"
        aria-live="polite"
        style={{
          position: "absolute",
          width: 1,
          height: 1,
          overflow: "hidden",
          clipPath: "inset(50%)",
        }}
      >
        {announcement}
      </div>
    </>
  );
}
