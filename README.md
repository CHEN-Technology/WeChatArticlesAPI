# 微信公众号文章 API

## 简体中文

### 项目概览

- **client/**：基于 Streamlit 的桌面/网页 GUI，负责配置 keyword、接口地址、扫码登录与 Cookies 自动检测，并调用后端刷新接口。
- **server/**：FastAPI 服务，提供 `/refresh` 刷新接口与 `/articles/v1|v2` 查询接口，自动将文章 JSON 存入 `server/data/<keyword>/json_data.v*.json`。
- 典型流程：在 GUI 配置好 `config.json` → 点击“开始刷新” → 若 Cookie 失效，扫码登录 → 后端写入最新文章数据 → 通过 `/articles/v1` / `/articles/v2` 拉取。

### 运行环境

- Python 3.10+（建议使用虚拟环境）
- 已安装 Chrome/Edge 等浏览器（Streamlit 会在默认浏览器打开）

### 快速开始

1. **安装依赖**
   ```bash
   # 后端
   pip install -r server/requirements.txt
   # 前端（GUI）
   pip install -r client/requirements.txt
   ```
2. **启动后端 API**（默认 0.0.0.0:8000）：
   ```bash
   python server/main.py --host 0.0.0.0 --port 8000
   ```
   打开 http://<host>:<port>/docs 可查看 Swagger 文档。
3. **配置客户端 `client/config.json`**（示例已内置）：
   - `keyword`：公众号搜索关键词，用于定位 fakeid 与保存目录。
   - `refresh_endpoint`：指向后端 `/refresh` 的完整地址，例如 `http://127.0.0.1:8000/refresh`。
   - `fetch_count`：期望拉取的文章条数（1-20）。
   - `cookie_monitor_enabled`：是否开启 Cookies 自动检测。
   - `cookie_monitor_schedule`：`interval` 固定间隔；`daily` 每日定时。
   - `cookie_monitor_interval_minutes`：间隔分钟数（interval 模式）。
   - `cookie_monitor_daily_hour` / `cookie_monitor_daily_minute`：每日检测时间（daily 模式）。
4. **运行 GUI**：
   ```bash
   streamlit run client/app.py
   ```
5. **刷新流程**：
   - 在表单填写/确认配置，点击“保存配置”。
   - 点击“开始刷新”。若 Cookies 失效，界面右侧会展示扫码二维码；使用微信扫码并确认登录。
   - 日志会实时输出到页面；成功后后端会写入最新文章 JSON。
6. **查看/使用数据**：
   - GET `/articles/v1?keyword=<keyword>`
   - GET `/articles/v2?keyword=<keyword>`
   - 数据文件位于 `server/data/<keyword>/json_data.v1.json` 与 `json_data.v2.json`。

### API 说明（server）

- `POST /refresh`
  - 请求体：`cookie`, `token`, `fakeid`, `keyword`, `count`（v1 最大 5，v2 最大 20）。
  - 行为：同时拉取 v1/v2 文章，保存到本地，并返回各版本的 `fetched_count` 与 `total_count`。
- `GET /articles/v1`、`GET /articles/v2`
  - 查询参数：`keyword`（必填）。
  - 返回：对应版本的已保存文章 JSON；若未刷新过返回 404。
- `GET /`：重定向到 `/docs`。

### 客户端要点（client）

- `config.json` 与 `gzhcookies.cookie` 均存放在 `client/`，界面左侧展示最后修改时间。
- “Cookies 自动检测”支持：
  - 固定间隔（分钟）或每日定时；
  - 手动“立即检测”与“清空日志”；
  - 检测结果/时间与日志在页面实时展示。
- 刷新任务日志与扫码二维码在界面右侧实时更新，刷新完成后状态会被标记为成功/失败。

### 常见问题

- **提示 Cookies 失效**：在 GUI 触发刷新，按提示扫码登录即可，`gzhcookies.cookie` 会自动写入。
- **keyword 不合法**：keyword 不能为 `.`、`..` 或包含 `/`、`\`。
- **未找到数据文件**：先执行一次刷新，或检查 `keyword` 与后端 `data/` 目录下的存储路径。

### 目录结构速览

```
client/
  app.py                # Streamlit GUI
  update.py             # 扫码登录、拉取 fakeid，调用后端 /refresh
  config.json           # 客户端配置
  gzhcookies.cookie     # 已登录 Cookies（扫码后生成）
server/
  main.py               # 启动 FastAPI
  Modules/
    api.py              # 路由与校验
    article_service.py  # 文章抓取与存储逻辑
```

### 版权与作者

- 作者：陈缘科技（ChenTech）
- 使用本项目请遵守相关平台的服务条款与法律法规。

---

## English

### Project Overview

- **client/**: Streamlit desktop/web GUI that configures keyword, API endpoint, QR login, and cookie auto-check, then calls the backend refresh API.
- **server/**: FastAPI service exposing `/refresh` (pull articles) and `/articles/v1|v2` (query articles), storing JSON to `server/data/<keyword>/json_data.v*.json`.
- Typical flow: set up `config.json` in the GUI → click “Start Refresh” → scan QR code if cookies are invalid → backend writes the latest article data → fetch via `/articles/v1` or `/articles/v2`.

### Environment

- Python 3.10+ (virtualenv recommended)
- Chrome/Edge installed (Streamlit opens the default browser)

### Quick Start

1. **Install dependencies**
   ```bash
   # Backend
   pip install -r server/requirements.txt
   # Frontend (GUI)
   pip install -r client/requirements.txt
   ```
2. **Start backend API** (default 0.0.0.0:8000):
   ```bash
   python server/main.py --host 0.0.0.0 --port 8000
   ```
   Visit http://<host>:<port>/docs for Swagger UI.
3. **Configure `client/config.json`** (sample included):
   - `keyword`: public account search keyword; used for fakeid lookup and storage path.
   - `refresh_endpoint`: full URL to backend `/refresh`, e.g., `http://127.0.0.1:8000/refresh`.
   - `fetch_count`: desired article count (1-20).
   - `cookie_monitor_enabled`: toggle cookie auto-check.
   - `cookie_monitor_schedule`: `interval` for fixed minutes; `daily` for scheduled time.
   - `cookie_monitor_interval_minutes`: interval minutes (interval mode).
   - `cookie_monitor_daily_hour` / `cookie_monitor_daily_minute`: daily check time (daily mode).
4. **Run the GUI**:
   ```bash
   streamlit run client/app.py
   ```
5. **Refresh flow**:
   - Fill/confirm the form, click “Save Config”.
   - Click “Start Refresh”. If cookies are invalid, a QR code appears on the right; scan with WeChat and confirm.
   - Logs stream in real time; on success the backend writes the latest article JSON.
6. **View/consume data**:
   - GET `/articles/v1?keyword=<keyword>`
   - GET `/articles/v2?keyword=<keyword>`
   - Data files live at `server/data/<keyword>/json_data.v1.json` and `json_data.v2.json`.

### API (server)

- `POST /refresh`
  - Body: `cookie`, `token`, `fakeid`, `keyword`, `count` (v1 max 5, v2 max 20).
  - Behavior: fetch v1/v2 articles together, save locally, return `fetched_count` and `total_count` for each version.
- `GET /articles/v1`, `GET /articles/v2`
  - Query: `keyword` (required).
  - Return: saved article JSON for the requested version; 404 if not refreshed yet.
- `GET /`: redirects to `/docs`.

### Client Highlights

- `config.json` and `gzhcookies.cookie` are both under `client/`; the GUI shows their last modified time.
- Cookie auto-check supports:
  - Fixed interval (minutes) or daily schedule;
  - Manual “Check Now” and “Clear Logs”;
  - Live display of results/timestamps and logs.
- Refresh logs and QR code update live on the right; task status marked success/failure when done.

### FAQ

- **Cookies expired**: trigger refresh in the GUI, scan as instructed; `gzhcookies.cookie` will be overwritten automatically.
- **Invalid keyword**: keyword cannot be `.` / `..` or contain `/` or `\`.
- **Data file missing**: run one refresh first, or verify `keyword` and backend `data/` path.

### Directory Snapshot

```
client/
  app.py                # Streamlit GUI
  update.py             # QR login, fetch fakeid, call /refresh
  config.json           # Client config
  gzhcookies.cookie     # Signed-in cookies (after QR scan)
server/
  main.py               # FastAPI entrypoint
  Modules/
    api.py              # Routes and validation
    article_service.py  # Fetching and storage logic
```

### License & Author

- Author: 陈缘科技 (ChenTech)
- Please respect applicable platform terms and local laws when using this project.
