import { variation } from "../../variation";
import { parseCssColor, type Rgba } from "../color";
import type { AtlasHighlightInput, AtlasSceneInput, GpuSurface, ViewportTransform } from "../types";
import {
  DOMAIN_BORDER_FS,
  DOMAIN_BORDER_VS,
  DOMAIN_FILL_FS,
  DOMAIN_FILL_VS,
  EDGE_FS,
  EDGE_VS,
  GLYPH_FS,
  GLYPH_VS,
} from "./shaders";
import { buildContourBorderStrip, buildEdgeRibbonBuffer, triangulateContour } from "./tessellate";

const TEX_WIDTH = 1024;

function compileShader(gl: WebGL2RenderingContext, type: number, src: string): WebGLShader {
  const shader = gl.createShader(type);
  if (!shader) throw new Error("Failed to create WebGL shader");
  gl.shaderSource(shader, src);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const info = gl.getShaderInfoLog(shader) ?? "";
    gl.deleteShader(shader);
    throw new Error(`Shader compile error: ${info}`);
  }
  return shader;
}

function createProgram(gl: WebGL2RenderingContext, vsSrc: string, fsSrc: string): WebGLProgram {
  const vs = compileShader(gl, gl.VERTEX_SHADER, vsSrc);
  const fs = compileShader(gl, gl.FRAGMENT_SHADER, fsSrc);
  const prog = gl.createProgram();
  if (!prog) throw new Error("Failed to create WebGL program");
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    const info = gl.getProgramInfoLog(prog) ?? "";
    gl.deleteProgram(prog);
    throw new Error(`Program link error: ${info}`);
  }
  return prog;
}

function createStateTexture(gl: WebGL2RenderingContext): WebGLTexture {
  const tex = gl.createTexture()!;
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  return tex;
}

function uploadStateTexture(
  gl: WebGL2RenderingContext,
  tex: WebGLTexture,
  data: Uint8Array,
  count: number,
): void {
  const rows = Math.max(1, Math.ceil(Math.max(1, count) / TEX_WIDTH));
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, TEX_WIDTH, rows, 0, gl.RGBA, gl.UNSIGNED_BYTE, data);
}

class WebGL2Surface implements GpuSurface {
  readonly isGpu = true;
  private readonly gl: WebGL2RenderingContext;
  private readonly onAvailabilityChange?: (available: boolean) => void;
  private contextLost = false;
  private resourcesReady = false;

  private fillProg!: WebGLProgram;
  private borderProg!: WebGLProgram;
  private edgeProg!: WebGLProgram;
  private glyphProg!: WebGLProgram;

  private fillVao!: WebGLVertexArrayObject;
  private fillVbo!: WebGLBuffer;
  private fillVertCount = 0;

  private borderVao!: WebGLVertexArrayObject;
  private borderVbo!: WebGLBuffer;
  private borderRuns: Array<{ start: number; count: number }> = [];

  private edgeVao!: WebGLVertexArrayObject;
  private edgeVbo!: WebGLBuffer;
  private edgeVertCount = 0;

  private glyphVao!: WebGLVertexArrayObject;
  private glyphQuadVbo!: WebGLBuffer;
  private glyphInstVbo!: WebGLBuffer;
  private glyphCount = 0;

  private regionStateTex!: WebGLTexture;
  private regionStateData = new Uint8Array(TEX_WIDTH * 4);
  private regionCount = 0;

  private edgeStateTex!: WebGLTexture;
  private edgeStateData = new Uint8Array(TEX_WIDTH * 4);
  private edgeCount = 0;

  private nodeStateTex!: WebGLTexture;
  private nodeStateData = new Uint8Array(TEX_WIDTH * 4);
  private nodeCount = 0;

  private groundRgba: Rgba = [1, 1, 1, 1];
  private activeRgba: Rgba = [0.13, 0.55, 0.9, 1];
  private hasActiveNeighborhood = false;
  private lastScene: AtlasSceneInput | null = null;
  private lastHighlight: AtlasHighlightInput | null = null;

  constructor(
    private readonly canvas: HTMLCanvasElement,
    gl: WebGL2RenderingContext,
    onAvailabilityChange?: (available: boolean) => void,
  ) {
    this.gl = gl;
    this.onAvailabilityChange = onAvailabilityChange;
    this.initGlResources();
    this.canvas.addEventListener("webglcontextlost", this.handleContextLost);
    this.canvas.addEventListener("webglcontextrestored", this.handleContextRestored);
  }

