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

function clampedOklch(lightness: number, chroma: number, hue: number) {
  let c = chroma;
  while (c > 0.001 && !inGamut(lightness, c, hue)) c *= 0.87;
  return `oklch(${lightness.toFixed(7)} ${c.toFixed(7)} ${hue.toFixed(3)})`;
}

export type RootAtlasPalette = {
  hue: number;
  field: string;
  ink: string;
  tones: string[];
};

export function buildRootAtlasPalettes(
  domains: Domain[],
  scheme: "light" | "dark",
): Map<string | null, RootAtlasPalette> {
  const roots = domains
    .filter(d => d.parentId === null)
    .sort((a, b) => a.id.localeCompare(b.id, "en"));

  const palettes = new Map<string | null, RootAtlasPalette>();
  palettes.set(null, {
    hue: 210,
    field: scheme === "light" ? "#868e96" : "#909296",
    ink: scheme === "light" ? "#495057" : "#c1c2c5",
    tones: scheme === "light"
      ? ["#495057", "#5c646d", "#868e96", "#343a40", "#6c757d"]
      : ["#a6a7ab", "#c1c2c5", "#909296", "#d5d7e0", "#82858a"],
  });

  const hues: number[] = [];
  for (const root of roots) {
    const seed = phase(root.id);
    let hue = seed * 360;
    let bestDistance = -1;
    for (let candidate = 0; candidate < 48; candidate++) {
      const next = ((seed + candidate * 0.61803398875) % 1) * 360;
      let separation = 180;
      for (const assigned of hues) {
        const difference = Math.abs(next - assigned);
        separation = Math.min(separation, difference, 360 - difference);
      }
      if (separation > bestDistance) {
        bestDistance = separation;
        hue = next;
      }
      if (!hues.length) break;
    }
    hues.push(hue);

    const field = scheme === "light"
      ? clampedOklch(0.60, 0.085, hue)
      : clampedOklch(0.68, 0.09, hue);
    const ink = scheme === "light"
      ? clampedOklch(0.38, 0.11, hue)
      : clampedOklch(0.84, 0.095, hue);
    const tones = Array.from({ length: 5 }, (_, i) => {
      const l = scheme === "light" ? 0.45 + i * 0.04 : 0.66 + i * 0.035;
      const c = scheme === "light" ? 0.125 : 0.11;
      const h = (hue + (i - 2) * 7 + 360) % 360;
      return clampedOklch(l, c, h);
    });
    palettes.set(root.id, { hue, field, ink, tones });
  }
  return palettes;
}
