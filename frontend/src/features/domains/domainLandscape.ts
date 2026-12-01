import type { DomainCoupling, DomainTreeNode } from "./types";

export const STAR_SCALE_THRESHOLD = 3000;

export type StarKind = "entity" | "channel";

export type LandscapeStar = {
  x: number;
  y: number;
  radius: number;
  alpha: number;
  kind: StarKind;
  phase: number;
  uncategorized: boolean;
};

export type NebulaCluster = {
  id: string;
  name: string;
  depth: number;
  topLevelId: string;
  x: number;
  y: number;
  r: number;
  entityCount: number;
  channelCount: number;
  directEntityCount: number;
  directChannelCount: number;
  subdomainCount: number;
  labelX: number;
  labelY: number;
};

export type UncategorizedCloud = {
  x: number;
  y: number;
  r: number;
  entityCount: number;
  channelCount: number;
};

export type RolledUpCoupling = {
  sourceDomainId: string;
  targetDomainId: string;
  entityReferenceCount: number;
  channelReadCount: number;
  channelWriteCount: number;
  channelCallCount: number;
  totalCount: number;
};

export type CouplingArc = {
  id: string;
  domainAId: string;
  domainBId: string;
  ax: number;
  ay: number;
  bx: number;
  by: number;
  c1x: number;
  c1y: number;
  c2x: number;
  c2y: number;
  entityReferenceCount: number;
  channelReadCount: number;
  channelWriteCount: number;
  channelCallCount: number;
  totalCount: number;
};

export type LandscapeLayout = {
  width: number;
  height: number;
  totalAssets: number;
  assetsPerStar: number;
  nebulae: NebulaCluster[];
  allClusters: NebulaCluster[];
  uncategorized: UncategorizedCloud | null;
  stars: LandscapeStar[];
  arcs: CouplingArc[];
};

