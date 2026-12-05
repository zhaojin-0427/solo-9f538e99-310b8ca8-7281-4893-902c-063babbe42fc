# 六线谱截音诊断与修谱（Flask 校谱网页）

吉他老师用的校谱工具：录入一段 **≤ 32 拍、标准定弦** 的双声部六线谱（旋律、伴奏各为
单音声部；每个音填 **弦 / 品(0–12) / 起拍(整数) / 时值(整数拍)**），点击任意一拍，
用浏览器 Web Audio 合成试听**这一拍实际在响的音**，并标出被同弦后拨截短、或同拍撞弦
未响的音；随后按所选规则自动修谱，保证每个音响满新时值、**音高与起拍不变**。

## 音响与修谱规则（实现口径）

- 弦号 `1..6`：1 = 高音 E（E4，329.63 Hz），6 = 低音 E（E2，82.41 Hz），标准定弦
  `E4 B3 G3 D3 A2 E2`（空弦 MIDI `64/59/55/50/45/40`）。
- 起拍为 **1-based**（填 `1` = 第 1 拍）；引擎内部区间为 `[start-1, start-1+duration)`，
  全谱满足 `start-1+duration ≤ 32`。
- **同弦后拨截断前音**：前音实际结束于「同弦更晚的可闻拨弦时刻」与名义结束的较小值，
  前音不续响；拨弦事件本身总会发生（即使该音随后也被截断）。
- **同拍同弦撞弦只响旋律**：伴奏撞弦音判为「未响」（实际时值 0），且被抑制的拨弦不参与
  截断其他音。
- 修谱可用手段：
  1. **改弦**：为保持音高，在标准定弦上求等价音位并重算品（必须仍在 0–12）。
     例如 E4 = 1弦0品 / 2弦5品 / 3弦9品；低音 E2 只有 6弦0品。
  2. **缩短伴奏**：新时值为 `1..原时值` 的整数；**旋律时值不变**，起拍不变。
- 两条择优规则（页面可切换，结果同时列出两项代价）：
  - **规则 A `strings`：改弦音符最少**（同代价时伴奏少响拍数更少优先）。
  - **规则 B `beats`：伴奏比原谱少响的总拍数最少**（同代价时改弦音符更少优先）。
- 两项代价：`changed_strings`（改弦音符数，改弦必伴随保音高移品）、
  `lost_beats = Σ(伴奏原时值 − 新时值)`。
- 同一伴奏音有多次同弦后拨时，缩短量只按**最早一次**（即最大
  `kill = 原时值 − 到最早后拨的间隔`）计算，不取各次之和。
- 求解器为**连通分量分解 + 二分图一侧精确分支定界**（纯标准库）：
  把旋律×伴奏的永久/软冲突边拆成独立分量；固定旋律侧弦位后各伴奏音
  可独立择优，旋律侧（≤32 变量、候选音位 ≤3）用带可采纳下界（永久
  图最小点覆盖/最大匹配、软边 max-kill 下界）的分支定界求两条规则各自
  的精确最优代价对，再在分量内按旧口径的候选音位下标字典序做同价
  tie-break。32+32 个「1弦0品 E4、每拍 1 拍」的重复撞弦长谱两规则
  合计约 0.01 s（旧全局回溯会搜索 3^32 前缀而拖垮 30 s gunicorn
  worker）；结果再用同一分析引擎复核 `verified_clean=true`；3026 组
  随机/同构小谱的选中音位与时值与旧求解器逐项一致，120 组随机小谱
  与暴力枚举代价逐项一致，另有 2000 组 64 音级 fuzz 全部快速且复核
  全响满。
- 若约束无解（典型：两个音的音高在 0–12 品内都只能落在同一根弦，且为同拍撞弦或
  旋律更早被伴奏后拨），返回中文无解原因；**原谱分析与试听完全不受影响**。

## 目录

```
app/
  engine.py          # 定弦/音高、校验、实际音响分析、精确修谱求解（纯标准库）
  server.py          # Flask 路由：/、/api/health、/api/tuning、/api/analyze、/api/solve
  templates/index.html
  static/app.js      # 录入表格、32 拍格、分析标注、Web Audio 拨弦合成、修谱交互
  static/style.css
tests/test_engine.py # 28 项 unittest（规则场景 + 120 组随机谱暴力对照 + 长谱回归
                     # （32 拍重复撞弦/末拍 E2 无解/长音多次后拨/同价音位顺序）+ 路由）
scripts/verify_demo.py        # 对运行中服务的 33 项端到端场景核验（题目两次试演）
scripts/verify_long_score.py  # 长谱修复 29 项 HTTP 核验（三场景 + 耗时，对齐 30s 时限）
scripts/browser_smoke.mjs     # jsdom 浏览器全流程冒烟（25 项，需另装 jsdom）
scripts/browser_long_smoke.mjs# jsdom 长谱网页流程冒烟（18 项：新按钮/代价/点拍/无解）
Dockerfile
docker-compose.yml
requirements.txt
```

