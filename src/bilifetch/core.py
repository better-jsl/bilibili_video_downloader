from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

import requests


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0 Safari/537.36"
)
QUALITY_NAMES = {
    127: "8K",
    126: "杜比视界",
    125: "HDR",
    120: "4K",
    116: "1080P 60帧",
    112: "1080P 高码率",
    80: "1080P",
    74: "720P 60帧",
    64: "720P",
    32: "480P",
    16: "360P",
}
QUALITY_DIMENSIONS = {
    127: (7680, 4320),
    120: (3840, 2160),
    116: (1920, 1080),
    112: (1920, 1080),
    80: (1920, 1080),
    74: (1280, 720),
    64: (1280, 720),
    32: (852, 480),
    16: (640, 360),
}
INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_FILENAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class BiliFetchError(RuntimeError):
    """An error safe to show directly in the UI."""


class DownloadCancelled(BiliFetchError):
    pass


@dataclass(frozen=True)
class VideoInfo:
    bvid: str
    cid: int
    title: str
    owner: str
    duration: int
    page_number: int
    page_count: int
    cover_url: str
    webpage_url: str


@dataclass(frozen=True)
class StreamInfo:
    video_url: str | None
    audio_url: str | None
    combined_url: str | None
    quality_id: int
    quality_label: str
    width: int
    height: int
    video_codec: str
    estimated_bytes: int
    login_required: bool = False
    advertised_quality_label: str = ""


@dataclass(frozen=True)
class DownloadResult:
    output_path: Path
    title: str


def safe_filename(title: str, max_length: int = 180) -> str:
    cleaned = INVALID_FILENAME_CHARS.sub("_", title).strip().rstrip(". ")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = "未命名视频"
    if cleaned.upper() in RESERVED_FILENAMES:
        cleaned = f"_{cleaned}"
    return cleaned[:max_length].rstrip(". ")


def format_duration(seconds: int) -> str:
    hours, remainder = divmod(max(0, seconds), 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:d}:{secs:02d}"


def format_bytes(size: int) -> str:
    if size <= 0:
        return "大小未知"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


