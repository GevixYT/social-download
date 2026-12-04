"use strict";
const $ = id => document.getElementById(id);
const controls = {
  resolution: "resolution", container: "container", codec: "codec", audio_format: "audio-format",
  audio_quality: "audio-quality", subtitles: "subtitles", subtitle_langs: "subtitle-langs",
  thumbnail: "thumbnail-option", metadata: "metadata", playlist: "playlist", playlist_limit: "playlist-limit",
  cookie_source: "cookie-source", cookie_file: "cookie-file", download_dir: "download-dir"
};
const state = {
  port: null, pending: new Map(), nextId: 0, connected: false,
  mode: "video", defaultMode: "video", media: null, jobs: new Map(),
  analyzed: null, analysis: null, previewRevision: 0, initialized: false, reconnectTimer: null,
  videoUrl: "", submitting: false, nativeVersion: "",
};
const SOURCE_HINT = "Analyze is optional. You can start the download right away.";
let toastTimer;

function showError(message, reconnect = false) {
  $("alert-text").textContent = message;
  $("alert").hidden = false;
  $("retry").hidden = !reconnect;
}
function toast(message) {
  $("toast").textContent = message;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 3800);
}
function connection(ready, label) {
  state.connected = ready;
  $("connection").className = `connection ${ready ? "ready" : "offline"}`;
  $("connection").querySelector("span").textContent = label || (ready ? "Ready" : "Disconnected");
}

function connect() {
  if (state.port) return;
  const port = chrome.runtime.connect({ name: "yt-local-ui" });
  state.port = port;
  port.onMessage.addListener(message => {
    if (message.event === "source") {
      if (message.data?.url && !(message.initial && $("url").value.trim()) && $("url").value !== message.data.url) {
        $("url").value = message.data.url;
        resetAnalysis();
      }
      return;
    }
    if (message.event === "job") { updateJob(message.data); return; }
    if (message.event === "state") {
      setJobs(message.data?.jobs || []);
      if (!state.initialized && message.data?.settings) applySettings(message.data.settings);
      return;
    }
    if (message.event === "disconnected") {
      connection(false);
      showError(message.error || "The local helper disconnected.", true);
      return;
    }
    const request = state.pending.get(message.id);
    if (!request) return;
    state.pending.delete(message.id);
    if (message.ok) request.resolve(message.result);
    else request.reject(new Error(message.error || "The operation failed."));
  });
  port.onDisconnect.addListener(() => {
    void chrome.runtime.lastError;
    if (state.port !== port) return;
    state.port = null;
    connection(false, "Reconnecting…");
    for (const request of state.pending.values()) request.reject(new Error("The page is reconnecting to the local helper. Try again in a moment."));
    state.pending.clear();
    clearTimeout(state.reconnectTimer);
    state.reconnectTimer = setTimeout(initialize, 1500);
  });
}

function rpc(action, payload = {}) {
  connect();
  return new Promise((resolve, reject) => {
    const id = `ui-${++state.nextId}`;
    state.pending.set(id, { resolve, reject });
    try { state.port.postMessage({ id, action, payload }); }
    catch (error) { state.pending.delete(id); reject(error); }
  });
}

function toolStatus(name, value) {
  const available = typeof value === "object" && value !== null ? !!value.available : !!value;
  const version = typeof value === "object" && value !== null ? (value.version || (available ? "Available" : "Not found")) : (value || "Not found");
  $(`${name}-dot`).className = available ? "ready" : "missing";
  $(`${name}-version`).textContent = String(version);
  $(`${name}-version`).title = typeof value === "object" && value !== null ? (value.path || String(version)) : String(version);
}

async function initialize() {
  $("connection").querySelector("span").textContent = "Connecting…";
  try {
    const info = await rpc("hello");
    state.nativeVersion = info.version || "";
    connection(true);
    $("alert").hidden = true;
    toolStatus("ytdlp", info.ytdlp);
    toolStatus("gallerydl", info.gallerydl);
    toolStatus("ffmpeg", info.ffmpeg);
    toolStatus("node", info.node);
    if (!state.initialized) {
      applySettings({ download_dir: info.download_dir, ...(info.settings || {}) });
      state.initialized = true;
    }
    setJobs(info.jobs || []);
  } catch (error) {
    connection(false);
    showError(error.message, true);
  }
}

