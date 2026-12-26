"use strict";
// Minimal DOM for the extractor tests: positioned elements, hit testing by paint order, simple selectors.

class El {
  constructor(tag, attrs, parent, doc) {
    this.tagName = tag.toUpperCase();
    this.attrs = attrs;
    this.parentElement = parent;
    this.ownerDocument = doc;
    this.nodes = [];
    this.style = {};
    (attrs.style || "").split(";").forEach((rule) => {
      const at = rule.indexOf(":");
      if (at > 0) this.style[rule.slice(0, at).trim()] = rule.slice(at + 1).trim();
    });
  }
  getAttribute(name) {
    return name in this.attrs ? this.attrs[name] : null;
  }
  get textContent() {
    return this.nodes.map((n) => (n instanceof El ? n.textContent : n.nodeValue)).join("");
  }
  set textContent(value) {
    this.nodes = [{ nodeValue: value, parentElement: this }];
  }
  descendants() {
    return this.nodes.filter((n) => n instanceof El).flatMap((n) => [n, ...n.descendants()]);
  }
  contains(other) {
    for (let cur = other; cur; cur = cur.parentElement) if (cur === this) return true;
    return false;
  }
  matches(selector) {
    return selector.split(",").some((part) => {
      const one = part.trim();
      if (one === "body *") return this.tagName !== "BODY";
      if (one[0] === "#") return this.attrs.id === one.slice(1);
      const attr = one.match(/^\[([\w-]+)([*^]?)="([^"]*)"\]$/);
      if (!attr) return this.tagName === one.toUpperCase();
      const value = this.getAttribute(attr[1]);
      if (value == null) return false;
      if (attr[2] === "*") return value.includes(attr[3]);
      if (attr[2] === "^") return value.startsWith(attr[3]);
      return value === attr[3];
    });
  }
  closest(selector) {
    for (let cur = this; cur; cur = cur.parentElement) if (cur.matches(selector)) return cur;
    return null;
  }
  querySelectorAll(selector) {
    return this.descendants().filter((el) => el.matches(selector));
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
  getBoundingClientRect() {
    const [left, top, width, height] = ["left", "top", "width", "height"].map((k) => parseFloat(this.style[k]) || 0);
    return { left, top, width, height, right: left + width, bottom: top + height };
  }
  remove() {
    this.parentElement.nodes = this.parentElement.nodes.filter((n) => n !== this);
  }
}

function parse(html) {
  const doc = { title: "Trading 212", location: { hostname: "app.trading212.com" } };
  doc.defaultView = {
    innerWidth: 1707,
    innerHeight: 912,
    getComputedStyle: (el) => ({
      display: el.style.display || "block",
      visibility: el.style.visibility || "visible",
      opacity: el.style.opacity || "1",
      color: el.style.color || "rgb(255, 255, 255)",
    }),
  };
  const body = new El("body", { style: "left:0;top:0;width:1707px;height:912px" }, null, doc);
  doc.body = body;
  let cur = body;
  const source = html.slice(html.indexOf("<body>") + 6, html.indexOf("</body>")).replace(/<!--[\s\S]*?-->/g, "");
  for (const token of source.match(/<[^>]+>|[^<]+/g)) {
    if (token.startsWith("</")) {
      cur = cur.parentElement;
    } else if (token[0] === "<") {
      const attrs = {};
      for (const m of token.matchAll(/([\w-]+)="([^"]*)"/g)) attrs[m[1]] = m[2];
      const el = new El(token.match(/^<(\w+)/)[1], attrs, cur, doc);
      cur.nodes.push(el);
      cur = el;
    } else {
      cur.nodes.push({ nodeValue: token, parentElement: cur });
    }
  }
  doc.querySelectorAll = (selector) => body.querySelectorAll(selector);
  doc.querySelector = (selector) => body.querySelector(selector);
  doc.elementsFromPoint = (x, y) =>
    [body, ...body.descendants()]
      .filter((el) => {
        const r = el.getBoundingClientRect();
        return x >= r.left && x < r.right && y >= r.top && y < r.bottom;
      })
      .reverse();
  doc.createTreeWalker = (rootNode) => {
    const texts = [];
    (function walk(el) {
      el.nodes.forEach((n) => (n instanceof El ? walk(n) : texts.push(n)));
    })(rootNode);
    return { nextNode: () => texts.shift() || null };
  };
  return doc;
}

module.exports = { parse };
