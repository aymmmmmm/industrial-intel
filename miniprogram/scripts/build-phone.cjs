const fs = require("node:fs");
const path = require("node:path");
const { execFileSync } = require("node:child_process");
const { validatePhoneConfig } = require("./phone-config.cjs");
const root = path.resolve(__dirname, "..");
const configPath = path.join(root, "phone.config.json");
try {
  if (!fs.existsSync(configPath))
    throw new Error(
      "缺少 phone.config.json。请参考 phone.config.example.json 填写实际 AppID 和 HTTPS 接口。",
    );
  const config = validatePhoneConfig(
    JSON.parse(fs.readFileSync(configPath, "utf8")),
  );
  const builds = path.resolve(root, "../artifacts/phone-builds");
  fs.mkdirSync(builds, { recursive: true });
  const out = fs.mkdtempSync(path.join(builds, "miniprogram-"));
  const dist = path.join(out, "dist");
  try {
    execFileSync(
      process.execPath,
      [require.resolve("typescript/bin/tsc"), "--outDir", dist],
      { cwd: root, stdio: "inherit" },
    );
    function copy(from, to) {
      fs.mkdirSync(to, { recursive: true });
      for (const entry of fs.readdirSync(from, { withFileTypes: true })) {
        if (entry.isDirectory())
          copy(path.join(from, entry.name), path.join(to, entry.name));
        else if (!entry.name.endsWith(".ts"))
          fs.copyFileSync(
            path.join(from, entry.name),
            path.join(to, entry.name),
          );
      }
    }
    copy(path.join(root, "src"), dist);
    fs.writeFileSync(
      path.join(dist, "config.js"),
      "exports.API_BASE = " + JSON.stringify(config.apiBase) + ";\n",
    );
    const project = {
      description: "工业情报手机体验版",
      miniprogramRoot: "dist/",
      compileType: "miniprogram",
      appid: config.appid,
      projectname: "industrial-intel-phone",
      setting: { es6: true, minified: true, urlCheck: true },
      condition: {},
    };
    fs.writeFileSync(
      path.join(out, "project.config.json"),
      JSON.stringify(project, null, 2) + "\n",
    );
    fs.writeFileSync(
      path.join(out, "build-info.json"),
      JSON.stringify(
        {
          built_at: new Date().toISOString(),
          ...config,
          uploaded: false,
          phone_verified: false,
        },
        null,
        2,
      ) + "\n",
    );
    console.log("手机工程已构建：" + out);
    console.log(
      "此结果尚未上传或通过手机验证。请用有该 AppID 权限的开发者账号导入并上传体验版。",
    );
  } catch (error) {
    fs.rmSync(out, { recursive: true, force: true });
    throw error;
  }
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
