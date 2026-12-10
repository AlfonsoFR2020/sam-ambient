import { FILM_SEAM_GLSL, SUSPENDED_FILM_GLSL } from "./living-film-seam";
import { LIVING_SURFACE_VERTEX_GLSL } from "./living-material";
import { MAX_MORPH_HEIGHT, MORPH_FIELD_GLSL } from "./living-morphology";

export type LivingPreview =
  | "reference"
  | "thin-peels"
  | "lifted-mist"
  | "rooted-films"
  | "seamed-films"
  | "suspended-films";

export const supportsLiftedAtmosphere = (variant: LivingPreview): boolean =>
  variant === "lifted-mist" ||
  variant === "rooted-films" ||
  variant === "seamed-films" ||
  variant === "suspended-films";

export const usesSeamedMorphology = (variant: LivingPreview): boolean =>
  variant === "seamed-films" || variant === "suspended-films";

export const hasLiftedAtmosphere = (variant: LivingPreview, high: boolean): boolean =>
  supportsLiftedAtmosphere(variant) && high;

const bodyInsertion = "  position.y *= 1.06;";
function replaceRequired(source: string, before: string, after: string): string {
  if (!source.includes(before)) throw new Error("Living Surface shader anchor changed");
  return source.replace(before, after);
}

const tuning = (source: string): string =>
  replaceRequired(
    source,
    "precision highp float;",
    "precision highp float;\nuniform vec4 u_preview_tuning;",
  );

export function previewShape(source: string, variant: LivingPreview): string {
  if (variant === "reference" || !source.includes(LIVING_SURFACE_VERTEX_GLSL)) return source;
  const body = replaceRequired(
    tuning(source),
    LIVING_SURFACE_VERTEX_GLSL,
    MORPH_FIELD_GLSL + LIVING_SURFACE_VERTEX_GLSL,
  );
  const displaced = replaceRequired(
    body,
    bodyInsertion,
    `  position += n*livingMorphHeight(n);\n${bodyInsertion}`,
  );
  const varyings = replaceRequired(
    displaced,
    "out vec3 v_object_direction;",
    "out vec3 v_object_direction;\nout float v_morph_relief;",
  );
  return replaceRequired(
    varyings,
    "  gl_Position=vec4",
    `  v_morph_relief=livingMorphHeight(normalize(v_object_direction))/${MAX_MORPH_HEIGHT};
  gl_Position=vec4`,
  );
}

function morphologyPigment(source: string): string {
  return replaceRequired(
    source,
    "  LivingPigment pigment=livingPigment(field);",
    `  field.medium=mix(field.medium,.5+.38*field.broad,.34*v_morph_relief);
  LivingPigment pigment=livingPigment(field);`,
  );
}

export function previewBodyOptics(source: string, variant: LivingPreview): string {
  if (variant === "reference") return source;
  return morphologyPigment(
    replaceRequired(
      source,
      "in vec3 v_object_direction;",
      "in vec3 v_object_direction;\nin float v_morph_relief;",
    ),
  );
}