页面录入区新增两个一键长谱按钮：「载入长谱：32拍重复撞弦」（64 个
1弦0品 E4 一拍音）与「载入长谱末拍无解」（第 32 拍为两个 6弦0品 E2），
便于在浏览器中直接复现本轮问题；修谱结果只有在 `verified_clean=true`
（引擎逐音复核全部响满新时值）时才展示新谱与两条规则代价并切换到新谱
拍格试听。

## 用 Docker Compose 启动（推荐交付方式）

```bash
docker compose up --build
# 打开 http://localhost:8000
```

容器内以 gunicorn 运行 `app.server:app`，并带 `/api/health` 健康检查。
停止：`docker compose down`。

## 本地直接运行（无 Docker 时）

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PYTHONPATH=. .venv/bin/gunicorn --bind 0.0.0.0:8000 app.server:app
# 或开发模式：PYTHONPATH=. .venv/bin/python -m app.server
```

打开 http://localhost:8000 。页面默认已载入「旋律截断伴奏」示例并自动分析；
也可点「载入长谱：32拍重复撞弦」复现本轮长谱送修（或「载入长谱末拍无解」、
「载入无解示例」）。

## HTTP API

- `POST /api/analyze`
  请求：`{"bpm":100,"notes":[{"id":"M1","voice":"melody","string":1,"fret":2,
  "start":5,"duration":2}, ...]}`（`voice` 也接受 `旋律/伴奏`）。
  返回 `analysis.note_analysis`（每音 `ok/truncated/silenced`、实际时值、截断者/撞弦者、
  中文原因）与 `analysis.beats[1..32]`（每拍 `active_ids`/`active` 含频率、截断/撞弦标记）。
  数据非法返回 400 `{"ok":false,"error":"中文原因"}`。
- `POST /api/solve`：在谱面体外加 `"rule":"strings"|"beats"`；
  返回 `selected`（可行性、`costs`、新谱 `notes`、`changes`、修后 `analysis`、`verified_clean`）
  与 `comparison`（两条规则的代价对照）。无解时 HTTP 200 且 `selected.feasible=false` + `reason`。

## 交付前验证记录（本环境实际执行）

1. `python -m unittest tests.test_engine`：**23/23 通过**，含
   - 题目主场景：A1（伴奏 1弦0品 E4，第1拍起 8 拍）被 M1（旋律 1弦2品 F#4，第5拍起 2拍）
     在第 5 拍同弦截断，A1 实际仅响 4 拍；修前第 5 拍在响集合 = `[M1]`。
   - 规则 B：最优解 **改弦 1 个音、少响 0 拍**（确定性 tie-break 把 M1 移到
     2弦7品，F#4 音高不变）；修后第 5 拍在响集合 = `{M1, A1}`，复核全部 `ok`。
   - 规则 A：最优解 **改弦 0 个、少响 4 拍**（A1 时值 8→4，在第 5 拍界正好响满）。
   - 无解示例：M1/A1 同为第1拍 6弦0品 E2（该音高仅 6 弦有 0–12 品位置），
     求解两规则均 `feasible=false` 并给出具体原因；原谱分析仍返回 A1 `silenced`。
   - 120 组随机小谱求解代价与全枚举暴力最优完全一致；64 音（每声部 32 个一拍音）
     两规则求解合计约 0.005 s。
   - Flask test client 路由与 400 校验全部通过。
2. 对运行中的 gunicorn 服务执行 `scripts/verify_demo.py`：**33/33 通过**
   （健康检查、首页/静态资源、修前修后撞弦拍在响音、两项代价、音高/起拍/品域核对、
   无解流程与原谱可用性、非法输入中文报错）。
3. jsdom + 真实 `app.js` 的 DOM 冒烟（`scripts/browser_smoke.mjs`，mock Web Audio，
   API 打真实服务；需 `npm install jsdom@24`，可用 `JSDOM_PKG=/path/to/jsdom` 指定）：
   **25/25 通过**，覆盖录入预载、分析标注、点第 5 拍合成频率断言（修前仅 369.99 Hz；
   修后同拍 329.63 + 369.99 Hz）、修谱结果卡片与新谱切换、同拍再听、切回原谱、规则 A、
   无解提示与原谱试听、非法品数报错。
4. `docker compose` 文件经 Compose v2.32.4 `config` 校验通过；Dockerfile 健康检查
   单行命令与容器同款 gunicorn 启动命令均已在本机 Python 3.11 + Flask 3.0.3 实测运行。

### 长谱超时修复轮（2026-12-05，本环境实际执行）

复现：64 音谱面（旋律/伴奏各 32 拍、每拍一个 1弦0品 E4 一拍音）下，旧求解器
单规则 >25 s 不返回（`timeout` 杀掉），经 `/api/solve`（旧实现还会重复求解）
必然拖过 gunicorn `--timeout 30`。修复后实测：

1. `python3 -m unittest tests.test_engine`：**28/28 通过**（原 23 项 + 新增
   `LongScoreRegressionTests` 5 项：32 拍重复撞弦两规则精确代价/同价音位/复核、
   末拍两个 6弦0品 E2 快速无解且原谱可用、长音多次后拨只按最早一次缩短、
   非最低弦原位置的 tie 下标顺序、Flask 路由长谱与无解 200）。
2. 新旧求解器 differential：**3026 次规则求解**（1500 组随机谱 + 同质多对撞弦
   k=1..6 两种 id 序 + 多次后拨谱）的 `feasible / 两项代价 / 每个音的弦品时值 /
   verified_clean` 与旧实现**逐项完全一致**，证明同价音位选择顺序未变。
3. 大规模 fuzz：300 组 64 音随机谱两规则合计 1.38 s（单解最慢 65 ms）；
   另 2000 组七种形态（random/homog/dense-long/packed1/gappy/low-e/last-e2）
   `solve_both_rules` 全部通过、可行解均二次分析确认每个音响满，最慢一次
   两规则合计 1.49 s；过程中发现的两个稠密同构慢例（旧算法 23 s / 9.7 s）
   在新算法下分别为 2.5 ms / 35 ms。
4. 以容器同款命令 `python3 -m gunicorn --bind 127.0.0.1:8000 --workers 2
   --timeout 30 app.server:app`（Python 3.11 + Flask 3.0.3 + gunicorn 23.0.0，
   与 Dockerfile CMD 仅解释器启动方式不同）启动服务：
   - `scripts/verify_demo.py`：**33/33 通过**；
   - 新增 `scripts/verify_long_score.py`：**29/29 通过**，长谱两次
     `/api/solve` 实测 7–10 ms（客户端超时设 30 s、断言 <28 s），
     末拍无解 4–5 ms，长音场景规则 A 代价 (0,9)、A1 12→3，规则 B (1,0)、
     A1→2弦5品；
   - `scripts/browser_smoke.mjs`（jsdom 24 + mock Web Audio，真实服务）：
     **25/25 通过**；
   - 新增 `scripts/browser_long_smoke.mjs`：**18/18 通过**，覆盖两个新长谱
     按钮、32/0 代价卡片、`verified_clean=true` 状态、修后第 1 拍双 E4
     合成频率（329.63 Hz × 双振荡器）、切回原谱第 1 拍 A1 撞弦提示、
     规则 A 再修、末拍无解原因与原谱第 32 拍 E2（82.41 Hz）试听。
5. `docker-compose.yml` 再次经 Compose v2.32.4 `config` 校验 rc=0
   （服务/端口/健康检查/构建上下文解析正常）；gunicorn 全程日志无
   traceback、无 worker 超时。

## 已知限制 / 待补

- 当前执行沙箱**没有 Docker 守护进程与 docker CLI**（无 `/var/run/docker.sock`、
  无 root、无 podman/containerd），因此未能在此环境实际 `docker compose up --build`；
  本轮已用 Compose v2.32.4 客户端做 `config` 校验，并以 Dockerfile 中完全相同的
  gunicorn 参数（2 workers、`--timeout 30`、`app.server:app`）在本机
  Python 3.11 + 锁定依赖版本下跑通全部 HTTP/浏览器核验。请在有 Docker 的机器上执行
  `docker compose up --build` 做最终冒烟（预期 http://localhost:8000 可打开，
  点「载入长谱：32拍重复撞弦」→「按所选规则修谱」应在毫秒级出 32/0 结果）。
- 本环境无真实图形浏览器；Web Audio 合成链路用 jsdom + AudioContext mock 验证了
  调用参数与音高频率，音色为主观听感，建议老师在浏览器中点拍试听确认。
- 求解器面向本题规模（≤32 拍、双单音声部、≤64 音）做了精确搜索与剪枝；
  若未来允许同声部多音重叠或大幅放宽拍数，需要重新评估搜索规模。
