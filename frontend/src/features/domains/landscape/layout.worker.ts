import { layoutLandscape } from "./layout";
import type { LandscapeData } from "./types";

self.onmessage = ({ data }: MessageEvent<LandscapeData>) => {
  self.postMessage(layoutLandscape(data.domains, data.assets, data.edges));
};
