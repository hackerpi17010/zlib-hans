#!/usr/bin/env node
'use strict';

// Low-volume mirror latency probe: exactly one GET /eapi/info/ok per mirror.
// Only runs when the user invokes `./zlib-comb probe`; results stay in state/.

const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const DOMAINS = JSON.parse(fs.readFileSync(path.join(ROOT, 'config', 'domains.json'), 'utf8'))
  .filter((domain) => !domain.endsWith('.onion'));
const CONCURRENCY = Math.max(1, Math.min(8, Number(process.env.PROBE_CONCURRENCY || 6)));
const TIMEOUT_MS = Math.max(1000, Math.min(15000, Number(process.env.PROBE_TIMEOUT_MS || 3000)));
const KEEP = Math.max(2, Math.min(10, Number(process.env.PROBE_KEEP || 6)));
const SHOW_PROGRESS = process.env.PROBE_PROGRESS === "1";
const OUT = path.join(ROOT, 'state', 'fast-domains.json');

async function probe(domain) {
  const started = Date.now();
  try {
    const response = await fetch(`https://${domain}/eapi/info/ok`, {
      signal: AbortSignal.timeout(TIMEOUT_MS),
      headers: { accept: 'application/json', 'user-agent': 'Z-Library-Desktop-Localization-Probe/1.0' },
    });
    const text = await response.text();
    let data;
    try { data = JSON.parse(text); } catch { data = null; }
    const ok = response.status === 200 && data && data.success === 1;
    return { domain, ok, ms: Date.now() - started, status: response.status, error: ok ? '' : '响应校验失败' };
  } catch (error) {
    const reason = error?.name === 'TimeoutError' ? `超时 ${TIMEOUT_MS}ms` : (error?.cause?.code || error?.message || '网络错误');
    return { domain, ok: false, ms: Date.now() - started, status: 0, error: String(reason) };
  }
}

async function main() {
  console.log(`探测 ${DOMAINS.length} 个镜像，每个仅 1 次 GET /eapi/info/ok；并发 ${CONCURRENCY}，超时 ${TIMEOUT_MS}ms。`);
  const results = new Array(DOMAINS.length);
  let cursor = 0;
  let finished = 0;
  async function worker() {
    while (cursor < DOMAINS.length) {
      const index = cursor++;
      results[index] = await probe(DOMAINS[index]);
      finished++;
      if (SHOW_PROGRESS) {
        const item = results[index];
        console.log(`PROGRESS ${finished}/${DOMAINS.length} ${item.ok ? "OK" : "FAIL"} ${item.ms} ${item.domain}`);
      }
    }
  }
  await Promise.all(Array.from({ length: Math.min(CONCURRENCY, DOMAINS.length) }, worker));
  for (const item of results) {
    console.log(`${item.ok ? 'OK  ' : 'FAIL'}  ${String(item.ms).padStart(5)}ms  ${item.domain}${item.error ? `  (${item.error})` : ''}`);
  }
  const usable = results.filter((item) => item.ok).sort((a, b) => a.ms - b.ms);
  if (usable.length === 0) {
    console.error('没有任何镜像探测成功，未覆盖已有的加速列表。');
    process.exit(1);
  }
  fs.mkdirSync(path.join(ROOT, 'state'), { recursive: true });
  const payload = {
    generatedAt: new Date().toISOString(),
    timeoutMs: TIMEOUT_MS,
    domains: usable.slice(0, KEEP).map((item) => item.domain),
    results: usable.map(({ domain, ms }) => ({ domain, ms })),
  };
  fs.writeFileSync(OUT, JSON.stringify(payload, null, 2) + '\n');
  console.log(`\n最快可用：${payload.domains.join(', ')}`);
  console.log(`已写入 ${path.relative(ROOT, OUT)}（7 天内 ./zlib-comb 会自动只探测这几个候选）。`);
}

main().catch((error) => {
  console.error(`探测失败：${error?.stack || error}`);
  process.exit(1);
});
