#!/usr/bin/env node
'use strict';

// Build an isolated Simplified-Chinese Z-Library desktop copy inside this
// workspace. It never writes to /opt or the user's real profile.

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { spawnSync } = require('child_process');
const { readArchiveHeader, listFileEntries, readFileFromArchive, repackAsar } = require('./asar');

const ROOT = path.resolve(__dirname, '..');
const BUILD_ROOT = path.join(ROOT, 'build');
const STATE_DIR = path.join(ROOT, 'state');
const STATE_FILE = path.join(STATE_DIR, 'build.json');
const DICT = JSON.parse(fs.readFileSync(path.join(__dirname, 'zh-hans.json'), 'utf8'));
const RUNTIME_TEMPLATE = fs.readFileSync(path.join(__dirname, 'zh-hans-runtime.js'), 'utf8');

function fail(message) {
  console.error(`构建失败：${message}`);
  process.exit(1);
}

function hashFile(file) {
  return new Promise((resolve, reject) => {
    const hash = crypto.createHash('sha256');
    const stream = fs.createReadStream(file);
    stream.on('error', reject);
    stream.on('data', (chunk) => hash.update(chunk));
    stream.on('end', () => resolve(hash.digest('hex')));
  });
}

function isAppRunning() {
  const result = spawnSync('pgrep', ['-x', 'Z-Library'], { stdio: 'ignore' });
  return result.status === 0;
}

function findSource() {
  const candidates = [];
  if (process.env.ZLIB_SRC) candidates.push(path.resolve(process.env.ZLIB_SRC));
  candidates.push('/opt/Z-Library');
  for (const desktop of ['/usr/share/applications/Z-Library.desktop', path.join(process.env.HOME || '', 'Desktop/Z-Library.desktop')]) {
    try {
      const match = fs.readFileSync(desktop, 'utf8').match(/^Exec=(.+)$/m);
      if (match) {
        const first = match[1].trim().split(/\s+/)[0].replace(/^"|"$/g, '');
        candidates.push(path.dirname(first));
      }
    } catch {
      // optional desktop entry
    }
  }
  for (const candidate of [...new Set(candidates)]) {
    if (fs.existsSync(path.join(candidate, 'resources', 'app.asar')) &&
        fs.existsSync(path.join(candidate, 'Z-Library'))) {
      return candidate;
    }
  }
  fail('找不到已安装的 Z-Library（可用 ZLIB_SRC=程序目录 指定）');
}

function replaceOnce(source, needle, replacement, label) {
  const first = source.indexOf(needle);
  if (first < 0) throw new Error(`未找到补丁位置：${label}`);
  if (source.indexOf(needle, first + needle.length) >= 0) throw new Error(`补丁位置不唯一：${label}`);
  return source.slice(0, first) + replacement + source.slice(first + needle.length);
}

function patchRenderer(js, jsPath) {
  let out = js;
  out = replaceOnce(out, ',lng:"en"});j6.createRoot', ',lng:"zh"});j6.createRoot', `${jsPath}: 登录界面语言`);
  if (!RUNTIME_TEMPLATE.includes('/*__ZLIB_HANS_DICT__*/{}')) throw new Error('翻译运行时模板损坏');
  const runtime = RUNTIME_TEMPLATE.replace('/*__ZLIB_HANS_DICT__*/{}', JSON.stringify(DICT));
  out += `\n;${runtime}\n`;
  return out;
}