function readOptions() {
  const options = { mode: state.mode };
  for (const [key, id] of Object.entries(controls)) {
    const element = $(id);
    options[key] = element.type === "checkbox" ? element.checked : element.value.trim();
  }
  options.playlist_limit = Number(options.playlist_limit) || 50;
  return options;
}

function applySettings(settings) {
  for (const [key, id] of Object.entries(controls)) {
    if (settings[key] === undefined || settings[key] === null) continue;
    const element = $(id);
    if (element.type === "checkbox") element.checked = !!settings[key];
    else if (element.tagName !== "SELECT" || [...element.options].some(option => option.value === String(settings[key]))) element.value = String(settings[key]);
  }
  if (["video", "audio"].includes(settings.mode)) state.defaultMode = settings.mode;
  setMode(isOtherPlatform() ? state.mode : state.defaultMode);
  updateFolder();
  updateCookies();
  updateFormatHint();
}

function updateFolder() {
  const folder = $("download-dir").value.trim();
  $("destination").textContent = folder || "Downloads folder";
  $("destination").title = folder || "Downloads folder";
}

function supportsOriginalPost(media = state.media) {
  return media?.platform === "instagram" || media?.platform === "tiktok";
}

function isOtherPlatform(media = state.media) {
  return !!media && media.platform !== "youtube";
}

function setMode(requestedMode) {
  const canSavePost = supportsOriginalPost();
  const postOnly = ["photo", "share"].includes(state.media?.kind);
  let mode = requestedMode;
  if (postOnly) mode = "post";
  else if (mode === "post" && !canSavePost) mode = state.defaultMode;
  const postMode = mode === "post";
  if ((state.mode === "post") !== postMode) resetPreview();
  state.mode = mode;
  for (const value of ["video", "audio", "post"]) {
    const button = $(`${value}-mode`);
    button.classList.toggle("active", mode === value);
    button.setAttribute("aria-pressed", String(mode === value));
    button.hidden = value === "post" ? !canSavePost : postOnly;
  }
  $("video-options").hidden = mode !== "video";
  $("audio-options").hidden = mode !== "audio";
  document.querySelector(".codec-field").hidden = mode !== "video";
  document.querySelector(".advanced").hidden = postMode;
  document.querySelector(".clip-section").hidden = postMode;
  for (const option of document.querySelectorAll(".playlist-option")) option.hidden = isOtherPlatform();
  $("preferences-note").textContent = postMode
    ? "Folder and cookie settings carry over to your next download."
    : "Format, folder and cookie settings carry over to your next download. The clip range applies to this video only.";
  if (postMode) clearTrim();
  else updateTrim();
}

function updateFormatHint() {
  if (state.mode === "post") {
    $("format-hint").textContent = "Saves the photos and videos from the post in their original formats.";
    return;
  }
  if (state.mode === "audio") {
    const format = $("audio-format").value;
    const lossless = ["wav", "flac"].includes(format);
    const highestBitrate = $("audio-quality").querySelector('option[value="320"]');
    highestBitrate.disabled = format === "opus";
    if (format === "opus" && $("audio-quality").value === "320") $("audio-quality").value = "256";
    $("audio-quality").disabled = lossless || format === "best";
    $("format-hint").textContent = lossless ? "WAV and FLAC produce larger files with the same source quality." : format === "best" ? (readClip().active ? "Keeps the original audio format. Trimming requires re-encoding." : "Keeps the original audio stream without re-encoding.") : "Audio is extracted and converted on your PC. Quality depends on the source.";
    return;
  }
  const container = $("container").value;
  const h264 = $("codec").value === "h264";
  if (container === "webm" && h264) $("format-hint").textContent = "WebM requires VP8, VP9 or AV1. Choose MP4 or MKV to use H.264.";
  else if (h264) $("format-hint").textContent = "H.264 works with more devices. Some resolutions may require another codec.";
  else if (container === "mp4") $("format-hint").textContent = "MP4 can contain AV1 or VP9 video. Choose H.264 for broader device compatibility.";
  else $("format-hint").textContent = "Downloads the best available quality up to the selected resolution.";
}

