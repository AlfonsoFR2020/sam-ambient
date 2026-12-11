import { expect, type Page, type TestInfo, test } from "@playwright/test";

const process = (globalThis as unknown as { process: { env: Record<string, string> } }).process;
const revision = process.env.SAM_S27_VISUAL_CAPTURE;
const comparison: boolean | "s39" = revision === "s39" ? "s39" : revision === "s38a";
const args = ["--use-angle=d3d11", "--enable-gpu", "--disable-software-rasterizer"];

test.use({ launchOptions: { args } });

async function receipt(page: Page, info: TestInfo, browser: string) {
  const fsModule = "node:fs/promises";
  const cryptoModule = "node:crypto";
  const fs = (await import(fsModule)) as {
    mkdir(path: string, options: { recursive: boolean }): Promise<unknown>;
    readdir(path: string): Promise<string[]>;
    readFile(path: string): Promise<Uint8Array>;
    writeFile(path: string, value: string | Uint8Array): Promise<void>;
  };
  const { createHash } = (await import(cryptoModule)) as {
    createHash(algorithm: string): {
      update(input: Uint8Array | string): { digest(format: "hex"): string };
    };
  };
  const hash = (input: Uint8Array | string) => createHash("sha256").update(input).digest("hex");
  const visual = "src/visual-engine";
  const visualInputs = (await fs.readdir(visual))
    .filter((name) => name.endsWith(".ts"))
    .map((name) => `${visual}/${name}`);
  const fixtureInputs = [
    "tests/browser/s27-visual-comparison.spec.ts",
    "tests/fixtures/s27-visual-comparison.ts",
    "tests/fixtures/s24-visual-comparison.ts",
    "tests/fixtures/visual-identity-II.ts",
    "tests/fixtures/visual-identity.html",
    "tests/fixtures/palette-before.ts",
    ...(revision === "s41" || revision === "s42" || revision === "s43"
      ? ["tests/fixtures/s41-continuous-skin.ts"]
      : []),
    ...(revision === "s42"
      ? ["tests/fixtures/s42-open-skin.ts", "tests/fixtures/s42-particle-density.ts"]
      : []),
    ...(revision === "s43" ? ["tests/fixtures/s43-mist-pocket.ts"] : []),
  ];
  const manifest = async (paths: string[]) =>
    Object.fromEntries(
      await Promise.all(paths.sort().map(async (path) => [path, hash(await fs.readFile(path))])),
    );
  const fixtureHashes = await manifest(fixtureInputs);
  const sourceHashes = await manifest(visualInputs);
  const pageErrors: string[] = [];
  const fixtureOrigin = new URL(info.project.use.baseURL ?? "http://127.0.0.1:1422").origin;
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.route("**/*", (route) => {
    if (new URL(route.request().url()).origin === fixtureOrigin) return route.continue();
    return route.abort();
  });
  await page.goto("/tests/fixtures/visual-identity.html");
  await fs.mkdir(info.outputDir, { recursive: true });
  return async (
    name: string,
    metadata: object,
    shots: readonly { name: string; png: string }[] = [],
  ) => {
    const frames: Record<string, string> = {};
    for (const { name, png } of shots) {
      const bytes = Uint8Array.from(atob(png.split(",")[1]), (char) => char.charCodeAt(0));
      frames[name] = hash(bytes);
      await fs.writeFile(info.outputPath(`${name}.png`), bytes);
    }
    await fs.writeFile(
      info.outputPath(name),
      `${JSON.stringify(
        {
          revision,
          sourceHashes,
          fixtureHashes,
          browser,
          args,
          sourceManifestSha256: hash(JSON.stringify({ ...sourceHashes, ...fixtureHashes })),
          frames,
          pageErrors,
          ...metadata,
        },
        null,
        2,
      )}\n`,
    );
    expect(pageErrors).toEqual([]);
  };
}

