/**
 * Glow: draw the graph as light that adds up.
 *
 * Drawn the ordinary way, nodes cover each other, so past a few hundred
 * thousand a dense region is a flat carpet and only the topmost dots count.
 * Here every node and edge adds light to a floating-point buffer, and one tone
 * curve maps the sum to the screen. Density becomes brightness, however many
 * nodes land on a pixel.
 *
 * Color sets hue and never brightness: every color is scaled to the same total
 * light first, so a red node and a blue one add the same amount and a vivid
 * category cannot look more common than it is.
 *
 * Three parts: node and edge layers whose shaders emit light, an effect that
 * draws only those layers into the buffer, and a layer that tone-maps the
 * buffer onto the canvas, under labels and overlays.
 *
 * Nodes are cheap and edges are not: three million lines take about 100 ms a
 * frame on a laptop. So edges are dealt into exposures of ``EXPOSURE_EDGES``,
 * each an even sample of all of them. A moving camera gets one exposure,
 * scaled up to the light of the whole set. A camera at rest adds one more each
 * frame until every edge is in, and then the buffer is kept: hover, labels and
 * overlays redraw over it without drawing the graph again.
 */

import {
  COORDINATE_SYSTEM,
  _LayersPass as LayersPass,
  Layer,
  type Effect,
  type LayerContext,
  type LayersPassRenderOptions,
} from "@deck.gl/core";
import { LineLayer, ScatterplotLayer } from "@deck.gl/layers";
import { Model } from "@luma.gl/engine";
import type { ViewportBounds } from "./bounds.ts";
import { clippedLength } from "./edgeView.ts";
import { binaryLayerData, EDGE_LAYER_ID, edgeLayerData, NODE_RADIUS_MAX_PX } from "./layers.ts";
import { gatherEdges, type GpuGraphScene, type SceneEdges } from "./scene.ts";

export const GLOW_LAYER_ID = "network-binary-gpu-glow";
const GLOW_PASS = "gpu-graph-glow";

/** Edges drawn per frame. */
export const EXPOSURE_EDGES = 150_000;

/** Edges looked at to judge how crowded a view is. */
const CROWDING_SAMPLE = 20_000;

/** Coverage (pixels of line per pixel of canvas) up to which long edges keep
 *  ``CLEAR_FADE`` of their light. Past it they keep less, in proportion. */
const CLEAR_COVERAGE = 0.1;

/** The share of its light a long edge keeps in a clear view: plain to see,
 *  and still dimmer than the nodes and labels it passes. */
const CLEAR_FADE = 0.3;

/** Softer than ordinary labels, which would be the brightest thing on
 *  screen. */
export const GLOW_LABEL_COLOR: [number, number, number, number] = [255, 255, 255, 150];

/** Smallest radius of a node's soft disc. Smaller than an ordinary node's
 *  floor: light adds up, so small dots stay visible where they are many. */
const GLOW_NODE_RADIUS_MIN_PX = 1.6;

const ADD_LIGHT = {
  depthWriteEnabled: false,
  depthCompare: "always",
  blend: true,
  blendColorOperation: "add",
  blendColorSrcFactor: "src-alpha",
  blendColorDstFactor: "one",
  blendAlphaOperation: "add",
  blendAlphaSrcFactor: "one",
  blendAlphaDstFactor: "one",
} as const;

/** The same total light for every hue. Black has no hue and adds none. */
const HUE_LIGHT = `\
vec3 glow_hue(vec3 srgb) {
  vec3 light = pow(srgb, vec3(2.2));
  return light / max(light.r + light.g + light.b, 1e-4);
}
`;

class GlowNodeLayer extends ScatterplotLayer {
  static override layerName = "GlowNodeLayer";

  override getShaders() {
    return {
      ...super.getShaders(),
      inject: {
        "fs:#decl": HUE_LIGHT,
        // A soft disc: full light at the center, none at the rim.
        "fs:DECKGL_FILTER_COLOR": `\
color.rgb = glow_hue(color.rgb);
color.a *= exp(-4.5 * dot(geometry.uv, geometry.uv));
`,
      },
    };
  }
}

const GLOW_EDGE_UNIFORMS = {
  name: "glowEdge",
  vs: "layout(std140) uniform glowEdgeUniforms { float leastFade; } glowEdge;\n",
  uniformTypes: { leastFade: "f32" },
} as const;

class GlowEdgeLayer extends LineLayer<unknown, { exposure: number; effect: GlowEffect }> {
  static override layerName = "GlowEdgeLayer";