function patchMain(main) {
  let out = main;

  const menuLabels = [
    ["label: 'Library',", "label: '书库',"],
    ['submenu: [{ label: "Help",', 'submenu: [{ label: "帮助",'],
    ["label: 'Edit',", "label: '编辑',"],
    ["label: 'Navigation',", "label: '导航',"],
    ['label: "Go back",', 'label: "后退",'],
    ['label: "Jump forward",', 'label: "前进",'],
    ['label: "Refresh",', 'label: "刷新",'],
  ];
  for (const [needle, replacement] of menuLabels) out = replaceOnce(out, needle, replacement, `原生菜单 ${needle}`);

  out = replaceOnce(
    out,
    '    // Finding Domain\n    const domains = libraryStore.getDomains();',
    `    // Finding Domain
    let domains = libraryStore.getDomains();
    if (process.env.ZLIB_HANS_DOMAINS) {
        const requestedDomains = process.env.ZLIB_HANS_DOMAINS
            .split(",").map((item) => item.trim()).filter((item) => item.length > 0);
        const allowedDomains = new Set(domains);
        const selectedDomains = requestedDomains.filter((item) => allowedDomains.has(item));
        if (selectedDomains.length > 0) domains = selectedDomains;
    }`,
    '镜像候选列表'
  );

  out = replaceOnce(
    out,
    `        const connectionSettings = settingsStore.getSettings();
        function getProxyRunners() {`,
    `        const connectionSettings = settingsStore.getSettings();
        const zlibHansNet = process.env.ZLIB_HANS_NET;
        if (zlibHansNet === "clearnet" || zlibHansNet === "vless" || zlibHansNet === "tor") {
            connectionSettings.autoProxy = false;
            connectionSettings.proxy = zlibHansNet === "vless" ? ProxyType.xray : (zlibHansNet === "tor" ? ProxyType.tor : ProxyType.clearnet);
        } else if (zlibHansNet === "auto") {
            connectionSettings.autoProxy = true;
        }
        function getProxyRunners() {`,
    '连接模式覆盖'
  );

  out = replaceOnce(
    out,
    `        const languageCode = await languageCodePromise;
        if (languageCode && languageCode.length === 2) {
            connection.domainContainer.setSubdomain(languageCode);
        }`,
    `        const languageCode = await languageCodePromise;
        const zlibHansLanguage = process.env.ZLIB_HANS_SUBDOMAIN || "";
        if (/^[a-z]{2}$/.test(zlibHansLanguage)) {
            connection.domainContainer.setSubdomain(zlibHansLanguage);
        } else if (languageCode && languageCode.length === 2) {
            connection.domainContainer.setSubdomain(languageCode);
        }`,
    '网页语言子域'
  );

  out = replaceOnce(
    out,
    `    async getCredentials() {
        try {
            let key, id;`,
    `    async getCredentials() {
        if (process.env.ZLIB_HANS_ACCOUNT_ID && process.env.ZLIB_HANS_ACCOUNT_KEY) {
            return { id: process.env.ZLIB_HANS_ACCOUNT_ID, key: process.env.ZLIB_HANS_ACCOUNT_KEY };
        }
        try {
            let key, id;`,
    '启动器账号注入'
  );

  out = replaceOnce(
    out,
    `    async hasCredentials() {
        if (safeStorage.isEncryptionAvailable()) {`,
    `    async hasCredentials() {
        if (process.env.ZLIB_HANS_ACCOUNT_ID && process.env.ZLIB_HANS_ACCOUNT_KEY)
            return true;
        if (safeStorage.isEncryptionAvailable()) {`,
    '启动器账号存在性'
  );

  out = replaceOnce(
    out,
    `    clearCredentials() {
        this.store.delete("remix_userid");
        this.store.delete("remix_userkey");
    }`,
    `    clearCredentials() {
        this.store.delete("remix_userid");
        this.store.delete("remix_userkey");
        delete process.env.ZLIB_HANS_ACCOUNT_ID;
        delete process.env.ZLIB_HANS_ACCOUNT_KEY;
    }`,
    '账号退出清理环境变量'
  );

  out = replaceOnce(
    out,
    `    async function onLoggedIn(credentials) {
        debuger.debug("User is logged in");
        new ApiHandlers(credentials);`,
    `    async function onLoggedIn(credentials) {
        debuger.debug("User is logged in");
        if (process.env.ZLIB_HANS_ACCOUNT_EXPORT) {
            try {
                fs.writeFileSync(process.env.ZLIB_HANS_ACCOUNT_EXPORT, JSON.stringify({ id: credentials.id, key: credentials.key }), { encoding: "utf8", mode: 0o600 });
                fs.chmodSync(process.env.ZLIB_HANS_ACCOUNT_EXPORT, 0o600);
            }
            catch (error) {
                debuger.error(\`Unable to export credentials for launcher: \${error}\`);
            }
        }
        new ApiHandlers(credentials);`,
    '桌面版账号导出'
  );

  return out;
}

function linkOrCopy(src, dest) {
  try {
    fs.linkSync(src, dest);
  } catch {
    fs.copyFileSync(src, dest);
    try { fs.chmodSync(dest, fs.statSync(src).mode); } catch { /* best effort */ }
  }
}

function populateOverlay(sourceDir, appDir, patchedAsarPath) {
  fs.mkdirSync(appDir, { recursive: true });
  for (const name of fs.readdirSync(sourceDir)) {
    if (name === 'resources') continue;
    const src = path.join(sourceDir, name);
    const dest = path.join(appDir, name);
    if (name === 'Z-Library') linkOrCopy(src, dest);
    else fs.symlinkSync(src, dest);
  }
  const sourceResources = path.join(sourceDir, 'resources');
  const destResources = path.join(appDir, 'resources');
  fs.mkdirSync(destResources, { recursive: true });
  for (const name of fs.readdirSync(sourceResources)) {
    if (name === 'app.asar') continue;
    fs.symlinkSync(path.join(sourceResources, name), path.join(destResources, name));
  }
  fs.renameSync(patchedAsarPath, path.join(destResources, 'app.asar'));
}

