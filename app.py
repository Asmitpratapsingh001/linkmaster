"""LinkMaster Flask web application."""

from __future__ import annotations

import os
import shutil
import threading
import urllib.request
import uuid
from urllib.parse import quote, urlparse

from flask import Flask, Response, jsonify, render_template, request, send_from_directory, stream_with_context
from werkzeug.exceptions import HTTPException

from services.media import (
    cleanup_stale_downloads,
    download_to_temp,
    fetch_media_info,
    get_ffmpeg_path,
    is_valid_format_for_mode,
    validate_url_for_mode,
)
from services.tokens import DownloadTokenStore

app = Flask(__name__)
token_store = DownloadTokenStore()

ALLOWED_THUMBNAIL_SUFFIXES = (
    ".ytimg.com",
    ".ggpht.com",
    ".googleusercontent.com",
    ".cdninstagram.com",
    ".fbcdn.net",
    ".instagram.com",
)

FALLBACK_THUMBNAIL_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 180" fill="none">
  <rect width="320" height="180" rx="12" fill="#18181B"/>
  <circle cx="160" cy="90" r="28" fill="#27272A"/>
  <path d="M153 78L173 90L153 102V78Z" fill="#A1A1AA"/>
</svg>"""


def _is_allowed_thumbnail_host(hostname: str | None) -> bool:
    if not hostname:
        return False
    host = hostname.lower()
    return any(host == suffix.lstrip(".") or host.endswith(suffix) for suffix in ALLOWED_THUMBNAIL_SUFFIXES)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/manifest.json")
def manifest():
    return send_from_directory(
        os.path.join(app.root_path, "static"),
        "manifest.json",
        mimetype="application/manifest+json",
    )


@app.route("/sw.js")
def service_worker():
    response = send_from_directory(
        os.path.join(app.root_path, "static"),
        "sw.js",
        mimetype="application/javascript",
    )
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.route("/api/health", methods=["GET"])
def health():
    try:
        ffmpeg_path = get_ffmpeg_path()
        ffmpeg_ok = True
    except RuntimeError:
        ffmpeg_path = None
        ffmpeg_ok = False
    return jsonify({"status": "ok", "ffmpeg": ffmpeg_ok, "ffmpeg_path": ffmpeg_path})


@app.route("/api/thumbnail", methods=["GET"])
def thumbnail_proxy():
    """Proxy external video thumbnails safely so hotlink restrictions never break UI or log console errors."""
    raw_url = (request.args.get("url") or "").strip()
    if not raw_url:
        return Response(FALLBACK_THUMBNAIL_SVG, mimetype="image/svg+xml")

    parsed = urlparse(raw_url)
    if parsed.scheme not in ("http", "https") or not _is_allowed_thumbnail_host(parsed.hostname):
        return Response(FALLBACK_THUMBNAIL_SVG, mimetype="image/svg+xml")

    req = urllib.request.Request(
        raw_url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
    )
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            content_type = resp.headers.get("Content-Type", "image/jpeg")
            if not content_type.startswith("image/"):
                return Response(FALLBACK_THUMBNAIL_SVG, mimetype="image/svg+xml")
            data = resp.read(5 * 1024 * 1024)
            return Response(data, mimetype=content_type, headers={"Cache-Control": "public, max-age=300"})
    except Exception:
        return Response(FALLBACK_THUMBNAIL_SVG, mimetype="image/svg+xml")


@app.route("/api/fetch", methods=["POST"])
def api_fetch():
    payload = request.get_json(silent=True) or {}
    url = (payload.get("url") or "").strip()
    mode = (payload.get("mode") or "").strip()

    valid, error_msg = validate_url_for_mode(url, mode)
    if not valid:
        return jsonify({"error": error_msg}), 400

    try:
        metadata = fetch_media_info(url, mode)
        return jsonify(metadata), 200
    except Exception as exc:
        msg = str(exc).strip() or "Failed to fetch video details. Make sure the link is public and valid."
        if "Private video" in msg or "login" in msg.lower():
            msg = "This video appears to be private or requires login."
        elif "Video unavailable" in msg:
            msg = "This video is unavailable."
        return jsonify({"error": msg}), 422


@app.route("/api/download/init", methods=["POST"])
def api_download_init():
    """Issue a short-lived token locked for 10 seconds to enforce the unskippable ad gate."""
    payload = request.get_json(silent=True) or {}
    url = (payload.get("url") or "").strip()
    mode = (payload.get("mode") or "").strip()
    format_id = (payload.get("format_id") or "").strip()
    title = (payload.get("title") or "").strip()

    valid, error_msg = validate_url_for_mode(url, mode)
    if not valid:
        return jsonify({"error": error_msg}), 400

    if not is_valid_format_for_mode(mode, format_id):
        return jsonify({"error": "Invalid format selected for this tab."}), 400

    issued = token_store.issue(url=url, mode=mode, format_id=format_id, title=title)
    return jsonify(issued), 200


def _run_prepare_job(entry) -> None:
    """Background worker that downloads/merges media for an unlocked download token."""
    try:
        job_dir, file_path, filename, mimetype = download_to_temp(
            url=entry.url,
            mode=entry.mode,
            format_id=entry.format_id,
            title_hint=entry.title,
        )
        with entry.lock:
            entry.prepared_dir = job_dir
            entry.prepared_file = file_path
            entry.prepared_filename = filename
            entry.prepared_mimetype = mimetype
            entry.job_status = "ready"
            entry.job_error = None
    except Exception as exc:
        with entry.lock:
            entry.job_status = "error"
            entry.job_error = str(exc).strip() or "Failed to prepare download."


@app.route("/api/download/prepare", methods=["POST"])
def api_download_prepare():
    """Start async media preparation ONLY after the 10-second ad gate has elapsed."""
    payload = request.get_json(silent=True) or {}
    token = (payload.get("token") or "").strip()

    ok, entry, err_payload, status_code = token_store.check_unlocked(token)
    if not ok or entry is None:
        return jsonify(err_payload), status_code

    with entry.lock:
        if entry.prepared_file and os.path.isfile(entry.prepared_file):
            if not entry.job_id:
                entry.job_id = uuid.uuid4().hex
            entry.job_status = "ready"
            return jsonify(
                {
                    "job_id": entry.job_id,
                    "status": "ready",
                    "ready": True,
                    "download_url": f"/api/download?token={quote(token)}",
                    "filename": entry.prepared_filename,
                }
            ), 200

        if entry.job_status == "processing" and entry.job_id:
            return jsonify({"job_id": entry.job_id, "status": "processing"}), 202

        entry.job_id = uuid.uuid4().hex
        entry.job_status = "processing"
        entry.job_error = None
        job_id = entry.job_id

    worker = threading.Thread(target=_run_prepare_job, args=(entry,), daemon=True)
    worker.start()
    return jsonify({"job_id": job_id, "status": "processing"}), 202


@app.route("/api/download/status/<job_id>", methods=["GET"])
def api_download_status(job_id: str):
    """Poll background preparation job status."""
    entry = token_store.get_by_job_id(job_id)
    if entry is None:
        return jsonify({"status": "error", "error": "Download job expired or not found."}), 404

    with entry.lock:
        if entry.job_status == "ready" and entry.prepared_file and os.path.isfile(entry.prepared_file):
            return jsonify(
                {
                    "job_id": job_id,
                    "status": "ready",
                    "ready": True,
                    "download_url": f"/api/download?token={quote(entry.token)}",
                    "filename": entry.prepared_filename,
                }
            ), 200
        if entry.job_status == "error":
            return jsonify({"job_id": job_id, "status": "error", "error": entry.job_error or "Preparation failed."}), 200
        return jsonify({"job_id": job_id, "status": "processing"}), 200


@app.route("/api/download", methods=["GET"])
def api_download():
    """Stream the prepared media file after verifying the 10s ad gate, then immediately delete temp files."""
    token = (request.args.get("token") or "").strip()
    ok, entry, err_payload, status_code = token_store.check_unlocked(token)
    if not ok or entry is None:
        return jsonify(err_payload), status_code

    with entry.lock:
        if entry.uses >= token_store.max_uses:
            return jsonify({"error": "Download token has already been used."}), 403

        if entry.prepared_file and os.path.isfile(entry.prepared_file):
            job_dir = entry.prepared_dir
            file_path = entry.prepared_file
            filename = entry.prepared_filename or "linkmaster_media.mp4"
            mimetype = entry.prepared_mimetype or "application/octet-stream"
            entry.prepared_dir = None
            entry.prepared_file = None
        else:
            try:
                job_dir, file_path, filename, mimetype = download_to_temp(
                    url=entry.url,
                    mode=entry.mode,
                    format_id=entry.format_id,
                    title_hint=entry.title,
                )
            except Exception as exc:
                return jsonify({"error": f"Failed to process media: {exc}"}), 500

        entry.uses += 1

    file_size = os.path.getsize(file_path)

    def stream_and_cleanup():
        try:
            with open(file_path, "rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    yield chunk
        finally:
            if job_dir:
                shutil.rmtree(job_dir, ignore_errors=True)

    encoded_name = quote(filename)
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"; filename*=UTF-8\'\'{encoded_name}',
        "Content-Length": str(file_size),
        "Cache-Control": "no-store",
    }
    return Response(stream_with_context(stream_and_cleanup()), mimetype=mimetype, headers=headers)


@app.errorhandler(Exception)
def handle_api_exception(exc: Exception):
    """Ensure /api/* routes always return a valid JSON error body instead of HTML or empty responses."""
    if request.path.startswith("/api/"):
        if isinstance(exc, HTTPException):
            return jsonify({"error": exc.description or exc.name}), exc.code or 500
        return jsonify({"error": str(exc).strip() or "Internal server error."}), 500
    if isinstance(exc, HTTPException):
        return exc
    return Response("Internal Server Error", status=500)


cleanup_stale_downloads()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
