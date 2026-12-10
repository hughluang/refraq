export const DOMAIN_FILL_VS = `#version 300 es
precision highp float;

layout(location = 0) in vec2 a_pos;
layout(location = 1) in float a_regionIdx;
layout(location = 2) in vec4 a_color;
layout(location = 3) in float a_baseAlpha;

uniform vec4 u_xform;
uniform sampler2D u_stateTex;
uniform float u_hasActive;

out vec4 v_color;

void main() {
  int idx = int(a_regionIdx + 0.5);
  vec4 st = texelFetch(u_stateTex, ivec2(idx & 1023, idx >> 10), 0);
  float hovered = st.r;
  float isCurrent = st.g;

  float alpha = a_baseAlpha;
  if (u_hasActive > 0.5 && isCurrent < 0.5) {
    alpha *= 0.45;
  }
  if (hovered > 0.5) {
    alpha = min(0.35, alpha * 1.45 + 0.02);
  }
  if (isCurrent > 0.5) {
    alpha = min(0.35, alpha * 1.35 + 0.015);
  }

  v_color = vec4(a_color.rgb, alpha);
  gl_Position = vec4(a_pos.x * u_xform.x + u_xform.z, a_pos.y * u_xform.y + u_xform.w, 0.0, 1.0);
}
`;

export const DOMAIN_FILL_FS = `#version 300 es
precision highp float;

in vec4 v_color;
out vec4 outColor;

void main() {
  outColor = vec4(v_color.rgb * v_color.a, v_color.a);
}
`;

export const DOMAIN_BORDER_VS = `#version 300 es
precision highp float;

layout(location = 0) in vec2 a_pos;
layout(location = 1) in vec2 a_normal;
layout(location = 2) in float a_side;
layout(location = 3) in float a_regionIdx;
layout(location = 4) in vec4 a_color;
layout(location = 5) in float a_baseWidth;
layout(location = 6) in float a_baseAlpha;

uniform vec4 u_xform;
uniform float u_scale;
uniform sampler2D u_stateTex;
uniform vec4 u_activeColor;
uniform float u_hasActive;

out vec4 v_color;
out float v_side;

void main() {
  int idx = int(a_regionIdx + 0.5);
  vec4 st = texelFetch(u_stateTex, ivec2(idx & 1023, idx >> 10), 0);
  float hovered = st.r;
  float isCurrent = st.g;
  float isAncestor = st.b;

  vec3 rgb = a_color.rgb;
  float alpha = a_baseAlpha;
  float width = a_baseWidth;

  if (u_hasActive > 0.5 && isCurrent < 0.5 && isAncestor < 0.5) {
    alpha *= 0.42;
  }
  if (isAncestor > 0.5) {
    rgb = u_activeColor.rgb;
    alpha = 0.56;
    width = 1.75;
  }
  if (isCurrent > 0.5) {
    rgb = u_activeColor.rgb;
    alpha = 0.98;
    width = 2.9;
  } else if (hovered > 0.5) {
    alpha = min(0.92, alpha + 0.28);
    width += 0.6;
  }

  // Add 1px screen-space AA padding
  float padAtlas = 1.0 / max(0.05, u_scale);
  float halfW = width * 0.5 + padAtlas;
  vec2 pos = a_pos + a_normal * (a_side * halfW);
  v_side = a_side * (halfW / max(0.1, width * 0.5));
  v_color = vec4(rgb, alpha);

  gl_Position = vec4(pos.x * u_xform.x + u_xform.z, pos.y * u_xform.y + u_xform.w, 0.0, 1.0);
}
`;

export const DOMAIN_BORDER_FS = `#version 300 es
precision highp float;

in vec4 v_color;
in float v_side;
out vec4 outColor;

void main() {
  float aa = max(0.02, fwidth(v_side));
  float mask = 1.0 - smoothstep(1.0 - aa, 1.0 + aa, abs(v_side));
  float a = v_color.a * mask;
  if (a < 0.002) discard;
  outColor = vec4(v_color.rgb * a, a);
}
`;

