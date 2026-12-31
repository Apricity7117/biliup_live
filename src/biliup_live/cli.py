"""Typer CLI 入口：提供 doctor、sync、daemon 与 state 管理命令。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import typer
from rich.console import Console
from rich.table import Table

from biliup_live import __version__
from biliup_live.bililive_client import BililiveClient, BililiveUnavailableError
from biliup_live.biliup_client import BiliupClient, BiliupCommandError
from biliup_live.config import (
    AppConfig,
    CompatibilityManifest,
    load_compatibility_manifest,
)
from biliup_live.config_store import ConfigStore, load_runtime_config
from biliup_live.db import StateStore
from biliup_live.orchestrator import Orchestrator, configure_logging
from biliup_live.remuxer import FlvRemuxer, RemuxError
from biliup_live.versioning import is_version_in_range

app = typer.Typer(
    name="biliup-live",
    help="连接 bililive-go 与 Rust 版 biliup 的直播录播自动化投稿编排服务。",
    no_args_is_help=True,
)
state_app = typer.Typer(
    help="管理 SQLite 活跃稿件状态、存量接管与失败任务重置。",
    no_args_is_help=True,
)
app.add_typer(state_app, name="state")

console = Console()

CheckLevel = Literal["OK", "WARN", "FAIL"]


@dataclass(frozen=True)
class DoctorCheck:
    """单项自检结果。"""

    item: str
    status: CheckLevel
    detail: str


def run_doctor_checks(
    cfg: AppConfig,
    *,
    manifest: CompatibilityManifest | None = None,
    biliup_client: BiliupClient | None = None,
    remuxer: FlvRemuxer | None = None,
    bililive_client: BililiveClient | None = None,
) -> list[DoctorCheck]:
    """执行全量环境、凭证与上游版本兼容自检。"""
    checks: list[DoctorCheck] = []

    # 1. 配置与兼容清单
    enabled_count = len(cfg.enabled_rooms())
    checks.append(
        DoctorCheck(
            "配置文件",
            "OK",
            f"已加载，白名单启用 {enabled_count}/{len(cfg.rooms)} 个房间，"
            f"分 P 上限 {cfg.upload.max_parts_per_video}",
        )
    )

    loaded_manifest = manifest
    if loaded_manifest is None:
        try:
            loaded_manifest = load_compatibility_manifest(cfg.app.compatibility_path)
            checks.append(
                DoctorCheck(
                    "版本兼容清单",
                    "OK",
                    f"已加载 {cfg.app.compatibility_path.name}",
                )
            )
        except Exception as exc:  # noqa: BLE001
            checks.append(DoctorCheck("版本兼容清单", "FAIL", str(exc)))

    # 2. 录播根目录
    rec_root = cfg.app.recordings_root
    if rec_root.is_dir():
        checks.append(DoctorCheck("录播根目录", "OK", str(rec_root)))
    else:
        checks.append(DoctorCheck("录播根目录", "FAIL", f"目录不存在或不可访问: {rec_root}"))

    # 3. SQLite 状态库可写性
    try:
        store = StateStore(cfg.app.db_path)
        checks.append(
            DoctorCheck(
                "SQLite 状态库",
                "OK",
                f"{store.db_path}（已登记 {len(store.list_alias_states())} 个房间）",
            )
        )
    except Exception as exc:  # noqa: BLE001
        checks.append(DoctorCheck("SQLite 状态库", "FAIL", str(exc)))

    # 4. 账号凭证可读性（全局 + 房间覆写去重）
    cookie_paths: list[Path] = [cfg.upload.default_cookie]
    for room in cfg.enabled_rooms():
        eff = cfg.resolve_room(room)
        if eff.cookie not in cookie_paths:
            cookie_paths.append(eff.cookie)
    for cookie_path in cookie_paths:
        if not cookie_path.is_file():
            checks.append(
                DoctorCheck(f"凭证 {cookie_path.name}", "FAIL", f"文件不存在: {cookie_path}")
            )
            continue
        try:
            raw_text = cookie_path.read_text(encoding="utf-8")
            json.loads(raw_text)
            checks.append(DoctorCheck(f"凭证 {cookie_path.name}", "OK", str(cookie_path)))
        except Exception as exc:  # noqa: BLE001
            checks.append(
                DoctorCheck(f"凭证 {cookie_path.name}", "FAIL", f"读取或解析 JSON 失败: {exc}")
            )

    # 5. FFmpeg 检查
    rmx = remuxer or FlvRemuxer(cfg.app.ffmpeg_bin)
    try:
        ff_ver = rmx.check_version()
        checks.append(DoctorCheck("FFmpeg", "OK", ff_ver))
    except RemuxError as exc:
        checks.append(DoctorCheck("FFmpeg", "FAIL", str(exc)))

    # 6. biliup CLI 版本与兼容范围核验
    bu = biliup_client or BiliupClient(cfg.app.biliup_bin)
    try:
        raw_bu_ver = bu.get_version()
        if loaded_manifest is not None:
            bu_range = loaded_manifest.biliup
            ok, parsed = is_version_in_range(
                raw_bu_ver, bu_range.min_version, bu_range.max_version_exclusive
            )
            if ok:
                checks.append(
                    DoctorCheck(
                        "biliup CLI",
                        "OK",
                        f"{parsed}（兼容范围 "
                        f"[{bu_range.min_version}, {bu_range.max_version_exclusive})）",
                    )
                )
            else:
                checks.append(
                    DoctorCheck(
                        "biliup CLI",
                        "WARN",
                        f"检测到版本 {parsed} 超出测试兼容范围 "
                        f"[{bu_range.min_version}, {bu_range.max_version_exclusive})",
                    )
                )
        else:
            checks.append(DoctorCheck("biliup CLI", "OK", raw_bu_ver))
    except (BiliupCommandError, ValueError) as exc:
        checks.append(DoctorCheck("biliup CLI", "FAIL", str(exc)))

    # 7. bililive-go 接口连通性与版本兼容核验
    bl = bililive_client or (
        BililiveClient(
            cfg.bililive.base_url,
            timeout_seconds=cfg.bililive.timeout_seconds,
            path_prefix_from=cfg.bililive.path_prefix_from,
        )
        if cfg.bililive.base_url
        else None
    )
    if bl is None:
        checks.append(
            DoctorCheck("bililive-go 接口", "WARN", "未配置 base_url，将仅依赖文件静默窗口")
        )
    else:
        try:
            info = bl.get_info()
            stats = bl.get_pipeline_stats()
            if loaded_manifest is not None:
                bl_range = loaded_manifest.bililive_go
                ok, parsed = is_version_in_range(
                    info.app_version, bl_range.min_version, bl_range.max_version_exclusive
                )
                level: CheckLevel = "OK" if ok else "WARN"
                range_note = (
                    "版本兼容"
                    if ok
                    else f"超出兼容范围 [{bl_range.min_version}, {bl_range.max_version_exclusive})"
                )
                checks.append(
                    DoctorCheck(
                        "bililive-go 接口",
                        level,
                        f"{info.app_version}（{range_note}；管道运行中={stats.running_count}，"
                        f"排队中={stats.pending_count}）",
                    )
                )
            else:
                checks.append(
                    DoctorCheck(
                        "bililive-go 接口",
                        "OK",
                        f"{info.app_version}（运行中={stats.running_count}，排队={stats.pending_count}）",
                    )
                )
        except (BililiveUnavailableError, ValueError) as exc:
            level = "FAIL" if cfg.bililive.fail_closed_on_unreachable else "WARN"
            checks.append(DoctorCheck("bililive-go 接口", level, str(exc)))

    return checks


def _load_runtime_or_exit(config_path: Path) -> tuple[AppConfig, StateStore, ConfigStore]:
    try:
        return load_runtime_config(config_path, allow_empty_rooms=True)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]加载配置文件失败:[/red] {exc}")
        raise typer.Exit(code=1) from exc


def _load_cfg_or_exit(config_path: Path) -> AppConfig:
    cfg, _, _ = _load_runtime_or_exit(config_path)
    return cfg


@app.command()
def version() -> None:
    """显示 biliup-live 当前版本号。"""
    console.print(f"biliup-live {__version__}")


@app.command()
def doctor(
    config: Path = typer.Option(..., "--config", "-c", help="TOML 主配置文件路径"),
) -> None:
    """校验配置、凭证、FFmpeg、本地 biliup 与 bililive-go 连通性及版本兼容性。"""
    cfg = _load_cfg_or_exit(config)
    checks = run_doctor_checks(cfg)

    table = Table(title="biliup-live 环境与上游兼容自检")
    table.add_column("检查项", style="bold")
    table.add_column("状态", justify="center")
    table.add_column("详情")

    style_map = {"OK": "green", "WARN": "yellow", "FAIL": "red"}
    has_fail = False
    for chk in checks:
        if chk.status == "FAIL":
            has_fail = True
        color = style_map[chk.status]
        table.add_row(chk.item, f"[{color}]{chk.status}[/{color}]", chk.detail)

    console.print(table)
    if has_fail:
        raise typer.Exit(code=1)


@app.command()
def sync(
    config: Path = typer.Option(..., "--config", "-c", help="TOML 主配置文件路径"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="演练预览，不转封装、不上传、不删片、不入合集"
    ),
    alias: str | None = typer.Option(None, "--alias", help="仅处理指定别名或「平台/别名」"),
    once: bool = typer.Option(True, "--once/--no-once", help="单次执行后退出（默认开启）"),
    include_failed: bool = typer.Option(
        False, "--include-failed", help="本轮同时重试此前失败的文件"
    ),
    force_season_check: bool = typer.Option(
        False, "--force-season-check", help="忽略检查间隔立即轮询待入合集稿件"
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="输出调试日志"),
) -> None:
    """执行单轮录播扫描、转封装、投稿与异步入合集处理。"""
    _ = once
    cfg = _load_cfg_or_exit(config)
    configure_logging(cfg, verbose=verbose)
    store = StateStore(cfg.app.db_path)
    orch = Orchestrator(cfg, store)

    summary = orch.run_once(
        dry_run=dry_run,
        alias_filter=alias,
        include_failed=include_failed,
        force_season_check=force_season_check,
    )

    for warn in summary.warnings:
        console.print(f"[yellow]告警:[/yellow] {warn}")

    table = Table(title="演练同步计划" if dry_run else "单轮同步结果")
    table.add_column("房间")
    table.add_column("文件")
    table.add_column("动作")
    table.add_column("状态")
    table.add_column("说明")

    action_count = 0
    for room_up in summary.upload_summaries:
        for act in room_up.actions:
            action_count += 1
            act_label = f"{'转封装+' if act.needs_remux else ''}{act.action}"
            table.add_row(
                f"{act.platform}/{act.alias}",
                act.file_path.name,
                act_label,
                act.outcome,
                act.detail,
            )

    if action_count > 0:
        console.print(table)
    else:
        console.print("本轮未发现需要投稿的新增录播文件。")

    if summary.season_summary.messages:
        for msg in summary.season_summary.messages:
            console.print(f"[cyan]合集:[/cyan] {msg}")

    console.print(
        f"汇总：候选 {summary.total_candidates}，"
        f"成功 {summary.total_uploaded}，"
        f"失败 {summary.total_failed}，"
        f"入合集 {summary.season_summary.added}"
    )

    if summary.aborted_by_rate_limit or summary.bililive_unreachable:
        raise typer.Exit(code=2)


@app.command()
def daemon(
    config: Path = typer.Option(..., "--config", "-c", help="TOML 主配置文件路径"),
    alias: str | None = typer.Option(None, "--alias", help="仅守护指定别名或「平台/别名」"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="输出调试日志"),
) -> None:
    """启动常驻守护进程，按配置间隔周期性同步与检查合集。"""
    cfg = _load_cfg_or_exit(config)
    configure_logging(cfg, verbose=verbose)
    store = StateStore(cfg.app.db_path)
    orch = Orchestrator(cfg, store)
    orch.run_daemon(alias_filter=alias)


@app.command()
def serve(
    config: Path = typer.Option(..., "--config", "-c", help="TOML 启动引导配置文件路径"),
    host: str | None = typer.Option(None, "--host", help="Web 监听地址（默认读取配置或 0.0.0.0）"),
    port: int | None = typer.Option(None, "--port", help="Web 监听端口（默认读取配置或 8090）"),
    static_dir: Path | None = typer.Option(
        None, "--static-dir", help="前端静态构建目录（留空则自动探测）"
    ),
    no_daemon: bool = typer.Option(
        False, "--no-daemon", help="仅提供 Web API，不自动启动后台定时同步循环"
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="输出调试日志"),
) -> None:
    """同进程启动一体化 Web 运维台与后台单飞自动投稿守护服务。"""
    import uvicorn

    from biliup_live.runtime import RuntimeController
    from biliup_live.web import WebContext, create_app

    cfg, store, cfg_store = _load_runtime_or_exit(config)
    configure_logging(cfg, verbose=verbose)

    controller = RuntimeController(cfg_store, store)
    ctx = WebContext(
        cfg_store,
        store,
        controller,
        static_dir=static_dir,
        manage_daemon_lifecycle=not no_daemon,
    )
    fastapi_app = create_app(ctx)
    bind_host = host or cfg.web.host
    bind_port = port or cfg.web.port
    uvicorn.run(
        fastapi_app,
        host=bind_host,
        port=bind_port,
        log_level="debug" if verbose else "info",
    )


@state_app.command("list")
def state_list(
    config: Path = typer.Option(..., "--config", "-c", help="TOML 主配置文件路径"),
) -> None:
    """列出当前活跃稿件、待入合集任务及异常文件记录。"""
    cfg = _load_cfg_or_exit(config)
    store = StateStore(cfg.app.db_path)

    alias_table = Table(title="房间活跃稿件状态（alias_state）")
    alias_table.add_column("平台/别名")
    alias_table.add_column("活跃稿件")
    alias_table.add_column("分 P 数", justify="right")
    alias_table.add_column("最近校准时间")
    for st in store.list_alias_states():
        alias_table.add_row(
            f"{st.platform}/{st.alias}",
            st.active_bvid or "-",
            str(st.part_count),
            st.last_synced_at or "-",
        )
    console.print(alias_table)

    season_tasks = store.list_season_tasks()
    if season_tasks:
        season_table = Table(title="异步合集队列（season_tasks）")
        season_table.add_column("稿件号")
        season_table.add_column("房间")
        season_table.add_column("目标小节")
        season_table.add_column("排序")
        season_table.add_column("状态")
        season_table.add_column("说明")
        for task in season_tasks:
            season_table.add_row(
                task.bvid,
                f"{task.platform}/{task.alias}",
                str(task.section_id or task.season_name or task.season_id or "-"),
                task.sort_mode,
                task.status,
                task.last_error or "",
            )
        console.print(season_table)

    abnormal = [
        t
        for t in store.list_file_tasks(limit=50)
        if t.status in {"failed", "skipped_oversize"}
    ]
    if abnormal:
        file_table = Table(title="失败与超大文件告警（file_tasks）")
        file_table.add_column("房间")
        file_table.add_column("文件")
        file_table.add_column("状态")
        file_table.add_column("错误/说明")
        for ft in abnormal:
            file_table.add_row(
                f"{ft.platform}/{ft.alias}",
                Path(ft.file_path).name,
                ft.status,
                ft.last_error or "",
            )
        console.print(file_table)


@state_app.command("init")
def state_init(
    config: Path = typer.Option(..., "--config", "-c", help="TOML 主配置文件路径"),
    platform: str = typer.Option(..., "--platform", help="白名单平台名（如 抖音）"),
    alias: str = typer.Option(..., "--alias", help="白名单房间别名（如 一方净土）"),
    bvid: str = typer.Option(..., "--bvid", help="线上正在追更的稿件 BV 号"),
    parts: int | None = typer.Option(
        None, "--parts", help="手动指定当前分 P 数（留空则自动查询线上实时分 P 数）"
    ),
) -> None:
    """接管线上已有活跃稿件，导入 SQLite 状态库以避免另起重复稿件。"""
    cfg = _load_cfg_or_exit(config)
    room = cfg.find_room(platform, alias)
    if room is None:
        console.print(f"[red]错误:[/red] 房间 {platform}/{alias} 未在白名单配置中登记")
        raise typer.Exit(code=1)

    effective = cfg.resolve_room(room)
    if parts is None:
        client = BiliupClient(cfg.app.biliup_bin)
        try:
            status = client.get_video_status(effective.cookie, bvid)
            part_count = status.videos_count
        except BiliupCommandError as exc:
            console.print(f"[red]查询线上稿件 {bvid} 失败:[/red] {exc}")
            raise typer.Exit(code=1) from exc
    else:
        if parts < 0:
            console.print("[red]错误:[/red] --parts 不能为负数")
            raise typer.Exit(code=1)
        part_count = parts

    store = StateStore(cfg.app.db_path)
    saved = store.upsert_alias_state(
        room.platform,
        room.alias,
        bvid.strip(),
        part_count,
        mark_synced=True,
    )
    console.print(
        f"[green]已导入存量稿件:[/green] {saved.platform}/{saved.alias} -> "
        f"{saved.active_bvid}（当前 {saved.part_count} P）"
    )


@state_app.command("sync")
def state_sync(
    config: Path = typer.Option(..., "--config", "-c", help="TOML 主配置文件路径"),
    alias: str | None = typer.Option(None, "--alias", help="仅同步指定别名或「平台/别名」"),
) -> None:
    """调用 biliup 查询线上实时分 P 数，校准 SQLite 中的活跃稿件计数。"""
    cfg = _load_cfg_or_exit(config)
    store = StateStore(cfg.app.db_path)
    client = BiliupClient(cfg.app.biliup_bin)

    states = store.list_alias_states()
    synced = 0
    for st in states:
        if not st.active_bvid:
            continue
        if alias and alias.strip() not in {st.alias, f"{st.platform}/{st.alias}"}:
            continue
        room = cfg.find_room(st.platform, st.alias)
        if room is None:
            continue
        effective = cfg.resolve_room(room)
        try:
            status = client.get_video_status(effective.cookie, st.active_bvid)
        except BiliupCommandError as exc:
            console.print(
                f"[yellow]校准失败[/yellow] {st.platform}/{st.alias} ({st.active_bvid}): {exc}"
            )
            continue
        store.upsert_alias_state(
            st.platform,
            st.alias,
            st.active_bvid,
            status.videos_count,
            mark_synced=True,
        )
        synced += 1
        console.print(
            f"[green]已校准[/green] {st.platform}/{st.alias} -> "
            f"{st.active_bvid}: {st.part_count} P -> {status.videos_count} P"
        )

    console.print(f"完成线上分 P 校准，共更新 {synced} 个房间。")


@state_app.command("retry-failed")
def state_retry_failed(
    config: Path = typer.Option(..., "--config", "-c", help="TOML 主配置文件路径"),
    platform: str | None = typer.Option(None, "--platform", help="按平台筛选"),
    alias: str | None = typer.Option(None, "--alias", help="按别名筛选"),
) -> None:
    """将失败的文件任务重置为待处理状态，供下一轮同步重新上传。"""
    cfg = _load_cfg_or_exit(config)
    store = StateStore(cfg.app.db_path)
    count = store.reset_failed_tasks(platform=platform, alias=alias)
    console.print(f"已重置 {count} 条失败文件记录，下轮同步将重新尝试。")


def main() -> None:
    """控制台脚本入口。"""
    app()


if __name__ == "__main__":
    main()
