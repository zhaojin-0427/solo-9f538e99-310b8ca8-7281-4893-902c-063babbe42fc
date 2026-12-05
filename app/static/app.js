/* 六线谱截音诊断与修谱 —— 前端逻辑（原生 JS，无构建） */
'use strict';

/* ============================ 常量与示例谱 ============================ */

const STRING_META = {
  1: { openMidi: 64, openName: 'E4', label: '1 弦 · 高音 E（空弦 E4）' },
  2: { openMidi: 59, openName: 'B3', label: '2 弦 · B（空弦 B3）' },
  3: { openMidi: 55, openName: 'G3', label: '3 弦 · G（空弦 G3）' },
  4: { openMidi: 50, openName: 'D3', label: '4 弦 · D（空弦 D3）' },
  5: { openMidi: 45, openName: 'A2', label: '5 弦 · A（空弦 A2）' },
  6: { openMidi: 40, openName: 'E2', label: '6 弦 · 低音 E（空弦 E2）' },
};
const NOTE_NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'];
const MAX_BEATS = 32;

function midiOf(string, fret) { return STRING_META[string].openMidi + Number(fret); }
function midiName(midi) { return NOTE_NAMES[midi % 12] + (Math.floor(midi / 12) - 1); }
function midiFreq(midi) { return 440 * Math.pow(2, (midi - 69) / 12); }
function pitchText(row) {
  const m = midiOf(row.string, row.fret);
  return `${midiName(m)} · ${midiFreq(m).toFixed(2)}Hz`;
}

/* 主测试场景：伴奏 A1 是 1 弦空弦 E4 长音（第1拍起 8 拍），
   旋律 M1 第 5 拍在同一根 1 弦拨 F#4（2 品），截断 A1。撞弦拍 = 第 5 拍。 */
const DEMO_TRUNCATE = {
  bpm: 100,
  notes: [
    { id: 'M1', voice: 'melody', string: 1, fret: 2, start: 5, duration: 2 },
    { id: 'A1', voice: 'accomp', string: 1, fret: 0, start: 1, duration: 8 },
  ],
};

/* 无解示例：旋律与伴奏同在第 1 拍、同为 6 弦 0 品低音 E；
   该音高在品 0–12 内只有 6 弦一个位置，缩短伴奏（最短 1 拍）也改不了同拍撞弦。 */
const DEMO_UNSAT = {
  bpm: 100,
  notes: [
    { id: 'M1', voice: 'melody', string: 6, fret: 0, start: 1, duration: 2 },
    { id: 'A1', voice: 'accomp', string: 6, fret: 0, start: 1, duration: 1 },
  ],
};

/* 长谱回归场景：旋律、伴奏各填满 32 拍，每拍一个 1 弦 0 品 E4、时值 1 拍。
   修前每拍 M_i/A_i 同弦同拍撞弦（伴奏全部未响）；修谱须在服务时限内对
   两条规则各自给出精确最优解（各对至少改 1 个音 -> 改弦 32、少响 0 拍，
   同价按原音位顺序把 32 个旋律音移到 2 弦 5 品）。 */
function buildLongCollisionScore(lastBeatLowE = false) {
  const notes = [];
  for (let i = 1; i <= 32; i += 1) {
    const lowE = lastBeatLowE && i === 32;
    const string = lowE ? 6 : 1;
    const fret = 0;
    notes.push({ id: `M${i}`, voice: 'melody', string, fret, start: i, duration: 1 });
    notes.push({ id: `A${i}`, voice: 'accomp', string, fret, start: i, duration: 1 });
  }
  return { bpm: 100, notes };
}
const LONG_COLLISION_SCORE = buildLongCollisionScore(false);
const LONG_LAST_UNSAT_SCORE = buildLongCollisionScore(true);

/* ============================ 全局状态 ============================ */

const editor = { melody: [], accomp: [] };
let rowSeq = 0;
let originalView = null;   // { score, analysis }
let newView = null;        // { score, analysis }
let scope = 'original';    // 'original' | 'new'
let selectedBeat = null;   // 1-based
let busy = false;

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/* ============================ Web Audio 合成 ============================ */

