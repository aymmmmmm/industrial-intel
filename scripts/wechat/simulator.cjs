const { connect } = require("./cdp.cjs");

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function simulator(currentApp) {
  async function ev(c, expression) {
    const v = await c.call("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    if (v.exceptionDetails)
      throw Error(
        JSON.stringify({
          description: v.exceptionDetails.exception?.description,
          preview: v.exceptionDetails.exception?.preview?.properties?.filter(
            (x) => ["errMsg", "message"].includes(x.name),
          ),
        }),
      );
    return v.result.value;
  }
  async function state() {
    return JSON.parse(
      await ev(
        currentApp(),
        `JSON.stringify((()=>{const p=typeof getCurrentPages === "function" ? getCurrentPages().at(-1) : null;return {route:p?.route||"",data:p?.data||{}}})())`,
      ),
    );
  }
  async function until(fn) {
    for (let i = 0; i < 80; i++) {
      if (await fn()) return;
      await pause(250);
    }
    throw Error("native wait timed out");
  }
  async function view() {
    const s = await state();
    return connect((t) => t.url.includes("/__pageframe__/" + s.route));
  }
  async function click(text) {
    const v = await view();
    try {
      const rect = await ev(
        v,
        `(()=>{const e=[...document.querySelectorAll('wx-button')].find(e=>e.textContent.trim()===${JSON.stringify(text)});if(!e)throw Error('button missing');e.scrollIntoView({block:'center'});return JSON.stringify(e.getBoundingClientRect().toJSON());})()`,
      );
      await pause(200);
      const b = JSON.parse(rect);
      for (const type of ["mousePressed", "mouseReleased"])
        await v.call("Input.dispatchMouseEvent", {
          type,
          x: b.x + b.width / 2,
          y: b.y + b.height / 2,
          button: "left",
          clickCount: 1,
        });
    } finally {
      v.close();
    }
    await pause(250);
  }
  return { ev, state, until, view, click };
}

module.exports = { pause, simulator };
