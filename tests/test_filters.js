"use strict";

// Exercise the real UI code with a minimal DOM; no frontend dependencies are required.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

class Element {
  constructor(tag = "div") {
    this.tag = tag;
    this.children = [];
    this.value = "";
    this.events = {};
    this.classList = { toggle() {}, remove() {} };
  }
  append(...children) {
    for (const child of children) {
      child.parent = this;
      this.children.push(child);
    }
  }
  replaceChildren(...children) { this.children = []; this.append(...children); }
  add(option) { this.append(option); }
  addEventListener(event, callback) { this.events[event] = callback; }
  setAttribute() {}
  focus() {}
  remove() { this.parent.children = this.parent.children.filter(child => child !== this); }
  querySelector(tag) {
    for (const child of this.children) {
      if (child.tag === tag) return child;
      const found = child.querySelector(tag);
      if (found) return found;
    }
    return null;
  }
  createTHead() { const head = new Element("thead"); this.append(head); return head; }
  createTBody() { const body = new Element("tbody"); this.append(body); return body; }
  insertRow() { const row = new Element("tr"); this.append(row); return row; }
  insertCell() { const cell = new Element("td"); this.append(cell); return cell; }
}

const elements = new Map();
const document = {
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  },
  querySelector() { return { content: "token" }; },
  querySelectorAll() { return []; },
  createElement(tag) { return new Element(tag); },
  createTextNode(text) { return { tag: "text", text, querySelector() { return null; } }; }
};
const context = vm.createContext({
  document,
  window: { addEventListener() {}, confirm: () => true },
  Option: function (text, value) { const option = new Element("option"); option.text = text; option.value = value; return option; },
  fetch: () => new Promise(() => {}),
  setInterval() {},
});
vm.runInContext(fs.readFileSync("static/app.js", "utf8"), context);
vm.runInContext(`
  current = "results";
  table = {
    headers: ["comment_text", "code:positive", "code:question"],
    rows: [
      ["Great question", "true", "true"],
      ["Great", "true", "false"],
      ["Why?", "false", "true"],
      ["Other", "false", "false"]
    ]
  };
  updateColumns();
  render();
`, context);

function visibleCount() { return elements.get("row-count").textContent; }
function addFilter(column, value) {
  elements.get("add-filter").onclick();
  const filters = elements.get("filter-list").children;
  const filter = filters[filters.length - 1];
  const select = filter.querySelector("select");
  const input = filter.querySelector("input");
  select.value = String(column);
  select.events.input();
  input.value = value;
  input.events.input();
  return filter;
}

assert.equal(visibleCount(), "4 of 4 rows");
elements.get("filter-column").value = "1";
elements.get("filter").value = "TRUE";
elements.get("filter").events.input();
assert.equal(visibleCount(), "2 of 4 rows");
const questionFilter = addFilter(2, "true");
assert.equal(visibleCount(), "1 of 4 rows");
const textFilter = addFilter(0, "question");
assert.equal(visibleCount(), "1 of 4 rows");
textFilter.querySelector("input").value = "why";
textFilter.querySelector("input").events.input();
assert.equal(visibleCount(), "0 of 4 rows");
textFilter.querySelector("button").onclick();
assert.equal(visibleCount(), "1 of 4 rows");
questionFilter.querySelector("button").onclick();
assert.equal(visibleCount(), "2 of 4 rows");
elements.get("filter").value = "";
elements.get("filter").events.input();
const falseFilter = addFilter(2, "false");
assert.equal(visibleCount(), "2 of 4 rows");
elements.get("filter-column").value = "0";
elements.get("filter").value = "great";
elements.get("filter").events.input();
assert.equal(visibleCount(), "1 of 4 rows");
falseFilter.querySelector("button").onclick();
assert.equal(visibleCount(), "2 of 4 rows");
elements.get("add-row").onclick();
assert.equal(visibleCount(), "5 of 5 rows");
assert.equal(elements.get("filter-list").children.length, 0);
