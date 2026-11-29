// Palette + playing area. The playing area is a free canvas: blocks sit anywhere
// (absolute x/y) and snap to each other to form stacks. Only the stack hanging
// under the "▶ start" anchor is the program. Other ("loose") stacks are faded and
// never run, so a block's position never decides execution order.
//
// State (saved as the draft, and sent with each run as program + layout):
//   {start: {x, y}, program: [...statements], loose: [{x, y, blocks: [...]}]}
// A loose stack is a list of statements or a single value block.
import { collectIds, createNode, findNode, freshenIds } from "./program.js";

export const OP_LABELS = { "//": "÷", "%": "mod", "==": "=", "!=": "≠", "<=": "≤", ">=": "≥" };

// How each block type is laid out in a row. "label" = the level's label for the type.
const TEMPLATES = {
  set: ["label", "param:var", "txt:to", "slot:value"],
  write: ["label", "slot:value", "txt:to", "param:tape"],
  if: ["label", "slot:condition"],
  while: ["label", "slot:condition"],
  repeat: ["label", "slot:times", "txt:times"],
  number: ["param:value"],
  text: ["param:value"],
  variable: ["param:var"],
  math: ["slot:left", "param:op", "slot:right"],
  compare: ["slot:left", "param:op", "slot:right"],
  logic: ["slot:left", "param:op", "slot:right"],
  not: ["label", "slot:value"],
  read: ["label", "param:tape"],
  has_input: ["label", "param:tape"],
};

