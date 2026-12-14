# LinkMaster — Project Constitution

## Core Principles
1. **UI & UX:** Keep the UI ultra-simple, clean, mobile-first (verified at `360x800` mobile and `1280x800` desktop viewports), and fast. Avoid visual clutter and multi-card distractions.
2. **Tech Stack:**
   - **Backend:** Python (Flask), `yt-dlp`, and `FFmpeg`.
   - **Frontend:** Clean semantic HTML, modern CSS, and Vanilla JavaScript (no heavy frontend frameworks or build steps).
3. **Repository Hygiene:** Always exclude `.env`, virtual environments (`venv/`), and temporary download folders (`downloads/`, `tmp/`) in `.gitignore`.
4. **Ephemeral Media Storage:** Automatically delete merged temporary video/audio files (and any intermediate streams) on the server immediately after streaming the download to the user, as well as on stale cleanup.

## Architecture Notes
- **Three Modes / Tabs:** YouTube Video, YouTube Shorts, and Instagram Reels — each enforcing tab-specific URL validation, placeholder text, and format options.
- **Mandatory Ad Gate & Anti-Bypass:** Downloads require a short-lived server-issued token created when clicking Download, enforcing a mandatory 10-second countdown window server-side before `/api/download` streams the media file.
- **Ad Integration Slot:** Keep the ad container clearly marked with `<!-- AD_CODE_HERE -->` so third-party ad networks (e.g., Adsterra, Monetag) can be dropped in cleanly.
