# biliup-live

连接 `bililive-go` 与 Rust 版 `biliup` 的单容器一体化直播录播自动化投稿编排服务与 Web 运维台。

## 核心特性

- **单容器一体化 Web 运维台**：内置 Vite + React + TypeScript 单页前端与 FastAPI 后端，同进程托管后台单飞调度器与 Web 管理界面（运行镜像不含 Node.js）；默认内网免密，支持通过环境变量启用访问口令保护。
- **SQLite 动态配置真源与热生效**：全部业务配置（全局投稿与抗限流、录播服务联动、调度参数、白名单房间与合集映射）持久化在 SQLite 并热生效；首次启动自动从 `configs/app.toml` 一次性导入，容器 `./configs` 保持只读，支持 JSON/TOML 脱敏导出与导入备份。
- **一对一 / 多对一合集映射与共享活跃稿件**：支持多个平台或房间别名映射到同一个 B 站合集小节，默认共享同一活跃稿件（跨别名按录制时间正序合并追更并统一满额切新稿），也支持按房间切换为「各自独立稿件」，无合集或仅自己可见的私密房间可留空独立追更。
- **内置 biliup CLI 深度联动**：自动调用内置 Rust 版 `biliup` 拉取 B 站二级投稿分区树（无账号时自动降级为手动输入分区 ID）、推荐标签、合集与小节及已有稿件列表、脱敏账号登录态检查与一键刷新；支持前端直接扫码、网页 Cookie、短信验证码登录 B 站账号、封面上传预览及折叠「更多设置」（新版分区、粉丝动态、定时延迟发布、音质与 `app` 通道互动控制）。
- **零源码侵入、版本锁定与数据安全底线**：不修改 `bililive-go` 或 `biliup` 源码，在 [compatibility.toml](configs/compatibility.toml) 中固化已测基线并在 `doctor` 自检时核验版本区间；严禁触碰 `danmaku/`、`@eaDir`、修复中间产物或非白名单目录；追加分 P 前自动核对线上实时分 P 数防超限，上传确认成功后才删除视频本体。
- **FLV 无损转封装、抗限流与异步合集**：自动使用 `-fflags +genpts+igndts -c copy -movflags +faststart` 无损转封装 `.flv`；支持健康线路降级（`bda2 → tx → cntx → alia`）、601 限流同线路梯度退避（5/10/20/40 分钟）与熔断；新开公开稿件异步轮询过审后自动入合集并支持追尾或置顶排序。

## 上游兼容版本清单

详见 [configs/compatibility.toml](configs/compatibility.toml)：

| 上游组件 | 兼容范围 | 已测基线 | 说明 |
| :--- | :--- | :--- | :--- |
| bililive-go | `>=0.8.0-0, <0.10.0` | `v0.8.0-apricity.1`（`f52935be`）、`v0.9.0-rc.6-apricity.1`（`83855d4`） | 兼容两代实机/开发基线与多段修复、部分失败重试产物 |
| biliup（Rust） | `>=1.5.0, <2.0.0` | `v1.5.1`（`a38155df`） | 依赖 `--json`、`--no-interactive`、`--yes` 与 `video` / `season` / `auth` 子命令 |

## 快速开始

### 1. 群晖 / Docker Compose 一体化部署（推荐）

本仓库通过 GitHub Actions 自动构建并推送 `linux/amd64` 与 `linux/arm64` 双架构镜像至 Docker Hub（`voeid/biliup-live:latest`），单个容器即可同时运行 Web 运维台与后台自动投稿。

1. 将 `configs/app.example.toml` 复制为 `configs/app.toml`，确保录播根目录与 `docker-compose.yml` 中的容器挂载点一致（默认 `/srv/bililive`）。
2. 在宿主机执行 `id <你的用户名>` 获取 `UID` 与 `GID`，在项目根目录创建 `.env`：

```dotenv
PUID=1026
PGID=100
BILILIVE_RECORDINGS_DIR=/volume1/bililive
BILIUP_LIVE_IMAGE=voeid/biliup-live:latest
# Web 运维台端口（默认 8090）
BILIUP_LIVE_PORT=8090
# 可选：访问口令（留空则内网免密访问）
BILIUP_LIVE_WEB_TOKEN=
```

3. 拉取镜像并启动一体化服务（注意：二期已将 `./cookies:/data/cookies` 调整为**可写挂载**以支持页面上传与刷新凭证，`./configs:/app/configs:ro` 保持只读）：

```bash
docker compose pull
docker compose run --rm biliup-live doctor --config /app/configs/app.toml
docker compose up -d
```

4. 浏览器打开 `http://<NAS_IP>:8090` 即可使用 Web 运维台：
   - **全局配置与凭证**：通过扫码、网页 Cookie 或短信验证码登录及刷新 B 站账号、配置默认投稿参数与 `bililive-go` 联动地址；
   - **房间与合集**：点击「从录播服务导入」一键拉取白名单房间，绑定合集小节、切换共享/独立活跃稿件模式，并一键发现与接管线上已有稿件；
   - **演练预览与同步**：点击顶部「演练预览」核对预计动作，确认后即可自动或手动同步；
   - **任务队列与日志自检**：排查失败/超大文件、追踪异步合集入队进度、查看 `doctor` 自检与实时日志。

