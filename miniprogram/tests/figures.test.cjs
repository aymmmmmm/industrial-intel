const { test } = require("node:test");
const assert = require("node:assert/strict");
const { article, offline, ok, open, render, section, settle, simulate, t, tap, text } = require("./helper.cjs");

const HOST = "http://127.0.0.1:8769";
const image = (name) => ({
  url: `/api/reader/articles/a/images/${name}/plot.png`, source_url: "https://example.org/" + name,
  caption: name, attribution: "论文作者", license: "https://creativecommons.org/licenses/by/4.0/",
});
function mockWx(test_, methods) {
  const before = Object.fromEntries(Object.keys(methods).map((k) => [k, wx[k]]));
  Object.assign(wx, methods);
  test_.after(() => Object.assign(wx, before));
}

test("图解画出分支、推断标记和说明，循环关系改用文字说明", async () => {
  const { layoutDiagram } = require("../dist/lib/diagram");
  const graph = {
    kind: "logic", title: "告警分流", caption: "原文示例", alt: "告警判断后按恢复情况分流",
    nodes: ["告警", "已恢复", "信息不足"].map((label, i) => ({ id: "n" + (i + 1), label, evidence_ids: ["e1"] })),
    edges: [
      { from: "n1", to: "n2", label: "状态正常", basis: "reported", evidence_ids: ["e1"] },
      { from: "n1", to: "n3", label: "补充核对", basis: "inference", evidence_ids: ["e1"] },
    ],
  };
  const layout = layoutDiagram(graph);
  assert.deepEqual([layout.nodes.length, layout.edges.length], [3, 2]);
  for (const n of layout.nodes) assert.ok(n.x >= 0 && n.x + n.width <= layout.width && n.y + n.height <= layout.height);
  const c = render("components/article-diagram", { diagram: { ...graph, layout } });
  assert.match(text(c), /告警分流.*条件推断.*原文示例/);
  assert.doesNotMatch(text(c), /告警判断后按恢复情况分流/);
  graph.edges.push({ from: "n3", to: "n1", label: "循环", basis: "reported", evidence_ids: ["e1"] });
  assert.equal(layoutDiagram(graph), null);
  c.setData({ diagram: { ...graph, layout: null } });
  assert.match(text(c), /告警判断后按恢复情况分流/);
});

test("文章配图只请求一次，标明作者和许可，图片损坏时说明并保留正文", async (test_) => {
  const { readPhoto } = require("../dist/lib/source-photo");
  const revoked = [];
  mockWx(test_, { createBufferURL: () => "wxblob://image", revokeBufferURL: (src) => revoked.push(src) });
  const photo = image("frequency");
  const bytes = new Uint8Array([1, 2, 3]).buffer;
  t.reply = (o) => ok(o, o.responseType === "arraybuffer" ? bytes : article("a", { images: [photo], content: { reading: section("研究结果") } }));
  const page = await open("article", { id: "a" });
  assert.equal(await readPhoto(photo.url), bytes);
  const c = render("components/source-photo", { photo });
  await settle();
  assert.equal(c.data.src, "wxblob://image");
  const fetched = t.requests.filter((r) => r.responseType === "arraybuffer");
  assert.deepEqual(fetched.map((r) => [r.url, r.header]), [[HOST + photo.url, undefined]]);
  assert.match(text(page), /frequency.*论文作者 ·.*CC BY 4.0.*复制原图出处/);
  c.instance.copyImageSource(tap({ url: c.data.licenseUrl }));
  assert.equal(t.copied, photo.license);
  c.instance.imageError(tap({ src: c.data.src }));
  assert.ok(revoked.includes("wxblob://image"));
  assert.match(text(c), /配图加载失败/);
  assert.match(text(page), /研究结果/);
  const before = t.requests.length;
  for (const bad of ["https://other.org/image.png", "/api/reader/articles/a/images/v/../evil.png"])
    await assert.rejects(readPhoto(bad), /无效图片地址/);
  assert.equal(t.requests.length, before);
});

test("从日报打开的文章使用当期收录的配图", async () => {
  const frozen = article("a", { images: [image("included")] });
  t.reply = (o) => {
    if (o.responseType === "arraybuffer") offline(o);
    else ok(o, o.url.includes("/digests/") ? { sources: [frozen] } : article("a", { images: [image("updated")] }));
  };
  const page = await open("article", { id: "a", report: "daily" });
  await settle();
  assert.match(text(page), /配图加载失败 ?included/);
  assert.doesNotMatch(text(page), /updated/);
});

test("原文配图点开才加载，位图可以放大，加载失败时仍可用二维码和出处", async (test_) => {
  const previews = [];
  mockWx(test_, { previewImage: (o) => previews.push(o.current) });
  const figure = {
    caption: "图 4", source_url: "https://example.org/paper#fig-4", preview_kind: "raster",
    preview_url: "https://media.example.org/plot.png",
    source_qr_url: "/api/reader/articles/a/figure-links/doc/0123456789abcdef0123/qr.png",
  };
  t.reply = (o) => ok(o, article("a", { image_references: [figure] }));
  const page = await open("article", { id: "a" });
  assert.match(text(page), /原文配图 ?图 4/);
  assert.doesNotMatch(text(page), /原文二维码/);
  page.instance.showFigure(tap({ index: 0 }));
  assert.match(text(page), /复制原图出处 ?原文二维码/);

  const c = render("components/figure-sheet", { figure });
  await simulate.sleep(5);
  assert.equal(c.data.preview, figure.preview_url);
  c.instance.zoom();
  assert.deepEqual(previews, [figure.preview_url]);
  c.instance.imageError();
  assert.match(text(c), /原图加载失败/);
  c.instance.toggleQr();
  assert.equal(c.data.qr, HOST + figure.source_qr_url);
  assert.match(text(c), /长按保存二维码/);
  c.instance.qrError();
  assert.match(text(c), /二维码加载失败/);
  c.setData({ figure: { ...figure, preview_kind: "svg", preview_url: "https://arxiv.org/a.svg" } });
  c.instance.zoom();
  assert.deepEqual([c.data.svg, c.data.showQr, previews.length], [true, false, 1]);
  c.setData({ figure: { ...figure, preview_url: "http://insecure.example.org/a.png" } });
  assert.equal(c.data.preview, "");
});

test("放大配图和二维码只接受本站地址", (test_) => {
  const { previewCachedPhoto, qrImageUrl } = require("../dist/lib/source-photo");
  const visits = [];
  mockWx(test_, { previewImage: (o) => visits.push(o.current) });
  previewCachedPhoto(image("v").url);
  previewCachedPhoto("https://othersite.example.org/unsafe");
  assert.deepEqual(visits, [HOST + image("v").url]);
  assert.equal(qrImageUrl("https://othersite.example.org/qr.png"), "");
  assert.equal(qrImageUrl("/api/reader/articles/foo/figure-links/d/abc/qr.png"), "");
});
