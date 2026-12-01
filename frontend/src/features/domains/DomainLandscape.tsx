"use client";

import { Button, Group, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";

import { EmptyState } from "@/components/feedback/EmptyState";
import { PlusIcon } from "@/components/icons";
import { fetchDomainCouplings } from "@/features/domains/api";
import { DomainIcon } from "@/features/domains/DomainIcon";
import {
  computeLandscapeLayout,
  createSeededRng,
  hashId,
  type LandscapeLayout,
  type NebulaCluster,
} from "@/features/domains/domainLandscape";
import styles from "@/features/domains/DomainLandscape.module.css";
import type { DomainCoupling, DomainTreeNode } from "@/features/domains/types";

export type DomainOverviewProps = {
  tree: DomainTreeNode[];
  uncategorizedEntityCount: number;
  uncategorizedChannelCount: number;
  canWrite: boolean;
  onCreateDomain: () => void;
  onSelectDomain: (domainId: string) => void;
  onSelectUncategorized: () => void;
  /** Optional fixture override for isolated previews/tests. */
  initialCouplings?: DomainCoupling[];
};

function drawLandscapeCanvas(
  ctx: CanvasRenderingContext2D,
  layout: LandscapeLayout,
  timeSec: number,
  twinkleEnabled: boolean,
) {
  const { width, height, allClusters, uncategorized, stars } = layout;
  ctx.clearRect(0, 0, width, height);

  // Faint deep-field background stars
  const skyRng = createSeededRng(hashId("__deep_sky__"));
  for (let i = 0; i < 65; i += 1) {
    const sx = skyRng() * width;
    const sy = skyRng() * height;
    const sr = 0.5 + skyRng() * 0.7;
    const sa = 0.08 + skyRng() * 0.16;
    ctx.fillStyle = `rgba(203, 213, 225, ${sa.toFixed(3)})`;
    ctx.beginPath();
    ctx.arc(sx, sy, sr, 0, Math.PI * 2);
    ctx.fill();
  }

  // Soft nebular haze for clusters and denser subdomain knots
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  for (const cluster of allClusters) {
    if (cluster.depth === 1) {
      const outerR = Math.max(40, cluster.r * 1.45);
      const outerGrad = ctx.createRadialGradient(
        cluster.x,
        cluster.y,
        0,
        cluster.x,
        cluster.y,
        outerR,
      );
      outerGrad.addColorStop(0, "rgba(56, 189, 248, 0.14)");
      outerGrad.addColorStop(0.36, "rgba(99, 102, 241, 0.08)");
      outerGrad.addColorStop(0.7, "rgba(30, 58, 138, 0.03)");
      outerGrad.addColorStop(1, "rgba(14, 165, 233, 0)");
      ctx.fillStyle = outerGrad;
      ctx.beginPath();
      ctx.arc(cluster.x, cluster.y, outerR, 0, Math.PI * 2);
      ctx.fill();

      const coreR = Math.max(18, cluster.r * 0.55);
      const coreGrad = ctx.createRadialGradient(
        cluster.x,
        cluster.y,
        0,
        cluster.x,
        cluster.y,
        coreR,
      );
      coreGrad.addColorStop(0, "rgba(186, 230, 253, 0.15)");
      coreGrad.addColorStop(0.55, "rgba(56, 189, 248, 0.05)");
      coreGrad.addColorStop(1, "rgba(56, 189, 248, 0)");
      ctx.fillStyle = coreGrad;
      ctx.beginPath();
      ctx.arc(cluster.x, cluster.y, coreR, 0, Math.PI * 2);
      ctx.fill();
    } else {
      const knotR = Math.max(20, cluster.r * 1.25);
      const knotGrad = ctx.createRadialGradient(
        cluster.x,
        cluster.y,
        0,
        cluster.x,
        cluster.y,
        knotR,
      );
      knotGrad.addColorStop(0, "rgba(125, 211, 252, 0.14)");
      knotGrad.addColorStop(0.5, "rgba(56, 189, 248, 0.05)");
      knotGrad.addColorStop(1, "rgba(14, 165, 233, 0)");
      ctx.fillStyle = knotGrad;
      ctx.beginPath();
      ctx.arc(cluster.x, cluster.y, knotR, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  if (uncategorized) {
    const glowR = uncategorized.r * 1.35;
    const grad = ctx.createRadialGradient(
      uncategorized.x,
      uncategorized.y,
      0,
      uncategorized.x,
      uncategorized.y,
      glowR,
    );
    grad.addColorStop(0, "rgba(148, 163, 184, 0.12)");
    grad.addColorStop(0.55, "rgba(100, 116, 139, 0.04)");
    grad.addColorStop(1, "rgba(100, 116, 139, 0)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(uncategorized.x, uncategorized.y, glowR, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();

  // Stars
  for (let i = 0; i < stars.length; i += 1) {
    const star = stars[i];
    let alpha = star.alpha;
    if (twinkleEnabled && i % 3 === 0) {
      alpha = Math.max(
        0.18,
        Math.min(1, alpha + Math.sin(timeSec * 1.3 + star.phase) * 0.16),
      );
    }

    if (star.uncategorized) {
      ctx.fillStyle = `rgba(148, 163, 184, ${alpha.toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(star.x, star.y, star.radius, 0, Math.PI * 2);
      ctx.fill();
      continue;
    }

    const isEntity = star.kind === "entity";
    if (star.radius > 1.7) {
      ctx.fillStyle = isEntity
        ? `rgba(56, 189, 248, ${(alpha * 0.24).toFixed(3)})`
        : `rgba(245, 158, 11, ${(alpha * 0.24).toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(star.x, star.y, star.radius * 2.2, 0, Math.PI * 2);
      ctx.fill();
    }

    ctx.fillStyle = isEntity
      ? `rgba(125, 211, 252, ${alpha.toFixed(3)})`
      : `rgba(253, 230, 138, ${alpha.toFixed(3)})`;
    ctx.beginPath();
    ctx.arc(star.x, star.y, star.radius, 0, Math.PI * 2);
    ctx.fill();
  }
}

export function DomainLandscape({
  tree,
  uncategorizedEntityCount,
  uncategorizedChannelCount,
  canWrite,
  onCreateDomain,
  onSelectDomain,
  onSelectUncategorized,
  initialCouplings,
}: DomainOverviewProps) {
  const t = useTranslate();
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  const [size, setSize] = useState({ width: 960, height: 560 });
  const [couplings, setCouplings] = useState<DomainCoupling[]>(
    initialCouplings ?? [],
  );
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [reducedMotion, setReducedMotion] = useState(false);

  const uncategorizedTotal =
    uncategorizedEntityCount + uncategorizedChannelCount;

  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    setReducedMotion(mq.matches);
    const handler = (event: MediaQueryListEvent) =>
      setReducedMotion(event.matches);
    mq.addEventListener("change", handler);
    return () => mq.removeEventListener("change", handler);
  }, []);

  useLayoutEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const update = () => {
      if (el.clientWidth > 0 && el.clientHeight > 0) {
        setSize({ width: el.clientWidth, height: el.clientHeight });
      }
    };
    update();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, [tree.length, uncategorizedTotal]);

  useEffect(() => {
    if (initialCouplings) {
      setCouplings(initialCouplings);
      return;
    }
    if (tree.length === 0) {
      setCouplings([]);
      return;
    }
    const controller = new AbortController();
    void fetchDomainCouplings({ signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted) {
          setCouplings(res.couplings);
        }
      })
      .catch(() => {
        // Couplings are secondary; keep the starfield visible if couplings fail.
      });
    return () => controller.abort();
  }, [tree, initialCouplings]);

  const layout = useMemo(
    () =>
      computeLandscapeLayout({
        tree,
        couplings,
        uncategorizedEntityCount,
        uncategorizedChannelCount,
        width: size.width,
        height: size.height,
      }),
    [
      tree,
      couplings,
      uncategorizedEntityCount,
      uncategorizedChannelCount,
      size.width,
      size.height,
    ],
  );

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;
    canvas.width = Math.round(layout.width * dpr);
    canvas.height = Math.round(layout.height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    if (reducedMotion) {
      drawLandscapeCanvas(ctx, layout, 0, false);
      return;
    }

    let rafId = 0;
    let lastDraw = 0;
    const renderFrame = (now: number) => {
      if (now - lastDraw >= 50) {
        lastDraw = now;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        drawLandscapeCanvas(ctx, layout, now / 1000, true);
      }
      rafId = requestAnimationFrame(renderFrame);
    };
    drawLandscapeCanvas(ctx, layout, 0, true);
    rafId = requestAnimationFrame(renderFrame);
    return () => cancelAnimationFrame(rafId);
  }, [layout, reducedMotion]);

  const maxArcWeight = useMemo(
    () =>
      layout.arcs.reduce((max, arc) => Math.max(max, arc.totalCount), 1),
    [layout.arcs],
  );

  const activeId = hoveredId ?? selectedId;

  const activeNebula: NebulaCluster | null = useMemo(
    () => layout.nebulae.find((n) => n.id === activeId) ?? null,
    [layout.nebulae, activeId],
  );

  const activeCouplingTotals = useMemo(() => {
    if (!activeId) return null;
    let entityRef = 0;
    let chRead = 0;
    let chWrite = 0;
    let chCall = 0;
    let connectedDomains = 0;
    for (const arc of layout.arcs) {
      if (arc.domainAId === activeId || arc.domainBId === activeId) {
        connectedDomains += 1;
        entityRef += arc.entityReferenceCount;
        chRead += arc.channelReadCount;
        chWrite += arc.channelWriteCount;
        chCall += arc.channelCallCount;
      }
    }
    return {
      connectedDomains,
      entityRef,
      chRead,
      chWrite,
      chCall,
      total: entityRef + chRead + chWrite + chCall,
    };
  }, [layout.arcs, activeId]);

  const handleNebulaClick = useCallback(
    (id: string) => {
      setSelectedId(id);
    },
    [],
  );

  const handleNebulaDoubleClick = useCallback(
    (id: string) => {
      onSelectDomain(id);
    },
    [onSelectDomain],
  );

  const handleNebulaKeyDown = useCallback(
    (event: KeyboardEvent<HTMLButtonElement>, id: string) => {
      if (event.key === "Enter" && selectedId === id) {
        event.preventDefault();
        onSelectDomain(id);
      } else if (event.key === "Escape") {
        setSelectedId(null);
      }
    },
    [selectedId, onSelectDomain],
  );

  if (tree.length === 0 && uncategorizedTotal === 0) {
    return (
      <EmptyState
        icon={<DomainIcon size={28} />}
        message={t("domains.empty")}
        action={
          canWrite ? (
            <Button
              size="sm"
              leftSection={<PlusIcon size={14} />}
              onClick={onCreateDomain}
            >
              {t("domains.create")}
            </Button>
          ) : undefined
        }
      />
    );
  }

  return (
    <div
      ref={containerRef}
      className={styles.root}
      data-testid="domain-landscape"
      onClick={(event) => {
        if (event.target === event.currentTarget || event.target === canvasRef.current) {
          setSelectedId(null);
        }
      }}
    >
      <canvas ref={canvasRef} className={styles.canvas} aria-hidden="true" />

      <svg
        className={styles.arcsSvg}
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        aria-hidden="true"
      >
        {layout.arcs.map((arc) => {
          const isConnected =
            activeId !== null &&
            (arc.domainAId === activeId || arc.domainBId === activeId);
          const isDimmed = activeId !== null && !isConnected;
          const normWeight =
            Math.log10(arc.totalCount + 1) / Math.log10(maxArcWeight + 1);
          const restingOpacity = 0.02 + Math.pow(normWeight, 1.8) * 0.14;
          const baseWidth = 0.6 + Math.pow(normWeight, 1.5) * 1.4;
          return (
            <path
              key={arc.id}
              d={`M ${arc.ax} ${arc.ay} C ${arc.c1x} ${arc.c1y}, ${arc.c2x} ${arc.c2y}, ${arc.bx} ${arc.by}`}
              className={styles.arcPath}
              data-active={isConnected || undefined}
              data-dimmed={isDimmed || undefined}
              strokeWidth={isConnected ? Math.max(1.4, baseWidth + 0.9) : baseWidth}
              style={
                isConnected
                  ? undefined
                  : isDimmed
                    ? { strokeOpacity: 0.025 }
                    : { strokeOpacity: restingOpacity }
              }
            />
          );
        })}
      </svg>

      {tree.length === 0 ? (
        <div className={styles.emptyBanner}>
          <Text size="sm" fw={500}>
            {t("domains.empty")}
          </Text>
          {canWrite ? (
            <Button
              size="xs"
              leftSection={<PlusIcon size={13} />}
              onClick={onCreateDomain}
            >
              {t("domains.create")}
            </Button>
          ) : null}
        </div>
      ) : null}

      <div className={styles.labelsLayer}>
        {layout.nebulae.map((nebula) => {
          const total = nebula.entityCount + nebula.channelCount;
          const isSelected = selectedId === nebula.id;
          return (
            <button
              key={nebula.id}
              type="button"
              className={styles.nebulaButton}
              style={{ left: nebula.labelX, top: nebula.labelY }}
              data-selected={isSelected || undefined}
              aria-label={`${nebula.name}: ${t("domains.entityCount", { count: nebula.entityCount })}, ${t("domains.channelCount", { count: nebula.channelCount })}`}
              onMouseEnter={() => setHoveredId(nebula.id)}
              onMouseLeave={() =>
                setHoveredId((cur) => (cur === nebula.id ? null : cur))
              }
              onClick={(event) => {
                event.stopPropagation();
                handleNebulaClick(nebula.id);
              }}
              onDoubleClick={(event) => {
                event.stopPropagation();
                handleNebulaDoubleClick(nebula.id);
              }}
              onKeyDown={(event) => handleNebulaKeyDown(event, nebula.id)}
            >
              <span className={styles.nebulaName}>{nebula.name}</span>
              <span className={styles.nebulaCount}>{total}</span>
            </button>
          );
        })}

        {layout.uncategorized ? (
          <button
            type="button"
            className={styles.uncategorizedButton}
            style={{
              left: layout.uncategorized.x,
              top: layout.uncategorized.y,
            }}
            onClick={(event) => {
              event.stopPropagation();
              onSelectUncategorized();
            }}
          >
            <span>{t("domains.uncategorized")}</span>
            <span className={styles.nebulaCount}>{uncategorizedTotal}</span>
          </button>
        ) : null}
      </div>

      {activeNebula ? (
        <div
          className={styles.inspectorCard}
          data-testid="landscape-inspector"
          onClick={(event) => event.stopPropagation()}
        >
          <Group justify="space-between" align="center" gap="xs">
            <Text size="sm" fw={600} truncate>
              {activeNebula.name}
            </Text>
            {selectedId === activeNebula.id ? (
              <Button
                size="compact-xs"
                variant="light"
                onClick={() => onSelectDomain(activeNebula.id)}
              >
                {t("domains.openDomain")}
              </Button>
            ) : null}
          </Group>
          <div className={styles.inspectorStats}>
            <span>
              {t("domains.entityCount", { count: activeNebula.entityCount })}
            </span>
            <span>
              {t("domains.channelCount", { count: activeNebula.channelCount })}
            </span>
            {activeNebula.subdomainCount > 0 ? (
              <span>
                {t("domains.subdomains")}: {activeNebula.subdomainCount}
              </span>
            ) : null}
          </div>
          {activeCouplingTotals && activeCouplingTotals.total > 0 ? (
            <div className={styles.couplingBreakdown}>
              <Text size="xs" fw={600} c="gray.3">
                {t("domains.landscape.couplingsHeading", {
                  domains: activeCouplingTotals.connectedDomains,
                })}
              </Text>
              <span>
                {t("domains.landscape.couplingEntityRef", {
                  count: activeCouplingTotals.entityRef,
                })}
              </span>
              <span>
                {t("domains.landscape.couplingChannelRead", {
                  count: activeCouplingTotals.chRead,
                })}
              </span>
              <span>
                {t("domains.landscape.couplingChannelWrite", {
                  count: activeCouplingTotals.chWrite,
                })}
              </span>
              <span>
                {t("domains.landscape.couplingChannelCall", {
                  count: activeCouplingTotals.chCall,
                })}
              </span>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className={styles.legend}>
        <span className={styles.legendItem}>
          <span className={styles.starDotEntity} />
          <span>{t("domains.tabs.entities")}</span>
        </span>
        <span className={styles.legendItem}>
          <span className={styles.starDotChannel} />
          <span>{t("domains.tabs.channels")}</span>
        </span>
        {layout.uncategorized ? (
          <span className={styles.legendItem}>
            <span className={styles.starDotUncategorized} />
            <span>{t("domains.uncategorized")}</span>
          </span>
        ) : null}
        {layout.assetsPerStar > 1 ? (
          <span className={styles.legendItem}>
            {t("domains.landscape.starScale", { count: layout.assetsPerStar })}
          </span>
        ) : null}
      </div>
    </div>
  );
}