### 2. 本地开发运行

本机需具备 Python 3.12+、`uv`、`ffmpeg`、Node.js 22+（仅构建前端）及兼容版本的 Rust `biliup`：

```bash
# 安装后端依赖并准备引导配置
uv sync
cp configs/app.example.toml configs/app.toml

# 启动一体化后端（同时含守护调度与 REST API）
uv run biliup-live serve --config configs/app.toml --host 127.0.0.1 --port 8090

# 另一终端启动前端开发服（自动代理 /api 至 127.0.0.1:8090）
cd frontend && npm install && npm run dev
```

若要使用一体化后端直接托管生产静态前端，先执行 `cd frontend && npm run build`，再启动 `uv run biliup-live serve --config configs/app.toml`。

### 3. CLI 命令（与 Web 共享同一 SQLite 配置真源）

```bash
# 环境与上游兼容自检
uv run biliup-live doctor --config configs/app.toml

# 演练预览（不转封装、不上传、不删片、不入合集）
uv run biliup-live sync --config configs/app.toml --dry-run

# 单次同步（可加 --alias 仅处理单个房间）
uv run biliup-live sync --config configs/app.toml

# 纯 CLI 常驻守护模式（不启动 Web）
uv run biliup-live daemon --config configs/app.toml

# 活跃稿件接管、校准与失败重置
uv run biliup-live state init --config configs/app.toml --platform 抖音 --alias 主播A --bvid BV1xxxxxxxxxx
uv run biliup-live state list --config configs/app.toml
uv run biliup-live state sync --config configs/app.toml
uv run biliup-live state retry-failed --config configs/app.toml
```

## 多别名合集映射与活跃稿件说明

- **共享活跃稿件模式（绑定合集后默认）**：多个房间别名绑定同一合集小节时共用同一个归档键（`section:{小节ID}`），合并所有成员房间的待传录播按录制时间正序追更至同一活跃稿件，满阈值统一切开新稿并入同一合集。同共享组下所有启用房间须使用同一账号凭证。
- **各自独立稿件模式**：可在房间编辑抽屉中切换为「各自独立活跃稿件」（归档键 `room:{平台}/{别名}`），各房间独立建稿与追更，但新稿过审后均归入同一合集。
- **无合集与私密房间**：允许房间不绑定合集，或开启「仅自己可见」，系统按独立稿件追更且不进入异步合集队列。
- **线上分 P 核对与防重复建稿**：本地 SQLite 锚定活跃稿件以防审核期重复建稿；每次向活跃稿件追加分 P 前默认核对线上实时分 P 数，若线上已满额则自动转开新稿，若核对瞬时失败则按安全策略保留原文件不误切。

## GitHub Actions 自动构建与发布说明

工作流位于 `.github/workflows/ci-and-docker.yml`：

- 每次推送 `main`、提 PR 或打 `v*` 标签时自动执行前端类型检查/Lint/单测/构建、后端 Ruff 检查与全量 Pytest、`docker compose config` 校验、本机多阶段镜像构建，以及容器内 `doctor`、无 Node.js 校验和 `serve` 健康检查与静态首页冒烟测试；
- 在 GitHub 仓库 `Settings -> Secrets and variables -> Actions` 配置 `DOCKERHUB_TOKEN` 后，自动构建并推送 `linux/amd64` 与 `linux/arm64` 双架构镜像至 Docker Hub。

## 与 bililive-go v0.9.0+ 的分片联动建议

`bililive-go v0.9.0-rc.3+` 起抖音默认优先录制「真原画」（`real_origin`），2 小时单文件更易突破 B 站 16 GiB 单分 P 上限。建议在 `bililive-go` 配置中按平台或高码率房间设置 `video_split_strategies.max_file_size` 为 `12GB`～`14GB`（配合 FFmpeg / 录播姬下载器生效），从录制源头避免超限，再由本服务的 16 GiB 告警阈值兜底。

## 常见告警与处置

| 告警场景 | 现象与行为 | 处置方式 |
| :--- | :--- | :--- |
| 超大单文件（>16 GiB） | 日志与任务页显示 `skipped_oversize` 告警，文件保留原地不强传 | 人工在外部无损切分后放回 `videos/`，或视情况调大配置上限 |
| 601 账号限流熔断 | 同线路按 5/10/20/40 分钟退避；连续 3 个文件限流后中止本轮，文件留原地 | 静待数小时解除风控后在 Web 任务页点击重置失败任务或执行 `state retry-failed` |
| 账号凭证过期 | 分类为 `auth_expired`，立即停止该文件重试 | 在 Web「全局配置与凭证」页点击刷新登录态或点击重新登录扫码更新，再重试失败任务 |
| bililive-go 不可达 | 开启安全拒传时跳过本轮录播扫描并记录告警 | 恢复 `bililive-go` 服务或核对内网地址；若确需离线仅靠静默期可在 Web 关闭拒传开关 |