const AudioEngine = {
  ctx: null,
  master: null,
  voices: new Set(),

  ensure() {
    if (!this.ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) throw new Error('当前浏览器不支持 Web Audio');
      this.ctx = new AC();
      this.master = this.ctx.createGain();
      this.master.gain.value = 0.85;
      this.master.connect(this.ctx.destination);
    }
    if (this.ctx.state === 'suspended') this.ctx.resume();
    return this.ctx;
  },

  stopAll() {
    if (!this.ctx) return;
    const t = this.ctx.currentTime;
    for (const v of this.voices) {
      try {
        v.gain.gain.cancelScheduledValues(t);
        v.gain.gain.setTargetAtTime(0.0001, t, 0.015);
        v.oscs.forEach((o) => { try { o.stop(t + 0.08); } catch (_) { /* 已停止 */ } });
      } catch (_) { /* ignore */ }
    }
    this.voices.clear();
  },

  /** 拨弦音色：三角波基音 + 锯齿泛音，低通随时间收窄，带拨弦包络。 */
  pluck(midi, when, durSec, velocity = 0.9) {
    const ctx = this.ensure();
    const freq = midiFreq(midi);
    const peak = 0.32 * velocity;

    const gain = ctx.createGain();
    gain.connect(this.master);
    const filter = ctx.createBiquadFilter();
    filter.type = 'lowpass';
    filter.Q.value = 0.9;
    const cut0 = Math.min(6500, freq * 9 + 700);
    filter.frequency.setValueAtTime(cut0, when);
    filter.frequency.exponentialRampToValueAtTime(Math.max(240, freq * 1.6), when + Math.max(0.12, durSec));
    filter.connect(gain);

    const osc1 = ctx.createOscillator();
    osc1.type = 'triangle';
    osc1.frequency.value = freq;
    const osc2 = ctx.createOscillator();
    osc2.type = 'sawtooth';
    osc2.frequency.value = freq;
    osc2.detune.value = 5;
    const g2 = ctx.createGain();
    g2.gain.value = 0.22;
    osc1.connect(filter);
    osc2.connect(g2);
    g2.connect(filter);

    const d = Math.max(0.12, durSec);
    gain.gain.setValueAtTime(0.0001, when);
    gain.gain.exponentialRampToValueAtTime(peak, when + 0.008);
    gain.gain.exponentialRampToValueAtTime(peak * 0.42, when + Math.min(0.18, d * 0.35));
    gain.gain.setValueAtTime(peak * 0.38, when + Math.max(0.02, d - 0.09));
    gain.gain.exponentialRampToValueAtTime(0.0001, when + d + 0.06);

    const handle = { gain, oscs: [osc1, osc2] };
    this.voices.add(handle);
    osc1.onended = () => this.voices.delete(handle);
    osc1.start(when); osc2.start(when);
    osc1.stop(when + d + 0.12); osc2.stop(when + d + 0.12);
    return handle;
  },

  /** 点击某拍：播放该拍实际在响的音（长度取该拍之后的实际剩余响时）。 */
  playBeat(beatInfo, analysis, bpm) {
    this.stopAll();
    const ctx = this.ensure();
    const beatSec = 60 / bpm;
    const b = beatInfo.coordinate;
    const now = ctx.currentTime + 0.02;
    if (!beatInfo.active.length) return;
    for (const n of beatInfo.active) {
      const ra = analysis.note_analysis[n.id];
      const effEnd = ra ? ra.effective_end : n.start - 1 + n.duration;
      const remainBeats = Math.max(0.25, effEnd - b);
      const dur = Math.min(3.2, remainBeats * beatSec);
      this.pluck(n.midi, now, dur, n.voice === 'melody' ? 1 : 0.8);
    }
  },

  /** 播放当前谱的“实际音响”：按有效区间安排每个音（截断会在切点硬收）。 */
  playScore(analysis, bpm) {
    this.stopAll();
    const ctx = this.ensure();
    const beatSec = 60 / bpm;
    const t0 = ctx.currentTime + 0.12;
    let scheduled = 0;
    for (const n of analysis.notes) {
      const ra = analysis.note_analysis[n.id];
      if (!ra || ra.status === 'silenced' || ra.effective_duration <= 0) continue;
      const startCoord = n.start - 1;
      const when = t0 + startCoord * beatSec;
      const dur = Math.min(6, ra.effective_duration * beatSec + 0.05);
      this.pluck(n.midi, when, dur, n.voice === 'melody' ? 1 : 0.8);
      scheduled += 1;
    }
    return scheduled;
  },

  playNote(note, analysis, bpm) {
    this.stopAll();
    const ctx = this.ensure();
    const beatSec = 60 / bpm;
    const ra = analysis.note_analysis[note.id];
    const dur = Math.min(4, Math.max(0.3, (ra ? ra.effective_duration : note.duration) * beatSec));
    this.pluck(note.midi, ctx.currentTime + 0.02, dur, note.voice === 'melody' ? 1 : 0.85);
  },
};

