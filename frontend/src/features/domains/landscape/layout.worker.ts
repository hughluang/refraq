import { layoutAtlas } from "./atlasLayout";
import type { LandscapeData } from "./types";

self.onmessage = ({ data }: MessageEvent<LandscapeData>) => {
  self.postMessage(layoutAtlas(data.domains, data.assets, data.edges));
};