function updateCookies() {
  const source = $("cookie-source").value;
  const site = SOURCE_NAMES[state.media?.platform];
  $("cookie-file-field").hidden = source !== "file";
  $("access-heading").textContent = site ? `${site} access` : "Access";
  const hints = {
    none: isOtherPlatform() ? `If ${site} requires sign-in, use cookies from the browser where you can view the content.` : "For public content, try without cookies.",
    file: "Choose a Netscape-format cookies.txt file or paste its full path.",
    firefox: `Uses the default Firefox profile. Sign in ${site ? `to ${site}` : "in Firefox"} first if needed.`,
    chrome: "If Chrome blocks access to its cookies, try Firefox or a cookies.txt file.",
    edge: "If Edge blocks access to its cookies, try Firefox or a cookies.txt file.",
  };
  $("cookie-hint").textContent = hints[source];
}

function resetAnalysis() {
  const url = $("url").value.trim();
  resetPreview();
  if (state.videoUrl !== url) {
    state.videoUrl = url;
    state.media = parseMediaUrl(url);
    clearTrim();
    setMode(isOtherPlatform() ? state.media.defaultMode : state.defaultMode);
  }
  updateCookies();
  updateTrim();
}

function resetPreview() {
  cancelActiveAnalysis();
  state.previewRevision++;
  state.analyzed = null;
  $("preview").hidden = true;
  $("source-hint").textContent = SOURCE_HINT;
  setAnalysisAccessNote();
}

function setAnalysisAccessNote(note) {
  const status = $("analysis-access-note");
  status.textContent = typeof note === "string" ? note.trim() : "";
  status.hidden = !status.textContent;
}

function resetAccessPreview() {
  resetPreview();
  updateTrim();
}

function setAnalyzeBusy(busy) {
  $("analyze").disabled = busy;
  $("analyze").textContent = busy ? "Analyzing…" : "Analyze";
}

function supportsAnalysisCancellation() {
  const [major = 0, minor = 0, patch = 0] = state.nativeVersion.split(".").map(Number);
  return major > 1 || major === 1 && (minor > 4 || minor === 4 && patch >= 1);
}

function cancelActiveAnalysis() {
  const analysis = state.analysis;
  if (!analysis || !supportsAnalysisCancellation()) return;
  state.analysis = null;
  setAnalyzeBusy(false);
  rpc("cancel_analysis", { analysis_id: analysis.id }).catch(() => {});
}

function newAnalysisId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return [...bytes].map(byte => byte.toString(16).padStart(2, "0")).join("");
}

// Clip values belong to a single job, never to remembered preferences.
function parseTimestamp(raw) {
  if (typeof raw !== "string" || raw.length > 32) throw new Error("Enter the clip time in seconds, MM:SS or HH:MM:SS.");
  const value = raw.trim().replace(",", ".");
  if (!value) return null;
  if (!/^\d+(?::\d{1,2}){0,2}(?:\.\d{1,3})?$/.test(value)) throw new Error("Invalid time. Enter a value such as 90, 01:30 or 00:01:30.");
  const parts = value.split(":").map(Number);
  if (parts.slice(1).some(part => part >= 60)) throw new Error("The minute and second values after a colon must be below 60.");
  const seconds = parts.reduce((total, part) => total * 60 + part, 0);
  if (seconds > 999999999) throw new Error("The time value is too large.");
  return Math.round(seconds * 1000) / 1000;
}

function clipClock(seconds) {
  const millis = Math.round(Math.max(0, seconds) * 1000);
  const whole = Math.floor(millis / 1000);
  const hours = Math.floor(whole / 3600), minutes = Math.floor(whole % 3600 / 60), rest = whole % 60;
  const fraction = millis % 1000 ? `.${String(millis % 1000).padStart(3, "0").replace(/0+$/, "")}` : "";
  return `${hours ? `${hours}:${String(minutes).padStart(2, "0")}` : String(minutes).padStart(2, "0")}:${String(rest).padStart(2, "0")}${fraction}`;
}

function readClip() {
  const values = { clip_start: $("trim-start").value.trim(), clip_end: $("trim-end").value.trim() };
  const result = { values, active: !!(values.clip_start || values.clip_end), start: null, end: null, error: "", invalid: [] };
  for (const [key, id] of [["clip_start", "trim-start"], ["clip_end", "trim-end"]]) {
    try { result[key === "clip_start" ? "start" : "end"] = parseTimestamp(values[key]); }
    catch (error) { result.error ||= error.message; result.invalid.push(id); }
  }
  if (!result.error && result.end !== null && result.end <= (result.start || 0)) {
    result.error = "The end time must be after the start time.";
    result.invalid.push("trim-end");
  }
  const total = Number(state.analyzed?.duration);
  if (!result.error && result.active && Number.isFinite(total) && total > 0 && (result.start || 0) >= total) {
    result.error = "The clip must start before the video ends.";
    result.invalid.push("trim-start");
  }
  return result;
}

