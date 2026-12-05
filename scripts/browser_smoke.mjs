// 前端 DOM 级冒烟测试：jsdom 加载真实服务器页面，执行 app.js，
// mock Web Audio，驱动“载入示例→分析→点撞弦拍→修谱→新谱同拍再听→无解示例”全流程。
//
// 运行前提：服务器已在 http://127.0.0.1:8000 启动（见 README），并安装 jsdom：
//   npm install jsdom@24          # 任意目录
//   JSDOM_PKG=/path/to/node_modules/jsdom node scripts/browser_smoke.mjs
// 若在 scripts/ 或仓库根有 node_modules/jsdom，直接 `node scripts/browser_smoke.mjs` 即可。
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const { JSDOM } = require(process.env.JSDOM_PKG || 'jsdom');

const BASE = process.env.BASE_URL || 'http://127.0.0.1:8000';
const results = [];
function check(name, cond, detail = '') {
  results.push({ name, ok: !!cond, detail });
  console.log(`[${cond ? 'PASS' : 'FAIL'}] ${name}${detail ? ' —— ' + detail : ''}`);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(fn, timeout = 15000, label = 'condition') {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    try { const v = fn(); if (v) return v; } catch (_) {}
    await sleep(60);
  }
  throw new Error(`等待超时: ${label}`);
}

const pluckFreqs = [];

class AudioParamMock {
  constructor() { this.value = 0; }
  setValueAtTime(v) { this.value = v; return this; }
  exponentialRampToValueAtTime(v) { this.value = v; return this; }
  linearRampToValueAtTime() { return this; }
  cancelScheduledValues() { return this; }
  setTargetAtTime() { return this; }
}
class AudioNodeMock {
  constructor(kind) {
    this.kind = kind;
    this.connect = () => {};
    this.start = (when) => { if (kind === 'osc') pluckFreqs.push(this.frequency.value); };
    this.stop = () => {};
    this.frequency = new AudioParamMock();
    this.detune = new AudioParamMock();
    this.gain = new AudioParamMock();
    this.Q = new AudioParamMock();
    this.type = '';
    this.onended = null;
  }
}
class AudioContextMock {
  constructor() { this.currentTime = 0; this.state = 'running'; this.destination = {}; }
  createGain() { return new AudioNodeMock('gain'); }
  createBiquadFilter() { return new AudioNodeMock('filter'); }
  createOscillator() { return new AudioNodeMock('osc'); }
  resume() { return Promise.resolve(); }
}

const dom = await JSDOM.fromURL(BASE + '/', {
  runScripts: 'dangerously',
  resources: 'usable',
  pretendToBeVisual: true,
  beforeParse(window) {
    window.AudioContext = AudioContextMock;
    window.webkitAudioContext = AudioContextMock;
    window.fetch = (url, opts) => globalThis.fetch(new URL(url, BASE).href, opts);
    window.Element.prototype.scrollIntoView = () => {};
    window.matchMedia = window.matchMedia || (() => ({ matches: false, addListener() {}, removeListener() {} }));
  },
});
const { window } = dom;
const doc = window.document;

