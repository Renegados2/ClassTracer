// DUM-E, the tutor robot: a pixel-art sprite that lives in the playing area.
//
// State machine (one state at a time, advanced every animation frame):
//   idle ──(timer)──▶ walking ──(arrived)──▶ idle          wanders between free spots
//   idle/walking ──say()──▶ reacting ──▶ idle             a little hop when he talks
//   kick(id): going_to_edge ─▶ climbing ─▶ kicking ─▶ returning ─▶ walking ─▶ idle
//     going_to_edge  walk to the top corner of the nearest side edge
//     climbing       hop over the border and climb down its OUTSIDE to the block's height
//     kicking        wind up and kick (calls onKick once: the block flies out)
//     returning      climb back up, hop inside, walk off to a free spot
//
// Everything runs on requestAnimationFrame and never blocks input. skip() jumps to
// the end of a kick (the kick still happens). The sprite ignores the pointer except
// during a kick, when clicking him skips.

const PX = 3; // screen pixels per sprite pixel
const SW = 16; // sprite size in sprite pixels
const SH = 19;
const W = SW * PX;
const H = SH * PX;
const SPEED = { walk: 55, rush: 190, climb: 120 }; // px per second

const HEAD = [
  ".......LL.......",
  ".......aa.......",
  "...oooooooooo...",
  "...obbbbbbbbo...",
  "...obvvvvvvbo...",
  "...obvvEvvEbo...", // eyes sit toward the front, so flipping shows the direction
  "...obvvvvvvbo...",
  "...obbbbbbbbo...",
  "...oooooooooo...",
  ".....oyyyyo.....",
  "....oooooooo....",
  "....obbbbbbo....",
  "....obyybbbo....",
  "....obbbbbbo....",
  "....oooooooo....",
];

const LEGS = {
  stand: [".....kk..kk.....", ".....kk..kk.....", ".....kk..kk.....", ".....kkk.kkk...."],
  walkA: [".....kk..kk.....", "....kk....kk....", "...kk......kk...", "...kkk.....kkk.."],
  walkB: [".....kk.kk......", "......kkk.......", "......kkk.......", "......kkkk......"],
  climb: ["......kk.kk.....", ".......kkkkk....", "..........kkk...", "...........kkk.."],
  windup: ["....kkk..kk.....", "..kkk....kk.....", ".kk......kk.....", ".kkk.....kkk...."],
  kick: [".....kk..kkkkkkk", ".....kk.....kkkk", ".....kk.........", ".....kkk........"],
};

// Arms drawn over the body: [x, y, color key]. The front (facing) side is the right.
const ARMS = {
  down: [[3, 11, "k"], [3, 12, "k"], [3, 13, "y"], [12, 11, "k"], [12, 12, "k"], [12, 13, "y"]],
  wave: [[3, 11, "k"], [3, 12, "k"], [3, 13, "y"], [12, 11, "k"], [13, 10, "k"], [14, 9, "k"], [14, 8, "y"]],
  climbA: [[12, 11, "k"], [13, 10, "k"], [14, 9, "k"], [15, 8, "y"], [12, 13, "k"], [13, 13, "k"], [14, 13, "k"], [15, 13, "y"]],
  climbB: [[12, 11, "k"], [13, 11, "k"], [14, 11, "k"], [15, 11, "y"], [12, 12, "k"], [13, 13, "k"], [14, 14, "k"], [15, 15, "y"]],
};

const COLORS = { a: "#8a949e", o: "#39424e", b: "#c9d1d9", v: "#1f2933", y: "#f2c94c", k: "#4b5563" };
const EYES = { happy: "#3ddc84", neutral: "#4fc3f7", worried: "#ff6b6b", thinking: "#ffd54f" };

