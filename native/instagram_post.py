"""Retrieve media from one public Instagram post through yt-dlp metadata."""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import parse_qs, urljoin, urlsplit


TITLE_PREFIX = "__YT_LOCAL_TITLE__"
FILE_PREFIX = "__YT_LOCAL_FILE__"
POST_URL = re.compile(r"https://(?:www\.)?instagram\.com/(p|reel|tv)/([A-Za-z0-9_-]{1,100})/?")
CDN_DOMAINS = ("cdninstagram.com", "fbcdn.net", "instagram.com")
PHOTO_TYPES = {
    "jpg": "image/jpeg", "png": "image/png", "webp": "image/webp",
    "gif": "image/gif", "avif": "image/avif", "heic": "image/heic",
}
VIDEO_EXTENSIONS = {"mp4", "mov", "m4v", "webm"}
AUDIO_EXTENSIONS = {"m4a", "aac", "mp3", "opus", "webm"}
MAX_REDIRECTS = 3
MAX_PHOTO_BYTES = 64 * 1024 * 1024


class PostError(Exception):
    """An error message safe to display in the download panel."""


class QuietLogger:
    def debug(self, message):
        pass

    warning = debug
    error = debug


@dataclass(frozen=True)
class Media:
    index: int
    identity: str
    extension: str
    video: dict | None = None
    photo_url: str | None = None


def canonical_post(url):
    match = POST_URL.fullmatch(url)
    if not match or match[2] == "audio":
        raise PostError("Enter a direct link to an Instagram post, Reel, or video.")
    kind, shortcode = match.groups()
    return f"https://www.instagram.com/{kind}/{shortcode}/", shortcode


def is_cdn_url(url):
    if not isinstance(url, str) or re.search(r"[\x00-\x20\x7f\\]", url):
        return False
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname or ""
        if parsed.scheme != "https" or parsed.username is not None or parsed.port not in (None, 443):
            return False
    except ValueError:
        return False
    return any(hostname == domain or hostname.endswith("." + domain) for domain in CDN_DOMAINS)


def photo_extension(url):
    extension = Path(urlsplit(url).path).suffix.lower().lstrip(".")
    return "jpg" if extension == "jpeg" else extension


def photo_rank(thumbnail):
    transform = parse_qs(urlsplit(thumbnail["url"]).query).get("stp", [""])[0]
    crop = bool(re.match(r"c\d", transform))
    size = re.search(r"(?:^|_)[ps](\d{1,5})x(\d{1,5})(?:_|$)", transform)
    width, height = thumbnail.get("width"), thumbnail.get("height")
    if not (isinstance(width, int) and isinstance(height, int)):
        width, height = map(int, size.groups()) if size else (0, 0)
    # A URL without Instagram's crop or resize transform is the full-size image.
    full_size = bool(transform and not size and not crop)
    area = width * height
    return full_size and area == 0, area, not crop, full_size


