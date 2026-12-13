/**
 * 2D Navigation Grid (8-dir A* with no corner-cutting), analytical line-of-sight
 * path smoothing, dynamic agent-to-agent avoidance, and hard obstacle collision
 * resolution for the 3D Agent Studio.
 *
 * Pure ES module with zero Three.js/DOM dependencies so it runs both in the
 * browser (imported by office3d.js) and in Node.js verification tests.
 */

export const STUDIO_BOUNDS = Object.freeze({
  minX: -8.1,
  maxX: 8.1,
  minZ: -4.65,
  maxZ: 4.65,
});

export const AGENT_RADIUS = 0.28;
export const NAV_MARGIN = 0.09; // Extra clearance during A* planning so agents don't graze corners

// Desk coordinates (x, z, facingYaw) inside the 18x12 architectural studio
export const DESK_SLOTS = [
  { x: -6.0, z: -2.6, rotY: 0 },       // 0: PM
  { x: -3.0, z: -2.6, rotY: 0 },       // 1: Architect
  { x: 0.0, z: -2.8, rotY: 0 },        // 2: Orchestrator (center lead desk)
  { x: -5.5, z: 1.5, rotY: Math.PI },  // 3: Implementer
  { x: -2.4, z: 1.5, rotY: Math.PI },  // 4: Technical Artist
  { x: 0.7, z: 1.5, rotY: Math.PI },   // 5: Character Artist
  { x: 3.8, z: 1.5, rotY: Math.PI },   // 6: Designer
  { x: 3.1, z: -2.6, rotY: 0 },        // 7: Art Reviewer
  { x: 5.9, z: -2.6, rotY: 0 },        // 8: Code Reviewer
];

// Meaningful Studio Points of Interest (guaranteed clear of all furniture + agent radius)
export const STUDIO_POI_SPECS = [
  { x: -4.4, z: -3.92, faceYaw: Math.PI, action: "board" },       // Sprint Whiteboard left
  { x: -2.6, z: -3.92, faceYaw: Math.PI, action: "board" },       // Sprint Whiteboard right
  { x: 0.0, z: -4.05, faceYaw: Math.PI, action: "tv" },           // Wall Status TV
  { x: 6.55, z: -3.65, faceYaw: Math.PI, action: "coffee" },      // Espresso Bar
  { x: 7.25, z: -2.5, faceYaw: Math.PI * 0.5, action: "cooler" }, // Water Cooler
  { x: 6.55, z: 0.12, faceYaw: 0, action: "collab" },             // Collab Table North
  { x: 7.75, z: 2.35, faceYaw: -Math.PI * 0.5, action: "collab" },// Collab Table East
  { x: 5.15, z: 2.35, faceYaw: Math.PI * 0.5, action: "collab" }, // Collab Table West
  { x: 6.55, z: 3.3, faceYaw: Math.PI, action: "lounge" },        // Lounge Sofa
  { x: -7.1, z: -0.45, faceYaw: -Math.PI * 0.5, action: "window" },// Sunlit Window
  { x: -3.8, z: -0.55, faceYaw: 0.2, action: "chat" },            // Center aisle left
  { x: -0.6, z: -0.55, faceYaw: -0.2, action: "chat" },           // Center aisle mid
  { x: 2.6, z: -0.55, faceYaw: 0.3, action: "chat" },             // Center aisle right
  { x: -1.5, z: 3.55, faceYaw: Math.PI, action: "chat" },         // Front walkway
  { x: 2.2, z: 3.55, faceYaw: Math.PI, action: "chat" },          // Front walkway right
];