  override getShaders() {
    const shaders = super.getShaders();
    return {
      ...shaders,
      modules: [...shaders.modules, GLOW_EDGE_UNIFORMS],
      inject: {
        // A line's light thins as it gets longer on screen, so a crowd of
        // long lines does not outshine the nodes they cross. ``leastFade``
        // ends that where there is no crowd: up close every line is long.
        "vs:#main-end": `\
float glowLength = length((target.xy - source.xy) * project.viewportSize * 0.5);
vColor.a *= max(pow(1.0 + glowLength / 20.0, -0.8), glowEdge.leastFade);
`,
        "fs:#decl": HUE_LIGHT,
        "fs:DECKGL_FILTER_COLOR": `\
color.rgb = glow_hue(color.rgb);
color.a *= exp(-3.0 * geometry.uv.y * geometry.uv.y);
`,
      },
    };
  }

  override draw(options: { uniforms: unknown }): void {
    this.state.model?.shaderInputs.setProps({ glowEdge: { leastFade: this.props.effect.leastFade } });
    super.draw(options);
  }
}

/** The least share of its light a long edge keeps in a view of ``bounds`` at
 *  ``pixelsPerUnit``: ``CLEAR_FADE`` while the lines on screen are few,
 *  almost none where they cover each other many times over. */
export function leastEdgeFade(scene: SceneEdges, bounds: ViewportBounds, pixelsPerUnit: number): number {
  const { edgeSourcePositions: source, edgeTargetPositions: target, edgeWidths } = scene;
  const step = Math.max(1, Math.ceil(edgeWidths.length / CROWDING_SAMPLE));
  let ink = 0;
  for (let edge = 0; edge < edgeWidths.length; edge += step) {
    const at = edge * 3;
    ink += clippedLength(source[at], source[at + 1], target[at], target[at + 1], bounds) * edgeWidths[edge];
  }
  const area = (bounds.maxX - bounds.minX) * (bounds.maxY - bounds.minY) * pixelsPerUnit;
  const coverage = (ink * step) / area;
  return CLEAR_FADE * Math.min(1, CLEAR_COVERAGE / coverage);
}

/** How many exposures a scene's edges are dealt into. */
export function exposureCount(scene: SceneEdges): number {
  return Math.max(1, Math.ceil(scene.edgeWidths.length / EXPOSURE_EDGES));
}

/** Edges ``exposure``, ``exposure + count``, ``exposure + 2 * count`` and so
 *  on: with edges in order of importance, an even sample of every kind. */
export function edgeExposure(scene: SceneEdges, exposure: number, count: number): SceneEdges {
  const length = Math.max(0, Math.ceil((scene.edgeWidths.length - exposure) / count));
  return gatherEdges(scene, Uint32Array.from({ length }, (_, at) => exposure + at * count));
}

/** The scene's nodes, giving ``1 / exposures`` of their light: they are drawn
 *  again in every exposure. */
function createGlowNodeLayer(scene: GpuGraphScene, exposures: number) {
  return new GlowNodeLayer({
    id: "network-binary-gpu-glow-nodes",
    data: binaryLayerData({
      length: scene.nodeCount,
      attributes: {
        getPosition: { value: scene.nodePositions, size: 3 },
        getRadius: { value: scene.nodeRadii, size: 1 },
        getFillColor: { value: scene.nodeFillColors, size: 4 },
      },
    }),
    coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
    // deck.gl applies a 2.2 gamma to opacity. Light is linear.
    opacity: (1 / exposures) ** 2.2,
    radiusUnits: "common",
    radiusMinPixels: GLOW_NODE_RADIUS_MIN_PX,
    radiusMaxPixels: NODE_RADIUS_MAX_PX,
    filled: true,
    stroked: false,
    pickable: true,
    parameters: ADD_LIGHT,
  });
}

/** One exposure of the scene's edges. */
function createGlowEdgeLayer(scene: GpuGraphScene, exposure: number, effect: GlowEffect) {
  return new GlowEdgeLayer({
    id: `${EDGE_LAYER_ID}-${exposure}`,
    exposure,
    effect,
    data: edgeLayerData(edgeExposure(scene, exposure, effect.exposures)),
    coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
    widthUnits: "pixels",
    pickable: false,
    parameters: ADD_LIGHT,
  });
}

function emitsLight(layer: Layer): boolean {
  return layer instanceof GlowNodeLayer || layer instanceof GlowEdgeLayer;
}

/** Deck's layer filter for a canvas with glow: the light layers go to the
 *  light buffer and to picking, never straight to the screen. */