const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const overlaps = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export class Dume {
  constructor({ area, workspace, onKick, onMissionEnd }) {
    this.area = area; // positioned container covering the playing area
    this.workspace = workspace;
    this.onKick = onKick; // (blockId, direction) => void
    this.onMissionEnd = onMissionEnd || (() => {});

    this.el = el("div", "dume");
    this.el.title = "DUM-E (click to skip)";
    this.canvas = el("canvas", "dume-sprite");
    this.canvas.width = SW;
    this.canvas.height = SH;
    this.ctx = this.canvas.getContext("2d");
    this.el.append(this.canvas);
    this.el.addEventListener("click", () => this.skip());

    this.bubble = el("div", "dume-bubble");
    this.bubble.setAttribute("role", "status");
    this.bubble.setAttribute("aria-live", "polite");
    this.text = el("p");
    this.bubble.append(el("span", "dume-name", "DUM-E"), this.text);
    this.bubbleSize = { w: 0, h: 0 };
    new ResizeObserver(() => {
      this.bubbleSize = { w: this.bubble.offsetWidth, h: this.bubble.offsetHeight };
    }).observe(this.bubble);
    area.append(this.el, this.bubble);

    this.x = 40 + W / 2;
    this.y = this.size().h - 12;
    this.facing = 1;
    this.mood = "neutral";
    this.talking = false;
    this.parked = false;
    this.mission = null;
    this.walked = 0; // distance walked, drives the leg animation
    this.clock = 0;
    this.enter("idle", { wait: 1.5 });

    let last = performance.now();
    const loop = (now) => {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      this.clock += dt;
      this.update(dt);
      this.draw();
      requestAnimationFrame(loop);
    };
    requestAnimationFrame(loop);
  }

  get busy() {
    return this.mission !== null;
  }

  // --- public API ----------------------------------------------------------

  say(text, mood = "neutral") {
    this.mood = mood;
    this.talking = true;
    clearInterval(this.typer);
    clearTimeout(this.fadeTimer);
    this.bubble.dataset.mood = mood;
    this.bubble.classList.remove("faded");
    this.text.textContent = "";
    let i = 0;
    this.typer = setInterval(() => {
      i += 2;
      this.text.textContent = text.slice(0, i);
      if (i >= text.length) {
        clearInterval(this.typer);
        this.talking = false;
        // Fade so the bubble doesn't hide blocks forever; the next message brings it back.
        this.fadeTimer = setTimeout(() => this.bubble.classList.add("faded"), 9000);
      }
    }, 20);
    if (!this.mission && (this.state === "idle" || this.state === "walking") && !reducedMotion()) this.enter("reacting");
  }

  // In code view there are no blocks to walk around: sit in the bottom-right corner.
  park(on) {
    this.parked = on;
    if (this.mission) this.skip();
    if (on) this.enter("walking", { target: this.corner() });
  }

  // Walk to the edge, climb down to the block and kick it out of the program.
  kick(blockId) {
    if (this.mission) this.skip();
    const side = this.x < this.size().w / 2 ? -1 : 1;
    this.mission = { blockId, side, kicked: false };
    this.mood = "worried";
    this.el.classList.add("on-mission");
    this.workspace.blockElement(blockId)?.scrollIntoView({ block: "nearest", inline: "nearest" });
    if (reducedMotion()) return this.skip();
    this.enter("going_to_edge");
  }

  // Jump to the end of the kick sequence: the kick happens, DUM-E stands somewhere free.
  skip() {
    if (!this.mission) return;
    this.doKick();
    const spot = this.parked ? this.corner() : this.freeSpot(Infinity);
    this.x = spot.x;
    this.y = spot.y;
    this.endMission();
    this.enter("idle", { wait: 2 });
  }

  // --- state machine -------------------------------------------------------

  enter(state, data = {}) {
    this.state = state;
    this.t = 0;
    this.data = data;
  }

  update(dt) {
    this.t += dt;
    const { w, h } = this.size();
    const m = this.mission;
    switch (this.state) {
      case "idle": {
        this.data.wait -= dt;
        // Blocks moved under him? Step aside straight away.
        if (!this.parked && (this.data.wait <= 0 || (this.t > 0.5 && this.blocked(this.x, this.y)))) {
          this.t = 0;
          if (reducedMotion()) {
            this.data.wait = 4;
            break;
          }
          const target = this.freeSpot(260);
          if (Math.hypot(target.x - this.x, target.y - this.y) > 4) this.enter("walking", { target });
          else this.data.wait = 2;
        }
        this.keepInside(w, h);
        break;
      }
      case "walking":
        if (this.moveTo(this.data.target, SPEED.walk, dt)) this.enter("idle", { wait: 2 + Math.random() * 3 });
        break;
      case "reacting":
        if (this.t > 0.6) this.enter("idle", { wait: 2.5 });
        break;
      case "going_to_edge":
        if (this.moveTo(this.edge("top"), SPEED.rush, dt)) this.enter("climbing", { phase: "over" });
        break;
      case "climbing": {
        const target = this.blockFeetY();
        if (target === null) return this.enter("returning", { phase: "up" }); // block deleted meanwhile
        this.facing = -m.side; // face the border while holding on
        if (this.data.phase === "over") {
          if (this.moveTo({ x: this.edge("outside").x, y: this.y }, SPEED.rush, dt, false)) this.data.phase = "down";
        } else if (this.moveTo({ x: this.x, y: target }, SPEED.climb, dt, false)) {
          this.enter("kicking");
        }
        break;
      }
      case "kicking":
        if (this.t > 0.3) this.doKick();
        if (this.t > 0.75) this.enter("returning", { phase: "up" });
        break;
      case "returning": {
        const phase = this.data.phase;
        if (phase === "up") {
          this.facing = -m.side;
          if (this.moveTo({ x: this.x, y: this.edge("top").y }, SPEED.climb, dt, false)) this.data.phase = "in";
        } else if (phase === "in") {
          if (this.moveTo(this.edge("top"), SPEED.rush, dt)) {
            this.endMission();
            this.enter("walking", { target: this.parked ? this.corner() : this.freeSpot(Infinity) });
          }
        }
        break;
      }
    }
  }

  doKick() {
    const m = this.mission;
    if (!m || m.kicked) return;
    m.kicked = true;
    if (this.workspace.has(m.blockId)) this.onKick(m.blockId, -m.side);
  }

  endMission() {
    this.mission = null;
    this.el.classList.remove("on-mission");
    this.onMissionEnd();
  }

  // Step toward `target`. Returns true on arrival. `turn` makes him face where he goes.
  moveTo(target, speed, dt, turn = true) {
    const dx = target.x - this.x;
    const dy = target.y - this.y;
    const dist = Math.hypot(dx, dy);
    const step = speed * dt;
    if (turn && Math.abs(dx) > 0.5) this.facing = Math.sign(dx);
    if (dist <= step) {
      this.x = target.x;
      this.y = target.y;
      return true;
    }
    this.x += (dx / dist) * step;
    this.y += (dy / dist) * step;
    this.walked += step;
    return false;
  }

  // --- geometry (area coordinates; x/y = middle of DUM-E's feet) -----------

  size() {
    return { w: this.area.clientWidth, h: this.area.clientHeight };
  }

  corner() {
    const { w, h } = this.size();
    return { x: Math.max(W / 2, w - W / 2 - 12), y: Math.max(H, h - 8) };
  }

  // "top": inside the area at the top corner of the mission's side; "outside": just past the border.
  edge(where) {
    const { w } = this.size();
    const side = this.mission?.side ?? -1;
    const y = H + 6;
    if (where === "outside") return { x: side < 0 ? -W / 2 + 8 : w + W / 2 - 8, y };
    return { x: side < 0 ? W / 2 + 6 : w - W / 2 - 6, y };
  }

  // Feet height that puts DUM-E's middle level with the failing block, or null if it's gone.
  blockFeetY() {
    const blockEl = this.workspace.blockElement(this.mission.blockId);
    if (!blockEl) return null;
    const r = blockEl.getBoundingClientRect();
    const a = this.area.getBoundingClientRect();
    const row = blockEl.querySelector(".block-row")?.getBoundingClientRect() || r;
    return clamp(row.top + row.height / 2 - a.top + H / 2, H, this.size().h);
  }

  spriteRect(x, y) {
    return { left: x - W / 2, right: x + W / 2, top: y - H, bottom: y };
  }

  obstacles() {
    const a = this.area.getBoundingClientRect();
    return this.workspace.obstacles().map((r) => ({
      left: r.left - a.left - 6,
      right: r.right - a.left + 6,
      top: r.top - a.top - 6,
      bottom: r.bottom - a.top + 6,
    }));
  }

  blocked(x, y, obstacles = this.obstacles()) {
    const me = this.spriteRect(x, y);
    return obstacles.some((o) => overlaps(me, o));
  }

  keepInside(w, h) {
    if (this.mission) return;
    this.x = clamp(this.x, W / 2, Math.max(W / 2, w - W / 2));
    this.y = clamp(this.y, H, Math.max(H, h));
  }

  // A random spot where DUM-E doesn't overlap any block, preferring ones he can walk
  // to in a straight line without crossing blocks.
  freeSpot(maxDist) {
    const { w, h } = this.size();
    const obstacles = this.obstacles();
    let fallback = null;
    if (w < W + 12 || h < H + 12) return { x: this.x, y: this.y };
    for (let i = 0; i < 40; i++) {
      const x = W / 2 + 6 + Math.random() * (w - W - 12);
      const y = H + 6 + Math.random() * (h - H - 12);
      if (this.blocked(x, y, obstacles)) continue;
      const dist = Math.hypot(x - this.x, y - this.y);
      let clear = true;
      for (let s = 1; s < 12 && clear; s++) {
        const f = s / 12;
        clear = !this.blocked(this.x + (x - this.x) * f, this.y + (y - this.y) * f, obstacles);
      }
      if (clear && dist <= maxDist) return { x, y };
      fallback = fallback || { x, y };
    }
    return fallback || { x: this.x, y: this.y };
  }

  // --- drawing -------------------------------------------------------------

  pose() {
    const s = this.state;
    const step = Math.floor(this.walked / 9) % 2;
    if (s === "walking" || s === "going_to_edge" || (s === "returning" && this.data.phase !== "up")) {
      return { legs: step ? "walkA" : "walkB", arms: "down" };
    }
    if (s === "climbing" || (s === "returning" && this.data.phase === "up")) {
      const moving = s === "climbing" ? this.data.phase === "down" : true;
      const alt = moving ? Math.floor(this.clock * 6) % 2 : 0;
      return { legs: "climb", arms: alt ? "climbB" : "climbA" };
    }
    if (s === "kicking") return { legs: this.t < 0.3 ? "windup" : "kick", arms: "climbA" };
    if (s === "reacting") return { legs: "stand", arms: this.mood === "happy" ? "wave" : "down" };
    return { legs: "stand", arms: "down" };
  }

  draw() {
    const { legs, arms } = this.pose();
    const rows = [...HEAD, ...LEGS[legs]].map((row) => [...row]);
    for (const [x, y, c] of ARMS[arms]) rows[y][x] = c;
    const blink = Math.floor(this.clock * 4) % 16 === 0;
    const lamp = this.talking ? (Math.floor(this.clock * 4) % 2 ? "#ff5252" : "#ffd54f") : "#ff8a80";
    const colors = { ...COLORS, E: blink ? COLORS.v : EYES[this.mood] || EYES.neutral, L: lamp };
    const ctx = this.ctx;
    ctx.clearRect(0, 0, SW, SH);
    rows.forEach((row, j) =>
      row.forEach((ch, i) => {
        if (!colors[ch]) return;
        ctx.fillStyle = colors[ch];
        ctx.fillRect(i, j, 1, 1);
      }),
    );

    let bob = 0;
    if (this.state === "reacting") bob = -Math.sin(Math.min(1, this.t / 0.6) * Math.PI) * 10;
    else if (this.state === "idle" && this.talking) bob = Math.floor(this.clock * 4) % 2 ? -2 : 0;
    this.el.style.transform = `translate(${Math.round(this.x - W / 2)}px, ${Math.round(this.y - H + bob)}px)`;
    this.canvas.style.transform = this.facing < 0 ? "scaleX(-1)" : "";
    this.placeBubble();
  }

  // The speech bubble floats above DUM-E (below him near the top), kept inside the area.
  placeBubble() {
    const { w, h } = this.size();
    const { w: bw, h: bh } = this.bubbleSize;
    const left = clamp(this.x - bw / 2, 4, Math.max(4, w - bw - 4));
    let top = this.y - H - bh - 12;
    const below = top < 4;
    if (below) top = clamp(this.y + 12, 4, Math.max(4, h - bh - 4));
    this.bubble.style.transform = `translate(${Math.round(left)}px, ${Math.round(top)}px)`;
    this.bubble.style.setProperty("--tail", `${Math.round(clamp(this.x - left, 14, Math.max(14, bw - 14)))}px`);
    this.bubble.classList.toggle("below", below);
  }
}