// Exact furniture collision shapes matching buildOfficeEnvironment() in office3d.js
export function buildStudioObstacles() {
  const obstacles = [
    // Bookshelf credenza under whiteboard (3.2 x 0.56 at -3.6, -4.65)
    { id: "credenza", type: "box", minX: -5.22, maxX: -1.98, minZ: -4.96, maxZ: -4.35 },
    // Glowing server rack (0.72 x 0.62 at 3.45, -4.62)
    { id: "server-rack", type: "box", minX: 3.07, maxX: 3.83, minZ: -4.96, maxZ: -4.29 },
    // Espresso bar counter (2.38 x 0.74 at 6.55, -4.55)
    { id: "espresso-bar", type: "box", minX: 5.34, maxX: 7.76, minZ: -4.95, maxZ: -4.16 },
    // Water cooler (0.46 x 0.46 at 8.05, -2.5)
    { id: "water-cooler", type: "box", minX: 7.80, maxX: 8.32, minZ: -2.75, maxZ: -2.25 },
    // Collaboration table (radius 0.95 at 6.55, 1.85) + 3 stools
    { id: "collab-table", type: "circle", x: 6.55, z: 1.85, r: 0.96 },
    { id: "stool-w", type: "circle", x: 5.55, z: 1.5, r: 0.24 },
    { id: "stool-e", type: "circle", x: 7.55, z: 1.5, r: 0.24 },
    { id: "stool-n", type: "circle", x: 6.55, z: 0.75, r: 0.24 },
    // Lounge sofa (2.15 x 0.88 at 6.55, 4.18)
    { id: "lounge-sofa", type: "box", minX: 5.45, maxX: 7.65, minZ: 3.75, maxZ: 4.65 },
    // 5 potted studio plants
    { id: "plant-nw", type: "circle", x: -7.85, z: -4.35, r: 0.36 },
    { id: "plant-ne", type: "circle", x: 4.65, z: -4.45, r: 0.28 },
    { id: "plant-sw", type: "circle", x: -7.85, z: 4.25, r: 0.34 },
    { id: "plant-se", type: "circle", x: 8.0, z: 4.25, r: 0.32 },
    { id: "plant-w", type: "circle", x: -7.85, z: 0.0, r: 0.26 },
  ];

  // 9 Workstations (1.88 x 0.96 tabletop; rotY is 0 or PI so all are axis-aligned)
  DESK_SLOTS.forEach((slot, idx) => {
    obstacles.push({
      id: `desk-${idx}`,
      type: "box",
      deskIdx: idx,
      minX: slot.x - 0.94,
      maxX: slot.x + 0.94,
      minZ: slot.z - 0.48,
      maxZ: slot.z + 0.48,
    });
  });

  return obstacles;
}

export function pointHitsObstacle(x, z, obs, radius = 0) {
  if (obs.type === "circle") {
    const dx = x - obs.x;
    const dz = z - obs.z;
    const lim = obs.r + radius;
    return dx * dx + dz * dz < lim * lim;
  }
  // Box vs circle distance test (exact rounded-AABB)
  const cx = Math.max(obs.minX, Math.min(x, obs.maxX));
  const cz = Math.max(obs.minZ, Math.min(z, obs.maxZ));
  const dx = x - cx;
  const dz = z - cz;
  return dx * dx + dz * dz < radius * radius;
}

export function isPointClear(x, z, obstacles, radius = AGENT_RADIUS, bounds = STUDIO_BOUNDS) {
  if (x < bounds.minX + radius || x > bounds.maxX - radius || z < bounds.minZ + radius || z > bounds.maxZ - radius) {
    return false;
  }
  for (let i = 0; i < obstacles.length; i++) {
    if (pointHitsObstacle(x, z, obstacles[i], radius)) return false;
  }
  return true;
}

export function isSegmentClear(ax, az, bx, bz, obstacles, radius = AGENT_RADIUS, stepLen = 0.14) {
  const dx = bx - ax;
  const dz = bz - az;
  const dist = Math.hypot(dx, dz);
  const steps = Math.max(1, Math.ceil(dist / stepLen));
  for (let i = 0; i <= steps; i++) {
    const u = i / steps;
    if (!isPointClear(ax + dx * u, az + dz * u, obstacles, radius)) return false;
  }
  return true;
}

/**
 * Push a 2D point out of any overlapping static obstacle or wall boundary.
 * Guarantees hard zero-penetration even when dynamic peer-avoidance steers an agent.
 */
