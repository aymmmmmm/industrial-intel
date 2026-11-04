// Upload or preview an isolated phone build. Never submit for review or publish.
const fs = require("node:fs");
const path = require("node:path");
const ci = require("./ci/node_modules/miniprogram-ci");
const root = path.resolve(__dirname, "../..");
const mode = process.argv[2];
const requested = process.argv[3];
const version = process.env.INTEL_WECHAT_VERSION || "0.1.5";
if (!/^\d+\.\d+\.\d+$/.test(version)) throw Error("Invalid release version");
const out = path.join(root, "artifacts", "phone-release-" + version);
const description = process.env.INTEL_WECHAT_DESCRIPTION ||
  "工业情报：阅读导航与固定操作栏、专题关注反馈、搜索和空页面优化";
(async () => {
  process.umask(0o077);
  if (process.env.INTEL_WECHAT_CI_PROXY) ci.proxy(process.env.INTEL_WECHAT_CI_PROXY);
  if (!["upload", "preview"].includes(mode) || !requested)
    throw Error("Usage: release.cjs upload|preview BUILD_DIRECTORY");
  const build = fs.realpathSync(requested);
  if (path.dirname(build) !== path.join(root, "artifacts/phone-builds"))
    throw Error("Only isolated phone builds may be uploaded");
  const info = JSON.parse(fs.readFileSync(path.join(build, "build-info.json")));
  const projectConfig = JSON.parse(
    fs.readFileSync(path.join(build, "project.config.json")),
  );
  if (
    info.appid !== "wxd0654a28376cf863" ||
    projectConfig.appid !== info.appid ||
    info.apiBase !== "https://api.msg4anym.cn/api"
  )
    throw Error("Phone build identity or API mismatch");
  if (!projectConfig.setting.urlCheck)
    throw Error("Domain checking must remain enabled");
  const project = new ci.Project({
    appid: info.appid,
    type: "miniProgram",
    projectPath: build,
    privateKeyPath: path.join(root, "data/credentials/wechat-upload.key"),
    ignores: ["node_modules/**/*", "build-info.json"],
  });
  fs.mkdirSync(out, { recursive: true, mode: 0o700 });
  const common = {
    project,
    desc: description,
    setting: { useProjectConfig: true },
    robot: 1,
    threads: 2,
    onProgressUpdate: () => {},
  };
  const result =
    mode === "upload"
      ? await ci.upload({ ...common, version })
      : await ci.preview({
          ...common,
          qrcodeFormat: "image",
          qrcodeOutputDest: path.join(out, "preview.jpg"),
          pagePath: "pages/today/index",
        });
  const report = {
    success: true,
    mode,
    version,
    description,
    appid: info.appid,
    build,
    apiBase: info.apiBase,
    completed_at: new Date().toISOString(),
    subPackageInfo: result.subPackageInfo,
    phone_verified: false,
    submitted_for_review: false,
    published: false,
  };
  if (mode === "upload") {
    info.uploaded = true;
    info.uploaded_at = report.completed_at;
    info.version = version;
  } else {
    info.preview_generated = true;
    info.preview_generated_at = report.completed_at;
  }
  fs.writeFileSync(
    path.join(build, "build-info.json"),
    JSON.stringify(info, null, 2) + "\n",
  );
  fs.writeFileSync(
    path.join(out, mode + "-result.json"),
    JSON.stringify(report, null, 2) + "\n",
  );
  console.log(JSON.stringify(report));
  process.exit(0);
})().catch((e) => {
  const failure = {
    success: false,
    mode,
    error: String(e.message || e).slice(0, 1200),
    code: e.errCode || e.code,
  };
  fs.mkdirSync(out, { recursive: true, mode: 0o700 });
  fs.writeFileSync(
    path.join(out, mode + "-error.json"),
    JSON.stringify(failure, null, 2) + "\n",
  );
  console.error(JSON.stringify(failure));
  process.exit(1);
});
