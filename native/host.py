"""Social Download native messaging host. stdout is exclusively framed JSON."""
from __future__ import annotations

import copy
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import queue
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
import uuid

VERSION = "1.4.1"
MAX_MESSAGE = 512 * 1024
ANALYSIS_TIMEOUT = 150
COOKIE_ANALYSIS_TIMEOUT = 60
PROGRESS_PREFIX = "__YT_LOCAL_PROGRESS__"
FILE_PREFIX = "__YT_LOCAL_FILE__"
TITLE_PREFIX = "__YT_LOCAL_TITLE__"
TERMINAL = {"completed", "failed", "cancelled"}
PLATFORM_NAMES = {"vimeo": "Vimeo", "reddit": "Reddit", "x": "X", "youtube": "YouTube", "instagram": "Instagram", "tiktok": "TikTok"}
VIMEO_HOSTS = {"vimeo.com", "www.vimeo.com", "player.vimeo.com"}
REDDIT_HOSTS = {"reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com", "m.reddit.com"}
X_HOSTS = {f"{prefix}{domain}" for prefix in ("", "www.", "m.", "mobile.") for domain in ("x.com", "twitter.com")}
ORIGINAL_POST_PLATFORMS = {"instagram", "tiktok"}
POST_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "avif", "gif", "heic", "mp4", "webm", "mov", "m4v"}
RESOLUTIONS = {"best", "144", "240", "360", "480", "720", "1080", "1440", "2160", "4320"}
DEFAULTS = {
    "download_dir": str(Path.home() / "Downloads" / "Social Download"),
    "mode": "video", "resolution": "best", "container": "mp4", "codec": "best",
    "audio_format": "mp3", "audio_quality": "320", "subtitles": False,
    "subtitle_langs": "it,en", "thumbnail": False, "metadata": True,
    "playlist": False, "playlist_limit": 50, "cookie_source": "none", "cookie_file": "",
}


def read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            if not data:
                return None
            raise ValueError("Incomplete native message.")
        data.extend(chunk)
    return bytes(data)


def read_message(stream):
    header = read_exact(stream, 4)
    if header is None:
        return None
    length = struct.unpack("<I", header)[0]
    if not 0 < length <= MAX_MESSAGE:
        raise ValueError("Invalid message size.")
    body = read_exact(stream, length)
    if body is None:
        raise ValueError("Incomplete native message.")
    result = json.loads(body.decode("utf-8"))
    if not isinstance(result, dict):
        raise ValueError("The message must be a JSON object.")
    return result


def write_message(stream, value):
    body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(body) > MAX_MESSAGE:
        raise ValueError("The response is too large.")
    stream.write(struct.pack("<I", len(body)))
    stream.write(body)
    stream.flush()


def vimeo_url(url, host):
    video_id = r"[0-9]{1,20}"
    if host == "player.vimeo.com":
        pattern = rf"/video/{video_id}/?"
    else:
        pattern = (rf"/(?:{video_id}(?:/[0-9a-fA-F]{{10}})?|channels/[A-Za-z0-9_-]+/{video_id}|"
                   rf"groups/[A-Za-z0-9_-]+/videos/{video_id}|showcase/{video_id}/video/{video_id})/?")
    if not re.fullmatch(pattern, url.path):
        raise ValueError("Enter a link to an individual Vimeo video.")
    # Vimeo uses this query parameter for unlisted player links.
    access_hash = parse_qs(url.query).get("h", [""])[0]
    if access_hash and not re.fullmatch(r"[0-9a-fA-F]{10}", access_hash):
        raise ValueError("Invalid Vimeo access hash.")
    canonical_host = host if host == "player.vimeo.com" else "vimeo.com"
    return urlunsplit(("https", canonical_host, url.path.rstrip("/"), urlencode({"h": access_hash}) if access_hash else "", ""))


def reddit_url(url, host):
    post_id = r"[A-Za-z0-9]{1,16}"
    if host == "v.redd.it" and re.fullmatch(rf"/{post_id}/?", url.path):
        return "https://v.redd.it" + url.path.rstrip("/")
    if host == "redd.it" and re.fullmatch(rf"/{post_id}/?", url.path):
        return "https://www.reddit.com/comments" + url.path.rstrip("/") + "/"
    if host in REDDIT_HOSTS:
        subreddit = r"/r/[A-Za-z0-9_]{1,32}"
        post = re.fullmatch(rf"(?:{subreddit})?/comments/{post_id}(?:/[A-Za-z0-9_-]+)?/?", url.path)
        shared = re.fullmatch(rf"{subreddit}/s/[A-Za-z0-9_-]{{1,100}}/?", url.path)
        if post or shared:
            return "https://www.reddit.com" + url.path.rstrip("/") + "/"
    raise ValueError("Enter a link to an individual Reddit post or video.")