function expectHardware(renderer: string | undefined) {
  expect(renderer).toBeTruthy();
  expect(renderer).not.toMatch(/swiftshader|software|llvmpipe/i);
}

test("capture matched S27 film progression, atmosphere sweeps and synthetic behavior", async ({
  page,
  browser,
}, info) => {
  test.skip(revision !== "s24a" && revision !== "s27" && !comparison, "Enable the matched capture");
  test.setTimeout(120_000);
  const write = await receipt(page, info, browser.version());
  const result = await page.evaluate(async (rooted) => {
    const path = "/tests/fixtures/s27-visual-comparison.ts";
    const api = (await import(path)) as typeof import("../fixtures/s27-visual-comparison");
    return api.captureS27VisualComparison(rooted);
  }, comparison);
  await write("s27-visual-comparison.json", result.metadata, result.shots);
  for (const renderer of result.metadata.renderers) expectHardware(renderer.renderer);
  expect(new Set(result.shots.map(({ name }) => name)).size).toBe(result.shots.length);
  if (revision === "s38a") {
    expect(result.metadata.samples).toHaveLength(18);
    expect(result.shots).toHaveLength(26);
    return;
  }
  if (revision === "s39") {
    expect(result.metadata.samples).toHaveLength(45);
    expect(
      result.metadata.morphologyChanges?.some(({ opaqueMaskChanges }) => opaqueMaskChanges > 0),
    ).toBe(true);
    expect(result.metadata.sequences.map(({ frames }) => frames.length)).toEqual([82, 82, 82]);
    return;
  }
  for (const view of ["front", "rim", "south"]) {
    const sequence = result.metadata.sequences.find(({ name }) => name === `film-${view}`);
    expect(sequence?.frames).toHaveLength(163);
    expect(sequence?.frames.at(-1)).toBe(16_200);
  }
  expect(result.metadata.sweeps).toHaveLength(27);
  for (const { quality, control, fixed, samples } of result.metadata.sweeps) {
    expect(samples.map(({ value }) => value)).toEqual([0, 0.25, 0.5, 0.75, 1]);
    const zeroDensity = control === "diffusion" && "atmosphere" in fixed && fixed.atmosphere === 0;
    if (revision === "s24a") continue; // Earlier hardware evidence had S24A repeat-pixel differences.
    for (const { fromFirst } of samples) {
      expect(fromFirst.opaqueMaskChanges).toBe(0);
      if (zeroDensity || quality !== "high") expect(fromFirst.changedPixels).toBe(0);
    }
  }
  for (const control of ["atmosphere", "diffusion"]) {
    expect(
      result.metadata.sweeps.some(
        (sweep) =>
          sweep.quality === "high" &&
          sweep.control === control &&
          !("atmosphere" in sweep.fixed && sweep.fixed.atmosphere === 0) &&
          sweep.samples.slice(1, -1).some(({ fromPrevious }) => fromPrevious.changedPixels > 0),
      ),
    ).toBe(true);
  }
});