export function glowLayerFilter({
  layer,
  isPicking,
  renderPass,
}: {
  layer: Layer;
  isPicking: boolean;
  renderPass: string;
}): boolean {
  return isPicking || emitsLight(layer) === (renderPass === GLOW_PASS);
}

type Device = LayerContext["device"];
type Texture = ReturnType<Device["createTexture"]>;
type Framebuffer = ReturnType<Device["createFramebuffer"]>;

/** Draws the light layers into a half-float buffer, one exposure a frame. */
export class GlowEffect implements Effect {
  readonly id = "gpu-graph-glow";
  readonly props = null;
  private pass: LayersPass | null = null;
  private target: { light: Texture; framebuffer: Framebuffer } | null = null;
  /** Zero until there is a scene to draw. */
  exposures = 0;
  /** Exposures in the buffer now, and the camera they were drawn for. */
  private exposed = 0;
  private camera: readonly number[] = [];
  private scene: SceneEdges | null = null;
  /** See ``leastEdgeFade``, for the scene and camera being drawn. */
  leastFade = 0;

  get light(): Texture | null {
    return this.target?.light ?? null;
  }

  /** What the buffer is multiplied by to stand for every exposure. */
  get gain(): number {
    return this.exposures / Math.max(1, this.exposed);
  }

  /** True until every exposure is in the buffer: draw another frame. */
  get isDeveloping(): boolean {
    return this.exposed < this.exposures;
  }

  /** Start over, for a new scene. */
  restart(scene: SceneEdges): void {
    this.scene = scene;
    this.exposures = exposureCount(scene);
    this.exposed = 0;
  }

  setup({ device }: { device: Device }): void {
    this.pass = new LayersPass(device, { id: GLOW_PASS });
  }

  preRender(options: LayersPassRenderOptions): void {
    if (!this.pass || options.isPicking) return;
    const canvas = options.canvasContext ?? this.pass.device.canvasContext;
    if (!canvas) return;
    const [width, height] = canvas.getDrawingBufferSize();
    const { light, framebuffer } = this.resize(this.pass.device, width, height);
    const camera = options.viewports.flatMap((viewport) => [...viewport.viewProjectionMatrix]);
    if (camera.length !== this.camera.length || camera.some((value, index) => value !== this.camera[index])) {
      this.camera = camera;
      this.exposed = 0;
    }
    const exposure = this.exposed;
    const isNext = (layer: Layer) => layer instanceof GlowEdgeLayer && layer.props.exposure === exposure;
    if (!this.isDeveloping || !options.layers.some(isNext)) return;
    if (exposure === 0 && this.scene) {
      const [viewport] = options.viewports;
      const [minX, minY, maxX, maxY] = viewport.getBounds();
      this.leastFade = leastEdgeFade(this.scene, { minX, minY, maxX, maxY }, viewport.scale);
    }
    this.pass.render({
      ...options,
      pass: GLOW_PASS,
      layerFilter: ({ layer }) => layer instanceof GlowNodeLayer || isNext(layer),
      target: framebuffer,
      effects: [],
      clearCanvas: exposure === 0,
    });
    light.generateMipmapsWebGL();
    this.exposed += 1;
  }

  private resize(device: Device, width: number, height: number) {
    if (this.target?.light.width === width && this.target.light.height === height) return this.target;
    this.release();
    this.exposed = 0;
    const light = device.createTexture({
      id: "gpu-graph-glow-light",
      format: "rgba16float",
      width,
      height,
      mipLevels: device.getMipLevelCount(width, height),
      sampler: { minFilter: "linear", magFilter: "linear", mipmapFilter: "linear" },
    });
    const framebuffer = device.createFramebuffer({ id: "gpu-graph-glow", width, height, colorAttachments: [light] });
    this.target = { light, framebuffer };
    return this.target;
  }

  private release(): void {
    this.target?.framebuffer.destroy();
    this.target?.light.destroy();
    this.target = null;
  }

  cleanup(): void {
    this.release();
    this.pass = null;
  }
}

/**
 * One triangle over the canvas. It also meters the light, here rather than
 * per pixel so it runs three times a frame: ``reference`` is the light of a
 * typical lit pixel, the mean of a coarse copy of the buffer weighted by its
 * own light, so how much of the screen is empty does not matter. Its floor
 * keeps a view of a few nodes from being brightened without end.
 */
