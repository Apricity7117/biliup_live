"""bililive-go 只读探活客户端单元测试。"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from biliup_live.bililive_client import BililiveClient, BililiveUnavailableError


def test_pipeline_tasks_not_queried_when_stats_empty() -> None:
    """当 stats 显示无活跃任务时，禁止请求 /api/pipeline/tasks。"""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if request.url.path == "/api/lives":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "live1",
                        "platform_cn_name": "抖音",
                        "host_name": "主播A_新名",
                        "nick_name": "主播A",
                        "listening": True,
                        "recording": True,
                        "initializing": False,
                    },
                    {
                        "id": "live2",
                        "platform_cn_name": "抖音",
                        "host_name": "空闲主播",
                        "nick_name": "空闲主播",
                        "listening": True,
                        "recording": False,
                        "initializing": False,
                    },
                ],
            )
        if request.url.path == "/api/pipeline/tasks/stats":
            return httpx.Response(
                200,
                json={
                    "max_concurrent": 2,
                    "running_count": 0,
                    "pending_count": 0,
                    "completed_count": 1998,
                    "failed_count": 1,
                    "cancelled_count": 0,
                },
            )
        raise AssertionError(f"不应发起该请求: {request.url}")

    client = BililiveClient(
        "http://127.0.0.1:8080",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    snap = client.fetch_activity_snapshot(Path("/data/rec"))

    assert snap.is_room_recording("抖音", "主播A") is True
    assert snap.is_room_recording("抖音", "空闲主播") is False
    assert all("/api/pipeline/tasks?" not in u and not u.endswith("/tasks") for u in requested)


def test_pipeline_tasks_queried_with_status_and_prefix_mapped() -> None:
    """存在运行中/排队中任务时按 status 过滤拉取，并支持路径前缀映射与同主名保护。"""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(f"{request.url.path}?{request.url.query.decode()}")
        if request.url.path == "/api/lives":
            return httpx.Response(200, json=[])
        if request.url.path == "/api/pipeline/tasks/stats":
            return httpx.Response(200, json={"running_count": 1, "pending_count": 1})
        if (
            request.url.path == "/api/pipeline/tasks"
            and request.url.params.get("status") == "running"
        ):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 101,
                        "status": "running",
                        "record_info": {"platform": "抖音", "host_name": "主播C"},
                        "initial_files": [
                            {"path": "/srv/bililive/抖音/主播C/videos/[2026-12-30 10-00-00].flv"}
                        ],
                        "current_files": [
                            {"path": "/srv/bililive/抖音/主播C/videos/[2026-12-30 10-00-00].mp4"}
                        ],
                    }
                ],
            )
        if (
            request.url.path == "/api/pipeline/tasks"
            and request.url.params.get("status") == "pending"
        ):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 102,
                        "status": "pending",
                        "record_info": {"platform": "抖音", "host_name": "主播D"},
                        "initial_files": [
                            {
                                "path": (
                                    "/srv/bililive/抖音/主播D/videos/"
                                    "[2026-12-30 11-00-00].flv"
                                )
                            }
                        ],
                    }
                ],
            )
        raise AssertionError(f"未预期请求: {request.url}")

    client = BililiveClient(
        "http://127.0.0.1:8080",
        path_prefix_from="/srv/bililive",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    snap = client.fetch_activity_snapshot(Path("/mnt/nas/rec"))

    assert "/api/pipeline/tasks?status=running" in requested
    assert "/api/pipeline/tasks?status=pending" in requested

    mapped_mp4 = Path("/mnt/nas/rec/抖音/主播C/videos/[2026-12-30 10-00-00].mp4")
    pending_flv = Path("/mnt/nas/rec/抖音/主播D/videos/[2026-12-30 11-00-00].flv")
    other_mp4 = Path("/mnt/nas/rec/抖音/主播C/videos/[2026-12-29 10-00-00].mp4")

    assert snap.is_file_in_pipeline(mapped_mp4, "抖音", "主播C") is True
    assert snap.is_file_in_pipeline(pending_flv, "抖音", "主播D") is True
    assert snap.is_file_in_pipeline(other_mp4, "抖音", "主播C") is False


def test_unreachable_raises_error() -> None:
    """网络异常时抛出 BililiveUnavailableError。"""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = BililiveClient(
        "http://127.0.0.1:19999",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(BililiveUnavailableError):
        client.get_info()