export function resolveStaticCollisions(pos, obstacles, radius = AGENT_RADIUS, bounds = STUDIO_BOUNDS) {
  let x = Math.max(bounds.minX + radius, Math.min(pos.x, bounds.maxX - radius));
  let z = Math.max(bounds.minZ + radius, Math.min(pos.z, bounds.maxZ - radius));

  // Two relaxation passes handle corner intersections between neighboring obstacles
  for (let pass = 0; pass < 2; pass++) {
    for (let i = 0; i < obstacles.length; i++) {
      const obs = obstacles[i];
      if (obs.type === "circle") {
        const dx = x - obs.x;
        const dz = z - obs.z;
        const d2 = dx * dx + dz * dz;
        const minDist = obs.r + radius;
        if (d2 < minDist * minDist) {
          const d = Math.sqrt(d2);
          if (d > 1e-5) {
            const push = minDist - d + 0.002;
            x += (dx / d) * push;
            z += (dz / d) * push;
          } else {
            x += minDist;
          }
        }
      } else {
        const cx = Math.max(obs.minX, Math.min(x, obs.maxX));
        const cz = Math.max(obs.minZ, Math.min(z, obs.maxZ));
        const dx = x - cx;
        const dz = z - cz;
        const d2 = dx * dx + dz * dz;
        if (d2 === 0) {
          // Point is strictly inside box: push out along nearest face
          const dLeft = Math.abs(x - obs.minX);
          const dRight = Math.abs(obs.maxX - x);
          const dTop = Math.abs(z - obs.minZ);
          const dBot = Math.abs(obs.maxZ - z);
          const m = Math.min(dLeft, dRight, dTop, dBot);
          if (m === dLeft) x = obs.minX - radius - 0.002;
          else if (m === dRight) x = obs.maxX + radius + 0.002;
          else if (m === dTop) z = obs.minZ - radius - 0.002;
          else z = obs.maxZ + radius + 0.002;
        } else if (d2 < radius * radius) {
          const d = Math.sqrt(d2);
          const push = radius - d + 0.002;
          x += (dx / d) * push;
          z += (dz / d) * push;
        }
      }
    }
    x = Math.max(bounds.minX + radius, Math.min(x, bounds.maxX - radius));
    z = Math.max(bounds.minZ + radius, Math.min(z, bounds.maxZ - radius));
  }

  return { x, z };
}

export class StudioNavigator {
  constructor(obstacles = buildStudioObstacles(), options = {}) {
    this.obstacles = obstacles;
    this.bounds = options.bounds || STUDIO_BOUNDS;
    this.agentRadius = options.agentRadius ?? AGENT_RADIUS;
    this.navRadius = this.agentRadius + (options.margin ?? NAV_MARGIN);
    this.cellSize = options.cellSize ?? 0.22;

    this.cols = Math.ceil((this.bounds.maxX - this.bounds.minX) / this.cellSize) + 1;
    this.rows = Math.ceil((this.bounds.maxZ - this.bounds.minZ) / this.cellSize) + 1;
    this.blocked = new Uint8Array(this.cols * this.rows);
    this.proximityCost = new Float32Array(this.cols * this.rows);

    this._buildGrid();
  }

  _idx(c, r) {
    return r * this.cols + c;
  }

  _worldToCell(x, z) {
    const c = Math.max(0, Math.min(this.cols - 1, Math.round((x - this.bounds.minX) / this.cellSize)));
    const r = Math.max(0, Math.min(this.rows - 1, Math.round((z - this.bounds.minZ) / this.cellSize)));
    return { c, r };
  }

  _cellToWorld(c, r) {
    return {
      x: this.bounds.minX + c * this.cellSize,
      z: this.bounds.minZ + r * this.cellSize,
    };
  }

  _buildGrid() {
    const softRadius = this.navRadius + 0.28;
    for (let r = 0; r < this.rows; r++) {
      for (let c = 0; c < this.cols; c++) {
        const { x, z } = this._cellToWorld(c, r);
        const idx = this._idx(c, r);
        if (!isPointClear(x, z, this.obstacles, this.navRadius, this.bounds)) {
          this.blocked[idx] = 1;
        } else if (!isPointClear(x, z, this.obstacles, softRadius, this.bounds)) {
          // Gentle penalty near furniture so agents prefer walking centered in aisles
          this.proximityCost[idx] = 0.35;
        }
      }
    }
  }

  _findNearestWalkableCell(startC, startR) {
    if (!this.blocked[this._idx(startC, startR)]) return { c: startC, r: startR };
    for (let rad = 1; rad <= 12; rad++) {
      let best = null;
      let bestD2 = Infinity;
      for (let dr = -rad; dr <= rad; dr++) {
        for (let dc = -rad; dc <= rad; dc++) {
          if (Math.abs(dr) !== rad && Math.abs(dc) !== rad) continue;
          const nc = startC + dc;
          const nr = startR + dr;
          if (nc < 0 || nc >= this.cols || nr < 0 || nr >= this.rows) continue;
          if (this.blocked[this._idx(nc, nr)]) continue;
          const d2 = dc * dc + dr * dr;
          if (d2 < bestD2) {
            bestD2 = d2;
            best = { c: nc, r: nr };
          }
        }
      }
      if (best) return best;
    }
    return null;
  }

