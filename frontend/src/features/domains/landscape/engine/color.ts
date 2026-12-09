import type { AtlasThemeTokens } from "./types";

export type Rgba = [number, number, number, number];

function clamp01(v: number): number {
  return v < 0 ? 0 : v > 1 ? 1 : v;
}

function linearToSrgb(c: number): number {
  const clamped = clamp01(c);
  return clamped <= 0.0031308
    ? 12.92 * clamped
    : 1.055 * Math.pow(clamped, 1 / 2.4) - 0.055;
}

function oklchToRgba(L: number, C: number, hDeg: number, alpha = 1): Rgba {
  const h = (hDeg * Math.PI) / 180;
  const a = C * Math.cos(h);
  const b = C * Math.sin(h);

  const l_ = L + 0.3963377774 * a + 0.2158037573 * b;
  const m_ = L - 0.1055613458 * a - 0.0638541728 * b;
  const s_ = L - 0.0894841775 * a - 1.291485548 * b;

  const l = l_ * l_ * l_;
  const m = m_ * m_ * m_;
  const s = s_ * s_ * s_;

  const r = linearToSrgb(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s);
  const g = linearToSrgb(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s);
  const bl = linearToSrgb(-0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s);
  return [r, g, bl, clamp01(alpha)];
}

let probeCtx: CanvasRenderingContext2D | null | undefined;
function resolveWithCanvas(cssColor: string): Rgba | null {
  if (typeof document === "undefined") return null;
  if (probeCtx === undefined) {
    const c = document.createElement("canvas");
    c.width = 1;
    c.height = 1;
    probeCtx = c.getContext("2d", { willReadFrequently: true });
  }
  if (!probeCtx) return null;
  probeCtx.clearRect(0, 0, 1, 1);
  probeCtx.fillStyle = "rgba(0,0,0,0)";
  probeCtx.fillStyle = cssColor;
  probeCtx.fillRect(0, 0, 1, 1);
  const data = probeCtx.getImageData(0, 0, 1, 1).data;
  return [data[0] / 255, data[1] / 255, data[2] / 255, data[3] / 255];
}

export function parseCssColor(raw: string, fallback: Rgba = [0.5, 0.5, 0.5, 1]): Rgba {
  const s = raw.trim();
  if (!s) return fallback;

  if (s.startsWith("#")) {
    const hex = s.slice(1);
    if (hex.length === 3 || hex.length === 4) {
      const r = parseInt(hex[0] + hex[0], 16) / 255;
      const g = parseInt(hex[1] + hex[1], 16) / 255;
      const b = parseInt(hex[2] + hex[2], 16) / 255;
      const a = hex.length === 4 ? parseInt(hex[3] + hex[3], 16) / 255 : 1;
      return [r, g, b, a];
    }
    if (hex.length === 6 || hex.length === 8) {
      const r = parseInt(hex.slice(0, 2), 16) / 255;
      const g = parseInt(hex.slice(2, 4), 16) / 255;
      const b = parseInt(hex.slice(4, 6), 16) / 255;
      const a = hex.length === 8 ? parseInt(hex.slice(6, 8), 16) / 255 : 1;
      return [r, g, b, a];
    }
  }

  if (s.startsWith("rgb")) {
    const nums = s.match(/[\d.]+%?/g);
    if (nums && nums.length >= 3) {
      const ch = (v: string) => (v.endsWith("%") ? parseFloat(v) / 100 : parseFloat(v) / 255);
      const a = nums[3] !== undefined
        ? (nums[3].endsWith("%") ? parseFloat(nums[3]) / 100 : parseFloat(nums[3]))
        : 1;
      return [clamp01(ch(nums[0])), clamp01(ch(nums[1])), clamp01(ch(nums[2])), clamp01(a)];
    }
  }

  if (s.startsWith("oklch(")) {
    const inner = s.slice(6, -1).trim();
    const [colorPart, alphaPart] = inner.split("/").map(p => p.trim());
    const parts = colorPart.split(/\s+/);
    if (parts.length >= 3) {
      const L = parts[0].endsWith("%") ? parseFloat(parts[0]) / 100 : parseFloat(parts[0]);
      const C = parseFloat(parts[1]);
      const H = parseFloat(parts[2]);
      const alpha = alphaPart
        ? (alphaPart.endsWith("%") ? parseFloat(alphaPart) / 100 : parseFloat(alphaPart))
        : 1;
      if (Number.isFinite(L) && Number.isFinite(C) && Number.isFinite(H)) {
        return oklchToRgba(L, C, H, alpha);
      }
    }
  }

  return resolveWithCanvas(s) ?? fallback;
}

const EDGE_KIND_COLOR = {
  light: {
    write: "#0f766e",
    read: "#0369a1",
    reference: "#4338ca",
    call: "#7e22ce",
  },
  dark: {
    write: "#5eead4",
    read: "#7dd3fc",
    reference: "#c7d2fe",
    call: "#e9d5ff",
  },
} as const;

export function edgeKindColor(
  kind: keyof (typeof EDGE_KIND_COLOR)["light"],
  scheme: "light" | "dark",
): string {
  return EDGE_KIND_COLOR[scheme][kind];
}

export function edgeKindDashed(kind: keyof (typeof EDGE_KIND_COLOR)["light"]): boolean {
  return kind === "reference" || kind === "call";
}

export function readAtlasThemeTokens(rootEl: HTMLElement | null, scheme: "light" | "dark"): AtlasThemeTokens {
  const defaultGround = scheme === "dark" ? "#1a1b1e" : "#ffffff";
  const defaultActive = scheme === "dark" ? "#4dabf7" : "#228be6";
  const defaultRootWash = scheme === "dark" ? 0.11 : 0.085;
  const defaultDomainWash = scheme === "dark" ? 0.08 : 0.065;

  if (!rootEl || typeof getComputedStyle === "undefined") {
    return {
      ground: defaultGround,
      active: defaultActive,
      rootWash: defaultRootWash,
      domainWash: defaultDomainWash,
    };
  }

  const cs = getComputedStyle(rootEl);
  const probeColor = (varExpr: string, fallback: string) => {
    const span = document.createElement("span");
    span.style.color = varExpr;
    span.style.display = "none";
    rootEl.appendChild(span);
    const resolved = getComputedStyle(span).color;
    span.remove();
    return resolved && resolved !== "" ? resolved : fallback;
  };

  const ground = probeColor("var(--atlas-ground)", defaultGround);
  const active = probeColor("var(--atlas-active)", defaultActive);
  const rootWash = parseFloat(cs.getPropertyValue("--atlas-root-wash")) || defaultRootWash;
  const domainWash = parseFloat(cs.getPropertyValue("--atlas-domain-wash")) || defaultDomainWash;

  return { ground, active, rootWash, domainWash };
}
