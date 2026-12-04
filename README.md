# Social Download 1.4.1

Social Download is a Chrome extension for Windows that saves video and audio from YouTube, Instagram, TikTok, Vimeo, Reddit and X. It also saves the media in supported Instagram and TikTok posts, including carousels.

## Install

Requirements are Google Chrome, Python 3.11 or later, FFmpeg and Node.js 22 or later. Add Python, FFmpeg and Node.js to your PATH, or pass their locations to the installer.

1. Extract the full package to a folder you intend to keep.
2. Run **install.cmd**. It installs yt-dlp and gallery-dl in the project's Python environment and registers the native host for your Windows account.
3. Open `chrome://extensions`, enable **Developer mode**, then click **Load unpacked** and select the package's **extension** folder.
4. Pin **Social Download** from Chrome's Extensions menu if you want its button on the toolbar.

The extension ID for this unpacked package is `gichgfcmilldicfopbkdomhpbldomjnn`. If you move the installation, run **install.cmd** from its new location. In Chrome, load the **extension** folder from that location.

**Upgrading an existing installation.** Let the queue finish. Extract the ZIP, then copy the contents of its **Social-Download** folder into your existing installation folder, replacing matching files. Run **install.cmd** and click **Reload** on the extension card in `chrome://extensions`. Reopen the panel to start the updated native host. The extension keeps the same ID and uses the existing preferences and job history.

## Supported links

Replace the placeholders in the examples with the values from the source link.

| Site | Example link pattern | Available modes |
| --- | --- | --- |
| YouTube | `youtube.com/watch?v=VIDEO_ID` or `youtube.com/playlist?list=PLAYLIST_ID` | Video, audio and playlists |
| Instagram | `instagram.com/p/POST_CODE/` or `instagram.com/reel/REEL_CODE/` | Video, audio and original posts |
| TikTok | `tiktok.com/@USERNAME/video/VIDEO_ID` or `tiktok.com/@USERNAME/photo/POST_ID` | Video, audio and original posts |
| Vimeo | `vimeo.com/VIDEO_ID` or `player.vimeo.com/video/VIDEO_ID` | Video and audio |
| Reddit | `reddit.com/r/SUBREDDIT/comments/POST_ID/POST_TITLE/` | Video and audio from supported posts |
| X | `x.com/USERNAME/status/POST_ID` or `twitter.com/USERNAME/status/POST_ID` | Video and audio from supported posts |

## Download

1. Paste an HTTPS link from a supported site, or click the extension button from a supported page. **Analyze** is optional and previews the content and available formats. You can also choose your settings and click **Start download** directly.
2. Choose **Video + audio**, **Audio only** or, for Instagram and TikTok, **Original post**. Video mode offers a maximum resolution and a choice of container. Audio mode offers the source format or conversion to MP3, M4A, WAV, FLAC or Opus. Original post saves the images and videos served by the site.
3. Optionally set a start and/or end time in video or audio mode on any of the six sites. Use seconds (`75.5`), minutes and seconds (`01:15`), or hours, minutes and seconds (`00:01:15`). A blank start means the beginning and a blank end means the end of the source. Trimming uses FFmpeg and re-encodes the selected interval.
4. Choose a destination and click **Start download**. The queue shows progress and opens the destination for completed jobs. Keep Chrome open while the queue runs.

The extension handles direct public Instagram posts using yt-dlp metadata. For TikTok posts, Instagram share links and authenticated Instagram posts, it uses gallery-dl. Available formats and access depend on the platform and the post.

### Content access

Start with **No cookies** for public links. If the site requires a signed-in account, select a browser session under **Access** or choose **Use a cookies.txt file** and select a Netscape-format cookie file. Some sites may require a session even for public posts. Use an account that can open the specific link in the browser.

Chrome and Edge can prevent local tools from reading their cookie databases. A compatible browser session or a Netscape-format cookie file is an alternative. The local tools use the supplied cookies to contact the selected platform and leave the source file intact.

## Update or uninstall

From PowerShell in the installation folder, run:

```powershell
# Verify the native host registration and dependencies
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Check

# Update yt-dlp and gallery-dl in the local environment
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Update

# Install with custom tool locations
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 `
  -PythonPath "C:\Python313\python.exe" `
  -FfmpegPath "C:\ffmpeg\bin\ffmpeg.exe" `
  -NodePath "C:\Program Files\nodejs\node.exe"
```

Run **uninstall.cmd** to remove the native host registration, then remove Social Download from `chrome://extensions`. Downloads and job history remain on disk.

## How it runs

The extension connects to `native/host.py` using Chrome Native Messaging. Downloads and conversions run locally, and the tools connect directly to each platform.

The Windows installer registers `com.gevix.yt_local` under `HKCU\Software\Google\Chrome\NativeMessagingHosts`. Tool paths are in `install/runtime.json`, and preferences and queue history are in `%LOCALAPPDATA%\Gevix\YTLocale`. These paths preserve compatibility with earlier installations.

Technical references are available in the [Chrome Native Messaging documentation](https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging), [yt-dlp documentation](https://github.com/yt-dlp/yt-dlp) and [gallery-dl supported sites](https://github.com/mikf/gallery-dl/blob/master/docs/supportedsites.md).

## Upstream dependencies

The installer fetches yt-dlp with its default and curl-cffi dependencies, plus gallery-dl. FFmpeg and Node.js are supplied by your local installation.

- yt-dlp uses the Unlicense. [yt-dlp license](https://github.com/yt-dlp/yt-dlp/blob/master/LICENSE)
- gallery-dl uses GPL-2.0-only. [gallery-dl project](https://github.com/mikf/gallery-dl)
- yt-dlp-ejs uses the Unlicense and includes MIT and ISC components. It requires a supported JavaScript runtime. [EJS setup and requirements](https://github.com/yt-dlp/yt-dlp/wiki/EJS)
- curl-cffi uses the MIT license. [curl-cffi license](https://github.com/lexiforest/curl_cffi/blob/main/LICENSE)
- Requests uses Apache-2.0. [Requests license](https://github.com/psf/requests/blob/main/LICENSE)
- FFmpeg licensing depends on the selected build and its components. [FFmpeg licensing](https://ffmpeg.org/legal.html)
- Node.js uses the MIT license and includes third-party components documented in its license file. [Node.js license](https://github.com/nodejs/node/blob/main/LICENSE)

## Development checks

```powershell
python -m unittest discover -s tests -v
node --test tests\test_background.js
node tests\test_ui.cjs
.\.venv\Scripts\python.exe tests\smoke_clip_runtime.py
```

The UI check requires Playwright. `tests\smoke_live.py --live` also runs a live YouTube download and checks the resulting streams with ffprobe.