  /**
   * Find a smooth, obstacle-free 2D path from (startX, startZ) to (goalX, goalZ).
   * Returns an array of { x, z } waypoints (excluding start, ending at goal).
   */
  findPath(startX, startZ, goalX, goalZ) {
    // Clamp goal to safe collision-free position (allow approaching tight desk seats cleanly)
    const goalSafe = isPointClear(goalX, goalZ, this.obstacles, this.agentRadius, this.bounds)
      ? { x: goalX, z: goalZ }
      : resolveStaticCollisions({ x: goalX, z: goalZ }, this.obstacles, this.agentRadius + 0.02, this.bounds);

    // Fast path: direct line-of-sight is completely clear
    if (isSegmentClear(startX, startZ, goalSafe.x, goalSafe.z, this.obstacles, this.navRadius)) {
      return [goalSafe];
    }

    const sRaw = this._worldToCell(startX, startZ);
    const gRaw = this._worldToCell(goalSafe.x, goalSafe.z);
    const sCell = this._findNearestWalkableCell(sRaw.c, sRaw.r);
    const gCell = this._findNearestWalkableCell(gRaw.c, gRaw.r);
    if (!sCell || !gCell) {
      return [goalSafe];
    }

    const total = this.cols * this.rows;
    const gScore = new Float32Array(total);
    gScore.fill(Infinity);
    const fScore = new Float32Array(total);
    fScore.fill(Infinity);
    const cameFrom = new Int32Array(total);
    cameFrom.fill(-1);
    const closed = new Uint8Array(total);
    const inOpen = new Uint8Array(total);

    const startIdx = this._idx(sCell.c, sCell.r);
    const goalIdx = this._idx(gCell.c, gCell.r);
    gScore[startIdx] = 0;
    fScore[startIdx] = Math.hypot(gCell.c - sCell.c, gCell.r - sCell.r);

    // Lightweight binary min-heap on fScore
    const heap = [startIdx];
    inOpen[startIdx] = 1;

    const heapPush = (node) => {
      heap.push(node);
      let i = heap.length - 1;
      while (i > 0) {
        const p = (i - 1) >> 1;
        if (fScore[heap[p]] <= fScore[heap[i]]) break;
        const tmp = heap[p];
        heap[p] = heap[i];
        heap[i] = tmp;
        i = p;
      }
    };
    const heapPop = () => {
      const top = heap[0];
      const last = heap.pop();
      if (heap.length > 0) {
        heap[0] = last;
        let i = 0;
        const n = heap.length;
        while (true) {
          let smallest = i;
          const l = (i << 1) + 1;
          const r = l + 1;
          if (l < n && fScore[heap[l]] < fScore[heap[smallest]]) smallest = l;
          if (r < n && fScore[heap[r]] < fScore[heap[smallest]]) smallest = r;
          if (smallest === i) break;
          const tmp = heap[i];
          heap[i] = heap[smallest];
          heap[smallest] = tmp;
          i = smallest;
        }
      }
      return top;
    };

    const DIRS = [
      [1, 0, 1],
      [-1, 0, 1],
      [0, 1, 1],
      [0, -1, 1],
      [1, 1, Math.SQRT2],
      [1, -1, Math.SQRT2],
      [-1, 1, Math.SQRT2],
      [-1, -1, Math.SQRT2],
    ];

    let found = false;
    while (heap.length > 0) {
      const cur = heapPop();
      if (closed[cur]) continue;
      if (cur === goalIdx) {
        found = true;
        break;
      }
      closed[cur] = 1;
      const curC = cur % this.cols;
      const curR = (cur - curC) / this.cols;

      for (let d = 0; d < 8; d++) {
        const dc = DIRS[d][0];
        const dr = DIRS[d][1];
        const nc = curC + dc;
        const nr = curR + dr;
        if (nc < 0 || nc >= this.cols || nr < 0 || nr >= this.rows) continue;
        const nIdx = this._idx(nc, nr);
        if (closed[nIdx] || this.blocked[nIdx]) continue;
        // Strict anti-corner-cutting: diagonal move requires both cardinal neighbors open
        if (dc !== 0 && dr !== 0) {
          if (this.blocked[this._idx(curC + dc, curR)] || this.blocked[this._idx(curC, curR + dr)]) {
            continue;
          }
        }
        const tentative = gScore[cur] + DIRS[d][2] + this.proximityCost[nIdx];
        if (tentative < gScore[nIdx]) {
          cameFrom[nIdx] = cur;
          gScore[nIdx] = tentative;
          fScore[nIdx] = tentative + Math.hypot(gCell.c - nc, gCell.r - nr);
          heapPush(nIdx);
          inOpen[nIdx] = 1;
        }
      }
    }

    if (!found) {
      return [goalSafe];
    }

    // Reconstruct grid path
    const rawPts = [];
    let cur = goalIdx;
    while (cur !== -1) {
      const c = cur % this.cols;
      const r = (cur - c) / this.cols;
      rawPts.push(this._cellToWorld(c, r));
      cur = cameFrom[cur];
    }
    rawPts.reverse();

    // Prepend actual start and append exact goal for string-pulling
    const full = [{ x: startX, z: startZ }, ...rawPts, goalSafe];
    return this._smoothPath(full);
  }