export function previewPeelVertex(source: string, variant: LivingPreview, high: boolean): string {
  if (variant === "reference") return source;
  const layered = hasLiftedAtmosphere(variant, high);
  const seamed = variant === "seamed-films";
  const suspended = variant === "suspended-films";
  const rooted = variant === "rooted-films" || seamed || suspended;
  const layout = `layout(location=0) in vec3 a_direction; // progress, transverse, phase
layout(location=1) in vec3 a_root;
layout(location=2) in vec3 a_forward;
layout(location=3) in vec3 a_profile; // angular length, angular half width, available lift
out float v_transverse;
out float v_ribbon_width;
${seamed || suspended ? "out float v_seam_gap;\nout float v_skin_facing;" : ""}
${layered ? "uniform highp int u_lift_volume;\nuniform float u_preview_diffusion;\nout vec2 v_air_distance;" : ""}`;
  const start = "  vec3 direction=normalize(a_direction);";
  const end = source.indexOf("  mat3 rotation=", source.indexOf(start));
  if (end < 0) throw new Error("Living Surface pose anchor changed");
  const originalPosition = source.slice(source.indexOf(start), end);
  return replaceRequired(
    replaceRequired(
      replaceRequired(
        previewShape(source, variant),
        "layout(location=0) in vec3 a_direction;",
        layout,
      ),
      "void main(){",
      `${seamed || suspended ? FILM_SEAM_GLSL : ""}${suspended ? SUSPENDED_FILM_GLSL : ""}// A great-circle spine with a small off-axis sweep. Cross sections are arcs
// on the sphere so the chart retains its aspect as it crosses a limb.
vec3 ribbonDirection(float s,float t,float shoulder) {
  vec3 side=normalize(cross(a_root,a_forward));
  ${
    seamed || suspended
      ? `float spread=smoothstep(.03,.35,s)*(1.-smoothstep(.50,1.,s));
  float width=a_profile.y*seamWidthScale(s,spread);
  float bend=(.25*sin(a_direction.z)+.18*(shoulder-.5))*s*s;`
      : rooted
        ? `// A narrow attachment opens into a sail and pinches into one free tip.
  float spread=smoothstep(.01,.37,s)*(1.-smoothstep(.48,1.,s));
  float width=a_profile.y*(.62+1.12*spread)*mix(1.,.025,smoothstep(.64,1.,s));
  float bend=(.30*sin(a_direction.z)+.14*(shoulder-.5))*s*s;`
        : `float width=a_profile.y*(.78+.24*sin(3.14159265*s));
  width*=mix(1.,.035,smoothstep(.47,1.,s));
  float bend=(.13*sin(a_direction.z)+.08*(shoulder-.5))*s*s;`
  }
  ${
    layered
      ? `if(u_lift_volume>0) {
    float spread=u_lift_volume==1 ? mix(1.18,2.35,u_preview_diffusion) : mix(1.35,3.40,u_preview_diffusion);
    width*=mix(1.,spread,smoothstep(.08,.55,s));
  }`
      : ""
  }
  // Reduce transverse sweep with the taper to keep the tip chart oriented.
  float travel=a_profile.x*s+(.54*sin(a_direction.z)+.19)*width*t*s*s;
  vec3 spine=cos(travel)*a_root+sin(travel)*a_forward;
  float crossAngle=width*t+bend${rooted ? "+.10*spread*sin(a_direction.z+.7)" : ""};
  return normalize(cos(crossAngle)*spine+sin(crossAngle)*side);
}
float ribbonLift(float s,float t,float shoulder) {
  ${
    seamed || suspended
      ? `float across=.5+.5*(cos(a_direction.z)<0. ? -t : t);
  float breathing=.94+.06*sin(a_direction.z+3.*s+u_contact_phase.x);
  float activity=.10*u_behavior.x+.12*u_behavior.z+.24*u_behavior.y;
  float localRelief=.025*shoulder;
  float loft=a_profile.z*mix(.48,1.30,u_preview_tuning.x)*breathing;
  return ${suspended ? "suspendedFilmOpening(s,t,sin(a_direction.z+4.*s+u_contact_phase.x))*.54" : "seamOpening(s,across)"}*(loft*(.86+.11*u_contact_pose.w+activity)+.16*u_contact_pose.y+localRelief);`
      : `
  // Zero lift and zero slope at the root. The narrowing tip curls gently
  // toward the body while retaining clearance above the moving substrate.
  float hinge=${rooted ? "smoothstep(.0,.68,s)" : "s*s*(3.-2.*s)"};
  float turn=${rooted ? "1.-.36*smoothstep(.66,1.,s)" : "1.-.24*smoothstep(.70,1.,s)"};
  float flex=.94+.06*sin(a_direction.z+3.*s+u_contact_phase.x);
  float curl=${rooted ? "1.+(.32*t*sin(a_direction.z+.8)+.32*t*t)*smoothstep(.14,.66,s)" : "1.+(.18*t*sin(a_direction.z+.8)+.10*t*t)*smoothstep(.17,.82,s)"};
  float lift=a_profile.z*mix(.48,1.38,u_preview_tuning.x)*turn*flex*curl;
  float activity=.10*u_behavior.x+.12*u_behavior.z+.24*u_behavior.y;
  ${
    rooted
      ? `// Hold one flank close to the skin through the shoulder, then free the tip.
  float tetheredSide=cos(a_direction.z)<0. ? -t : t;
  float tether=mix(.23,1.,smoothstep(-.91,.54,tetheredSide));
  hinge*=mix(tether,1.,smoothstep(.48,.88,s));
  `
      : ""
  }return hinge*(lift*(.88+.12*u_contact_pose.w+activity)+.22*u_contact_pose.y+.035*shoulder);`
  }
}
float ribbonAltitude(float gap) {
  ${
    layered
      ? `if(u_lift_volume==1) return gap*mix(.22,.28,u_preview_diffusion);
  if(u_lift_volume==2) return gap*mix(.53,.79,u_preview_diffusion);`
      : ""
  }
  return gap;
}
float ribbonClearance(float s) {
  return ${seamed || suspended ? "min(u_skin_clearance,.009)" : "u_skin_clearance"}*smoothstep(0.,.19,s);
}
vec3 ribbonPoint(vec3 direction,float altitude) {
  vec3 body=livingBodyPoint(direction,u_radius,u_breath_phase,u_ripple_phase,u_deformation,u_ripple);
  return body+direction*altitude;
}
vec3 ribbonPoint(float s,float t,float shoulder) {
  float gap=ribbonLift(s,t,shoulder)+ribbonClearance(s);
  return ribbonPoint(ribbonDirection(s,t,shoulder),ribbonAltitude(gap));
}
void main(){`,
    ),
    originalPosition,
    `  float q=a_direction.x,t=a_direction.y;
  float middle=.5*a_profile.x;
  vec3 along=normalize(cos(middle)*a_root+sin(middle)*a_forward);
  float shoulder=clamp((.36*livingMorphHeight(a_root)+.64*livingMorphHeight(along))/${MAX_MORPH_HEIGHT},0.,1.);
  vec3 direction=ribbonDirection(q,t,shoulder);
  float lift=ribbonLift(q,t,shoulder);
  float gap=lift+ribbonClearance(q);
  float altitude=ribbonAltitude(gap);
  vec3 position=ribbonPoint(direction,altitude);
  vec3 ds=ribbonPoint(min(1.,q+.003),t,shoulder)-ribbonPoint(max(0.,q-.003),t,shoulder);
  vec3 dt=ribbonPoint(q,min(1.,t+.004),shoulder)-ribbonPoint(q,max(-1.,t-.004),shoulder);
  vec3 derivative=cross(ds,dt);
  vec3 localNormal=dot(derivative,derivative)>1.e-14 ? normalize(derivative) : direction;
  ${layered ? "v_air_distance=vec2(altitude,gap-altitude);" : ""}
  v_transverse=t;
  v_ribbon_width=a_profile.y;
`,
  )
    .replace(
      "  v_object_direction=direction;",
      seamed || suspended
        ? `  v_object_direction=direction;
  v_seam_gap=gap;
  v_skin_facing=(rotation*direction).z;`
        : "  v_object_direction=direction;",
    )
    .replace(
      "v_alpha=1.-.30*smoothstep(.70,1.,q);",
      suspended
        ? "v_alpha=smoothstep(.035,.18,q);"
        : rooted
          ? "v_alpha=smoothstep(.015,.14,q);"
          : "v_alpha=smoothstep(.045,.22,q);",
    );
}