export const EDGE_VS = `#version 300 es
precision highp float;

layout(location = 0) in vec2 a_pos;
layout(location = 1) in vec2 a_normal;
layout(location = 2) in float a_side;
layout(location = 3) in float a_t;
layout(location = 4) in float a_edgeIdx;
layout(location = 5) in float a_width;
layout(location = 6) in vec3 a_color;
layout(location = 7) in float a_cross;

uniform vec4 u_xform;
uniform float u_scale;
uniform vec4 u_groundColor;
uniform sampler2D u_stateTex;

out vec4 v_color;
out float v_side;
out float v_t;
out float v_primary;
out float v_phase;

void main() {
  int idx = int(a_edgeIdx + 0.5);
  vec4 st = texelFetch(u_stateTex, ivec2(idx & 1023, idx >> 10), 0);
  float visible = st.r;
  float isPrimary = st.g;
  float isDimmed = st.b;

  float width = a_width;
  float alpha = 0.0;
  vec3 rgb = a_color;

  if (visible < 0.5) {
    alpha = 0.025;
  } else if (isDimmed > 0.5) {
    alpha = 0.032;
  } else if (isPrimary > 0.5) {
    width = 2.35;
    alpha = 0.98;
  } else if (a_cross > 0.5) {
    rgb = mix(rgb, u_groundColor.rgb, 0.12);
    alpha = 0.42;
  } else {
    rgb = mix(rgb, u_groundColor.rgb, 0.18);
    alpha = 0.4;
  }

  float padAtlas = 0.9 / max(0.05, u_scale);
  float halfW = width * 0.5 + padAtlas;
  vec2 pos = a_pos + a_normal * (a_side * halfW);
  v_side = a_side * (halfW / max(0.1, width * 0.5));
  v_t = a_t;
  v_primary = isPrimary;
  v_phase = fract(a_edgeIdx * 0.37);
  v_color = vec4(rgb, alpha);

  gl_Position = vec4(pos.x * u_xform.x + u_xform.z, pos.y * u_xform.y + u_xform.w, 0.0, 1.0);
}
`;

export const EDGE_FS = `#version 300 es
precision highp float;

uniform float u_time;
uniform float u_hasFlow;
uniform vec4 u_activeColor;

in vec4 v_color;
in float v_side;
in float v_t;
in float v_primary;
in float v_phase;

out vec4 outColor;

void main() {
  float aa = max(0.02, fwidth(v_side));
  float mask = 1.0 - smoothstep(1.0 - aa, 1.0 + aa, abs(v_side));
  vec3 rgb = v_color.rgb;
  float a = v_color.a;

  // Focused primary edges stay solid. A long tail and sharp head travel
  // toward increasing v_t, which is source -> target. The head is near-white
  // so it stays readable on the single active-color stroke in both schemes.
  if (u_hasFlow > 0.5 && v_primary > 0.5) {
    float head = fract(v_t - u_time * 0.31 - v_phase);
    float pulse = smoothstep(0.0, 0.22, head) * (1.0 - smoothstep(0.22, 0.27, head));
    vec3 headColor = mix(u_activeColor.rgb, vec3(1.0), 0.88);
    rgb = mix(rgb, headColor, pulse);
    a = mix(0.7, 1.0, pulse);
  }

  a *= mask;
  if (a < 0.002) discard;
  outColor = vec4(rgb * a, a);
}
`;

export const GLYPH_VS = `#version 300 es
precision highp float;

layout(location = 0) in vec2 a_quad;
layout(location = 1) in vec2 i_pos;
layout(location = 2) in float i_radius;
layout(location = 3) in float i_kind;
layout(location = 4) in float i_metric;
layout(location = 5) in float i_cold;
layout(location = 6) in vec4 i_color;
layout(location = 7) in float i_nodeIdx;

uniform vec4 u_xform;
uniform float u_scale;
uniform sampler2D u_stateTex;

out vec2 v_local;
out float v_radius;
out float v_kind;
out float v_metric;
out float v_cold;
out vec4 v_color;
out vec4 v_state;

void main() {
  int idx = int(i_nodeIdx + 0.5);
  vec4 st = texelFetch(u_stateTex, ivec2(idx & 1023, idx >> 10), 0);

  float padAtlas = 2.0 / max(0.05, u_scale);
  float extent = i_radius * (1.0 + 0.42 * i_metric) + 11.0 + padAtlas;
  vec2 local = a_quad * extent;
  vec2 world = i_pos + local;

  v_local = local;
  v_radius = i_radius;
  v_kind = i_kind;
  v_metric = i_metric;
  v_cold = i_cold;
  v_color = i_color;
  v_state = st;

  gl_Position = vec4(world.x * u_xform.x + u_xform.z, world.y * u_xform.y + u_xform.w, 0.0, 1.0);
}
`;

