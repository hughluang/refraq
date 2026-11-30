import {
  ArchiveIcon,
  BriefcaseIcon,
  BuildingIcon,
  CompassIcon,
  FactoryIcon,
  LayersLinkedIcon,
  type moduleIcon,
  PackageIcon,
  ShieldCheckIcon,
  ShoppingCartIcon,
  SitemapIcon,
  TopologyIcon,
  TrendingUpIcon,
  UsersGroupIcon,
  WarehouseIcon,
} from "@/components/icons";

import type {
  DomainTreeNode,
  DomainTreeResponse,
} from "./types";

export type DomainColorTone =
  | "blue"
  | "indigo"
  | "violet"
  | "teal"
  | "cyan"
  | "green"
  | "orange"
  | "yellow"
  | "grape"
  | "gray";

export type DomainVisualIdentity = {
  color: DomainColorTone;
  cssAccentVar: string;
  Icon: ReturnType<typeof moduleIcon>;
  isArchived: boolean;
};

type ArchetypeRule = {
  color: DomainColorTone;
  Icon: ReturnType<typeof moduleIcon>;
  pattern: RegExp;
  isArchived?: boolean;
};

const ARCHETYPE_RULES: readonly ArchetypeRule[] = [
  {
    // Archived / deprecated / legacy / retired
    color: "gray",
    Icon: ArchiveIcon,
    isArchived: true,
    pattern:
      /(?:\b(?:archive|archived|deprecated|legacy|retired)\b|\u5f52\u6863|\u5f03\u7528|\u5e9f\u5f03|\u9000\u5f79)/i,
  },
  {
    // People / org / HR / staff / department / position
    color: "indigo",
    Icon: UsersGroupIcon,
    pattern:
      /(?:\b(?:hr|people|org|organization|staff|team|employee|user)\b|\u7ec4\u7ec7|\u4eba\u5458|\u4eba\u4e8b|\u5458\u5de5|\u4eba\u529b|\u90e8\u95e8|\u804c\u4f4d)/i,
  },
  {
    // Product / material / BOM / PLM / R&D / formula / planning
    color: "violet",
    Icon: PackageIcon,
    pattern:
      /(?:\b(?:product|material|bom|plm|item|rd)\b|\u6599\u54c1|\u7269\u6599|\u4ea7\u54c1|\u7814\u53d1|\u914d\u65b9|\u89c4\u5212)/i,
  },
  {
    // Procurement / supplier / vendor / SCM / sourcing / subcontract / in-transit
    color: "orange",
    Icon: ShoppingCartIcon,
    pattern:
      /(?:\b(?:procurement|purchase|purchasing|supplier|vendor|scm|sourcing)\b|\u91c7\u8d2d|\u4f9b\u5e94\u5546|\u5bfb\u6e90|\u59d4\u5916|\u5728\u9014)/i,
  },
  {
    // Manufacturing / production / factory / plant / MES / APS / workshop / work order
    color: "yellow",
    Icon: FactoryIcon,
    pattern:
      /(?:\b(?:manufacturing|production|factory|plant|mes|aps|capacity)\b|\u751f\u4ea7|\u5236\u9020|\u8f66\u95f4|\u5de5\u5e8f|\u4ea7\u80fd|\u5de5\u5355|\u6392\u7a0b)/i,
  },
  {
    // Logistics / warehouse / inventory / stock / WMS / shipping / delivery
    color: "teal",
    Icon: WarehouseIcon,
    pattern:
      /(?:\b(?:warehouse|inventory|logistics|stock|wms|shipping)\b|\u4ed3\u50a8|\u5e93\u5b58|\u6536\u53d1|\u51fa\u5165\u5e93|\u7269\u6d41|\u914d\u9001|\u53d1\u8fd0)/i,
  },
  {
    // Sales / customer / order / demand / delivery / CRM / marketing
    color: "blue",
    Icon: TrendingUpIcon,
    pattern:
      /(?:\b(?:sales|customer|order|demand|delivery|crm|marketing)\b|\u9500\u552e|\u5ba2\u6237|\u8ba2\u5355|\u9700\u6c42|\u4ea4\u4ed8|\u8425\u9500)/i,
  },
  {
    // Quality / inspection / QA / QMS / compliance
    color: "green",
    Icon: ShieldCheckIcon,
    pattern:
      /(?:\b(?:quality|inspection|qa|qms|compliance)\b|\u8d28\u91cf|\u68c0\u9a8c|\u54c1\u63a7|\u5408\u89c4|\u8d28\u68c0)/i,
  },
  {
    // Supply chain / ISC / coordination / kitting / integration
    color: "cyan",
    Icon: TopologyIcon,
    pattern:
      /(?:\b(?:supply|isc|coordination|kitting)\b|\u4f9b\u5e94\u94fe|\u4f9b\u9700|\u9f50\u5957|\u96c6\u6210)/i,
  },
  {
    // Collaboration / office / project / travel / OA / message / notification
    color: "grape",
    Icon: BriefcaseIcon,
    pattern:
      /(?:\b(?:office|collab|collaboration|project|travel|oa|message|notify|notification)\b|\u529e\u516c|\u534f\u540c|\u98de\u4e66|\u51fa\u5dee|\u884c\u653f|\u6d88\u606f|\u901a\u77e5|\u9879\u76ee)/i,
  },
  {
    // Finance / accounting / billing / cost / tax / settlement
    color: "indigo",
    Icon: BuildingIcon,
    pattern:
      /(?:\b(?:finance|accounting|billing|cost|tax)\b|\u8d22\u52a1|\u7ed3\u7b97|\u6210\u672c|\u5e94\u6536|\u5e94\u4ed8|\u7a0e\u52a1)/i,
  },
  {
    // Foundation / master data / core / base / shared
    color: "blue",
    Icon: LayersLinkedIcon,
    pattern:
      /(?:\b(?:foundation|master|core|base|shared)\b|\u57fa\u7840|\u4e3b\u6570\u636e|\u6838\u5fc3|\u516c\u5171|\u5e95\u5ea7)/i,
  },
];

