# 炒股分析悬浮窗（stock-trading-overlay）

Trading 212 只读 Grok 分析工具，最小可跑原型。这是一套**本地**工具：Chrome / Edge Manifest V3 扩展 + 本机 FastAPI。  
它只读取 `https://app.trading212.com` 页面上的当前代码与 SELL/BUY 报价，在独立 Shadow DOM 悬浮窗里做三层分析。

**严格只读：**

- 不自动点击，不下单，不改交易按钮
- 不读取 Cookie / 登录凭证
- 不修改 Trading 212 原有 DOM（只挂载自己的悬浮窗宿主节点）

未配置 `XAI_API_KEY` 时自动进入 **Mock Mode**，会流式输出带 `[演示数据，未配置 XAI_API_KEY]` 标记的演示分析，方便先验证 UI、Tier 0 计算、缓存命中和延迟。

---

## 架构

1. **Tier 0（本地，目标 < 50ms）**  
   扩展立刻计算点差（`$` 与 `bps`）、点差 > 10 bps 警示、单笔最多亏损（默认净值 `€1,000`，`1% = €10.00`，汇率默认 `0.935`），并提示：`每日最多 2 笔` / `下单必带止损`。  
   止损距离 = ATR(14) × 倍数（设置页可改，默认 1），股数 = 最多亏损 ÷ 止损距离，向下取整。ATR 来自后端；没有 ATR 时不显示股数。
2. **Tier 1（缓存秒开）**  
   后端按自选列表后台预热结构化快照。切换代码时先显示缓存，并标注 `预热于 18s 前` 这类年龄。
3. **Tier 2（SSE 流式刷新）**  
   `POST /api/analyze/stream` 按 `meta → tier0 → cached_snapshot → delta → done` 推送。点击路径**不会**做同步网页搜索。

默认预热列表：`NVDA, ANT, IREN, SNDK, MU, SPCX, CRWV, MRVL`。

---

## Windows 10/11 安装步骤

### 1. 安装 Python 3.11+