try {
  // 1) 初始载入示例并自动分析
  await waitFor(() => doc.querySelector('#melodyRows tr[data-id="M1"]'), 15000, '示例旋律行');
  check('录入表预载示例：旋律 M1 在第5拍', doc.querySelector('#melodyRows tr[data-id="M1"]')?.querySelector('input[data-field="start"]').value === '5');
  check('录入表预载示例：伴奏 A1 8拍', doc.querySelector('#accompRows tr[data-id="A1"]')?.querySelector('input[data-field="duration"]').value === '8');
  await waitFor(() => doc.querySelector('#analysisBody button[data-note-play="A1"]'), 10000, '分析结果行');
  const a1Badge = doc.querySelector('#analysisBody tr[data-note-id="A1"] .badge');
  check('分析表标注 A1 为「被截短」', a1Badge?.textContent.includes('被截短'), a1Badge?.textContent);
  check('汇总 chips 显示被截短 1', doc.querySelector('#analysisSummary').textContent.includes('被截短 1'));
  check('拍格渲染 32 格', doc.querySelectorAll('.beat-cell').length === 32);
  const beat5 = doc.querySelector('.beat-cell[data-beat="5"]');
  check('第5拍格带截断/撞弦警示样式', beat5.classList.contains('has-issue'));

  // 2) 点击撞弦拍第5拍（修前）
  pluckFreqs.length = 0;
  beat5.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await sleep(150);
  const auditionBefore = doc.querySelector('#beatAudition').textContent;
  check('修前点第5拍试听面板出现', auditionBefore.includes('第 5 拍'), auditionBefore.slice(0, 60));
  check('修前第5拍只渲染旋律 M1（F#4 ≈ 369.99Hz）',
    auditionBefore.includes('M1') && auditionBefore.includes('F#4') && !/A1 · 1弦0品 E4/.test(auditionBefore),
    auditionBefore.replace(/\s+/g, ' ').slice(0, 200));
  check('修前试听触发了合成器（M1 midi66 ≈ 369.99Hz）',
    pluckFreqs.some((f) => Math.abs(f - 369.99) < 0.1), `freqs=${[...new Set(pluckFreqs.map((f) => f.toFixed(1)))]}`);

  // 3) 规则 B（默认选中 beats）修谱
  doc.querySelector('#solveBtn').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await waitFor(() => doc.querySelector('#repairResult .cost-tile'), 15000, '修谱结果');
  await sleep(200);
  const statusOk = doc.querySelector('#solveStatus').textContent;
  check('修谱成功状态提示', doc.querySelector('#solveStatus').classList.contains('alert-ok') && statusOk.includes('已按所选规则'), statusOk.slice(0, 80));
  const tiles = [...doc.querySelectorAll('.cost-tile .cost-value')].map((e) => e.textContent.replace(/\s+/g, ''));
  check('规则B两项代价：改弦 1 个、少响 0 拍', tiles[0]?.startsWith('1') && tiles[1]?.startsWith('0'), JSON.stringify(tiles));
  const repairText = doc.querySelector('#repairResult').textContent;
  check('新谱表显示 M1 改到 2弦7品（保 F#4 音高）', repairText.includes('2弦') && repairText.includes('7品') && repairText.includes('1弦2品 → 2弦7品'));
  check('结果注明所选规则名称', repairText.includes('伴奏比原谱少响总拍数最少'));
  check('结果列出对照规则A代价（0 改弦 / 4 拍）', repairText.includes('改弦音符最少') && repairText.includes('0') && repairText.includes('4'));
  check('修后自动切换到「新谱」作用域', doc.querySelector('.scope-btn[data-scope="new"]').classList.contains('active') &&
    !doc.querySelector('.scope-btn[data-scope="new"]').disabled);
  const newAnalysisA1 = doc.querySelector('#analysisBody tr[data-note-id="A1"] .badge');
  check('新谱分析表 A1 恢复「正常响满」', newAnalysisA1?.textContent.includes('正常响满'), newAnalysisA1?.textContent);

  // 4) 新谱同一拍号第5拍再听（solve 成功时已自动播放一次；再手动点一次）
  pluckFreqs.length = 0;
  doc.querySelector('.beat-cell[data-beat="5"]').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await sleep(150);
  const auditionAfter = doc.querySelector('#beatAudition').textContent;
  check('修后第5拍试听同时含 M1(F#4) 与 A1(E4)',
    auditionAfter.includes('M1') && auditionAfter.includes('A1') && auditionAfter.includes('F#4') && auditionAfter.includes('E4'),
    auditionAfter.replace(/\s+/g, ' ').slice(0, 220));
  check('修后第5拍合成同时触发 E4(329.63) 与 F#4(369.99)',
    pluckFreqs.some((f) => Math.abs(f - 329.63) < 0.1) && pluckFreqs.some((f) => Math.abs(f - 369.99) < 0.1),
    `freqs=${[...new Set(pluckFreqs.map((f) => f.toFixed(1)))]}`);

  // 5) 切回原谱作用域，第5拍仍是修前状态
  doc.querySelector('.scope-btn[data-scope="original"]').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await sleep(100);
  doc.querySelector('.beat-cell[data-beat="5"]').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await sleep(100);
  const auditionOrigAgain = doc.querySelector('#beatAudition').textContent;
  check('切回原谱后第5拍仍只有 M1（原谱试听照用）',
    auditionOrigAgain.includes('M1') && !/A1 · 1弦0品 E4/.test(auditionOrigAgain));

  // 6) 规则 A 修谱：0 改弦 / 少响 4 拍
  const radioA = doc.querySelector('input[name="repairRule"][value="strings"]');
  radioA.checked = true;
  radioA.dispatchEvent(new window.Event('change', { bubbles: true }));
  doc.querySelector('#solveBtn').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await waitFor(() => {
    const t = [...doc.querySelectorAll('.cost-tile .cost-value')].map((e) => e.textContent.replace(/\s+/g, ''));
    return t[0]?.startsWith('0') && t[1]?.startsWith('4');
  }, 15000, '规则A代价 0/4');
  const repairA = doc.querySelector('#repairResult').textContent;
  check('规则A结果：改弦 0、伴奏少响 4 拍（A1 时值 8→4）',
    repairA.includes('A1') && repairA.includes('8拍 → 4拍'));

  // 7) 无解示例
  doc.querySelector('#loadUnsatBtn').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await waitFor(() => doc.querySelector('#analysisBody tr[data-note-id="A1"] .badge')?.textContent.includes('未响'), 15000, '无解示例分析');
  doc.querySelector('#solveBtn').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await waitFor(() => doc.querySelector('#solveStatus').textContent.includes('无解'), 15000, '无解提示');
  const unsatStatus = doc.querySelector('#solveStatus').textContent;
  check('无解时状态区给出无解原因', unsatStatus.includes('无解') && unsatStatus.includes('6弦0品'), unsatStatus.replace(/\n/g, ' ').slice(0, 160));
  check('无解时不生成新谱结果', doc.querySelector('#repairResult').innerHTML.trim() === '');
  check('无解后作用域仍在原谱、新谱按钮禁用',
    doc.querySelector('.scope-btn[data-scope="original"]').classList.contains('active') &&
    doc.querySelector('.scope-btn[data-scope="new"]').disabled);
  pluckFreqs.length = 0;
  doc.querySelector('.beat-cell[data-beat="1"]').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await sleep(150);
  const unsatBeat1 = doc.querySelector('#beatAudition').textContent;
  check('无解原谱第1拍试听只有旋律 M1 且提示 A1 未响',
    unsatBeat1.includes('M1') && unsatBeat1.includes('撞弦未响') && unsatBeat1.includes('A1'),
    unsatBeat1.replace(/\s+/g, ' ').slice(0, 220));

  // 8) 录入校验：把品改成 99 后分析，应出现中文错误且不崩溃
  const fretInput = doc.querySelector('#melodyRows tr[data-id="M1"] input[data-field="fret"]');
  fretInput.value = '99';
  fretInput.dispatchEvent(new window.Event('input', { bubbles: true }));
  doc.querySelector('#analyzeBtn').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await waitFor(() => !doc.querySelector('#formError').hidden && doc.querySelector('#formError').textContent.includes('品'), 10000, '校验错误');
  check('非法品数在页面显示中文错误', doc.querySelector('#formError').textContent.includes('≤ 12'));

} catch (err) {
  check('冒烟测试脚本无异常', false, err.stack || String(err));
} finally {
  const failed = results.filter((r) => !r.ok);
  console.log(`\n== jsdom 冒烟：${results.length - failed.length}/${results.length} 通过 ==`);
  window.close();
  process.exit(failed.length ? 1 : 0);
}