  private initGlResources() {
    const gl = this.gl;
    this.fillProg = createProgram(gl, DOMAIN_FILL_VS, DOMAIN_FILL_FS);
    this.borderProg = createProgram(gl, DOMAIN_BORDER_VS, DOMAIN_BORDER_FS);
    this.edgeProg = createProgram(gl, EDGE_VS, EDGE_FS);
    this.glyphProg = createProgram(gl, GLYPH_VS, GLYPH_FS);

    this.fillVao = gl.createVertexArray()!;
    this.fillVbo = gl.createBuffer()!;
    this.setupFillVao();

    this.borderVao = gl.createVertexArray()!;
    this.borderVbo = gl.createBuffer()!;
    this.setupBorderVao();

    this.edgeVao = gl.createVertexArray()!;
    this.edgeVbo = gl.createBuffer()!;
    this.setupEdgeVao();

    this.glyphVao = gl.createVertexArray()!;
    this.glyphQuadVbo = gl.createBuffer()!;
    this.glyphInstVbo = gl.createBuffer()!;
    this.setupGlyphVao();

    this.regionStateTex = createStateTexture(gl);
    this.edgeStateTex = createStateTexture(gl);
    this.nodeStateTex = createStateTexture(gl);
    this.resourcesReady = true;
  }

  private handleContextLost = (e: Event) => {
    e.preventDefault();
    this.contextLost = true;
    this.resourcesReady = false;
    this.fillVertCount = 0;
    this.edgeVertCount = 0;
    this.glyphCount = 0;
    this.borderRuns = [];
    this.onAvailabilityChange?.(false);
  };

  private handleContextRestored = () => {
    try {
      this.initGlResources();
      this.contextLost = false;
      const scene = this.lastScene;
      const highlight = this.lastHighlight;
      if (scene) {
        this.setScene(scene);
        if (highlight) this.setHighlight(highlight, scene);
      }
      this.onAvailabilityChange?.(true);
    } catch {
      this.contextLost = true;
      this.releaseGlResources();
      this.onAvailabilityChange?.(false);
    }
  };

  private releaseGlResources(): void {
    if (!this.resourcesReady) return;
    this.resourcesReady = false;
    const gl = this.gl;
    gl.deleteProgram(this.fillProg);
    gl.deleteProgram(this.borderProg);
    gl.deleteProgram(this.edgeProg);
    gl.deleteProgram(this.glyphProg);
    gl.deleteVertexArray(this.fillVao);
    gl.deleteVertexArray(this.borderVao);
    gl.deleteVertexArray(this.edgeVao);
    gl.deleteVertexArray(this.glyphVao);
    gl.deleteBuffer(this.fillVbo);
    gl.deleteBuffer(this.borderVbo);
    gl.deleteBuffer(this.edgeVbo);
    gl.deleteBuffer(this.glyphQuadVbo);
    gl.deleteBuffer(this.glyphInstVbo);
    gl.deleteTexture(this.regionStateTex);
    gl.deleteTexture(this.edgeStateTex);
    gl.deleteTexture(this.nodeStateTex);
  }

