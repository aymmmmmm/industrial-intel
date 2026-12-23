const { test } = require("node:test");
const assert = require("node:assert/strict");
const { API, api, list, loggedIn, offline, ok, open, overview, render, settle, status, store, t, tap, text } = require("./helper.cjs");

const DAILY = tap({ kind: "daily" });
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const UNSAVED = /微信已允许，授权尚未保存/;
let number = 0;
/** 授权回执按账号留在内存中，每个用例使用不同账号。 */
const newMember = () => "reader-" + ++number;
const receipts = (member) => `intel-subscriptions:${API}:${member}`;

/** 模拟服务器：记录授权次数和接收偏好，confirm 可以改写某次确认的响应。 */
function server({ template = "template-one", confirm, bound = true, ...channel } = {}) {
  const s = { grants: { daily: 0 }, prefs: { daily: false, weekly: false, major: false }, confirms: [], bound };
  t.reply = (o) => {
    if (o.url.endsWith("/confirm")) {
      s.confirms.push(o.data);
      if (confirm?.(o, s.confirms.length)) return;
      s.grants.daily++;
      ok(o, { id: "grant", status: "accepted" });
    } else if (o.url.endsWith("/bind")) {
      s.bound = true;
      ok(o, {});
    } else if (o.url.endsWith("/preferences")) {
      if (o.method === "PUT") s.prefs = { ...o.data };
      ok(o, s.prefs);
    } else if (o.url.endsWith("/reader/notifications")) {
      ok(o, { configured: true, sending_enabled: true, bound: s.bound, templates: { daily: template }, grants: { ...s.grants }, ...channel });
    } else if (o.url.includes("/overview")) ok(o, overview);
    else ok(o, list([]));
  };
  return s;
}
/** 模拟微信授权窗口。 */
function prompt(test_, answer = (o) => o.success({ [o.tmplIds[0]]: "accept" })) {
  const seen = [];
  wx.requestSubscribeMessage = (o) => {
    seen.push(o.tmplIds);
    answer(o);
  };
  test_.after(() => delete wx.requestSubscribeMessage);
  return seen;
}

test("推送页逐类说明时间和状态，没有模板的类别不提供订阅", async () => {
  loggedIn(newMember());
  server();
  const page = await open("notice");
  assert.match(text(page), /微信每次授权只能推送一条.*日报 ?工作日 08:30，有新文章时推送 ?订阅 ?周报 ?暂未开通 ?重要文章 ?暂未开通/);
});

test("推送未配置或已暂停时说明状态，不显示内部原因", async () => {
  loggedIn(newMember());
  server({ configured: false, message: "AppSecret 未配置" });
  const page = await open("notice");
  assert.match(text(page), /微信推送暂未开通/);
  assert.doesNotMatch(text(page), /AppSecret|订阅/);
  server({ sending_enabled: false });
  await page.instance.retry();
  assert.match(text(page), /推送已暂停，恢复后才会发送/);
});

test("订阅一次会保存授权并打开接收；关闭保留次数，再次开启不弹窗", async (test_) => {
  loggedIn(newMember());
  const s = server();
  const prompts = prompt(test_);
  const page = await open("notice");
  await page.instance.subscribe(DAILY);
  assert.deepEqual(prompts, [["template-one"]]);
  assert.match(s.confirms[0].receipt_id, UUID);
  assert.deepEqual(s.confirms[0], { kind: "daily", template_id: "template-one", receipt_id: s.confirms[0].receipt_id });
  assert.equal(s.prefs.daily, true);
  assert.deepEqual(t.toasts, ["已订阅一次"]);
  assert.match(text(page), /日报 ?剩余 1 次 ?关闭 ?再订一次/);
  await page.instance.closeNotice(DAILY);
  assert.match(text(page), /日报 ?已关闭，剩余 1 次 ?开启/);
  await page.instance.subscribe(DAILY);
  assert.deepEqual([prompts.length, s.prefs.daily], [1, true]);
  assert.equal(page.data.saving, false);
});

for (const [state, notice] of [["rejected", "本次授权未保存，请重新订阅"], ["consumed", "本次授权已用于通知"]])
  test(`服务器返回 ${state} 时如实提示`, async (test_) => {
    loggedIn(newMember());
    server({ confirm: (o) => { ok(o, { id: "grant", status: state }); return true; } });
    prompt(test_);
    const page = await open("notice");
    await page.instance.subscribe(DAILY);
    assert.deepEqual(t.toasts, [notice]);
    assert.doesNotMatch(text(page), UNSAVED);
  });