def validate_url(value):
    if not isinstance(value, str) or len(value) > 4096 or re.search(r"[\s\\\x00-\x1f]", value):
        raise ValueError("Enter a valid link from a supported site.")
    try:
        url = urlsplit(value)
        if url.scheme not in {"http", "https"} or url.username is not None or url.password is not None or url.port not in {None, 80, 443}:
            raise ValueError()
    except ValueError:
        raise ValueError("Enter a valid HTTPS link.") from None
    host = (url.hostname or "").lower()
    if host in VIMEO_HOSTS:
        return vimeo_url(url, host)
    if host in REDDIT_HOSTS or host in {"redd.it", "v.redd.it"}:
        return reddit_url(url, host)
    if host in X_HOSTS:
        match = re.fullmatch(r"/(?:i/web|[A-Za-z0-9_]{1,32})/status/([0-9]{1,25})(/(?:video|photo)/[1-9][0-9]{0,2})?/?", url.path)
        if not match:
            raise ValueError("Enter a link to an individual post on X.")
        return f"https://x.com/i/web/status/{match[1]}{match[2] or ''}"
    if host in {"instagram.com", "www.instagram.com", "m.instagram.com"}:
        share = re.fullmatch(r"/share(?:/(?:p|reels?|tv))?/[A-Za-z0-9_-]{1,100}/?", url.path)
        if share:
            return "https://www.instagram.com" + url.path.rstrip("/") + "/"
        post = re.fullmatch(r"/(?:[A-Za-z0-9_.]+/)?(p|reels?|tv)/([A-Za-z0-9_-]{1,100})/?", url.path)
        if not post or post[2] == "audio":
            raise ValueError("Enter a link to an Instagram post or Reel.")
        kind = "reel" if post[1] == "reels" else post[1]
        return f"https://www.instagram.com/{kind}/{post[2]}/"
    if host in {"tiktok.com", "www.tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"}:
        if host in {"vm.tiktok.com", "vt.tiktok.com"}:
            if re.fullmatch(r"/[A-Za-z0-9_]{1,100}/?", url.path):
                return f"https://{host}{url.path.rstrip('/')}/"
        elif re.fullmatch(r"/t/[A-Za-z0-9_]{1,100}/?", url.path):
            return "https://www.tiktok.com" + url.path.rstrip("/") + "/"
        elif re.fullmatch(r"/@[A-Za-z0-9_.-]*/(?:video|photo)/[0-9]{1,30}/?", url.path):
            return "https://www.tiktok.com" + url.path.rstrip("/")
        raise ValueError("Enter a link to a TikTok video or post.")
    query = parse_qs(url.query)
    video_id = None
    playlist_id = query.get("list", [None])[0]
    if host in {"youtu.be", "www.youtu.be"}:
        video_id = url.path.strip("/")
    elif host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}:
        if url.path == "/watch":
            video_id = query.get("v", [None])[0]
        elif re.fullmatch(r"/(shorts|live|embed)/[\w-]+/?", url.path):
            video_id = url.path.strip("/").split("/")[1]
        elif url.path != "/playlist":
            raise ValueError("Enter a link to a YouTube video, Short, past livestream, or playlist.")
    else:
        raise ValueError("Supported sites: Vimeo, Reddit, X, YouTube, Instagram, and TikTok.")
    if video_id is not None and not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("Invalid YouTube video ID.")
    if playlist_id is not None and not re.fullmatch(r"[A-Za-z0-9_-]{2,200}", playlist_id):
        raise ValueError("Invalid playlist ID.")
    if not video_id and not playlist_id:
        raise ValueError("The link does not point to a video or playlist.")
    clean = {}
    if video_id:
        clean["v"] = video_id
    if playlist_id:
        clean["list"] = playlist_id
    return urlunsplit(("https", "www.youtube.com", "/watch" if video_id else "/playlist", urlencode(clean), ""))


def source_platform(url):
    host = urlsplit(url).hostname or ""
    if host == "www.instagram.com":
        return "instagram"
    if host in {"www.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"}:
        return "tiktok"
    if host in VIMEO_HOSTS:
        return "vimeo"
    if host in REDDIT_HOSTS or host in {"redd.it", "v.redd.it"}:
        return "reddit"
    if host in X_HOSTS:
        return "x"
    return "youtube"


def parse_timestamp(value):
    """A user-entered time in seconds, MM:SS or HH:MM:SS, to millisecond precision."""
    if not isinstance(value, str) or len(value) > 32:
        raise ValueError("Enter the time in seconds, MM:SS, or HH:MM:SS.")
    value = value.strip().replace(",", ".")
    if not value:
        return None
    if not re.fullmatch(r"\d+(?::\d{1,2}){0,2}(?:\.\d{1,3})?", value, flags=re.ASCII):
        raise ValueError("Invalid timestamp. Try 90, 01:30, or 00:01:30.")
    parts = value.split(":")
    if any(float(part) >= 60 for part in parts[1:]):
        raise ValueError("Minutes and seconds after a colon must be less than 60.")
    total = 0
    for part in parts:
        total = total * 60 + float(part)
    if total > 999_999_999:
        raise ValueError("The timestamp is too large.")
    return round(total, 3)


def seconds_text(value):
    return f"{value:.3f}".rstrip("0").rstrip(".")


def normalize_clip(raw):
    values = {key: parse_timestamp(raw.get(key, "")) for key in ("clip_start", "clip_end")}
    if values["clip_end"] is not None and values["clip_end"] <= (values["clip_start"] or 0):
        raise ValueError("The end time must be after the start time.")
    return {key: "" if value is None else seconds_text(value) for key, value in values.items()}


def clip_bounds(options):
    start, end = options.get("clip_start", ""), options.get("clip_end", "")
    if not start and not end:
        return None
    return float(start or 0), float(end) if end else None


def clip_srt(text, start, end):
    """Intersect SRT cues with the requested range and reset their time base to zero."""
    pattern = re.compile(r"^(\d+):([0-5]\d):([0-5]\d)[,.](\d{3})\s*-->\s*(\d+):([0-5]\d):([0-5]\d)[,.](\d{3})(.*)$")
    start_ms = round(start * 1000)
    end_ms = round(end * 1000) if end is not None else None

    def stamp(milliseconds):
        seconds, ms = divmod(milliseconds, 1000)
        minutes, sec = divmod(seconds, 60)
        hours, minute = divmod(minutes, 60)
        return f"{hours:02d}:{minute:02d}:{sec:02d},{ms:03d}"

    output = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip()):
        lines = block.splitlines()
        time_index = next((i for i, line in enumerate(lines[:2]) if "-->" in line), None)
        if time_index is None:
            continue
        match = pattern.fullmatch(lines[time_index].strip())
        if not match:
            raise ValueError("The SRT subtitle file could not be trimmed because its format is invalid.")
        values = [int(value) for value in match.groups()[:8]]
        cue_start = ((values[0] * 60 + values[1]) * 60 + values[2]) * 1000 + values[3]
        cue_end = ((values[4] * 60 + values[5]) * 60 + values[6]) * 1000 + values[7]
        clipped_start, clipped_end = max(cue_start, start_ms), min(cue_end, end_ms) if end_ms is not None else cue_end
        if clipped_end <= clipped_start:
            continue
        output.append(f"{len(output) + 1}\n{stamp(clipped_start - start_ms)} --> {stamp(clipped_end - start_ms)}{match.group(9)}\n" + "\n".join(lines[time_index + 1:]))
    return "\n\n".join(output) + ("\n" if output else "")


