// DUM-E, the tutor robot: a pixel-art sprite that lives in the playing area.
//
// State machine (one state at a time, advanced every animation frame):
//   idle ──(timer)──▶ walking ──(arrived)──▶ idle          walks along the bottom border, over blocks too
//   idle/walking ──say()──▶ reacting ──▶ idle             a little hop when he talks
//   any but a kick ──drag him──▶ held ──(let go)──▶ falling ──▶ idle   dropped back on the bottom border
//   kick(id): going_to_bottom ─▶ climbing ─▶ kicking ─▶ returning ─▶ walking ─▶ idle
//     going_to_bottom walk to the bottom corner of the nearest side edge
//     climbing       step out sideways and climb UP the OUTSIDE to the block's height
//     kicking        wind up and kick (calls onKick once: the block flies out sideways)
//     returning      climb back down, step inside, walk off to a free bottom spot
//
// He lives in an overlay layer (.dume-layer) above the playfield, its blocks and its frame.
// The layer ignores the pointer, so blocks under him can still be dragged and clicked. Only
// his own sprite takes the pointer (never while a block is being dragged):
//   click: show/hide his speech bubble (during a kick: skip the kick)
//   drag:  pick him up and move him; let go and he drops to the bottom border
// Keyboard: he is focusable; Enter/Space = click, Left/Right arrows walk him along the border.
//
// Coordinates are relative to the playfield (x/y = middle of his feet). They are rescaled
// when the playfield resizes. Sprite pixels are a whole number of device pixels, also when
// the browser is zoomed.
//
// Everything runs on requestAnimationFrame and never blocks input. skip() jumps to
// the end of a kick (the kick still happens).