const TONE_MAP_VS = `\
#version 300 es
precision highp float;
uniform sampler2D light;
layout(std140) uniform glowUniforms { float gain; } glow;
out vec2 coordinate;
flat out float reference;

const int METER = 24;

void main() {
  coordinate = vec2(gl_VertexID == 1 ? 2.0 : 0.0, gl_VertexID == 2 ? 2.0 : 0.0);
  gl_Position = vec4(coordinate * 2.0 - 1.0, 0.0, 1.0);
  ivec2 size = textureSize(light, 0);
  float level = log2(float(max(size.x, size.y)) / float(METER));
  float sum = 0.0;
  float weighted = 0.0;
  for (int y = 0; y < METER; y++) {
    for (int x = 0; x < METER; x++) {
      float l = dot(textureLod(light, (vec2(x, y) + 0.5) / float(METER), level).rgb, vec3(glow.gain));
      sum += l;
      weighted += l * l;
    }
  }
  reference = max(weighted / max(sum, 1e-6), 0.02);
}
`;

/** The tone curve: near linear in the dark, logarithmic in the dense, with a
 *  trace of bloom, and white only at the very top. */
const TONE_MAP_FS = `\
#version 300 es
precision highp float;
uniform sampler2D light;
layout(std140) uniform glowUniforms { float gain; } glow;
in vec2 coordinate;
flat in float reference;
out vec4 fragColor;

void main() {
  vec3 c = glow.gain * (textureLod(light, coordinate, 0.0).rgb + 0.15 * textureLod(light, coordinate, 3.0).rgb);
  float level = min(1.0, asinh(3.0 * dot(c, vec3(1.0)) / reference) / asinh(18.0));
  level = pow(level, 1.5);
  vec3 hue = c / max(max(c.r, max(c.g, c.b)), 1e-6);
  vec3 srgb = pow(level * mix(hue, vec3(1.0), 0.65 * pow(level, 4.0)), vec3(1.0 / 2.2));
  fragColor = vec4(srgb, max(srgb.r, max(srgb.g, srgb.b)));
}
`;

const GLOW_UNIFORMS = { name: "glow", uniformTypes: { gain: "f32" } } as const;

interface GlowLayerProps {
  effect: GlowEffect;
}

/** Tone-maps the light buffer onto the canvas. */
class GlowLayer extends Layer<GlowLayerProps> {
  static override layerName = "GlowLayer";
  declare state: { model: Model };

  override initializeState(): void {
    this.setState({
      model: new Model(this.context.device, {
        id: `${this.props.id}-tone-map`,
        vs: TONE_MAP_VS,
        fs: TONE_MAP_FS,
        modules: [GLOW_UNIFORMS],
        topology: "triangle-list",
        vertexCount: 3,
        parameters: {
          depthWriteEnabled: false,
          depthCompare: "always",
          blend: true,
          blendColorOperation: "add",
          blendColorSrcFactor: "one",
          blendColorDstFactor: "one-minus-src-alpha",
          blendAlphaOperation: "add",
          blendAlphaSrcFactor: "one",
          blendAlphaDstFactor: "one-minus-src-alpha",
        },
      }),
    });
  }

  /** The tone map uses none of deck.gl's shader modules. */
  override setShaderModuleProps(): void {}

  override draw({ renderPass }: { renderPass: Parameters<Model["draw"]>[0] }): void {
    const light = this.props.effect.light;
    if (!light) return;
    this.state.model.shaderInputs.setProps({ glow: { gain: this.props.effect.gain } });
    this.state.model.setBindings({ light });
    this.state.model.draw(renderPass);
    if (this.props.effect.isDeveloping) this.setNeedsRedraw();
  }
}

/** A renderer's glow: the effect for its canvas and the layers of its scene.
 *  While ``hasMoreLayers``, hand deck ``layers`` again after each frame. */
export class Glow {
  readonly effect = new GlowEffect();
  private readonly toneMap = new GlowLayer({ id: GLOW_LAYER_ID, effect: this.effect });
  /** One scene's layers, its edge exposures made one a frame. */
  private drawn: { scene: GpuGraphScene; nodes: Layer; edges: Layer[] } | null = null;

  /** The scene as light. Each call adds one edge exposure until the scene has
   *  them all, so a large window is uploaded over many frames. */
  layers(scene: GpuGraphScene): Layer[] {
    if (this.drawn?.scene !== scene) {
      this.effect.restart(scene);
      this.drawn = { scene, nodes: createGlowNodeLayer(scene, this.effect.exposures), edges: [] };
    }
    const { nodes, edges } = this.drawn;
    if (this.hasMoreLayers) edges.push(createGlowEdgeLayer(scene, edges.length, this.effect));
    return [...edges, nodes, this.toneMap];
  }

  /** True while the scene still has exposures ``layers`` has not made. */
  get hasMoreLayers(): boolean {
    return this.drawn !== null && this.drawn.edges.length < this.effect.exposures;
  }
}
