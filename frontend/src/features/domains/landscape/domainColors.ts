import type { Domain } from "./types";

function phase(id: string) {
  let hash = 2166136261;
  for (const character of id) hash = Math.imul(hash ^ character.codePointAt(0)!, 16777619);
  hash ^= hash >>> 16;
  return (hash >>> 0) / 4294967296;
}

function inGamut(lightness: number, chroma: number, hue: number) {
  const angle = hue * Math.PI / 180;
  const a = chroma * Math.cos(angle), b = chroma * Math.sin(angle);
  const l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (lightness - 0.0894841775 * a - 1.291485548 * b) ** 3;
  const red = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s;
  const green = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s;
  const blue = -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s;
  return Math.min(red, green, blue) >= 0 && Math.max(red, green, blue) <= 1;
}

function shade(hue: number, depth: number, scheme: "light" | "dark") {
  // Reserve part of the lightness range for every further generation.
  // A rational curve keeps deep branches distinct without a depth cutoff.
  const progress = depth / (depth + 3);
  const lightness = scheme === "light" ? 0.94 - 0.22 * progress : 0.42 - 0.16 * progress;
  let chroma = scheme === "light" ? 0.045 + 0.055 * progress : 0.065 + 0.035 * progress;
  while (!inGamut(lightness, chroma, hue)) chroma *= 0.87;
  return `oklch(${lightness.toFixed(7)} ${chroma.toFixed(7)} ${hue.toFixed(3)})`;
}

export function domainColors(domains: Domain[], scheme: "light" | "dark"): Map<string | null, string> {
  const children = new Map<string | null, Domain[]>();
  for (const domain of domains) {
    const siblings = children.get(domain.parentId) ?? [];
    siblings.push(domain);
    children.set(domain.parentId, siblings);
  }
  for (const siblings of children.values()) siblings.sort((a, b) => a.id.localeCompare(b.id, "en"));

  const colors = new Map<string | null, string>([[null,
    scheme === "light" ? "oklch(0.91 0.008 250)" : "oklch(0.34 0.008 250)",
  ]]);
  const hues: number[] = [];
  for (const root of children.get(null) ?? []) {
    const seed = phase(root.id);
    let hue = seed * 360, bestDistance = -1;
    // Generate new root families as needed, choosing the most separated hue
    // from a deterministic candidate sequence instead of cycling a palette.
    for (let candidate = 0; candidate < 48; candidate++) {
      const next = ((seed + candidate * 0.61803398875) % 1) * 360;
      let separation = 180;
      for (const assigned of hues) {
        const difference = Math.abs(next - assigned);
        separation = Math.min(separation, difference, 360 - difference);
      }
      if (separation > bestDistance) { bestDistance = separation; hue = next; }
      if (!hues.length) break;
    }
    hues.push(hue);
    const queue = [{ domain: root, depth: 0 }];
    for (let cursor = 0; cursor < queue.length; cursor++) {
      const { domain, depth } = queue[cursor];
      colors.set(domain.id, shade(hue, depth, scheme));
      for (const child of children.get(domain.id) ?? []) queue.push({ domain: child, depth: depth + 1 });
    }
  }
  return colors;
}