class BilibiliClient:
    def __init__(self, state_dir: Path | None = None) -> None:
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": USER_AGENT, "Referer": "https://www.bilibili.com/"}
        )
        base = Path(os.getenv("LOCALAPPDATA", Path.home())) / "BiliFetch"
        self.state_dir = state_dir or base
        self.cookie_path = self.state_dir / "cookies.json"
        self._load_cookies()

    @property
    def is_logged_in(self) -> bool:
        return bool(self.session.cookies.get("SESSDATA"))

    def has_valid_login(self) -> bool:
        if not self.is_logged_in:
            return False
        try:
            data = self._json("https://api.bilibili.com/x/web-interface/nav")
        except BiliFetchError:
            return False
        valid = bool(data.get("isLogin"))
        if not valid:
            self.logout()
        return valid

    def _load_cookies(self) -> None:
        if not self.cookie_path.exists():
            return
        try:
            data = json.loads(self.cookie_path.read_text(encoding="utf-8"))
            for item in data:
                self.session.cookies.set(
                    item["name"],
                    item["value"],
                    domain=item.get("domain", ".bilibili.com"),
                    path=item.get("path", "/"),
                )
        except (OSError, ValueError, KeyError, TypeError):
            return

    def _save_cookies(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        data = [
            {
                "name": cookie.name,
                "value": cookie.value,
                "domain": cookie.domain,
                "path": cookie.path,
            }
            for cookie in self.session.cookies
            if cookie.domain.endswith("bilibili.com")
        ]
        self.cookie_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def logout(self) -> None:
        self.session.cookies.clear()
        if self.cookie_path.exists():
            self.cookie_path.unlink()

    def _json(self, url: str, **kwargs: object) -> dict:
        try:
            response = self.session.get(url, timeout=20, **kwargs)
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise BiliFetchError("连接 B 站失败，请检查网络后重试。") from exc
        except ValueError as exc:
            raise BiliFetchError("B 站返回了无法识别的数据，请稍后重试。") from exc
        if payload.get("code") != 0:
            message = payload.get("message") or "未知错误"
            raise BiliFetchError(f"B 站未能处理该链接：{message}")
        return payload["data"]

    def resolve_url(self, raw_text: str) -> str:
        match = re.search(r"https?://[^\s]+", raw_text.strip(), re.IGNORECASE)
        if not match:
            raise BiliFetchError("请粘贴完整的 B 站视频链接。")
        url = match.group(0).rstrip("。，,.;；)]}>'\"")
        host = (urlparse(url).hostname or "").lower()
        if host not in {"b23.tv", "www.bilibili.com", "bilibili.com", "m.bilibili.com"}:
            raise BiliFetchError("目前仅支持 bilibili.com 或 b23.tv 视频链接。")
        if host == "b23.tv":
            try:
                response = self.session.get(url, timeout=20, allow_redirects=True, stream=True)
                response.raise_for_status()
                url = response.url
                response.close()
            except requests.RequestException as exc:
                raise BiliFetchError("短链接解析失败，请检查链接后重试。") from exc
        return url

    def get_video_info(self, raw_text: str) -> VideoInfo:
        url = self.resolve_url(raw_text)
        parsed = urlparse(url)
        bvid_match = re.search(r"/video/(BV[0-9A-Za-z]+)", parsed.path, re.IGNORECASE)
        aid_match = re.search(r"/video/av(\d+)", parsed.path, re.IGNORECASE)
        if bvid_match:
            endpoint = f"https://api.bilibili.com/x/web-interface/view?bvid={bvid_match.group(1)}"
        elif aid_match:
            endpoint = f"https://api.bilibili.com/x/web-interface/view?aid={aid_match.group(1)}"
        else:
            raise BiliFetchError("没有在链接中找到 BV 号或 AV 号。")

        data = self._json(endpoint)
        pages = data.get("pages") or []
        if not pages:
            raise BiliFetchError("这个视频没有可下载的分P。")
        try:
            page_number = max(1, int(parse_qs(parsed.query).get("p", ["1"])[0]))
        except ValueError:
            page_number = 1
        page_number = min(page_number, len(pages))
        page = pages[page_number - 1]
        return VideoInfo(
            bvid=data["bvid"],
            cid=int(page["cid"]),
            title=str(data["title"]),
            owner=str((data.get("owner") or {}).get("name", "未知 UP 主")),
            duration=int(page.get("duration") or data.get("duration") or 0),
            page_number=page_number,
            page_count=len(pages),
            cover_url=str(data.get("pic") or ""),
            webpage_url=f"https://www.bilibili.com/video/{data['bvid']}?p={page_number}",
        )

    def get_stream_info(self, video: VideoInfo) -> StreamInfo:
        url = (
            "https://api.bilibili.com/x/player/wbi/playurl"
            f"?bvid={video.bvid}&cid={video.cid}&qn=127&fnval=4048&fourk=1"
        )
        data = self._json(url)
        advertised_id = max((int(item) for item in data.get("accept_quality") or []), default=0)
        advertised_label = QUALITY_NAMES.get(advertised_id, f"{advertised_id}P")
        authenticated = self.has_valid_login() if self.is_logged_in else False
        if self.is_logged_in and not authenticated:
            self.logout()
        dash = data.get("dash")
        if dash:
            videos = dash.get("video") or []
            if not videos:
                raise BiliFetchError("B 站没有返回可下载的视频轨道。")
            highest_id = max(int(item.get("id", 0)) for item in videos)
            same_quality = [item for item in videos if int(item.get("id", 0)) == highest_id]
            video_stream = max(
                same_quality,
                key=lambda item: (
                    1 if int(item.get("codecid", 0)) == 7 else 0,
                    int(item.get("bandwidth", 0)),
                ),
            )
            audios = dash.get("audio") or []
            if not audios:
                raise BiliFetchError("B 站没有返回音频轨道，无法生成有声视频。")
            audio_stream = max(audios, key=lambda item: int(item.get("bandwidth", 0)))
            quality_id = int(video_stream.get("id", data.get("quality", 0)))
            video_url = video_stream.get("baseUrl") or video_stream.get("base_url")
            audio_url = audio_stream.get("baseUrl") or audio_stream.get("base_url")
            estimated = self._content_length(video_url) + self._content_length(audio_url)
            selected = StreamInfo(
                video_url=video_url,
                audio_url=audio_url,
                combined_url=None,
                quality_id=quality_id,
                quality_label=QUALITY_NAMES.get(
                    quality_id, f"{video_stream.get('height', 0)}P"
                ),
                width=int(video_stream.get("width", 0)),
                height=int(video_stream.get("height", 0)),
                video_codec=str(video_stream.get("codecs", "AVC")),
                estimated_bytes=estimated,
                login_required=not authenticated and advertised_id > quality_id,
                advertised_quality_label=advertised_label,
            )

            # B站未登录时可能只在旧式音画合一流中提供 720P，而 DASH 只给 480P。
            # 再请求一次 progressive 流，避免把 480P 错当成未登录可用的最高画质。
            reported_quality = int(data.get("quality", 0))
            if reported_quality > quality_id:
                progressive = self._json(
                    "https://api.bilibili.com/x/player/playurl"
                    f"?bvid={video.bvid}&cid={video.cid}&qn=127&fnver=0&fnval=0&fourk=1"
                )
                progressive_stream = self._stream_from_durl(
                    progressive,
                    authenticated=authenticated,
                    advertised_id=advertised_id,
                    advertised_label=advertised_label,
                )
                if progressive_stream and progressive_stream.quality_id > selected.quality_id:
                    return progressive_stream
            return selected

        combined = self._stream_from_durl(
            data,
            authenticated=authenticated,
            advertised_id=advertised_id,
            advertised_label=advertised_label,
        )
        if combined:
            return combined
        raise BiliFetchError("这个视频暂时没有可下载的播放流。")

    @staticmethod
    def _stream_from_durl(
        data: dict,
        *,
        authenticated: bool,
        advertised_id: int,
        advertised_label: str,
    ) -> StreamInfo | None:
        durl = data.get("durl") or []
        if not durl:
            return None
        item = durl[0]
        quality_id = int(data.get("quality", 0))
        width, height = QUALITY_DIMENSIONS.get(quality_id, (0, 0))
        return StreamInfo(
            video_url=None,
            audio_url=None,
            combined_url=item["url"],
            quality_id=quality_id,
            quality_label=QUALITY_NAMES.get(quality_id, "视频"),
            width=width,
            height=height,
            video_codec="",
            estimated_bytes=int(item.get("size", 0)),
            login_required=not authenticated and advertised_id > quality_id,
            advertised_quality_label=advertised_label,
        )

    def _content_length(self, url: str | None) -> int:
        if not url:
            return 0
        try:
            response = self.session.head(url, timeout=8, allow_redirects=True)
            return int(response.headers.get("Content-Length", 0))
        except (requests.RequestException, ValueError):
            return 0

    def create_login_qr(self) -> tuple[str, str]:
        data = self._json(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/generate"
        )
        return str(data["qrcode_key"]), str(data["url"])

    def poll_login(self, qrcode_key: str) -> tuple[str, str]:
        try:
            response = self.session.get(
                "https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
                params={"qrcode_key": qrcode_key},
                timeout=15,
            )
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise BiliFetchError("登录状态查询失败，请检查网络。") from exc
        if payload.get("code") != 0:
            raise BiliFetchError("登录请求失败，请关闭窗口后重试。")
        data = payload.get("data") or {}
        code = int(data.get("code", -1))
        if code == 0:
            if not self.session.cookies.get("SESSDATA"):
                query = parse_qs(urlparse(str(data.get("url") or "")).query)
                for name in ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "sid"):
                    if query.get(name):
                        self.session.cookies.set(
                            name, query[name][0], domain=".bilibili.com", path="/"
                        )
            self._save_cookies()
            if not self.has_valid_login():
                raise BiliFetchError("扫码已确认，但登录凭据未生效。请关闭窗口后重新扫码。")
            return "success", "登录成功，已解锁账号可用画质。"
        if code == 86090:
            return "scanned", "已扫码，请在手机上确认。"
        if code == 86101:
            return "waiting", "请使用哔哩哔哩客户端扫码。"
        if code == 86038:
            return "expired", "二维码已过期，请关闭窗口后重试。"
        return "waiting", str(data.get("message") or "等待扫码…")