function updateTrim() {
  const clip = readClip();
  $("audio-format").querySelector('option[value="best"]').textContent = clip.active ? "Original format" : "Original · no conversion";
  updateFormatHint();
  const section = document.querySelector(".clip-section");
  section.classList.toggle("has-range", clip.active);
  section.classList.toggle("has-error", !!clip.error);
  $("clear-trim").hidden = !clip.active;
  for (const id of ["trim-start", "trim-end"]) $(id).setAttribute("aria-invalid", String(clip.invalid.includes(id)));
  $("trim-error").textContent = clip.error;
  $("trim-error").hidden = !clip.error;
  $("download-button").disabled = !!clip.error || state.submitting;
  if (!clip.active) {
    $("trim-hint").textContent = "Leave both fields blank to download the full video.";
    return;
  }
  if (clip.error) { $("trim-hint").textContent = "Fix the clip range to start the download."; return; }
  const sourceDuration = Number(state.analyzed?.duration);
  const knownDuration = Number.isFinite(sourceDuration) && sourceDuration > 0;
  const end = knownDuration ? Math.min(clip.end ?? sourceDuration, sourceDuration) : clip.end;
  let hint = `Clip: ${clipClock(clip.start || 0)} → ${end === null ? "end of video" : clipClock(end)}`;
  if (end !== null) hint += ` · duration ${clipClock(end - (clip.start || 0))}`;
  hint += ".";
  hint += " The clip is re-encoded to match the selected times.";
  if (!isOtherPlatform() && $("playlist").checked) hint += " The same range applies to every video in the playlist.";
  $("trim-hint").textContent = hint;
}

function clearTrim() {
  $("trim-start").value = "";
  $("trim-end").value = "";
  updateTrim();
}

function nativeSupports(minor) {
  const parts = state.nativeVersion.split(".").map(Number);
  return parts[0] > 1 || parts[0] === 1 && parts[1] >= minor;
}

function requireNativeSupport(media, options) {
  if (["vimeo", "reddit", "x"].includes(media?.platform) && !nativeSupports(4)) {
    throw new Error(`Run install.cmd, reload the extension at chrome://extensions and reopen the panel to use ${SOURCE_NAMES[media.platform]}.`);
  }
  if (supportsOriginalPost(media) && !nativeSupports(2)) {
    throw new Error("Run install.cmd, reload the extension at chrome://extensions and reopen the panel to use Instagram and TikTok.");
  }
  if ((options.clip_start || options.clip_end) && !nativeSupports(1)) {
    throw new Error("Reload the extension at chrome://extensions and reopen the panel to enable video clips.");
  }
}

function validatedSource() {
  const media = parseMediaUrl($("url").value);
  if (!media) throw new Error("Enter a link to a video, post or playlist from a supported site.");
  return media;
}