const FALLBACK_TONES: readonly DomainColorTone[] = [
  "blue",
  "teal",
  "indigo",
  "cyan",
  "violet",
  "orange",
  "grape",
];

function accentVarFor(color: DomainColorTone): string {
  return `var(--mantine-color-${color}-6)`;
}

function matchArchetype(text: string | null | undefined): ArchetypeRule | null {
  if (!text) return null;
  for (const rule of ARCHETYPE_RULES) {
    if (rule.pattern.test(text)) {
      return rule;
    }
  }
  return null;
}

function hashString(value: string): number {
  let hash = 0;
  for (let i = 0; i < value.length; i += 1) {
    hash = (hash * 31 + value.charCodeAt(i)) >>> 0;
  }
  return hash;
}

function fallbackTone(name: string): DomainColorTone {
  const trimmed = name.trim();
  if (trimmed.length === 0) return FALLBACK_TONES[0];
  return FALLBACK_TONES[hashString(trimmed) % FALLBACK_TONES.length];
}

export function resolveDomainVisual(input: {
  name: string;
  description?: string | null;
  pathNames?: readonly string[];
}): DomainVisualIdentity {
  const byName = matchArchetype(input.name);
  if (byName) {
    return {
      color: byName.color,
      cssAccentVar: accentVarFor(byName.color),
      Icon: byName.Icon,
      isArchived: Boolean(byName.isArchived),
    };
  }

  const byDesc = matchArchetype(input.description);
  if (byDesc) {
    return {
      color: byDesc.color,
      cssAccentVar: accentVarFor(byDesc.color),
      Icon: byDesc.Icon,
      isArchived: Boolean(byDesc.isArchived),
    };
  }

  if (input.pathNames && input.pathNames.length > 0) {
    // Check ancestors from nearest parent up to root
    let firstMatchedAncestor: ArchetypeRule | null = null;
    for (let i = input.pathNames.length - 1; i >= 0; i -= 1) {
      const ancestorRule = matchArchetype(input.pathNames[i]);
      if (!ancestorRule) continue;
      if (ancestorRule.isArchived) {
        return {
          color: "gray",
          cssAccentVar: accentVarFor("gray"),
          Icon: ArchiveIcon,
          isArchived: true,
        };
      }
      if (!firstMatchedAncestor) {
        firstMatchedAncestor = ancestorRule;
      }
    }
    if (firstMatchedAncestor) {
      return {
        color: firstMatchedAncestor.color,
        cssAccentVar: accentVarFor(firstMatchedAncestor.color),
        Icon: SitemapIcon,
        isArchived: false,
      };
    }
  }

  const fallbackColor = fallbackTone(input.name);

  return {
    color: fallbackColor,
    cssAccentVar: accentVarFor(fallbackColor),
    Icon: CompassIcon,
    isArchived: false,
  };
}

