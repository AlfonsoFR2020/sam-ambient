import { type MaterialFamily, paletteGLSL } from "./experimental-palettes";
import { LIVING_MATERIAL_GLSL } from "./living-material";

const RETURN =
  "return LivingPigment(paletteColor(field.broad,field.medium,field.palette,cool),cool);";
/** Three fixed sine evaluations on transported unit-object coordinates; no UV seam. */
export const LAVA_FIELD_GLSL = `
float lavaFissure(vec3 p,float phase) {
 float t=mod(phase,6.28318530718);
 float distance=abs(sin(3.8*p.x+.35*sin(2.7*p.y+t))+.55*sin(3.1*p.z-t));
 return 1.-smoothstep(.035,.16,distance);
}`;
export function lavaFragment(source: string, family: MaterialFamily): string {
  if (!source.includes(LIVING_MATERIAL_GLSL) || !LIVING_MATERIAL_GLSL.includes(RETURN))
    throw new Error("Lava shared material contract changed");
  const definitions = paletteGLSL(family) + LAVA_FIELD_GLSL;
  const material = LIVING_MATERIAL_GLSL.replace(
    "LivingPigment livingPigment",
    `${definitions}
LivingPigment livingPigment`,
  ).replace(
    RETURN,
    `
 vec3 source=paletteColor(field.broad,field.medium,field.palette,cool);
 float fissure=lavaFissure(field.transported,u_palette_phase.x);
 vec3 crust=mix(materialBank[0],materialBank[1],smoothstep(0.,.65,fissure));
 return LivingPigment(crust*(.85+.15*dot(source,vec3(.2126,.7152,.0722))),.1*cool);`,
  );
  const composed = source.replace(LIVING_MATERIAL_GLSL, material);
  const marker = "linear+=livingBehaviorLight(field,pigment.albedo,v_position,u_radius);";
  if (!composed.includes(marker)) throw new Error("Lava emission insertion missing");
  return composed
    .replace(
      marker,
      `${marker}
 float fissure=lavaFissure(field.transported,u_palette_phase.x);
 float energy=clamp(max(u_behavior.y,u_behavior.z),0.,1.);
 linear+=mix(materialBank[2],materialBank[3],fissure)*fissure*(.28+.30*energy);`,
    )
    .replace(/vec3 glintColor=[^;]+;/g, "vec3 glintColor=vec3(.35,.12,.035);")
    .replace(/vec3 rimColor=[^;]+;/g, "vec3 rimColor=vec3(.22,.035,.01);");
}