def normalize_cookie_file(value, *, required):
    if not isinstance(value, str) or len(value) > 2000 or any(c in value for c in '\r\n\x00'):
        raise ValueError("Invalid cookie file path.")
    if not required:
        return value
    path = Path(value).expanduser()
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Select an existing Netscape cookie file or enter its full path.")
    return str(path)


def normalize_options(raw, base=None):
    if not isinstance(raw, dict):
        raise ValueError("Invalid settings.")
    options = dict(DEFAULTS)
    if base:
        options.update({k: v for k, v in base.items() if k in DEFAULTS})
    options.update({k: v for k, v in raw.items() if k in DEFAULTS})
    enums = {
        "mode": {"video", "audio", "post"}, "resolution": RESOLUTIONS,
        "container": {"auto", "mp4", "mkv", "webm"}, "codec": {"best", "h264"},
        "audio_format": {"best", "mp3", "m4a", "wav", "flac", "opus"},
        "audio_quality": {"0", "128", "192", "256", "320"},
        "cookie_source": {"none", "chrome", "edge", "firefox", "file"},
    }
    for name, allowed in enums.items():
        if not isinstance(options[name], str) or options[name] not in allowed:
            raise ValueError(f"Invalid value for {name}.")
    if options["audio_format"] == "opus" and options["audio_quality"] == "320":
        # libopus supports at most 256 kbit/s for mono sources, including many podcasts.
        options["audio_quality"] = "256"
    for name in ("subtitles", "thumbnail", "metadata", "playlist"):
        if type(options[name]) is not bool:
            raise ValueError(f"Invalid value for {name}.")
    limit = options["playlist_limit"]
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("The playlist limit must be between 1 and 500.")
    langs = options["subtitle_langs"]
    if not isinstance(langs, str) or not re.fullmatch(r"[a-zA-Z0-9.*_-]+(?:,[a-zA-Z0-9.*_-]+)*", langs) or len(langs) > 150:
        raise ValueError("Invalid subtitle languages. Enter a list such as en,it.")
    folder = options["download_dir"]
    if not isinstance(folder, str) or not folder or len(folder) > 2000 or any(c in folder for c in '\r\n\x00'):
        raise ValueError("Invalid download folder.")
    path = Path(os.path.expandvars(folder)).expanduser()
    if not path.is_absolute():
        raise ValueError("Enter the full path to the download folder.")
    options["download_dir"] = str(path)
    options["cookie_file"] = normalize_cookie_file(options["cookie_file"], required=options["cookie_source"] == "file")
    if options["mode"] == "video" and options["container"] == "webm" and options["codec"] == "h264":
        raise ValueError("For WebM, choose the automatic codec. For H.264, choose MP4 or MKV.")
    # A range belongs to one request, never to saved preferences or a previous video.
    options.update(normalize_clip(raw))
    return options


def source_options(url, raw, base):
    options = normalize_options(raw, base)
    platform = source_platform(url)
    if options["mode"] == "post":
        if platform not in ORIGINAL_POST_PLATFORMS:
            raise ValueError("Original post is available for Instagram and TikTok.")
        options.update(clip_start="", clip_end="", subtitles=False, metadata=False, thumbnail=False)
    elif (platform == "instagram" and "/share/" in url) or (platform == "tiktok" and "/photo/" in url):
        raise ValueError("Select Original post for this link.")
    if platform != "youtube":
        options["playlist"] = False
    return options


def instagram_access(url, options):
    if source_platform(url) != "instagram" or options["cookie_source"] != "file":
        return options, ""
    try:
        with open(options["cookie_file"], encoding="utf-8-sig", errors="replace") as jar:
            if not re.match(r"#(?: Netscape)? HTTP Cookie File", jar.readline(64)):
                raise ValueError("The selected file is not in Netscape cookie format.")
            now = time.time()
            for line in jar:
                fields = line.rstrip("\r\n").removeprefix("#HttpOnly_").split("\t")
                if len(fields) != 7:
                    continue
                domain, _, path, _, expires, name, value = fields
                domain = domain.lstrip(".").lower()
                if domain not in {"instagram.com", "www.instagram.com"} or path != "/":
                    continue
                if name != "sessionid" or not value:
                    continue
                try:
                    expiry = int(expires or "0")
                except ValueError:
                    continue
                if expiry == 0 or expiry > now:
                    return options, ""
    except OSError:
        raise ValueError("Could not read the selected cookie file.") from None
    note = "The selected cookie file has no usable Instagram session. Trying to access the post publicly."
    return dict(options, cookie_source="none", cookie_file=""), note


def format_selector(options, allow_silent=False):
    if options["mode"] == "audio":
        return "bestaudio/best"
    height = "" if options["resolution"] == "best" else f"[height<={options['resolution']}]"
    codec = "[vcodec~='^(avc[13]|h264)([.]|$)']" if options["codec"] == "h264" else ""
    container = options["container"]
    video = height + codec
    audio = "[ext=m4a]" if codec else ""
    if container == "mp4":
        video, audio = height + "[ext=mp4]" + codec, "[ext=m4a]"
    elif container == "webm":
        video, audio = height + "[ext=webm]", "[ext=webm]"
    selector = f"bv*{video}+ba{audio}/b{video}"
    return selector + (f"/bv{video}" if allow_silent else "")


def output_template(options):
    # Different quality requests must never silently reuse an older lower-quality file.
    if options["mode"] == "audio":
        quality = "best" if options["audio_quality"] == "0" else options["audio_quality"] + "k"
        label = "audio-" + options["audio_format"]
        if options["audio_format"] not in {"best", "wav", "flac"}:
            label += "-" + quality
    else:
        quality = "max" if options["resolution"] == "best" else "max" + options["resolution"] + "p"
        label = quality + "-" + options["container"] + ("-h264" if options["codec"] == "h264" else "")
    bounds = clip_bounds(options)
    if bounds:
        start, end = bounds
        label += "-clip" + seconds_text(start) + "-" + (seconds_text(end) if end is not None else "fine")
    title_bytes = min(110, 150 - len(label))
    return f"%(title).{title_bytes}B [%(id)s] [{label}].%(ext)s"


