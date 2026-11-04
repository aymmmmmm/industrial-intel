async function connect(match) {
  const ts = await (await fetch("http://127.0.0.1:9420/json/list")).json();
  const t = ts.find(match);
  if (!t) throw Error("Target missing");
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  await new Promise((r, j) => {
    ws.onopen = r;
    ws.onerror = j;
  });
  let seq = 0;
  const pending = new Map();
  const events = [];
  ws.onmessage = (ev) => {
    const d = JSON.parse(ev.data);
    if (d.id) {
      const p = pending.get(d.id);
      pending.delete(d.id);
      if (d.error) p.reject(Error(JSON.stringify(d.error)));
      else p.resolve(d.result);
    } else events.push(d);
  };
  return {
    target: t,
    events,
    close: () => ws.close(),
    call: (method, params = {}) =>
      new Promise((resolve, reject) => {
        const id = ++seq;
        pending.set(id, { resolve, reject });
        ws.send(JSON.stringify({ id, method, params }));
      }),
  };
}
module.exports = { connect };
