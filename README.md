# biliup-live

连接 `bililive-go` 与 Rust 版 `biliup` 的轻量级自动化直播录播投稿编排服务（一期：CLI + 常驻守护进程 + Docker Compose）。

## 核心特性

- **零源码侵入与版本锁定**：不修改 `bililive-go` 或 `biliup` 源码，在 [compatibility.toml](configs/compatibility.toml) 中固化已测基线并在 `doctor` 自检时核验版本区间（原生兼容 `v0.8.0-apricity.1`、`v0.9.0-rc.6-apricity.1` 等多段 SemVer 预发布版本）。
- **严格白名单与弹幕保护**：仅扫描配置中显式登记的 `{平台}/{别名}/videos/` 目录；绝不触碰 `danmaku/`、`@eaDir`、修复中间文件（`*.fix_p*.flv`）或非白名单房间；上传确认成功后仅删除对应视频本体。
- **防误传双保险**：结合 `bililive-go` 只读接口（正在录制判定 + 先查 `/api/pipeline/tasks/stats` 再按状态拉取活跃后处理任务）与文件静默窗口；接口不可达时默认安全拒传并发告警。
- **FLV 兜底无损转封装**：自动使用抖音时间戳修复参数（`-fflags +genpts+igndts -c copy -movflags +faststart`）转封装 `.flv` 为 `.mp4`，原子替换校验非空后才删源 `.flv`。
- **分 P 满额自动切稿与存量接管**：默认 195 P 自动开新稿（标题默认 `{展示名}的直播回放_{YYMMDD}`），提供 `state init` / `state sync` 平滑接管线上正在追更的稿件。
- **抗限流与崩溃恢复**：沿用健康候选线路降级（`bda2 → tx → cntx → alia`）、601 账号限流同线路分钟级梯度退避（5 / 10 / 20 / 40 分钟）与连续 3 次限流熔断；SQLite WAL 记录全流程状态，异常退出可安全重跑。
- **多账号、私密投稿与异步合集**：支持按房间覆写凭证与「仅自己可见」开关；新开公开稿件自动进入异步待入合集队列，待审核通过后自动入指定小节并支持追尾或置顶排序。

## 上游兼容版本清单

详见 [configs/compatibility.toml](configs/compatibility.toml)：

| 上游组件 | 兼容范围 | 已测基线 | 说明 |
| :--- | :--- | :--- | :--- |
| bililive-go | `>=0.8.0-0, <0.10.0` | `v0.8.0-apricity.1`（`f52935be`）、`v0.9.0-rc.6-apricity.1`（`83855d4`） | 兼容两代实机/开发基线与多段修复、部分失败重试产物 |
| biliup（Rust） | `>=1.5.0, <2.0.0` | `v1.5.1`（`a38155df`） | 依赖 `--json`、`--no-interactive`、`--yes` 与 `season` 子命令 |

## 快速开始

### 1. 准备环境与配置

本机需具备 Python 3.12+、`uv`、`ffmpeg` 及兼容版本的 Rust `biliup`：

```bash
uv sync
cp configs/app.example.toml configs/app.toml
```

按实际环境编辑 `configs/app.toml` 中的录播根目录、接口地址、凭证路径与白名单房间。

### 2. 环境与上游版本自检

```bash
uv run biliup-live doctor --config configs/app.toml
```

### 3. 存量活跃稿件平滑接管（首次上线必做）

若主播在线上已有正在追更的稿件，先将其导入 SQLite，避免另起重复稿件（不传 `--parts` 时会自动调用 `biliup` 查询线上实时分 P 数）：

```bash
# 示例：导入线上正在追更的稿件
uv run biliup-live state init --config configs/app.toml --platform 抖音 --alias 主播A --bvid BV1xxxxxxxxxx

# 查看已接管状态与校准线上分 P 数
uv run biliup-live state list --config configs/app.toml
uv run biliup-live state sync --config configs/app.toml
```

### 4. 演练预览与正式运行

```bash
# 演练预览（不转封装、不上传、不删片、不入合集）
uv run biliup-live sync --config configs/app.toml --dry-run

# 单次同步（可加 --alias 仅处理单个房间）
uv run biliup-live sync --config configs/app.toml

# 常驻守护进程
uv run biliup-live daemon --config configs/app.toml
```

## 关键配置说明

完整注释见 [configs/app.example.toml](configs/app.example.toml)：

