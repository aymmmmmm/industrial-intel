const fs = require("node:fs");
const path = require("node:path");
const { execFileSync } = require("node:child_process");
const root = path.resolve(__dirname, "..");
fs.rmSync(path.join(root, "dist"), { recursive: true, force: true });
execFileSync(process.execPath, [require.resolve("typescript/bin/tsc")], {
  cwd: root,
  stdio: "inherit",
});
function copy(dir, relative = "") {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const next = path.join(relative, entry.name);
    if (entry.isDirectory()) copy(path.join(dir, entry.name), next);
    else if (!entry.name.endsWith(".ts")) {
      const dest = path.join(root, "dist", next);
      fs.mkdirSync(path.dirname(dest), { recursive: true });
      fs.copyFileSync(path.join(dir, entry.name), dest);
    }
  }
}
copy(path.join(root, "src"));
const file = path.join(root, "local.config.json");
if (fs.existsSync(file)) {
  const config = JSON.parse(fs.readFileSync(file, "utf8"));
  if (!/^https?:\/\//.test(config.apiBase))
    throw new Error("apiBase must be an HTTP(S) URL");
  fs.writeFileSync(
    path.join(root, "dist/config.js"),
    "exports.API_BASE = " +
      JSON.stringify(config.apiBase.replace(/\/$/, "")) +
      ";\n",
  );
}
console.log("Native mini-program built in miniprogram/dist");