test("sample bounded S27 animation frame times and available GPU timings", async ({
  page,
  browser,
}, info) => {
  test.skip(
    (revision !== "s24a" &&
      revision !== "s27" &&
      revision !== "s40" &&
      revision !== "s41" &&
      revision !== "s42" &&
      !comparison) ||
      process.env.SAM_S27_VISUAL_TIMING !== "1",
    "Enable the separately authorized S27 timing sample",
  );
  const sustained = process.env.SAM_S27_VISUAL_SUSTAINED === "1";
  test.setTimeout(sustained ? 120_000 : 45_000);
  const write = await receipt(page, info, browser.version());
  const result = await page.evaluate(
    async ({ sustained, rooted, skin, sharedOpen }) => {
      const path = "/tests/fixtures/s27-visual-comparison.ts";
      const api = (await import(path)) as typeof import("../fixtures/s27-visual-comparison");
      const skinPath = "/tests/fixtures/s41-continuous-skin.ts";
      const experiment = skin
        ? ((await import(skinPath)) as typeof import("../fixtures/s41-continuous-skin"))
        : undefined;
      const openSkinPath = "/tests/fixtures/s42-open-skin.ts";
      const openSkin = sharedOpen
        ? ((await import(openSkinPath)) as typeof import("../fixtures/s42-open-skin"))
        : undefined;
      return api.sampleS27FrameTimes(sustained, rooted, experiment, openSkin);
    },
    {
      sustained,
      rooted: revision === "s40" ? ("s40" as const) : comparison,
      skin: revision === "s41" || revision === "s42",
      sharedOpen: revision === "s42",
    },
  );
  await write("s27-frame-times.json", result);
  expect(result.samples).toHaveLength(
    revision === "s39"
      ? 6
      : revision === "s38a" || revision === "s40" || revision === "s41" || revision === "s42"
        ? 4
        : 5,
  );
  for (const sample of result.samples) {
    expectHardware(sample.renderer);
    expect(sample.intervals).toHaveLength(result.measured);
    expect(sample.submissions).toHaveLength(result.measured);
    expect(sample.elapsedSampleMs).toBeGreaterThan(0);
    expect(sample.intervals.every((value) => Number.isFinite(value) && value > 0)).toBe(true);
    expect(sample.submissions.every((value) => Number.isFinite(value) && value >= 0)).toBe(true);
  }
});

test("capture matched S41 continuous skin, isolated ribbon and body control", async ({
  page,
  browser,
}, info) => {
  test.skip(revision !== "s41", "Enable the paired continuous skin experiment");
  test.setTimeout(60_000);
  const write = await receipt(page, info, browser.version());
  const result = await page.evaluate(async () => {
    const path = "/tests/fixtures/s41-continuous-skin.ts";
    const api = (await import(path)) as typeof import("../fixtures/s41-continuous-skin");
    return api.captureS41ContinuousSkin();
  });
  await write("s41-continuous-skin.json", result.metadata, result.shots);
  expectHardware(result.metadata.renderer);
  expect(result.metadata.samples).toHaveLength(30);
  expect(result.metadata.sequence.sequenceMs.at(-1)).toBe(10_200);
  expect(new Set(result.shots.map(({ name }) => name)).size).toBe(result.shots.length);
  for (const treatment of ["ribbon", "continuous"]) {
    expect(
      result.metadata.samples.some(
        (sample) => sample.treatment === treatment && sample.overBody > 0,
      ),
    ).toBe(true);
  }
});

test("capture matched S48B suspended films and frame times", async ({ page, browser }, info) => {
  test.skip(revision !== "s48b", "Enable the matched suspended film experiment");
  test.setTimeout(60_000);
  const write = await receipt(page, info, browser.version());
  const result = await page.evaluate(async () => {
    const path = "/tests/fixtures/s27-visual-comparison.ts";
    const api = (await import(path)) as typeof import("../fixtures/s27-visual-comparison");
    const stills = api.captureS27VisualComparison("s48b");
    return { stills, timings: await api.sampleS27FrameTimes(false, "s48b") };
  });
  await write(
    "s48b-films.json",
    { ...result.stills.metadata, timings: result.timings },
    result.stills.shots,
  );
  expect(result.stills.metadata.samples).toHaveLength(18);
  for (const render of result.stills.metadata.renderers) expectHardware(render.renderer);
  expect(result.stills.metadata.atmosphereChecks).toHaveLength(2);
  expect(result.timings.samples).toHaveLength(4);
});

