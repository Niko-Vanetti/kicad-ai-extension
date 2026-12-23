// Corre el guion de ui/live.html en Node con un DOM mínimo y un fetch de mentira, para
// probar los botones de «rutear a la vista» sin navegador.
//   node ui_live_harness.js ruta/a/live.html estado.json
// Escribe en la salida un JSON: {cards: [...], calls: [...]} tras pulsar los botones que se
// le pidan en estado.json ("press": ["Empezar", ...]); cada pulsación usa el estado siguiente
// de "after" si lo hay.
"use strict";
const fs = require("fs");

const html = fs.readFileSync(process.argv[2], "utf8");
const input = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const script = html.match(/<script>([\s\S]*)<\/script>/)[1];

class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.attrs = {}; this.listeners = {};
    this.textContent = ""; this.hidden = false; this.disabled = false; this.dataset = {};
    this.title = ""; this.className = "";
  }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "class") this.className = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  append(...nodes) {
    for (const n of nodes) {
      if (n === null || n === undefined) continue;
      this.children.push(typeof n === "string" ? Object.assign(new El("#text"), { textContent: n }) : n);
    }
  }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  addEventListener(name, fn) { (this.listeners[name] = this.listeners[name] || []).push(fn); }
  get childNodes() { return this.children; }
  querySelector() { return null; }
  scrollIntoView() {}
  text() { return this.textContent + this.children.map(c => c.text()).join(" "); }
  find(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c.find(pred, out)); return out; }
}

const byId = {};
for (const m of html.matchAll(/<(\w+)[^>]*\bid="([^"]+)"([^>]*)>/g)) {
  const node = new El(m[1]);
  node.hidden = /\bhidden\b/.test(m[3]);
  byId[m[2]] = node;
}
global.document = {
  getElementById: (id) => byId[id] || (byId[id] = new El("div")),
  createElement: (tag) => new El(tag),
  createElementNS: (_ns, tag) => new El(tag),
  querySelector: () => null,
  querySelectorAll: () => [],
  documentElement: {},
  title: "",
};
global.location = { search: "?t=x" };
Object.defineProperty(globalThis, "navigator", { value: { language: "es", languages: ["es"] }, configurable: true });
global.confirm = () => false;
global.setInterval = () => 0;

let states = [input.state, ...(input.after || [])];
const calls = [];
global.fetch = async (path, opts) => {
  const body = opts && opts.body ? JSON.parse(opts.body) : null;
  if (opts && opts.method === "POST") calls.push({ path, body });
  const data = path === "/api/live/state" ? states[0] : { ok: true, estado: "x" };
  return { ok: true, statusText: "OK", json: async () => data };
};

const settle = () => new Promise(r => setTimeout(r, 20));

(async () => {
  new Function(script)();
  await settle();
  const cards = [];
  const snap = () => {
    const sec = byId.routeSec;
    cards.push({
      hidden: sec.hidden,
      text: byId.route.text(),
      buttons: byId.route.find(n => n.tagName === "button").map(b => b.textContent),
      planCards: byId.plans.children.length,
    });
  };
  snap();
  for (const label of input.press || []) {
    const btn = byId.route.find(n => n.tagName === "button" && n.textContent === label)[0];
    if (!btn) { cards.push({ missing: label }); break; }
    if (states.length > 1) states = states.slice(1);   // lo que verá la ventana tras el clic
    for (const fn of btn.listeners.click || []) await fn();
    await settle();
    // poll(true) tras el clic vuelve a pintar con el estado siguiente
    snap();
  }
  process.stdout.write(JSON.stringify({ cards, calls }));
})().catch(e => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