for (const [answer, notice] of [
  ["reject", "你未允许本次订阅"],
  ["ban", "微信不允许订阅这类通知，请检查订阅设置"],
  [undefined, "微信未返回授权结果，请重试"],
  [20004, "微信的订阅消息总开关已关闭，请在小程序设置中开启"],
])
  test(`微信返回 ${answer} 时不提交授权`, async (test_) => {
    loggedIn(newMember());
    const s = server();
    prompt(test_, (o) => (answer === 20004 ? o.fail({ errCode: answer }) : o.success({ "template-one": answer })));
    const page = await open("notice");
    await page.instance.subscribe(DAILY);
    assert.deepEqual(t.toasts, [notice]);
    assert.equal(s.confirms.length, 0);
    assert.equal(page.data.saving, false);
  });

test("保存授权时断网，重新打开后用同一编号补传，不再弹窗", async (test_) => {
  const member = newMember();
  loggedIn(member);
  const s = server({ confirm: (o, n) => n === 1 && (offline(o), true) });
  const prompts = prompt(test_);
  const page = await open("notice");
  await page.instance.subscribe(DAILY);
  assert.match(text(page), /授权尚未保存 ?重试/);
  api.clearSession();
  loggedIn(member);
  const again = await open("notice");
  assert.equal(prompts.length, 1);
  assert.deepEqual(s.confirms[0], s.confirms[1]);
  assert.match(text(again), /剩余 1 次/);
  assert.equal(s.prefs.daily, true);
});

test("本机存不下回执时仍会提交，点重试沿用同一编号", async (test_) => {
  const member = newMember();
  loggedIn(member);
  const s = server({ confirm: (o, n) => n === 1 && (offline(o), true) });
  const prompts = prompt(test_);
  const set = wx.setStorageSync;
  test_.mock.method(wx, "setStorageSync", (key, value) => {
    if (key === receipts(member)) throw Error("storage full");
    set(key, value);
  });
  const page = await open("notice");
  await page.instance.subscribe(DAILY);
  assert.match(t.toasts.at(-1), /微信已允许，保存授权失败/);
  await page.instance.subscribe(DAILY);
  assert.equal(prompts.length, 1);
  assert.deepEqual(s.confirms[0], s.confirms[1]);
  assert.doesNotMatch(text(page), UNSAVED);
});

test("授权已保存但次数读取失败时，不显示过时的次数", async (test_) => {
  loggedIn(newMember());
  server();
  prompt(test_);
  const page = await open("notice");
  const answer = t.reply;
  t.reply = (o) => (o.url.endsWith("/reader/notifications") ? offline(o) : answer(o));
  await page.instance.subscribe(DAILY);
  assert.deepEqual(t.toasts, ["授权已保存，剩余次数暂未更新"]);
  assert.match(text(page), /日报 ?剩余次数暂未更新/);
});

test("未保存的授权不会带到其他账号或其他模板", async (test_) => {
  const member = newMember();
  loggedIn(member);
  server({ confirm: (o) => (offline(o), true) });
  prompt(test_);
  const page = await open("notice");
  await page.instance.subscribe(DAILY);
  assert.match(text(page), UNSAVED);
  for (const [who, template] of [[newMember(), "template-one"], [member, "template-two"]]) {
    api.clearSession();
    loggedIn(who);
    server({ template });
    assert.doesNotMatch(text(await open("notice")), UNSAVED);
  }
});

test("授权窗口打开时换了账号，授权留给原账号保存", async (test_) => {
  const [member, other] = [newMember(), newMember()];
  loggedIn(member);
  const s = server();
  let answer;
  const prompts = prompt(test_, (o) => (answer = o));
  const page = await open("notice");
  const tapped = page.instance.subscribe(DAILY);
  api.clearSession();
  loggedIn(other);
  answer.success({ "template-one": "accept" });
  await tapped;
  assert.match(t.toasts.at(-1), /回到原账号/);
  assert.doesNotMatch(text(await open("notice")), UNSAVED);
  assert.equal(s.confirms.length, 0);
  const id = store.get(receipts(member)).pending[0].receiptId;
  api.clearSession();
  loggedIn(member);
  await page.instance.onShow();
  assert.deepEqual([prompts.length, s.confirms.map((c) => c.receipt_id)], [1, [id]]);
  assert.deepEqual(store.get(receipts(member)).pending, []);
});