const SNAP = 32; // px: how close a dragged block must come to a connection point to snap
const DEFAULT_START = { x: 16, y: 16 };
export const ZOOM_MIN = 0.5;
export const ZOOM_MAX = 2;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export class Workspace {
  constructor({ root, palette, level, onChange }) {
    this.root = root;
    this.palette = palette;
    this.level = level;
    this.catalog = level.catalog;
    this.allowed = Object.fromEntries(level.blocks.map((b) => [b.type, b]));
    this.onChange = onChange;
    this.state = { start: { ...DEFAULT_START }, program: [], loose: [] };
    this.drag = null;
    this.zoom = 1; // CSS zoom of the canvas; block x/y stay in unzoomed canvas px
    this.lists = new WeakMap(); // .stmt-list element -> {list, owner}
    this.slots = new WeakMap(); // .slot element -> {parent node, slot name}
    this.canvas = el("div", "ws-canvas");
    this.indicator = el("div", "snap-indicator");
    this.root.replaceChildren(this.canvas);
    this.renderPalette();
    this.bindDnD();
  }

  get program() {
    return this.state.program;
  }

  // Where the blocks are, minus the program itself (sent with each run, saved per attempt).
  get layout() {
    return { start: this.state.start, loose: this.state.loose };
  }

  label(type) {
    return this.allowed[type]?.label || this.catalog[type].label;
  }

  category(type) {
    return this.catalog[type].category;
  }

  // Accepts a saved state, or a bare program array (drafts from before free placement).
  setState(state) {
    if (Array.isArray(state)) state = { program: state };
    if (!state || !Array.isArray(state.program)) throw new Error("bad workspace state");
    const point = (p) => (p && Number.isFinite(p.x) && Number.isFinite(p.y) ? { x: Math.max(0, p.x), y: Math.max(0, p.y) } : { ...DEFAULT_START });
    const loose = (Array.isArray(state.loose) ? state.loose : [])
      .filter((s) => s && Array.isArray(s.blocks) && s.blocks.length)
      .map((s) => ({ ...point(s), blocks: s.blocks }));
    this.state = { start: point(state.start), program: state.program, loose };
    this.render();
  }

  // Replace only the connected program (e.g. from the code view). Loose blocks stay put,
  // and get fresh ids if the new program reused theirs.
  setProgram(program) {
    this.state.program = program;
    const taken = collectIds(program);
    for (const stack of this.state.loose) freshenIds(stack.blocks, taken);
    this.render();
  }

  looseCount() {
    let n = 0;
    for (const stack of this.state.loose) n += collectIds(stack.blocks).size;
    return n;
  }

  changed() {
    this.state.loose = this.state.loose.filter((s) => s.blocks.length);
    this.render();
    this.onChange(this.state);
  }

  // --- palette -------------------------------------------------------------

  renderPalette() {
    this.palette.replaceChildren();
    for (const block of this.level.blocks) {
      const item = el("div", `palette-item block cat-${this.category(block.type)} type-${block.type}`);
      item.append(el("span", "palette-label", block.label));
      const snippet = this.level.snippets?.[block.type];
      if (snippet) item.append(el("code", "palette-snippet", snippet.split("\n")[0]));
      item.draggable = true;
      item.dataset.type = block.type;
      item.title = `Drag “${block.label}” into the play area (in code view: click to insert)`;
      item.addEventListener("click", () => this.onPaletteClick?.(block.type));
      item.addEventListener("dragstart", (e) => {
        const rect = item.getBoundingClientRect();
        this.drag = {
          kind: "new",
          type: block.type,
          category: this.category(block.type),
          grab: { dx: e.clientX - rect.left, dy: e.clientY - rect.top },
          height: rect.height,
          moving: [],
        };
        e.dataTransfer.setData("text/plain", block.type);
        e.dataTransfer.effectAllowed = "copy";
      });
      item.addEventListener("dragend", () => this.endDrag());
      this.palette.append(item);
    }
  }

  // --- rendering -----------------------------------------------------------

  render() {
    this.canvas.replaceChildren();
    const main = this.renderStack(this.state.start, this.state.program, { kind: "main" }, "main");
    const hat = el("div", "hat", "▶ start");
    hat.draggable = true;
    hat.title = "Blocks snapped under ▶ start are your program. Drag this to move the whole program.";
    main.prepend(hat);
    this.canvas.append(main);
    for (const stack of this.state.loose) {
      const stackEl = this.renderStack(stack, stack.blocks, { kind: "loose", stack }, "loose");
      stackEl.title = "Not connected to ▶ start: these blocks won't run";
      this.canvas.append(stackEl);
    }
    // Let the canvas grow past the furthest block so there is always room to scroll.
    let right = 0;
    let bottom = 0;
    for (const stackEl of this.canvas.children) {
      right = Math.max(right, stackEl.offsetLeft + stackEl.offsetWidth);
      bottom = Math.max(bottom, stackEl.offsetTop + stackEl.offsetHeight);
    }
    this.canvas.style.width = `${right + 200}px`;
    this.canvas.style.height = `${bottom + 200}px`;
  }

  renderStack(pos, list, owner, className) {
    const stackEl = el("div", `stack ${className}`);
    stackEl.style.left = `${pos.x}px`;
    stackEl.style.top = `${pos.y}px`;
    stackEl.append(this.renderList(list, owner));
    return stackEl;
  }

  renderList(list, owner) {
    const container = el("div", owner.kind === "body" ? "stmt-list" : "stmt-list root");
    this.lists.set(container, { list, owner });
    if (list.length === 0) container.append(el("div", "placeholder", owner.kind === "main" ? "Snap blocks here" : "drop blocks here"));
    for (const node of list) container.append(this.renderNode(node));
    return container;
  }

  renderNode(node) {
    const spec = this.catalog[node.type];
    const block = el("div", `block cat-${spec.category} type-${node.type}`);
    block.dataset.id = node.id;
    block.draggable = true;

    const row = el("div", "block-row");
    for (const part of TEMPLATES[node.type] || ["label"]) {
      const [kind, name] = part.split(":");
      if (kind === "label") row.append(el("span", "block-label", this.label(node.type)));
      else if (kind === "txt") row.append(el("span", "block-text", name));
      else if (kind === "param") row.append(this.renderParam(node, spec.params.find((p) => p.name === name)));
      else if (kind === "slot") row.append(this.renderSlot(node, name));
    }
    const remove = el("button", "block-remove", "×");
    remove.type = "button";
    remove.title = "Delete block";
    remove.addEventListener("click", (e) => {
      e.stopPropagation();
      this.take(node.id, false);
      this.changed();
    });
    row.append(remove);
    block.append(row);

    for (const body of spec.bodies) {
      if (body === "else") block.append(el("div", "block-row else-row", "else"));
      block.append(this.renderList(node[body] || (node[body] = []), { kind: "body", node, key: body }));
    }
    if (spec.bodies.length) block.append(el("div", "block-foot"));
    return block;
  }

  renderSlot(node, name) {
    const slot = el("span", "slot");
    slot.dataset.slot = name;
    this.slots.set(slot, { parent: node, slot: name });
    const child = node.args?.[name];
    if (child) slot.append(this.renderNode(child));
    else slot.classList.add("empty");
    return slot;
  }

  renderParam(node, param) {
    const constraint = this.allowed[node.type]?.params?.[param.name] || {};
    const value = node.params[param.name];
    const update = (v) => {
      node.params[param.name] = v;
      this.onChange(this.state);
    };
    const options = constraint.options || this.defaultOptions(param);

    if (options) {
      const select = el("select", `param param-${param.kind}`);
      select.setAttribute("aria-label", param.name);
      for (const option of options) {
        const opt = el("option", "", this.optionLabel(param, option));
        opt.value = JSON.stringify(option);
        opt.selected = option === value;
        select.append(opt);
      }
      select.addEventListener("change", () => update(JSON.parse(select.value)));
      return select;
    }

    const input = el("input", `param param-${param.kind}`);
    input.setAttribute("aria-label", param.name);
    if (param.kind === "number") {
      input.type = "number";
      input.step = "any";
      input.value = value;
      input.addEventListener("input", () => {
        const n = Number(input.value);
        if (input.value !== "" && Number.isFinite(n)) update(n);
      });
    } else {
      input.type = "text";
      input.value = value;
      input.size = Math.max(2, String(value).length + 1);
      if (param.kind === "var") input.pattern = "[A-Za-z_][A-Za-z0-9_]*";
      input.addEventListener("input", () => {
        input.size = Math.max(2, input.value.length + 1);
        update(input.value);
      });
    }
    return input;
  }

  defaultOptions(param) {
    if (param.kind === "tape_in") return range(this.level.inputs.length);
    if (param.kind === "tape_out") return range(this.level.expected_outputs.length);
    if (param.kind === "op") return param.ops;
    return null;
  }

  optionLabel(param, option) {
    if (param.kind === "tape_in") return `IN ${option}`;
    if (param.kind === "tape_out") return `OUT ${option}`;
    if (param.kind === "op") return OP_LABELS[option] || option;
    return String(option);
  }

  // --- finding and moving nodes ---------------------------------------------

  roots() {
    return [
      { list: this.state.program, owner: { kind: "main" } },
      ...this.state.loose.map((stack) => ({ list: stack.blocks, owner: { kind: "loose", stack } })),
    ];
  }

  // {list, index, owner} for a node in a list, {parent, slot} for a node in a value slot.
  findPlace(id) {
    const inList = (list, owner) => {
      for (let i = 0; i < list.length; i++) {
        if (list[i].id === id) return { list, index: i, owner };
        const found = inNode(list[i]);
        if (found) return found;
      }
      return null;
    };
    const inNode = (node) => {
      for (const [slot, child] of Object.entries(node.args || {})) {
        if (!child) continue;
        if (child.id === id) return { parent: node, slot };
        const found = inNode(child);
        if (found) return found;
      }
      for (const key of ["body", "else"]) {
        if (!Array.isArray(node[key])) continue;
        const found = inList(node[key], { kind: "body", node, key });
        if (found) return found;
      }
      return null;
    };
    for (const root of this.roots()) {
      const found = inList(root.list, root.owner);
      if (found) return found;
    }
    return null;
  }

  findNode(id) {
    for (const root of this.roots()) {
      const node = findNode(root.list, id);
      if (node) return node;
    }
    return null;
  }

  has(id) {
    return Boolean(id && this.findNode(id));
  }

  // Remove a node and return the removed nodes. With `tail`, a statement takes the
  // blocks snapped below it along (how stacks move). Call changed() afterwards.
  take(id, tail) {
    const place = this.findPlace(id);
    if (!place) return [];
    if (place.list) return place.list.splice(place.index, tail ? place.list.length - place.index : 1);
    const node = place.parent.args[place.slot];
    delete place.parent.args[place.slot];
    return [node];
  }

  blockElement(id) {
    return id ? this.canvas.querySelector(`.block[data-id="${CSS.escape(id)}"]`) : null;
  }

  // --- DUM-E's kick: remove one block, and put it back on undo -------------

  // Remove the block (with what's inside it) and return a record for restore().
  kickOut(id) {
    const blockEl = this.blockElement(id);
    const place = this.findPlace(id);
    if (!place || !blockEl) return null;
    const r = this.toCanvas(blockEl.getBoundingClientRect());
    const record = { pos: { x: Math.max(0, Math.round(r.x)), y: Math.max(0, Math.round(r.y)) } };
    if (place.slot) Object.assign(record, { kind: "slot", parentId: place.parent.id, slot: place.slot });
    else if (place.owner.kind === "body") Object.assign(record, { kind: "body", parentId: place.owner.node.id, key: place.owner.key, index: place.index });
    else Object.assign(record, { kind: place.owner.kind, stack: place.owner.stack, index: place.index });
    record.node = this.take(id, false)[0];
    this.changed();
    return record;
  }

  // Put a kicked block back where it was or, if that spot is gone, loose where it stood.
  restore(record) {
    const taken = new Set();
    for (const root of this.roots()) collectIds(root.list, taken);
    freshenIds([record.node], taken);
    const insert = (list) => {
      list.splice(Math.min(record.index, list.length), 0, record.node);
      return true;
    };
    let done = false;
    if (record.kind === "slot") {
      const parent = this.findNode(record.parentId);
      if (parent && !parent.args?.[record.slot]) {
        parent.args = parent.args || {};
        parent.args[record.slot] = record.node;
        done = true;
      }
    } else if (record.kind === "body") {
      const owner = this.findNode(record.parentId);
      if (owner && Array.isArray(owner[record.key])) done = insert(owner[record.key]);
    } else if (record.kind === "main") {
      done = insert(this.state.program);
    } else if (record.kind === "loose" && this.state.loose.includes(record.stack)) {
      done = insert(record.stack.blocks);
    }
    if (!done) this.state.loose.push({ ...record.pos, blocks: [record.node] });
    this.changed();
    return record.node.id;
  }

  // --- highlighting during playback ----------------------------------------

  highlight(id, className = "active") {
    for (const node of this.root.querySelectorAll(`.block.${className}`)) node.classList.remove(className);
    const target = this.blockElement(id);
    if (target) {
      target.classList.add(className);
      target.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  }

  // --- zoom ----------------------------------------------------------------

  // Scales the canvas with CSS `zoom`, so the scroll area grows with it. Screen
  // rects are converted back to canvas px in toCanvas() / dropPoint().
  setZoom(value) {
    this.zoom = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round(value * 100) / 100));
    this.canvas.style.zoom = this.zoom === 1 ? "" : String(this.zoom);
    this.root.style.setProperty("--ws-zoom", String(this.zoom));
    return this.zoom;
  }

  // --- drag & drop ---------------------------------------------------------

  toCanvas(rect) {
    const c = this.canvas.getBoundingClientRect();
    const z = this.zoom;
    return { x: (rect.left - c.left) / z, y: (rect.top - c.top) / z, w: rect.width / z, h: rect.height / z };
  }

  // Where the dragged block's top-left corner would land, in canvas coordinates.
  dropPoint(e) {
    const c = this.canvas.getBoundingClientRect();
    return {
      x: Math.max(0, Math.round((e.clientX - c.left - this.drag.grab.dx) / this.zoom)),
      y: Math.max(0, Math.round((e.clientY - c.top - this.drag.grab.dy) / this.zoom)),
    };
  }

  bindDnD() {
    // Don't start a drag from inside a text field or dropdown.
    this.root.addEventListener("pointerdown", (e) => {
      const block = e.target.closest(".block");
      if (!block) return;
      const onControl = e.target.closest("input, select, button");
      for (const b of this.root.querySelectorAll(".block")) b.draggable = !onControl;
    });

    this.root.addEventListener("dragstart", (e) => {
      const hat = e.target.closest(".hat");
      const block = hat ? null : e.target.closest(".block[data-id]");
      if (!hat && !block) return;
      e.stopPropagation();
      const grabbed = hat ? hat.parentElement : block;
      const rect = grabbed.getBoundingClientRect();
      const grab = { dx: e.clientX - rect.left, dy: e.clientY - rect.top };
      if (hat) {
        this.drag = { kind: "start", grab, moving: [grabbed] };
        e.dataTransfer.setDragImage(grabbed, grab.dx, grab.dy);
      } else {
        const id = block.dataset.id;
        const place = this.findPlace(id);
        if (!place) return;
        const node = place.list ? place.list[place.index] : place.parent.args[place.slot];
        // A statement drags the blocks snapped below it too.
        const moving = [block];
        if (place.list) {
          for (let next = block.nextElementSibling; next; next = next.nextElementSibling) {
            if (next.classList.contains("block")) moving.push(next);
          }
        }
        const last = moving[moving.length - 1].getBoundingClientRect();
        if (place.list && place.index === 0 && place.owner.kind === "loose") {
          e.dataTransfer.setDragImage(block.closest(".stack"), grab.dx, grab.dy);
        }
        this.drag = { kind: "move", id, type: node.type, category: this.category(node.type), grab, moving, height: last.bottom - rect.top };
      }
      e.dataTransfer.setData("text/plain", this.drag.id || "start");
      e.dataTransfer.effectAllowed = "move";
      requestAnimationFrame(() => this.drag?.moving.forEach((m) => m.classList.add("dragging")));
    });
    this.root.addEventListener("dragend", () => this.endDrag());

    this.root.addEventListener("dragover", (e) => {
      if (!this.drag) return;
      e.preventDefault(); // anywhere on the canvas is a valid drop: snapped or free
      e.dataTransfer.dropEffect = this.drag.kind === "new" ? "copy" : "move";
      this.showTarget(this.dropTarget(e));
    });
    this.root.addEventListener("dragleave", (e) => {
      if (!this.root.contains(e.relatedTarget)) this.clearMarks();
    });
    this.root.addEventListener("drop", (e) => {
      if (!this.drag) return;
      e.preventDefault();
      const target = this.dropTarget(e);
      this.clearMarks();
      this.applyDrop(target);
    });

    // Dropping a placed block back on the palette deletes it (and the blocks below it).
    const paletteArea = this.palette.closest(".palette") || this.palette;
    paletteArea.addEventListener("dragover", (e) => {
      if (this.drag?.kind === "move") {
        e.preventDefault();
        paletteArea.classList.add("trash");
      }
    });
    paletteArea.addEventListener("dragleave", () => paletteArea.classList.remove("trash"));
    paletteArea.addEventListener("drop", (e) => {
      paletteArea.classList.remove("trash");
      if (this.drag?.kind !== "move") return;
      e.preventDefault();
      this.take(this.drag.id, true);
      this.drag = null;
      this.changed();
    });
  }

  isMoving(element) {
    return this.drag.moving.some((m) => m === element || m.contains(element));
  }

  // {slot: {parent, slot, element}} | {list, index, at: {x, y}} | {free: {x, y}}
  dropTarget(e) {
    const p = this.dropPoint(e);
    if (this.drag.kind === "start") return { free: p };
    if (this.drag.category === "expression") {
      const slot = this.slotTarget(e, p);
      return slot ? { slot } : { free: p };
    }
    let best = null;
    for (const point of this.connectionPoints()) {
      const d = Math.hypot(point.x - p.x, point.attachY - p.y);
      if (d <= SNAP && (!best || d < best.d)) best = { ...point, d };
    }
    return best ? { list: best.list, index: best.index, at: { x: best.x, y: best.y } } : { free: p };
  }

  // The empty value slot under the pointer, or the one nearest the dragged block's left edge.
  slotTarget(e, p) {
    const usable = (slotEl) => slotEl && slotEl.classList.contains("empty") && this.canvas.contains(slotEl) && !this.isMoving(slotEl);
    const under = e.target.closest?.(".slot");
    if (usable(under)) return { ...this.slots.get(under), element: under };
    let best = null;
    for (const slotEl of this.canvas.querySelectorAll(".slot.empty")) {
      if (!usable(slotEl)) continue;
      const r = this.toCanvas(slotEl.getBoundingClientRect());
      const d = Math.hypot(r.x - p.x, r.y - p.y);
      if (d <= SNAP && (!best || d < best.d)) best = { d, slotEl };
    }
    return best ? { ...this.slots.get(best.slotEl), element: best.slotEl } : null;
  }

  // Every place a statement can snap: above/below each block, and into empty lists.
  // `attachY` is where the dragged block's top must be for that snap. At the top of a
  // loose stack the dragged blocks go above it, so their bottom meets its top.
  connectionPoints() {
    const points = [];
    // drag.height is in screen px; a palette block is drawn unzoomed, a moved one zoomed.
    const height = (this.drag.height || 30) / (this.drag.kind === "new" ? 1 : this.zoom);
    for (const listEl of this.canvas.querySelectorAll(".stmt-list")) {
      if (this.isMoving(listEl)) continue;
      const info = this.lists.get(listEl);
      if (!info) continue;
      const kids = [...listEl.children].filter((c) => c.classList.contains("block") && !this.drag.moving.includes(c));
      if (kids.length === 0 && info.owner.kind === "loose") continue; // that whole stack is being dragged
      if (kids.length === 0) {
        const r = this.toCanvas((listEl.querySelector(":scope > .placeholder") || listEl).getBoundingClientRect());
        points.push({ list: info.list, index: 0, x: r.x, y: r.y, attachY: r.y });
        continue;
      }
      kids.forEach((kid, i) => {
        const r = this.toCanvas(kid.getBoundingClientRect());
        const attachY = i === 0 && info.owner.kind === "loose" ? r.y - height : r.y;
        points.push({ list: info.list, index: i, x: r.x, y: r.y, attachY });
      });
      const r = this.toCanvas(kids[kids.length - 1].getBoundingClientRect());
      points.push({ list: info.list, index: kids.length, x: r.x, y: r.y + r.h, attachY: r.y + r.h });
    }
    return points;
  }

  showTarget(target) {
    this.clearMarks();
    if (target.slot) target.slot.element.classList.add("hover");
    else if (target.list) {
      this.indicator.style.left = `${target.at.x}px`;
      this.indicator.style.top = `${target.at.y - 2}px`;
      this.canvas.append(this.indicator);
    }
  }

  clearMarks() {
    this.indicator.remove();
    for (const s of this.root.querySelectorAll(".slot.hover")) s.classList.remove("hover");
  }

  applyDrop(target) {
    const drag = this.drag;
    this.drag = null;
    if (drag.kind === "start") {
      this.state.start = target.free;
      this.changed();
      return;
    }
    // A moved statement is removed only from its own list, together with everything
    // below it. Indexes computed while it was still there stay valid for any target list.
    const nodes = drag.kind === "new" ? [createNode(drag.type, this.catalog, this.allowed, this.level)] : this.take(drag.id, true);
    if (nodes.length) {
      if (target.slot) target.slot.parent.args[target.slot.slot] = nodes[0];
      else if (target.list) target.list.splice(target.index, 0, ...nodes);
      else this.state.loose.push({ ...target.free, blocks: nodes });
    }
    this.changed();
  }

  endDrag() {
    this.drag = null;
    this.clearMarks();
    for (const b of this.root.querySelectorAll(".dragging")) b.classList.remove("dragging");
  }
}

function range(n) {
  return Array.from({ length: n }, (_, i) => i + 1);
}
