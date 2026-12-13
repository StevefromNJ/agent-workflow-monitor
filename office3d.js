/**
 * 3D Living Agent Office ("The Delegation" style) for Agent Workflow Monitor.
 * Pure procedural Three.js geometry (zero external 3D asset downloads) featuring:
 * - Detailed architectural studio (wood slat wall, sunlit windows, sprint whiteboard,
 *   live status wall TV, espresso bar with rising steam, plush lounge sofa, blinking
 *   server rack, bookshelves, multi-leaf potted plants, zoned rugs)
 * - Personalized workstations (oak desks, dual/ultrawide monitors with procedural
 *   CanvasTextures, desk mats, keyboards, mice, mugs, articulated lamps, drawing tablets,
 *   5-star ergonomic chairs)
 * - Lively autonomous agents (eye blinking, desk typing with rising spark motes,
 *   visiting espresso bar / whiteboard / server rack / lounge, social chatting when
 *   near peers, celebratory hops, orbit/zoom camera, raycast click-to-inspect).
 */

import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import {
  AGENT_RADIUS,
  DESK_SLOTS,
  STUDIO_POI_SPECS,
  StudioNavigator,
  isPointClear,
  resolveStaticCollisions,
} from "./office3d-nav.js";

const ROLE_VISUALS = {
  "product-manager": { color: 0x14b8a6, label: "Product Mgr", hat: "cap", desk: 0, style: "pm" },
  "software-architect": { color: 0x7c3aed, label: "Architect", hat: "glasses", desk: 1, style: "code" },
  orchestrator: { color: 0x2563eb, label: "Orchestrator", hat: "headset", desk: 2, style: "ops" },
  implementer: { color: 0x0ea5e9, label: "Implementer", hat: "cap", desk: 3, style: "code" },
  "technical-artist": { color: 0x10b981, label: "Tech Artist", hat: "beret", desk: 4, style: "art" },
  "character-artist": { color: 0xa855f7, label: "Char Artist", hat: "beret", desk: 5, style: "art" },
  designer: { color: 0xf59e0b, label: "Designer", hat: "beret", desk: 6, style: "art" },
  "art-reviewer": { color: 0xec4899, label: "Art Reviewer", hat: "glasses", desk: 7, style: "art" },
  "code-reviewer": { color: 0xef4444, label: "Code Reviewer", hat: "cap", desk: 8, style: "code" },
};

// Meaningful Studio Points of Interest (sourced from collision-verified office3d-nav.js)
const STUDIO_POIS = STUDIO_POI_SPECS.map((p) => ({
  pos: new THREE.Vector3(p.x, 0, p.z),
  faceYaw: p.faceYaw,
  action: p.action,
}));

// ---------- Procedural Canvas Textures ----------