/* ============================ 录入表格 ============================ */

function makeRow(voice, data) {
  rowSeq += 1;
  return {
    id: data?.id || `${voice === 'melody' ? 'M' : 'A'}${rowSeq}`,
    voice,
    string: Number(data?.string ?? (voice === 'melody' ? 1 : 2)),
    fret: Number(data?.fret ?? 0),
    start: Number(data?.start ?? 1),
    duration: Number(data?.duration ?? (voice === 'melody' ? 2 : 4)),
  };
}

function stringOptions(selected) {
  return Object.entries(STRING_META)
    .map(([s, meta]) => `<option value="${s}"${Number(s) === Number(selected) ? ' selected' : ''}>${meta.label}</option>`)
    .join('');
}

function renderEntryTables() {
  renderVoiceRows('melodyRows', editor.melody);
  renderVoiceRows('accompRows', editor.accomp);
}

function renderVoiceRows(tbodyId, rows) {
  const tbody = document.getElementById(tbodyId);
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="placeholder-row" style="text-align:center;color:var(--ink-soft)">
      暂无音符，点击右上角「＋ 添加」录入。</td></tr>`;
    return;
  }
  tbody.innerHTML = rows.map((r, i) => `
    <tr data-id="${r.id}">
      <td class="row-index">${i + 1}</td>
      <td><select class="cell-input" data-field="string" aria-label="弦">${stringOptions(r.string)}</select></td>
      <td><input class="cell-input" type="number" min="0" max="12" step="1" data-field="fret" value="${r.fret}" aria-label="品" /></td>
      <td><input class="cell-input" type="number" min="1" max="32" step="1" data-field="start" value="${r.start}" aria-label="起拍" /></td>
      <td><input class="cell-input" type="number" min="1" max="32" step="1" data-field="duration" value="${r.duration}" aria-label="时值" /></td>
      <td class="pitch-preview ${r.voice}">${pitchText(r)}</td>
      <td>
        <button class="mini-play" type="button" data-action="play-row" title="试听此音（按录入音高）">🔊</button>
        <button class="row-del" type="button" data-action="delete">删除</button>
      </td>
    </tr>`).join('');
}

function loadScoreIntoEditor(score) {
  editor.melody = [];
  editor.accomp = [];
  for (const n of score.notes) {
    const row = makeRow(n.voice, n);
    if (n.voice === 'melody') editor.melody.push(row);
    else editor.accomp.push(row);
  }
  $('#bpmInput').value = score.bpm || 100;
  renderEntryTables();
}

function collectPayload() {
  const bpm = Number($('#bpmInput').value) || 100;
  const notes = [...editor.melody, ...editor.accomp].map((r) => ({
    id: r.id, voice: r.voice,
    string: Number(r.string), fret: Number(r.fret),
    start: Number(r.start), duration: Number(r.duration),
  }));
  return { bpm, notes };
}

function showFormError(msg) {
  const el = $('#formError');
  if (!msg) { el.hidden = true; el.textContent = ''; return; }
  el.textContent = msg;
  el.hidden = false;
}

/* 事件委托：录入表编辑/删除/试听 */
function bindEntryEvents() {
  for (const [tbodyId, listKey] of [['melodyRows', 'melody'], ['accompRows', 'accomp']]) {
    const tbody = document.getElementById(tbodyId);
    tbody.addEventListener('input', (ev) => {
      const field = ev.target.dataset?.field;
      if (!field) return;
      const tr = ev.target.closest('tr[data-id]');
      const row = editor[listKey].find((r) => r.id === tr.dataset.id);
      if (!row) return;
      row[field] = ev.target.tagName === 'SELECT' ? Number(ev.target.value) : ev.target.value;
      const pitchCell = tr.querySelector('.pitch-preview');
      if (pitchCell && ['string', 'fret'].includes(field)) pitchCell.textContent = pitchText(row);
    });
    tbody.addEventListener('change', (ev) => {
      if (ev.target.dataset?.field === 'string') {
        const tr = ev.target.closest('tr[data-id]');
        const row = editor[listKey].find((r) => r.id === tr.dataset.id);
        if (row) { row.string = Number(ev.target.value); tr.querySelector('.pitch-preview').textContent = pitchText(row); }
      }
    });
    tbody.addEventListener('click', (ev) => {
      const btn = ev.target.closest('button[data-action]');
      if (!btn) return;
      const tr = btn.closest('tr[data-id]');
      const idx = editor[listKey].findIndex((r) => r.id === tr.dataset.id);
      if (btn.dataset.action === 'delete' && idx >= 0) {
        editor[listKey].splice(idx, 1);
        renderEntryTables();
      } else if (btn.dataset.action === 'play-row' && idx >= 0) {
        const r = editor[listKey][idx];
        AudioEngine.ensure();
        AudioEngine.stopAll();
        const midi = midiOf(r.string, r.fret);
        AudioEngine.pluck(midi, AudioEngine.ctx.currentTime + 0.02,
          Math.min(4, Math.max(0.3, r.duration * 60 / (Number($('#bpmInput').value) || 100))), 0.9);
      }
    });
  }
  $$('.btn-add').forEach((btn) => btn.addEventListener('click', () => {
    const voice = btn.dataset.voice;
    editor[voice === 'melody' ? 'melody' : 'accomp'].push(makeRow(voice));
    renderEntryTables();
    const lists = voice === 'melody' ? editor.melody : editor.accomp;
    const last = document.querySelector(`#${voice === 'melody' ? 'melodyRows' : 'accompRows'} tr:last-child input[data-field="start"]`);
    if (last) last.focus();
  }));
}