export const GLYPH_FS = `#version 300 es
precision highp float;

uniform vec4 u_groundColor;
uniform vec4 u_activeColor;

in vec2 v_local;
in float v_radius;
in float v_kind;
in float v_metric;
in float v_cold;
in vec4 v_color;
in vec4 v_state;

out vec4 outColor;

float sdCircle(vec2 p, float r) {
  return length(p) - r;
}

float sdDiamond(vec2 p, float r) {
  return (abs(p.x) + abs(p.y)) * 0.70710678 - r * 0.70710678;
}

void blendLayer(inout vec4 dst, vec3 rgb, float alpha) {
  float a = clamp(alpha, 0.0, 1.0);
  dst.rgb = rgb * a + dst.rgb * (1.0 - a);
  dst.a = a + dst.a * (1.0 - a);
}

void main() {
  float visible = v_state.r;
  float isDimmed = v_state.g;
  float isHovered = v_state.b;
  float isSpotlight = v_state.a;

  float opacity = 1.0;
  if (visible < 0.5) {
    opacity = 0.025;
  } else if (isDimmed > 0.5 && isHovered < 0.5) {
    opacity = 0.11;
  } else if (v_cold > 0.5) {
    opacity = 0.42;
  }

  float aa = max(0.05, fwidth(v_local.x));
  vec4 col = vec4(0.0);
  float r = v_radius * (1.0 + 0.42 * v_metric);

  if (v_metric > 0.02) {
    float ringR = r + 3.2 + v_metric * 2.4;
    float halfW = (0.55 + v_metric * 0.9) * 0.5;
    float dRing = abs(sdCircle(v_local, ringR)) - halfW;
    float mask = 1.0 - smoothstep(-aa, aa, dRing);
    blendLayer(col, v_color.rgb, mask * (0.35 + 0.6 * v_metric));
  }

  // Spotlight / active focus ring
  if (isSpotlight > 0.5) {
    float focusR = r + 6.5;
    float dFocus = abs(sdCircle(v_local, focusR)) - 0.9;
    float mask = 1.0 - smoothstep(-aa, aa, dFocus);
    blendLayer(col, u_activeColor.rgb, mask);
  }

  if (v_kind < 0.5) {
    // Entity: double-ring circle
    float outerR = r + 1.4;
    float dOuter = sdCircle(v_local, outerR);
    float outerFill = 1.0 - smoothstep(-aa, aa, dOuter);
    blendLayer(col, u_groundColor.rgb, outerFill);

    float dStroke = abs(dOuter) - 0.45;
    float strokeMask = 1.0 - smoothstep(-aa, aa, dStroke);
    blendLayer(col, v_color.rgb, strokeMask);

    float innerR = max(2.0, r - 1.0);
    float dInner = sdCircle(v_local, innerR);
    float innerMask = 1.0 - smoothstep(-aa, aa, dInner);
    blendLayer(col, v_color.rgb, innerMask);

    float dotR = max(1.2, r * 0.28);
    float dDot = sdCircle(v_local, dotR);
    float dotMask = 1.0 - smoothstep(-aa, aa, dDot);
    blendLayer(col, u_groundColor.rgb, dotMask);
  } else {
    // Channel: diamond
    float outerR = r + 1.8;
    float dOuter = sdDiamond(v_local, outerR);
    float outerFill = 1.0 - smoothstep(-aa, aa, dOuter);
    blendLayer(col, u_groundColor.rgb, outerFill);

    float dStroke = abs(dOuter) - 0.45;
    float strokeMask = 1.0 - smoothstep(-aa, aa, dStroke);
    blendLayer(col, v_color.rgb, strokeMask);

    float innerR = max(2.0, r - 0.8);
    float dInner = sdDiamond(v_local, innerR);
    float innerMask = 1.0 - smoothstep(-aa, aa, dInner);
    blendLayer(col, v_color.rgb, innerMask);
  }

  col *= opacity;
  if (col.a < 0.002) discard;
  outColor = col;
}
`;
