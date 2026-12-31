"""biliup CLI 结构化封装与错误分类契约测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from biliup_live.biliup_client import (
    BiliupClient,
    BiliupCommandError,
    CliResult,
    classify_biliup_error,
    parse_json_envelope,
)


def test_parse_json_envelope_with_prefix_logs() -> None:
    """stdout 顶部夹杂进度或日志行时仍能准确解析末尾 JSON 包络。"""
    raw = 'INFO uploading chunk 1/1\n{"success": true, "data": {"bvid": "BV1abc", "aid": 123}}\n'
    parsed = parse_json_envelope(raw)
    assert parsed is not None
    assert parsed["success"] is True
    assert parsed["data"]["bvid"] == "BV1abc"


def test_error_classification_priority() -> None:
    """601 限流必须优先于线路故障判定，并覆盖认证过期与重复投稿。"""
    assert (
        classify_biliup_error(
            1, "", "Error: after retries: Bilibili API error (601): 您上传视频过快"
        )
        == "rate_limit"
    )
    assert classify_biliup_error(6, "RATE_LIMITED", "rate limited") == "rate_limit"
    assert (
        classify_biliup_error(
            1, "", "error sending request for url (https://upos-sz-upcdnbldsa.bilivideo.com/...)"
        )
        == "line"
    )
    assert classify_biliup_error(3, "AUTH_EXPIRED", "cookie expired") == "auth_expired"
    assert classify_biliup_error(7, "DUPLICATE_SUBMISSION", "duplicate") == "duplicate"


def test_upload_and_append_build_exact_arguments(tmp_path: Path) -> None:
    """核验 video upload / append / status / season 命令参数构造与解析。"""
    captured: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> CliResult:
        captured.append(cmd)
        if "upload" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {"bvid": "BV1NEW0001", "aid": 9999, "videos_count": 1},
                    }
                ),
                "",
            )
        if "append" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {"vid": "BV1NEW0001", "appended": 1, "total_parts": 2},
                    }
                ),
                "",
            )
        if "status" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "bvid": "BV1NEW0001",
                            "aid": 9999,
                            "title": "私密主播的直播回放",
                            "state": 0,
                            "state_desc": "开放浏览",
                            "videos_count": 2,
                        },
                    }
                ),
                "",
            )
        if "list" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": [
                            {
                                "season": {"id": 100002, "title": "主播B直播回放"},
                                "sections": {
                                    "sections": [
                                        {"id": 200002, "title": "正片", "seasonId": 100002}
                                    ]
                                },
                            }
                        ],
                    }
                ),
                "",
            )
        if "sections" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "season": {"id": 100002, "title": "主播B直播回放"},
                            "sections": [
                                {
                                    "section": {
                                        "id": 200002,
                                        "title": "正片",
                                        "seasonId": 100002,
                                    },
                                    "episodes": [
                                        {
                                            "id": 501,
                                            "aid": 9999,
                                            "bvid": "BV1NEW0001",
                                            "title": "新稿",
                                        }
                                    ],
                                }
                            ],
                        },
                    }
                ),
                "",
            )
        return CliResult(0, json.dumps({"success": True, "data": {"ok": True}}), "")

    client = BiliupClient("biliup", runner=fake_runner)
    cookie = tmp_path / "cookie.json"
    cover = tmp_path / "cover.jpg"
    video = tmp_path / "p1.mp4"

    up = client.upload_video(
        cookie,
        video,
        title="私密主播的直播回放",
        tid=65,
        copyright_type=2,
        tags=["直播回放", "私密主播"],
        source="抖音直播",
        desc="简介",
        cover=cover,
        is_only_self=True,
        line="bda2",
        limit=3,
        submit="app",
    )
    assert up.bvid == "BV1NEW0001"
    assert "--is-only-self" in captured[0] and "1" in captured[0]
    assert "--cover" in captured[0] and str(cover) in captured[0]
    assert "--line" in captured[0] and "bda2" in captured[0]
    assert "--submit" in captured[0] and "app" in captured[0]

    ap = client.append_video(cookie, "BV1NEW0001", video, line="auto", limit=2)
    assert ap.total_parts == 2
    assert "--line" not in captured[1]

    st = client.get_video_status(cookie, "BV1NEW0001")
    assert st.is_approved is True
    assert st.videos_count == 2

    seasons = client.list_seasons(cookie)
    assert seasons[0].id == 100002
    assert seasons[0].sections[0].id == 200002

    details = client.get_season_sections(cookie, 100002)
    assert details[0].episodes[0].id == 501

    client.add_to_season(cookie, 200002, "BV1NEW0001")
    assert "--vid" in captured[-1] and "BV1NEW0001" in captured[-1]

    client.sort_season_top(cookie, 200002, 501, season_id=100002)
    assert "--season-id" in captured[-1] and "100002" in captured[-1]


def test_command_error_propagates_classification(tmp_path: Path) -> None:
    """结构化失败包络应抛出带精确分类的 BiliupCommandError。"""

    def fake_fail(cmd: list[str]) -> CliResult:
        return CliResult(
            6,
            json.dumps(
                {
                    "success": False,
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": "Bilibili API error (601): 您上传视频过快",
                        "retryable": True,
                    },
                }
            ),
            "",
        )

    client = BiliupClient("biliup", runner=fake_fail)
    with pytest.raises(BiliupCommandError) as exc_info:
        client.append_video(tmp_path / "c.json", "BV1", tmp_path / "a.mp4")

    assert exc_info.value.kind == "rate_limit"
    assert exc_info.value.retryable is True


def test_v2_cli_methods_and_extended_upload_flags(tmp_path: Path) -> None:
    """验证分区树、推荐标签、稿件列表、账号状态/刷新与扩展投稿参数契约。"""
    captured: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> CliResult:
        captured.append(cmd)
        if "categories" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "total": 2,
                            "items": [
                                {
                                    "id": 65,
                                    "name": "网络游戏",
                                    "desc": "网游",
                                    "parent_id": 4,
                                    "parent_name": "游戏",
                                },
                                {
                                    "id": 171,
                                    "name": "电子竞技",
                                    "desc": "电竞",
                                    "parent_id": 4,
                                    "parent_name": "游戏",
                                },
                            ],
                        },
                    }
                ),
                "",
            )
        if "recommend-tags" in cmd:
            return CliResult(
                0,
                json.dumps({"success": True, "data": {"tags": ["游戏", "直播回放", "实况"]}}),
                "",
            )
        if "video" in cmd and "list" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "total": 1,
                            "total_pages": 1,
                            "archives": [
                                {
                                    "aid": 888,
                                    "bvid": "BV1LIST001",
                                    "title": "近期稿件",
                                    "cover": "https://example.com/c.jpg",
                                    "state": 0,
                                    "state_desc": "开放浏览",
                                    "ctime": 1700000000,
                                    "ptime": 1700000100,
                                }
                            ],
                        },
                    }
                ),
                "",
            )
        if "auth" in cmd and "status" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "logged_in": True,
                            "status": "valid",
                            "uid": 123456,
                            "nickname": "测试UP",
                            "level": 6,
                            "online_verified": True,
                            "expires_at": "2027-06-01T00:00:00Z",
                            "verify_note": "ok",
                        },
                    }
                ),
                "",
            )
        if "auth" in cmd and "refresh" in cmd:
            return CliResult(0, json.dumps({"success": True, "data": {"refreshed": True}}), "")
        if "video" in cmd and "upload" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {"success": True, "data": {"bvid": "BV1EXT001", "aid": 12, "videos_count": 1}}
                ),
                "",
            )
        raise AssertionError(cmd)

    client = BiliupClient("biliup", runner=fake_runner)
    cookie = tmp_path / "main.json"
    video = tmp_path / "demo.mp4"

    cats = client.list_categories(cookie)
    assert len(cats) == 2 and cats[0].parent_name == "游戏"

    tags = client.recommend_tags(cookie, title="回放测试", tid=65)
    assert tags == ["游戏", "直播回放", "实况"]

    page = client.list_videos(cookie, status_filter="pubed", from_page=1, max_pages=2)
    assert page.total == 1 and page.archives[0].bvid == "BV1LIST001"
    assert "--pubed" in captured[-1]

    auth = client.get_auth_status(cookie, offline=False)
    assert auth.logged_in is True and auth.uid == 123456 and auth.nickname == "测试UP"

    refreshed = client.refresh_auth(cookie)
    assert refreshed["refreshed"] is True

    # app 通道透传全部扩展参数（含互动设置）
    client.upload_video(
        cookie,
        video,
        title="扩展参数测试",
        tid=65,
        tid_v2=2001,
        copyright_type=1,
        tags=["测试"],
        source="",
        desc="desc",
        dynamic="新动态",
        dtime=1800020000,
        no_reprint=True,
        dolby=True,
        lossless_music=True,
        charging_pay=True,
        up_selection_reply=True,
        up_close_reply=True,
        up_close_danmu=True,
        submit="app",
    )
    app_cmd = captured[-1]
    assert "--tid-v2" in app_cmd and "2001" in app_cmd
    assert "--dynamic" in app_cmd and "新动态" in app_cmd
    assert "--dtime" in app_cmd and "1800020000" in app_cmd
    assert "--no-reprint" in app_cmd
    assert "--dolby" in app_cmd
    assert "--hires" in app_cmd
    assert "--charging-pay" in app_cmd
    assert "--up-selection-reply" in app_cmd
    assert "--up-close-reply" in app_cmd
    assert "--up-close-danmu" in app_cmd

    # web 通道不透传仅 app 生效的互动设置，且转载稿件不传 --no-reprint
    client.upload_video(
        cookie,
        video,
        title="web通道测试",
        tid=65,
        copyright_type=2,
        tags=["测试"],
        source="抖音直播",
        desc="desc",
        no_reprint=True,
        up_selection_reply=True,
        up_close_reply=True,
        up_close_danmu=True,
        submit="web",
    )
    web_cmd = captured[-1]
    assert "--no-reprint" not in web_cmd
    assert "--up-selection-reply" not in web_cmd
    assert "--up-close-reply" not in web_cmd
    assert "--up-close-danmu" not in web_cmd
