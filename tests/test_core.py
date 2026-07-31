from pathlib import Path

import pytest

from bilifetch.core import (
    BilibiliClient,
    BiliFetchError,
    VideoInfo,
    format_bytes,
    format_duration,
    safe_filename,
)


def test_safe_filename_only_changes_windows_incompatible_characters() -> None:
    assert safe_filename('标题：A/B? "测试". ') == "标题：A_B_ _测试_"
    assert safe_filename("CON") == "_CON"


def test_display_formatters() -> None:
    assert format_duration(65) == "1:05"
    assert format_duration(3661) == "1:01:01"
    assert format_bytes(1024 * 1024) == "1.0 MB"


def test_resolve_url_accepts_only_bilibili_hosts(tmp_path: Path) -> None:
    client = BilibiliClient(tmp_path)
    assert (
        client.resolve_url("看看 https://www.bilibili.com/video/BV1GJ411x7h7?p=2")
        == "https://www.bilibili.com/video/BV1GJ411x7h7?p=2"
    )
    with pytest.raises(BiliFetchError, match="仅支持"):
        client.resolve_url("https://example.com/video/BV1GJ411x7h7")


def test_get_video_info_selects_requested_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = BilibiliClient(tmp_path)
    monkeypatch.setattr(
        client,
        "resolve_url",
        lambda _: "https://www.bilibili.com/video/BV1234567890?p=2",
    )
    monkeypatch.setattr(
        client,
        "_json",
        lambda _: {
            "bvid": "BV1234567890",
            "title": "网页标题",
            "owner": {"name": "测试 UP"},
            "duration": 30,
            "pic": "cover",
            "pages": [
                {"cid": 11, "duration": 10},
                {"cid": 22, "duration": 20},
            ],
        },
    )

    info = client.get_video_info("ignored")

    assert info.title == "网页标题"
    assert info.cid == 22
    assert info.page_number == 2
    assert info.page_count == 2


def test_stream_selection_uses_highest_resolution_and_avc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = BilibiliClient(tmp_path)
    client.session.cookies.set("SESSDATA", "test", domain=".bilibili.com")
    monkeypatch.setattr(client, "has_valid_login", lambda: True)
    monkeypatch.setattr(
        client,
        "_json",
        lambda _: {
            "quality": 80,
            "accept_quality": [112, 80, 64, 32, 16],
            "dash": {
                "video": [
                    {
                        "id": 64,
                        "baseUrl": "720-avc",
                        "width": 1280,
                        "height": 720,
                        "codecid": 7,
                        "bandwidth": 100,
                        "codecs": "avc1",
                    },
                    {
                        "id": 80,
                        "baseUrl": "1080-hevc",
                        "width": 1920,
                        "height": 1080,
                        "codecid": 12,
                        "bandwidth": 160,
                        "codecs": "hev1",
                    },
                    {
                        "id": 80,
                        "baseUrl": "1080-avc",
                        "width": 1920,
                        "height": 1080,
                        "codecid": 7,
                        "bandwidth": 200,
                        "codecs": "avc1",
                    },
                ],
                "audio": [
                    {"id": 1, "baseUrl": "audio-low", "bandwidth": 64000},
                    {"id": 2, "baseUrl": "audio-high", "bandwidth": 192000},
                ],
            },
        },
    )
    monkeypatch.setattr(client, "_content_length", lambda _: 1000)
    video = VideoInfo("BV123", 1, "标题", "UP", 1, 1, 1, "", "")

    stream = client.get_stream_info(video)

    assert stream.video_url == "1080-avc"
    assert stream.audio_url == "audio-high"
    assert stream.quality_label == "1080P"
    assert stream.estimated_bytes == 2000
    assert stream.login_required is False


def test_logged_out_dash_falls_back_to_higher_combined_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = BilibiliClient(tmp_path)
    responses = [
        {
            "quality": 64,
            "accept_quality": [112, 80, 64, 32, 16],
            "dash": {
                "video": [
                    {
                        "id": 32,
                        "baseUrl": "480-video",
                        "width": 852,
                        "height": 480,
                        "codecid": 7,
                        "bandwidth": 100,
                        "codecs": "avc1",
                    }
                ],
                "audio": [{"id": 1, "baseUrl": "audio", "bandwidth": 64000}],
            },
        },
        {
            "quality": 64,
            "durl": [{"url": "720-with-audio", "size": 1234}],
        },
    ]
    monkeypatch.setattr(client, "_json", lambda _: responses.pop(0))
    monkeypatch.setattr(client, "_content_length", lambda _: 1000)
    video = VideoInfo("BV123", 1, "标题", "UP", 1, 1, 1, "", "")

    stream = client.get_stream_info(video)

    assert stream.combined_url == "720-with-audio"
    assert stream.quality_label == "720P"
    assert (stream.width, stream.height) == (1280, 720)
    assert stream.login_required is True
    assert stream.advertised_quality_label == "1080P 高码率"