/* ============================ API ============================ */

async function postJSON(url, body) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  let data = null;
  try { data = await res.json(); } catch (_) { /* 非 JSON */ }
  if (!res.ok || !data || data.ok === false) {
    throw new Error(data?.error || `请求失败（HTTP ${res.status}）`);
  }
  return data;
}

/* ============================ 分析渲染 ============================ */

function currentView() {
  return scope === 'new' && newView ? newView : originalView;
}

function renderSummary(analysis) {
  const s = analysis.summary;
  $('#analysisSummary').innerHTML = `
    <span class="chip ok">正常 ${s.ok}</span>
    <span class="chip truncated">被截短 ${s.truncated}</span>
    <span class="chip silenced">未响 ${s.silenced}</span>`;
}

function statusBadge(status) {
  const map = {
    ok: ['ok', '正常响满'],
    truncated: ['truncated', '被截短'],
    silenced: ['silenced', '未响'],
  };
  const [cls, txt] = map[status] || ['ok', status];
  return `<span class="badge ${cls}">${txt}</span>`;
}

function renderAnalysisTable() {
  const view = currentView();
  const body = $('#analysisBody');
  const errBox = $('#analysisError');
  if (!view) {
    body.innerHTML = `<tr class="placeholder-row"><td colspan="9">录入乐谱后点击「分析截音与撞弦」。</td></tr>`;
    return;
  }
  errBox.hidden = true;
  const a = view.analysis;
  const selectedIds = selectedBeat != null ? new Set(a.beats[selectedBeat - 1].active_ids) : new Set();
  body.innerHTML = a.notes.map((n) => {
    const ra = a.note_analysis[n.id];
    const voiceCls = n.voice === 'melody' ? 'melody' : 'accomp';
    const hl = selectedIds.has(n.id) ? 'row-highlight' : '';
    return `<tr class="${hl}" data-note-id="${esc(n.id)}">
      <td><span class="voice-pill ${voiceCls}">${n.voice_cn}</span></td>
      <td>${n.string}弦 ${n.fret}品</td>
      <td><b>${esc(n.pitch)}</b> <span class="muted">${n.freq}Hz</span></td>
      <td>第 ${n.start} 拍</td>
      <td>${n.duration} 拍</td>
      <td><b>${ra.effective_duration}</b> 拍${ra.status !== 'ok' ? ` <span class="muted">(结束于第${ra.effective_end + 1}拍界)</span>` : ''}</td>
      <td>${statusBadge(ra.status)}</td>
      <td class="reason-cell">${esc(ra.reason)}</td>
      <td><button class="mini-play" type="button" data-note-play="${esc(n.id)}" title="试听该音实际音响">🔊</button></td>
    </tr>`;
  }).join('');
}

