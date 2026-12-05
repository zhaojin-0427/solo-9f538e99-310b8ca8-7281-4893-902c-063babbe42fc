// 长谱网页流程 jsdom 冒烟：新按钮载入 32 拍重复撞弦长谱 -> 修谱（两规则）
// -> 代价/新谱展示 -> 逐拍试听频率 -> 末拍无解 -> 原谱第32拍试听。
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
async function waitFor(fn, timeout = 20000, label = 'condition') {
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
    this.kind = kind; this.connect = () => {};
    this.start = (when) => { if (kind === 'osc') pluckFreqs.push(this.frequency.value); };
    this.stop = () => {};
    this.frequency = new AudioParamMock();
    this.detune = new AudioParamMock();
    this.gain = new AudioParamMock();
    this.Q = new AudioParamMock();
    this.type = ''; this.onended = null;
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
  runScripts: 'dangerously', resources: 'usable', pretendToBeVisual: true,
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
  await waitFor(() => doc.querySelector('#melodyRows tr[data-id="M1"]'), 15000, '初始示例行');
  await waitFor(() => doc.querySelector('#analysisBody button[data-note-play="A1"]'), 15000, '初始示例分析完成');
  await sleep(200);

  // 1) 一键载入 32 拍重复撞弦长谱并自动分析
  doc.querySelector('#loadLongBtn').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await waitFor(() => doc.querySelector('#melodyRows tr[data-id="M32"]') &&
    doc.querySelector('#accompRows tr[data-id="A32"]'), 10000, '长谱 64 行录入');
  check('长谱按钮载入 32+32 行',
    doc.querySelectorAll('#melodyRows tr[data-id]').length === 32 &&
    doc.querySelectorAll('#accompRows tr[data-id]').length === 32,
    `M=${doc.querySelectorAll('#melodyRows tr[data-id]').length} A=${doc.querySelectorAll('#accompRows tr[data-id]').length}`);
  await waitFor(() => doc.querySelector('#analysisBody tr[data-note-id="A32"] .badge')?.textContent.includes('未响'),
    15000, '长谱分析 A32 未响');
  check('修前长谱分析：A1/A32 均标注未响',
    doc.querySelector('#analysisBody tr[data-note-id="A1"] .badge')?.textContent.includes('未响') &&
    doc.querySelector('#analysisBody tr[data-note-id="A32"] .badge')?.textContent.includes('未响'));
  check('拍格仍为 32 格且每拍带问题标记',
    doc.querySelectorAll('.beat-cell').length === 32 &&
    doc.querySelector('.beat-cell[data-beat="1"]').classList.contains('has-issue'));

  // 2) 默认规则 B（beats）修谱
  pluckFreqs.length = 0;
  doc.querySelector('#solveBtn').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await waitFor(() => doc.querySelector('#repairResult .cost-tile .cost-value'), 20000, '长谱修谱代价卡片');
  await sleep(200);
  const tiles = [...doc.querySelectorAll('.cost-tile .cost-value')].map((e) => e.textContent.replace(/\s+/g, ''));
  check('规则B 长谱代价：改弦 32、少响 0', tiles[0]?.startsWith('32') && tiles[1]?.startsWith('0'), JSON.stringify(tiles));
  const statusOk = doc.querySelector('#solveStatus').textContent;
  check('成功状态提示含 verified_clean=true',
    doc.querySelector('#solveStatus').classList.contains('alert-ok') && statusOk.includes('verified_clean=true'),
    statusOk.replace(/\s+/g, ' ').slice(0, 160));
  const repairText = doc.querySelector('#repairResult').textContent;
  check('新谱表给出同价音位选择：M_i 1弦0品 → 2弦5品',
    repairText.includes('1弦0品 → 2弦5品') && repairText.includes('2弦') && repairText.includes('5品'),
    repairText.replace(/\s+/g, ' ').slice(0, 200));
  const cmpText = doc.querySelector('#repairResult').textContent.replace(/\s+/g, ' ');
  check('对照规则 A 代价同为 32/0',
    cmpText.includes('改弦音符最少') && /改弦音符 32 个；伴奏少响 0 拍/.test(cmpText),
    cmpText.match(/改弦音符[^。]*。/)?.[0] || cmpText.slice(0, 300));
  check('修后自动切到「新谱」作用域且按钮可用',
    doc.querySelector('.scope-btn[data-scope="new"]').classList.contains('active') &&
    !doc.querySelector('.scope-btn[data-scope="new"]').disabled);
  check('新谱分析表 A32 恢复正常响满',
    doc.querySelector('#analysisBody tr[data-note-id="A32"] .badge')?.textContent.includes('正常响满'));

  // 3) 新谱第 1 拍试听：M1/A1 同为 E4 329.63Hz，两个音都在响
  doc.querySelector('.beat-cell[data-beat="1"]').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await sleep(200);
  const aud1 = doc.querySelector('#beatAudition').textContent;
  check('新谱第1拍面板含 M1/A1 与 E4',
    aud1.includes('M1') && aud1.includes('A1') && aud1.includes('E4'),
    aud1.replace(/\s+/g, ' ').slice(0, 200));
  const e4Count = pluckFreqs.filter((f) => Math.abs(f - 329.63) < 0.1).length;
  check('新谱第1拍合成触发两个 E4 音（每个含双振荡器）', e4Count >= 2, `e4 osc count=${e4Count} freqs=${[...new Set(pluckFreqs.map((f) => f.toFixed(1)))]}`);

  // 4) 切回原谱第1拍：只有 M1，A1 撞弦未响提示仍在
  doc.querySelector('.scope-btn[data-scope="original"]').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await sleep(100);
  doc.querySelector('.beat-cell[data-beat="1"]').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await sleep(150);
  const audOrig1 = doc.querySelector('#beatAudition').textContent;
  check('切回原谱第1拍：提示 A1 撞弦未响、面板含 M1',
    audOrig1.includes('撞弦未响') && audOrig1.includes('A1') && audOrig1.includes('M1'),
    audOrig1.replace(/\s+/g, ' ').slice(0, 220));

  // 5) 切规则 A 再修：同样 32/0，状态注明规则 A
  const radioA = doc.querySelector('input[name="repairRule"][value="strings"]');
  radioA.checked = true;
  radioA.dispatchEvent(new window.Event('change', { bubbles: true }));
  doc.querySelector('#solveBtn').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await waitFor(() => doc.querySelector('#solveStatus').textContent.includes('改弦音符最少'), 20000, '规则A 结果状态');
  await sleep(150);
  const tilesA = [...doc.querySelectorAll('.cost-tile .cost-value')].map((e) => e.textContent.replace(/\s+/g, ''));
  check('规则A 长谱代价同样 32/0', tilesA[0]?.startsWith('32') && tilesA[1]?.startsWith('0'), JSON.stringify(tilesA));

  // 6) 载入长谱末拍无解场景并修谱
  doc.querySelector('#loadLongUnsatBtn').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await waitFor(() => doc.querySelector('#analysisBody tr[data-note-id="A32"] .badge')?.textContent.includes('未响'),
    15000, '末拍无解长谱分析');
  doc.querySelector('#solveBtn').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await waitFor(() => doc.querySelector('#solveStatus').textContent.includes('无解'), 20000, '长谱末拍无解提示');
  const unsatStatus = doc.querySelector('#solveStatus').textContent;
  check('末拍无解状态含「第32拍」与「6 弦」',
    unsatStatus.includes('无解') && unsatStatus.includes('第32拍') && unsatStatus.includes('6 弦'),
    unsatStatus.replace(/\n/g, ' ').slice(0, 220));
  check('无解时不渲染新谱结果卡片', doc.querySelector('#repairResult').innerHTML.trim() === '');
  check('无解后停在原谱、新谱按钮禁用',
    doc.querySelector('.scope-btn[data-scope="original"]').classList.contains('active') &&
    doc.querySelector('.scope-btn[data-scope="new"]').disabled);

  // 7) 原谱第32拍仍可试听：M32 响、A32 撞弦未响（6弦0品 E2 82.41Hz）
  pluckFreqs.length = 0;
  doc.querySelector('.beat-cell[data-beat="32"]').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await sleep(200);
  const aud32 = doc.querySelector('#beatAudition').textContent;
  check('末拍无解原谱第32拍试听含 M32 与 A32 撞弦提示',
    aud32.includes('M32') && aud32.includes('A32') && aud32.includes('撞弦未响') && aud32.includes('E2'),
    aud32.replace(/\s+/g, ' ').slice(0, 240));
  const e2 = pluckFreqs.some((f) => Math.abs(f - 82.41) < 0.2);
  check('第32拍合成触发低音 E2 82.41Hz（仅 M32 可闻）', e2,
    `freqs=${[...new Set(pluckFreqs.map((f) => f.toFixed(1)))]}`);

} catch (err) {
  check('长谱冒烟脚本无异常', false, err.stack || String(err));
} finally {
  const failed = results.filter((r) => !r.ok);
  console.log(`\n== 长谱 jsdom 冒烟：${results.length - failed.length}/${results.length} 通过 ==`);
  window.close();
  process.exit(failed.length ? 1 : 0);
}