从 [python.org](https://www.python.org/downloads/) 安装，勾选 **Add python.exe to PATH**。打开 PowerShell 确认：

```powershell
python --version
```

### 2. 配置环境变量

在项目根目录：

```powershell
copy .env.example .env
notepad .env
```

- 现在就能跑：保持 `XAI_API_KEY=` 为空，使用 Mock Mode
- 要接真实模型：填入自己的 `XAI_API_KEY`
- 默认模型 `XAI_MODEL=grok-4.20-0309-non-reasoning`（非推理，优先首 token）
- 后台预热如需联网搜索：`ENABLE_BACKGROUND_WEB_SEARCH=true`（仍然只发生在后台，不阻塞点击）

不要把 `.env` 或密钥发给别人，也不要提交到 git。

### 3. 启动本地后端

任选一种：

```powershell
.\start_backend.ps1
```

或双击 `start_backend.bat`。

脚本会创建 `.venv`、安装依赖，并执行：

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8765
```

看到服务起来后，浏览器打开：

- 健康检查：<http://127.0.0.1:8765/health>
- 演示页：<http://127.0.0.1:8765/demo>

### 4. 加载 Chrome / Edge 扩展

1. Chrome 打开 `chrome://extensions`，Edge 打开 `edge://extensions`
2. 打开右上角 **开发者模式**
3. 点击 **加载已解压的扩展程序**
4. 选择本仓库的 `extension` 文件夹
5. 固定扩展图标，点开 popup，确认后端状态不是“离线”

### 5. 先用演示页验证（建议在实盘前做）

1. 保持后端运行
2. 扩展 popup 点击 **打开演示页**，或直接访问 <http://127.0.0.1:8765/demo>
3. 右下角应出现深色半透明悬浮窗
4. 点击 `IREN` / `NVDA` / `ANT` 等标签，代码和 SELL/BUY 应马上变化
5. 先看到 Tier 0 点差与 1% 预算，再看到缓存，然后是流式分析
6. 演示页报价每秒跳动；也可用悬浮窗底部 **手动** 输入代码和价格做离线测试
7. 演示页可切换“图表 / 自选”布局，对应实盘两种界面

`IREN` 示例点差大约 `29 bps`，应出现高点差警示；`ANT` 示例点差通常低于 10 bps。

### 6. 再打开真实 Trading 212

登录 [https://app.trading212.com](https://app.trading212.com)，打开 CFD 图表或 My watchlist。  
扩展会用 `MutationObserver` 读取：

- 当前代码（右侧标题、激活标签、自选列表代码）
- SELL / BUY 数字（支持 `$` / `€` / 千分位逗号）
- 可选周期（如 `30m`）和涨跌幅

如果 Trading 212 改了页面结构，打开扩展 popup / 设置页，填写 CSS 选择器覆盖：

- 代码选择器
- SELL 选择器
- BUY 选择器
- 周期 / 涨跌幅选择器

选择器留空时只读最前面的报价栏：代码、公司名取自 `instrument-title-ticker` / `instrument-header-title`，买卖价取自同一栏的 SELL/BUY。被全屏图表挡住的面板和自选列表不会参与；报价栏收起时买卖价显示 `—`，需要展开。公司名会映射到代码，例如 `Nvidia → NVDA`，`Anthropic → ANT`，`Sandisk → SNDK`。

---

## 延迟调优

- 保持后端与浏览器在同一台机器，地址用 `127.0.0.1`，不要走远程代理
- Mock 流式间隔由 `MOCK_STREAM_DELAY_MS` 控制；要测极限速度可设 `0`
- 预热间隔 `PREWARM_INTERVAL_SEC` 默认 45 秒。自选越多、真实模型越慢，间隔可加大
- 点击分析默认使用非推理模型 `grok-4.20-0309-non-reasoning`，降低首 token 时间
- 网页搜索只允许出现在后台预热（`ENABLE_BACKGROUND_WEB_SEARCH=true`）
- 扩展侧 Tier 0 不经过网络；若悬浮窗迟迟没有数字，先看 popup 里后端是否在线

---

## 真实 K 线与波动率

- 来源：Yahoo Finance 公开图表接口，无需密钥。日 K 取近 3 个月，5 分钟 K 取近 5 天，指标全部由 Python 根据真实 K 线计算
- 指标：ATR(14)（Wilder）、20 日年化波动率、SMA20/50、5 日与 20 日高低点、量比、当日 VWAP（按 5 分钟 K 近似）
- 盘中时，ATR、波动率、均线只用已收盘的日 K；高低点包含当日
- 公司名不符、非美元计价，或现价与 Trading 212 报价偏差超过 20% 时，整组 K 线弃用并在悬浮窗说明原因
- 分析结束后，后端用真实 K 线检查：是否漏提方向相反的 SMA50、是否误读量比、证伪位是否离现价太近（<0.4×ATR）或与止损矛盾、目标之前是否漏掉高低点或均线。结果以 ⚠ 显示在“数学校验”里
- 模型不再给出偏多/偏空概率；万一仍写出，悬浮窗只保留方向
- `ENABLE_MARKET_DATA=false` 可关闭。`MARKET_DATA_*` 三项控制缓存时间和超时，不写进 `.env` 时用默认值
- Mock 模式不访问网络

---

## 后端接口

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/health` | 模式 `live`/`mock`、模型、自选、缓存年龄 |
| GET | `/api/snapshot/{symbol}` | 预热上下文与年龄；`stream_snapshot` 为最近一次实时分析 |
| GET | `/api/kline/{symbol}` | 真实日 K / 5 分钟 K 的指标摘要；可选 `live_mid`、`company_name` 用于核对 |
| POST | `/api/analyze/stream` | SSE 流式分析，结束后发出 `plan_check`（盈亏比、保本胜率由 Python 计算） |
| GET/POST | `/api/watchlist` | 读取或更新预热列表 |
| GET | `/demo` | 本地演示页 |

CORS 允许：`chrome-extension://*`、`edge-extension://*`、`https://app.trading212.com`、`http://127.0.0.1:*`、`http://localhost:*`。

---

## 开发与测试

```powershell
python -m pip install -r backend\requirements.txt
cd backend
python -m pytest -q
cd ..
node tests\test_extractor.js
```

测试覆盖：Tier 0 点差 bps、1% 预算与汇率、高点差警报、快照缓存、后台预热调度、Mock SSE 事件顺序、CORS / health，以及扩展提取器语法与报价解析。

---

## 目录

```
extension/          MV3 只读扩展与 demo_fixture.html
backend/            FastAPI 服务
tests/              扩展提取器 Node 检查与 mock HTML
start_backend.bat
start_backend.ps1
.env.example
```

---

## 许可证

[MIT](LICENSE)