  private setupFillVao() {
    const gl = this.gl;
    gl.bindVertexArray(this.fillVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.fillVbo);
    const stride = 8 * 4;
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, stride, 0);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 1, gl.FLOAT, false, stride, 2 * 4);
    gl.enableVertexAttribArray(2);
    gl.vertexAttribPointer(2, 4, gl.FLOAT, false, stride, 3 * 4);
    gl.enableVertexAttribArray(3);
    gl.vertexAttribPointer(3, 1, gl.FLOAT, false, stride, 7 * 4);
    gl.bindVertexArray(null);
  }

  private setupBorderVao() {
    const gl = this.gl;
    gl.bindVertexArray(this.borderVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.borderVbo);
    const stride = 12 * 4;
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, stride, 0);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 2, gl.FLOAT, false, stride, 2 * 4);
    gl.enableVertexAttribArray(2);
    gl.vertexAttribPointer(2, 1, gl.FLOAT, false, stride, 4 * 4);
    gl.enableVertexAttribArray(3);
    gl.vertexAttribPointer(3, 1, gl.FLOAT, false, stride, 5 * 4);
    gl.enableVertexAttribArray(4);
    gl.vertexAttribPointer(4, 4, gl.FLOAT, false, stride, 6 * 4);
    gl.enableVertexAttribArray(5);
    gl.vertexAttribPointer(5, 1, gl.FLOAT, false, stride, 10 * 4);
    gl.enableVertexAttribArray(6);
    gl.vertexAttribPointer(6, 1, gl.FLOAT, false, stride, 11 * 4);
    gl.bindVertexArray(null);
  }

  private setupEdgeVao() {
    const gl = this.gl;
    gl.bindVertexArray(this.edgeVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.edgeVbo);
    const stride = 12 * 4;
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, stride, 0);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 2, gl.FLOAT, false, stride, 2 * 4);
    gl.enableVertexAttribArray(2);
    gl.vertexAttribPointer(2, 1, gl.FLOAT, false, stride, 4 * 4);
    gl.enableVertexAttribArray(3);
    gl.vertexAttribPointer(3, 1, gl.FLOAT, false, stride, 5 * 4);
    gl.enableVertexAttribArray(4);
    gl.vertexAttribPointer(4, 1, gl.FLOAT, false, stride, 6 * 4);
    gl.enableVertexAttribArray(5);
    gl.vertexAttribPointer(5, 1, gl.FLOAT, false, stride, 7 * 4);
    gl.enableVertexAttribArray(6);
    gl.vertexAttribPointer(6, 3, gl.FLOAT, false, stride, 8 * 4);
    gl.enableVertexAttribArray(7);
    gl.vertexAttribPointer(7, 1, gl.FLOAT, false, stride, 11 * 4);
    gl.bindVertexArray(null);
  }

  private setupGlyphVao() {
    const gl = this.gl;
    gl.bindVertexArray(this.glyphVao);

    gl.bindBuffer(gl.ARRAY_BUFFER, this.glyphQuadVbo);
    gl.bufferData(
      gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]),
      gl.STATIC_DRAW,
    );
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

    gl.bindBuffer(gl.ARRAY_BUFFER, this.glyphInstVbo);
    const stride = 11 * 4;
    const attrs: Array<[number, number, number]> = [
      [1, 2, 0],
      [2, 1, 2 * 4],
      [3, 1, 3 * 4],
      [4, 1, 4 * 4],
      [5, 1, 5 * 4],
      [6, 4, 6 * 4],
      [7, 1, 10 * 4],
    ];
    for (const [loc, size, offset] of attrs) {
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride, offset);
      gl.vertexAttribDivisor(loc, 1);
    }
    gl.bindVertexArray(null);
  }

  setScene(scene: AtlasSceneInput): void {
    this.lastScene = scene;
    if (this.contextLost) return;
    const gl = this.gl;

    this.groundRgba = parseCssColor(scene.themeTokens.ground, [1, 1, 1, 1]);
    this.activeRgba = parseCssColor(scene.themeTokens.active, [0.13, 0.55, 0.9, 1]);

    // 1. Domain fills + borders
    const regions = scene.layout.regions;
    this.regionCount = regions.length;
    const fillFloats: number[] = [];
    const borderFloats: number[] = [];
    this.borderRuns = [];
    let borderCursor = 0;

    for (let ri = 0; ri < regions.length; ri++) {
      const reg = regions[ri];
      if (reg.contour.length < 3) continue;
      const palette = scene.palettes.get(reg.rootId) ?? scene.palettes.get(null)!;
      const rgba = parseCssColor(palette.field);
      const baseFillAlpha = reg.depth === 0 ? scene.themeTokens.rootWash : scene.themeTokens.domainWash;
      const baseBorderWidth = reg.depth === 0 ? 1.25 : 1.0;
      const baseBorderAlpha = reg.depth === 0 ? 0.38 : 0.48;

      const tris = triangulateContour(reg.contour);
      for (const idx of tris) {
        const pt = reg.contour[idx];
        fillFloats.push(pt.x, pt.y, ri, rgba[0], rgba[1], rgba[2], rgba[3], baseFillAlpha);
      }

      const strip = buildContourBorderStrip(reg.contour);
      for (let v = 0; v < strip.vertexCount; v++) {
        const o = v * 5;
        borderFloats.push(
          strip.floats[o],
          strip.floats[o + 1],
          strip.floats[o + 2],
          strip.floats[o + 3],
          strip.floats[o + 4],
          ri,
          rgba[0],
          rgba[1],
          rgba[2],
          rgba[3],
          baseBorderWidth,
          baseBorderAlpha,
        );
      }
      this.borderRuns.push({ start: borderCursor, count: strip.vertexCount });
      borderCursor += strip.vertexCount;
    }

    gl.bindBuffer(gl.ARRAY_BUFFER, this.fillVbo);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(fillFloats), gl.STATIC_DRAW);
    this.fillVertCount = fillFloats.length / 8;

    gl.bindBuffer(gl.ARRAY_BUFFER, this.borderVbo);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(borderFloats), gl.STATIC_DRAW);

    // 2. Bezier edge ribbons
    this.edgeCount = scene.edges.length;
    const edgeColors = scene.edges.map(item => parseCssColor(item.stroke));
    const edgeMesh = buildEdgeRibbonBuffer(scene.edges, edgeColors);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.edgeVbo);
    gl.bufferData(gl.ARRAY_BUFFER, edgeMesh.floats, gl.STATIC_DRAW);
    this.edgeVertCount = edgeMesh.vertexCount;

    // 3. Instanced SDF glyphs
    this.nodeCount = scene.assets.length;
    const glyphData = new Float32Array(scene.assets.length * 11);
    let gPtr = 0;
    let validGlyphs = 0;

    for (let ni = 0; ni < scene.assets.length; ni++) {
      const asset = scene.assets[ni];
      const pos = scene.layout.points.get(asset.id);
      const glyph = scene.layout.glyphs.get(asset.id);
      if (!pos || !glyph) continue;
      const rootId = scene.layout.assetRootDomain.get(asset.id) ?? null;
      const palette = scene.palettes.get(rootId) ?? scene.palettes.get(null)!;
      const rgba = parseCssColor(palette.tones[Math.floor(variation(asset.id, "tint") * 5)]);
      const lens = scene.lensMetrics.get(asset.id);

      glyphData[gPtr++] = pos.x;
      glyphData[gPtr++] = pos.y;
      glyphData[gPtr++] = glyph.symbolRadius;
      glyphData[gPtr++] = asset.kind === "entity" ? 0 : 1;
      glyphData[gPtr++] = lens?.metric ?? 0;
      glyphData[gPtr++] = lens?.cold ? 1 : 0;
      glyphData[gPtr++] = rgba[0];
      glyphData[gPtr++] = rgba[1];
      glyphData[gPtr++] = rgba[2];
      glyphData[gPtr++] = rgba[3];
      glyphData[gPtr++] = ni;
      validGlyphs++;
    }
    this.glyphCount = validGlyphs;
    gl.bindBuffer(gl.ARRAY_BUFFER, this.glyphInstVbo);
    gl.bufferData(gl.ARRAY_BUFFER, glyphData.subarray(0, gPtr), gl.STATIC_DRAW);

    // Ensure state buffers are sized & initialized
    this.ensureStateBuffers();
    uploadStateTexture(gl, this.regionStateTex, this.regionStateData, this.regionCount);
    uploadStateTexture(gl, this.edgeStateTex, this.edgeStateData, this.edgeCount);
    uploadStateTexture(gl, this.nodeStateTex, this.nodeStateData, this.nodeCount);
  }

  private ensureStateBuffers() {
    const sizeFor = (count: number) => Math.max(1, Math.ceil(Math.max(1, count) / TEX_WIDTH)) * TEX_WIDTH * 4;
    if (this.regionStateData.length < sizeFor(this.regionCount)) {
      this.regionStateData = new Uint8Array(sizeFor(this.regionCount));
    }
    if (this.edgeStateData.length < sizeFor(this.edgeCount)) {
      this.edgeStateData = new Uint8Array(sizeFor(this.edgeCount));
    }
    if (this.nodeStateData.length < sizeFor(this.nodeCount)) {
      this.nodeStateData = new Uint8Array(sizeFor(this.nodeCount));
    }
    // Default visible = 255
    this.regionStateData.fill(0);
    for (let i = 0; i < this.edgeCount; i++) {
      const o = i * 4;
      this.edgeStateData[o] = 255;
      this.edgeStateData[o + 1] = 0;
      this.edgeStateData[o + 2] = 0;
      this.edgeStateData[o + 3] = 0;
    }
    for (let i = 0; i < this.nodeCount; i++) {
      const o = i * 4;
      this.nodeStateData[o] = 255;
      this.nodeStateData[o + 1] = 0;
      this.nodeStateData[o + 2] = 0;
      this.nodeStateData[o + 3] = 0;
    }
  }

  setHighlight(highlight: AtlasHighlightInput, scene: AtlasSceneInput): void {
    this.lastHighlight = highlight;
    if (this.contextLost) return;
    const gl = this.gl;
    this.ensureStateBuffers();
    this.hasActiveNeighborhood = highlight.hasActiveNeighborhood;

    const regions = scene.layout.regions;
    for (let ri = 0; ri < regions.length; ri++) {
      const reg = regions[ri];
      const key = reg.id ?? "__uncategorized__";
      const o = ri * 4;
      this.regionStateData[o] = highlight.hoveredDomainKey === key ? 255 : 0;
      this.regionStateData[o + 1] = reg.id !== null && reg.id === highlight.currentDomainId ? 255 : 0;
      this.regionStateData[o + 2] = reg.id !== null && highlight.ancestorDomainIds.has(reg.id) ? 255 : 0;
      this.regionStateData[o + 3] = 0;
    }
    uploadStateTexture(gl, this.regionStateTex, this.regionStateData, this.regionCount);

    for (let ei = 0; ei < scene.edges.length; ei++) {
      const edgeId = scene.edges[ei].edge.id;
      const visible = !highlight.visibleEdgeIds || highlight.visibleEdgeIds.has(edgeId);
      const isPrimary = Boolean(highlight.primaryEdgeIds?.has(edgeId));
      const isDimmed = highlight.hasActiveNeighborhood && visible && !isPrimary;
      const o = ei * 4;
      this.edgeStateData[o] = visible ? 255 : 0;
      this.edgeStateData[o + 1] = isPrimary ? 255 : 0;
      this.edgeStateData[o + 2] = isDimmed ? 255 : 0;
      this.edgeStateData[o + 3] = 0;
    }
    uploadStateTexture(gl, this.edgeStateTex, this.edgeStateData, this.edgeCount);

    for (let ni = 0; ni < scene.assets.length; ni++) {
      const id = scene.assets[ni].id;
      const visible = !highlight.visibleAssetIds || highlight.visibleAssetIds.has(id);
      const lit = highlight.litAssetIds ? highlight.litAssetIds.has(id) : true;
      const isDimmed = highlight.hasActiveNeighborhood && visible && !lit;
      const isHovered = highlight.hoveredAssetId === id;
      const isSpotlight = highlight.spotlightAssetId === id;
      const o = ni * 4;
      this.nodeStateData[o] = visible ? 255 : 0;
      this.nodeStateData[o + 1] = isDimmed ? 255 : 0;
      this.nodeStateData[o + 2] = isHovered ? 255 : 0;
      this.nodeStateData[o + 3] = isSpotlight ? 255 : 0;
    }
    uploadStateTexture(gl, this.nodeStateTex, this.nodeStateData, this.nodeCount);
  }

  resize(width: number, height: number, dpr: number): void {
    const pw = Math.max(1, Math.round(width * dpr));
    const ph = Math.max(1, Math.round(height * dpr));
    if (this.canvas.width !== pw || this.canvas.height !== ph) {
      this.canvas.width = pw;
      this.canvas.height = ph;
    }
  }

  draw(transform: ViewportTransform, timeSec: number, hasActiveFlow: boolean): void {
    if (this.contextLost) return;
    const gl = this.gl;
    const pw = this.canvas.width || 1;
    const ph = this.canvas.height || 1;

    gl.viewport(0, 0, pw, ph);
    gl.clearColor(this.groundRgba[0], this.groundRgba[1], this.groundRgba[2], 1);
    gl.clear(gl.COLOR_BUFFER_BIT);

    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);

    const vw = transform.viewportW || 1;
    const vh = transform.viewportH || 1;
    const xform0 = (2 * transform.scale) / vw;
    const xform1 = (-2 * transform.scale) / vh;
    const xform2 = (2 * transform.panX) / vw - 1;
    const xform3 = 1 - (2 * transform.panY) / vh;
    const activeFloat = this.hasActiveNeighborhood ? 1 : 0;

    // 1. Domain fills
    if (this.fillVertCount > 0) {
      gl.useProgram(this.fillProg);
      gl.uniform4f(gl.getUniformLocation(this.fillProg, "u_xform"), xform0, xform1, xform2, xform3);
      gl.uniform1f(gl.getUniformLocation(this.fillProg, "u_hasActive"), activeFloat);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.regionStateTex);
      gl.uniform1i(gl.getUniformLocation(this.fillProg, "u_stateTex"), 0);
      gl.bindVertexArray(this.fillVao);
      gl.drawArrays(gl.TRIANGLES, 0, this.fillVertCount);
    }

    // 2. Domain borders
    if (this.borderRuns.length > 0) {
      gl.useProgram(this.borderProg);
      gl.uniform4f(gl.getUniformLocation(this.borderProg, "u_xform"), xform0, xform1, xform2, xform3);
      gl.uniform1f(gl.getUniformLocation(this.borderProg, "u_scale"), transform.scale);
      gl.uniform1f(gl.getUniformLocation(this.borderProg, "u_hasActive"), activeFloat);
      gl.uniform4fv(gl.getUniformLocation(this.borderProg, "u_activeColor"), this.activeRgba);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.regionStateTex);
      gl.uniform1i(gl.getUniformLocation(this.borderProg, "u_stateTex"), 0);
      gl.bindVertexArray(this.borderVao);
      for (const run of this.borderRuns) {
        gl.drawArrays(gl.TRIANGLE_STRIP, run.start, run.count);
      }
    }

    // 3. Bezier edges & flow pulses
    if (this.edgeVertCount > 0) {
      gl.useProgram(this.edgeProg);
      gl.uniform4f(gl.getUniformLocation(this.edgeProg, "u_xform"), xform0, xform1, xform2, xform3);
      gl.uniform1f(gl.getUniformLocation(this.edgeProg, "u_scale"), transform.scale);
      gl.uniform1f(gl.getUniformLocation(this.edgeProg, "u_time"), timeSec);
      gl.uniform1f(gl.getUniformLocation(this.edgeProg, "u_hasFlow"), hasActiveFlow ? 1 : 0);
      gl.uniform4fv(gl.getUniformLocation(this.edgeProg, "u_groundColor"), this.groundRgba);
      gl.uniform4fv(gl.getUniformLocation(this.edgeProg, "u_activeColor"), this.activeRgba);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.edgeStateTex);
      gl.uniform1i(gl.getUniformLocation(this.edgeProg, "u_stateTex"), 0);
      gl.bindVertexArray(this.edgeVao);
      gl.drawArrays(gl.TRIANGLES, 0, this.edgeVertCount);
    }

    // 4. Instanced SDF glyphs
    if (this.glyphCount > 0) {
      gl.useProgram(this.glyphProg);
      gl.uniform4f(gl.getUniformLocation(this.glyphProg, "u_xform"), xform0, xform1, xform2, xform3);
      gl.uniform1f(gl.getUniformLocation(this.glyphProg, "u_scale"), transform.scale);
      gl.uniform4fv(gl.getUniformLocation(this.glyphProg, "u_groundColor"), this.groundRgba);
      gl.uniform4fv(gl.getUniformLocation(this.glyphProg, "u_activeColor"), this.activeRgba);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.nodeStateTex);
      gl.uniform1i(gl.getUniformLocation(this.glyphProg, "u_stateTex"), 0);
      gl.bindVertexArray(this.glyphVao);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, this.glyphCount);
    }

    gl.bindVertexArray(null);
  }

  dispose(): void {
    this.canvas.removeEventListener("webglcontextlost", this.handleContextLost);
    this.canvas.removeEventListener("webglcontextrestored", this.handleContextRestored);
    this.releaseGlResources();
  }
}

export function createWebGL2Surface(
  canvas: HTMLCanvasElement,
  onAvailabilityChange?: (available: boolean) => void,
): GpuSurface | null {
  try {
    const gl = canvas.getContext("webgl2", {
      alpha: false,
      antialias: true,
      premultipliedAlpha: true,
      powerPreference: "high-performance",
    });
    if (!gl) return null;
    return new WebGL2Surface(canvas, gl, onAvailabilityChange);
  } catch {
    return null;
  }
}