def select_media(post):
    entries = post.get("entries") if post.get("_type") in {"playlist", "multi_video"} else [post]
    selected = []
    for index, entry in enumerate(entries or (), 1):
        if not isinstance(entry, dict):
            raise PostError(f"Instagram did not provide item {index} in the post.")
        identity = str(entry.get("id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", identity):
            identity = str(index)
        formats = [item for item in entry.get("formats") or [] if isinstance(item, dict) and item.get("url")]
        videos = [item for item in formats if item.get("ext") in VIDEO_EXTENSIONS and item.get("vcodec") != "none"]
        if videos:
            usable_videos = [item for item in videos if is_cdn_url(item["url"])]
            if not usable_videos:
                raise PostError(f"Instagram did not provide a usable video URL for item {index}.")
            usable = [item for item in formats if item.get("ext") in VIDEO_EXTENSIONS | AUDIO_EXTENSIONS
                      and is_cdn_url(item["url"])]
            extension = "mp4" if any(item["ext"] == "mp4" for item in usable_videos) else usable_videos[0]["ext"]
            video = dict(entry, formats=usable)
            video.pop("requested_formats", None)
            video.pop("requested_downloads", None)
            selected.append(Media(index, identity, extension, video=video))
            continue
        if formats or entry.get("duration") or entry.get("is_video"):
            raise PostError(f"Instagram did not provide a usable video format for item {index}.")

        thumbnails = [thumbnail for thumbnail in entry.get("thumbnails") or [] if isinstance(thumbnail, dict)
                      and is_cdn_url(thumbnail.get("url")) and photo_extension(thumbnail["url"]) in PHOTO_TYPES]
        fallback = entry.get("thumbnail")
        if not thumbnails and is_cdn_url(fallback) and photo_extension(fallback) in PHOTO_TYPES:
            thumbnails = [{"url": fallback}]
        if not thumbnails:
            raise PostError(f"Instagram did not provide a usable photo or video for item {index}.")
        url = max(reversed(thumbnails), key=photo_rank)["url"]
        selected.append(Media(index, identity, photo_extension(url), photo_url=url))
    if not selected:
        raise PostError("Instagram did not provide any photos or videos for this post.")
    return selected


def photo_signature(extension, data):
    if extension == "webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if extension in {"avif", "heic"}:
        brands = {b"avif", b"avis"} if extension == "avif" else {b"heic", b"heix", b"hevc", b"hevx"}
        return data[4:8] == b"ftyp" and bool(brands.intersection(data[i:i + 4] for i in range(8, len(data), 4)))
    signatures = {"jpg": (b"\xff\xd8\xff",), "png": (b"\x89PNG\r\n\x1a\n",), "gif": (b"GIF87a", b"GIF89a")}
    return data.startswith(signatures[extension])


def save_photo(session, media, target):
    if target.is_file() and not target.is_symlink():
        return target
    url = media.photo_url
    for redirects in range(MAX_REDIRECTS + 1):
        if not is_cdn_url(url):
            raise PostError("Instagram returned an invalid image URL.")
        with session.get(url, stream=True, allow_redirects=False, timeout=(8, 15)) as response:
            if response.is_redirect:
                if redirects == MAX_REDIRECTS:
                    raise PostError("The Instagram image server returned too many redirects.")
                url = urljoin(url, response.headers["Location"])
                continue
            response.raise_for_status()
            if response.status_code != 200:
                raise PostError("The Instagram server did not return a complete image.")
            mime = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if mime != PHOTO_TYPES[media.extension]:
                raise PostError("The Instagram server did not return the expected image format.")
            chunks = response.iter_content(chunk_size=128 * 1024)
            first = next(chunks, b"")
            if not photo_signature(media.extension, first[:64]):
                raise PostError("Instagram returned an invalid image file.")
            part = None
            try:
                with tempfile.NamedTemporaryFile(dir=target.parent, prefix=f".{target.stem}.", suffix=".part", delete=False) as stream:
                    part = Path(stream.name)
                    stream.write(first)
                    size = len(first)
                    for chunk in chunks:
                        size += len(chunk)
                        if size > MAX_PHOTO_BYTES:
                            raise PostError("The photo exceeds the 64 MB limit.")
                        stream.write(chunk)
                try:
                    if os.name == "nt":
                        part.rename(target)
                    else:
                        os.link(part, target)
                except FileExistsError:
                    if not target.is_file() or target.is_symlink():
                        raise
                return target
            finally:
                if part is not None:
                    part.unlink(missing_ok=True)
    raise PostError("The Instagram image server returned too many redirects.")


def ydl_options():
    return {"logger": QuietLogger(), "cachedir": False, "noprogress": True,
            "socket_timeout": 15, "retries": 2, "extractor_retries": 1,
            "allowed_extractors": ["Instagram"]}


def save_video(youtube_dl, media, directory, stem, ffmpeg_location):
    completed = []
    options = {
        **ydl_options(), "paths": {"home": str(directory)}, "outtmpl": f"{stem}.%(ext)s",
        "format": "bv[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv[ext=webm]+ba[ext=webm]/b/bv*",
        "merge_output_format": "mp4/webm", "overwrites": False, "windowsfilenames": True,
        "updatetime": False, "post_hooks": [completed.append],
    }
    if ffmpeg_location:
        options["ffmpeg_location"] = ffmpeg_location
    with youtube_dl(options) as downloader:
        downloader.process_ie_result(media.video, download=True)
    for filename in completed:
        path = Path(filename).resolve()
        if path.parent == directory and path.stem == stem and path.suffix[1:].lower() in VIDEO_EXTENSIONS and path.is_file():
            return path
    raise PostError(f"Could not save a usable file for video {media.index}.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Download a public Instagram post")
    parser.add_argument("url")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--analyze", action="store_true")
    action.add_argument("--directory", type=Path)
    parser.add_argument("--ffmpeg-location")
    args = parser.parse_args(argv)

    sys.dont_write_bytecode = True
    os.environ["YTDLP_NO_PLUGINS"] = "1"
    import requests
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    try:
        url, shortcode = canonical_post(args.url)
        try:
            with YoutubeDL({**ydl_options(), "ignore_no_formats_error": True}) as downloader:
                post = downloader.extract_info(url, download=False)
        except DownloadError as error:
            message = str(error).lower()
            if any(term in message for term in ("login", "log in", "sign in", "authentication", "cookie", "rate-limit")):
                raise PostError("Instagram requires sign-in for this post. Choose cookies from an account that can open it.") from None
            raise PostError("Could not read the Instagram post. Check that the link opens in your browser.") from None
        if not isinstance(post, dict):
            raise PostError("Instagram did not return the post data.")
        media = select_media(post)
        title = str(post.get("description") or post.get("title") or "Instagram post")[:500]
        if args.analyze:
            username = str(post.get("channel") or post.get("uploader") or "")[:200]
            payload = [[2, {"description": title, "username": username}]]
            payload.extend([3, "", {"extension": item.extension}] for item in media)
            print(json.dumps(payload, ensure_ascii=False))
            return 0

        directory = args.directory.resolve()
        directory.mkdir(parents=True, exist_ok=True)
        print(TITLE_PREFIX + json.dumps(title, ensure_ascii=False), flush=True)
        with requests.Session() as session:
            session.trust_env = False
            session.headers["Referer"] = "https://www.instagram.com/"
            for item in media:
                stem = f"instagram-{shortcode}-{item.index:02d}-{item.identity}"
                try:
                    path = save_video(YoutubeDL, item, directory, stem, args.ffmpeg_location) if item.video else save_photo(
                        session, item, directory / f"{stem}.{item.extension}")
                except (OSError, requests.RequestException, DownloadError) as error:
                    kind = "video" if item.video else "photo"
                    raise PostError(f"Could not download item {item.index} from the Instagram post ({kind}).") from error
                print(FILE_PREFIX + json.dumps(str(path), ensure_ascii=False), flush=True)
        return 0
    except PostError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    except Exception:
        print("ERROR: Could not process the Instagram post.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
