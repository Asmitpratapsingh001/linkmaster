"""Media validation, metadata fetching, and FFmpeg-backed download helpers."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yt_dlp

try:
    import imageio_ffmpeg
except ImportError:  # pragma: no cover
    imageio_ffmpeg = None


BASE_DIR = Path(__file__).resolve().parent.parent
TEMP_DOWNLOAD_ROOT = BASE_DIR / "downloads"

VALID_MODES = ("youtube_video", "youtube_shorts", "instagram_reels")

MODE_FORMATS: dict[str, list[dict[str, str]]] = {
    "youtube_video": [
        {
            "id": "mp4_1080",
            "label": "1080p MP4",
            "badge": "Full HD • FFmpeg Merged",
            "type": "video",
            "ext": "mp4",
        },
        {
            "id": "mp4_720",
            "label": "720p MP4",
            "badge": "HD • FFmpeg Merged",
            "type": "video",
            "ext": "mp4",
        },
        {
            "id": "mp4_360",
            "label": "360p MP4",
            "badge": "Data Saver",
            "type": "video",
            "ext": "mp4",
        },
        {
            "id": "mp3_audio",
            "label": "MP3 Audio",
            "badge": "Audio Only • 192kbps",
            "type": "audio",
            "ext": "mp3",
        },
    ],
    "youtube_shorts": [
        {
            "id": "mp4_best",
            "label": "Best Available MP4",
            "badge": "Original HD • FFmpeg",
            "type": "video",
            "ext": "mp4",
        },
        {
            "id": "mp3_audio",
            "label": "Audio Only (MP3)",
            "badge": "MP3 • 192kbps",
            "type": "audio",
            "ext": "mp3",
        },
    ],
    "instagram_reels": [
        {
            "id": "mp4_best",
            "label": "Best Available MP4",
            "badge": "Original HD • FFmpeg",
            "type": "video",
            "ext": "mp4",
        },
        {
            "id": "mp3_audio",
            "label": "Audio Only (MP3)",
            "badge": "MP3 • 192kbps",
            "type": "audio",
            "ext": "mp3",
        },
    ],
}

YOUTUBE_VIDEO_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
}
YOUTUBE_SHORT_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
YOUTU_BE_HOSTS = {"youtu.be", "www.youtu.be"}
INSTAGRAM_HOSTS = {"instagram.com", "www.instagram.com", "m.instagram.com"}

SHORTS_PATH_RE = re.compile(r"^/shorts/[A-Za-z0-9_-]{5,}/?$")
EMBED_OR_LIVE_RE = re.compile(r"^/(embed|live|v)/[A-Za-z0-9_-]{5,}/?$")
REEL_PATH_RE = re.compile(r"^/(reel|reels)/[A-Za-z0-9_-]{4,}/?$")


def _json_cookies_to_netscape(raw_json: str) -> str:
    """Convert browser-exported JSON/JS cookies (list or {cookies: [...]}) into Netscape format."""
    parsed = None
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        parsed = ast.literal_eval(raw_json)

    if isinstance(parsed, dict):
        items = parsed.get("cookies") or parsed.get("data") or []
    elif isinstance(parsed, list):
        items = parsed
    else:
        raise ValueError("Cookies must be a list or object containing cookies.")
    lines = ["# Netscape HTTP Cookie File"]
    for c in items:
        if not isinstance(c, dict):
            continue
        domain = str(c.get("domain") or "").strip()
        name = str(c.get("name") or "").strip()
        value = str(c.get("value") or "")
        if not domain or not name:
            continue
        include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
        path = str(c.get("path") or "/")
        secure = "TRUE" if c.get("secure") else "FALSE"
        expiry = int(float(c.get("expirationDate") or c.get("expiry") or 0))
        lines.append(f"{domain}\t{include_subdomains}\t{path}\t{secure}\t{expiry}\t{name}\t{value}")
    return "\n".join(lines) + "\n"


def get_cookiefile_path() -> str | None:
    """Return a cookiefile path from YOUTUBE_COOKIES env var or local ./cookies.txt."""
    env_cookies = os.environ.get("YOUTUBE_COOKIES", "").strip()
    if env_cookies:
        content = env_cookies + "\n"
        if env_cookies.startswith(("[", "{")):
            content = _json_cookies_to_netscape(env_cookies)
        cookie_path = Path("/tmp/cookies.txt") if os.name != "nt" else Path(tempfile.gettempdir()) / "cookies.txt"
        cookie_path.parent.mkdir(parents=True, exist_ok=True)
        cookie_path.write_text(content, encoding="utf-8")
        return str(cookie_path)

    local_cookies = BASE_DIR / "cookies.txt"
    if local_cookies.is_file():
        return str(local_cookies)

    return None


def get_ffmpeg_path() -> str:
    """Return a working FFmpeg executable path from PATH or imageio-ffmpeg."""
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    if imageio_ffmpeg is not None:
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.isfile(exe):
            return exe
    raise RuntimeError("FFmpeg binary is not available on this system.")


def cleanup_stale_downloads() -> None:
    """Remove any leftover temporary download directories."""
    TEMP_DOWNLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    for item in TEMP_DOWNLOAD_ROOT.iterdir():
        if item.is_dir():
            shutil.rmtree(item, ignore_errors=True)
        else:
            try:
                item.unlink(missing_ok=True)
            except OSError:
                pass


def validate_url_for_mode(url: str, mode: str) -> tuple[bool, str]:
    """Validate that the URL is syntactically valid and matches the active tab mode."""
    if mode not in VALID_MODES:
        return False, "Unsupported download mode selected."

    cleaned = (url or "").strip()
    if not cleaned:
        return False, "Please paste a video link first."

    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return False, "Invalid URL format."

    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False, "Please enter a valid http:// or https:// URL."

    host = (parsed.hostname or "").lower()
    path = parsed.path or "/"

    if mode == "youtube_video":
        if host in INSTAGRAM_HOSTS:
            return False, "This looks like an Instagram link. Switch to the Instagram Reels tab."
        if host in YOUTUBE_VIDEO_HOSTS and path.startswith("/shorts/"):
            return False, "This is a YouTube Shorts link. Switch to the YouTube Shorts tab."
        if host in YOUTU_BE_HOSTS:
            video_id = path.strip("/").split("/")[0]
            if len(video_id) >= 5:
                return True, ""
            return False, "Please enter a valid youtu.be video link."
        if host in YOUTUBE_VIDEO_HOSTS:
            if path == "/watch":
                qs = parse_qs(parsed.query)
                if qs.get("v", [""])[0].strip():
                    return True, ""
            if EMBED_OR_LIVE_RE.match(path):
                return True, ""
            return (
                False,
                "Please enter a valid YouTube video URL (e.g., https://www.youtube.com/watch?v=... or https://youtu.be/...).",
            )
        return False, "Please enter a valid standard YouTube video URL."

    if mode == "youtube_shorts":
        if host in INSTAGRAM_HOSTS:
            return False, "This looks like an Instagram link. Switch to the Instagram Reels tab."
        if host in YOUTU_BE_HOSTS or (host in YOUTUBE_VIDEO_HOSTS and not path.startswith("/shorts/")):
            return False, "This looks like a standard YouTube video. Switch to the YouTube Video tab."
        if host in YOUTUBE_SHORT_HOSTS and SHORTS_PATH_RE.match(path):
            return True, ""
        return (
            False,
            "Please enter a valid YouTube Shorts URL (e.g., https://www.youtube.com/shorts/...).",
        )

    if mode == "instagram_reels":
        if host in YOUTUBE_VIDEO_HOSTS or host in YOUTU_BE_HOSTS:
            return False, "This looks like a YouTube link. Please select a YouTube tab."
        if host in INSTAGRAM_HOSTS and REEL_PATH_RE.match(path):
            return True, ""
        return (
            False,
            "Please enter a valid public Instagram Reels URL (e.g., https://www.instagram.com/reel/...).",
        )

    return False, "Invalid mode."


def is_valid_format_for_mode(mode: str, format_id: str) -> bool:
    return any(fmt["id"] == format_id for fmt in MODE_FORMATS.get(mode, []))


def format_duration(seconds: int | float | None) -> str:
    if seconds is None:
        return "--:--"
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _sanitize_filename(name: str, ext: str) -> str:
    clean = re.sub(r"[^\w\s.-]", "", name or "linkmaster_media", flags=re.ASCII)
    clean = re.sub(r"\s+", "_", clean).strip("._")
    if not clean:
        clean = "linkmaster_media"
    return f"{clean[:80]}.{ext}"


def fetch_media_info(url: str, mode: str) -> dict:
    """Fetch title, thumbnail, duration, and tab-specific format options using yt-dlp."""
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "extract_flat": False,
        "socket_timeout": 15,
    }
    cookiefile = get_cookiefile_path()
    if cookiefile:
        ydl_opts["cookiefile"] = cookiefile
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if not info:
        raise ValueError("Unable to extract video metadata from the provided URL.")

    title = info.get("title") or "Untitled Video"
    thumbnail = info.get("thumbnail") or ""
    duration_raw = info.get("duration")
    uploader = info.get("uploader") or info.get("channel") or ""

    return {
        "title": title,
        "thumbnail": thumbnail,
        "duration": format_duration(duration_raw),
        "duration_seconds": duration_raw,
        "uploader": uploader,
        "mode": mode,
        "formats": MODE_FORMATS[mode],
    }


def _build_download_ydl_opts(job_dir: Path, format_id: str, ffmpeg_path: str) -> tuple[dict, str, str]:
    outtmpl = str(job_dir / "media_output.%(ext)s")
    base_opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "ffmpeg_location": ffmpeg_path,
        "outtmpl": outtmpl,
        "restrictfilenames": True,
        "socket_timeout": 20,
    }
    cookiefile = get_cookiefile_path()
    if cookiefile:
        base_opts["cookiefile"] = cookiefile

    if format_id == "mp4_1080":
        base_opts["format"] = (
            "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"
        )
        base_opts["merge_output_format"] = "mp4"
        return base_opts, "mp4", "video/mp4"

    if format_id == "mp4_720":
        base_opts["format"] = (
            "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
        )
        base_opts["merge_output_format"] = "mp4"
        return base_opts, "mp4", "video/mp4"

    if format_id == "mp4_360":
        base_opts["format"] = (
            "bestvideo[height<=360][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=360]+bestaudio/best[height<=360]/best"
        )
        base_opts["merge_output_format"] = "mp4"
        return base_opts, "mp4", "video/mp4"

    if format_id == "mp4_best":
        base_opts["format"] = (
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
        )
        base_opts["merge_output_format"] = "mp4"
        return base_opts, "mp4", "video/mp4"

    if format_id == "mp3_audio":
        base_opts["format"] = "bestaudio/best"
        base_opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ]
        return base_opts, "mp3", "audio/mpeg"

    raise ValueError(f"Unsupported format: {format_id}")


def download_to_temp(url: str, mode: str, format_id: str, title_hint: str = "") -> tuple[str, str, str, str]:
    """Download and merge/transcode media into an isolated temporary folder.

    Returns (job_dir_path, file_path, download_filename, mimetype).
    """
    if not is_valid_format_for_mode(mode, format_id):
        raise ValueError("Selected format is not valid for this tab.")

    ffmpeg_path = get_ffmpeg_path()
    TEMP_DOWNLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    job_dir = TEMP_DOWNLOAD_ROOT / uuid.uuid4().hex
    job_dir.mkdir(parents=True, exist_ok=True)

    try:
        ydl_opts, expected_ext, mimetype = _build_download_ydl_opts(job_dir, format_id, ffmpeg_path)
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)

        resolved_title = (info or {}).get("title") or title_hint or "linkmaster_media"
        download_filename = _sanitize_filename(resolved_title, expected_ext)

        candidates = sorted(
            [p for p in job_dir.iterdir() if p.is_file() and not p.name.endswith((".part", ".ytdl"))],
            key=lambda p: (0 if p.suffix.lower() == f".{expected_ext}" else 1, -p.stat().st_size),
        )
        if not candidates:
            raise RuntimeError("Download finished but no output media file was produced.")

        output_file = candidates[0]
        return str(job_dir), str(output_file), download_filename, mimetype
    except Exception:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