export type EcosystemStats = {
  totalDomains: number;
  activeRoots: DomainTreeNode[];
  archivedRoots: DomainTreeNode[];
  uncategorizedEntities: number;
  uncategorizedChannels: number;
  totalEntities: number;
  totalChannels: number;
  maxRootVolume: number;
};

function countTreeNodes(nodes: readonly DomainTreeNode[]): number {
  let count = 0;
  for (const node of nodes) {
    count += 1 + countTreeNodes(node.children);
  }
  return count;
}

export function summarizeEcosystemStats(
  tree: DomainTreeResponse,
): EcosystemStats {
  const activeRoots: DomainTreeNode[] = [];
  const archivedRoots: DomainTreeNode[] = [];
  let assignedEntities = 0;
  let assignedChannels = 0;
  let maxRootVolume = 0;

  for (const node of tree.domains) {
    assignedEntities += node.entity_count;
    assignedChannels += node.channel_count;
    const volume = node.entity_count + node.channel_count;
    if (volume > maxRootVolume) {
      maxRootVolume = volume;
    }

    const visual = resolveDomainVisual({
      name: node.name,
      description: node.description,
    });
    if (visual.isArchived) {
      archivedRoots.push(node);
    } else {
      activeRoots.push(node);
    }
  }

  return {
    totalDomains: countTreeNodes(tree.domains),
    activeRoots,
    archivedRoots,
    uncategorizedEntities: tree.uncategorized_entity_count,
    uncategorizedChannels: tree.uncategorized_channel_count,
    totalEntities: assignedEntities + tree.uncategorized_entity_count,
    totalChannels: assignedChannels + tree.uncategorized_channel_count,
    maxRootVolume,
  };
}

export function filterDomainTree(
  nodes: readonly DomainTreeNode[],
  query: string,
): DomainTreeNode[] {
  const normalized = query.trim().toLowerCase();
  if (!normalized) return [...nodes];

  const result: DomainTreeNode[] = [];
  for (const node of nodes) {
    const nameMatch = node.name.toLowerCase().includes(normalized);
    const descMatch = (node.description ?? "").toLowerCase().includes(normalized);
    if (nameMatch || descMatch) {
      result.push(node);
      continue;
    }
    const filteredChildren = filterDomainTree(node.children, normalized);
    if (filteredChildren.length > 0) {
      result.push({
        ...node,
        children: filteredChildren,
      });
    }
  }
  return result;
}

export function humanizeTechnicalText(
  description: string | null | undefined,
): string {
  const raw = (description ?? "").trim();
  if (!raw) return "";

  const firstSentenceMatch = raw.match(/^[^\n.!?\u3002\uff01\uff1f]+/);
  let summary = (firstSentenceMatch?.[0] ?? raw).trim();

  if (summary.length > 140) {
    summary = `${summary.slice(0, 137).trimEnd()}...`;
  }

  return summary;
}

export type DomainStarterPreset = {
  key: string;
  labelKey: string;
  descKey: string;
  color: DomainColorTone;
  Icon: ReturnType<typeof moduleIcon>;
};

export const DOMAIN_STARTER_PRESETS: readonly DomainStarterPreset[] = [
  {
    key: "foundation",
    labelKey: "domains.studio.presetFoundation",
    descKey: "domains.studio.presetFoundationDesc",
    color: "blue",
    Icon: LayersLinkedIcon,
  },
  {
    key: "sales",
    labelKey: "domains.studio.presetSales",
    descKey: "domains.studio.presetSalesDesc",
    color: "blue",
    Icon: TrendingUpIcon,
  },
  {
    key: "manufacturing",
    labelKey: "domains.studio.presetManufacturing",
    descKey: "domains.studio.presetManufacturingDesc",
    color: "yellow",
    Icon: FactoryIcon,
  },
  {
    key: "logistics",
    labelKey: "domains.studio.presetLogistics",
    descKey: "domains.studio.presetLogisticsDesc",
    color: "teal",
    Icon: WarehouseIcon,
  },
  {
    key: "procurement",
    labelKey: "domains.studio.presetProcurement",
    descKey: "domains.studio.presetProcurementDesc",
    color: "orange",
    Icon: ShoppingCartIcon,
  },
  {
    key: "people",
    labelKey: "domains.studio.presetPeople",
    descKey: "domains.studio.presetPeopleDesc",
    color: "indigo",
    Icon: UsersGroupIcon,
  },
];