test("capture fixed-pose S40 regional pigment flow with zero-flow control", async ({
  page,
  browser,
}, info) => {
  test.skip(revision !== "s40", "Enable the matched material capture");
  const write = await receipt(page, info, browser.version());
  const result = await page.evaluate(async () => {
    const path = "/tests/fixtures/s27-visual-comparison.ts";
    const api = (await import(path)) as typeof import("../fixtures/s27-visual-comparison");
    return api.captureS40MaterialFlow();
  });
  await write("s40-material-flow.json", result.metadata, result.shots);
  expectHardware(result.metadata.renderer);
  expect(result.metadata.samples).toHaveLength(18);
  for (const sample of result.metadata.samples) {
    expect(sample.opaqueMaskChanges).toBe(0);
    if (sample.surfaceFlow === 0) expect(sample.changedPixels).toBe(0);
    if (sample.surfaceFlow > 0 && sample.ms > 0) {
      expect(sample.warmward).toBeGreaterThan(0);
      expect(sample.coolward).toBeGreaterThan(0);
    }
  }
});

test("capture matched S42 shared-root open skin against the S41 controls", async ({
  page,
  browser,
}, info) => {
  test.skip(revision !== "s42", "Enable the matched shared-root experiment");
  test.setTimeout(60_000);
  const write = await receipt(page, info, browser.version());
  const result = await page.evaluate(async () => {
    const path = "/tests/fixtures/s42-open-skin.ts";
    const api = (await import(path)) as typeof import("../fixtures/s42-open-skin");
    return api.captureS42OpenSkin();
  });
  await write("s42-open-skin.json", result.metadata, result.shots);
  expectHardware(result.metadata.renderer);
  expect(result.metadata.samples).toHaveLength(45);
  expect(result.metadata.sequence.sequenceMs).toHaveLength(25);
  expect(result.metadata.sequence.sequenceMs.at(-1)).toBe(10_200);
  expect(new Set(result.shots.map(({ name }) => name)).size).toBe(result.shots.length);
  for (const treatment of ["ribbon", "continuous", "shared-open"] as const) {
    expect(result.metadata.samples.filter((sample) => sample.treatment === treatment)).toHaveLength(
      15,
    );
  }
});

test("capture matched S42 particle density with the same tier populations", async ({
  page,
  browser,
}, info) => {
  test.skip(revision !== "s42", "Enable the matched particle controls experiment");
  const write = await receipt(page, info, browser.version());
  const result = await page.evaluate(async () => {
    const path = "/tests/fixtures/s42-particle-density.ts";
    const api = (await import(path)) as typeof import("../fixtures/s42-particle-density");
    return api.captureS42Particles();
  });
  await write("s42-particle-density.json", result.metadata, result.shots);
  expectHardware(result.metadata.renderer);
  expect(result.metadata.samples).toHaveLength(20);
  for (const sample of result.metadata.samples) {
    if (sample.density === 0 || sample.density === 1) expect(sample.changedPixels).toBe(0);
  }
  expect(
    result.metadata.samples.some(
      (sample) => sample.treatment === "balanced-fade" && sample.changedPixels > 0,
    ),
  ).toBe(true);
});

test("capture the S43 finite-gap mist pocket on matched south and rim views", async ({
  page,
  browser,
}, info) => {
  test.skip(revision !== "s43", "Enable the local optical-path comparison");
  const write = await receipt(page, info, browser.version());
  const result = await page.evaluate(async () => {
    const path = "/tests/fixtures/s43-mist-pocket.ts";
    const api = (await import(path)) as typeof import("../fixtures/s43-mist-pocket");
    return api.captureS43MistPocket();
  });
  await write("s43-mist-pocket.json", result.metadata, result.shots);
  expectHardware(result.metadata.renderer);
  expect(result.metadata.samples).toHaveLength(26);
  for (const sample of result.metadata.samples) {
    if (sample.quality === "medium" || sample.density === 0) {
      expect(sample.againstCurrent.changedPixels).toBe(0);
      expect(sample.againstClear.changedPixels).toBe(0);
    }
  }
  const treatment = result.metadata.samples.filter(
    (sample) =>
      sample.treatment === "finite-pocket" && sample.quality === "high" && sample.density > 0,
  );
  expect(treatment.some((sample) => sample.againstCurrent.changedPixels > 0)).toBe(true);
  expect(treatment.some((sample) => sample.againstClear.changedPixels > 0)).toBe(true);
});
