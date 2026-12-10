import { type MaterialFamily, paletteGLSL } from "./experimental-palettes";
import { LIVING_MATERIAL_GLSL } from "./living-material";
export const SYNTH_FIELD_GLSL = `
float synthPosterize(float value) {
 float scaled=clamp(value,0.,1.)*4.;
 return (floor(scaled)+smoothstep(.35,.65,fract(scaled)))/4.;
}
float synthContour(vec3 p,float phase) {
 float t=mod(phase,6.28318530718);
 return 1.-smoothstep(.04,.18,abs(sin(8.*p.y+.5*sin(3.*p.x)+.12*sin(t))));
}`;
export function synthwaveFragment(source: string, family: MaterialFamily): string {
  const marker =
    "return LivingPigment(paletteColor(field.broad,field.medium,field.palette,cool),cool);";
  if (!source.includes(LIVING_MATERIAL_GLSL) || !LIVING_MATERIAL_GLSL.includes(marker))
    throw new Error("Synthwave shared material contract changed");
  const definitions = paletteGLSL(family) + SYNTH_FIELD_GLSL;
  const material = LIVING_MATERIAL_GLSL.replace(
    "LivingPigment livingPigment",
    `${definitions}
LivingPigment livingPigment`,
  ).replace(
    marker,
    `
 vec3 source=paletteColor(field.broad,field.medium,field.palette,cool);
 float region=synthPosterize(field.broad);
 vec3 retro=mix(materialBank[0],materialBank[1],.25+.75*region);
 return LivingPigment(retro*(.85+.15*dot(source,vec3(.2126,.7152,.0722))),cool);`,
  );
  const emission = "linear+=livingBehaviorLight(field,pigment.albedo,v_position,u_radius);";
  if (!source.includes(emission)) throw new Error("Synthwave emission insertion missing");
  return source
    .replace(LIVING_MATERIAL_GLSL, material)
    .replaceAll("light.diffuse", "synthPosterize(light.diffuse)")
    .replace(
      /vec3 glintColor=[^;]+;/g,
      "vec3 glintColor=mix(materialBank[2],materialBank[3],pigment.cool);",
    )
    .replace(
      /vec3 rimColor=[^;]+;/g,
      "vec3 rimColor=mix(materialBank[3],materialBank[2],pigment.cool);",
    )
    .replace(
      emission,
      `${emission}
 float contour=synthContour(field.transported,u_palette_phase.x);
 float energy=clamp(max(u_behavior.y,u_behavior.z),0.,1.);
 linear+=mix(materialBank[2],materialBank[3],.5+.5*field.transported.x)*contour*(.18+.14*energy);`,
    );
}
