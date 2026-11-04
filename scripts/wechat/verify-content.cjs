// Render real article snapshots locally without exposing drafts through reader APIs.
const fs = require("node:fs"),
  path = require("node:path"),
  assert = require("node:assert/strict");
const root = path.resolve(__dirname, "../..");
const { JSDOM } = require(root + "/miniprogram/node_modules/jsdom");
const dom = new JSDOM("<html><body></body></html>");
Object.assign(global, {
  window: dom.window,
  document: dom.window.document,
  Element: dom.window.Element,
  HTMLElement: dom.window.HTMLElement,
  getComputedStyle: dom.window.getComputedStyle,
});
global.wx = { getStorageSync() {}, nextTick: (f) => f(), pageScrollTo() {} };
const simulate = require(
  root + "/miniprogram/node_modules/miniprogram-simulate",
);
const { section } = require(root + "/miniprogram/dist/lib/view");
const out = root + "/artifacts/filing-wait";
const checks = [];
for (const name of ["product", "timeseries", "phm", "agent"]) {
  const a = JSON.parse(fs.readFileSync(out + "/" + name + ".json"));
  const entry = {
    name,
    id: a.id,
    status: a.status,
    version: a.version,
    sections: [],
    sourceCount: a.sources.length,
  };
  const ids = new Set(a.sources.map((e) => e.id));
  for (const key of ["reading", "insight"]) {
    const s = section(a.content[key], a.sources);
    const id = simulate.load(
      root + "/miniprogram/dist/components/content-section/index",
      { rootPath: root + "/miniprogram/dist" },
    );
    const c = simulate.render(id, {
      section: s,
      tone: key === "insight" ? "insight" : "reading",
    });
    c.attach(document.body);
    assert.ok(c.dom.textContent.includes(s.lead));
    for (const b of s.blocks) {
      for (const ref of b.evidence_ids) assert.ok(ids.has(ref));
      for (const text of [
        b.text,
        ...b.items,
        ...b.headers,
        ...b.rows.flat(),
      ].filter(Boolean))
        assert.ok(
          c.dom.textContent.includes(text),
          name + " missing rendered text",
        );
    }
    if (s.diagram) {
      assert.ok(s.diagramView);
      assert.equal(s.diagramView.nodes.length, s.diagram.nodes.length);
      for (const item of [...s.diagram.nodes, ...s.diagram.edges])
        for (const id of item.evidence_ids) assert.ok(ids.has(id));
    }
    entry.sections.push({
      section: key,
      blocks: s.blocks.length,
      tables: s.blocks.filter((b) => b.type === "table").length,
      diagramNodes: s.diagram?.nodes.length || 0,
      allTextRendered: true,
      referencesResolved: true,
    });
    c.detach();
  }
  checks.push(entry);
}
fs.writeFileSync(
  out + "/four-category-render.json",
  JSON.stringify(
    {
      environment:
        "local WXML component simulation with real database snapshots; drafts not published",
      checks,
    },
    null,
    2,
  ) + "\n",
);
console.log(JSON.stringify(checks, null, 2));