test("旧版本留下的授权编号可以继续补传", async () => {
  const member = newMember();
  const legacy = "1862201f-b03b-45ee-82d7-6dda80501b4e";
  loggedIn(member);
  store.set(receipts(member), { daily: { templateId: "template-one", grantId: legacy } });
  const s = server({ confirm: (o, n) => n === 1 && (offline(o), true) });
  const page = await open("notice");
  assert.match(text(page), UNSAVED);
  await page.instance.subscribe(DAILY);
  const sent = { kind: "daily", template_id: "template-one", receipt_id: legacy, legacy_grant_id: legacy };
  assert.deepEqual(s.confirms, [sent, sent]);
  assert.doesNotMatch(text(page), UNSAVED);
});

test("连续点击只弹一次窗口；下一次授权使用新编号", async (test_) => {
  loggedIn(newMember());
  const s = server();
  const answers = [];
  prompt(test_, (o) => answers.push(o));
  const page = await open("notice");
  const first = page.instance.subscribe(DAILY);
  await page.instance.subscribe(DAILY);
  assert.equal(answers.length, 1);
  answers[0].success({ "template-one": "accept" });
  await first;
  const next = page.instance.subscribe(DAILY);
  answers[1].success({ "template-one": "accept" });
  await next;
  assert.equal(new Set(s.confirms.map((c) => c.receipt_id)).size, 2);
});

test("补传多个授权时，成功一个只清除一个", async () => {
  const member = newMember();
  loggedIn(member);
  const pending = ["e", "f"].map((end) => ({ kind: "daily", templateId: "template-one", receiptId: "1862201f-b03b-45ee-82d7-6dda80501b4" + end }));
  store.set(receipts(member), { version: 2, pending });
  const s = server({ confirm: (o, n) => n === 1 && (offline(o), true) });
  const page = await open("notice");
  assert.deepEqual(s.confirms.map((c) => c.receipt_id), pending.map((r) => r.receiptId));
  assert.deepEqual(store.get(receipts(member)).pending, pending.slice(0, 1));
  assert.match(text(page), UNSAVED);
});

test("未绑定微信时先绑定；取不到微信凭据则不提交", async (test_) => {
  loggedIn(newMember());
  server({ bound: false });
  test_.after(() => delete wx.login);
  wx.login = ({ fail }) => fail({ errMsg: "platform failure" });
  const page = await open("notice");
  assert.match(text(page), /还没有绑定微信/);
  await page.instance.bind();
  assert.ok(t.requests.every((o) => o.method === "GET"));
  assert.deepEqual(t.toasts, ["微信登录未完成，请重试"]);
  wx.login = ({ success }) => success({ code: "one-time" });
  await page.instance.bind();
  assert.match(text(page), /日报.*订阅/);
});

test("今日页订阅入口：游客去登录，未绑定去推送页，已绑定直接弹窗", async (test_) => {
  const guest = render("components/digest-reminder", { nextAt: "2099-01-04T00:30:00Z" });
  assert.match(text(guest), /下一期日报 ?2099年1月4日 08:30 ?订阅/);
  await guest.instance.tap(DAILY);
  assert.equal(t.opened, "/pages/login/index");
  loggedIn(newMember());
  server({ bound: false });
  const unbound = render("components/digest-reminder");
  await settle();
  await unbound.instance.tap(DAILY);
  assert.equal(t.opened, "/pages/notice/index");
  api.clearSession();
  loggedIn(newMember());
  server();
  const prompts = prompt(test_);
  const c = render("components/digest-reminder", { nextAt: "2099-01-04T00:30:00Z" });
  await settle();
  await c.instance.tap(DAILY);
  assert.equal(prompts.length, 1);
  assert.match(text(c), /已订阅下一期日报 ?2099年1月4日 08:30，有新文章时推送/);
  assert.doesNotMatch(text(c), /08:30 ?订阅/);
});

test("订阅时登录失效，推送页回到登录入口", async (test_) => {
  loggedIn(newMember());
  server({ confirm: (o) => { status(o, 401, "请登录后继续"); return true; } });
  prompt(test_);
  const page = await open("notice");
  await page.instance.subscribe(DAILY);
  assert.equal(page.data.authRequired, true);
  assert.equal(api.hasSession(), false);
});