const SW = 16; // sprite size in sprite pixels
const SH = 19;
const CSS_PX = 3; // wanted CSS pixels per sprite pixel (at 100% zoom)
// Current scale: PX CSS pixels per sprite pixel, chosen so PX * devicePixelRatio is an integer.
let DPR = 1;
let PX = CSS_PX;
let W = SW * PX;
let H = SH * PX;
function rescale() {
  DPR = window.devicePixelRatio || 1;
  PX = Math.max(1, Math.round(CSS_PX * DPR)) / DPR;
  W = SW * PX;
  H = SH * PX;
}
const snap = (v) => Math.round(v * DPR) / DPR; // align to the device pixel grid
const SPEED = { walk: 25, rush: 130, climb: 90 }; // px per second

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

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export class Dume {
  constructor({ area, workspace, onKick, onMissionEnd }) {
    this.area = area; // the playfield (positioned); DUM-E's overlay layer covers it
    this.workspace = workspace;
    this.onKick = onKick; // (blockId, direction) => void
    this.onMissionEnd = onMissionEnd || (() => {});

    this.el = el("div", "dume");
    this.el.tabIndex = 0;
    this.el.setAttribute("role", "button");
    this.canvas = el("canvas", "dume-sprite");
    this.canvas.width = SW;
    this.canvas.height = SH;
    this.ctx = this.canvas.getContext("2d");
    this.el.append(this.canvas);
    this.grab = null; // the pointer that picked him up
    this.bindPointer();
    this.el.addEventListener("keydown", (e) => this.onKey(e));

    this.bubble = el("div", "dume-bubble");
    this.bubble.setAttribute("role", "status");
    this.bubble.setAttribute("aria-live", "polite");
    this.text = el("p");
    this.bubble.append(el("span", "dume-name", "DUM-E"), this.text);
    this.bubbleSize = { w: 0, h: 0 };
    new ResizeObserver(() => {
      this.bubbleSize = { w: this.bubble.offsetWidth, h: this.bubble.offsetHeight };
    }).observe(this.bubble);
    this.layer = el("div", "dume-layer");
    this.layer.append(this.el, this.bubble);
    area.append(this.layer);

    // Never catch a drag: while one is in progress the whole layer lets the pointer through.
    // Capture phase, because the workspace stops dragstart from bubbling.
    const dragging = (on) => () => this.layer.classList.toggle("dragging", on);
    document.addEventListener("dragstart", dragging(true), true);
    document.addEventListener("dragend", dragging(false), true);
    document.addEventListener("drop", dragging(false), true);

    rescale();
    this.applyScale();
    this.x = 40 + W / 2;
    this.y = this.size().h; // feet on the inner edge of the playfield's bottom border
    this.areaSize = this.size(); // checked every frame, see onResize()
    this.facing = 1;
    this.mood = "neutral";
    this.talking = false;
    this.parked = false;
    this.mission = null;
    this.walked = 0; // distance walked, drives the leg animation
    this.clock = 0;
    this.enter("idle", { wait: 1.5 });
    this.updateTitle();

    let last = performance.now();
    const loop = (now) => {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      this.clock += dt;
      if ((window.devicePixelRatio || 1) !== DPR) {
        rescale(); // browser zoom changed
        this.applyScale();
      }
      // Checked here, not with a ResizeObserver: that fires after this frame's update has
      // already clamped him to the new size, which would lose his relative position.
      const size = this.size();
      if (size.w !== this.areaSize.w || size.h !== this.areaSize.h) this.onResize();
      this.update(dt);
      this.draw();
      requestAnimationFrame(loop);
    };
    requestAnimationFrame(loop);
  }

  applyScale() {
    this.canvas.style.width = `${W}px`;
    this.canvas.style.height = `${H}px`;
  }

  // Keep his spot in the same place relative to the playfield when it resizes.
  // A resize usually comes as a burst (the layout reflows over a few frames). Remember where
  // he was, as fractions of the playfield, when the burst started, and place him from that
  // each time, so clamping to an in-between size never moves him for good.
  onResize() {
    const before = this.areaSize;
    const now = this.size();
    if (!now.w || !now.h) return; // hidden for a moment: keep the last real size
    this.areaSize = now;
    if (!before.w || !before.h || this.mission) return;
    if (!this.anchor) {
      const rel = (p) => p && { fx: p.x / before.w, fy: p.y / before.h };
      this.anchor = { me: rel(this), target: rel(this.data?.target) };
    }
    clearTimeout(this.anchorTimer);
    this.anchorTimer = setTimeout(() => (this.anchor = null), 400);
    const abs = (r) => ({ x: r.fx * now.w, y: r.fy * now.h });
    ({ x: this.x, y: this.y } = abs(this.anchor.me));
    if (this.anchor.target && this.data?.target) this.data.target = abs(this.anchor.target);
    this.keepInside(now.w, now.h);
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
    this.bubble.classList.remove("faded", "is-hidden"); // a new message always shows
    this.updateTitle();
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

  // In code view he would cover the text being typed: sit in the bottom-right corner.
  park(on) {
    this.parked = on;
    if (this.mission) this.skip();
    if (on) this.enter("walking", { target: this.corner() });
  }

  // Walk to the bottom corner, climb up to the block and kick it out of the program.
  kick(blockId) {
    if (this.mission) this.skip();
    const side = this.x < this.size().w / 2 ? -1 : 1;
    this.mission = { blockId, side, kicked: false };
    this.mood = "worried";
    this.dropGrab();
    this.el.classList.add("on-mission");
    this.updateTitle();
    this.workspace.blockElement(blockId)?.scrollIntoView({ block: "nearest", inline: "nearest" });
    if (reducedMotion()) return this.skip();
    this.enter("going_to_bottom");
  }

  // Jump to the end of the kick sequence: the kick happens, DUM-E stands somewhere nearby.
  skip() {
    if (!this.mission) return;
    this.doKick();
    const spot = this.parked ? this.corner() : this.randomSpot(Infinity);
    this.x = spot.x;
    this.y = spot.y;
    this.endMission();
    this.enter("idle", { wait: 2 });
  }

  // --- clicking and dragging him --------------------------------------------

  // Pointer events (not HTML drag & drop), so he never mixes with block drags.
  bindPointer() {
    this.el.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault(); // no text selection while dragging him
      const a = this.area.getBoundingClientRect();
      this.grab = {
        id: e.pointerId, sx: e.clientX, sy: e.clientY, moved: false,
        dx: e.clientX - a.left - this.x, dy: e.clientY - a.top - this.y, // where on him he was grabbed
      };
      this.el.setPointerCapture(e.pointerId);
    });
    this.el.addEventListener("pointermove", (e) => {
      const g = this.grab;
      if (!g || e.pointerId !== g.id || this.mission) return; // during a kick he can only be clicked
      if (!g.moved) {
        if (Math.hypot(e.clientX - g.sx, e.clientY - g.sy) < 5) return; // still a click
        g.moved = true;
        this.el.classList.add("held");
        this.enter("held");
      }
      const a = this.area.getBoundingClientRect();
      const { w, h } = this.size();
      const x = clamp(e.clientX - a.left - g.dx, W / 2, Math.max(W / 2, w - W / 2));
      if (Math.abs(x - this.x) > 0.5) this.facing = Math.sign(x - this.x);
      this.x = x;
      this.y = clamp(e.clientY - a.top - g.dy, H, h);
    });
    const release = (e) => {
      const g = this.grab;
      if (!g || e.pointerId !== g.id) return;
      this.dropGrab();
      if (!g.moved && e.type === "pointerup") this.onClick();
    };
    this.el.addEventListener("pointerup", release);
    this.el.addEventListener("pointercancel", release);
  }

  // Forget the grabbing pointer; if he was being carried, let him fall.
  dropGrab() {
    if (this.grab && this.el.hasPointerCapture?.(this.grab.id)) this.el.releasePointerCapture(this.grab.id);
    this.grab = null;
    this.el.classList.remove("held");
    if (this.state === "held") this.letGo();
  }

  // Let go: fall back onto the bottom border and stay there a while before wandering again.
  letGo() {
    if (reducedMotion()) {
      this.y = this.size().h;
      this.enter("idle", { wait: 12 });
    } else {
      this.enter("falling", { vy: 0 });
    }
  }

  onClick() {
    if (this.mission) return this.skip();
    this.toggleBubble();
  }

  // Show or hide his speech bubble. The next say() shows it again.
  toggleBubble() {
    const hidden = this.bubble.classList.toggle("is-hidden");
    if (!hidden) {
      this.bubble.classList.remove("faded");
      clearTimeout(this.fadeTimer);
      if (!this.talking) this.fadeTimer = setTimeout(() => this.bubble.classList.add("faded"), 9000);
    }
    this.updateTitle();
  }

  onKey(e) {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      this.onClick();
    } else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && !this.mission && this.state !== "held") {
      e.preventDefault();
      const dir = e.key === "ArrowLeft" ? -1 : 1;
      const { w, h } = this.size();
      this.facing = dir;
      this.x = clamp(this.x + dir * 24, W / 2, Math.max(W / 2, w - W / 2));
      this.y = h;
      this.enter("idle", { wait: 12 });
    }
  }

  updateTitle() {
    const hidden = this.bubble?.classList.contains("is-hidden");
    const label = this.mission
      ? "DUM-E: click to skip the kick"
      : `DUM-E: click to ${hidden ? "show" : "hide"} his message, drag to move him`;
    this.el.title = label;
    this.el.setAttribute("aria-label", label);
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
        if (!this.parked && this.data.wait <= 0) {
          this.t = 0;
          if (reducedMotion()) {
            this.data.wait = 4;
            break;
          }
          const target = this.randomSpot(260);
          if (Math.hypot(target.x - this.x, target.y - this.y) > 4) this.enter("walking", { target });
          else this.data.wait = 2;
        }
        this.keepInside(w, h);
        break;
      }
      case "walking":
        if (this.moveTo(this.data.target, SPEED.walk, dt)) this.enter("idle", { wait: 2 + Math.random() * 7 });
        break;
      case "reacting":
        if (this.t > 0.6) this.enter("idle", { wait: 2.5 });
        break;
      case "held":
        break; // the pointer moves him (bindPointer)
      case "falling":
        this.data.vy += 1800 * dt; // px/s^2: a quick arcade drop
        this.y = Math.min(h, this.y + this.data.vy * dt);
        if (this.y >= h) this.enter("idle", { wait: 12 }); // stays where he was put for a while
        break;
      case "going_to_bottom":
        if (this.moveTo(this.edge("inside"), SPEED.rush, dt)) this.enter("climbing", { phase: "out" });
        break;
      case "climbing": {
        const target = this.blockFeetY();
        if (target === null) return this.enter("returning", { phase: "down" }); // block deleted meanwhile
        this.facing = -m.side; // face the border while holding on
        if (this.data.phase === "out") {
          if (this.moveTo({ x: this.edge("outside").x, y: this.y }, SPEED.rush, dt, false)) this.data.phase = "up";
        } else if (this.moveTo({ x: this.x, y: target }, SPEED.climb, dt, false)) {
          this.enter("kicking");
        }
        break;
      }
      case "kicking":
        if (this.t > 0.3) this.doKick();
        if (this.t > 0.75) this.enter("returning", { phase: "down" });
        break;
      case "returning": {
        const phase = this.data.phase;
        if (phase === "down") {
          this.facing = -m.side;
          if (this.moveTo({ x: this.x, y: this.edge("inside").y }, SPEED.climb, dt, false)) this.data.phase = "in";
        } else if (phase === "in") {
          if (this.moveTo(this.edge("inside"), SPEED.rush, dt)) {
            this.endMission();
            this.enter("walking", { target: this.parked ? this.corner() : this.randomSpot(Infinity) });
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
    this.updateTitle();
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
    return { x: Math.max(W / 2, w - W / 2 - 12), y: h };
  }

  // "inside": near the bottom corner of the mission's side; "outside": same height, just past the border.
  edge(where) {
    const { w, h } = this.size();
    const side = this.mission?.side ?? -1;
    const y = h;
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

  keepInside(w, h) {
    if (this.mission) return;
    this.x = clamp(this.x, W / 2, Math.max(W / 2, w - W / 2));
    this.y = h;
  }

  // A random spot along the bottom border, at most maxDist away. He walks straight there,
  // over blocks and belts: his layer never blocks the pointer.
  randomSpot(maxDist) {
    const { w, h } = this.size();
    if (w < W + 12 || h < H + 12) return { x: this.x, y: h };
    for (let i = 0; i < 20; i++) {
      const x = W / 2 + 6 + Math.random() * (w - W - 12);
      if (Math.abs(x - this.x) <= maxDist) return { x, y: h };
    }
    return { x: this.x, y: h };
  }

  // --- drawing -------------------------------------------------------------

  pose() {
    const s = this.state;
    const step = Math.floor(this.walked / 9) % 2;
    const walking = s === "walking" || s === "going_to_bottom" ||
      (s === "returning" && this.data.phase === "in") || (s === "climbing" && this.data.phase === "out");
    if (walking) {
      return { legs: step ? "walkA" : "walkB", arms: "down" };
    }
    if (s === "climbing" || (s === "returning" && this.data.phase === "down")) {
      const moving = s === "climbing" ? this.data.phase === "up" : true;
      const alt = moving ? Math.floor(this.clock * 6) % 2 : 0;
      return { legs: "climb", arms: alt ? "climbB" : "climbA" };
    }
    if (s === "held") return { legs: "walkB", arms: "wave" }; // dangling
    if (s === "falling") return { legs: "stand", arms: "wave" };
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
    this.el.style.transform = `translate(${snap(this.x - W / 2)}px, ${snap(this.y - H + bob)}px)`;
    this.canvas.style.transform = this.facing < 0 ? "scaleX(-1)" : "";
    this.placeBubble();
  }

  // The speech bubble floats above DUM-E (below him near the top). It stays inside the
  // playfield and the window, also while he hangs outside the border for a kick.
  placeBubble() {
    const { w, h } = this.size();
    const { w: bw, h: bh } = this.bubbleSize;
    const a = this.area.getBoundingClientRect();
    const view = document.documentElement;
    // Allowed box, in playfield coordinates: the playfield intersected with the viewport.
    const minX = Math.max(0, -a.left) + 4;
    const maxX = Math.max(minX, Math.min(w, view.clientWidth - a.left) - bw - 4);
    const minY = Math.max(0, -a.top) + 4;
    const maxY = Math.max(minY, Math.min(h, view.clientHeight - a.top) - bh - 4);
    const left = clamp(this.x - bw / 2, minX, maxX);
    let top = this.y - H - bh - 12;
    const below = top < minY;
    top = below ? clamp(this.y + 12, minY, maxY) : Math.min(top, maxY);
    this.bubble.style.transform = `translate(${snap(left)}px, ${snap(top)}px)`;
    this.bubble.style.setProperty("--tail", `${Math.round(clamp(this.x - left, 14, Math.max(14, bw - 14)))}px`);
    this.bubble.classList.toggle("below", below);
  }
}