export function hashId(id: string): number {
  let h = 2166136261;
  for (let i = 0; i < id.length; i += 1) {
    h ^= id.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

export function createSeededRng(seed: number): () => number {
  let state = seed >>> 0 || 1;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

type Circle = { id: string; x: number; y: number; r: number };

function circlesOverlap(
  ax: number,
  ay: number,
  ar: number,
  bx: number,
  by: number,
  br: number,
): boolean {
  const dx = ax - bx;
  const dy = ay - by;
  const minDist = ar + br - 0.01;
  return dx * dx + dy * dy < minDist * minDist;
}

function tangentCandidates(
  a: Circle,
  b: Circle,
  r: number,
): Array<{ x: number; y: number }> {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const d = Math.hypot(dx, dy);
  if (d < 1e-6) return [];
  const ra = a.r + r;
  const rb = b.r + r;
  if (d > ra + rb || d < Math.abs(ra - rb)) return [];
  const ex = dx / d;
  const ey = dy / d;
  const proj = (ra * ra - rb * rb + d * d) / (2 * d);
  const hSq = Math.max(0, ra * ra - proj * proj);
  const h = Math.sqrt(hSq);
  const px = a.x + proj * ex;
  const py = a.y + proj * ey;
  return [
    { x: px - h * ey, y: py + h * ex },
    { x: px + h * ey, y: py - h * ex },
  ];
}

export function packCirclesDeterministic(
  items: ReadonlyArray<{ id: string; r: number }>,
): { placements: Map<string, Circle>; enclosingRadius: number } {
  const placements = new Map<string, Circle>();
  if (items.length === 0) {
    return { placements, enclosingRadius: 0 };
  }

  const sorted = [...items].sort(
    (a, b) => b.r - a.r || a.id.localeCompare(b.id),
  );
  const placed: Circle[] = [];

  const first = sorted[0];
  placed.push({ id: first.id, x: 0, y: 0, r: first.r });

  if (sorted.length > 1) {
    const second = sorted[1];
    const angle = (hashId(second.id) % 360) * (Math.PI / 180);
    const dist = first.r + second.r;
    placed.push({
      id: second.id,
      x: Math.cos(angle) * dist,
      y: Math.sin(angle) * dist,
      r: second.r,
    });
  }

  for (let idx = 2; idx < sorted.length; idx += 1) {
    const item = sorted[idx];
    let best: { x: number; y: number; distSq: number } | null = null;

    for (let i = 0; i < placed.length; i += 1) {
      for (let j = i + 1; j < placed.length; j += 1) {
        const candidates = tangentCandidates(placed[i], placed[j], item.r);
        for (const cand of candidates) {
          let valid = true;
          for (let k = 0; k < placed.length; k += 1) {
            if (k === i || k === j) continue;
            if (
              circlesOverlap(
                cand.x,
                cand.y,
                item.r,
                placed[k].x,
                placed[k].y,
                placed[k].r,
              )
            ) {
              valid = false;
              break;
            }
          }
          if (valid) {
            const distSq = cand.x * cand.x + cand.y * cand.y;
            if (!best || distSq < best.distSq - 1e-6) {
              best = { x: cand.x, y: cand.y, distSq };
            }
          }
        }
      }
    }

    if (!best) {
      const baseAngle = (hashId(item.id) % 360) * (Math.PI / 180);
      let step = item.r;
      for (let attempt = 0; attempt < 360; attempt += 1) {
        const angle = baseAngle + attempt * 0.45;
        const radius = step + attempt * 1.6;
        const cx = Math.cos(angle) * radius;
        const cy = Math.sin(angle) * radius;
        const overlaps = placed.some((p) =>
          circlesOverlap(cx, cy, item.r, p.x, p.y, p.r),
        );
        if (!overlaps) {
          best = { x: cx, y: cy, distSq: cx * cx + cy * cy };
          break;
        }
      }
      if (!best) {
        best = { x: step * 4, y: 0, distSq: step * step * 16 };
      }
    }

    placed.push({ id: item.id, x: best.x, y: best.y, r: item.r });
  }

  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const c of placed) {
    minX = Math.min(minX, c.x - c.r);
    maxX = Math.max(maxX, c.x + c.r);
    minY = Math.min(minY, c.y - c.r);
    maxY = Math.max(maxY, c.y + c.r);
  }
  const centerX = (minX + maxX) / 2;
  const centerY = (minY + maxY) / 2;

  let enclosingRadius = 0;
  for (const c of placed) {
    const nx = c.x - centerX;
    const ny = c.y - centerY;
    enclosingRadius = Math.max(enclosingRadius, Math.hypot(nx, ny) + c.r);
    placements.set(c.id, { id: c.id, x: nx, y: ny, r: c.r });
  }

  return { placements, enclosingRadius };
}

type PackedSubtree = {
  node: DomainTreeNode;
  r: number;
  directRadius: number;
  children: Array<{
    subtree: PackedSubtree;
    offsetX: number;
    offsetY: number;
  }>;
};

function countSubdomains(node: DomainTreeNode): number {
  let count = 0;
  for (const child of node.children) {
    count += 1 + countSubdomains(child);
  }
  return count;
}

function packSubtree(node: DomainTreeNode): PackedSubtree {
  const directAssets = node.direct_entity_count + node.direct_channel_count;
  const directRadius = Math.sqrt(Math.max(1, directAssets) * 16 + 12);

  if (node.children.length === 0) {
    return {
      node,
      r: directRadius,
      directRadius,
      children: [],
    };
  }

  const childTrees = node.children.map(packSubtree);
  const childGap = 3;
  const { placements, enclosingRadius } = packCirclesDeterministic(
    childTrees.map((ct) => ({ id: ct.node.id, r: ct.r + childGap })),
  );

  const directExtra =
    directAssets > 0 ? Math.sqrt(directAssets * 8 + 8) * 0.35 : 4;
  const r = Math.max(directRadius, enclosingRadius + directExtra);

  return {
    node,
    r,
    directRadius,
    children: childTrees.map((ct) => {
      const pos = placements.get(ct.node.id)!;
      return {
        subtree: ct,
        offsetX: pos.x,
        offsetY: pos.y,
      };
    }),
  };
}

export function buildRootDomainLookup(
  tree: readonly DomainTreeNode[],
): Map<string, string> {
  const map = new Map<string, string>();
  for (const root of tree) {
    const stack: DomainTreeNode[] = [root];
    while (stack.length > 0) {
      const current = stack.pop()!;
      map.set(current.id, root.id);
      for (const child of current.children) {
        stack.push(child);
      }
    }
  }
  return map;
}

export function rollUpCouplings(
  couplings: readonly DomainCoupling[],
  tree: readonly DomainTreeNode[],
): RolledUpCoupling[] {
  const rootById = buildRootDomainLookup(tree);
  const aggregated = new Map<string, RolledUpCoupling>();

  for (const c of couplings) {
    const srcRoot = rootById.get(c.source_domain_id);
    const tgtRoot = rootById.get(c.target_domain_id);
    if (!srcRoot || !tgtRoot || srcRoot === tgtRoot) continue;

    const key = `${srcRoot}->${tgtRoot}`;
    const existing = aggregated.get(key);
    if (existing) {
      existing.entityReferenceCount += c.entity_reference_count;
      existing.channelReadCount += c.channel_read_count;
      existing.channelWriteCount += c.channel_write_count;
      existing.channelCallCount += c.channel_call_count;
      existing.totalCount +=
        c.entity_reference_count +
        c.channel_read_count +
        c.channel_write_count +
        c.channel_call_count;
    } else {
      const total =
        c.entity_reference_count +
        c.channel_read_count +
        c.channel_write_count +
        c.channel_call_count;
      if (total <= 0) continue;
      aggregated.set(key, {
        sourceDomainId: srcRoot,
        targetDomainId: tgtRoot,
        entityReferenceCount: c.entity_reference_count,
        channelReadCount: c.channel_read_count,
        channelWriteCount: c.channel_write_count,
        channelCallCount: c.channel_call_count,
        totalCount: total,
      });
    }
  }

  return Array.from(aggregated.values()).sort(
    (a, b) =>
      a.sourceDomainId.localeCompare(b.sourceDomainId) ||
      a.targetDomainId.localeCompare(b.targetDomainId),
  );
}

export function computeStarScale(totalAssets: number): number {
  if (totalAssets <= STAR_SCALE_THRESHOLD) return 1;
  return Math.ceil(totalAssets / STAR_SCALE_THRESHOLD);
}

export function starCountForAssets(
  assetCount: number,
  assetsPerStar: number,
): number {
  if (assetCount <= 0) return 0;
  return Math.max(1, Math.round(assetCount / assetsPerStar));
}

function generateClusterStars(
  clusterId: string,
  cx: number,
  cy: number,
  r: number,
  entityStars: number,
  channelStars: number,
  uncategorized: boolean,
  out: LandscapeStar[],
) {
  const total = entityStars + channelStars;
  if (total === 0) return;

  const rng = createSeededRng(hashId(clusterId));
  const rotation = rng() * Math.PI * 2;
  const aspect = uncategorized ? 0.85 + rng() * 0.3 : 0.76 + rng() * 0.36;
  const armTwist = uncategorized ? 0 : (rng() - 0.5) * 1.4;
  const cosRot = Math.cos(rotation);
  const sinRot = Math.sin(rotation);

  const emitStar = (kind: StarKind) => {
    const u = uncategorized
      ? Math.sqrt(rng())
      : Math.pow((rng() + rng()) * 0.5, 0.72);
    const dist = u * r * (uncategorized ? 0.96 : 0.95);
    const theta = rng() * Math.PI * 2 + (dist / Math.max(1, r)) * armTwist;
    const lx = Math.cos(theta) * dist;
    const ly = Math.sin(theta) * dist * aspect;
    const x = cx + lx * cosRot - ly * sinRot;
    const y = cy + lx * sinRot + ly * cosRot;

    const sizeRoll = rng();
    const radius = uncategorized
      ? 0.8 + sizeRoll * 0.9
      : 0.9 + Math.pow(sizeRoll, 2.3) * 1.8;
    const alpha = uncategorized
      ? 0.28 + rng() * 0.32
      : 0.52 + rng() * 0.48;

    out.push({
      x,
      y,
      radius,
      alpha,
      kind,
      phase: rng() * Math.PI * 2,
      uncategorized,
    });
  };

  for (let i = 0; i < entityStars; i += 1) emitStar("entity");
  for (let i = 0; i < channelStars; i += 1) emitStar("channel");
}

function resolveLabelPositions(
  nebulae: NebulaCluster[],
  width: number,
  height: number,
) {
  const labelHeight = 24;
  const minXPad = 64;
  const maxXPad = width - 64;
  const minYPad = 24;
  const maxYPad = height - 64;

  const widths = nebulae.map((n) =>
    Math.min(180, Math.max(72, n.name.length * 7.2 + 28)),
  );

  for (let iter = 0; iter < 18; iter += 1) {
    let moved = false;
    for (let i = 0; i < nebulae.length; i += 1) {
      for (let j = i + 1; j < nebulae.length; j += 1) {
        const a = nebulae[i];
        const b = nebulae[j];
        const halfW = (widths[i] + widths[j]) / 2 + 8;
        const halfH = labelHeight + 6;
        const dx = b.labelX - a.labelX;
        const dy = b.labelY - a.labelY;
        const overlapX = halfW - Math.abs(dx);
        const overlapY = halfH - Math.abs(dy);
        if (overlapX > 0 && overlapY > 0) {
          moved = true;
          if (overlapY <= overlapX) {
            const sign = dy >= 0 ? 1 : -1;
            const push = overlapY * 0.55;
            a.labelY -= sign * push;
            b.labelY += sign * push;
          } else {
            const sign = dx >= 0 ? 1 : -1;
            const push = overlapX * 0.55;
            a.labelX -= sign * push;
            b.labelX += sign * push;
          }
        }
      }
    }
    for (const n of nebulae) {
      n.labelX = Math.max(minXPad, Math.min(maxXPad, n.labelX));
      n.labelY = Math.max(minYPad, Math.min(maxYPad, n.labelY));
    }
    if (!moved) break;
  }
}

export function computeLandscapeLayout(params: {
  tree: readonly DomainTreeNode[];
  couplings: readonly DomainCoupling[];
  uncategorizedEntityCount: number;
  uncategorizedChannelCount: number;
  width: number;
  height: number;
}): LandscapeLayout {
  const {
    tree,
    couplings,
    uncategorizedEntityCount,
    uncategorizedChannelCount,
    width,
    height,
  } = params;

  const safeWidth = Math.max(320, width);
  const safeHeight = Math.max(260, height);

  let totalAssets = uncategorizedEntityCount + uncategorizedChannelCount;
  for (const root of tree) {
    totalAssets += root.entity_count + root.channel_count;
  }
  const assetsPerStar = computeStarScale(totalAssets);
  const hasUncategorized =
    uncategorizedEntityCount + uncategorizedChannelCount > 0;

  const nebulae: NebulaCluster[] = [];
  const allClusters: NebulaCluster[] = [];
  const stars: LandscapeStar[] = [];
  let uncategorized: UncategorizedCloud | null = null;

  if (tree.length > 0) {
    const packedRoots = tree.map(packSubtree);
    const avgR =
      packedRoots.reduce((sum, pr) => sum + pr.r, 0) / packedRoots.length;
    const rootGap = Math.max(8, Math.min(18, avgR * 0.28));
    const { placements } = packCirclesDeterministic(
      packedRoots.map((pr) => ({ id: pr.node.id, r: pr.r + rootGap })),
    );

    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const pr of packedRoots) {
      const pos = placements.get(pr.node.id)!;
      minX = Math.min(minX, pos.x - pr.r);
      maxX = Math.max(maxX, pos.x + pr.r);
      minY = Math.min(minY, pos.y - pr.r);
      maxY = Math.max(maxY, pos.y + pr.r);
    }
    const packedW = Math.max(1, maxX - minX);
    const packedH = Math.max(1, maxY - minY);
    const packedCx = (minX + maxX) / 2;
    const packedCy = (minY + maxY) / 2;

    const sideReserve = hasUncategorized ? Math.min(115, safeWidth * 0.1) : 0;
    const availW = Math.max(200, safeWidth - sideReserve - 72);
    const availH = Math.max(200, safeHeight - 96);
    const scale = Math.min(availW / packedW, availH / packedH);
    const centerX = (safeWidth - sideReserve * 0.5) / 2;
    const centerY = (safeHeight - 16) / 2;

    const visitSubtree = (
      packed: PackedSubtree,
      cx: number,
      cy: number,
      topLevelId: string,
      depth: number,
    ) => {
      const scaledR = packed.r * scale;
      const cluster: NebulaCluster = {
        id: packed.node.id,
        name: packed.node.name,
        depth,
        topLevelId,
        x: cx,
        y: cy,
        r: scaledR,
        entityCount: packed.node.entity_count,
        channelCount: packed.node.channel_count,
        directEntityCount: packed.node.direct_entity_count,
        directChannelCount: packed.node.direct_channel_count,
        subdomainCount: countSubdomains(packed.node),
        labelX: cx,
        labelY: cy + Math.min(scaledR * 0.55, 36),
      };
      allClusters.push(cluster);
      if (depth === 1) {
        nebulae.push(cluster);
      }

      const entityStars = starCountForAssets(
        packed.node.direct_entity_count,
        assetsPerStar,
      );
      const channelStars = starCountForAssets(
        packed.node.direct_channel_count,
        assetsPerStar,
      );
      generateClusterStars(
        packed.node.id,
        cx,
        cy,
        scaledR,
        entityStars,
        channelStars,
        false,
        stars,
      );

      for (const child of packed.children) {
        visitSubtree(
          child.subtree,
          cx + child.offsetX * scale,
          cy + child.offsetY * scale,
          topLevelId,
          depth + 1,
        );
      }
    };

    for (const pr of packedRoots) {
      const pos = placements.get(pr.node.id)!;
      visitSubtree(
        pr,
        centerX + (pos.x - packedCx) * scale,
        centerY + (pos.y - packedCy) * scale,
        pr.node.id,
        1,
      );
    }

    resolveLabelPositions(nebulae, safeWidth - sideReserve * 0.5, safeHeight);
  }

  if (hasUncategorized) {
    const uncTotal = uncategorizedEntityCount + uncategorizedChannelCount;
    const ux = tree.length > 0 ? safeWidth - Math.min(92, safeWidth * 0.09) : safeWidth / 2;
    const uy = tree.length > 0 ? safeHeight - 96 : safeHeight / 2;
    const ur =
      tree.length > 0
        ? Math.min(62, Math.max(34, Math.sqrt(uncTotal) * 6.5))
        : Math.min(safeWidth, safeHeight) * 0.24;

    uncategorized = {
      x: ux,
      y: uy,
      r: ur,
      entityCount: uncategorizedEntityCount,
      channelCount: uncategorizedChannelCount,
    };

    generateClusterStars(
      "__uncategorized__",
      ux,
      uy,
      ur,
      starCountForAssets(uncategorizedEntityCount, assetsPerStar),
      starCountForAssets(uncategorizedChannelCount, assetsPerStar),
      true,
      stars,
    );
  }

  const nebulaById = new Map(nebulae.map((n) => [n.id, n]));
  const rolled = rollUpCouplings(couplings, tree);
  const pairMap = new Map<string, CouplingArc>();

  for (const r of rolled) {
    const aId =
      r.sourceDomainId < r.targetDomainId
        ? r.sourceDomainId
        : r.targetDomainId;
    const bId =
      r.sourceDomainId < r.targetDomainId
        ? r.targetDomainId
        : r.sourceDomainId;
    const a = nebulaById.get(aId);
    const b = nebulaById.get(bId);
    if (!a || !b) continue;

    const key = `${aId}--${bId}`;
    const existing = pairMap.get(key);
    if (existing) {
      existing.entityReferenceCount += r.entityReferenceCount;
      existing.channelReadCount += r.channelReadCount;
      existing.channelWriteCount += r.channelWriteCount;
      existing.channelCallCount += r.channelCallCount;
      existing.totalCount += r.totalCount;
    } else {
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const len = Math.hypot(dx, dy) || 1;
      const bend = Math.min(28, len * 0.12);
      const nx = -dy / len;
      const ny = dx / len;
      pairMap.set(key, {
        id: key,
        domainAId: aId,
        domainBId: bId,
        ax: a.x,
        ay: a.y,
        bx: b.x,
        by: b.y,
        c1x: a.x + dx * 0.32 + nx * bend * 0.55,
        c1y: a.y + dy * 0.32 + ny * bend * 0.55,
        c2x: a.x + dx * 0.68 + nx * bend * 0.55,
        c2y: a.y + dy * 0.68 + ny * bend * 0.55,
        entityReferenceCount: r.entityReferenceCount,
        channelReadCount: r.channelReadCount,
        channelWriteCount: r.channelWriteCount,
        channelCallCount: r.channelCallCount,
        totalCount: r.totalCount,
      });
    }
  }

  return {
    width: safeWidth,
    height: safeHeight,
    totalAssets,
    assetsPerStar,
    nebulae,
    allClusters,
    uncategorized,
    stars,
    arcs: Array.from(pairMap.values()),
  };
}