def build_gallery_command(url, options, analyze=False):
    platform = source_platform(url)
    retries = "1" if analyze and options["cookie_source"] != "none" else "2"
    args = [sys.executable, "-X", "utf8", "-u", "-m", "gallery_dl", "--config-ignore", "--no-input",
            "--no-colors", "--cache-file", ":memory:", "--http-timeout", "20", "--retries", retries,
            "-o", "extractor.cookies-update=false", "-o", "extractor.instagram.videos=merged",
            "-o", "extractor.tiktok.audio=false",
            "--filter", "extension in " + repr(tuple(sorted(POST_EXTENSIONS)))]
    if options["cookie_source"] == "file":
        args.extend(["--cookies", options["cookie_file"]])
    elif options["cookie_source"] != "none":
        args.extend(["--cookies-from-browser", f"{options['cookie_source']}/{platform}.com"])
    if analyze:
        args.append("--resolve-json")
    else:
        args.extend(["-D", options["download_dir"], "-o", "output.mode=false",
                     "--Print", "prepare:" + TITLE_PREFIX + "{description|title!j}",
                     "--Print", "after:" + FILE_PREFIX + "{_path.path!j}",
                     "--Print", "skip:" + FILE_PREFIX + "{_path.path!j}"])
    return [*args, "--", url]


def build_command(url, options, runtime=None, analyze=False):
    runtime = runtime or {}
    platform = source_platform(url)
    if options["mode"] == "post":
        if platform == "instagram" and "/share/" not in url and options["cookie_source"] == "none":
            worker = Path(__file__).with_name("instagram_post.py")
            args = [sys.executable, "-X", "utf8", "-u", str(worker), url]
            args.extend(["--analyze"] if analyze else ["--directory", options["download_dir"]])
            if runtime.get("ffmpeg"):
                args.extend(["--ffmpeg-location", runtime["ffmpeg"]])
            return args
        return build_gallery_command(url, options, analyze=analyze)
    check_with_cookies = analyze and options["cookie_source"] != "none"
    args = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-plugin-dirs", "--encoding", "utf-8",
            "--no-colors", "--socket-timeout", "20", "--retries", "1" if check_with_cookies else "3",
            "--fragment-retries", "3", "--extractor-retries", "1" if check_with_cookies else "2", "--no-cache-dir"]
    if runtime.get("ffmpeg"):
        args.extend(["--ffmpeg-location", runtime["ffmpeg"]])
    node = runtime.get("node") or shutil.which("node")
    if node:
        args.extend(["--js-runtimes", f"node:{node}"])
    if options["cookie_source"] == "file":
        # yt-dlp's --cookies writes back to this file; a private temporary copy is supplied by Host.
        args.extend(["--cookies", options["cookie_file"]])
    elif options["cookie_source"] != "none":
        args.extend(["--cookies-from-browser", options["cookie_source"]])
    if analyze:
        args.extend(["--skip-download", "--dump-single-json", "--no-playlist", "--playlist-items", "1"])
    else:
        bounds = clip_bounds(options)
        match_filter = "!is_live"
        if bounds:
            match_filter += " & duration >? " + seconds_text(bounds[0])
        args.extend(["--newline", "--progress", "--no-simulate", "--no-overwrites", "--windows-filenames",
                     "--trim-filenames", "180", "--no-mtime", "--match-filters", match_filter, "--paths", options["download_dir"],
                     "--output", output_template(options), "--format", format_selector(options, allow_silent=platform != "youtube"),
                     "--progress-template", f"download:{PROGRESS_PREFIX}%(progress)j",
                     "--progress-template", f"postprocess:{PROGRESS_PREFIX}%(progress)j",
                     "--print", f"before_dl:{TITLE_PREFIX}%(title)j",
                     "--print", f"after_move:{FILE_PREFIX}%(filepath)j"])
        if options["playlist"]:
            args.extend(["--yes-playlist", "--playlist-end", str(options["playlist_limit"])])
        else:
            args.append("--no-playlist")
        if bounds:
            start, end = bounds
            args.extend(["--download-sections", "*" + seconds_text(start) + "-" + (seconds_text(end) if end is not None else "inf")])
            args.append("--force-keyframes-at-cuts")
            if options["mode"] == "video":
                # Without re-encoding, arbitrary cuts can start on a damaged inter-frame image.
                encoder = "-c:v libvpx-vp9 -crf 18 -b:v 0 -deadline good -cpu-used 4 -row-mt 1 -c:a libopus -b:a 192k" if options["container"] == "webm" else "-c:v libx264 -preset fast -crf 18 -c:a aac -b:a 192k"
                args.extend(["--downloader-args", "ffmpeg_o:" + encoder])
            else:
                # Packet copying an Opus/WebM seek can retain seconds of preroll audio.
                # Decode the requested range before extraction so all audio modes honor it.
                args.extend(["--downloader-args", "ffmpeg_o:-vn -b:a 256k"])
        if options["mode"] == "audio":
            quality = options["audio_quality"]
            args.extend(["--extract-audio", "--audio-format", options["audio_format"],
                         "--audio-quality", "0" if quality == "0" else quality + "K"])
        elif options["container"] != "auto":
            args.extend(["--merge-output-format", options["container"], "--remux-video", options["container"]])
        else:
            args.extend(["--merge-output-format", "mkv"])
        if options["metadata"]:
            args.extend(["--embed-metadata", "--no-embed-chapters" if bounds else "--embed-chapters"])
        if options["subtitles"]:
            args.extend(["--write-subs", "--write-auto-subs", "--sub-langs", options["subtitle_langs"],
                         "--convert-subs", "srt"])
        if options["thumbnail"]:
            args.append("--write-thumbnail")
    args.extend(["--", url])
    return args


def parse_progress(line):
    if not line.startswith(PROGRESS_PREFIX):
        return None
    try:
        data = json.loads(line[len(PROGRESS_PREFIX):])
        if not isinstance(data, dict):
            return None
        downloaded = data.get("downloaded_bytes") or 0
        total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
        progress = max(0, min(100, downloaded / total * 100)) if total else 0
        speed = data.get("speed")
        eta = data.get("eta")
        status = data.get("status")
        return {"progress": round(progress, 1), "speed": human_bytes(speed) + "/s" if speed else "",
                "eta": str(int(eta)) + " s" if isinstance(eta, (float, int)) else "",
                "status": "processing" if status in {"finished", "started", "processing"} else "running",
                "detail": "Merging or converting files…" if status == "finished" else "Downloading…"}
    except (ValueError, TypeError, OverflowError):
        return None