export function previewPeelOptics(source: string, variant: LivingPreview, high: boolean): string {
  if (variant === "reference") return source;
  const layered = hasLiftedAtmosphere(variant, high);
  const seamed = variant === "seamed-films";
  const suspended = variant === "suspended-films";
  const ownAlpha =
    variant === "thin-peels" ? ".69" : "mix(.69,.85,smoothstep(.078,.098,v_ribbon_width))";
  source = replaceRequired(
    tuning(source),
    "in float v_radial;",
    `in float v_radial;
in float v_transverse;
in float v_ribbon_width;
in float v_morph_relief;
${seamed || suspended ? "in float v_seam_gap;\nin float v_skin_facing;" : ""}
${layered ? "uniform highp int u_lift_volume;\nuniform float u_preview_diffusion;\nin vec2 v_air_distance;" : ""}`,
  );
  source = replaceRequired(
    source,
    "  if(alpha<.04) discard;",
    `  float across=abs(v_transverse);
  float edge=1.-smoothstep(.70,1.,across);
  float tip=1.-smoothstep(.79,1.,v_radial);
  float transmission=mix(1.14,.62,u_preview_tuning.y);
  // Fade the proxy sheet where it is edge-on; a curved film should not read as wire.
  float sheetFacing=smoothstep(.02,.30,abs(normalize(v_normal).z));
  float sheetCoverage=mix(.37,1.,sheetFacing);
  ${
    seamed || suspended
      ? `// Distance opens the fold's optics. On the far limb, retain the depth-tested
  // membrane but attenuate the unsupported silhouette instead of a bright detached arc.
  float seamRelease=smoothstep(.005,.059,v_seam_gap);
  float overSkin=smoothstep(-.04,.49,v_skin_facing);
  sheetCoverage*=mix(${suspended ? ".12" : ".24"},1.,overSkin)*mix(${suspended ? ".75" : ".53"},1.,seamRelease);`
      : ""
  }
  alpha*=min(1.,${ownAlpha}*transmission)*edge*tip*sheetCoverage;
  if(alpha<.035) discard;`,
  );
  source = replaceRequired(
    source,
    "*(1.-v_lift)*.24*smoothstep(0.,.12,v_radial)",
    "*(1.-v_lift)*.08*smoothstep(.10,.30,v_radial)",
  );
  if (layered) {
    source = replaceRequired(
      source,
      "  float alpha=clamp",
      `  if(u_lift_volume>0) {
    float gap=v_air_distance.x+v_air_distance.y;
    float span=smoothstep(.13,.40,v_radial)*(1.-smoothstep(.74,1.,v_radial));
    float edge=1.-smoothstep(.14,1.,abs(v_transverse));
    float openAir=smoothstep(.022,.085,gap);
    float skinFalloff=exp(-v_air_distance.x/mix(.028,.14,u_preview_diffusion));
    float filmFalloff=exp(-v_air_distance.y/mix(.030,.09,u_preview_diffusion));
    // Diffusion moves opacity from the pocket to the wider outer layer.
    float outerShare=mix(.18,.46,u_preview_diffusion);
    float share=u_lift_volume==1 ? 1.-outerShare : outerShare;
    float profile=share*(.50+.34*skinFalloff+.16*filmFalloff);
    LivingField air=sampleLivingField(normalize(v_object_direction));
    float grain=.42+.58*smoothstep(.16,.82,.66*air.medium+.34*air.broad);
    // The widened layers approximate one finite pocket. Fade their edges
    // instead of amplifying their apparent thickness at a grazing angle.
    float pocketFacing=smoothstep(.10,.56,abs(normalize(v_normal).z));
    float pathLength=gap*mix(.30,1.30,pocketFacing);
    float activity=clamp(.19*u_behavior.x+.19*u_behavior.z+.50*u_behavior.y,0.,1.);
    float extinction=u_preview_tuning.w*(3.6+1.2*activity);
    float opticalDepth=extinction*pathLength*profile*span*edge*openAir*grain*(.76+.24*v_morph_relief);
    float a=min(.24,1.-exp(-opticalDepth))*mix(.34,1.,u_intensity);
    if(a<.002) discard;
    LivingPigment pigment=livingPigment(air);
    vec3 scatter=mix(vec3(.76,.49,.32),vec3(.33,.51,.84),pigment.cool);
    vec3 tint=mix(pigment.albedo,scatter,.40+.16*filmFalloff);
    color=vec4(pow(tint,vec3(.55))*a,a);
    return;
  }
  float alpha=clamp`,
    );
  }
  return replaceRequired(
    morphologyPigment(source),
    "  float grazing=pow",
    `  float satin=pow(abs(v_transverse),2.)*smoothstep(.21,.90,v_lift)*(.86+.38*v_morph_relief);
  linear+=glintColor*satin*(.14+.22*light.rim)*mix(.8,1.1,u_preview_tuning.y);
  float grazing=${seamed || suspended ? "overSkin*" : ""}pow`,
  );
}