| 配置分区 | 关键项 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `[app]` | 录播根目录 / 扫描间隔 / 静默秒数 | 300s / 180s | 仅扫描白名单房间下的 `videos/` 目录 |
| `[bililive]` | 接口地址 / 前缀映射 / 不可达拒传 | `true` | 容器挂载路径不同时填写前缀映射；接口不可达默认安全跳过上传 |
| `[upload]` | 单稿分 P 上限 / 体积上下限 | 195 P / 5 MB～16 GiB | 低于最小阈值跳过碎片；超 16 GiB 记录告警并跳过人工处理 |
| `[upload]` | 候选线路 / 间隔 / 限流退避 | `bda2,tx,cntx,alia` / 180s | 避开故障线路；601 同线路按 5/10/20/40 分钟退避，连败 3 次熔断 |
| `[season]` | 轮询间隔 / 默认小节 / 排序 | 300s / `正片` / `tail` | 支持按小节 ID 或合集名自动定位小节；`top` 模式入集后置顶 |
| `[[rooms]]` | 平台、别名与房间覆写项 | 必填白名单 | 支持覆写展示名、标题模板、凭证、封面、仅自己可见、合集与排序 |

## 部署指引

### 群晖 Docker Compose 部署

本仓库通过 GitHub Actions 自动构建并推送 `linux/amd64` 与 `linux/arm64` 双架构镜像至 Docker Hub（`voeid/biliup-live:latest`），群晖直接拉取镜像即可运行。

1. 将 `configs/app.example.toml` 复制为 `configs/app.toml`，确保录播根目录与 `docker-compose.yml` 中的容器挂载点一致（默认 `/srv/bililive`）。
2. 在群晖 SSH 中执行 `id <你的用户名>` 获取 `UID` 与 `GID`，在项目根目录创建 `.env`：

```dotenv
PUID=1026
PGID=100
BILILIVE_RECORDINGS_DIR=/volume1/bililive
BILIUP_LIVE_IMAGE=voeid/biliup-live:latest
```

3. 拉取镜像、自检并启动守护容器：

```bash
docker compose pull
docker compose run --rm biliup-live doctor --config /app/configs/app.toml
docker compose run --rm biliup-live sync --config /app/configs/app.toml --dry-run
docker compose up -d
```

### GitHub Actions 自动构建与发布说明

工作流位于 `.github/workflows/ci-and-docker.yml`：

- 每次推送 `main` 或打 `v*` 标签时自动执行单元测试、代码检查、`docker compose config` 校验、本机镜像构建与容器内 `doctor` 冒烟验证；
- 在 GitHub 仓库的 `Settings -> Secrets and variables -> Actions` 中配置 `DOCKERHUB_TOKEN`（Docker Hub Access Token，可选在 Variables 中设置 `DOCKERHUB_USERNAME`，默认 `voeid`）后，自动构建并推送 `linux/amd64` 与 `linux/arm64` 多架构镜像至 Docker Hub。

### 宿主机 systemd 部署

```ini
[Unit]
Description=biliup-live automation daemon
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/biliup_live
ExecStart=/usr/local/bin/uv run biliup-live daemon --config /opt/biliup_live/configs/app.toml
Restart=on-failure
RestartSec=30

[Install]
WantedBy=multi-user.target
```

## 与 bililive-go v0.9.0+ 的分片联动建议

`bililive-go v0.9.0-rc.3+` 起抖音默认优先录制「真原画」（`real_origin`），2 小时单文件更易突破 B 站 16 GiB 单分 P 上限。建议在 `bililive-go` 配置中按平台或高码率房间设置 `video_split_strategies.max_file_size` 为 `12GB`～`14GB`（配合 FFmpeg / 录播姬下载器生效），从录制源头避免超限，再由本服务的 16 GiB 告警阈值兜底。

## 常见告警与处置

| 告警场景 | 现象与行为 | 处置方式 |
| :--- | :--- | :--- |
| 超大单文件（>16 GiB） | 日志打印告警，状态库记为 `skipped_oversize`，文件保留原地不强传 | 人工在外部无损切分后放回 `videos/`，或视情况调大配置上限 |
| 601 账号限流熔断 | 同线路按 5/10/20/40 分钟退避；连续 3 个文件限流后中止本轮，文件均留原地 | 静待数小时解除风控后执行 `state retry-failed` 再继续同步 |
| 账号凭证过期 | 分类为 `auth_expired`，立即停止该文件重试 | 使用 `biliup login` 重新刷新对应 cookie 文件后执行 `state retry-failed` |
| bililive-go 不可达 | 开启安全拒传时跳过本轮录播扫描并退出码 `2` | 恢复 `bililive-go` 服务或核对内网地址；若确需离线仅靠静默期可关闭拒传开关 |