def human_bytes(value):
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}"
        value /= 1024


def process_kwargs():
    result = {"stdin": subprocess.DEVNULL, "encoding": "utf-8", "errors": "replace"}
    if os.name == "nt":
        result["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    return result


def stop_process(process):
    if process and process.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=15, check=False)
        else:
            process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


def friendly_error(message, source="none", platform="youtube"):
    message = re.sub(r"\x1b\[[0-9;]*m", "", message).strip()
    # Keep only the final error context, never an entire command or debug log.
    lines = ["WARNING: The cookie file contains an invalid entry." if "skipping cookie file entry" in line.lower() else line
             for line in message.splitlines()]
    lines = [line for line in lines if re.search(r"\b(error|warning)\b", line, re.I)]
    message = "\n".join(lines[-4:]) if lines else message[-2000:]
    lower = message.lower()
    message = re.sub(r"https?://[^\s\"'<>]+", "[URL]", message)
    if "no module named gallery_dl" in lower:
        return "Run install.cmd to add gallery-dl for original posts, then reload the extension."
    if any(word in lower for word in ("cookie database", "decrypt", "dpapi", "could not copy chrome")):
        return "Could not read browser cookies. Try an exported Netscape cookie file or Firefox.\n" + message[-1200:]
    if "Requested format is not available" in message:
        return "The selected format and codec are unavailable. Try the automatic codec or MKV, or check the available formats again.\n" + message[-1000:]
    no_video = "no video formats found" in lower or "no video in this post" in lower
    photo_link = "unsupported url" in lower and "/photo/" in lower
    if platform in ORIGINAL_POST_PLATFORMS and (no_video or photo_link):
        return "No video formats are available. Select Original post to download photos.\n" + message[-1000:]
    if platform == "reddit" and any(word in lower for word in ("http error 403", "unable to access the reddit api", "account authentication is required")):
        return "Reddit blocked the request or requires sign-in. Check that the post opens in your browser and use cookies from an account that can access it.\n" + message[-1200:]
    if platform == "vimeo" and "the web client only works when logged-in" in lower:
        return "This Vimeo page requires sign-in. Use cookies from an account that can open it, or paste the player link if the publisher provides one.\n" + message[-1200:]
    if any(word in lower for word in ("sign in", "private video", "login required", "log in", "logged-in", "logged in", "login page", "authentication required", "authentication is required", "requires login", "requiring login", "registered users")):
        guidance = "Check that your account can open the link, then export a fresh cookie file." if source == "file" else "Under account access, choose cookies from an account that can open the link."
        return f"{PLATFORM_NAMES[platform]} requires sign-in. {guidance}\n" + message[-1200:]
    return message[-2500:] or "The download stopped without an error message."


def gallery_preview(stdout, url, stderr="", source="none"):
    platform = source_platform(url)
    try:
        messages = json.loads(stdout)
    except ValueError:
        raise ValueError("Could not read the post data.") from None
    if not isinstance(messages, list):
        raise ValueError("Could not read the post data.")
    posts, assets, errors = [], [], []
    for record in messages:
        if not isinstance(record, list) or len(record) < 2:
            continue
        if record[0] == -1 and isinstance(record[1], dict):
            errors.append(str(record[1].get("message") or ""))
        elif record[0] == 2 and isinstance(record[1], dict):
            posts.append(record[1])
        elif record[0] == 3 and len(record) == 3 and isinstance(record[2], dict):
            if str(record[2].get("extension", "")).lower() in POST_EXTENSIONS:
                assets.append(record[2])
    if errors:
        raise ValueError(friendly_error("\n".join(errors), source, platform))
    if not assets:
        if stderr.strip():
            raise ValueError(friendly_error(stderr, source, platform))
        raise ValueError(f"No media files found on {PLATFORM_NAMES[platform]}. Open the link in your browser and select cookies if it requires sign-in.")
    metadata = {**assets[0], **(posts[0] if posts else {})}
    title = next((metadata[key].strip() for key in ("description", "title", "desc") if isinstance(metadata.get(key), str) and metadata[key].strip()), "")
    author = next((metadata[key] for key in ("username", "user", "uploader") if isinstance(metadata.get(key), str)), "")
    return {"title": (title or f"{PLATFORM_NAMES[platform]} post")[:500], "uploader": author[:200],
            "platform": platform, "media_count": len(assets), "duration": None, "thumbnail": "",
            "webpage_url": url, "heights": [], "formats": [], "is_live": False, "playlist_count": None}