function createWoodPlankTexture() {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 256;
  const ctx = c.getContext("2d");
  ctx.fillStyle = "#473528";
  ctx.fillRect(0, 0, 256, 256);
  const tones = ["#4a372a", "#543f30", "#423024", "#503c2d"];
  for (let i = 0; i < 8; i++) {
    ctx.fillStyle = tones[i % tones.length];
    ctx.fillRect(0, i * 32, 256, 31);
    ctx.fillStyle = "rgba(15, 10, 6, 0.3)";
    ctx.fillRect(0, i * 32 + 31, 256, 1);
    // Warm walnut grain streaks
    for (let g = 0; g < 6; g++) {
      ctx.fillStyle = "rgba(255, 224, 188, 0.07)";
      ctx.fillRect((i * 41 + g * 37) % 240, i * 32 + 4 + g * 4, 48, 2);
    }
  }
  const tex = new THREE.CanvasTexture(c);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(3, 5);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function createWhiteboardTexture() {
  const c = document.createElement("canvas");
  c.width = 512;
  c.height = 256;
  const ctx = c.getContext("2d");

  // Sleek dark glass sprint board + subtle dot grid
  ctx.fillStyle = "#111827";
  ctx.fillRect(0, 0, 512, 256);
  ctx.fillStyle = "#243047";
  for (let x = 20; x < 500; x += 24) {
    for (let y = 20; y < 240; y += 24) {
      ctx.fillRect(x, y, 2, 2);
    }
  }

  // Header
  ctx.fillStyle = "#e2e8f0";
  ctx.font = "bold 18px ui-sans-serif, system-ui, sans-serif";
  ctx.fillText("SPRINT ARCHITECTURE & PIPELINE", 22, 34);
  ctx.fillStyle = "#38bdf8";
  ctx.fillRect(22, 42, 160, 3);

  // Sticky notes columns
  const stickies = [
    { x: 24, y: 62, col: "#ca8a04", t: "SPEC" },
    { x: 96, y: 62, col: "#2563eb", t: "ARCH" },
    { x: 168, y: 62, col: "#059669", t: "IMPL" },
    { x: 24, y: 128, col: "#db2777", t: "ART" },
    { x: 96, y: 128, col: "#d97706", t: "GATES" },
    { x: 168, y: 128, col: "#7c3aed", t: "SHIP" },
  ];
  for (const s of stickies) {
    ctx.fillStyle = "rgba(0, 0, 0, 0.35)";
    ctx.fillRect(s.x + 3, s.y + 3, 56, 48);
    ctx.fillStyle = s.col;
    ctx.fillRect(s.x, s.y, 56, 48);
    ctx.fillStyle = "#f8fafc";
    ctx.font = "bold 11px ui-monospace, monospace";
    ctx.fillText(s.t, s.x + 8, s.y + 18);
    ctx.fillStyle = "rgba(248, 250, 252, 0.5)";
    ctx.fillRect(s.x + 8, s.y + 26, 38, 3);
    ctx.fillRect(s.x + 8, s.y + 34, 28, 3);
  }

  // Right-side glowing DAG flow diagram
  ctx.strokeStyle = "#38bdf8";
  ctx.lineWidth = 3;
  const boxes = [
    [274, 72, 68, 32, "#1e3a5f"],
    [388, 56, 86, 32, "#134e4a"],
    [388, 108, 86, 32, "#451a03"],
    [336, 174, 104, 34, "#3b0764"],
  ];
  ctx.beginPath();
  ctx.moveTo(342, 88);
  ctx.lineTo(388, 72);
  ctx.moveTo(342, 88);
  ctx.lineTo(388, 124);
  ctx.moveTo(430, 88);
  ctx.lineTo(395, 174);
  ctx.moveTo(430, 140);
  ctx.lineTo(395, 174);
  ctx.stroke();

  for (const [bx, by, bw, bh, fill] of boxes) {
    ctx.fillStyle = fill;
    ctx.fillRect(bx, by, bw, bh);
    ctx.strokeStyle = "#64748b";
    ctx.lineWidth = 2;
    ctx.strokeRect(bx, by, bw, bh);
  }

  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function createMonitorTexture(mode, style, accentHex) {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 144;
  const ctx = c.getContext("2d");
  const accent = `#${accentHex.toString(16).padStart(6, "0")}`;

  if (mode === "idle") {
    ctx.fillStyle = "#1e293b";
    ctx.fillRect(0, 0, 256, 144);
    ctx.fillStyle = "#334155";
    ctx.fillRect(12, 14, 72, 8);
    ctx.fillStyle = accent;
    ctx.globalAlpha = 0.55;
    ctx.fillRect(12, 32, 42, 6);
    ctx.globalAlpha = 1;
    ctx.fillStyle = "#273549";
    ctx.fillRect(12, 48, 232, 82);
  } else if (mode === "working") {
    ctx.fillStyle = "#0b1324";
    ctx.fillRect(0, 0, 256, 144);
    // Top window bar
    ctx.fillStyle = "#172540";
    ctx.fillRect(0, 0, 256, 18);
    ctx.fillStyle = "#22d3ee";
    ctx.fillRect(8, 6, 6, 6);
    ctx.fillStyle = "#38bdf8";
    ctx.fillRect(20, 6, 48, 5);

    if (style === "art") {
      // Art canvas + color swatches
      ctx.fillStyle = "#1e293b";
      ctx.fillRect(10, 26, 44, 108);
      const swatches = ["#f59e0b", "#ec4899", "#10b981", "#a855f7", "#38bdf8"];
      swatches.forEach((s, i) => {
        ctx.fillStyle = s;
        ctx.fillRect(16, 34 + i * 18, 32, 12);
      });
      ctx.fillStyle = "#0f172a";
      ctx.fillRect(62, 26, 184, 108);
      ctx.fillStyle = accent;
      ctx.beginPath();
      ctx.arc(154, 80, 34, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#fde68a";
      ctx.beginPath();
      ctx.arc(176, 66, 16, 0, Math.PI * 2);
      ctx.fill();
    } else {
      // Sidebar + live glowing syntax lines
      ctx.fillStyle = "#111c33";
      ctx.fillRect(0, 18, 46, 126);
      const colors = ["#38bdf8", "#34d399", "#f472b6", "#facc15", "#a78bfa", "#cbd5e1"];
      for (let row = 0; row < 10; row++) {
        const y = 26 + row * 11;
        const indent = (row % 3) * 14;
        ctx.fillStyle = colors[row % colors.length];
        ctx.fillRect(56 + indent, y, 36 + ((row * 29) % 70), 5);
        ctx.fillStyle = "#475569";
        ctx.fillRect(102 + indent + ((row * 17) % 50), y, 32 + ((row * 13) % 45), 5);
      }
    }
  } else if (mode === "done") {
    ctx.fillStyle = "#062b22";
    ctx.fillRect(0, 0, 256, 144);
    ctx.strokeStyle = "#34d399";
    ctx.lineWidth = 8;
    ctx.beginPath();
    ctx.arc(128, 72, 34, 0, Math.PI * 2);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(112, 72);
    ctx.lineTo(124, 84);
    ctx.lineTo(146, 60);
    ctx.stroke();
  } else if (mode === "failed") {
    ctx.fillStyle = "#330b14";
    ctx.fillRect(0, 0, 256, 144);
    ctx.fillStyle = "#fb7185";
    ctx.fillRect(16, 22, 224, 14);
    ctx.fillStyle = "#fda4af";
    for (let i = 0; i < 4; i++) {
      ctx.fillRect(16, 48 + i * 18, 120 + (i % 2) * 70, 8);
    }
  }

  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function createWallTvCanvas() {
  const canvas = document.createElement("canvas");
  canvas.width = 512;
  canvas.height = 256;
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;

  const draw = (title, ver, workingCount, doneCount, totalCount) => {
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#0b1220";
    ctx.fillRect(0, 0, 512, 256);

    // Header bar
    ctx.fillStyle = "#111c33";
    ctx.fillRect(0, 0, 512, 52);
    ctx.fillStyle = "#22d3ee";
    ctx.beginPath();
    ctx.arc(28, 26, 7, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#f8fafc";
    ctx.font = "bold 22px ui-sans-serif, system-ui, sans-serif";
    ctx.fillText((title || "AGENT STUDIO").slice(0, 26), 46, 33);
    ctx.fillStyle = "#38bdf8";
    ctx.font = "bold 18px ui-monospace, monospace";
    ctx.fillText(ver || "READY", 386, 32);

    // Metric tiles
    const tiles = [
      { label: "ACTIVE AGENTS", val: String(workingCount), col: "#22d3ee" },
      { label: "COMPLETED", val: `${doneCount}/${totalCount || 0}`, col: "#34d399" },
      { label: "STUDIO STATUS", val: workingCount > 0 ? "LIVE" : "STANDBY", col: workingCount > 0 ? "#38bdf8" : "#94a3b8" },
    ];
    tiles.forEach((m, i) => {
      const x = 22 + i * 160;
      ctx.fillStyle = "#15213a";
      ctx.fillRect(x, 72, 148, 86);
      ctx.fillStyle = "#94a3b8";
      ctx.font = "bold 12px ui-sans-serif, system-ui, sans-serif";
      ctx.fillText(m.label, x + 14, 96);
      ctx.fillStyle = m.col;
      ctx.font = "bold 30px ui-monospace, monospace";
      ctx.fillText(m.val, x + 14, 138);
    });

    // Progress bar
    const pct = totalCount > 0 ? Math.min(1, doneCount / totalCount) : 0;
    ctx.fillStyle = "#1e293b";
    ctx.fillRect(22, 184, 468, 22);
    ctx.fillStyle = "#10b981";
    ctx.fillRect(22, 184, Math.max(8, Math.round(468 * pct)), 22);
    ctx.fillStyle = "#cbd5e1";
    ctx.font = "bold 13px ui-monospace, monospace";
    ctx.fillText(`PIPELINE PROGRESS: ${Math.round(pct * 100)}%`, 22, 232);

    tex.needsUpdate = true;
  };

  draw("AGENT STUDIO", "LIVE", 0, 0, 9);
  return { tex, draw };
}

// ---------- Detailed Procedural Props ----------

function createLushPlant(scale = 1, potColor = 0xd97757) {
  const g = new THREE.Group();
  const potMat = new THREE.MeshStandardMaterial({ color: potColor, roughness: 0.72 });
  const soilMat = new THREE.MeshStandardMaterial({ color: 0x3b2f2f, roughness: 0.95 });
  const stemMat = new THREE.MeshStandardMaterial({ color: 0x15803d, roughness: 0.7 });
  const leafDark = new THREE.MeshStandardMaterial({ color: 0x10b981, roughness: 0.55 });
  const leafLight = new THREE.MeshStandardMaterial({ color: 0x34d399, roughness: 0.5 });

  const pot = new THREE.Mesh(new THREE.CylinderGeometry(0.26 * scale, 0.19 * scale, 0.4 * scale, 14), potMat);
  pot.position.y = 0.2 * scale;
  pot.castShadow = true;
  pot.receiveShadow = true;
  g.add(pot);

  const rim = new THREE.Mesh(new THREE.TorusGeometry(0.255 * scale, 0.028 * scale, 8, 18), potMat);
  rim.rotation.x = Math.PI / 2;
  rim.position.y = 0.39 * scale;
  g.add(rim);

  const soil = new THREE.Mesh(new THREE.CircleGeometry(0.23 * scale, 12), soilMat);
  soil.rotation.x = -Math.PI / 2;
  soil.position.y = 0.385 * scale;
  g.add(soil);

  const foliage = new THREE.Group();
  foliage.position.y = 0.38 * scale;

  const trunk = new THREE.Mesh(new THREE.CylinderGeometry(0.03 * scale, 0.045 * scale, 0.45 * scale, 8), stemMat);
  trunk.position.y = 0.22 * scale;
  trunk.castShadow = true;
  foliage.add(trunk);

  // Layered botanical leaves fanning outward
  const leafGeo = new THREE.SphereGeometry(0.18 * scale, 10, 8);
  for (let i = 0; i < 8; i++) {
    const angle = (i / 8) * Math.PI * 2 + (i % 2) * 0.2;
    const tier = i % 2 === 0 ? 0.34 * scale : 0.56 * scale;
    const radius = i % 2 === 0 ? 0.22 * scale : 0.15 * scale;
    const leaf = new THREE.Mesh(leafGeo, i % 2 === 0 ? leafDark : leafLight);
    leaf.scale.set(1.25, 0.32, 0.85);
    leaf.position.set(Math.cos(angle) * radius, tier, Math.sin(angle) * radius);
    leaf.rotation.y = -angle;
    leaf.rotation.z = i % 2 === 0 ? -0.35 : -0.15;
    leaf.castShadow = true;
    foliage.add(leaf);
  }
  const crown = new THREE.Mesh(leafGeo, leafLight);
  crown.scale.set(0.95, 0.45, 0.95);
  crown.position.y = 0.7 * scale;
  crown.castShadow = true;
  foliage.add(crown);

  g.add(foliage);
  return { group: g, foliage };
}

function createCharacterMesh(colorHex, hatType) {
  const root = new THREE.Group();

  const bodyMat = new THREE.MeshStandardMaterial({
    color: colorHex,
    roughness: 0.35,
    metalness: 0.05,
  });
  const accentDarkMat = new THREE.MeshStandardMaterial({
    color: new THREE.Color(colorHex).multiplyScalar(0.72),
    roughness: 0.4,
  });
  const whiteMat = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.25 });
  const darkMat = new THREE.MeshStandardMaterial({ color: 0x1e293b, roughness: 0.3 });
  const blushMat = new THREE.MeshStandardMaterial({ color: 0xfda4af, roughness: 0.6, transparent: true, opacity: 0.65 });

  // Selection ring on the floor (hidden unless selected)
  const ringMat = new THREE.MeshBasicMaterial({ color: colorHex, transparent: true, opacity: 0.0, side: THREE.DoubleSide });
  const selectRing = new THREE.Mesh(new THREE.RingGeometry(0.42, 0.56, 28), ringMat);
  selectRing.rotation.x = -Math.PI / 2;
  selectRing.position.y = 0.025;
  root.add(selectRing);

  // Torso with subtle lanyard/collar badge
  const torso = new THREE.Mesh(new THREE.CapsuleGeometry(0.28, 0.32, 8, 16), bodyMat);
  torso.position.y = 0.62;
  torso.castShadow = true;
  torso.receiveShadow = true;
  root.add(torso);

  const badge = new THREE.Mesh(new THREE.BoxGeometry(0.11, 0.14, 0.03), whiteMat);
  badge.position.set(0.1, 0.68, 0.27);
  root.add(badge);

  // Cute oversized rounded head
  const headGroup = new THREE.Group();
  headGroup.position.y = 1.24;
  const head = new THREE.Mesh(new THREE.SphereGeometry(0.36, 20, 16), bodyMat);
  head.scale.set(1.06, 0.96, 1.0);
  head.castShadow = true;
  head.receiveShadow = true;
  headGroup.add(head);

  // Expressive eyes (grouped for natural blinking!)
  const eyeGroup = new THREE.Group();
  for (const sx of [-0.13, 0.13]) {
    const eyeW = new THREE.Mesh(new THREE.SphereGeometry(0.072, 12, 10), whiteMat);
    eyeW.position.set(sx, 0.02, 0.32);
    eyeGroup.add(eyeW);
    const pupil = new THREE.Mesh(new THREE.SphereGeometry(0.038, 10, 8), darkMat);
    pupil.position.set(sx, 0.02, 0.375);
    eyeGroup.add(pupil);
    // Tiny eye specular highlight
    const glint = new THREE.Mesh(new THREE.SphereGeometry(0.014, 6, 6), whiteMat);
    glint.position.set(sx + 0.018, 0.04, 0.402);
    eyeGroup.add(glint);
  }
  headGroup.add(eyeGroup);

  // Subtle rosy cheeks
  for (const sx of [-0.21, 0.21]) {
    const cheek = new THREE.Mesh(new THREE.SphereGeometry(0.045, 8, 8), blushMat);
    cheek.scale.set(1.2, 0.65, 0.4);
    cheek.position.set(sx, -0.055, 0.31);
    headGroup.add(cheek);
  }

  // Cute little smile arc
  const smile = new THREE.Mesh(new THREE.TorusGeometry(0.072, 0.015, 8, 16, Math.PI), darkMat);
  smile.rotation.z = Math.PI;
  smile.position.set(0, -0.075, 0.34);
  headGroup.add(smile);

  // Role accessory
  if (hatType === "cap") {
    const dome = new THREE.Mesh(
      new THREE.SphereGeometry(0.375, 18, 12, 0, Math.PI * 2, 0, Math.PI * 0.5),
      accentDarkMat
    );
    dome.position.y = 0.06;
    dome.castShadow = true;
    headGroup.add(dome);
    const brim = new THREE.Mesh(new THREE.CylinderGeometry(0.22, 0.24, 0.04, 16), accentDarkMat);
    brim.scale.set(1.0, 1.0, 1.35);
    brim.position.set(0, 0.12, 0.28);
    brim.rotation.x = 0.12;
    headGroup.add(brim);
  } else if (hatType === "beret") {
    const beret = new THREE.Mesh(new THREE.SphereGeometry(0.34, 16, 12), accentDarkMat);
    beret.scale.set(1.25, 0.38, 1.18);
    beret.position.set(0.06, 0.32, -0.02);
    beret.rotation.z = -0.22;
    beret.castShadow = true;
    headGroup.add(beret);
    const stem = new THREE.Mesh(new THREE.CylinderGeometry(0.018, 0.018, 0.08, 6), accentDarkMat);
    stem.position.set(0.08, 0.45, -0.02);
    headGroup.add(stem);
  } else if (hatType === "glasses") {
    for (const sx of [-0.13, 0.13]) {
      const rim = new THREE.Mesh(new THREE.TorusGeometry(0.095, 0.014, 8, 18), darkMat);
      rim.position.set(sx, 0.02, 0.355);
      headGroup.add(rim);
    }
    const bridge = new THREE.Mesh(new THREE.BoxGeometry(0.08, 0.018, 0.018), darkMat);
    bridge.position.set(0, 0.02, 0.355);
    headGroup.add(bridge);
  } else if (hatType === "headset") {
    const band = new THREE.Mesh(new THREE.TorusGeometry(0.39, 0.024, 8, 20, Math.PI), darkMat);
    band.position.y = 0.04;
    headGroup.add(band);
    for (const sx of [-0.38, 0.38]) {
      const cup = new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.09, 0.06, 12), darkMat);
      cup.rotation.z = Math.PI / 2;
      cup.position.set(sx, 0.02, 0);
      headGroup.add(cup);
    }
    // Mic boom
    const mic = new THREE.Mesh(new THREE.BoxGeometry(0.02, 0.02, 0.28), darkMat);
    mic.position.set(0.28, -0.08, 0.18);
    mic.rotation.y = -0.55;
    headGroup.add(mic);
  }

  root.add(headGroup);

  // Arms
  const leftArm = new THREE.Mesh(new THREE.CapsuleGeometry(0.085, 0.24, 6, 10), bodyMat);
  leftArm.position.set(-0.34, 0.68, 0);
  leftArm.castShadow = true;
  root.add(leftArm);

  const rightArm = new THREE.Mesh(new THREE.CapsuleGeometry(0.085, 0.24, 6, 10), bodyMat);
  rightArm.position.set(0.34, 0.68, 0);
  rightArm.castShadow = true;
  root.add(rightArm);

  // Legs with cute little sneakers
  const makeLeg = (x) => {
    const lg = new THREE.Group();
    lg.position.set(x, 0.32, 0);
    const limb = new THREE.Mesh(new THREE.CapsuleGeometry(0.085, 0.18, 6, 10), bodyMat);
    limb.position.y = -0.1;
    limb.castShadow = true;
    lg.add(limb);
    const shoe = new THREE.Mesh(new THREE.BoxGeometry(0.14, 0.09, 0.22), whiteMat);
    shoe.position.set(0, -0.26, 0.04);
    shoe.castShadow = true;
    lg.add(shoe);
    return lg;
  };
  const leftLeg = makeLeg(-0.13);
  const rightLeg = makeLeg(0.13);
  root.add(leftLeg);
  root.add(rightLeg);

  return {
    root,
    headGroup,
    eyeGroup,
    selectRing,
    ringMat,
    leftArm,
    rightArm,
    leftLeg,
    rightLeg,
  };
}

function buildOfficeEnvironment(scene) {
  const officeGroup = new THREE.Group();
  const animRefs = {
    serverLeds: [],
    steamPuffs: [],
    foliageGroups: [],
    sparkMotes: [],
    wallTv: null,
  };

  const floorMat = new THREE.MeshStandardMaterial({ color: 0x1e293b, roughness: 0.72, metalness: 0.08 });
  const wallMat = new THREE.MeshStandardMaterial({ color: 0x243248, roughness: 0.8 });
  const oakMat = new THREE.MeshStandardMaterial({ color: 0xa47549, roughness: 0.56, metalness: 0.05 });
  const darkWoodMat = new THREE.MeshStandardMaterial({ color: 0x805836, roughness: 0.62 });
  const whiteMat = new THREE.MeshStandardMaterial({ color: 0x3b4c66, roughness: 0.5, metalness: 0.12 });
  const metalMat = new THREE.MeshStandardMaterial({ color: 0x64748b, roughness: 0.35, metalness: 0.45 });
  const darkMetalMat = new THREE.MeshStandardMaterial({ color: 0x162033, roughness: 0.35, metalness: 0.4 });
  const trimBlueMat = new THREE.MeshStandardMaterial({
    color: 0x38bdf8,
    emissive: 0x2563eb,
    emissiveIntensity: 0.55,
    roughness: 0.35,
  });
  const glassMat = new THREE.MeshStandardMaterial({
    color: 0x1e3a5f,
    emissive: 0x2563eb,
    emissiveIntensity: 0.62,
    roughness: 0.15,
    metalness: 0.15,
    transparent: true,
    opacity: 0.78,
  });

  // Main studio floor
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(26, 18), floorMat);
  floor.rotation.x = -Math.PI / 2;
  floor.receiveShadow = true;
  officeGroup.add(floor);

  // Subtle architectural tile grid
  const grid = new THREE.GridHelper(22, 22, 0x334155, 0x263449);
  grid.position.y = 0.004;
  officeGroup.add(grid);

  // Warm walnut plank zone on the right (Coffee & Collab Lounge)
  const woodZone = new THREE.Mesh(
    new THREE.PlaneGeometry(3.8, 9.6),
    new THREE.MeshStandardMaterial({ map: createWoodPlankTexture(), roughness: 0.68 })
  );
  woodZone.rotation.x = -Math.PI / 2;
  woodZone.position.set(6.45, 0.009, 0.0);
  woodZone.receiveShadow = true;
  officeGroup.add(woodZone);

  // Soft woven rugs for visual warmth & zoning
  const centerRug = new THREE.Mesh(
    new THREE.BoxGeometry(5.6, 0.018, 2.2),
    new THREE.MeshStandardMaterial({ color: 0x283854, roughness: 0.92 })
  );
  centerRug.position.set(-0.6, 0.01, -0.55);
  centerRug.receiveShadow = true;
  officeGroup.add(centerRug);

  const loungeRug = new THREE.Mesh(
    new THREE.CylinderGeometry(1.65, 1.65, 0.018, 28),
    new THREE.MeshStandardMaterial({ color: 0x4a3728, roughness: 0.92 })
  );
  loungeRug.position.set(6.55, 0.015, 2.1);
  loungeRug.receiveShadow = true;
  officeGroup.add(loungeRug);

  // Crisp cobalt-blue studio floor boundary
  const borderPts = [
    new THREE.Vector3(-8.5, 0.018, -5.05),
    new THREE.Vector3(8.5, 0.018, -5.05),
    new THREE.Vector3(8.5, 0.018, 5.05),
    new THREE.Vector3(-8.5, 0.018, 5.05),
  ];
  for (let i = 0; i < 4; i++) {
    const a = borderPts[i];
    const b = borderPts[(i + 1) % 4];
    const len = a.distanceTo(b);
    const bar = new THREE.Mesh(new THREE.BoxGeometry(len, 0.02, 0.08), trimBlueMat);
    bar.position.copy(a).add(b).multiplyScalar(0.5);
    if (Math.abs(a.z - b.z) > 0.1) bar.rotation.y = Math.PI / 2;
    officeGroup.add(bar);
  }

  // ---------- Architectural Back Wall & Sunlit Left Window Wall ----------
  const backWall = new THREE.Mesh(new THREE.BoxGeometry(17.1, 3.15, 0.18), wallMat);
  backWall.position.set(0, 1.575, -5.12);
  backWall.receiveShadow = true;
  officeGroup.add(backWall);

  // Decorative warm oak acoustic wall slats behind Orchestrator & Right side
  for (let sx = -7.8; sx <= 7.8; sx += 0.24) {
    if ((sx > -5.5 && sx < -1.7) || (sx > -1.2 && sx < 1.3)) continue; // Leave space for Whiteboard & TV
    const slat = new THREE.Mesh(new THREE.BoxGeometry(0.08, 2.75, 0.05), darkWoodMat);
    slat.position.set(sx, 1.52, -5.01);
    slat.castShadow = true;
    officeGroup.add(slat);
  }

  // Large Sprint Whiteboard on Back-Left Wall
  const wbFrame = new THREE.Mesh(new THREE.BoxGeometry(3.5, 1.65, 0.08), metalMat);
  wbFrame.position.set(-3.6, 1.72, -4.99);
  wbFrame.castShadow = true;
  officeGroup.add(wbFrame);

  const wbTex = createWhiteboardTexture();
  const wbFace = new THREE.Mesh(
    new THREE.PlaneGeometry(3.34, 1.5),
    new THREE.MeshStandardMaterial({
      map: wbTex,
      emissiveMap: wbTex,
      emissive: 0xffffff,
      emissiveIntensity: 0.28,
      roughness: 0.3,
    })
  );
  wbFace.position.set(-3.6, 1.72, -4.945);
  officeGroup.add(wbFace);

  // Marker tray under whiteboard
  const wbTray = new THREE.Mesh(new THREE.BoxGeometry(1.1, 0.04, 0.1), metalMat);
  wbTray.position.set(-3.6, 0.88, -4.92);
  officeGroup.add(wbTray);

  // Live Wall Status TV / Dashboard Display (Center Back Wall)
  const tvBezel = new THREE.Mesh(new THREE.BoxGeometry(2.35, 1.28, 0.09), darkMetalMat);
  tvBezel.position.set(0.05, 1.82, -4.98);
  tvBezel.castShadow = true;
  officeGroup.add(tvBezel);

  const wallTv = createWallTvCanvas();
  animRefs.wallTv = wallTv;
  const tvScreen = new THREE.Mesh(
    new THREE.PlaneGeometry(2.2, 1.14),
    new THREE.MeshStandardMaterial({
      map: wallTv.tex,
      emissiveMap: wallTv.tex,
      emissive: 0xffffff,
      emissiveIntensity: 0.72,
      roughness: 0.2,
    })
  );
  tvScreen.position.set(0.05, 1.82, -4.93);
  officeGroup.add(tvScreen);

  // Left Architectural Sunlit Window Wall (cutaway height so camera orbits freely)
  const leftWallBase = new THREE.Mesh(new THREE.BoxGeometry(0.18, 0.85, 10.2), wallMat);
  leftWallBase.position.set(-8.55, 0.425, 0);
  leftWallBase.receiveShadow = true;
  officeGroup.add(leftWallBase);

  const leftWallTop = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.16, 10.2), darkMetalMat);
  leftWallTop.position.set(-8.55, 3.05, 0);
  officeGroup.add(leftWallTop);

  // Window mullions & sunlit sky glass panes
  for (let wz = -4.8; wz <= 4.8; wz += 2.4) {
    const mullion = new THREE.Mesh(new THREE.BoxGeometry(0.14, 2.25, 0.1), darkMetalMat);
    mullion.position.set(-8.55, 1.95, wz);
    mullion.castShadow = true;
    officeGroup.add(mullion);
  }
  const windowGlass = new THREE.Mesh(new THREE.PlaneGeometry(9.8, 2.15), glassMat);
  windowGlass.rotation.y = Math.PI / 2;
  windowGlass.position.set(-8.5, 1.92, 0);
  officeGroup.add(windowGlass);

  // ---------- Back Credenzas, Books, Server Rack & Espresso Bar ----------
  // Bookshelf credenza under whiteboard
  const credLeft = new THREE.Mesh(new THREE.BoxGeometry(3.2, 0.76, 0.56), whiteMat);
  credLeft.position.set(-3.6, 0.38, -4.65);
  credLeft.castShadow = true;
  credLeft.receiveShadow = true;
  officeGroup.add(credLeft);

  const bookColors = [0x3b82f6, 0xef4444, 0xf59e0b, 0x10b981, 0x8b5cf6, 0xec4899, 0x06b6d4];
  for (let i = 0; i < 11; i++) {
    const bh = 0.22 + (i % 3) * 0.05;
    const book = new THREE.Mesh(
      new THREE.BoxGeometry(0.06, bh, 0.22),
      new THREE.MeshStandardMaterial({ color: bookColors[i % bookColors.length], roughness: 0.65 })
    );
    book.position.set(-4.85 + i * 0.075, 0.76 + bh / 2, -4.65);
    book.castShadow = true;
    officeGroup.add(book);
  }

  // Miniature Glowing Server / Build Rack (Back-Right of TV)
  const rack = new THREE.Mesh(new THREE.BoxGeometry(0.72, 1.52, 0.62), darkMetalMat);
  rack.position.set(3.45, 0.76, -4.62);
  rack.castShadow = true;
  rack.receiveShadow = true;
  officeGroup.add(rack);

  const ledColors = [0x22d3ee, 0x34d399, 0x34d399, 0xf59e0b, 0x38bdf8, 0x34d399];
  for (let r = 0; r < 6; r++) {
    const blade = new THREE.Mesh(new THREE.BoxGeometry(0.62, 0.14, 0.04), metalMat);
    blade.position.set(3.45, 0.32 + r * 0.2, -4.3);
    officeGroup.add(blade);
    const ledMat = new THREE.MeshBasicMaterial({ color: ledColors[r] });
    const led = new THREE.Mesh(new THREE.BoxGeometry(0.07, 0.04, 0.02), ledMat);
    led.position.set(3.66, 0.32 + r * 0.2, -4.275);
    officeGroup.add(led);
    animRefs.serverLeds.push({ mat: ledMat, phase: r * 1.3, baseColor: ledColors[r] });
  }

  // Espresso Bar / Coffee Counter (Back-Right Corner)
  const coffeeCounter = new THREE.Mesh(new THREE.BoxGeometry(2.3, 0.86, 0.68), oakMat);
  coffeeCounter.position.set(6.55, 0.43, -4.55);
  coffeeCounter.castShadow = true;
  coffeeCounter.receiveShadow = true;
  officeGroup.add(coffeeCounter);

  const coffeeTop = new THREE.Mesh(new THREE.BoxGeometry(2.38, 0.06, 0.74), whiteMat);
  coffeeTop.position.set(6.55, 0.88, -4.55);
  coffeeTop.castShadow = true;
  officeGroup.add(coffeeTop);

  // Sleek Espresso Machine
  const espressoBody = new THREE.Mesh(new THREE.BoxGeometry(0.56, 0.46, 0.4), darkMetalMat);
  espressoBody.position.set(6.75, 1.14, -4.58);
  espressoBody.castShadow = true;
  officeGroup.add(espressoBody);

  const espressoAccent = new THREE.Mesh(new THREE.BoxGeometry(0.58, 0.08, 0.42), new THREE.MeshStandardMaterial({ color: 0xef4444, roughness: 0.3 }));
  espressoAccent.position.set(6.75, 1.36, -4.58);
  officeGroup.add(espressoAccent);

  // Stack of ceramic mugs on coffee counter
  for (const [mx, mz, col] of [[6.0, -4.45, 0xffffff], [6.18, -4.52, 0xfef08a], [6.34, -4.44, 0xbae6fd]]) {
    const mug = new THREE.Mesh(
      new THREE.CylinderGeometry(0.055, 0.05, 0.11, 10),
      new THREE.MeshStandardMaterial({ color: col, roughness: 0.3 })
    );
    mug.position.set(mx, 0.96, mz);
    mug.castShadow = true;
    officeGroup.add(mug);
  }

  // Rising animated coffee steam puffs
  const steamGeo = new THREE.SphereGeometry(0.055, 8, 8);
  for (let i = 0; i < 4; i++) {
    const sMat = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.45 });
    const puff = new THREE.Mesh(steamGeo, sMat);
    puff.position.set(6.75, 1.45 + i * 0.15, -4.45);
    officeGroup.add(puff);
    animRefs.steamPuffs.push({ mesh: puff, mat: sMat, basePos: new THREE.Vector3(6.75, 1.42, -4.42), phase: i * 1.55 });
  }

  // Office Water Cooler (Right wall)
  const coolerBase = new THREE.Mesh(new THREE.BoxGeometry(0.46, 0.88, 0.46), whiteMat);
  coolerBase.position.set(8.05, 0.44, -2.5);
  coolerBase.castShadow = true;
  officeGroup.add(coolerBase);
  const coolerJug = new THREE.Mesh(
    new THREE.CylinderGeometry(0.17, 0.17, 0.44, 14),
    new THREE.MeshStandardMaterial({ color: 0x38bdf8, transparent: true, opacity: 0.65, roughness: 0.15 })
  );
  coolerJug.position.set(8.05, 1.1, -2.5);
  officeGroup.add(coolerJug);

  // ---------- Collaboration Table & Cozy Lounge Sofa (Right Side) ----------
  const tableTop = new THREE.Mesh(new THREE.CylinderGeometry(0.95, 0.95, 0.07, 28), oakMat);
  tableTop.position.set(6.55, 0.72, 1.85);
  tableTop.castShadow = true;
  tableTop.receiveShadow = true;
  officeGroup.add(tableTop);
  const tableLeg = new THREE.Mesh(new THREE.CylinderGeometry(0.08, 0.26, 0.7, 16), darkMetalMat);
  tableLeg.position.set(6.55, 0.35, 1.85);
  officeGroup.add(tableLeg);

  // Small laptop & coffee mugs on collaboration table
  const colLaptop = new THREE.Mesh(new THREE.BoxGeometry(0.36, 0.025, 0.25), metalMat);
  colLaptop.position.set(6.3, 0.77, 1.72);
  colLaptop.rotation.y = 0.4;
  officeGroup.add(colLaptop);
  const colLid = new THREE.Mesh(new THREE.BoxGeometry(0.36, 0.22, 0.02), metalMat);
  colLid.position.set(6.23, 0.87, 1.62);
  colLid.rotation.y = 0.4;
  colLid.rotation.x = -0.25;
  officeGroup.add(colLid);

  // 3 minimalist stools around collaboration table
  for (const [sx, sz] of [[5.55, 1.5], [7.55, 1.5], [6.55, 0.75]]) {
    const stoolSeat = new THREE.Mesh(new THREE.CylinderGeometry(0.22, 0.22, 0.06, 16), whiteMat);
    stoolSeat.position.set(sx, 0.46, sz);
    stoolSeat.castShadow = true;
    officeGroup.add(stoolSeat);
    const stoolPost = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.12, 0.45, 10), metalMat);
    stoolPost.position.set(sx, 0.225, sz);
    officeGroup.add(stoolPost);
  }

  // Cozy Lounge Sofa (Front-Right)
  const sofaMat = new THREE.MeshStandardMaterial({ color: 0x3b82f6, roughness: 0.85 });
  const cushionMat = new THREE.MeshStandardMaterial({ color: 0xfbbf24, roughness: 0.85 });
  const sofaSeat = new THREE.Mesh(new THREE.BoxGeometry(2.15, 0.36, 0.82), sofaMat);
  sofaSeat.position.set(6.55, 0.24, 4.18);
  sofaSeat.castShadow = true;
  sofaSeat.receiveShadow = true;
  officeGroup.add(sofaSeat);
  const sofaBack = new THREE.Mesh(new THREE.BoxGeometry(2.15, 0.56, 0.22), sofaMat);
  sofaBack.position.set(6.55, 0.54, 4.48);
  sofaBack.castShadow = true;
  officeGroup.add(sofaBack);
  for (const ax of [5.52, 7.58]) {
    const arm = new THREE.Mesh(new THREE.BoxGeometry(0.18, 0.46, 0.82), sofaMat);
    arm.position.set(ax, 0.38, 4.18);
    arm.castShadow = true;
    officeGroup.add(arm);
  }
  const pillow = new THREE.Mesh(new THREE.BoxGeometry(0.32, 0.28, 0.14), cushionMat);
  pillow.position.set(5.86, 0.54, 4.26);
  pillow.rotation.z = 0.18;
  officeGroup.add(pillow);

  // ---------- Lush Potted Studio Plants ----------
  const plantSpots = [
    [-7.85, -4.35, 1.15, 0x9a4c32],
    [4.65, -4.45, 0.85, 0x334155],
    [-7.85, 4.25, 1.1, 0x9a4c32],
    [8.0, 4.25, 1.05, 0x334155],
    [-7.85, 0.0, 0.78, 0x334155],
  ];
  for (const [px, pz, sc, pcol] of plantSpots) {
    const pl = createLushPlant(sc, pcol);
    pl.group.position.set(px, 0, pz);
    officeGroup.add(pl.group);
    animRefs.foliageGroups.push({ foliage: pl.foliage, phase: px + pz });
  }

  // ---------- Detailed Personalized Workstations ----------
  const roleList = Object.values(ROLE_VISUALS);
  const deskRefs = [];

  DESK_SLOTS.forEach((slot, idx) => {
    const roleCfg = roleList[idx] || { color: 0x3b82f6, style: "code" };
    const accentMat = new THREE.MeshStandardMaterial({ color: roleCfg.color, roughness: 0.45 });
    const g = new THREE.Group();
    g.position.set(slot.x, 0, slot.z);
    g.rotation.y = slot.rotY;

    // Warm Oak Tabletop + sleek white modesty trim
    const top = new THREE.Mesh(new THREE.BoxGeometry(1.88, 0.075, 0.96), oakMat);
    top.position.y = 0.72;
    top.castShadow = true;
    top.receiveShadow = true;
    g.add(top);

    const modesty = new THREE.Mesh(new THREE.BoxGeometry(1.66, 0.24, 0.04), whiteMat);
    modesty.position.set(0, 0.56, -0.4);
    g.add(modesty);

    // Architectural metal legs + crossbar
    for (const lx of [-0.82, 0.82]) {
      for (const lz of [-0.38, 0.38]) {
        const leg = new THREE.Mesh(new THREE.BoxGeometry(0.055, 0.7, 0.055), darkMetalMat);
        leg.position.set(lx, 0.35, lz);
        leg.castShadow = true;
        g.add(leg);
      }
      const rail = new THREE.Mesh(new THREE.BoxGeometry(0.04, 0.04, 0.76), darkMetalMat);
      rail.position.set(lx, 0.12, 0);
      g.add(rail);
    }

    // Role-colored desk mat
    const matMesh = new THREE.Mesh(
      new THREE.BoxGeometry(0.92, 0.01, 0.4),
      new THREE.MeshStandardMaterial({ color: roleCfg.color, roughness: 0.85, transparent: true, opacity: 0.35 })
    );
    matMesh.position.set(0, 0.763, 0.14);
    g.add(matMesh);

    // Mechanical Keyboard + Mouse
    const kb = new THREE.Mesh(new THREE.BoxGeometry(0.46, 0.022, 0.16), darkMetalMat);
    kb.position.set(-0.06, 0.774, 0.14);
    g.add(kb);
    const mouse = new THREE.Mesh(new THREE.BoxGeometry(0.075, 0.022, 0.11), whiteMat);
    mouse.position.set(0.28, 0.774, 0.15);
    g.add(mouse);

    // Pre-built CanvasTextures for this desk's monitor states
    const textures = {
      idle: createMonitorTexture("idle", roleCfg.style, roleCfg.color),
      working: createMonitorTexture("working", roleCfg.style, roleCfg.color),
      done: createMonitorTexture("done", roleCfg.style, roleCfg.color),
      failed: createMonitorTexture("failed", roleCfg.style, roleCfg.color),
    };

    const screenMat = new THREE.MeshStandardMaterial({
      map: textures.idle,
      emissiveMap: textures.idle,
      emissive: 0xffffff,
      emissiveIntensity: 0.12,
      roughness: 0.22,
    });

    // Primary wide monitor
    const stand = new THREE.Mesh(new THREE.BoxGeometry(0.11, 0.2, 0.07), darkMetalMat);
    stand.position.set(-0.14, 0.85, -0.24);
    g.add(stand);

    const frame = new THREE.Mesh(new THREE.BoxGeometry(0.84, 0.47, 0.045), darkMetalMat);
    frame.position.set(-0.14, 1.07, -0.24);
    frame.castShadow = true;
    g.add(frame);

    const screen = new THREE.Mesh(new THREE.PlaneGeometry(0.76, 0.39), screenMat);
    screen.position.set(-0.14, 1.07, -0.214);
    g.add(screen);

    // Secondary angled side monitor (makes workstations feel like a real dev/art studio!)
    const sideFrame = new THREE.Mesh(new THREE.BoxGeometry(0.46, 0.38, 0.04), darkMetalMat);
    sideFrame.position.set(0.5, 1.03, -0.18);
    sideFrame.rotation.y = -0.34;
    sideFrame.castShadow = true;
    g.add(sideFrame);

    const sideScreen = new THREE.Mesh(new THREE.PlaneGeometry(0.4, 0.32), screenMat);
    sideScreen.position.set(0.49, 1.03, -0.158);
    sideScreen.rotation.y = -0.34;
    g.add(sideScreen);

    // Articulated Desk Lamp (lights up when working!)
    const lampBase = new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.1, 0.03, 12), darkMetalMat);
    lampBase.position.set(-0.74, 0.77, -0.24);
    g.add(lampBase);
    const lampArm = new THREE.Mesh(new THREE.CylinderGeometry(0.015, 0.015, 0.42, 8), darkMetalMat);
    lampArm.position.set(-0.74, 0.98, -0.22);
    lampArm.rotation.z = -0.18;
    g.add(lampArm);
    const lampBulbMat = new THREE.MeshStandardMaterial({
      color: 0xfef3c7,
      emissive: 0xfbbf24,
      emissiveIntensity: 0.15,
      roughness: 0.2,
    });
    const lampHead = new THREE.Mesh(new THREE.ConeGeometry(0.11, 0.14, 12), darkMetalMat);
    lampHead.position.set(-0.66, 1.15, -0.18);
    lampHead.rotation.z = 0.45;
    g.add(lampHead);
    const lampBulb = new THREE.Mesh(new THREE.SphereGeometry(0.045, 8, 8), lampBulbMat);
    lampBulb.position.set(-0.64, 1.11, -0.18);
    g.add(lampBulb);

    // Personalized desk props (coffee mug, notebook, drawing tablet or mini succulent)
    const mug = new THREE.Mesh(new THREE.CylinderGeometry(0.048, 0.042, 0.095, 10), accentMat);
    mug.position.set(0.68, 0.805, 0.22);
    mug.castShadow = true;
    g.add(mug);

    if (roleCfg.style === "art") {
      // Drawing pen tablet on left side of desk
      const tablet = new THREE.Mesh(new THREE.BoxGeometry(0.32, 0.018, 0.22), darkMetalMat);
      tablet.position.set(-0.64, 0.768, 0.16);
      tablet.rotation.y = 0.15;
      g.add(tablet);
    } else {
      // Open notebook + sticky note
      const notebook = new THREE.Mesh(new THREE.BoxGeometry(0.24, 0.02, 0.3), whiteMat);
      notebook.position.set(-0.64, 0.768, 0.16);
      notebook.rotation.y = 0.18;
      g.add(notebook);
      const sticky = new THREE.Mesh(
        new THREE.BoxGeometry(0.09, 0.006, 0.09),
        new THREE.MeshStandardMaterial({ color: 0xfef08a, roughness: 0.8 })
      );
      sticky.position.set(-0.56, 0.782, 0.2);
      g.add(sticky);
    }

    // Mini succulent on every other desk
    if (idx % 2 === 0) {
      const miniPot = new THREE.Mesh(new THREE.CylinderGeometry(0.055, 0.045, 0.08, 8), whiteMat);
      miniPot.position.set(0.75, 0.8, -0.02);
      g.add(miniPot);
      const miniSucc = new THREE.Mesh(
        new THREE.DodecahedronGeometry(0.06, 0),
        new THREE.MeshStandardMaterial({ color: 0x34d399, roughness: 0.6 })
      );
      miniSucc.position.set(0.75, 0.87, -0.02);
      g.add(miniSucc);
    }

    // Ergonomic Swivel Office Chair (with role-colored accent stripe & 5-star base)
    const chairGroup = new THREE.Group();
    chairGroup.position.set(0, 0, 0.68);
    const chairSeat = new THREE.Mesh(new THREE.BoxGeometry(0.54, 0.08, 0.5), whiteMat);
    chairSeat.position.y = 0.44;
    chairSeat.castShadow = true;
    chairGroup.add(chairSeat);

    const chairBack = new THREE.Mesh(new THREE.BoxGeometry(0.52, 0.54, 0.07), whiteMat);
    chairBack.position.set(0, 0.72, 0.22);
    chairBack.castShadow = true;
    chairGroup.add(chairBack);

    const chairStripe = new THREE.Mesh(new THREE.BoxGeometry(0.4, 0.08, 0.08), accentMat);
    chairStripe.position.set(0, 0.86, 0.22);
    chairGroup.add(chairStripe);

    for (const ax of [-0.27, 0.27]) {
      const armrest = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.04, 0.3), darkMetalMat);
      armrest.position.set(ax, 0.58, 0.04);
      chairGroup.add(armrest);
    }

    const chairPost = new THREE.Mesh(new THREE.CylinderGeometry(0.04, 0.04, 0.36, 10), darkMetalMat);
    chairPost.position.y = 0.22;
    chairGroup.add(chairPost);

    // 5-star caster legs
    for (let k = 0; k < 5; k++) {
      const ang = (k / 5) * Math.PI * 2;
      const spoke = new THREE.Mesh(new THREE.BoxGeometry(0.04, 0.035, 0.28), darkMetalMat);
      spoke.position.set(Math.sin(ang) * 0.13, 0.04, Math.cos(ang) * 0.13);
      spoke.rotation.y = ang;
      chairGroup.add(spoke);
    }
    g.add(chairGroup);

    // Floating data/spark motes above desk (visible when agent is working!)
    const deskMotes = [];
    for (let m = 0; m < 3; m++) {
      const mMat = new THREE.MeshBasicMaterial({ color: roleCfg.color, transparent: true, opacity: 0.0 });
      const mote = new THREE.Mesh(new THREE.OctahedronGeometry(0.055, 0), mMat);
      mote.position.set((m - 1) * 0.28, 1.45 + m * 0.16, -0.15);
      g.add(mote);
      deskMotes.push({ mesh: mote, mat: mMat, phase: m * 2.1 + idx });
    }

    officeGroup.add(g);

    const seatLocal = new THREE.Vector3(0, 0, 0.78);
    seatLocal.applyAxisAngle(new THREE.Vector3(0, 1, 0), slot.rotY);
    const seatWorld = new THREE.Vector3(slot.x + seatLocal.x, 0, slot.z + seatLocal.z);

    deskRefs.push({
      group: g,
      chairGroup,
      screenMat,
      textures,
      lampBulbMat,
      deskMotes,
      seatPos: seatWorld,
      faceYaw: slot.rotY + Math.PI,
      currentMode: "idle",
    });
  });

  scene.add(officeGroup);
  return { deskRefs, animRefs };
}

