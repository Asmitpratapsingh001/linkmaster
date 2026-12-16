"""Automated tests for LinkMaster validation, anti-bypass ad gate, and temp cleanup."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

import app as linkmaster_app
from services.media import _parse_cookies_to_netscape, get_ffmpeg_path, normalize_url_for_mode, validate_url_for_mode
from services.tokens import DownloadTokenStore


@pytest.fixture()
def client():
    linkmaster_app.app.config["TESTING"] = True
    with linkmaster_app.app.test_client() as test_client:
        yield test_client


def test_ffmpeg_binary_available():
    ffmpeg_path = get_ffmpeg_path()
    result = subprocess.run([ffmpeg_path, "-version"], capture_output=True, text=True, check=True)
    assert "ffmpeg version" in result.stdout.lower()


def test_url_validation_per_tab():
    assert validate_url_for_mode("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube_video")[0]
    assert validate_url_for_mode("https://youtu.be/dQw4w9WgXcQ", "youtube_video")[0]
    assert not validate_url_for_mode("https://www.youtube.com/shorts/abcdefghijk", "youtube_video")[0]
    assert not validate_url_for_mode("https://www.instagram.com/reel/C123456789/", "youtube_video")[0]

    assert validate_url_for_mode("https://www.youtube.com/shorts/abcdefghijk", "youtube_shorts")[0]
    assert not validate_url_for_mode("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube_shorts")[0]

    assert validate_url_for_mode("https://www.instagram.com/reel/C123456789/", "instagram_reels")[0]
    assert validate_url_for_mode("https://instagram.com/reels/C123456789/", "instagram_reels")[0]
    assert not validate_url_for_mode("https://www.youtube.com/shorts/abcdefghijk", "instagram_reels")[0]


def test_health_endpoint(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "ok"
    assert data["ffmpeg"] is True


def test_ad_gate_blocks_early_download_and_cleans_up_temp_files(client, tmp_path: Path):
    fake_clock = [1000.0]

    with patch("services.tokens.time.monotonic", side_effect=lambda: fake_clock[0]):
        store = DownloadTokenStore(wait_seconds=10.0, ttl_seconds=120.0)
        with patch.object(linkmaster_app, "token_store", store):
            init_resp = client.post(
                "/api/download/init",
                json={
                    "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    "mode": "youtube_video",
                    "format_id": "mp4_1080",
                    "title": "Sample Video",
                },
            )
            assert init_resp.status_code == 200
            token = init_resp.get_json()["token"]

            # Attempt bypass at t+5s (must fail with 403)
            fake_clock[0] = 1005.0
            early_prepare = client.post("/api/download/prepare", json={"token": token})
            assert early_prepare.status_code == 403

            early_download = client.get(f"/api/download?token={token}")
            assert early_download.status_code == 403

            # Advance past 10s countdown
            fake_clock[0] = 1010.5
            job_dir = tmp_path / "job1"
            job_dir.mkdir()
            media_file = job_dir / "Sample_Video.mp4"
            media_file.write_bytes(b"FAKE_MP4_STREAM_PAYLOAD")

            with patch.object(
                linkmaster_app,
                "download_to_temp",
                return_value=(str(job_dir), str(media_file), "Sample_Video.mp4", "video/mp4"),
            ):
                prep_resp = client.post("/api/download/prepare", json={"token": token})
                assert prep_resp.status_code == 202
                job_id = prep_resp.get_json()["job_id"]

                for _ in range(20):
                    status_resp = client.get(f"/api/download/status/{job_id}")
                    assert status_resp.status_code == 200
                    status_data = status_resp.get_json()
                    if status_data["status"] == "ready":
                        break
                assert status_data["ready"] is True

                dl_resp = client.get(f"/api/download?token={token}")
                assert dl_resp.status_code == 200
                assert dl_resp.data == b"FAKE_MP4_STREAM_PAYLOAD"
                assert "attachment" in dl_resp.headers.get("Content-Disposition", "")

                # Temp directory must be deleted immediately after streaming
                assert not job_dir.exists()


def test_cookie_parser_handles_json_js_and_collapsed_netscape():
    import base64

    # JSON array
    netscape = _parse_cookies_to_netscape(
        '[{"domain": ".youtube.com", "name": "SID", "value": "abc123", "secure": true, "httpOnly": true, "expirationDate": 1800000000}]'
    )
    assert "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1800000000\tSID\tabc123" in netscape

    # JS / single-quoted with lowercase booleans and unquoted keys
    js_netscape = _parse_cookies_to_netscape(
        "[{domain: '.youtube.com', name: 'SAPISID', value: 'xyz', secure: false, expirationDate: 1800000000}]"
    )
    assert ".youtube.com\tTRUE\t/\tFALSE\t1800000000\tSAPISID\txyz" in js_netscape

    # Collapsed-newline Netscape string preserving #HttpOnly_ prefixes
    collapsed = (
        "# Netscape HTTP Cookie File "
        "#HttpOnly_.youtube.com TRUE / TRUE 1800000000 __Secure-1PSID secret_val "
        ".youtube.com TRUE / FALSE 1800000000 PREF tz=UTC"
    )
    restored = _parse_cookies_to_netscape(collapsed)
    assert "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1800000000\t__Secure-1PSID\tsecret_val" in restored
    assert ".youtube.com\tTRUE\t/\tFALSE\t1800000000\tPREF\ttz=UTC" in restored

    # Base64-encoded Netscape cookies
    raw_netscape = "# Netscape HTTP Cookie File\n#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1800000000\tLOGIN_INFO\ttok123\n"
    b64_payload = base64.b64encode(raw_netscape.encode("utf-8")).decode("ascii")
    assert _parse_cookies_to_netscape(b64_payload) == raw_netscape

    # Malformed JSON/JS raises clear ValueError instead of SyntaxError
    with pytest.raises(ValueError, match="YOUTUBE_COOKIES"):
        _parse_cookies_to_netscape("[invalid truncated cookie payload")


def test_pwa_manifest_sw_and_icons(client):
    manifest_resp = client.get("/manifest.json")
    assert manifest_resp.status_code == 200
    manifest_data = manifest_resp.get_json()
    assert manifest_data["short_name"] == "LinkMaster"
    assert manifest_data["display"] == "standalone"
    assert manifest_data["background_color"] == "#0f172a"
    assert manifest_data["theme_color"] == "#2563eb"

    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert "javascript" in sw_resp.content_type
    assert b"/api/" in sw_resp.data

    icon_192 = client.get("/static/icons/icon-192.png")
    assert icon_192.status_code == 200
    assert icon_192.data.startswith(b"\x89PNG")

    icon_512 = client.get("/static/icons/icon-512.png")
    assert icon_512.status_code == 200
    assert icon_512.data.startswith(b"\x89PNG")


def test_shorts_url_normalization_and_api_json_error_handler(client):
    assert (
        normalize_url_for_mode("https://youtube.com/shorts/aqz-KE-bpKQ/?si=abc123&feature=share", "youtube_shorts")
        == "https://www.youtube.com/shorts/aqz-KE-bpKQ"
    )
    resp = client.post("/api/nonexistent-endpoint")
    assert resp.status_code == 404
    assert resp.is_json
    assert "error" in resp.get_json()
