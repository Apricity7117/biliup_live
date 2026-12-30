"""安全目录扫描器单元测试。"""

from __future__ import annotations

import os
from pathlib import Path

from biliup_live.bililive_client import BililiveActivitySnapshot
from biliup_live.config import load_config
from biliup_live.db import StateStore
from biliup_live.scanner import RoomScanner


def _make_config(tmp_path: Path, *, max_gib: float = 16.0, min_mb: float = 0.001):
    cfg_path = tmp_path / "app.toml"
    cfg_path.write_text(
        f"""
[app]
recordings_root = "{(tmp_path / 'rec').as_posix()}"
db_path = "{(tmp_path / 'state.db').as_posix()}"
log_dir = "{(tmp_path / 'logs').as_posix()}"
file_stable_seconds = 180

[upload]
default_cookie = "{(tmp_path / 'cookie.json').as_posix()}"
min_file_size_mb = {min_mb}
max_file_size_gib = {max_gib}

[[rooms]]
platform = "抖音"
alias = "主播A"

[[rooms]]
platform = "抖音"
alias = "录制中房间"
""",
        encoding="utf-8",
    )
    return load_config(cfg_path)


def _touch_old(path: Path, size: int, mtime: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        if size > 0:
            fh.seek(size - 1)
            fh.write(b"\0")
    os.utime(path, (mtime, mtime))


def test_scanner_filters_sorts_dedups_and_protects_danmaku(tmp_path: Path) -> None:
    """全面验证目录隔离、垃圾/修复产物过滤、多段正序排序、同主名去重、体积阈值与占用保护。"""
    # 使用 0.01 GiB（~10.7 MB）模拟超大阈值以便轻量测试稀疏/实体文件
    cfg = _make_config(tmp_path, max_gib=0.01, min_mb=0.002)
    store = StateStore(cfg.app.db_path)

    now = 1_800_000_000.0
    old_mtime = now - 600.0
    fresh_mtime = now - 30.0

    videos = tmp_path / "rec" / "抖音" / "主播A" / "videos"
    danmaku = tmp_path / "rec" / "抖音" / "主播A" / "danmaku"
    non_whitelist = tmp_path / "rec" / "抖音" / "非白名单房间" / "videos"

    # 弹幕与非白名单目录（严禁触碰）
    dm_file = danmaku / "[2026-12-30 10-00-00][主播A][测试].xml"
    _touch_old(dm_file, 8192, old_mtime)
    _touch_old(non_whitelist / "[2026-12-30 10-00-00][其他][测试].mp4", 8192, old_mtime)

    # 噪声目录与非法/中间产物
    (videos / "@eaDir").mkdir(parents=True, exist_ok=True)
    _touch_old(videos / "flv2mp4.sh", 4096, old_mtime)
    _touch_old(videos / "[2026-12-30 10-00-00][主播A][测试].fix_p001.flv", 8192, old_mtime)
    _touch_old(videos / ".hidden.remux.tmp.mp4", 8192, old_mtime)
    _touch_old(videos / "[2026-12-30 10-00-00][主播A][测试].mp4.part", 8192, old_mtime)

    # 正常合规多段文件（乱序创建，验证按时间戳 + 段号正序）
    f_p1 = videos / "[2026-12-30 09-00-00][主播A][第一场]_PART001.mp4"
    f_p0 = videos / "[2026-12-30 09-00-00][主播A][第一场]_PART000.mp4"
    f_rep2 = videos / "[2026-12-30 11-00-00][主播A][修复]002.flv"
    f_rep1 = videos / "[2026-12-30 11-00-00][主播A][修复]001.flv"
    for f in (f_p1, f_p0, f_rep2, f_rep1):
        _touch_old(f, 8192, old_mtime)

    # 同主名 MP4 与 FLV 并存 -> 仅选 MP4
    f_coexist_mp4 = videos / "[2026-12-30 10-00-00][主播A][并存].mp4"
    f_coexist_flv = videos / "[2026-12-30 10-00-00][主播A][并存].flv"
    _touch_old(f_coexist_mp4, 8192, old_mtime)
    _touch_old(f_coexist_flv, 8192, old_mtime)

    # 断流碎片（< 0.002 MB = 2097 B）
    f_small = videos / "[2026-12-30 12-00-00][主播A][碎片].mp4"
    _touch_old(f_small, 512, old_mtime)

    # 超大单文件（> 0.01 GiB = 10,737,418 B）
    f_huge = videos / "[2026-12-30 13-00-00][主播A][超大].mp4"
    _touch_old(f_huge, 12 * 1024 * 1024, old_mtime)

    # 未过静默期的新文件
    f_fresh = videos / "[2026-12-30 14-00-00][主播A][刚写完].mp4"
    _touch_old(f_fresh, 8192, fresh_mtime)

    # 后处理管道占用中的文件
    f_pipe = videos / "[2026-12-30 15-00-00][主播A][转封装中].flv"
    _touch_old(f_pipe, 8192, old_mtime)

    # 正在录制房间的文件
    rec_videos = tmp_path / "rec" / "抖音" / "录制中房间" / "videos"
    _touch_old(rec_videos / "[2026-12-30 08-00-00][录制中][场次].mp4", 8192, old_mtime)

    snapshot = BililiveActivitySnapshot(
        recording_room_keys=frozenset({("抖音", "录制中房间")}),
        active_rel_suffixes=frozenset({f"抖音/主播A/videos/{f_pipe.name}"}),
    )

    scanner = RoomScanner(cfg, store, now_fn=lambda: now)
    res_main = scanner.scan_room(cfg.rooms[0], snapshot=snapshot)
    res_rec = scanner.scan_room(cfg.rooms[1], snapshot=snapshot)

    assert [c.path.name for c in res_main.candidates] == [
        f_p0.name,
        f_p1.name,
        f_coexist_mp4.name,
        f_rep1.name,
        f_rep2.name,
    ]
    assert res_rec.room_recording is True
    assert res_rec.candidates == []

    # 超大文件与碎片状态已落库，弹幕文件完好
    assert store.get_file_task(f_huge).status == "skipped_oversize"
    assert store.get_file_task(f_small).status == "skipped_too_small"
    assert dm_file.is_file()


def test_scanner_skips_residual_flv_after_same_stem_mp4_uploaded(tmp_path: Path) -> None:
    """同主名 MP4 上传并删除后，下轮扫描遇到残留同名 FLV 必须跳过不重传。"""
    cfg = _make_config(tmp_path)
    store = StateStore(cfg.app.db_path)

    now = 1_800_000_000.0
    videos = tmp_path / "rec" / "抖音" / "主播A" / "videos"
    mp4 = videos / "[2026-12-30 10-00-00][主播A][已传].mp4"
    flv = videos / "[2026-12-30 10-00-00][主播A][已传].flv"
    _touch_old(flv, 8192, now - 600.0)

    # 模拟上一轮 MP4 已上传成功并删片，仅残留同名 FLV
    store.upsert_file_task(mp4, "抖音", "主播A", 8192, "uploaded", bvid="BV1DONE")

    scanner = RoomScanner(cfg, store, now_fn=lambda: now)
    res = scanner.scan_room(cfg.rooms[0])
    assert res.candidates == []
    assert store.get_file_task(flv).status == "skipped_duplicate_stem"