class AgentOffice3DController {
  constructor(canvasHostEl, overlayEl, onSelectAgent) {
    this.host = canvasHostEl;
    this.overlay = overlayEl;
    this.onSelectAgent = onSelectAgent;
    this.agents = new Map();
    this.selectedNodeId = null;
    this.clock = new THREE.Clock();
    this.raycaster = new THREE.Raycaster();
    this.pointer = new THREE.Vector2();
    this.disposed = false;

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x151e30);
    this.scene.fog = new THREE.Fog(0x151e30, 24, 46);

    const w = Math.max(300, this.host.clientWidth || 800);
    const h = Math.max(260, this.host.clientHeight || 420);
    this.camera = new THREE.PerspectiveCamera(40, w / h, 0.1, 100);
    this.camera.position.set(1.8, 6.2, 10.2);

    this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    this.renderer.setSize(w, h);
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.18;
    this.host.innerHTML = "";
    this.host.appendChild(this.renderer.domElement);

    // Warm, inviting twilight architectural studio lighting (dark mode without gloom)
    const hemi = new THREE.HemisphereLight(0xe2e8f0, 0x1e293b, 1.38);
    this.scene.add(hemi);

    const sun = new THREE.DirectionalLight(0xfff1d6, 1.25);
    sun.position.set(-9, 14, 9);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    sun.shadow.camera.near = 2;
    sun.shadow.camera.far = 38;
    sun.shadow.camera.left = -13;
    sun.shadow.camera.right = 13;
    sun.shadow.camera.top = 11;
    sun.shadow.camera.bottom = -11;
    sun.shadow.bias = -0.0004;
    this.scene.add(sun);