class Host:
    def __init__(self, input_stream=None, output_stream=None, data_dir=None, runtime=None):
        self.runtime = runtime if runtime is not None else self.load_runtime()
        self.data_dir = Path(data_dir or self.runtime.get("data_dir") or
                             Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Gevix" / "YTLocale")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.input = input_stream or sys.stdin.buffer
        self.output = output_stream or sys.stdout.buffer
        self.write_lock = threading.Lock()
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.jobs = []
        self.settings = dict(DEFAULTS)
        self.pending = queue.Queue()
        self.processes = {}
        self.cancelled = set()
        self.analysis_slots = threading.BoundedSemaphore(2)
        self.analyses = {}
        self.load_state()
        self.worker = threading.Thread(target=self.work, daemon=True)
        self.worker.start()

    @staticmethod
    def load_runtime():
        path = os.environ.get("YT_LOCAL_RUNTIME")
        if path:
            return json.loads(Path(path).read_text(encoding="utf-8-sig"))
        return {"ffmpeg": shutil.which("ffmpeg"), "node": shutil.which("node")}

    def load_state(self):
        path = self.data_dir / "state.json"
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            # A deleted cookie file must not prevent launch or lose download history.
            saved = state.get("settings", {})
            source = saved.get("cookie_source", "none")
            safe = dict(saved, cookie_source="none")
            normalized = normalize_options({k: v for k, v in safe.items() if k in DEFAULTS})
            self.settings = {k: normalized[k] for k in DEFAULTS}
            if self.settings["mode"] == "post":
                self.settings["mode"] = DEFAULTS["mode"]
            if source != "file" or Path(saved.get("cookie_file", "")).is_file():
                self.settings["cookie_source"] = source if source in {"none", "chrome", "edge", "firefox", "file"} else "none"
            self.jobs = state.get("jobs", [])[-100:]
            for job in self.jobs:
                if job.get("status") not in TERMINAL:
                    job.update(status="failed", error="Chrome closed during the download. Retry to resume any partial files.", finished_at=time.time())
        except (OSError, ValueError, TypeError, KeyError):
            self.jobs = []

    def persist(self):
        with self.lock:
            temp = self.data_dir / "state.tmp"
            temp.write_text(json.dumps({"settings": self.settings, "jobs": self.jobs[-100:]}, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.data_dir / "state.json")

    def send(self, message):
        if self.closed.is_set():
            return
        try:
            with self.write_lock:
                write_message(self.output, message)
        except (OSError, ValueError):
            self.closed.set()

    def snapshot(self):
        with self.lock:
            state = copy.deepcopy({"jobs": self.jobs, "settings": self.settings})
        # Chrome caps host messages at 1 MiB. Keep ample room for the response envelope.
        while len(json.dumps(state, ensure_ascii=False).encode("utf-8")) > 400_000:
            index = next((i for i, j in enumerate(state["jobs"]) if j.get("status") in TERMINAL), None)
            if index is None:
                break
            state["jobs"].pop(index)
        return state

    def update(self, job, **values):
        with self.lock:
            if self.closed.is_set() or (job["id"] in self.cancelled and values.get("status") != "cancelled"):
                return
            job.update(values)
            data = copy.deepcopy(job)
        self.send({"event": "job", "data": data})
        if values.get("status") in TERMINAL:
            self.persist()

    def tools(self):
        tools = {}
        packages = {"ytdlp": "yt-dlp", "gallerydl": "gallery-dl"}
        for name in (*packages, "ffmpeg", "node"):
            path = self.runtime.get(name) or shutil.which(name)
            if name in packages:
                try:
                    version = importlib.metadata.version(packages[name])
                except importlib.metadata.PackageNotFoundError:
                    version = ""
                tools[name] = {"available": bool(version), "version": version, "path": sys.executable}
                continue
            if path and Path(path).is_dir():
                path = str(Path(path) / (name + ".exe" if os.name == "nt" else name))
            version = ""
            if path:
                try:
                    result = subprocess.run([path, "-version" if name == "ffmpeg" else "--version"],
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=5, **process_kwargs())
                    if result.returncode == 0:
                        version = result.stdout.splitlines()[0][:150]
                except (OSError, subprocess.SubprocessError):
                    pass
            tools[name] = {"available": bool(version), "version": version, "path": path or ""}
        return tools

    def dispatch(self, request, analysis_id=None):
        request_id = request.get("id")
        try:
            action = request.get("action")
            payload = request.get("payload", {})
            if not isinstance(request_id, str) or len(request_id) > 100 or not isinstance(payload, dict):
                raise ValueError("Invalid request.")
            result = self.analyze(payload, analysis_id) if analysis_id else self.handle(action, payload)
            self.send({"id": request_id, "ok": True, "result": result})
        except Exception as error:
            self.send({"id": request_id, "ok": False, "error": str(error)[:3000]})
        finally:
            if analysis_id:
                with self.lock:
                    self.analyses.pop(analysis_id, None)

    def handle(self, action, payload):
        if action == "hello":
            return dict(self.snapshot(), version=VERSION, download_dir=self.settings["download_dir"], **self.tools())
        if action == "list":
            return self.snapshot()
        if action == "settings":
            with self.lock:
                normalized = normalize_options(payload.get("settings", {}), self.settings)
                if normalized["mode"] == "post":
                    normalized["mode"] = self.settings["mode"]
                self.settings = {k: normalized[k] for k in DEFAULTS}
                self.persist()
            self.send({"event": "state", "data": self.snapshot()})
            return self.settings
        if action == "analyze":
            return self.analyze(payload)
        if action == "cancel_analysis":
            analysis_id = payload.get("analysis_id")
            if not isinstance(analysis_id, str) or not re.fullmatch(r"[a-f0-9]{32}", analysis_id):
                raise ValueError("Invalid analysis ID.")
            with self.lock:
                cancellation = self.analyses.get(analysis_id)
                if cancellation is None:
                    return {"cancelled": False}
                cancellation.set()
                process = self.processes.get("analysis-" + analysis_id)
            stop_process(process)
            return {"cancelled": True}
        if action == "enqueue":
            url = validate_url(payload.get("url"))
            options = source_options(url, payload, self.settings)
            platform = source_platform(url)
            if "/playlist?" in url and not options["playlist"]:
                raise ValueError("Turn on Download playlist to use a playlist link.")
            if len([job for job in self.jobs if job["status"] not in TERMINAL]) >= 30:
                raise ValueError("The queue already contains 30 downloads. Wait or cancel a download.")
            job = {"id": uuid.uuid4().hex, "url": url, "platform": platform, "title": url, "status": "queued", "progress": 0,
                   "speed": "", "eta": "", "detail": "Waiting…", "error": "", "created_at": time.time(),
                   "finished_at": None, "files": [], "file_count": 0, "options": options}
            with self.lock:
                # Do not drop active jobs when trimming history.
                active = [j for j in self.jobs if j["status"] not in TERMINAL]
                done = [j for j in self.jobs if j["status"] in TERMINAL]
                self.jobs = done[-max(0, 99 - len(active)):] + active + [job]
                self.persist()
            self.update(job)
            self.pending.put(job)
            return copy.deepcopy(job)
        if action == "cancel":
            with self.lock:
                job = next((j for j in self.jobs if j["id"] == payload.get("job_id")), None)
                if not job:
                    raise ValueError("Download not found.")
                if job["status"] in TERMINAL:
                    return copy.deepcopy(job)
                self.cancelled.add(job["id"])
                process = self.processes.get(job["id"])
                self.update(job, status="cancelled", detail="Canceled. Partial files are still available.", finished_at=time.time(), speed="", eta="")
            stop_process(process)
            return copy.deepcopy(job)
        if action in ("choose_folder", "choose_cookie_file"):
            import tkinter as tk
            from tkinter import filedialog
            window = tk.Tk()
            window.withdraw()
            window.attributes("-topmost", True)
            try:
                if action == "choose_folder":
                    folder = filedialog.askdirectory(parent=window, title="Choose a Social Download folder", initialdir=self.settings["download_dir"])
                    return {"path": folder or ""}
                filename = filedialog.askopenfilename(
                    parent=window,
                    title="Select a Netscape cookie file",
                    initialdir=str(Path.home() / "Downloads"),
                    filetypes=[("Text files", "*.txt"), ("All files", "*")],
                )
            finally:
                window.destroy()
            if not filename:
                return {"path": ""}
            path = normalize_cookie_file(filename, required=True)
            try:
                with open(path, "rb") as cookie_file:
                    header = cookie_file.readline(64).removeprefix(b"\xef\xbb\xbf")
            except OSError:
                raise ValueError("Could not read the selected cookie file.") from None
            if not re.match(rb"#(?: Netscape)? HTTP Cookie File", header):
                raise ValueError("The selected file is not in Netscape cookie format.")
            return {"path": path}
        if action == "open_folder":
            folder = self.settings["download_dir"]
            if payload.get("download_dir"):
                folder = normalize_options({"download_dir": payload["download_dir"]})["download_dir"]
            if payload.get("job_id"):
                job = next((j for j in self.jobs if j["id"] == payload["job_id"]), None)
                if not job:
                    raise ValueError("Download not found.")
                folder = job["options"]["download_dir"]
            path = Path(folder)
            path.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(path))
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"path": str(path)}
        raise ValueError("Unsupported operation.")

    def cookie_copy(self, options):
        if options["cookie_source"] != "file":
            return options, None
        import tempfile
        # Never let yt-dlp overwrite the user's source cookie jar.
        fd, name = tempfile.mkstemp(prefix="yt-locale-cookies-", suffix=".txt", dir=self.data_dir)
        os.close(fd)
        try:
            shutil.copyfile(options["cookie_file"], name)
            return dict(options, cookie_file=name), Path(name)
        except Exception:
            Path(name).unlink(missing_ok=True)
            raise

    def trim_subtitles(self, media_path, options):
        bounds = clip_bounds(options)
        if not bounds or not options["subtitles"]:
            return
        cache_dir = self.data_dir / "subtitle-trims"
        cache_dir.mkdir(exist_ok=True)
        prefix = media_path.stem + "."
        for path in media_path.parent.iterdir():
            if not path.name.startswith(prefix) or path.suffix.lower() != ".srt" or not path.is_file():
                continue
            source = path.read_bytes()
            if len(source) > 20_000_000:
                raise ValueError("The subtitle file is too large to trim.")
            key = hashlib.sha256((str(path.resolve()) + repr(bounds)).encode("utf-8")).hexdigest()
            cache_path = cache_dir / (key + ".sha256")
            source_hash = hashlib.sha256(source).hexdigest()
            # yt-dlp may reuse an already converted sidecar on retry. Never shift it twice.
            if cache_path.is_file() and cache_path.read_text(encoding="ascii").strip() == source_hash:
                continue
            result = clip_srt(source.decode("utf-8-sig"), *bounds).encode("utf-8")
            temporary = path.with_suffix(".srt.ytlocale.tmp")
            temporary.write_bytes(result)
            # Cache first: a crash before replacement leaves an unmatched source hash and is retryable.
            cache_path.write_text(hashlib.sha256(result).hexdigest(), encoding="ascii")
            temporary.replace(path)

    def analyze(self, payload, analysis_id=None):
        if not self.analysis_slots.acquire(blocking=False):
            raise ValueError("Two checks are already running. Wait for one to finish.")
        cookie_path = None
        process = None
        access_note = ""
        token = "analysis-" + (analysis_id or uuid.uuid4().hex)
        cancellation = self.analyses.get(analysis_id)
        try:
            if cancellation and cancellation.is_set():
                raise ValueError("Analysis cancelled.")
            url = validate_url(payload.get("url"))
            platform = source_platform(url)
            options = source_options(url, payload, self.settings)
            timeout = COOKIE_ANALYSIS_TIMEOUT if options["cookie_source"] != "none" else ANALYSIS_TIMEOUT
            options, access_note = instagram_access(url, options)
            options, cookie_path = self.cookie_copy(options)
            with self.lock:
                if cancellation and cancellation.is_set():
                    raise ValueError("Analysis cancelled.")
                if self.closed.is_set():
                    raise ValueError("The local downloader is shutting down.")
                process = subprocess.Popen(build_command(url, options, self.runtime, analyze=True),
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, **process_kwargs())
                self.processes[token] = process
            try:
                stdout, stderr = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                stop_process(process)
                raise ValueError(f"The check timed out after {timeout} seconds. "
                                 "Check your connection and cookies, or start the download directly.") from None
            if cancellation and cancellation.is_set():
                raise ValueError("Analysis cancelled.")
            if process.returncode:
                raise ValueError(friendly_error(stderr, options["cookie_source"], platform))
            if options["mode"] == "post":
                return dict(gallery_preview(stdout, url, stderr, options["cookie_source"]), access_note=access_note)
            info = json.loads(stdout)
            playlist_count = info.get("playlist_count")
            if info.get("entries"):
                entries = [entry for entry in info["entries"] if entry]
                if not entries:
                    raise ValueError("The playlist has no available videos.")
                playlist_count = info.get("playlist_count") or info.get("n_entries")
                info = entries[0]
            if info.get("is_live"):
                raise ValueError("This livestream is still running. Use a recording or wait for it to finish.")
            formats = []
            heights = set()
            for fmt in info.get("formats", []):
                if fmt.get("has_drm") or fmt.get("vcodec") == "none" and fmt.get("acodec") == "none":
                    continue
                height = fmt.get("height")
                if height:
                    heights.add(int(height))
                formats.append({k: fmt.get(k) for k in ("format_id", "ext", "height", "fps", "vcodec", "acodec", "filesize", "filesize_approx", "format_note")})
            thumbnail = info.get("thumbnail") or ""
            return {"id": info.get("id"), "title": info.get("title") or f"{PLATFORM_NAMES[platform]} video",
                    "uploader": info.get("uploader", ""), "platform": platform, "access_note": access_note,
                    "duration": info.get("duration"), "thumbnail": thumbnail if thumbnail.startswith("https://") else "",
                    "webpage_url": info.get("webpage_url", url), "heights": sorted(heights, reverse=True),
                    "formats": formats[:250], "is_live": bool(info.get("is_live")), "playlist_count": playlist_count}
        except ValueError as error:
            if access_note:
                raise ValueError(f"{access_note}\n{error}") from None
            raise
        finally:
            with self.lock:
                self.processes.pop(token, None)
            if cookie_path:
                cookie_path.unlink(missing_ok=True)
            self.analysis_slots.release()

    def work(self):
        while not self.closed.is_set():
            try:
                job = self.pending.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                if job["id"] not in self.cancelled:
                    self.run_job(job)
            except Exception as error:
                if job["id"] not in self.cancelled:
                    self.update(job, status="failed", error=str(error)[:2500], finished_at=time.time(), speed="", eta="")
            finally:
                self.pending.task_done()

    def run_job(self, job):
        cookie_path = None
        process = None
        try:
            destination = Path(job["options"]["download_dir"])
            destination.mkdir(parents=True, exist_ok=True)
            platform = source_platform(job["url"])
            if job["options"]["cookie_source"] != "none":
                self.update(job, status="running", detail="Preparing account access…")
            options, access_note = instagram_access(job["url"], job["options"])
            options, cookie_path = self.cookie_copy(options)
            original_post = options["mode"] == "post"
            with self.lock:
                if job["id"] in self.cancelled or self.closed.is_set():
                    return
                access = " with cookies" if options["cookie_source"] != "none" else ""
                self.update(job, status="running", detail=f"Connecting to {PLATFORM_NAMES[platform]}{access}…", access_note=access_note)
                process = subprocess.Popen(build_command(job["url"], options, self.runtime),
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **process_kwargs())
                self.processes[job["id"]] = process
            last_update = 0
            errors = []
            seen_files = set()
            for raw in process.stdout:
                if self.closed.is_set() or job["id"] in self.cancelled:
                    stop_process(process)
                    break
                line = raw.strip()
                if not line:
                    continue
                progress = parse_progress(line)
                if progress:
                    if time.monotonic() - last_update > 0.35 or progress["status"] == "processing":
                        self.update(job, **progress)
                        last_update = time.monotonic()
                elif line.startswith(FILE_PREFIX):
                    try:
                        filename = json.loads(line[len(FILE_PREFIX):])
                        if isinstance(filename, str) and Path(filename).is_file():
                            path = Path(filename)
                            if original_post:
                                if not path.resolve().is_relative_to(destination.resolve()) or path.suffix.lower()[1:] not in POST_EXTENSIONS:
                                    continue
                            else:
                                self.trim_subtitles(path, options)
                            with self.lock:
                                if filename not in seen_files:
                                    seen_files.add(filename)
                                    job["files"].append(filename)
                                    job["files"] = job["files"][-5:]
                                    job["file_count"] = len(seen_files)
                            if original_post:
                                count = len(seen_files)
                                self.update(job, detail=f"{count} {'file' if count == 1 else 'files'} saved…")
                    except json.JSONDecodeError:
                        pass
                elif line.startswith(TITLE_PREFIX):
                    try:
                        title = json.loads(line[len(TITLE_PREFIX):])
                        if isinstance(title, str) and title.strip():
                            self.update(job, title=title.strip()[:500])
                    except ValueError:
                        pass
                elif "does not pass filter" in line and clip_bounds(options):
                    errors.append("ERROR: The livestream is still running or the clip starts after the end of the video.")
                elif re.search(r"\b(error|warning)\b", line, re.I):
                    errors.append(line[:2000])
                    errors = errors[-6:]
                elif line.startswith(("[Merger]", "[ExtractAudio]", "[VideoRemuxer]", "[Metadata]", "[Embed")):
                    self.update(job, status="processing", detail=line[:300])
            code = process.wait()
            with self.lock:
                if job["id"] in self.cancelled or self.closed.is_set():
                    return
                if code != 0 or not job["files"]:
                    if code != 0 or errors:
                        error = friendly_error("\n".join(errors), options["cookie_source"], platform)
                    else:
                        error = f"No media files found on {PLATFORM_NAMES[platform]}. Check the link and account access settings."
                    if access_note:
                        error = f"{access_note}\n{error}"
                    self.update(job, status="failed", error=error, detail="Download failed.", finished_at=time.time(), speed="", eta="")
                else:
                    count = job["file_count"]
                    self.update(job, status="completed", progress=100, detail=f"{count} {'file' if count == 1 else 'files'} saved.", finished_at=time.time(), speed="", eta="")
        finally:
            with self.lock:
                self.processes.pop(job["id"], None)
            if process and process.poll() is None:
                stop_process(process)
            if cookie_path:
                cookie_path.unlink(missing_ok=True)

    def close(self):
        self.closed.set()
        with self.lock:
            processes = list(self.processes.values())
            for job in self.jobs:
                if job["status"] not in TERMINAL:
                    job.update(status="failed", error="Chrome closed during the download. Retry to resume any partial files.", finished_at=time.time())
            self.persist()
        for process in processes:
            stop_process(process)
        self.worker.join(timeout=5)

    def run(self):
        try:
            while not self.closed.is_set():
                message = read_message(self.input)
                if message is None:
                    break
                action = message.get("action")
                if action == "analyze":
                    payload = message.get("payload")
                    analysis_id = payload.get("analysis_id") if isinstance(payload, dict) else None
                    if analysis_id is not None:
                        if not isinstance(analysis_id, str) or not re.fullmatch(r"[a-f0-9]{32}", analysis_id):
                            self.send({"id": message.get("id"), "ok": False, "error": "Invalid analysis ID."})
                            continue
                        with self.lock:
                            if analysis_id in self.analyses:
                                self.send({"id": message.get("id"), "ok": False, "error": "Analysis already running."})
                                continue
                            self.analyses[analysis_id] = threading.Event()
                    threading.Thread(target=self.dispatch, args=(message, analysis_id), daemon=True).start()
                elif action == "cancel_analysis":
                    threading.Thread(target=self.dispatch, args=(message,), daemon=True).start()
                else:
                    self.dispatch(message)
        finally:
            self.close()


def main():
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    try:
        Host().run()
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
