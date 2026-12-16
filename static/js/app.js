(() => {
  "use strict";

  const MODE_CONFIG = {
    youtube_video: {
      title: "YouTube Video Downloader",
      subtitle: "Download standard YouTube videos in 1080p MP4, 720p, 360p, or MP3 audio.",
      placeholder: "Paste YouTube video link (e.g., https://www.youtube.com/watch?v=...)",
      validate(rawUrl) {
        let parsed;
        try {
          parsed = new URL(rawUrl);
        } catch {
          return "Please enter a valid http:// or https:// URL.";
        }
        if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
          return "Please enter a valid http:// or https:// URL.";
        }
        const host = parsed.hostname.toLowerCase();
        const path = parsed.pathname || "/";
        if (["instagram.com", "www.instagram.com", "m.instagram.com"].includes(host)) {
          return "This looks like an Instagram link. Switch to the Instagram Reels tab.";
        }
        if (["youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"].includes(host)) {
          if (path.startsWith("/shorts/")) {
            return "This is a YouTube Shorts link. Switch to the YouTube Shorts tab.";
          }
          if (path === "/watch" && (parsed.searchParams.get("v") || "").trim()) {
            return null;
          }
          if (/^\/(embed|live|v)\/[A-Za-z0-9_-]{5,}\/?$/.test(path)) {
            return null;
          }
          return "Please enter a valid YouTube video URL (e.g., https://www.youtube.com/watch?v=...).";
        }
        if (["youtu.be", "www.youtu.be"].includes(host)) {
          const slug = path.replace(/^\/+|\/+$/g, "").split("/")[0];
          if (slug && slug.length >= 5) {
            return null;
          }
          return "Please enter a valid youtu.be video link.";
        }
        return "Please enter a valid standard YouTube video URL.";
      },
    },
    youtube_shorts: {
      title: "YouTube Shorts Downloader",
      subtitle: "Save vertical YouTube Shorts in Best Available MP4 or MP3 audio.",
      placeholder: "Paste YouTube Shorts link (e.g., https://www.youtube.com/shorts/...)",
      validate(rawUrl) {
        let parsed;
        try {
          parsed = new URL(rawUrl);
        } catch {
          return "Please enter a valid http:// or https:// URL.";
        }
        if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
          return "Please enter a valid http:// or https:// URL.";
        }
        const host = parsed.hostname.toLowerCase();
        const path = parsed.pathname || "/";
        if (["instagram.com", "www.instagram.com", "m.instagram.com"].includes(host)) {
          return "This looks like an Instagram link. Switch to the Instagram Reels tab.";
        }
        if (["youtu.be", "www.youtu.be"].includes(host)) {
          return "This looks like a standard YouTube video. Switch to the YouTube Video tab.";
        }
        if (["youtube.com", "www.youtube.com", "m.youtube.com"].includes(host)) {
          if (/^\/shorts\/[A-Za-z0-9_-]{5,}\/?$/.test(path)) {
            return null;
          }
          if (path === "/watch") {
            return "This looks like a standard YouTube video. Switch to the YouTube Video tab.";
          }
        }
        return "Please enter a valid YouTube Shorts URL (e.g., https://www.youtube.com/shorts/...).";
      },
    },
    instagram_reels: {
      title: "Instagram Reels Downloader",
      subtitle: "Download public Instagram Reels in Best Available MP4 or Audio Only (MP3).",
      placeholder: "Paste public Instagram Reels link (e.g., https://www.instagram.com/reel/...)",
      validate(rawUrl) {
        let parsed;
        try {
          parsed = new URL(rawUrl);
        } catch {
          return "Please enter a valid http:// or https:// URL.";
        }
        if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
          return "Please enter a valid http:// or https:// URL.";
        }
        const host = parsed.hostname.toLowerCase();
        const path = parsed.pathname || "/";
        if (["youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"].includes(host)) {
          return "This looks like a YouTube link. Please select a YouTube tab.";
        }
        if (["instagram.com", "www.instagram.com", "m.instagram.com"].includes(host)) {
          if (/^\/(reel|reels)\/[A-Za-z0-9_-]{4,}\/?$/.test(path)) {
            return null;
          }
        }
        return "Please enter a valid public Instagram Reels URL (e.g., https://www.instagram.com/reel/...).";
      },
    },
  };

  let activeMode = "youtube_video";
  let currentVideoUrl = "";
  let currentVideoTitle = "";
  let adTimerId = null;
  let adLocked = false;

  const tabButtons = Array.from(document.querySelectorAll(".tab-btn"));
  const activeTitleEl = document.getElementById("active-title");
  const activeSubtitleEl = document.getElementById("active-subtitle");
  const fetchForm = document.getElementById("fetch-form");
  const urlInput = document.getElementById("url-input");
  const clearBtn = document.getElementById("clear-btn");
  const fetchBtn = document.getElementById("fetch-btn");
  const errorBanner = document.getElementById("error-banner");
  const resultSection = document.getElementById("result-section");
  const mediaThumb = document.getElementById("media-thumb");
  const mediaDuration = document.getElementById("media-duration");
  const mediaTitle = document.getElementById("media-title");
  const mediaUploader = document.getElementById("media-uploader");
  const formatsList = document.getElementById("formats-list");

  const adModal = document.getElementById("ad-modal");
  const adModalTitle = document.getElementById("ad-modal-title");
  const countdownBadge = document.getElementById("countdown-badge");
  const countdownValue = document.getElementById("countdown-value");
  const countdownInline = document.getElementById("countdown-inline");
  const countdownBar = document.getElementById("countdown-bar");
  const adHelperText = document.getElementById("ad-helper-text");
  const adReadyActions = document.getElementById("ad-ready-actions");
  const fallbackDownloadLink = document.getElementById("fallback-download-link");
  const modalCloseBtn = document.getElementById("modal-close-btn");
  const adErrorText = document.getElementById("ad-error-text");

  function showError(msg) {
    errorBanner.textContent = msg;
    errorBanner.hidden = false;
  }

  function clearError() {
    errorBanner.textContent = "";
    errorBanner.hidden = true;
  }

  function setFetchingState(isLoading) {
    fetchBtn.disabled = isLoading;
    fetchBtn.textContent = isLoading ? "Fetching..." : "Get Video";
  }

  async function parseJsonResponse(response) {
    const rawText = await response.text();
    if (!rawText || !rawText.trim()) {
      return {
        _nonJson: true,
        error: `Server returned an empty response (HTTP ${response.status}).`,
      };
    }
    try {
      return JSON.parse(rawText);
    } catch {
      return {
        _nonJson: true,
        error: `Server returned an unexpected response (HTTP ${response.status}).`,
      };
    }
  }

  function switchTab(mode) {
    if (!MODE_CONFIG[mode]) return;
    activeMode = mode;
    const cfg = MODE_CONFIG[mode];

    tabButtons.forEach((btn) => {
      const selected = btn.dataset.mode === mode;
      btn.classList.toggle("is-active", selected);
      btn.setAttribute("aria-selected", selected ? "true" : "false");
    });

    activeTitleEl.textContent = cfg.title;
    activeSubtitleEl.textContent = cfg.subtitle;
    urlInput.placeholder = cfg.placeholder;
    clearError();
    resultSection.hidden = true;
    formatsList.innerHTML = "";
  }

  function renderResult(data) {
    const thumbSrc = data.thumbnail
      ? `/api/thumbnail?url=${encodeURIComponent(data.thumbnail)}`
      : "/api/thumbnail";
    mediaThumb.src = thumbSrc;
    mediaThumb.alt = data.title || "Video thumbnail";
    mediaDuration.textContent = data.duration || "--:--";
    mediaTitle.textContent = data.title || "Untitled Video";
    mediaUploader.textContent = data.uploader ? `By ${data.uploader}` : "";
    mediaUploader.hidden = !data.uploader;

    formatsList.innerHTML = "";
    (data.formats || []).forEach((fmt) => {
      const li = document.createElement("li");
      li.className = "format-item";

      const info = document.createElement("div");
      info.className = "format-info";

      const label = document.createElement("span");
      label.className = "format-label";
      label.textContent = fmt.label;

      const badge = document.createElement("span");
      badge.className = "format-badge";
      badge.textContent = fmt.badge;

      info.append(label, badge);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "download-btn";
      btn.textContent = "Download";
      btn.dataset.formatId = fmt.id;
      btn.addEventListener("click", () => handleDownloadClick(fmt));

      li.append(info, btn);
      formatsList.appendChild(li);
    });

    resultSection.hidden = false;
  }

  async function handleFetchSubmit(event) {
    event.preventDefault();
    clearError();

    const rawUrl = urlInput.value.trim();
    if (!rawUrl) {
      showError("Please paste a video URL first.");
      urlInput.focus();
      return;
    }

    const validationError = MODE_CONFIG[activeMode].validate(rawUrl);
    if (validationError) {
      showError(validationError);
      urlInput.focus();
      return;
    }

    setFetchingState(true);
    resultSection.hidden = true;

    try {
      const response = await fetch("/api/fetch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: rawUrl, mode: activeMode }),
      });
      const data = await parseJsonResponse(response);
      if (!response.ok) {
        showError(data.error || "Unable to fetch video details.");
        return;
      }

      currentVideoUrl = rawUrl;
      currentVideoTitle = data.title || "";
      renderResult(data);
    } catch {
      showError("Network error while fetching video metadata. Please try again.");
    } finally {
      setFetchingState(false);
    }
  }

  function resetAdModal(waitSeconds) {
    if (adTimerId) {
      clearInterval(adTimerId);
      adTimerId = null;
    }
    adLocked = true;
    adModalTitle.textContent = "Preparing Your Download";
    countdownValue.textContent = String(waitSeconds);
    countdownInline.textContent = `${waitSeconds}s`;
    countdownBadge.classList.remove("is-complete");
    countdownBar.style.width = "0%";
    adHelperText.innerHTML = `Your download unlocks automatically in <strong id="countdown-inline">${waitSeconds}s</strong>. Please wait...`;
    adReadyActions.hidden = true;
    adErrorText.hidden = true;
    adErrorText.textContent = "";
    fallbackDownloadLink.href = "#";
  }

  function triggerHiddenDownload(downloadUrl, filename) {
    const link = document.createElement("a");
    link.href = downloadUrl;
    if (filename) {
      link.download = filename;
    }
    link.style.display = "none";
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  async function fetchWithRetry(url, options, maxAttempts = 3) {
    let lastData = null;
    let lastResp = null;

    for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
      try {
        const resp = await fetch(url, options);
        const data = await parseJsonResponse(resp);
        const isTransient = [502, 503, 504].includes(resp.status) || Boolean(data._nonJson);
        if (isTransient && attempt < maxAttempts) {
          await new Promise((resolve) => setTimeout(resolve, 1500));
          continue;
        }
        return { resp, data };
      } catch (err) {
        lastResp = null;
        lastData = { error: err.message || "Network error." };
        if (attempt < maxAttempts) {
          await new Promise((resolve) => setTimeout(resolve, 1500));
          continue;
        }
      }
    }
    return { resp: lastResp, data: lastData || { error: "Network error." } };
  }

  async function finalizeDownload(token) {
    adHelperText.textContent = "Processing media on server. Your download will start automatically...";
    try {
      const { resp, data } = await fetchWithRetry(
        "/api/download/prepare",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ token }),
        },
        3
      );

      if (!resp || !resp.ok) {
        throw new Error(data.error || "Could not start download job.");
      }

      let readyData = data;
      if (data.status !== "ready" || !data.download_url) {
        const jobId = data.job_id;
        if (!jobId) {
          throw new Error(data.error || "Missing download job ID.");
        }
        const pollDeadline = Date.now() + 115000;
        while (Date.now() < pollDeadline) {
          await new Promise((resolve) => setTimeout(resolve, 1500));
          const poll = await fetchWithRetry(`/api/download/status/${encodeURIComponent(jobId)}`, { method: "GET" }, 3);
          if (!poll.resp || !poll.resp.ok) {
            throw new Error(poll.data.error || "Could not check download status.");
          }
          if (poll.data.status === "ready" && poll.data.download_url) {
            readyData = poll.data;
            break;
          }
          if (poll.data.status === "error") {
            throw new Error(poll.data.error || "Failed to prepare download.");
          }
        }
      }

      if (!readyData.download_url) {
        throw new Error("Download preparation timed out. Please try again.");
      }

      adLocked = false;
      adModalTitle.textContent = "Download Ready";
      adHelperText.textContent = "Your file download has started automatically.";
      fallbackDownloadLink.href = readyData.download_url;
      if (readyData.filename) {
        fallbackDownloadLink.download = readyData.filename;
      }
      adReadyActions.hidden = false;
      triggerHiddenDownload(readyData.download_url, readyData.filename);
    } catch (err) {
      adLocked = false;
      adModalTitle.textContent = "Download Error";
      adHelperText.textContent = "We could not complete your download.";
      adErrorText.textContent = err.message || "Unexpected error preparing download.";
      adErrorText.hidden = false;
      adReadyActions.hidden = false;
      fallbackDownloadLink.hidden = true;
    }
  }

  async function handleDownloadClick(fmt) {
    clearError();
    if (!currentVideoUrl) {
      showError("Please fetch a video first.");
      return;
    }

    try {
      const resp = await fetch("/api/download/init", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: currentVideoUrl,
          mode: activeMode,
          format_id: fmt.id,
          title: currentVideoTitle,
        }),
      });
      const data = await parseJsonResponse(resp);
      if (!resp.ok || !data.token) {
        showError(data.error || "Unable to initialize download.");
        return;
      }

      const waitSeconds = Number(data.wait_seconds) || 10;
      fallbackDownloadLink.hidden = false;
      resetAdModal(waitSeconds);
      adModal.hidden = false;

      let remaining = waitSeconds;
      const startTime = Date.now();

      adTimerId = setInterval(() => {
        const elapsed = Math.floor((Date.now() - startTime) / 1000);
        remaining = Math.max(0, waitSeconds - elapsed);
        const progress = Math.min(100, ((waitSeconds - remaining) / waitSeconds) * 100);

        countdownValue.textContent = String(remaining);
        const inlineEl = document.getElementById("countdown-inline");
        if (inlineEl) {
          inlineEl.textContent = `${remaining}s`;
        }
        countdownBar.style.width = `${progress}%`;

        if (remaining <= 0) {
          clearInterval(adTimerId);
          adTimerId = null;
          countdownBadge.classList.add("is-complete");
          countdownBar.style.width = "100%";
          finalizeDownload(data.token);
        }
      }, 250);
    } catch {
      showError("Failed to start download session. Please try again.");
    }
  }

  tabButtons.forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.mode));
  });

  urlInput.addEventListener("input", () => {
    clearBtn.hidden = urlInput.value.length === 0;
    if (!errorBanner.hidden) {
      clearError();
    }
  });

  clearBtn.addEventListener("click", () => {
    urlInput.value = "";
    clearBtn.hidden = true;
    clearError();
    urlInput.focus();
  });

  fetchForm.addEventListener("submit", handleFetchSubmit);

  modalCloseBtn.addEventListener("click", () => {
    if (adLocked) return;
    adModal.hidden = true;
  });

  document.addEventListener("keydown", (event) => {
    if (!adModal.hidden && adLocked && event.key === "Escape") {
      event.preventDefault();
    }
  });

  // PWA Service Worker & Install Prompt
  const installAppBtn = document.getElementById("install-app-btn");
  let deferredInstallPrompt = null;

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    });
  }

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredInstallPrompt = event;
    if (installAppBtn) {
      installAppBtn.hidden = false;
    }
  });

  if (installAppBtn) {
    installAppBtn.addEventListener("click", async () => {
      if (!deferredInstallPrompt) return;
      deferredInstallPrompt.prompt();
      try {
        await deferredInstallPrompt.userChoice;
      } finally {
        deferredInstallPrompt = null;
        installAppBtn.hidden = true;
      }
    });
  }

  window.addEventListener("appinstalled", () => {
    deferredInstallPrompt = null;
    if (installAppBtn) {
      installAppBtn.hidden = true;
    }
  });
})();