function duration(seconds) {
  if (seconds == null || !Number.isFinite(Number(seconds))) return "";
  const total = Math.max(0, Math.floor(Number(seconds)));
  const hours = Math.floor(total / 3600), minutes = Math.floor(total % 3600 / 60), rest = total % 60;
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${String(rest).padStart(2, "0")}` : `${minutes}:${String(rest).padStart(2, "0")}`;
}

async function analyze() {
  if (state.analysis) return;
  let analysis;
  try {
    const media = validatedSource();
    const options = readOptions();
    const postMode = options.mode === "post";
    requireNativeSupport(media, options);
    resetAccessPreview();
    analysis = { id: newAnalysisId(), revision: state.previewRevision };
    state.analysis = analysis;
    setAnalyzeBusy(true);
    $("source-hint").textContent = postMode ? "Checking the files in this post…" : "Checking available formats…";
    const result = await rpc("analyze", { analysis_id: analysis.id, url: media.url, mode: options.mode, cookie_source: options.cookie_source, cookie_file: options.cookie_file });
    if (state.analysis !== analysis || analysis.revision !== state.previewRevision) return;
    state.analyzed = result;
    updateTrim();
    const site = SOURCE_NAMES[media.platform];
    $("video-title").textContent = result.title || `${postMode ? "Post" : "Video"} ${site}`;
    $("video-meta").textContent = [site, result.uploader, result.is_live ? "LIVE" : duration(result.duration)].filter(Boolean).join(" · ");
    const heights = (result.heights || []).map(Number).filter(Number.isFinite);
    const max = Math.max(0, ...heights);
    const mediaCount = result.media_count;
    $("video-formats").textContent = postMode
      ? (Number.isInteger(mediaCount) && mediaCount > 0 ? `${mediaCount} ${mediaCount === 1 ? "original file" : "original files"}` : "Original post")
      : `${(result.formats || []).length} formats${max ? ` · up to ${max}p` : ""}`;
    const thumb = result.thumbnail || "";
    if (/^https:\/\//i.test(thumb)) { $("thumbnail").src = thumb; $("thumbnail").hidden = false; }
    else { $("thumbnail").removeAttribute("src"); $("thumbnail").hidden = true; }
    $("preview").hidden = false;
    $("source-hint").textContent = postMode ? "Post found." : "Media found.";
    setAnalysisAccessNote(result.access_note);
    $("alert").hidden = true;
  } catch (error) {
    if (analysis && (state.analysis !== analysis || analysis.revision !== state.previewRevision)) return;
    showError(error.message, !state.connected);
    $("source-hint").textContent = "Analysis failed. Check the link and cookie settings.";
  }
  finally {
    if (analysis && state.analysis === analysis) {
      state.analysis = null;
      setAnalyzeBusy(false);
    }
  }
}

async function enqueue() {
  const button = $("download-button");
  try {
    const media = validatedSource();
    const preferences = readOptions();
    const { mode, download_dir, cookie_source, cookie_file } = preferences;
    const clip = readClip();
    if (clip.error) { updateTrim(); $(clip.invalid[0] || "trim-start").focus(); return; }
    const options = mode === "post"
      ? { mode, download_dir, cookie_source, cookie_file, playlist: false }
      : { ...preferences, ...clip.values, playlist: !isOtherPlatform(media) && preferences.playlist };
    requireNativeSupport(media, options);
    if (options.mode === "video" && options.container === "webm" && options.codec === "h264") throw new Error("For H.264, choose MP4 or MKV. To keep WebM, choose Best available under Video codec.");
    if (options.cookie_source === "file" && !options.cookie_file) throw new Error("Use Browse to select your cookies.txt file, or enter its full path.");
    if (options.playlist && (options.playlist_limit < 1 || options.playlist_limit > 500)) throw new Error("Set the playlist limit between 1 and 500 videos.");
    cancelActiveAnalysis();
    state.submitting = true;
    button.disabled = true;
    const job = await rpc("enqueue", { url: media.url, ...options });
    if (job) updateJob(job);
    if (mode === "post") {
      rpc("settings", { settings: { download_dir, cookie_source, cookie_file } }).catch(() => {});
    } else {
      state.defaultMode = mode;
      rpc("settings", { settings: preferences }).catch(() => {});
    }
    $("alert").hidden = true;
    toast("Download added to queue.");
  } catch (error) { showError(error.message, !state.connected); }
  finally { state.submitting = false; updateTrim(); }
}

const statusLabels = { queued: "Queued", running: "Download", processing: "Processing", completed: "Completed", failed: "Failed", cancelled: "Canceled" };
function updateJob(job) {
  if (!job?.id) return;
  state.jobs.set(job.id, { ...(state.jobs.get(job.id) || {}), ...job });
  renderJobs();
}
function setJobs(jobs) {
  if (!Array.isArray(jobs)) return;
  state.jobs = new Map(jobs.filter(job => job && job.id).map(job => [job.id, job]));
  renderJobs();
}
function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = String(text);
  return node;
}
function jobSettings(job) {
  const opts = job.options || {};
  if (opts.mode === "post") return ["Original post"];
  if (opts.mode === "audio") return [opts.audio_format === "best" ? "Original audio" : (opts.audio_format || "Audio").toUpperCase(), opts.audio_quality && opts.audio_quality !== "0" && !["wav", "flac", "best"].includes(opts.audio_format) ? `${opts.audio_quality} kbps` : ""].filter(Boolean);
  return [opts.resolution === "best" || !opts.resolution ? "Best quality" : `Up to ${opts.resolution}p`, opts.container && opts.container !== "auto" ? opts.container.toUpperCase() : "Automatic", opts.codec === "h264" ? "H.264" : ""].filter(Boolean);
}
function renderJobs() {
  const timestamp = value => typeof value === "number" ? value : Date.parse(value) || 0;
  const jobs = [...state.jobs.values()].sort((a, b) => timestamp(b.created_at) - timestamp(a.created_at));
  const active = jobs.filter(job => ["queued", "running", "processing"].includes(job.status)).length;
  $("queue-count").textContent = active;
  $("jobs-total").textContent = jobs.length;
  if (!jobs.length) {
    $("jobs").replaceChildren();
    const empty = element("div", "empty-state");
    empty.append(element("div", "empty-icon", "↓"), element("h3", "", "No downloads yet."), element("p", "", "Add your first download above."));
    $("jobs").append(empty);
    return;
  }
  const fragment = document.createDocumentFragment();
  for (const job of jobs) {
    const card = element("article", `job ${job.status || "queued"}`);
    const postMode = job.options?.mode === "post";
    const media = parseMediaUrl(job.url);
    const site = SOURCE_NAMES[job.platform] || SOURCE_NAMES[media?.platform];
    const icon = element("div", "job-icon", job.status === "completed" ? "✓" : job.options?.mode === "audio" ? "♫" : postMode ? "▧" : "↓");
    const content = element("div", "job-content");
    content.append(element("h3", "", job.title || job.url || "Download"));
    const tags = element("div", "job-tags");
    if (site) tags.append(element("span", "source-tag", site));
    for (const text of jobSettings(job)) tags.append(element("span", "", text));
    const clipStart = job.options?.clip_start || "", clipEnd = job.options?.clip_end || "";
    if (clipStart || clipEnd) {
      let startLabel = clipStart || "start", endLabel = clipEnd || "end";
      try { if (clipStart) startLabel = clipClock(parseTimestamp(clipStart)); if (clipEnd) endLabel = clipClock(parseTimestamp(clipEnd)); } catch { /* Preserve a legacy label as plain text. */ }
      tags.append(element("span", "clip-tag", `${startLabel} → ${endLabel}`));
    }
    content.append(tags);
    if (["running", "processing"].includes(job.status)) {
      const preparing = job.status === "running" && !job.speed && !(Number(job.progress) > 0);
      const indeterminate = postMode || preparing;
      const track = element("div", indeterminate ? "progress-track indeterminate" : "progress-track");
      const fill = element("div", "progress-fill");
      track.setAttribute("role", "progressbar");
      track.setAttribute("aria-label", "Download progress");
      track.append(fill);
      content.append(track);
      if (!indeterminate) {
        const percent = Math.max(0, Math.min(100, Number(job.progress) || 0));
        fill.style.width = `${percent}%`;
        track.setAttribute("aria-valuenow", String(Math.round(percent)));
        track.setAttribute("aria-valuemin", "0");
        track.setAttribute("aria-valuemax", "100");
        const progressText = element("div", "job-progress-text");
        progressText.append(element("span", "", job.status === "processing" ? "Merging or converting on your PC…" : `${percent.toFixed(1)}%`), element("span", "", [job.speed, job.eta ? `ETA ${job.eta}` : ""].filter(Boolean).join(" · ")));
        content.append(progressText);
      }
      if (preparing && !job.detail) content.append(element("div", "job-detail", "Preparing download…"));
    }
    if (job.detail && !job.error && job.status !== "completed") content.append(element("div", "job-detail", job.detail));
    if (job.error) content.append(element("p", "job-error", job.error));
    if (job.access_note && !job.error && ["queued", "running", "processing", "completed"].includes(job.status) && (job.status === "completed" || job.access_note !== job.detail)) {
      content.append(element("div", "job-detail job-access-note", job.access_note));
    }
    const fileCount = Number(job.file_count) || job.files?.length || 0;
    if (job.status === "completed" && fileCount) content.append(element("div", "job-detail", `${fileCount} ${fileCount === 1 ? "file saved" : "files saved"}`));
    const actions = element("div", "job-actions");
    actions.append(element("span", "job-state", statusLabels[job.status] || job.status));
    if (["queued", "running", "processing"].includes(job.status)) {
      const cancel = element("button", "", "Cancel");
      cancel.addEventListener("click", async () => {
        cancel.disabled = true;
        try { const result = await rpc("cancel", { job_id: job.id }); if (result?.id) updateJob(result); }
        catch (error) { showError(error.message, !state.connected); }
        finally { cancel.disabled = false; }
      });
      actions.append(cancel);
    } else if (job.status === "completed") {
      const open = element("button", "", "Open folder ↗");
      open.addEventListener("click", () => rpc("open_folder", { job_id: job.id }).catch(error => showError(error.message)));
      actions.append(open);
    } else if (["failed", "cancelled"].includes(job.status)) {
      const retry = element("button", "", "Retry");
      retry.addEventListener("click", async () => {
        retry.disabled = true;
        try { requireNativeSupport(media, job.options || {}); const result = await rpc("enqueue", { ...(job.options || {}), url: job.url }); updateJob(result); }
        catch (error) { showError(error.message, !state.connected); }
        finally { retry.disabled = false; }
      });
      actions.append(retry);
    }
    card.append(icon, content, actions); fragment.append(card);
  }
  $("jobs").replaceChildren(fragment);
}

$("video-mode").addEventListener("click", () => setMode("video"));
$("audio-mode").addEventListener("click", () => setMode("audio"));
$("post-mode").addEventListener("click", () => setMode("post"));
$("analyze").addEventListener("click", analyze);
$("download-button").addEventListener("click", enqueue);
$("url").addEventListener("input", resetAnalysis);
$("url").addEventListener("keydown", event => { if (event.key === "Enter") analyze(); });
$("cookie-source").addEventListener("change", () => {
  updateCookies();
  resetAccessPreview();
});
$("cookie-file").addEventListener("input", () => {
  $("cookie-file-error").hidden = true;
  resetAccessPreview();
});
$("choose-cookie-file").addEventListener("click", async event => {
  const button = event.currentTarget;
  const field = $("cookie-file");
  const feedback = $("cookie-file-error");
  const previousPath = field.value;
  button.disabled = true;
  feedback.hidden = true;
  try {
    const { path } = await rpc("choose_cookie_file");
    if (path && $("cookie-source").value === "file" && field.value === previousPath) {
      field.value = path;
      resetAccessPreview();
    }
  } catch (error) {
    feedback.textContent = error.message;
    feedback.hidden = false;
  } finally { button.disabled = false; }
});
$("download-dir").addEventListener("input", updateFolder);
for (const id of ["trim-start", "trim-end"]) $(id).addEventListener("input", updateTrim);
$("clear-trim").addEventListener("click", clearTrim);
$("playlist").addEventListener("change", updateTrim);
for (const id of ["audio-format", "codec", "container"]) $(id).addEventListener("change", updateFormatHint);
$("dismiss-alert").addEventListener("click", () => { $("alert").hidden = true; });
for (const id of ["connection", "retry", "refresh-tools"]) $(id).addEventListener("click", initialize);
$("refresh-jobs").addEventListener("click", async () => {
  try { const result = await rpc("list"); setJobs(result.jobs || []); }
  catch (error) { showError(error.message, !state.connected); }
});
$("open-folder").addEventListener("click", () => rpc("open_folder", { download_dir: $("download-dir").value.trim() }).catch(error => showError(error.message, !state.connected)));
$("choose-folder").addEventListener("click", async () => {
  $("choose-folder").disabled = true;
  try {
    const result = await rpc("choose_folder");
    const folder = typeof result === "string" ? result : result?.download_dir || result?.path || result?.folder;
    if (folder) { $("download-dir").value = folder; updateFolder(); }
  } catch (error) { showError(error.message, !state.connected); }
  finally { $("choose-folder").disabled = false; }
});
$("use-tab").addEventListener("click", async () => {
  try {
    const source = await rpc("source");
    if (source?.url) { $("url").value = source.url; resetAnalysis(); toast("Link inserted."); }
    else showError("Open a video or post on a supported site and click Social Download in the Chrome toolbar.");
  } catch (error) { showError(error.message); }
});
$("thumbnail").addEventListener("error", () => { $("thumbnail").hidden = true; });
updateCookies();
updateTrim();
initialize();
