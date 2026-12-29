/** Package the verified local view without a server, credentials or network connections. */
import { execFileSync } from 'node:child_process';
import { rename, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { build } from 'vite';

const root = fileURLToPath(new URL('../', import.meta.url));
const market = join(root, '../market-data-service');
const args = process.argv.slice(2);
const factors = args.includes('--factors');
const data = execFileSync(join(market, '.venv/bin/python'), [
  '-B', '-m', 'finscope_market_data.long_horizon.desk', ...args.filter(arg => arg !== '--factors'),
], { cwd: market, maxBuffer: 8 * 1024 * 1024, encoding: 'utf8' });
const { through, study, factorStudies } = JSON.parse(data);
if (factors && !factorStudies?.studies?.length) {
  throw new Error('没有通过核对的因子实验，未生成离线文件');
}
const name = factors ? '沪深因子实验' : '沪深跨年检验';
if (!/^\d{4}-\d{2}-\d{2}$/.test(through)) {
  throw new Error('研究截止日格式不正确');
}
const bundle = await build({
  root, configFile: false, logLevel: 'error', envFile: false,
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  build: {
    write: false, target: 'es2020', cssCodeSplit: false,
    lib: { entry: join(root, 'scripts/long-horizon-standalone.tsx'), formats: ['iife'], name: 'LocalStudy' },
  },
});
const files = (Array.isArray(bundle) ? bundle : [bundle]).flatMap(item => item.output);
const styles = files.find(f => f.fileName.endsWith('.css'))?.source;
const js = files.find(f => f.type === 'chunk' && f.isEntry)?.code;
if (!js || !styles) {
  throw new Error('缺少离线查看器脚本或样式');
}
const page = `<!doctype html><html lang="zh-CN"><head><meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:">
<title>FinScope · ${name} · ${through}</title>
<style>${styles}
* { box-sizing: border-box; }
body { margin: 0; padding: 20px; background: #0d151d; color: #e8f1f8; font-family: system-ui, sans-serif; }
#root { max-width: 1540px; min-width: 960px; margin: 0 auto; }
</style></head>
<body><main id="root" class="strategy-mode-shell" data-view="${factors ? 'factors' : ''}"></main>
<script type="application/json" id="report">${data.replaceAll('<', '\\u003c')}</script>
<script>${js.replace(/<\/script/gi, '<\\/script')}</script></body></html>`;
const suffix = study.version === 'cn-long-v1' ? '-v1' : '';
const output = join(market, 'data/long-horizon', name + '-' + through + suffix + '.html');
const temp = output + '.' + process.pid + '.tmp';
await writeFile(temp, page, { mode: 0o600, flag: 'wx' });
await rename(temp, output);
console.log(output);