function renderBeatGrid() {
  const grid = $('#beatGrid');
  const view = currentView();
  if (!view) { grid.innerHTML = ''; return; }
  const a = view.analysis;
  grid.innerHTML = a.beats.map((b) => {
    const dots = b.active.map((n) =>
      `<span class="beat-dot ${n.voice === 'melody' ? 'melody' : 'accomp'}" title="${esc(`${n.voice_cn} ${n.id} ${n.pitch}`)}"></span>`).join('');
    const issue = b.truncation_at_beat.length > 0 || b.collision_at_beat.length > 0;
    const sel = selectedBeat === b.beat ? ' selected' : '';
    const issueFlag = issue ? `<span class="issue-flag" title="该拍发生截断/撞弦"></span>` : '';
    const title = `第${b.beat}拍：${b.active.length ? b.active.map((n) => `${n.voice_cn} ${n.id} ${n.pitch}`).join('、') : '无在响音'}${issue ? '；有截断/撞弦事件' : ''}`;
    return `<button class="beat-cell${issue ? ' has-issue' : ''}${sel}" type="button" data-beat="${b.beat}" title="${esc(title)}" aria-label="${esc(title)}">
      ${issueFlag}
      <span class="beat-num">${b.beat}</span>
      <span class="beat-dots">${dots || '<span style="width:7px;height:7px"></span>'}</span>
    </button>`;
  }).join('');
}

function renderBeatAudition() {
  const box = $('#beatAudition');
  const view = currentView();
  if (selectedBeat == null || !view) {
    box.innerHTML = `<div class="beat-audition-empty">尚未选择拍：点击上方拍格试听。</div>`;
    return;
  }
  const b = view.analysis.beats[selectedBeat - 1];
  const chips = b.active.map((n) => {
    const ra = view.analysis.note_analysis[n.id];
    const mini = ra.status !== 'ok'
      ? `<span class="mini-status">实际${ra.effective_duration}拍</span>` : '';
    return `<span class="sound-chip ${n.voice === 'melody' ? 'melody' : 'accomp'}">
      ${esc(n.voice_cn)} ${esc(n.id)} · ${n.string}弦${n.fret}品 ${esc(n.pitch)}
      <span class="freq">${n.freq}Hz</span>${mini}</span>`;
  }).join('');
  const silent = b.collision_at_beat.map((c) => {
    const loser = view.analysis.notes.find((n) => n.id === c.note_id);
    return `<div class="silent-note">⚠ 撞弦未响：${loser ? `${esc(loser.voice_cn)} ${esc(c.note_id)}（${loser.string}弦${loser.fret}品 ${esc(loser.pitch)}）` : esc(c.note_id)} 被旋律 ${esc(c.with)} 抑制。</div>`;
  }).join('');
  const trunc = b.truncation_at_beat.map((t) => {
    const note = view.analysis.notes.find((n) => n.id === t.note_id);
    return `<div class="silent-note" style="color:var(--warn)">✂ 截断事件：${note ? `${esc(note.voice_cn)} ${esc(t.note_id)}` : esc(t.note_id)} 在此拍被 ${esc(t.by)} 同弦后拨截断。</div>`;
  }).join('');
  box.innerHTML = `
    <div class="audition-head"><span class="beat-big">第 ${b.beat} 拍</span>
      <span>${b.active.length ? `实际在响 ${b.active.length} 个音（合成试听已播放）` : '这一拍没有实际在响的音'}</span>
    </div>
    <div class="sounding-chips">${chips || '<span class="action-note">（该拍所有音均已结束或被抑制）</span>'}</div>
    ${trunc}${silent}`;
}