async function main() {
  if (isAppRunning()) {
    fail('检测到 Z-Library 正在运行。请先正常退出软件，再重新执行构建（避免覆盖正在使用的文件）。');
  }
  for (const [key, value] of Object.entries(DICT)) {
    if (typeof key !== 'string' || typeof value !== 'string' || !key || !value) fail('词典包含空项');
    if (key === value) fail(`词典项未翻译：${key}`);
    if (Object.prototype.hasOwnProperty.call(DICT, value)) fail(`词典值也作为键存在，可能造成重复翻译：${value}`);
  }

  const sourceDir = findSource();
  const sourceAsar = path.join(sourceDir, 'resources', 'app.asar');
  const archive = readArchiveHeader(sourceAsar);
  let entries;
  let pkg;
  try {
    entries = listFileEntries(archive.header);
    pkg = JSON.parse(readFileFromArchive(sourceAsar, 'package.json').toString('utf8'));
  } finally {
    fs.closeSync(archive.fd);
  }
  const rendererPaths = entries
    .filter(({ path: filePath, node }) => /^dist\/assets\/index-[^/]+\.js$/.test(filePath) && !node.unpacked && !node.link)
    .map(({ path: filePath }) => filePath);
  if (rendererPaths.length !== 1) fail(`无法唯一定位前端脚本（找到 ${rendererPaths.length} 个）`);
  const rendererPath = rendererPaths[0];
  const indexHtmlPath = 'dist/index.html';
  const mainPath = 'dist-electron/main.js';

  let renderer = readFileFromArchive(sourceAsar, rendererPath).toString('utf8');
  let indexHtml = readFileFromArchive(sourceAsar, indexHtmlPath).toString('utf8');
  let mainJs = readFileFromArchive(sourceAsar, mainPath).toString('utf8');
  try {
    renderer = patchRenderer(renderer, rendererPath);
    mainJs = patchMain(mainJs);
    indexHtml = replaceOnce(indexHtml, 'lang="en"', 'lang="zh-CN"', 'index.html lang');
    indexHtml = replaceOnce(indexHtml, '<title>Vite + React + TS</title>', '<title>Z-Library</title>', 'index.html title');
    pkg.config = pkg.config || {};
    pkg.config.disableAutoUpdate = true;
  } catch (error) {
    fail(`${error.message}。当前安装版本 ${pkg.version} 可能未适配，原程序与旧构建均未被改动。`);
  }

  const replacements = {
    'package.json': Buffer.from(JSON.stringify(pkg, null, 2) + '\n', 'utf8'),
    [rendererPath]: Buffer.from(renderer, 'utf8'),
    [indexHtmlPath]: Buffer.from(indexHtml, 'utf8'),
    [mainPath]: Buffer.from(mainJs, 'utf8'),
  };

  const tmpRoot = path.join(ROOT, `.build-tmp-${process.pid}`);
  fs.rmSync(tmpRoot, { recursive: true, force: true });
  fs.mkdirSync(tmpRoot, { recursive: true });
  try {
    const patchedAsar = path.join(tmpRoot, 'app.asar');
    const archiveInfo = repackAsar(sourceAsar, replacements, patchedAsar);
    populateOverlay(sourceDir, path.join(tmpRoot, 'app'), patchedAsar);

    fs.rmSync(BUILD_ROOT, { recursive: true, force: true });
    fs.mkdirSync(BUILD_ROOT, { recursive: true });
    fs.renameSync(path.join(tmpRoot, 'app'), path.join(BUILD_ROOT, 'app'));

    fs.mkdirSync(STATE_DIR, { recursive: true });
    const manifest = {
      name: 'zlib-hans',
      version: pkg.version,
      sourceDir,
      sourceAsarSha256: await hashFile(sourceAsar),
      sourceAsarBytes: fs.statSync(sourceAsar).size,
      patchedAsarBytes: archiveInfo.bytes,
      patchedFiles: Object.keys(replacements),
      dictionaryEntries: Object.keys(DICT).length,
      builtAt: new Date().toISOString(),
    };
    fs.writeFileSync(STATE_FILE, JSON.stringify(manifest, null, 2) + '\n');
    console.log(`汉化版已生成：${path.join(BUILD_ROOT, 'app')}`);
    console.log(`适配版本：Z-Library ${pkg.version}；翻译词条：${manifest.dictionaryEntries}；汉化文件：${manifest.patchedFiles.join(', ')}`);
    console.log('原 /opt/Z-Library 与 ~/.config/Z-Library 均未改动。用 ./zlib-hans 启动。');
  } finally {
    fs.rmSync(tmpRoot, { recursive: true, force: true });
  }
}

main().catch((error) => fail(error?.stack || String(error)));
