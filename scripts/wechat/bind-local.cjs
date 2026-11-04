// Keep the Linux developer tool's auxiliary HTTP servers on this host.
const net = require("node:net");
const originalListen = net.Server.prototype.listen;
net.Server.prototype.listen = function (...args) {
  if (args[0] && typeof args[0] === "object" && "port" in args[0]) {
    const options = args[0];
    if (!options.host || ["0.0.0.0", "::"].includes(options.host)) {
      args[0] = { ...options, host: "127.0.0.1" };
    }
  } else if (
    typeof args[0] === "number" ||
    (typeof args[0] === "string" && /^\d+$/.test(args[0]))
  ) {
    if (typeof args[1] !== "string") args.splice(1, 0, "127.0.0.1");
    else if (["0.0.0.0", "::"].includes(args[1])) args[1] = "127.0.0.1";
  }
  return originalListen.apply(this, args);
};