    // Soft cool twilight bounce from the left windows
    const windowFill = new THREE.DirectionalLight(0x7dd3fc, 0.62);
    windowFill.position.set(-12, 6, 0);
    this.scene.add(windowFill);

    // Warm golden ambient glow over the espresso bar & collaboration lounge
    const loungeGlow = new THREE.PointLight(0xffb86c, 2.4, 15, 1.4);
    loungeGlow.position.set(5.8, 3.0, -1.5);
    this.scene.add(loungeGlow);

    // Crisp overhead studio softbox over the main workstations
    const studioGlow = new THREE.PointLight(0xe0f2fe, 1.8, 18, 1.4);
    studioGlow.position.set(-1.2, 4.6, 0.4);
    this.scene.add(studioGlow);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.target.set(0, 0.75, -0.35);
    this.controls.minDistance = 5.2;
    this.controls.maxDistance = 24;
    this.controls.maxPolarAngle = Math.PI * 0.46;

    const env = buildOfficeEnvironment(this.scene);
    this.desks = env.deskRefs;
    this.animRefs = env.animRefs;
    this.navigator = new StudioNavigator();
    this._initAgents();
    this._bindEvents();
    this._animate();
  }

  _setAgentGoal(ag, gx, gz, faceYaw, poiAction) {
    const safe = isPointClear(gx, gz, this.navigator.obstacles, AGENT_RADIUS)
      ? { x: gx, z: gz }
      : resolveStaticCollisions({ x: gx, z: gz }, this.navigator.obstacles, AGENT_RADIUS + 0.02);
    ag.target.set(safe.x, 0, safe.z);
    if (faceYaw !== undefined) ag.targetFaceYaw = faceYaw;
    if (poiAction !== undefined) ag.poiAction = poiAction;
    ag.path = this.navigator.findPath(ag.parts.root.position.x, ag.parts.root.position.z, safe.x, safe.z);
    ag.stuckTimer = 0;
  }

  _initAgents() {
    let idx = 0;
    for (const [roleKey, cfg] of Object.entries(ROLE_VISUALS)) {
      const meshParts = createCharacterMesh(cfg.color, cfg.hat);
      const startPoi = STUDIO_POIS[idx % STUDIO_POIS.length];
      meshParts.root.position.copy(startPoi.pos);
      meshParts.root.rotation.y = startPoi.faceYaw;
      meshParts.root.userData.roleKey = roleKey;
      meshParts.root.traverse((obj) => {
        obj.userData.roleKey = roleKey;
      });
      this.scene.add(meshParts.root);

      const labelEl = document.createElement("button");
      labelEl.type = "button";
      labelEl.className = "office3d-bubble";
      labelEl.innerHTML = `<span class="o3d-dot"></span><span class="o3d-name">${cfg.label}</span><span class="o3d-task"></span>`;
      labelEl.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this._handleAgentPick(roleKey);
      });
      this.overlay.appendChild(labelEl);

      this.agents.set(roleKey, {
        roleKey,
        cfg,
        parts: meshParts,
        labelEl,
        status: "idle",
        primaryNode: null,
        isSelected: false,
        deskIdx: cfg.desk % this.desks.length,
        target: startPoi.pos.clone(),
        path: [],
        stuckTimer: 0,
        targetFaceYaw: startPoi.faceYaw,
        poiAction: startPoi.action,
        wanderTimer: 2.0 + idx * 0.9,
        bobPhase: idx * 1.15,
        blinkTimer: 1.5 + Math.random() * 4.0,
      });
      idx++;
    }
  }

  _bindEvents() {
    this._onResize = () => this.resize();
    window.addEventListener("resize", this._onResize);

    let downPos = { x: 0, y: 0 };
    this.renderer.domElement.addEventListener("pointerdown", (ev) => {
      downPos = { x: ev.clientX, y: ev.clientY };
    });
    this.renderer.domElement.addEventListener("pointerup", (ev) => {
      const dist = Math.hypot(ev.clientX - downPos.x, ev.clientY - downPos.y);
      if (dist > 6) return;
      const rect = this.renderer.domElement.getBoundingClientRect();
      this.pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
      this.pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
      this.raycaster.setFromCamera(this.pointer, this.camera);
      const hits = this.raycaster.intersectObjects(
        Array.from(this.agents.values()).map((a) => a.parts.root),
        true
      );
      if (hits.length) {
        const rk = hits[0].object.userData.roleKey;
        if (rk) this._handleAgentPick(rk);
      }
    });
  }

  _handleAgentPick(roleKey) {
    const ag = this.agents.get(roleKey);
    if (!ag) return;
    if (ag.primaryNode && typeof this.onSelectAgent === "function") {
      this.onSelectAgent(ag.primaryNode.id, roleKey);
    } else if (typeof this.onSelectAgent === "function") {
      this.onSelectAgent(null, roleKey);
    }
  }

  resetCamera() {
    this.camera.position.set(1.8, 6.2, 10.2);
    this.controls.target.set(0, 0.75, -0.35);
    this.controls.update();
  }

  resize() {
    if (this.disposed) return;
    const w = Math.max(260, this.host.clientWidth || 800);
    const h = Math.max(240, this.host.clientHeight || 420);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

  updateFromState(data, selectedNodeId) {
    this.selectedNodeId = selectedNodeId;
    const nodes = (data && data.nodes) || [];
    const byRole = new Map();

    for (const n of nodes) {
      let rk = n.role_key || "";
      if (!rk && (n.id === "PRODUCT-MANAGER" || n.id === "PR-SPEC")) rk = "product-manager";
      if (!rk) continue;
      if (!byRole.has(rk)) byRole.set(rk, []);
      byRole.get(rk).push(n);
    }

    const priority = { running: 5, failed: 4, ready: 3, completed: 2, merged: 2, blocked: 1, pending: 0 };
    let workingCount = 0;
    let doneCount = 0;

    for (const n of nodes) {
      if (n.status === "running") workingCount++;
      if (n.status === "completed" || n.status === "merged") doneCount++;
    }

    // Update live wall dashboard TV
    if (this.animRefs && this.animRefs.wallTv && data && data.project) {
      this.animRefs.wallTv.draw(
        data.project.display_name || data.project.name || "AGENT STUDIO",
        data.project.version || "STANDBY",
        workingCount,
        doneCount,
        nodes.length
      );
    }

    for (const [rk, ag] of this.agents.entries()) {
      const list = byRole.get(rk) || [];
      list.sort((a, b) => (priority[b.status] || 0) - (priority[a.status] || 0));
      const best = list[0] || null;
      ag.primaryNode = best;

      const prevStatus = ag.status;
      if (!best) {
        ag.status = "idle";
      } else if (best.status === "running") {
        ag.status = "working";
      } else if (best.status === "failed") {
        ag.status = "failed";
      } else if (best.status === "completed" || best.status === "merged") {
        ag.status = "done";
      } else if (best.status === "ready") {
        ag.status = "ready";
      } else {
        ag.status = "idle";
      }

      // Desk monitor texture & lamp glow reflect live status
      const desk = this.desks[ag.deskIdx];
      if (desk) {
        const mode =
          ag.status === "working"
            ? "working"
            : ag.status === "done"
              ? "done"
              : ag.status === "failed"
                ? "failed"
                : "idle";
        if (desk.currentMode !== mode) {
          desk.currentMode = mode;
          const tex = desk.textures[mode] || desk.textures.idle;
          desk.screenMat.map = tex;
          desk.screenMat.emissiveMap = tex;
          desk.screenMat.needsUpdate = true;
        }
        desk.screenMat.emissiveIntensity =
          mode === "working" ? 1.0 : mode === "failed" ? 0.85 : mode === "done" ? 0.65 : 0.36;
        desk.lampBulbMat.emissiveIntensity = mode === "working" ? 1.65 : 0.72;
      }

      // Update floating bubble badge text
      const taskEl = ag.labelEl.querySelector(".o3d-task");
      const isSel = Boolean(best && best.id === selectedNodeId);
      ag.isSelected = isSel;
      ag.labelEl.className = `office3d-bubble status-${ag.status}${isSel ? " is-selected" : ""}`;
      if (best && (ag.status === "working" || ag.status === "failed" || isSel)) {
        const activeSub = (best.substeps || []).find((s) => s.status === "running");
        taskEl.textContent =
          ag.status === "working"
            ? activeSub
              ? `${best.id} · ${activeSub.label}`
              : `${best.id} · Working`
            : ag.status === "failed"
              ? `${best.id} !`
              : best.id;
      } else if (best && ag.status === "done") {
        taskEl.textContent = "✓";
      } else {
        taskEl.textContent = "";
      }

      if ((ag.status === "working" || ag.status === "failed") && prevStatus !== ag.status && desk) {
        this._setAgentGoal(ag, desk.seatPos.x, desk.seatPos.z, desk.faceYaw, "desk");
      }
    }
  }

  _animate() {
    if (this.disposed) return;
    requestAnimationFrame(() => this._animate());

    const dt = Math.min(0.05, this.clock.getDelta());
    const t = this.clock.elapsedTime;
    const w = this.host.clientWidth || 1;
    const h = this.host.clientHeight || 1;

    // 1. Ambient Studio Life (blinking server LEDs, rising espresso steam, swaying plants)
    if (this.animRefs) {
      for (const led of this.animRefs.serverLeds) {
        const pulse = Math.sin(t * 5.2 + led.phase) > -0.2;
        led.mat.color.setHex(pulse ? led.baseColor : 0x1e293b);
      }
      for (const sp of this.animRefs.steamPuffs) {
        const cycle = (t * 0.55 + sp.phase) % 1.0;
        sp.mesh.position.set(
          sp.basePos.x + Math.sin(t * 2.4 + sp.phase) * 0.06,
          sp.basePos.y + cycle * 0.65,
          sp.basePos.z + Math.cos(t * 1.8 + sp.phase) * 0.04
        );
        const s = 0.65 + cycle * 1.1;
        sp.mesh.scale.set(s, s, s);
        sp.mat.opacity = Math.sin(cycle * Math.PI) * 0.38;
      }
      for (const fl of this.animRefs.foliageGroups) {
        fl.foliage.rotation.z = Math.sin(t * 1.1 + fl.phase) * 0.028;
        fl.foliage.rotation.x = Math.cos(t * 0.85 + fl.phase) * 0.02;
      }
    }

    const agentArr = Array.from(this.agents.values());

    // 2. Agents Movement, Typing, POI Activities & Social Interactions
    for (const ag of agentArr) {
      const root = ag.parts.root;
      const desk = this.desks[ag.deskIdx];

      // Floating selection halo pulse
      ag.parts.ringMat.opacity = ag.isSelected ? 0.55 + Math.sin(t * 4.5) * 0.2 : 0.0;
      if (ag.isSelected) {
        const rs = 1.0 + Math.sin(t * 4.5) * 0.06;
        ag.parts.selectRing.scale.set(rs, rs, 1);
      }

      // Natural periodic eye blinking
      ag.blinkTimer -= dt;
      if (ag.blinkTimer <= 0) {
        ag.blinkTimer = 2.4 + Math.random() * 4.2;
      }
      ag.parts.eyeGroup.scale.y = ag.blinkTimer < 0.11 ? 0.12 : 1.0;

      // Desk floating spark motes when working
      if (desk && desk.deskMotes) {
        for (const m of desk.deskMotes) {
          if (ag.status === "working") {
            const cyc = (t * 0.7 + m.phase) % 1.0;
            m.mesh.position.y = 1.35 + cyc * 0.72;
            m.mesh.rotation.y = t * 2.4 + m.phase;
            m.mat.opacity = Math.sin(cyc * Math.PI) * 0.72;
          } else {
            m.mat.opacity = 0.0;
          }
        }
      }

      if (ag.status === "working" || ag.status === "failed") {
        if (desk && ag.target.distanceTo(desk.seatPos) > 0.12) {
          this._setAgentGoal(ag, desk.seatPos.x, desk.seatPos.z, desk.faceYaw, "desk");
        }
      } else {
        ag.wanderTimer -= dt;
        if (ag.wanderTimer <= 0) {
          ag.wanderTimer = 4.5 + Math.random() * 5.5;
          let gx = ag.target.x;
          let gz = ag.target.z;
          let fy = ag.targetFaceYaw;
          let act = ag.poiAction;
          // Ready agents prefer lingering near their desk or whiteboard
          if (ag.status === "ready" && Math.random() < 0.55 && desk) {
            gx = desk.seatPos.x + (Math.random() - 0.5) * 0.7;
            gz = desk.seatPos.z + (Math.random() - 0.5) * 0.5;
            fy = desk.faceYaw;
            act = "ready";
          } else {
            // Pick a POI that isn't already crowded by another agent
            let chosen = STUDIO_POIS[Math.floor(Math.random() * STUDIO_POIS.length)];
            for (let tries = 0; tries < 5; tries++) {
              const cand = STUDIO_POIS[Math.floor(Math.random() * STUDIO_POIS.length)];
              const crowded = agentArr.some(
                (other) => other !== ag && other.target.distanceTo(cand.pos) < 0.75
              );
              if (!crowded) {
                chosen = cand;
                break;
              }
            }
            gx = chosen.pos.x + (Math.random() - 0.5) * 0.32;
            gz = chosen.pos.z + (Math.random() - 0.5) * 0.32;
            fy = chosen.faceYaw;
            act = chosen.action;
          }
          this._setAgentGoal(ag, gx, gz, fy, act);
        }
      }

      const distToGoal = Math.hypot(ag.target.x - root.position.x, ag.target.z - root.position.z);
      if (distToGoal > 0.09) {
        if (!ag.path || !ag.path.length) {
          ag.path = this.navigator.findPath(root.position.x, root.position.z, ag.target.x, ag.target.z);
        }
        const peers = [];
        for (let pi = 0; pi < agentArr.length; pi++) {
          const other = agentArr[pi];
          if (other !== ag) peers.push(other.parts.root.position);
        }
        const speed = ag.status === "working" ? 2.6 : 1.95;
        const stepRes = this.navigator.stepAgent(root.position, ag.path, peers, speed, dt);
        const moved = Math.hypot(stepRes.vx, stepRes.vz);
        root.position.x = stepRes.x;
        root.position.z = stepRes.z;

        if (moved < speed * dt * 0.12 && !stepRes.arrived) {
          ag.stuckTimer += dt;
          if (ag.stuckTimer > 1.2) {
            ag.path = this.navigator.findPath(root.position.x, root.position.z, ag.target.x, ag.target.z);
            ag.stuckTimer = 0;
          }
        } else {
          ag.stuckTimer = 0;
        }

        if (moved > 1e-4) {
          const desiredYaw = Math.atan2(stepRes.vx, stepRes.vz);
          let diff = desiredYaw - root.rotation.y;
          while (diff > Math.PI) diff -= Math.PI * 2;
          while (diff < -Math.PI) diff += Math.PI * 2;
          root.rotation.y += diff * Math.min(1, dt * 8.5);
        }

        const swing = Math.sin(t * 10.5 + ag.bobPhase) * 0.55;
        ag.parts.leftLeg.rotation.x = swing;
        ag.parts.rightLeg.rotation.x = -swing;
        ag.parts.leftArm.rotation.x = -swing * 0.8;
        ag.parts.rightArm.rotation.x = swing * 0.8;
        ag.parts.leftArm.rotation.z = 0;
        ag.parts.rightArm.rotation.z = 0;
        root.position.y = Math.abs(Math.sin(t * 10.5 + ag.bobPhase)) * 0.065;
      } else if (ag.status === "working") {
        // Seated typing vigorously at workstation!
        let diff = desk.faceYaw - root.rotation.y;
        while (diff > Math.PI) diff -= Math.PI * 2;
        while (diff < -Math.PI) diff += Math.PI * 2;
        root.rotation.y += diff * Math.min(1, dt * 8);
        root.position.y = -0.14;
        ag.parts.leftLeg.rotation.x = -Math.PI * 0.42;
        ag.parts.rightLeg.rotation.x = -Math.PI * 0.42;
        ag.parts.leftArm.rotation.x = -1.08 + Math.sin(t * 15 + ag.bobPhase) * 0.16;
        ag.parts.rightArm.rotation.x = -1.08 + Math.cos(t * 15 + ag.bobPhase) * 0.16;
        ag.parts.leftArm.rotation.z = 0.08;
        ag.parts.rightArm.rotation.z = -0.08;
        ag.parts.headGroup.rotation.y = Math.sin(t * 2.0 + ag.bobPhase) * 0.22;
        ag.parts.headGroup.rotation.x = 0.06 + Math.sin(t * 4.0 + ag.bobPhase) * 0.03;
      } else if (ag.status === "failed") {
        // Worried head-shake at desk
        let diff = desk.faceYaw - root.rotation.y;
        while (diff > Math.PI) diff -= Math.PI * 2;
        while (diff < -Math.PI) diff += Math.PI * 2;
        root.rotation.y += diff * Math.min(1, dt * 8);
        root.position.y = -0.14;
        ag.parts.leftLeg.rotation.x = -Math.PI * 0.42;
        ag.parts.rightLeg.rotation.x = -Math.PI * 0.42;
        ag.parts.leftArm.rotation.x = -0.5;
        ag.parts.rightArm.rotation.x = -0.5;
        ag.parts.headGroup.rotation.y = Math.sin(t * 7.0 + ag.bobPhase) * 0.24;
      } else {
        // Check if another idle agent is nearby to face and chat with!
        let desiredYaw = ag.targetFaceYaw;
        let chatting = false;
        for (const other of agentArr) {
          if (other === ag || other.status === "working" || other.status === "failed") continue;
          const dPeer = root.position.distanceTo(other.parts.root.position);
          if (dPeer < 2.2) {
            desiredYaw = Math.atan2(
              other.parts.root.position.x - root.position.x,
              other.parts.root.position.z - root.position.z
            );
            chatting = true;
            break;
          }
        }
        let diff = desiredYaw - root.rotation.y;
        while (diff > Math.PI) diff -= Math.PI * 2;
        while (diff < -Math.PI) diff += Math.PI * 2;
        root.rotation.y += diff * Math.min(1, dt * 5);

        ag.parts.leftLeg.rotation.x *= 0.85;
        ag.parts.rightLeg.rotation.x *= 0.85;

        if (ag.status === "done") {
          // Cheerful bounce & occasional happy wave
          root.position.y = Math.abs(Math.sin(t * 4.2 + ag.bobPhase)) * 0.09;
          ag.parts.leftArm.rotation.x *= 0.85;
          ag.parts.rightArm.rotation.x = -0.35 + Math.sin(t * 5.0 + ag.bobPhase) * 0.35;
          ag.parts.rightArm.rotation.z = -0.45 + Math.sin(t * 6.0 + ag.bobPhase) * 0.25;
          ag.parts.headGroup.rotation.y = Math.sin(t * 1.6 + ag.bobPhase) * 0.22;
        } else if (ag.poiAction === "board") {
          // Pointing / gesturing at Sprint Whiteboard
          root.position.y = Math.sin(t * 2.2 + ag.bobPhase) * 0.015;
          ag.parts.rightArm.rotation.x = -1.15 + Math.sin(t * 3.0 + ag.bobPhase) * 0.18;
          ag.parts.leftArm.rotation.x *= 0.85;
          ag.parts.headGroup.rotation.y = Math.sin(t * 1.4 + ag.bobPhase) * 0.28;
        } else if (chatting) {
          // Expressive hand gestures & nodding while chatting with a coworker
          root.position.y = Math.abs(Math.sin(t * 3.2 + ag.bobPhase)) * 0.03;
          ag.parts.leftArm.rotation.x = -0.45 + Math.sin(t * 4.5 + ag.bobPhase) * 0.22;
          ag.parts.rightArm.rotation.x = -0.45 + Math.cos(t * 4.5 + ag.bobPhase) * 0.22;
          ag.parts.headGroup.rotation.x = Math.sin(t * 4.0 + ag.bobPhase) * 0.08;
          ag.parts.headGroup.rotation.y = Math.sin(t * 1.5 + ag.bobPhase) * 0.15;
        } else {
          // Relaxed breathing & looking around
          root.position.y = Math.sin(t * 2.0 + ag.bobPhase) * 0.015;
          ag.parts.leftArm.rotation.x *= 0.85;
          ag.parts.rightArm.rotation.x *= 0.85;
          ag.parts.leftArm.rotation.z *= 0.85;
          ag.parts.rightArm.rotation.z *= 0.85;
          ag.parts.headGroup.rotation.y = Math.sin(t * 1.3 + ag.bobPhase) * 0.28;
          ag.parts.headGroup.rotation.x = 0;
        }
      }

      // Project 3D head position -> 2D overlay speech bubble
      const headWorld = new THREE.Vector3(root.position.x, root.position.y + 1.88, root.position.z);
      headWorld.project(this.camera);
      if (headWorld.z > 1) {
        ag.labelEl.style.display = "none";
      } else {
        const sx = (headWorld.x * 0.5 + 0.5) * w;
        const sy = (-headWorld.y * 0.5 + 0.5) * h;
        ag.labelEl.style.display = "";
        ag.labelEl.style.transform = `translate(-50%, -100%) translate(${sx.toFixed(1)}px, ${sy.toFixed(1)}px)`;
      }
    }

    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }
}

window.createAgentOffice3D = (canvasHostEl, overlayEl, onSelectAgent) =>
  new AgentOffice3DController(canvasHostEl, overlayEl, onSelectAgent);

window.dispatchEvent(new CustomEvent("office3d-ready"));
