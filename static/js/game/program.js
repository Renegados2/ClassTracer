// Program tree helpers. A program is an array of statement nodes:
//   {id, type, params: {...}, args: {slot: node}, body?: [...], else?: [...]}
// (same JSON the server validates in apps/engine/program.py).

let nextId = 1;

export function syncIds(program) {
  walk(program, (node) => {
    const n = Number(String(node.id || "").replace(/^b/, ""));
    if (Number.isFinite(n) && n >= nextId) nextId = n + 1;
  });
}

function freshId() {
  return `b${nextId++}`;
}

export function walk(list, visit) {
  for (const node of list) walkNode(node, visit);
}

function walkNode(node, visit) {
  visit(node);
  for (const child of Object.values(node.args || {})) if (child) walkNode(child, visit);
  for (const key of ["body", "else"]) if (Array.isArray(node[key])) walk(node[key], visit);
}

function defaultParam(param, constraint, level) {
  if (constraint && "default" in constraint) return constraint.default;
  if (constraint && Array.isArray(constraint.options)) return constraint.options[0];
  switch (param.kind) {
    case "tape_in":
    case "tape_out":
      return 1;
    case "var":
      return "x";
    case "number":
      return 0;
    case "text":
      return "";
    case "op":
      return param.ops[0];
    default:
      return null;
  }
}

export function createNode(type, catalog, allowed, level) {
  const spec = catalog[type];
  const constraints = allowed[type]?.params || {};
  const node = { id: freshId(), type, params: {}, args: {} };
  for (const param of spec.params) node.params[param.name] = defaultParam(param, constraints[param.name], level);
  for (const body of spec.bodies) node[body] = [];
  return node;
}

// Where a node lives: {list, index} for statements, {parent, slot} for values.
export function locate(list, id) {
  for (let i = 0; i < list.length; i++) {
    if (list[i].id === id) return { list, index: i };
    const found = locateInside(list[i], id);
    if (found) return found;
  }
  return null;
}

function locateInside(node, id) {
  for (const [slot, child] of Object.entries(node.args || {})) {
    if (!child) continue;
    if (child.id === id) return { parent: node, slot };
    const found = locateInside(child, id);
    if (found) return found;
  }
  for (const key of ["body", "else"]) {
    if (!Array.isArray(node[key])) continue;
    const found = locate(node[key], id);
    if (found) return found;
  }
  return null;
}

export function findNode(program, id) {
  let result = null;
  walk(program, (node) => {
    if (node.id === id) result = node;
  });
  return result;
}

export function contains(node, id) {
  let hit = false;
  walkNode(node, (n) => {
    if (n.id === id) hit = true;
  });
  return hit;
}

export function detach(program, id) {
  const loc = locate(program, id);
  if (!loc) return null;
  if (loc.list) return loc.list.splice(loc.index, 1)[0];
  const node = loc.parent.args[loc.slot];
  delete loc.parent.args[loc.slot];
  return node;
}

export function isEmpty(program) {
  return program.length === 0;
}

// Every id used in a list of nodes.
export function collectIds(list, into = new Set()) {
  walk(list, (node) => node.id && into.add(node.id));
  return into;
}

// Give fresh ids to nodes whose id is already in `taken` (e.g. loose blocks after the
// code view rebuilt the program with ids b1, b2, ...). Updates `taken`.
export function freshenIds(list, taken) {
  walk(list, (node) => {
    if (!node.id || taken.has(node.id)) node.id = freshId();
    taken.add(node.id);
  });
}