class VideoDownloader:
    def __init__(self, client: BilibiliClient) -> None:
        self.client = client

    @staticmethod
    def find_ffmpeg() -> str:
        candidates = [
            os.getenv("BILIFETCH_FFMPEG"),
            str(Path(getattr(sys, "_MEIPASS", "")) / "ffmpeg.exe")
            if getattr(sys, "frozen", False)
            else None,
            shutil.which("ffmpeg"),
        ]
        for candidate in candidates:
            if candidate and Path(candidate).exists():
                return candidate
        raise BiliFetchError("未找到 FFmpeg。请重新安装 BiliFetch，或将 FFmpeg 加入 PATH。")

    def download(
        self,
        video: VideoInfo,
        stream: StreamInfo,
        output_dir: Path,
        progress: Callable[[int, str], None],
        cancelled: threading.Event,
    ) -> DownloadResult:
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{safe_filename(video.title)}.mp4"
        if output_path.exists():
            raise BiliFetchError(f"同名文件已存在：{output_path.name}\n请移走该文件后重试。")

        token = uuid.uuid4().hex[:10]
        temp_video = output_dir / f".bilifetch-{token}.video.m4s"
        temp_audio = output_dir / f".bilifetch-{token}.audio.m4s"
        temp_combined = output_dir / f".bilifetch-{token}.source"
        temp_files = [temp_video, temp_audio, temp_combined]
        try:
            if stream.combined_url:
                self._download_stream(
                    stream.combined_url, temp_combined, 0, 88, progress, cancelled, "下载视频"
                )
                self._check_cancelled(cancelled)
                progress(90, "正在整理视频文件…")
                self._run_ffmpeg(["-i", str(temp_combined)], output_path)
            else:
                if not stream.video_url or not stream.audio_url:
                    raise BiliFetchError("播放流信息不完整，请重新解析。")
                self._download_stream(
                    stream.video_url, temp_video, 0, 44, progress, cancelled, "下载画面"
                )
                self._download_stream(
                    stream.audio_url, temp_audio, 44, 88, progress, cancelled, "下载声音"
                )
                self._check_cancelled(cancelled)
                progress(90, "正在无损合并画面与声音…")
                self._run_ffmpeg(
                    ["-i", str(temp_video), "-i", str(temp_audio)], output_path
                )
            progress(100, "下载完成")
            return DownloadResult(output_path=output_path, title=video.title)
        except Exception:
            if output_path.exists():
                output_path.unlink(missing_ok=True)
            raise
        finally:
            for path in temp_files:
                path.unlink(missing_ok=True)

    def _download_stream(
        self,
        url: str,
        path: Path,
        start: int,
        end: int,
        progress: Callable[[int, str], None],
        cancelled: threading.Event,
        label: str,
    ) -> None:
        self._check_cancelled(cancelled)
        try:
            with self.client.session.get(url, stream=True, timeout=(15, 45)) as response:
                response.raise_for_status()
                total = int(response.headers.get("Content-Length", 0))
                received = 0
                with path.open("wb") as output:
                    for chunk in response.iter_content(chunk_size=1024 * 512):
                        self._check_cancelled(cancelled)
                        if not chunk:
                            continue
                        output.write(chunk)
                        received += len(chunk)
                        percent = start
                        if total:
                            percent += int((end - start) * min(received / total, 1.0))
                        progress(percent, f"{label} · {format_bytes(received)}")
        except DownloadCancelled:
            raise
        except requests.RequestException as exc:
            raise BiliFetchError(f"{label}失败，播放地址可能已过期，请重新解析。") from exc
        progress(end, f"{label}完成")

    @staticmethod
    def _check_cancelled(cancelled: threading.Event) -> None:
        if cancelled.is_set():
            raise DownloadCancelled("下载已取消。")

    def _run_ffmpeg(self, inputs: list[str], output_path: Path) -> None:
        command = [
            self.find_ffmpeg(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            *inputs,
            "-map",
            "0:v:0",
        ]
        if len(inputs) > 2:
            command.extend(["-map", "1:a:0"])
        else:
            command.extend(["-map", "0:a:0?"])
        command.extend(["-c", "copy", "-movflags", "+faststart", str(output_path)])
        creation_flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creation_flags,
        )
        if result.returncode != 0:
            detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "未知错误"
            raise BiliFetchError(f"视频与音频合并失败：{detail}")