  _smoothPath(pts) {
    if (pts.length <= 2) return pts.slice(1);
    const smoothed = [];
    let anchor = 0;
    const lastIdx = pts.length - 1;
    while (anchor < lastIdx) {
      let furthest = anchor + 1;
      for (let probe = lastIdx; probe > anchor + 1; probe--) {
        // Use exact agentRadius + small buffer for final approach into seat, navRadius elsewhere
        const checkRad = probe === lastIdx ? this.agentRadius + 0.02 : this.navRadius;
        if (isSegmentClear(pts[anchor].x, pts[anchor].z, pts[probe].x, pts[probe].z, this.obstacles, checkRad)) {
          furthest = probe;
          break;
        }
      }
      smoothed.push(pts[furthest]);
      anchor = furthest;
    }
    return smoothed;
  }

  /**
   * Compute one frame of collision-free movement along an agent's waypoint path
   * with smooth agent-to-agent separation and hard static-obstacle clamping.
   */
  stepAgent(pos, waypoints, peers, speed, dt) {
    if (!waypoints || !waypoints.length) {
      return { x: pos.x, z: pos.z, vx: 0, vz: 0, arrived: true };
    }

    // Pop intermediate waypoints once reached
    while (waypoints.length > 1) {
      const wp = waypoints[0];
      if (Math.hypot(wp.x - pos.x, wp.z - pos.z) < 0.22) {
        waypoints.shift();
      } else {
        break;
      }
    }

    const wp = waypoints[0];
    const dx = wp.x - pos.x;
    const dz = wp.z - pos.z;
    const dist = Math.hypot(dx, dz);

    if (waypoints.length === 1 && dist <= 0.08) {
      waypoints.shift();
      return { x: wp.x, z: wp.z, vx: 0, vz: 0, arrived: true };
    }

    let dirX = dist > 1e-5 ? dx / dist : 0;
    let dirZ = dist > 1e-5 ? dz / dist : 0;

    // Dynamic peer separation + right-hand passing rule so agents sidestep smoothly
    const minPeerDist = this.agentRadius * 3.4; // ~0.95m personal space
    const hardBodyDist = this.agentRadius * 2.05; // ~0.57m hard shoulder clearance
    let sepX = 0;
    let sepZ = 0;
    for (let i = 0; i < peers.length; i++) {
      const p = peers[i];
      const px = pos.x - p.x;
      const pz = pos.z - p.z;
      const pd = Math.hypot(px, pz);
      if (pd > 1e-4 && pd < minPeerDist) {
        const strength = (minPeerDist - pd) / minPeerDist;
        const nx = px / pd;
        const nz = pz / pd;
        // Radial push + strong right-hand perpendicular sidestep to prevent head-on clipping
        sepX += (nx * 1.35 - nz * 1.05) * strength;
        sepZ += (nz * 1.35 + nx * 1.05) * strength;
      }
    }

    let steerX = dirX + sepX * 1.65;
    let steerZ = dirZ + sepZ * 1.65;
    const steerLen = Math.hypot(steerX, steerZ);
    if (steerLen > 1e-5) {
      steerX /= steerLen;
      steerZ /= steerLen;
    }

    const step = waypoints.length === 1 ? Math.min(dist, dt * speed) : dt * speed;
    let candX = pos.x + steerX * step;
    let candZ = pos.z + steerZ * step;

    // Hard peer-body separation so agents never walk through each other
    for (let i = 0; i < peers.length; i++) {
      const p = peers[i];
      const px = candX - p.x;
      const pz = candZ - p.z;
      const pd = Math.hypot(px, pz);
      if (pd < hardBodyDist) {
        if (pd > 1e-4) {
          const push = (hardBodyDist - pd) * 0.65;
          candX += (px / pd) * push;
          candZ += (pz / pd) * push;
        } else {
          candZ += hardBodyDist * 0.5;
        }
      }
    }

    const resolved = resolveStaticCollisions({ x: candX, z: candZ }, this.obstacles, this.agentRadius, this.bounds);
    const vx = resolved.x - pos.x;
    const vz = resolved.z - pos.z;
    return { x: resolved.x, z: resolved.z, vx, vz, arrived: false };
  }
}
