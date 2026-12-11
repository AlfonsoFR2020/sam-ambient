import type { IndexedGeometry } from "./geometry";
import type { RenderBudget } from "./quality";
import { createSkinFaces, type SkinVector, skinCross, skinNormalize } from "./skin-domain";
import type { SkinDrawRange } from "./skin-geometry";

export const RIBBON_STRIDE = 12;

interface RibbonGeometry extends IndexedGeometry {
  readonly ranges: readonly SkinDrawRange[];
}

function offset(a: SkinVector, b: SkinVector, c: SkinVector, x: number, y: number): SkinVector {
  return [a[0] + b[0] * x + c[0] * y, a[1] + b[1] * x + c[1] * y, a[2] + b[2] * x + c[2] * y];
}

/** Pack each longitudinal chart once. Roots and orientation are object-space. */
export function createPreviewRibbons(
  budget: RenderBudget,
  seed: number,
  mixed: boolean,
): RibbonGeometry {
  const vertices: number[] = [];
  const indices: number[] = [];
  const ranges: SkinDrawRange[] = [];
  // Spend the existing vertex budget along the curved root-to-tip axis.
  const segments = budget.quality === "high" ? 35 : budget.quality === "medium" ? 23 : 15;
  const across = budget.quality === "high" ? 4 : budget.quality === "medium" ? 3 : 2;
  const stripe = across + 1;
  const faces = budget.peels ? createSkinFaces(seed).slice(0, budget.peels) : [];
  for (const [index, face] of faces.entries()) {
    const phase = index * 2.399963 + (seed % 257) / 257;
    const root = skinNormalize(
      offset(face.center, face.tangent, face.side, -0.54, 0.15 * Math.sin(phase)),
    );
    const heading = offset(face.tangent, face.side, face.center, 0.34 * Math.cos(phase), 0);
    const forward = skinNormalize(skinCross(skinCross(root, heading), root));
    const fuller = mixed && index % 2 === 0;
    const length = 1.15 + 0.14 * Math.sin(phase);
    const profile = [
      length,
      (fuller ? 0.102 : 0.071) + 0.011 * Math.cos(phase),
      (fuller ? 0.205 : 0.166) + 0.024 * Math.sin(phase),
    ];
    const start = indices.length;
    const first = vertices.length / RIBBON_STRIDE;
    for (let s = 0; s <= segments; s++) {
      for (let w = 0; w <= across; w++) {
        vertices.push(s / segments, (2 * w) / across - 1, phase, ...root, ...forward, ...profile);
        if (s === segments || w === across) continue;
        const a = first + s * stripe + w;
        const b = a + stripe;
        indices.push(a, b, a + 1, a + 1, b, b + 1);
      }
    }
    ranges.push({
      // Sort around the lifted span's center on the same spherical chart.
      center: skinNormalize(offset(root, forward, face.side, Math.tan(0.6 * length), 0)),
      offset: start * 2,
      count: indices.length - start,
    });
  }
  return { vertices: new Float32Array(vertices), indices: new Uint16Array(indices), ranges };
}
