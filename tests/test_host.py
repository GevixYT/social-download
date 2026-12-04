"""Offline regression checks for native messaging, download options and job state."""
from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("yt_local_host", ROOT / "native" / "host.py")
host = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(host)
URL = "https://www.youtube.com/watch?v=BaW_jenozKc"
INSTAGRAM_POST = "https://www.instagram.com/p/Cqvcf6BrGSC/"
TIKTOK_PHOTO = "https://www.tiktok.com/@hullcity/photo/7553302113757990166"
VIMEO_VIDEO = "https://player.vimeo.com/video/13864570"
REDDIT_VIDEO = "https://www.reddit.com/r/aww/comments/90bu6w/"
X_VIDEO = "https://x.com/i/web/status/1790637656616943991"
H264_FILTER = "[vcodec~='^(avc[13]|h264)([.]|$)']"
YOUTUBE_COOKIE_FIXTURE = b"# Netscape HTTP Cookie File\n#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tSYNTHETIC\n"


def options(**changes):
    return host.normalize_options(changes)


class ProtocolTests(unittest.TestCase):
    def test_utf8_round_trip_with_partial_pipe_reads(self):
        output = io.BytesIO()
        value = {"id": "1", "payload": {"text": "caffè 🎬"}}
        host.write_message(output, value)

        class SlowStream(io.BytesIO):
            def read(self, count=-1):
                return super().read(min(count, 2))

        self.assertEqual(host.read_message(SlowStream(output.getvalue())), value)

    def test_clean_eof_differs_from_truncated_message(self):
        self.assertIsNone(host.read_message(io.BytesIO()))
        for value in (b"\x01", struct.pack("<I", 5), struct.pack("<I", 5) + b"{}"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                host.read_message(io.BytesIO(value))

    def test_rejects_unbounded_or_nonobject_messages(self):
        for length in (0, host.MAX_MESSAGE + 1, 0xFFFFFFFF):
            with self.subTest(length=length), self.assertRaises(ValueError):
                host.read_message(io.BytesIO(struct.pack("<I", length)))
        for payload in (b"[]", b"null", b"123", b'"text"', b"\xff"):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                host.read_message(io.BytesIO(struct.pack("<I", len(payload)) + payload))

    def test_output_limit_and_nonfinite_values(self):
        for value in ({"data": "x" * host.MAX_MESSAGE}, {"number": float("nan")}):
            with self.subTest(value_type=list(value)), self.assertRaises(ValueError):
                host.write_message(io.BytesIO(), value)

    def test_real_native_process_uses_only_framed_stdout(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = Path(folder) / "runtime.json"
            runtime.write_text(json.dumps({"data_dir": str(Path(folder) / "state")}), encoding="utf-8")
            incoming = io.BytesIO()
            host.write_message(incoming, {"id": "bad", "action": "unsupported", "payload": {}})
            host.write_message(incoming, {"id": "list", "action": "list", "payload": {}})
            result = subprocess.run([sys.executable, str(ROOT / "native" / "host.py")],
                                    input=incoming.getvalue(), stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=10,
                                    env=dict(os.environ, YT_LOCAL_RUNTIME=str(runtime)))
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
            outgoing = io.BytesIO(result.stdout)
            rejected = host.read_message(outgoing)
            listed = host.read_message(outgoing)
            self.assertEqual(rejected["id"], "bad")
            self.assertFalse(rejected["ok"])
            self.assertEqual(listed["id"], "list")
            self.assertEqual(listed["result"]["jobs"], [])
            self.assertIsNone(host.read_message(outgoing), "unframed launcher/debug output leaked into stdout")


class InputValidationTests(unittest.TestCase):
    def test_youtube_variants_are_canonicalized_and_tracking_removed(self):
        for value in (
            "https://youtu.be/BaW_jenozKc?si=tracking",
            "https://m.youtube.com/watch?v=BaW_jenozKc&t=10",
            "https://music.youtube.com/watch?v=BaW_jenozKc#x",
            "https://www.youtube.com/shorts/BaW_jenozKc",
            "https://youtube.com/live/BaW_jenozKc/",
            "https://youtube.com/embed/BaW_jenozKc",
        ):
            with self.subTest(value=value):
                self.assertEqual(host.validate_url(value), URL)
        self.assertEqual(host.validate_url(URL + "&list=PLabc_123&index=3"), URL + "&list=PLabc_123")
        self.assertEqual(host.validate_url("https://www.youtube.com/playlist?list=PLabc_123"),
                         "https://www.youtube.com/playlist?list=PLabc_123")

    def test_host_allowlist_and_valid_video_ids(self):
        for value in (
            None, "", "--exec=calc", "file:///C:/video.mp4", "javascript:alert(1)",
            "https://youtube.com.evil.test/watch?v=BaW_jenozKc",
            "https://youtube.com@evil.test/watch?v=BaW_jenozKc",
            "https://user:pass@youtube.com/watch?v=BaW_jenozKc",
            "https://youtube.com:8080/watch?v=BaW_jenozKc",
            "https://youtube.com/watch?v=short", "https://youtu.be/BaW_jenozKc/extra",
            URL + "\n--exec=calc", "https://youtube.com/channel/channel_id",
            "https://youtube.com/watch?v=BaW_jenozKc&list=bad%20list",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                host.validate_url(value)

    def test_options_are_allowlisted_and_types_are_strict(self):
        clean = options(extra_args="--exec calc", executable="cmd.exe", url=URL)
        self.assertNotIn("extra_args", clean)
        self.assertNotIn("executable", clean)
        self.assertNotIn("url", clean)
        for change in (
            {"resolution": "1080] / best"}, {"mode": "shell"}, {"container": "exe"},
            {"codec": "--exec calc"}, {"metadata": 1}, {"playlist": "true"},
            {"playlist_limit": True}, {"playlist_limit": 0}, {"playlist_limit": 501},
            {"audio_quality": "999"}, {"cookie_source": "arbitrary"},
            {"subtitle_langs": "en --exec=calc"}, {"download_dir": "relative"},
            {"download_dir": "C:\\bad\npath"}, {"cookie_file": "x\x00y"},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                options(**change)

    def test_cookie_file_must_exist_and_is_not_modified_by_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            cookie = Path(folder) / "cookies.txt"
            with self.assertRaises(ValueError):
                options(cookie_source="file", cookie_file=str(cookie))
            original = b"# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tsecret\n"
            cookie.write_bytes(original)
            settings = options(cookie_source="file", cookie_file=str(cookie))
            instance = object.__new__(host.Host)
            instance.data_dir = Path(folder)
            copied, temporary = instance.cookie_copy(settings)
            self.assertNotEqual(copied["cookie_file"], str(cookie))
            self.assertEqual(temporary.read_bytes(), original)
            temporary.write_text("changed by downloader", encoding="utf-8")
            self.assertEqual(cookie.read_bytes(), original)
            temporary.unlink()

    def test_invalid_codec_container_combination_rejected(self):
        with self.assertRaises(ValueError):
            options(container="webm", codec="h264")


class CommandTests(unittest.TestCase):
    def test_every_resolution_fallback_is_bounded(self):
        for container in ("auto", "mp4", "mkv", "webm"):
            for resolution in host.RESOLUTIONS - {"best"}:
                selector = host.format_selector(options(container=container, resolution=resolution))
                for branch in selector.split("/"):
                    with self.subTest(container=container, resolution=resolution, branch=branch):
                        self.assertIn(f"[height<={resolution}]", branch)

    def test_mp4_prefers_mp4_video_and_m4a_audio(self):
        selector = host.format_selector(options(container="mp4"))
        self.assertIn("[ext=mp4]+ba[ext=m4a]", selector)
        self.assertTrue(all("[ext=mp4]" in branch for branch in selector.split("/")))

    def test_h264_constraint_is_retained_in_fallbacks(self):
        for container in ("auto", "mp4", "mkv"):
            selector = host.format_selector(options(container=container, codec="h264", resolution="1080"))
            self.assertTrue(all(H264_FILTER in branch for branch in selector.split("/")))
            self.assertIn("ba[ext=m4a]", selector)

    def test_commands_ignore_user_config_plugins_and_terminate_options(self):
        command = host.build_command(URL, options(), {"node": "C:\\Tools with spaces\\node.exe", "ffmpeg": "C:\\ffmpeg\\bin\\ffmpeg.exe"})
        self.assertEqual(command[-2:], ["--", URL])
        self.assertIn("--ignore-config", command)
        self.assertIn("--no-plugin-dirs", command)
        self.assertIn("--no-overwrites", command)
        self.assertIn("node:C:\\Tools with spaces\\node.exe", command)
        self.assertTrue(all(isinstance(value, str) for value in command))
        self.assertNotIn("--exec", command)

    def test_quality_changes_cannot_reuse_old_lower_quality_file(self):
        requests = (
            options(resolution="720"), options(resolution="1080"),
            options(resolution="2160"), options(resolution="best"),
            options(resolution="1080", codec="h264"),
            options(resolution="1080", container="mkv"),
            options(resolution="1080", container="webm"),
            options(mode="audio", audio_format="mp3", audio_quality="128"),
            options(mode="audio", audio_format="mp3", audio_quality="320"),
            options(mode="audio", audio_format="mp3", audio_quality="0"),
            options(mode="audio", audio_format="m4a", audio_quality="320"),
            options(mode="audio", audio_format="wav"),
            options(mode="audio", audio_format="flac"),
        )
        templates = [host.output_template(request) for request in requests]
        self.assertEqual(len(set(templates)), len(requests), "changed quality, codec or format must have a separate output name")
        for request, template in zip(requests, templates):
            command = host.build_command(URL, request)
            self.assertEqual(command[command.index("--output") + 1], template)
            self.assertIn("%(id)s", template, "different videos with the same title must remain distinct")
            self.assertIn("%(ext)s", template)
            self.assertEqual(host.output_template(dict(request)), template, "retrying identical settings should resume the same partial file")

    def test_lossless_audio_quality_control_does_not_duplicate_identical_output(self):
        for audio_format in ("best", "wav", "flac"):
            self.assertEqual(host.output_template(options(mode="audio", audio_format=audio_format, audio_quality="128")),
                             host.output_template(options(mode="audio", audio_format=audio_format, audio_quality="320")))

    def test_audio_conversion_and_quality(self):
        for quality, expected in (("0", "0"), ("192", "192K"), ("320", "320K")):
            command = host.build_command(URL, options(mode="audio", audio_format="mp3", audio_quality=quality))
            self.assertEqual(command[command.index("--audio-format") + 1], "mp3")
            self.assertEqual(command[command.index("--audio-quality") + 1], expected)
            self.assertEqual(command[command.index("--format") + 1], "bestaudio/best")
            self.assertNotIn("--remux-video", command)

    def test_opus_quality_stays_within_mono_encoder_limit(self):
        normalized = options(mode="audio", audio_format="opus", audio_quality="320")
        self.assertEqual(normalized["audio_quality"], "256")
        command = host.build_command(URL, normalized)
        self.assertEqual(command[command.index("--audio-quality") + 1], "256K")
        self.assertIn("audio-opus-256k", host.output_template(normalized))

    def test_playlist_is_opt_in_and_limited(self):
        command = host.build_command(URL, options())
        self.assertIn("--no-playlist", command)
        self.assertNotIn("--yes-playlist", command)
        command = host.build_command(URL, options(playlist=True, playlist_limit=7))
        self.assertIn("--yes-playlist", command)
        self.assertEqual(command[command.index("--playlist-end") + 1], "7")

    def test_running_live_is_excluded_from_download(self):
        command = host.build_command(URL, options())
        self.assertEqual(command[command.index("--match-filters") + 1], "!is_live")

    def test_analysis_does_not_download_or_extract_entire_playlist(self):
        command = host.build_command(URL, options(), analyze=True)
        for flag in ("--skip-download", "--dump-single-json", "--no-playlist"):
            self.assertIn(flag, command)
        self.assertEqual(command[command.index("--playlist-items") + 1], "1")
        self.assertNotIn("--no-simulate", command)
        self.assertNotIn("--output", command)

    def test_subtitles_thumbnail_metadata_switches(self):
        command = host.build_command(URL, options(subtitles=True, subtitle_langs="it,en.*", thumbnail=True, metadata=False))
        self.assertEqual(command[command.index("--sub-langs") + 1], "it,en.*")
        self.assertIn("--write-auto-subs", command)
        self.assertIn("--write-thumbnail", command)
        self.assertNotIn("--embed-metadata", command)


class SocialSourceTests(unittest.TestCase):
    def test_instagram_post_reel_and_share_links_are_canonical(self):
        examples = {
            "https://instagram.com/p/Cqvcf6BrGSC?igsh=tracking#x": INSTAGRAM_POST,
            "https://m.instagram.com/mejuri/reels/Chunk8-jurw/?igsh=tracking": "https://www.instagram.com/reel/Chunk8-jurw/",
            "https://instagram.com/tv/BkQjCfsBIzi": "https://www.instagram.com/tv/BkQjCfsBIzi/",
            "https://instagram.com/share/reel/ABC_123?igsh=tracking": "https://www.instagram.com/share/reel/ABC_123/",
            "https://instagram.com/share/ABC_123#x": "https://www.instagram.com/share/ABC_123/",
        }
        for raw, expected in examples.items():
            with self.subTest(raw=raw):
                self.assertEqual(host.validate_url(raw), expected)
                self.assertEqual(host.source_platform(expected), "instagram")

    def test_tiktok_media_and_short_aliases_are_canonical(self):
        examples = {
            "https://m.tiktok.com/@hullcity/photo/7553302113757990166/?_r=1#x": TIKTOK_PHOTO,
            "https://tiktok.com/@memezar/video/7449708266168274208?share_app_id=1233": "https://www.tiktok.com/@memezar/video/7449708266168274208",
            "https://vm.tiktok.com/ZGdhVW3cu/?utm_source=share": "https://vm.tiktok.com/ZGdhVW3cu/",
            "https://vt.tiktok.com/ZGdhVtER2#x": "https://vt.tiktok.com/ZGdhVtER2/",
            "https://tiktok.com/t/ZGdhVtER2": "https://www.tiktok.com/t/ZGdhVtER2/",
            "https://www.tiktok.com/@/photo/7449701420934122785?_r=1": "https://www.tiktok.com/@/photo/7449701420934122785",
        }
        for raw, expected in examples.items():
            with self.subTest(raw=raw):
                self.assertEqual(host.validate_url(raw), expected)
                self.assertEqual(host.source_platform(expected), "tiktok")

    def test_social_rejects_nonmedia_pages_and_deceptive_hosts(self):
        examples = (
            "https://www.instagram.com/mejuri/", "https://www.instagram.com/stories/mejuri/1234/",
            "https://www.instagram.com/reels/audio/1234/", "https://www.instagram.com/reels/audio/",
            "https://www.instagram.com/p/%2Fcode/", "https://www.tiktok.com/@hullcity/",
            "https://www.tiktok.com/@hullcity/video/not-numeric", "https://www.tiktok.com/tag/football",
            "https://vm.tiktok.com/alias/extra", "https://www.tiktok.com/@hullcity/photo/123/extra",
            "https://www.instagram.com.evil.test/p/abc/", "https://evil.test/@hullcity/video/123",
            "https://user:pass@instagram.com/p/abc/", "https://@instagram.com/p/abc/",
            "https://www.tiktok.com:8443/@hullcity/video/123", "https://tiktok.com\\@evil.test/@hullcity/video/123",
            "https://instagram.com@evil.test/p/abc/", "http://127.0.0.1/p/abc/",
        )
        for raw in examples:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                host.validate_url(raw)

    def test_original_post_mode_drops_video_edits_and_playlist_for_social(self):
        for url in (INSTAGRAM_POST, TIKTOK_PHOTO):
            with self.subTest(url=url):
                selected = host.source_options(url, {"mode": "post", "clip_start": "2", "clip_end": "4",
                                                       "playlist": True, "subtitles": True, "thumbnail": True,
                                                       "metadata": True}, host.DEFAULTS)
                self.assertEqual(selected["mode"], "post")
                self.assertIsNone(host.clip_bounds(selected))
                for flag in ("playlist", "subtitles", "thumbnail", "metadata"):
                    self.assertFalse(selected[flag])

    def test_photo_and_instagram_share_require_original_post_mode(self):
        for url in (TIKTOK_PHOTO, "https://www.instagram.com/share/p/ABC_123/"):
            for mode in ("video", "audio"):
                with self.subTest(url=url, mode=mode), self.assertRaisesRegex(ValueError, "(?i)original post"):
                    host.source_options(url, {"mode": mode}, host.DEFAULTS)
        with self.assertRaisesRegex(ValueError, "Instagram and TikTok"):
            host.source_options(URL, {"mode": "post"}, host.DEFAULTS)

    def test_social_video_keeps_quality_and_clip_while_disabling_playlist(self):
        selected = host.source_options(INSTAGRAM_POST, {"mode": "video", "resolution": "1080", "playlist": True,
                                                        "clip_start": "1.2", "clip_end": "3.5"}, host.DEFAULTS)
        self.assertFalse(selected["playlist"])
        self.assertEqual(selected["resolution"], "1080")
        self.assertEqual(host.clip_bounds(selected), (1.2, 3.5))
        youtube = host.source_options(URL, {"playlist": True}, host.DEFAULTS)
        self.assertTrue(youtube["playlist"])

    def test_gallery_command_is_isolated_and_only_reports_final_or_reused_paths(self):
        command = host.build_gallery_command(TIKTOK_PHOTO, options(mode="post"))
        self.assertIn("gallery_dl", command)
        self.assertIn("--config-ignore", command)
        self.assertEqual(command[command.index("--cache-file") + 1], ":memory:")
        self.assertEqual(command[-2:], ["--", TIKTOK_PHOTO])
        self.assertNotIn("--cookies-from-browser", command)
        self.assertNotIn("--cookies", command)
        for event in ("after", "skip"):
            self.assertIn(event + ":" + host.FILE_PREFIX + "{_path.path!j}", command)
        analysis = host.build_gallery_command(TIKTOK_PHOTO, options(mode="post"), analyze=True)
        self.assertIn("--resolve-json", analysis)
        self.assertNotIn("--Print", analysis)
        self.assertNotIn("-D", analysis)

    def test_gallery_browser_cookies_are_scoped_to_requested_platform(self):
        for url, domain in ((INSTAGRAM_POST, "instagram.com"), (TIKTOK_PHOTO, "tiktok.com")):
            command = host.build_gallery_command(url, options(mode="post", cookie_source="firefox"))
            self.assertEqual(command[command.index("--cookies-from-browser") + 1], "firefox/" + domain)
            self.assertIn("extractor.cookies-update=false", command)

    def test_social_video_only_fallback_still_honors_height_codec_and_container(self):
        selected = options(container="mp4", codec="h264", resolution="720")
        for url in (INSTAGRAM_POST, "https://www.tiktok.com/@memezar/video/7449708266168274208"):
            command = host.build_command(url, selected)
            selector = command[command.index("--format") + 1]
            self.assertTrue(selector.endswith("/bv[height<=720][ext=mp4]" + H264_FILTER))
            self.assertIn("+ba[ext=m4a]", selector, "silent fallback must not take priority over audio")
        youtube = host.build_command(URL, selected)
        self.assertNotIn("/bv[", youtube[youtube.index("--format") + 1])

    def test_gallery_preview_counts_only_media_and_keeps_cdn_urls_private(self):
        rows = [
            [2, {"description": "  Gioielli 🎬  ", "username": "mejuri"}],
            [3, "https://cdn.example/photo?secret=example", {"extension": "JPG"}],
            [3, "https://cdn.example/video?secret=example", {"extension": "mp4"}],
            [3, "https://cdn.example/sound?secret=example", {"extension": "mp3"}],
            [6, "https://www.instagram.com/p/unresolved/", {"extension": "jpg"}],
            [3, "malformed"],
        ]
        result = host.gallery_preview(json.dumps(rows), INSTAGRAM_POST)
        self.assertEqual(result["media_count"], 2)
        self.assertEqual(result["title"], "Gioielli 🎬")
        self.assertEqual(result["uploader"], "mejuri")
        self.assertEqual(result["platform"], "instagram")
        self.assertEqual(result["webpage_url"], INSTAGRAM_POST)
        self.assertNotIn("cdn.example", json.dumps(result))
        self.assertNotIn("secret=", json.dumps(result))

    def test_gallery_preview_treats_json_error_as_failure_even_with_zero_exit(self):
        rows = [[-1, {"error": "AbortExtraction", "message": "HTTP redirect to login page (https://www.instagram.com/accounts/login/?secret=example)"}]]
        with self.assertRaisesRegex(ValueError, "Instagram requires.*cookie") as caught:
            host.gallery_preview(json.dumps(rows), INSTAGRAM_POST)
        self.assertNotIn("secret=", str(caught.exception))
        for value in ("[]", "{}", "null", "not JSON"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                host.gallery_preview(value, INSTAGRAM_POST)

    def test_tiktok_login_error_explains_existing_account_access(self):
        detail = host.friendly_error("ERROR: TikTok is requiring login for access to this content", platform="tiktok")
        self.assertRegex(detail, "TikTok requires.*cookie")


class ExtendedSourceTests(unittest.TestCase):
    def test_vimeo_preserves_player_host_unlisted_hash_and_scoped_video_path(self):
        examples = {
            "https://www.vimeo.com/13864570/?autoplay=1#t=1s": "https://vimeo.com/13864570",
            "https://player.vimeo.com/video/13864570?h=012345abcd&autoplay=1#t=1s": VIMEO_VIDEO + "?h=012345abcd",
            "https://vimeo.com/13864570/012345abcd?share=copy": "https://vimeo.com/13864570/012345abcd",
            "https://vimeo.com/channels/tributes/6213729?share=copy": "https://vimeo.com/channels/tributes/6213729",
            "https://vimeo.com/groups/travelhd/videos/22439234/": "https://vimeo.com/groups/travelhd/videos/22439234",
            "https://www.vimeo.com/showcase/3253534/video/119195465/": "https://vimeo.com/showcase/3253534/video/119195465",
        }
        for raw, expected in examples.items():
            with self.subTest(raw=raw):
                self.assertEqual(host.validate_url(raw), expected)
                self.assertEqual(host.source_platform(expected), "vimeo")

    def test_reddit_normalizes_post_hosts_and_preserves_individual_share_links(self):
        examples = {
            "https://old.reddit.com/r/aww/comments/90bu6w?utm_source=share": REDDIT_VIDEO,
            "https://m.reddit.com/comments/90bu6w/?share_id=tracking": "https://www.reddit.com/comments/90bu6w/",
            "https://redd.it/90bu6w?share_id=tracking": "https://www.reddit.com/comments/90bu6w/",
            "https://v.redd.it/gyh95hiqc0b11/#fragment": "https://v.redd.it/gyh95hiqc0b11",
            "https://reddit.com/r/aww/s/sampleAlias?share_id=tracking": "https://www.reddit.com/r/aww/s/sampleAlias/",
        }
        for raw, expected in examples.items():
            with self.subTest(raw=raw):
                self.assertEqual(host.validate_url(raw), expected)
                self.assertEqual(host.source_platform(expected), "reddit")

    def test_x_normalizes_twitter_aliases_and_retains_selected_media_index(self):
        examples = {
            "https://twitter.com/historyinmemes/status/1790637656616943991?s=20#x": X_VIDEO,
            "https://mobile.twitter.com/historyinmemes/status/1790637656616943991/": X_VIDEO,
            "https://m.x.com/i/status/1790637656616943991": X_VIDEO,
            "https://x.com/i/web/status/1790637656616943991?ref=tracking": X_VIDEO,
            "https://x.com/CTVJLaidlaw/status/1600649710662213632/video/2?ref=tracking": "https://x.com/i/web/status/1600649710662213632/video/2",
        }
        for raw, expected in examples.items():
            with self.subTest(raw=raw):
                self.assertEqual(host.validate_url(raw), expected)
                self.assertEqual(host.source_platform(expected), "x")

    def test_rejects_invalid_media_paths_and_deceptive_platform_origins(self):
        for raw in (
            "https://vimeo.com/showcase/3253534", "https://vimeo.com/channels/tributes/", "https://vimeo.com/user123",
            "https://vimeo.com/123/abc", "https://player.vimeo.com/video/123?h=not-hexadecimal",
            "https://player.vimeo.com/123", "https://vimeo.com.evil.invalid/123", "https://vimeo.com:444/123",
            "https://@vimeo.com/123", "https://reddit.com/r/aww/", "https://reddit.com/r/aww/comments/123/title/456/",
            "https://www.reddit.com/r/aww/comments/%2f123/", "https://reddit.com@evil.invalid/comments/test/",
            "https://v.redd.it/sample/DASHPlaylist.mpd", "https://i.redd.it/example.jpg",
            "https://twitter.com/historyinmemes", "https://x.com/search?q=test", "https://x.com/i/spaces/123",
            "https://x.com/example/status/123/video/0", "https://x.com/example/status/123/video/not-numeric",
            "https://x.com.evil.invalid/example/status/123", "https://user:pass@x.com/example/status/123",
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                host.validate_url(raw)

    def test_new_sources_use_video_audio_options_without_gallery_or_playlist(self):
        for url in (VIMEO_VIDEO, REDDIT_VIDEO, X_VIDEO):
            for mode in ("video", "audio"):
                with self.subTest(url=url, mode=mode):
                    selected = host.source_options(url, {"mode": mode, "playlist": True, "resolution": "720",
                                                         "clip_start": "1.2", "clip_end": "3.5"}, host.DEFAULTS)
                    self.assertFalse(selected["playlist"])
                    self.assertEqual(host.clip_bounds(selected), (1.2, 3.5))
                    command = host.build_command(url, selected)
                    self.assertIn("yt_dlp", command)
                    self.assertIn("--no-playlist", command)
                    self.assertNotIn("--yes-playlist", command)
                    self.assertEqual(command[-2:], ["--", url])
                    if mode == "video":
                        selector = command[command.index("--format") + 1]
                        self.assertTrue(all("[height<=720]" in branch for branch in selector.split("/")))
                    else:
                        self.assertIn("--extract-audio", command)
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "Instagram and TikTok"):
                host.source_options(url, {"mode": "post"}, host.DEFAULTS)

    def test_vimeo_and_reddit_authentication_errors_name_platform_and_offer_cookie_guidance(self):
        failures = (
            ("vimeo", "Vimeo", "The web client only works when logged-in"),
            ("reddit", "Reddit", "Account authentication is required"),
        )
        for platform, name, message in failures:
            with self.subTest(platform=platform):
                detail = host.friendly_error(f"ERROR: {message}. See https://example.invalid/help?secret=example", platform=platform)
                self.assertRegex(detail, f"{name}.*requires sign-in.*cookie")
                self.assertNotIn("secret=", detail)


class InstagramAccessTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cookie_file = Path(folder.name) / "synthetic cookies.txt"
        self.cookie_file.write_bytes(YOUTUBE_COOKIE_FIXTURE)
        self.requested = options(mode="post", cookie_source="file", cookie_file=str(self.cookie_file))

    def test_youtube_only_file_uses_public_instagram_without_changing_preferences(self):
        effective, note = host.instagram_access(INSTAGRAM_POST, self.requested)
        self.assertEqual(effective["mode"], "post")
        self.assertEqual(effective["cookie_source"], "none")
        self.assertEqual(effective["cookie_file"], "")
        self.assertIn("public", note)
        self.assertEqual(self.requested["cookie_source"], "file")
        self.assertEqual(self.requested["cookie_file"], str(self.cookie_file))
        self.assertEqual(self.cookie_file.read_bytes(), YOUTUBE_COOKIE_FIXTURE)

    def test_active_and_browser_session_cookie_expiries_preserve_file_access(self):
        for domain, scope, expiry in ((".instagram.com", "TRUE", "0"),
                                      ("www.instagram.com", "FALSE", "4102444800")):
            with self.subTest(domain=domain, expiry=expiry):
                row = f"#HttpOnly_{domain}\t{scope}\t/\tTRUE\t{expiry}\tsessionid\tSYNTHETIC_SESSION\n".encode()
                self.cookie_file.write_bytes(YOUTUBE_COOKIE_FIXTURE + row)
                effective, note = host.instagram_access(INSTAGRAM_POST, self.requested)
                self.assertEqual(effective, self.requested)
                self.assertFalse(note)
                self.assertEqual(self.cookie_file.read_bytes(), YOUTUBE_COOKIE_FIXTURE + row)

    def test_sessionid_must_be_active_and_scoped_to_instagram_requests(self):
        rows = (
            b".instagram.com\tTRUE\t/\tTRUE\t1\tsessionid\tEXPIRED\n",
            b".instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\t\n",
            b".instagram.com.evil.invalid\tTRUE\t/\tTRUE\t0\tsessionid\tOTHER_DOMAIN\n",
            b"i.instagram.com\tFALSE\t/\tTRUE\t0\tsessionid\tOTHER_SUBDOMAIN\n",
            b".instagram.com\tTRUE\t/accounts\tTRUE\t0\tsessionid\tOTHER_PATH\n",
        )
        for row in rows:
            with self.subTest(row=row):
                self.cookie_file.write_bytes(YOUTUBE_COOKIE_FIXTURE + row)
                effective, note = host.instagram_access(INSTAGRAM_POST, self.requested)
                self.assertEqual(effective["cookie_source"], "none")
                self.assertIn("Instagram", note)

    def test_unrelated_platforms_and_browser_sessions_do_not_read_cookie_file(self):
        with patch("builtins.open", side_effect=AssertionError("must not open an unrelated cookie file")):
            for url in (URL, TIKTOK_PHOTO):
                with self.subTest(url=url):
                    self.assertEqual(host.instagram_access(url, self.requested), (self.requested, ""))
            browser = options(mode="post", cookie_source="firefox")
            self.assertEqual(host.instagram_access(INSTAGRAM_POST, browser), (browser, ""))

    def test_malformed_cookie_warning_redacts_full_row_before_reporting(self):
        warning = ("WARNING: skipping cookie file entry due to invalid length 8: "
                   "'.instagram.com\\tTRUE\\t/\\tTRUE\\t0\\tsessionid\\tSYNTHETIC_SECRET\\textra\\n'")
        detail = host.friendly_error(warning + "\nERROR: Instagram redirected to login page", source="file", platform="instagram")
        self.assertNotIn("SYNTHETIC_SECRET", detail)
        self.assertNotIn("sessionid", detail)
        self.assertRegex(detail, "(?i)cookie.*(invalid|malformed)|(invalid|malformed).*cookie")
        self.assertIn("export", detail)


class ClipTests(unittest.TestCase):
    def test_time_input_formats_are_equivalent(self):
        for value in ("62.5", "62,500", "1:02.5", "01:02,500", "0:01:02.5", " 00:01:02.500 "):
            with self.subTest(value=value):
                self.assertEqual(host.parse_timestamp(value), 62.5)
        self.assertEqual(host.parse_timestamp("1:59:59.999"), 7199.999)
        self.assertEqual(host.parse_timestamp("125:30"), 7530)
        self.assertEqual(host.parse_timestamp("0"), 0)
        self.assertIsNone(host.parse_timestamp(" \t "))

    def test_invalid_time_inputs_are_rejected_before_spawn(self):
        for value in (None, True, 12, "-1", "+1", "NaN", "inf", "Infinity", "1e3", "1.2345",
                      "1.2.3", ".5", "1:", "1::2", "00:60", "1:60:00", "00:00:60.1",
                      "1:02:03:04", "1:2.5:3", "--exec calc", "1\n2", "١٢", "1000000000"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                host.parse_timestamp(value)

    def test_blank_bounds_default_to_whole_video(self):
        self.assertIsNone(host.clip_bounds(options()))
        self.assertIsNone(host.clip_bounds(options(clip_start="  ", clip_end="")))
        self.assertEqual(host.clip_bounds(options(clip_start="", clip_end="12")), (0, 12))
        self.assertEqual(host.clip_bounds(options(clip_start="12", clip_end="")), (12, None))

    def test_end_must_be_after_start_including_blank_start(self):
        for start, end in (("1", "1"), ("1.1", "1"), ("", "0"), ("2:00", "01:59.999")):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                options(clip_start=start, clip_end=end)

    def test_canonical_values_are_stored_with_job_options(self):
        result = options(clip_start="00:01:02,500", clip_end="1:30.000")
        self.assertEqual(result["clip_start"], "62.5")
        self.assertEqual(result["clip_end"], "90")

    def test_interval_is_not_inherited_from_previous_video_preferences(self):
        previous = options(clip_start="10", clip_end="20", resolution="1080")
        next_video = host.normalize_options({}, previous)
        self.assertEqual(next_video["clip_start"], "")
        self.assertEqual(next_video["clip_end"], "")
        self.assertEqual(next_video["resolution"], "1080")
        self.assertNotIn("clip_start", host.DEFAULTS)
        self.assertNotIn("clip_end", host.DEFAULTS)

    def test_clip_names_are_separate_from_whole_and_equivalent_inputs_resume_same_file(self):
        whole = host.output_template(options())
        first = host.output_template(options(clip_start="62.500", clip_end="90"))
        equivalent = host.output_template(options(clip_start="01:02,5", clip_end="1:30.000"))
        second = host.output_template(options(clip_start="62.5", clip_end="91"))
        self.assertNotEqual(whole, first)
        self.assertEqual(first, equivalent)
        self.assertNotEqual(first, second)
        self.assertEqual(host.output_template(options(clip_start="", clip_end="12")),
                         host.output_template(options(clip_start="0", clip_end="12")))

    def test_clip_command_has_one_safe_section_and_combined_live_duration_filter(self):
        command = host.build_command(URL, options(clip_start="1:02.5", clip_end="01:30"))
        self.assertEqual(command.count("--download-sections"), 1)
        self.assertEqual(command[command.index("--download-sections") + 1], "*62.5-90")
        self.assertEqual(command.count("--match-filters"), 1, "multiple match filter options are OR and would weaken validation")
        self.assertEqual(command[command.index("--match-filters") + 1], "!is_live & duration >? 62.5")
        self.assertEqual(command[-2:], ["--", URL])

    def test_open_end_uses_inf_and_blank_start_uses_zero(self):
        command = host.build_command(URL, options(clip_start="12"))
        self.assertEqual(command[command.index("--download-sections") + 1], "*12-inf")
        command = host.build_command(URL, options(clip_end="12"))
        self.assertEqual(command[command.index("--download-sections") + 1], "*0-12")

    def test_whole_video_and_analysis_do_not_reencode_or_cut(self):
        for command in (host.build_command(URL, options()),
                        host.build_command(URL, options(clip_start="1", clip_end="2"), analyze=True)):
            self.assertNotIn("--download-sections", command)
            self.assertNotIn("--force-keyframes-at-cuts", command)
            self.assertNotIn("--downloader-args", command)

    def test_precise_video_cuts_use_explicit_container_compatible_encoders(self):
        for container in ("mp4", "mkv", "auto", "webm"):
            command = host.build_command(URL, options(container=container, clip_start="1", clip_end="2"))
            self.assertIn("--force-keyframes-at-cuts", command)
            encoders = command[command.index("--downloader-args") + 1]
            self.assertTrue(encoders.startswith("ffmpeg_o:"))
            if container == "webm":
                self.assertIn("-c:v libvpx-vp9", encoders)
                self.assertIn("-c:a libopus", encoders)
            else:
                self.assertIn("-c:v libx264", encoders)
                self.assertIn("-c:a aac", encoders)

    def test_audio_clip_decodes_exact_seek_instead_of_copying_opus_packets(self):
        command = host.build_command(URL, options(mode="audio", clip_start="1", clip_end="2"))
        self.assertIn("--download-sections", command)
        self.assertIn("--extract-audio", command)
        self.assertIn("--force-keyframes-at-cuts", command,
                      "stream-copy seek on audio-only Opus can produce the wrong clip length")
        encoders = command[command.index("--downloader-args") + 1]
        self.assertNotIn("-c:v", encoders)
        self.assertIn("-vn", encoders, "combined-source fallback must not encode unused video")
        self.assertIn("-b:a 256k", encoders, "mono Opus rejects a 320k intermediate bitrate")

    def test_clip_suppresses_original_chapter_timebase_but_keeps_metadata(self):
        command = host.build_command(URL, options(clip_start="1", clip_end="2", metadata=True))
        self.assertIn("--embed-metadata", command)
        self.assertIn("--no-embed-chapters", command)
        self.assertNotIn("--embed-chapters", command)

    def test_playlist_clips_apply_one_bounded_interval_to_each_item(self):
        command = host.build_command(URL, options(playlist=True, playlist_limit=3, clip_start="1", clip_end="2"))
        self.assertIn("--yes-playlist", command)
        self.assertEqual(command[command.index("--playlist-end") + 1], "3")
        self.assertEqual(command[command.index("--download-sections") + 1], "*1-2")


class SubtitleClipTests(unittest.TestCase):
    SOURCE = (
        "1\r\n00:00:00,000 --> 00:00:01,000\r\nBefore\r\n\r\n"
        "2\r\n00:00:01,500 --> 00:00:03,000\r\nCross start 🎬\r\nSecond line\r\n\r\n"
        "3\r\n00:00:03,200 --> 00:00:05,000\r\nCross end\r\n\r\n"
        "4\r\n00:00:05,000 --> 00:00:08,000\r\nAfter\r\n"
    )

    def test_intersect_rebase_renumber_and_preserve_multiline_text(self):
        self.assertEqual(host.clip_srt(self.SOURCE, 2.2, 4.7),
                         "1\n00:00:00,000 --> 00:00:00,800\nCross start 🎬\nSecond line\n\n"
                         "2\n00:00:01,000 --> 00:00:02,500\nCross end\n")

    def test_cues_touching_clip_boundary_have_no_duration_and_are_dropped(self):
        source = ("1\n00:00:01,000 --> 00:00:02,000\nEnds at start\n\n"
                  "2\n00:00:02,000 --> 00:00:03,000\nInside\n\n"
                  "3\n00:00:03,000 --> 00:00:04,000\nStarts at end\n")
        self.assertEqual(host.clip_srt(source, 2, 3), "1\n00:00:00,000 --> 00:00:01,000\nInside\n")

    def test_open_end_keeps_all_following_cues_and_hours(self):
        source = "42\n01:02:03,400 --> 01:02:04,500\n<i>Hello</i>\n"
        self.assertEqual(host.clip_srt(source, 3600, None), "1\n00:02:03,400 --> 00:02:04,500\n<i>Hello</i>\n")
        self.assertIn("00:00:02,800 --> 00:00:05,800", host.clip_srt(self.SOURCE, 2.2, None))

    def test_empty_intersection_is_valid_empty_sidecar(self):
        self.assertEqual(host.clip_srt(self.SOURCE, 20, 30), "")
        self.assertEqual(host.clip_srt("", 1, 2), "")

    def test_malformed_timecode_cannot_silently_produce_wrong_timing(self):
        with self.assertRaises(ValueError):
            host.clip_srt("1\n00:00:70,000 --> 00:00:80,000\nInvalid\n", 1, 2)

    def test_sidecar_cache_is_idempotent_and_fresh_download_is_trimmed_again(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            instance = object.__new__(host.Host)
            instance.data_dir = root / "state"
            instance.data_dir.mkdir()
            media = root / "Film [video-id] [clip2.2-4.7].mp4"
            media.write_bytes(b"media")
            sidecar = media.with_suffix(".it.srt")
            unrelated = root / "other.it.srt"
            unrelated.write_bytes(self.SOURCE.encode("utf-8"))
            sidecar.write_text(self.SOURCE, encoding="utf-8-sig", newline="")
            settings = options(subtitles=True, clip_start="2.2", clip_end="4.7")
            instance.trim_subtitles(media, settings)
            first = sidecar.read_bytes()
            self.assertEqual(first.decode("utf-8"), host.clip_srt(self.SOURCE, 2.2, 4.7))
            instance.trim_subtitles(media, settings)
            self.assertEqual(sidecar.read_bytes(), first, "retry must not shift an already cut sidecar twice")
            self.assertEqual(unrelated.read_bytes(), self.SOURCE.encode("utf-8"))
            sidecar.write_text(self.SOURCE, encoding="utf-8", newline="")
            instance.trim_subtitles(media, settings)
            self.assertEqual(sidecar.read_bytes(), first, "fresh full-length subtitles must be cut even if cache exists")

    def test_disabled_or_whole_video_subtitles_are_left_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            instance = object.__new__(host.Host)
            instance.data_dir = root
            media = root / "Film.mp4"
            sidecar = root / "Film.en.srt"
            sidecar.write_bytes(self.SOURCE.encode("utf-8"))
            original = sidecar.read_bytes()
            instance.trim_subtitles(media, options(subtitles=False, clip_start="2", clip_end="4"))
            instance.trim_subtitles(media, options(subtitles=True))
            self.assertEqual(sidecar.read_bytes(), original)


class ProgressTests(unittest.TestCase):
    def progress(self, data):
        return host.parse_progress(host.PROGRESS_PREFIX + json.dumps(data))

    def test_progress_estimate_speed_and_clamping(self):
        value = self.progress({"downloaded_bytes": 512, "total_bytes_estimate": 1024, "speed": 2048, "eta": 3.5, "status": "downloading"})
        self.assertEqual(value["progress"], 50)
        self.assertEqual(value["speed"], "2.0 KiB/s")
        self.assertEqual(value["eta"], "3 s")
        self.assertEqual(self.progress({"downloaded_bytes": 500, "total_bytes": 100})["progress"], 100)
        self.assertEqual(self.progress({"downloaded_bytes": 500})["progress"], 0)
        self.assertEqual(self.progress({"status": "finished"})["status"], "processing")

    def test_malformed_progress_is_ignored(self):
        for value in ("ordinary log", host.PROGRESS_PREFIX + "not json",
                      host.PROGRESS_PREFIX + "[]", host.PROGRESS_PREFIX + "null",
                      host.PROGRESS_PREFIX + "1", host.PROGRESS_PREFIX + '{"downloaded_bytes":"bad","total_bytes":1}'):
            with self.subTest(value=value):
                self.assertIsNone(host.parse_progress(value))


class FakeProcess:
    def __init__(self, lines, returncode=0):
        self.stdout = io.StringIO("\n".join(lines) + "\n")
        self.returncode = returncode

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


class JobTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.output = io.BytesIO()
        # Hold the background queue so tests can control launch/cancel ordering.
        with patch.object(host.Host, "work", lambda instance: instance.closed.wait()):
            self.instance = host.Host(input_stream=io.BytesIO(), output_stream=self.output,
                                      data_dir=self.directory.name, runtime={})
        self.addCleanup(self.instance.close)

    def enqueue(self, **changes):
        return self.instance.handle("enqueue", {"url": URL, "download_dir": self.directory.name, **changes})

    def test_invalid_enqueue_never_reaches_queue(self):
        with self.assertRaises(ValueError):
            self.enqueue(url="https://evil.test/x")
        self.assertEqual(self.instance.jobs, [])
        self.assertTrue(self.instance.pending.empty())

    def test_playlist_requires_opt_in(self):
        with self.assertRaises(ValueError):
            self.enqueue(url="https://youtube.com/playlist?list=PLabc_123")

    def test_cookie_picker_returns_absolute_path_with_spaces_and_unicode(self):
        cookie_file = Path(self.directory.name) / "cookie già esportati.txt"
        dialog = Mock()
        dialog.filedialog.askopenfilename.return_value = cookie_file.as_posix()
        with patch.dict(sys.modules, {"tkinter": dialog}):
            for header in (b"# Netscape HTTP Cookie File\r\n", b"# HTTP Cookie File\n"):
                with self.subTest(header=header):
                    cookie_file.write_bytes(header)
                    result = self.instance.handle("choose_cookie_file", {})
                    self.assertEqual(result, {"path": str(cookie_file)})
                    self.assertEqual(cookie_file.read_bytes(), header)
        self.assertEqual(dialog.Tk.return_value.destroy.call_count, 2)

    def test_cookie_picker_cancellation_and_invalid_format(self):
        cookie_file = Path(self.directory.name) / "cookies.txt"
        cookie_file.write_text("{}", encoding="utf-8")
        dialog = Mock()
        dialog.filedialog.askopenfilename.side_effect = ["", str(cookie_file)]
        with patch.dict(sys.modules, {"tkinter": dialog}):
            self.assertEqual(self.instance.handle("choose_cookie_file", {}), {"path": ""})
            with self.assertRaisesRegex(ValueError, "Netscape"):
                self.instance.handle("choose_cookie_file", {})
        self.assertEqual(dialog.Tk.return_value.destroy.call_count, 2)

    @unittest.skipUnless(os.name == "nt", "Windows shell integration")
    def test_open_folder_uses_current_unsaved_destination_without_saving_it(self):
        saved = Path(self.directory.name) / "saved preference"
        edited = Path(self.directory.name) / "current unsaved destination"
        self.instance.settings["download_dir"] = str(saved)
        with patch.object(host.os, "startfile") as startfile:
            result = self.instance.handle("open_folder", {"download_dir": str(edited)})
            startfile.assert_called_once_with(str(edited))
            with self.assertRaises(ValueError):
                self.instance.handle("open_folder", {"download_dir": "relative destination"})
            self.assertEqual(startfile.call_count, 1)
        self.assertEqual(result["path"], str(edited))
        self.assertTrue(edited.is_dir())
        self.assertFalse(saved.exists())
        self.assertEqual(self.instance.settings["download_dir"], str(saved))

    def test_clip_interval_stays_in_job_but_not_saved_preferences(self):
        self.instance.handle("settings", {"settings": {"resolution": "1080", "clip_start": "1", "clip_end": "2"}})
        self.assertNotIn("clip_start", self.instance.settings)
        self.assertNotIn("clip_end", self.instance.settings)
        queued = self.enqueue(clip_start="1:02,5", clip_end="1:30")
        self.assertEqual(queued["options"]["clip_start"], "62.5")
        self.assertEqual(queued["options"]["clip_end"], "90")
        next_job = self.enqueue()
        self.assertEqual(next_job["options"]["clip_start"], "")
        self.assertEqual(next_job["options"]["clip_end"], "")

    def test_post_mode_stays_in_social_job_without_replacing_saved_audio_mode(self):
        self.instance.handle("settings", {"settings": {"mode": "audio", "audio_format": "flac"}})
        saved = self.instance.handle("settings", {"settings": {"mode": "post"}})
        self.assertEqual(saved["mode"], "audio")
        self.assertEqual(saved["audio_format"], "flac")
        queued = self.enqueue(url=TIKTOK_PHOTO, mode="post")
        self.assertEqual(queued["platform"], "tiktok")
        self.assertEqual(queued["options"]["mode"], "post")
        self.assertEqual(self.enqueue()["options"]["mode"], "audio")
        state = json.loads((Path(self.directory.name) / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["settings"]["mode"], "audio")

    def test_instagram_post_analysis_and_download_with_youtube_cookie_file_use_public_worker(self):
        directory = Path(self.directory.name)
        cookie_file = directory / "youtube-only.txt"
        cookie_file.write_bytes(YOUTUBE_COOKIE_FIXTURE)
        request = {"url": INSTAGRAM_POST, "mode": "post", "cookie_source": "file", "cookie_file": str(cookie_file)}
        preview = Mock(returncode=0)
        preview.communicate.return_value = (json.dumps([[3, "", {"extension": "jpg"}]]), "")
        photo = directory / "foto.jpg"
        photo.write_bytes(b"synthetic media")
        download = FakeProcess([host.FILE_PREFIX + json.dumps(str(photo))])
        with patch.object(host.subprocess, "Popen", side_effect=[preview, download]) as spawn:
            analyzed = self.instance.analyze(request)
            self.enqueue(**request)
            job = self.instance.jobs[0]
            self.instance.run_job(job)
        self.assertEqual(spawn.call_count, 2)
        for call in spawn.call_args_list:
            command = call.args[0]
            self.assertTrue(any(arg.endswith("instagram_post.py") for arg in command))
            self.assertNotIn("--cookies", command)
            self.assertNotIn(str(cookie_file), command)
        self.assertEqual(analyzed["media_count"], 1)
        self.assertIn("public", analyzed["access_note"])
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["access_note"], analyzed["access_note"])
        self.assertEqual(job["options"]["cookie_source"], "file")
        self.assertEqual(cookie_file.read_bytes(), YOUTUBE_COOKIE_FIXTURE)

    def test_gallery_job_records_unique_post_media_only_inside_destination(self):
        root = Path(self.directory.name)
        destination = root / "Post download"
        destination.mkdir()
        photo = destination / "foto.jpg"
        video = destination / "video.mp4"
        other = destination / "private.json"
        outside = root / "outside.jpg"
        for file in (photo, video, other, outside):
            file.write_bytes(b"fixture")
        self.enqueue(url=TIKTOK_PHOTO, mode="post", download_dir=str(destination))
        job = self.instance.jobs[0]
        process = FakeProcess([host.FILE_PREFIX + json.dumps(str(file)) for file in (photo, photo, other, outside, video)])
        with patch.object(host.subprocess, "Popen", return_value=process):
            self.instance.run_job(job)
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["files"], [str(photo), str(video)])
        self.assertEqual(job["file_count"], 2)

    def test_gallery_zero_exit_without_media_surfaces_login_error(self):
        self.enqueue(url=TIKTOK_PHOTO, mode="post")
        job = self.instance.jobs[0]
        process = FakeProcess(["[tiktok][error] AuthorizationError: HTTP redirect to login page ('https://www.tiktok.com/login?secret=example')"])
        with patch.object(host.subprocess, "Popen", return_value=process):
            self.instance.run_job(job)
        self.assertEqual(job["status"], "failed")
        self.assertRegex(job["error"], "TikTok requires.*cookie")
        self.assertNotIn("secret=", job["error"])

    def test_cancelled_queued_job_never_starts(self):
        queued = self.enqueue()
        cancelled = self.instance.handle("cancel", {"job_id": queued["id"]})
        self.assertEqual(cancelled["status"], "cancelled")
        with patch.object(host.subprocess, "Popen") as popen:
            self.instance.run_job(self.instance.jobs[0])
            popen.assert_not_called()
        self.assertEqual(self.instance.handle("cancel", {"job_id": queued["id"]})["status"], "cancelled")

    def test_complete_requires_existing_output_file(self):
        self.enqueue()
        job = self.instance.jobs[0]
        output = Path(self.directory.name) / "Video [BaW_jenozKc].mp4"
        output.write_bytes(b"media")
        process = FakeProcess([host.TITLE_PREFIX + json.dumps("Titolo 🎬"),
                               host.FILE_PREFIX + json.dumps(str(output))])
        with patch.object(host.subprocess, "Popen", return_value=process):
            self.instance.run_job(job)
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["progress"], 100)
        self.assertEqual(job["title"], "Titolo 🎬")
        self.assertEqual(job["files"], [str(output)])
        saved = json.loads((Path(self.directory.name) / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["jobs"][0]["status"], "completed")

    def test_success_without_file_is_failure(self):
        self.enqueue()
        job = self.instance.jobs[0]
        with patch.object(host.subprocess, "Popen", return_value=FakeProcess([])):
            self.instance.run_job(job)
        self.assertEqual(job["status"], "failed")
        self.assertTrue(job["error"])

    def test_failed_process_keeps_error_and_is_never_completed(self):
        self.enqueue()
        job = self.instance.jobs[0]
        with patch.object(host.subprocess, "Popen", return_value=FakeProcess(["ERROR: Requested format is not available"], 1)):
            self.instance.run_job(job)
        self.assertEqual(job["status"], "failed")
        self.assertIn("codec", job["error"])
        self.assertEqual(job["files"], [])

    def test_running_cancellation_terminates_process_and_preserves_cancelled_state(self):
        self.enqueue()
        job = self.instance.jobs[0]
        reading = threading.Event()
        release = threading.Event()

        class BlockingLines:
            def __iter__(self):
                reading.set()
                if not release.wait(3):
                    raise TimeoutError("test did not release fake downloader")
                yield host.PROGRESS_PREFIX + '{"downloaded_bytes":100,"total_bytes":100}'

        process = FakeProcess([])
        process.stdout = BlockingLines()

        def terminate(value):
            self.assertIs(value, process)
            process.returncode = 1
            release.set()

        with patch.object(host.subprocess, "Popen", return_value=process), patch.object(host, "stop_process", side_effect=terminate) as stop:
            runner = threading.Thread(target=self.instance.run_job, args=(job,))
            runner.start()
            try:
                self.assertTrue(reading.wait(3), "downloader did not start")
                self.instance.handle("cancel", {"job_id": job["id"]})
            finally:
                release.set()
                runner.join(timeout=3)
            self.assertFalse(runner.is_alive())
            stop.assert_called()
        self.assertEqual(job["status"], "cancelled")
        self.assertNotIn(job["id"], self.instance.processes)

    def test_many_playlist_files_keep_accurate_count_and_bounded_history(self):
        self.enqueue(playlist=True)
        job = self.instance.jobs[0]
        files = [Path(self.directory.name) / f"Video {i}.mp4" for i in range(20)]
        for path in files:
            path.write_bytes(b"media")
        process = FakeProcess([host.FILE_PREFIX + json.dumps(str(path)) for path in files])
        with patch.object(host.subprocess, "Popen", return_value=process):
            self.instance.run_job(job)
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["file_count"], 20)
        self.assertLessEqual(len(job["files"]), 5)
        self.assertTrue(all(Path(path).is_file() for path in job["files"]))

    def test_progress_parsed_during_cancel_cannot_revive_job(self):
        self.enqueue()
        job = self.instance.jobs[0]
        parsing = threading.Event()
        release = threading.Event()
        process = FakeProcess([host.PROGRESS_PREFIX + '{}'])

        def parse_after_cancellation(line):
            parsing.set()
            if not release.wait(3):
                raise TimeoutError("test did not release progress parser")
            return {"status": "running", "progress": 50, "detail": "late progress"}

        with patch.object(host.subprocess, "Popen", return_value=process), \
                patch.object(host, "parse_progress", side_effect=parse_after_cancellation), \
                patch.object(host, "stop_process"):
            runner = threading.Thread(target=self.instance.run_job, args=(job,))
            runner.start()
            try:
                self.assertTrue(parsing.wait(3), "download did not reach progress parsing")
                self.instance.handle("cancel", {"job_id": job["id"]})
            finally:
                release.set()
                runner.join(timeout=3)
            self.assertFalse(runner.is_alive())
        self.assertEqual(job["status"], "cancelled", "late progress must not revive a cancelled download")

    def test_snapshot_omits_old_terminal_entries_before_message_limit(self):
        self.instance.jobs = [{"id": str(index), "status": "completed", "error": "x" * 10000}
                              for index in range(100)]
        self.instance.jobs.append({"id": "active", "status": "running"})
        value = self.instance.snapshot()
        self.assertLess(len(json.dumps(value).encode("utf-8")), host.MAX_MESSAGE)
        self.assertEqual(value["jobs"][-1]["id"], "active")
        self.assertEqual(len(self.instance.jobs), 101, "view truncation must not erase persisted history")

    def test_analysis_cannot_spawn_during_shutdown(self):
        self.instance.closed.set()
        with patch.object(host.subprocess, "Popen") as popen, self.assertRaises(ValueError):
            self.instance.analyze({"url": URL})
        popen.assert_not_called()

    def test_analysis_with_a_cookie_file_uses_a_shorter_timeout_and_fewer_retries(self):
        source = Path(self.directory.name) / "synthetic.txt"
        source.write_bytes(YOUTUBE_COOKIE_FIXTURE)
        process = Mock(returncode=0)
        process.communicate.side_effect = subprocess.TimeoutExpired("yt_dlp", 60)
        payload = {"url": URL, "cookie_source": "file", "cookie_file": str(source)}
        with patch.object(host.subprocess, "Popen", return_value=process) as popen, \
                patch.object(host, "stop_process") as stop:
            with self.assertRaisesRegex(ValueError, "timed out after 60 seconds"):
                self.instance.analyze(payload)
        process.communicate.assert_called_once_with(timeout=60)
        stop.assert_called_once_with(process)
        command = popen.call_args.args[0]
        self.assertEqual(command[command.index("--retries") + 1], "1")
        self.assertEqual(command[command.index("--extractor-retries") + 1], "1")
        self.assertEqual(source.read_bytes(), YOUTUBE_COOKIE_FIXTURE)
        self.assertEqual(list(source.parent.glob("yt-locale-cookies-*.txt")), [])
        download = host.build_command(URL, options(cookie_source="file", cookie_file=str(source)))
        self.assertEqual(download[download.index("--retries") + 1], "3")

    def test_cancel_analysis_stops_its_process_and_discards_the_result(self):
        analysis_id = "a" * 32
        token = "analysis-" + analysis_id
        self.instance.analyses[analysis_id] = threading.Event()
        started = threading.Event()
        finished = threading.Event()
        process = Mock(returncode=0)

        def finish_after_cancel(timeout):
            started.set()
            if not finished.wait(3):
                raise TimeoutError("test did not cancel analysis")
            return '{"title": "Superseded preview"}', ""

        process.communicate.side_effect = finish_after_cancel
        request = {"action": "analyze", "id": "request", "payload": {"url": URL}}
        with patch.object(host.subprocess, "Popen", return_value=process), \
                patch.object(host, "stop_process", side_effect=lambda proc: finished.set()) as stop:
            runner = threading.Thread(target=self.instance.dispatch, args=(request, analysis_id))
            runner.start()
            try:
                self.assertTrue(started.wait(3))
                result = self.instance.handle("cancel_analysis", {"analysis_id": analysis_id})
                self.assertEqual(result, {"cancelled": True})
                stop.assert_called_once_with(process)
            finally:
                finished.set()
                runner.join(3)
        self.assertFalse(runner.is_alive())
        self.assertNotIn(token, self.instance.processes)
        self.assertNotIn(analysis_id, self.instance.analyses)
        self.output.seek(0)
        self.assertEqual(host.read_message(self.output), {"id": "request", "ok": False, "error": "Analysis cancelled."})

    def test_restart_marks_unfinished_jobs_interrupted(self):
        queued = self.enqueue()
        self.instance.close()
        with patch.object(host.Host, "work", lambda instance: instance.closed.wait()):
            restored = host.Host(input_stream=io.BytesIO(), output_stream=io.BytesIO(),
                                 data_dir=self.directory.name, runtime={})
        self.addCleanup(restored.close)
        self.assertEqual(restored.jobs[0]["id"], queued["id"])
        self.assertEqual(restored.jobs[0]["status"], "failed")
        self.assertIn("retry", restored.jobs[0]["error"].lower())


if __name__ == "__main__":
    unittest.main()