function renderAllViews() {
  const view = currentView();
  if (view) renderSummary(view.analysis);
  renderBeatGrid();
  renderAnalysisTable();
  renderBeatAudition();
  const newBtn = $('.scope-btn[data-scope="new"]');
  newBtn.disabled = !newView;
}

/* ============================ 分析动作 ============================ */

async function runAnalyze(opts = {}) {
  if (busy) return;
  showFormError('');
  const payload = collectPayload();
  try {
    busy = true;
    $('#analyzeBtn').disabled = true;
    const data = await postJSON('/api/analyze', payload);
    originalView = { score: data.score, analysis: data.analysis };
    scope = 'original';
    selectedBeat = null;
    $$('.scope-btn').forEach((b) => b.classList.toggle('active', b.dataset.scope === 'original'));
    renderAllViews();
    if (!opts.silent) {
      document.getElementById('beatTitle').scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  } catch (err) {
    showFormError(err.message);
  } finally {
    busy = false;
    $('#analyzeBtn').disabled = false;
  }
}

/* ============================ 修谱结果渲染 ============================ */

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function renderRepairResponse(data) {
  const sel = data.selected;
  const statusEl = $('#solveStatus');
  const box = $('#repairResult');

  if (!sel.feasible) {
    statusEl.className = 'alert alert-error';
    statusEl.hidden = false;
    statusEl.textContent = `⛔ 无解（规则：${sel.rule_cn}）\n${sel.reason}`;
    box.innerHTML = '';
    return;
  }

  // 硬性门槛：必须经同一分析引擎复核，确认每个音都响满修后时值，
  // 才展示新谱与两条规则的代价；否则只报错误并保留原谱视图。
  if (sel.verified_clean !== true) {
    statusEl.className = 'alert alert-error';
    statusEl.hidden = false;
    statusEl.textContent = '⚠️ 修谱结果未通过引擎逐音复核（仍有音被截短或撞弦未响），'
      + '本次不展示新谱；原谱分析与试听不受影响，请重试或调整录入。';
    box.innerHTML = '';
    return;
  }

  const c = sel.costs;
  statusEl.className = 'alert alert-ok';
  statusEl.hidden = false;
  statusEl.textContent =
    `✅ 已按所选规则「${sel.rule_cn}」求得可行新谱；引擎复核：修后全部 ${sel.notes.length} 个音均响满新时值` +
    `（verified_clean=${sel.verified_clean ? 'true' : 'false'}）。已停止旧声并切换到新谱，点击相同拍号即可再听。`;

  const cmpRows = Object.entries(data.comparison).map(([rule, r]) => {
    const isSel = rule === data.rule;
    if (!r.feasible) {
      return `<p class="compare-line">${isSel ? '▶ 所选' : '对照'}规则「${r.rule_cn}」：<b>无解</b></p>`;
    }
    const cc = r.costs;
    return `<p class="compare-line">${isSel ? '▶ <b>本次所选规则</b>' : '对照规则'}「${esc(r.rule_cn)}」：` +
      `改弦音符 <b>${cc.changed_strings}</b> 个；伴奏少响 <b>${cc.lost_beats}</b> 拍。</p>`;
  }).join('');

  const rows = sel.notes.map((n) => {
    let change = '<span class="change-flag none">与原谱相同</span>';
    const flags = [];
    if (n.changed_string) {
      flags.push(`<span class="change-flag string">改弦保音高：${n.original_string}弦${n.original_fret}品 → ${n.string}弦${n.fret}品</span>`);
    }
    if (n.shortened_beats > 0) {
      flags.push(`<span class="change-flag dur">伴奏缩短：${n.original_duration}拍 → ${n.duration}拍（−${n.shortened_beats}）</span>`);
    }
    if (flags.length) change = flags.join(' ');
    const voiceCls = n.voice === 'melody' ? 'melody' : 'accomp';
    return `<tr>
      <td><span class="voice-pill ${voiceCls}">${n.voice_cn}</span> <span class="muted">${esc(n.id)}</span></td>
      <td><b>${n.string}</b> 弦</td>
      <td><b>${n.fret}</b> 品</td>
      <td>第 ${n.start} 拍</td>
      <td><b>${n.duration}</b> 拍${n.shortened_beats ? ` <span class="muted">(原${n.original_duration})</span>` : ''}</td>
      <td><b>${n.pitch}</b> <span class="muted">${n.freq}Hz</span></td>
      <td class="reason-cell">${change}</td>
    </tr>`;
  }).join('');

  box.innerHTML = `
    <div class="rule-note">📌 本次注明所选规则：<b>${esc(sel.rule_cn)}</b>。
      两项代价分别为：<b>改弦音符数 = ${c.changed_strings}</b>（每个改弦音都按原音高重算品，0–12 内）、
      <b>伴奏比原谱少响总拍数 = ${c.lost_beats}</b>。</div>
    <div class="cost-grid">
      <div class="cost-tile c1">
        <div class="cost-label">代价一 · 改弦音符数</div>
        <div class="cost-value">${c.changed_strings}<span class="cost-unit">个音</span></div>
      </div>
      <div class="cost-tile c2">
        <div class="cost-label">代价二 · 伴奏少响总拍数</div>
        <div class="cost-value">${c.lost_beats}<span class="cost-unit">拍</span></div>
      </div>
    </div>
    ${cmpRows}
    <div class="new-score-title">🎼 修成后的新谱（弦 / 品 / 时值；起拍与音高不变）</div>
    <div class="table-scroll repair-table-wrap">
      <table class="result-table">
        <thead><tr><th>声部 / 音 id</th><th>弦</th><th>品</th><th>起拍</th><th>新时值</th><th>音高（不变）</th><th>变动</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>`;
}

async function runSolve() {
  if (busy) return;
  const rule = document.querySelector('input[name="repairRule"]:checked')?.value || 'beats';
  const payload = { ...collectPayload(), rule };
  const statusEl = $('#solveStatus');
  statusEl.hidden = true;
  try {
    busy = true;
    $('#solveBtn').disabled = true;
    AudioEngine.stopAll();  // 开始修谱先停旧声
    const data = await postJSON('/api/solve', payload);
    renderRepairResponse(data);
    if (data.selected.feasible && data.selected.verified_clean === true) {
      newView = { score: data.selected.notes, analysis: data.selected.analysis };
      scope = 'new';
      $$('.scope-btn').forEach((b) => b.classList.toggle('active', b.dataset.scope === 'new'));
      renderAllViews();
      AudioEngine.stopAll();  // 切换到新谱后确保旧声已停
      // 若此前正在听某个撞弦拍，自动在新谱同一拍号再听一次
      if (selectedBeat != null && newView) {
        const b = newView.analysis.beats[selectedBeat - 1];
        renderBeatAudition();
        AudioEngine.playBeat(b, newView.analysis, Number($('#bpmInput').value) || 100);
      }
      document.getElementById('repairTitle').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } else {
      // 无解：原谱与试听保持可用
      scope = 'original';
      $$('.scope-btn').forEach((b) => b.classList.toggle('active', b.dataset.scope === 'original'));
      renderAllViews();
    }
  } catch (err) {
    statusEl.className = 'alert alert-error';
    statusEl.hidden = false;
    statusEl.textContent = `修谱请求失败：${err.message}`;
  } finally {
    busy = false;
    $('#solveBtn').disabled = false;
  }
}

/* ============================ 事件绑定与初始化 ============================ */

function bindUI() {
  bindEntryEvents();

  $('#analyzeBtn').addEventListener('click', () => runAnalyze());
  $('#solveBtn').addEventListener('click', runSolve);
  $('#stopSoundBtn').addEventListener('click', () => AudioEngine.stopAll());

  $('#loadDemoBtn').addEventListener('click', async () => {
    loadScoreIntoEditor(DEMO_TRUNCATE);
    newView = null;
    $('#repairResult').innerHTML = '';
    $('#solveStatus').hidden = true;
    await runAnalyze({ silent: true });
  });
  $('#loadUnsatBtn').addEventListener('click', async () => {
    loadScoreIntoEditor(DEMO_UNSAT);
    newView = null;
    $('#repairResult').innerHTML = '';
    $('#solveStatus').hidden = true;
    await runAnalyze({ silent: true });
  });
  const loadPresetScore = async (score) => {
    loadScoreIntoEditor(score);
    newView = null;
    $('#repairResult').innerHTML = '';
    $('#solveStatus').hidden = true;
    await runAnalyze({ silent: true });
  };
  $('#loadLongBtn').addEventListener('click', () => loadPresetScore(LONG_COLLISION_SCORE));
  $('#loadLongUnsatBtn').addEventListener('click', () => loadPresetScore(LONG_LAST_UNSAT_SCORE));
  $('#clearBtn').addEventListener('click', () => {
    editor.melody = []; editor.accomp = [];
    renderEntryTables();
    showFormError('');
    originalView = null; newView = null; scope = 'original'; selectedBeat = null;
    $('#repairResult').innerHTML = '';
    $('#solveStatus').hidden = true;
    $$('.scope-btn').forEach((b) => b.classList.toggle('active', b.dataset.scope === 'original'));
    renderAllViews();
  });

  $('#beatGrid').addEventListener('click', (ev) => {
    const cell = ev.target.closest('.beat-cell');
    if (!cell || !currentView()) return;
    selectedBeat = Number(cell.dataset.beat);
    renderBeatGrid();
    renderAnalysisTable();
    const view = currentView();
    const b = view.analysis.beats[selectedBeat - 1];
    renderBeatAudition();
    try {
      AudioEngine.playBeat(b, view.analysis, Number($('#bpmInput').value) || 100);
    } catch (err) {
      $('#beatAudition').insertAdjacentHTML('beforeend',
        `<div class="silent-note">音频合成不可用：${esc(err.message)}</div>`);
    }
  });

  $('#analysisBody').addEventListener('click', (ev) => {
    const btn = ev.target.closest('button[data-note-play]');
    if (!btn) return;
    const view = currentView();
    if (!view) return;
    const note = view.analysis.notes.find((n) => n.id === btn.dataset.notePlay);
    if (note) AudioEngine.playNote(note, view.analysis, Number($('#bpmInput').value) || 100);
  });

  $('#playAllBtn').addEventListener('click', () => {
    const view = currentView();
    if (!view) { runAnalyze(); return; }
    try {
      const n = AudioEngine.playScore(view.analysis, Number($('#bpmInput').value) || 100);
      $('#beatHint').textContent = `正在按实际音响播放当前谱（${n} 个可闻音）；点「停止声音」可中止。`;
    } catch (err) {
      alert('音频合成不可用：' + err.message);
    }
  });

  $$('.scope-btn').forEach((btn) => btn.addEventListener('click', () => {
    const target = btn.dataset.scope;
    if (target === 'new' && !newView) return;
    scope = target;
    $$('.scope-btn').forEach((b) => b.classList.toggle('active', b === btn));
    AudioEngine.stopAll();
    renderBeatGrid();
    renderAnalysisTable();
    renderBeatAudition();
  }));

  // 浏览器要求用户手势后才能启动 AudioContext；首次任意点击时预热
  document.addEventListener('pointerdown', () => { try { AudioEngine.ensure(); } catch (_) { /* ignore */ } }, { once: true });
}

document.addEventListener('DOMContentLoaded', () => {
  bindUI();
  loadScoreIntoEditor(DEMO_TRUNCATE);
  renderAllViews();
  runAnalyze({ silent: true });
});
