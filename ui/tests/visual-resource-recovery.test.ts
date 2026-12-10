import { describe, expect, it, vi } from "vitest";
import { MotionEvaluator } from "../src/visual-engine/motion";
import { RENDER_BUDGETS } from "../src/visual-engine/quality";
import {
  DEFAULT_LIVING_PREVIEW_TUNING,
  DEFAULT_VISUAL_ENGINE_SETTINGS,
} from "../src/visual-engine/types";
import { createWebGLBackend } from "../src/visual-engine/webgl";
import { visualInput } from "./fixtures/visual-identity-II";

describe("partially initialized renderer recovery (mock GL only)", () => {
  const scenarios = [
    ["living-connected", "reference"],
    ["gold-experimental", "reference"],
    ["wireframe-experimental", "reference"],
    ["lava-experimental", "reference"],
    ["synthwave-experimental", "reference"],
    ["living-connected", "thin-peels"],
    ["living-connected", "lifted-mist"],
  ] as const;
  for (const [mode, preview] of scenarios)
    for (const quality of ["low", "medium", "high"] as const)
      for (const failure of [
        "none",
        ...(preview === "reference"
          ? (["second-program", "missing-uniform", "partial-buffer"] as const)
          : []),
        ...(preview === "reference" && quality === "low"
          ? (["partial-vao", "link", "late-buffer"] as const)
          : []),
      ] as const) {
        it(`${mode}/${preview}/${quality}/${failure}: retires every owned resource without depending on lose-context support`, () => {
          const live = {
            programs: new Set<object>(),
            shaders: new Set<object>(),
            vaos: new Set<object>(),
            buffers: new Set<object>(),
          };
          const shaderSources: string[] = [];
          const ribbonVertices = new Set<object>();
          const ribbonPrograms = new Set<object>();
          const ribbonClearanceUploads: number[] = [];
          let draws = 0;
          let glCalls = 0,
            injecting = true,
            vaos = 0;
          let colorWrite = true,
            depthWrite = true;
          const lineStates: boolean[][] = [];
          let depthTest = false;
          let blendEnabled = false;
          let blendFactors: number[] = [];
          let layer = 0;
          const mistDraws: unknown[][] = [];
          const morphologyUploads: { program: object; payload: number[] }[] = [];
          const diffusionUploads: number[] = [];
          let shaders = 0,
            buffers = 0,
            uploads = 0,
            lines = 0;
          const allocate = (kind: keyof typeof live) => {
            const value = {};
            live[kind].add(value);
            return value;
          };
          const mock = {
            shaderSource: (shader: object, source: string) => {
              shaderSources.push(source);
              if (source.includes("vec3 ribbonDirection(")) ribbonVertices.add(shader);
            },
            attachShader: (program: object, shader: object) => {
              if (ribbonVertices.has(shader)) ribbonPrograms.add(program);
            },
            drawArrays: () => draws++,
            LINES: 99,
            TRIANGLES: 98,
            DEPTH_TEST: 97,
            BLEND: 96,
            ONE: 1,
            ONE_MINUS_SRC_ALPHA: 95,
            bufferData: () => uploads++,
            enable: (feature: number) => {
              if (feature === 97) depthTest = true;
              if (feature === 96) blendEnabled = true;
            },
            disable: (feature: number) => {
              if (feature === 97) depthTest = false;
              if (feature === 96) blendEnabled = false;
            },
            blendFunc: (source: number, destination: number) => {
              blendFactors = [source, destination];
            },
            colorMask: (value: boolean) => {
              colorWrite = value;
            },
            depthMask: (value: boolean) => {
              depthWrite = value;
            },
            drawElements: (kind: number) => {
              draws++;
              if (kind === 99) {
                lines++;
                lineStates.push([colorWrite, depthWrite]);
              }
              if (layer > 0)
                mistDraws.push([
                  layer,
                  colorWrite,
                  depthTest,
                  depthWrite,
                  blendEnabled,
                  blendFactors,
                ]);
            },
            VERTEX_SHADER: 1,
            FRAGMENT_SHADER: 2,
            COMPILE_STATUS: 3,
            LINK_STATUS: 4,
            createShader: () => {
              shaders++;
              return allocate("shaders");
            },
            createProgram: () => allocate("programs"),
            getShaderParameter: () => !injecting || failure !== "second-program" || shaders !== 3,
            getProgramParameter: () => !(injecting && failure === "link"),
            getShaderInfoLog: () => "intentional test failure",
            getUniformLocation: (program: object, name: string) =>
              name === "u_contact_count" &&
              (ribbonPrograms.has(program) || (injecting && failure === "missing-uniform"))
                ? null
                : { name, program },
            uniform1i: (location: { name: string }, value: number) => {
              if (location.name === "u_lift_volume") layer = value;
            },
            uniform1f: (location: { name: string; program: object }, value: number) => {
              if (location.name === "u_preview_diffusion") diffusionUploads.push(value);
              if (location.name === "u_skin_clearance" && ribbonPrograms.has(location.program)) {
                ribbonClearanceUploads.push(value);
              }
            },
            uniform4fv: (location: { name: string; program: object }, values: Float32Array) => {
              if (location.name === "u_morph_lobes[0]") {
                morphologyUploads.push({ program: location.program, payload: [...values] });
              }
            },
            createVertexArray: () => {
              vaos++;
              return injecting && failure === "partial-vao" && vaos === 2 ? null : allocate("vaos");
            },
            createBuffer: () => {
              buffers++;
              return injecting &&
                ((failure === "partial-buffer" && buffers === 4) ||
                  (failure === "late-buffer" && buffers === 7))
                ? null
                : allocate("buffers");
            },
            deleteProgram: (value: object) => {
              expect(live.programs.delete(value)).toBe(true);
            },
            deleteShader: (value: object) => {
              expect(live.shaders.delete(value)).toBe(true);
            },
            deleteVertexArray: (value: object) => {
              expect(live.vaos.delete(value)).toBe(true);
            },
            deleteBuffer: (value: object) => {
              expect(live.buffers.delete(value)).toBe(true);
            },
            getExtension: () => null,
          };
          const gl = new Proxy(mock, {
            get: (target, key) => {
              const value = key in target ? target[key as keyof typeof target] : () => {};
              return typeof value === "function"
                ? (...args: unknown[]) => {
                    glCalls++;
                    return (value as (...a: unknown[]) => unknown)(...args);
                  }
                : value;
            },
          }) as unknown as WebGL2RenderingContext;
          const canvas = { dataset: {}, getContext: () => gl } as unknown as HTMLCanvasElement;
          const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
          try {
            const backend = createWebGLBackend(
              canvas,
              RENDER_BUDGETS[quality],
              DEFAULT_VISUAL_ENGINE_SETTINGS,
              0x5a17,
              new MotionEvaluator(0x5a17),
              mode,
              undefined,
              preview,
            );
            if (failure === "none") {
              expect(backend).not.toBeNull();
              expect(ribbonClearanceUploads).toEqual(
                preview === "reference" ? [] : [RENDER_BUDGETS[quality].skinClearance],
              );
              backend?.update(visualInput(0));
              const setupUploads = uploads;
              expect(live.buffers.size).toBe(mode === "wireframe-experimental" ? 8 : 7);
              expect(live.programs.size).toBe(4);
              expect(live.vaos.size).toBe(mode === "wireframe-experimental" ? 5 : 4);
              if (mode === "lava-experimental")
                expect(shaderSources.filter((s) => s.includes("float lavaFissure")).length).toBe(2);
              if (mode === "synthwave-experimental")
                expect(shaderSources.filter((s) => s.includes("float synthContour")).length).toBe(
                  2,
                );
              for (const t of [0, 16, 32, 48]) backend?.render(t);
              expect(uploads).toBe(setupUploads);
              const baseDraws =
                9 +
                (RENDER_BUDGETS[quality].membraneDepthPass ? 1 : 0) +
                (mode === "wireframe-experimental" ? 1 : 0);
              const hasMist = preview === "lifted-mist" && quality === "high";
              expect(draws).toBe(4 * (baseDraws + (hasMist ? 12 : 0)));
              expect(mistDraws).toHaveLength(hasMist ? 48 : 0);
              for (const [index, state] of mistDraws.entries()) {
                expect(state).toEqual([1 + (index % 2), true, true, false, true, [1, 95]]);
              }
              expect(diffusionUploads).toEqual(
                hasMist ? Array(4).fill(DEFAULT_LIVING_PREVIEW_TUNING.diffusion) : [],
              );
              if (preview === "lifted-mist") {
                expect(morphologyUploads).toHaveLength(8);
                for (let body = 0; body < 8; body += 2) {
                  expect(morphologyUploads[body].program).not.toBe(
                    morphologyUploads[body + 1].program,
                  );
                  expect(morphologyUploads[body].payload).toHaveLength(24);
                  expect(morphologyUploads[body].payload).toEqual(
                    morphologyUploads[body + 1].payload,
                  );
                }
                backend?.configure({
                  ...DEFAULT_VISUAL_ENGINE_SETTINGS,
                  previewTuning: { ...DEFAULT_LIVING_PREVIEW_TUNING, atmosphere: 0, diffusion: 1 },
                });
                const before = draws;
                backend?.render(64);
                expect(draws - before).toBe(baseDraws);
                expect(mistDraws).toHaveLength(hasMist ? 48 : 0);
                expect(uploads).toBe(setupUploads);
              }
              expect(lines).toBe(mode === "wireframe-experimental" ? 4 : 0);
              expect(lineStates.every(([color, depth]) => color && !depth)).toBe(true);
              backend?.dispose();
              const retiredCalls = glCalls;
              backend?.update(visualInput(1000, "speaking"));
              backend?.configure(DEFAULT_VISUAL_ENGINE_SETTINGS);
              backend?.setObjectOrientation(new Float32Array([1, 0, 0, 0, 1, 0, 0, 0, 1]));
              backend?.resize(640, 480, 1);
              backend?.render(1000);
              backend?.dispose();
              expect(glCalls).toBe(retiredCalls);
            } else expect(backend).toBeNull();
            expect(
              Object.fromEntries(Object.entries(live).map(([key, values]) => [key, values.size])),
            ).toEqual({ programs: 0, shaders: 0, vaos: 0, buffers: 0 });
            if (failure !== "none") {
              injecting = false;
              const fresh = createWebGLBackend(
                canvas,
                RENDER_BUDGETS[quality],
                { ...DEFAULT_VISUAL_ENGINE_SETTINGS, reducedMotion: "on" },
                0x5a17,
                new MotionEvaluator(0x5a17),
                mode,
              );
              expect(fresh).not.toBeNull();
              expect(canvas.dataset.samWebglFailure).toBeUndefined();
              fresh?.update(visualInput(0, "speaking"));
              fresh?.render(0);
              fresh?.dispose();
              fresh?.dispose();
              expect(Object.values(live).every((set) => set.size === 0)).toBe(true);
            }
          } finally {
            warn.mockRestore();
          }
        });
      }
});
