r"""Opt-in media smoke test: FFmpeg + installed yt-dlp, entirely on loopback.

Run explicitly: .venv\Scripts\python.exe tests\smoke_clip_runtime.py
The test generates a ten-second fixture in a temporary directory. No YouTube,
browser profile, user cookies or downloaded media are used.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("clip_smoke_host", ROOT / "native" / "host.py")
host = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(host)


class ClipRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="yt-local-clip-smoke-")
        cls.directory = Path(cls.temporary.name)
        runtime_path = ROOT / "install" / "runtime.json"
        cls.runtime = json.loads(runtime_path.read_text(encoding="utf-8-sig")) if runtime_path.is_file() else {}
        cls.ffmpeg = cls.runtime.get("ffmpeg") or shutil.which("ffmpeg")
        if not cls.ffmpeg:
            raise unittest.SkipTest("FFmpeg is required for this opt-in media test")
        cls.ffprobe = str(Path(cls.ffmpeg).with_name("ffprobe.exe" if sys.platform == "win32" else "ffprobe"))
        cls.python = cls.runtime.get("python") or sys.executable
        cls.source = cls.directory / "fixture.mp4"
        subprocess.run([
            cls.ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
            "testsrc2=duration=10:size=320x180:rate=25", "-f", "lavfi", "-i",
            "sine=frequency=440:duration=10", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", "-crf", "28", "-c:a", "aac", "-movflags", "+faststart",
            "-shortest", str(cls.source),
        ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        cls.audio_source = cls.directory / "fixture-audio.webm"
        subprocess.run([
            cls.ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
            "sine=frequency=440:duration=10", "-vn", "-c:a", "libopus", "-b:a", "128k",
            str(cls.audio_source),
        ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        sources = {"/fixture.mp4": cls.source, "/fixture-audio.webm": cls.audio_source}

        class FixtureHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                self.serve_file(False)

            def do_GET(self):
                self.serve_file(True)

            def serve_file(self, include_body):
                source = sources.get(self.path)
                if source is None:
                    self.send_error(404)
                    return
                length = source.stat().st_size
                start, end = 0, length - 1
                requested = self.headers.get("Range", "")
                match = re.fullmatch(r"bytes=(\d+)-(\d*)", requested)
                if match:
                    start = int(match[1])
                    end = min(int(match[2]), end) if match[2] else end
                    if start > end:
                        self.send_error(416)
                        return
                self.send_response(206 if match else 200)
                self.send_header("Content-Type", "video/webm" if source.suffix == ".webm" else "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                if match:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{length}")
                self.end_headers()
                if include_body:
                    try:
                        with source.open("rb") as stream:
                            stream.seek(start)
                            self.wfile.write(stream.read(end - start + 1))
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.info = cls.directory / "fixture.info.json"
        cls.info.write_text(json.dumps({
            "id": "BaW_jenozKc", "title": "Offline clip fixture", "duration": 10,
            "extractor": "generic", "extractor_key": "Generic", "webpage_url": "https://www.youtube.com/watch?v=BaW_jenozKc",
            "formats": [{
                "format_id": "18", "ext": "mp4", "height": 180, "width": 320, "fps": 25,
                "vcodec": "avc1.42E01E", "acodec": "mp4a.40.2", "protocol": "http",
                "url": f"http://127.0.0.1:{cls.server.server_port}/fixture.mp4",
            }],
        }), encoding="utf-8")
        cls.audio_info = cls.directory / "fixture-audio.info.json"
        cls.audio_info.write_text(json.dumps({
            "id": "BaW_jenozKc", "title": "Offline Opus audio fixture", "duration": 10,
            "extractor": "generic", "extractor_key": "Generic", "webpage_url": "https://www.youtube.com/watch?v=BaW_jenozKc",
            "formats": [{
                "format_id": "251", "ext": "webm", "vcodec": "none", "acodec": "opus",
                "abr": 128, "asr": 48000, "audio_channels": 1, "protocol": "http",
                "url": f"http://127.0.0.1:{cls.server.server_port}/fixture-audio.webm",
            }],
        }), encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        cls.temporary.cleanup()

    def download(self, name, *, source="video", **settings):
        options = host.normalize_options({"download_dir": str(self.directory / name), "metadata": False, **settings})
        command = host.build_command("https://www.youtube.com/watch?v=BaW_jenozKc", options, self.runtime)
        command = [self.python, *command[1:-2], "--load-info-json", str(self.audio_info if source == "audio" else self.info)]
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
                                errors="replace", timeout=45)
        self.assertEqual(result.returncode, 0, result.stdout[-5000:])
        files = [Path(json.loads(line[len(host.FILE_PREFIX):])) for line in result.stdout.splitlines()
                 if line.startswith(host.FILE_PREFIX)]
        return files, result.stdout

    def probe(self, path):
        result = subprocess.run([self.ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", check=True, timeout=15)
        return json.loads(result.stdout)

    def test_fractional_video_clip_has_requested_duration_and_zero_timebase(self):
        files, log = self.download("video", clip_start="2,2", clip_end="4.7", resolution="360", container="mp4")
        self.assertEqual(len(files), 1, log[-5000:])
        info = self.probe(files[0])
        self.assertAlmostEqual(float(info["format"]["duration"]), 2.5, delta=0.15)
        self.assertLess(abs(float(info["format"].get("start_time", 0))), 0.15)
        self.assertEqual(next(stream["codec_name"] for stream in info["streams"] if stream["codec_type"] == "video"), "h264")

    def test_audio_clip_is_an_audio_file_of_requested_length(self):
        files, log = self.download("audio", mode="audio", audio_format="mp3", audio_quality="192", clip_start="00:02.2", clip_end="00:04.7")
        self.assertEqual(len(files), 1, log[-5000:])
        info = self.probe(files[0])
        self.assertTrue(all(stream["codec_type"] == "audio" for stream in info["streams"]))
        self.assertAlmostEqual(float(info["format"]["duration"]), 2.5, delta=0.18)

    def test_opus_audio_only_source_has_exact_clip_duration_after_mp3_conversion(self):
        # Audio-only WebM/Opus needs decoded seeking: packet copy can keep audio
        # preceding the requested start, unlike the combined MP4 fixture above.
        files, log = self.download("opus-audio", source="audio", mode="audio", audio_format="mp3",
                                   audio_quality="192", clip_start="2.2", clip_end="4.7")
        self.assertEqual(len(files), 1, log[-5000:])
        info = self.probe(files[0])
        self.assertTrue(all(stream["codec_type"] == "audio" for stream in info["streams"]))
        self.assertEqual(info["streams"][0]["codec_name"], "mp3")
        self.assertAlmostEqual(float(info["format"]["duration"]), 2.5, delta=0.18)

    def test_mono_opus_clip_supports_default_high_quality(self):
        files, log = self.download("opus-target", source="audio", mode="audio", audio_format="opus",
                                   audio_quality="320", clip_start="2.2", clip_end="4.7")
        self.assertEqual(len(files), 1, log[-5000:])
        info = self.probe(files[0])
        self.assertEqual(info["streams"][0]["codec_name"], "opus")
        self.assertAlmostEqual(float(info["format"]["duration"]), 2.5, delta=0.18)

    def test_open_end_reaches_source_end(self):
        files, log = self.download("open-end", clip_start="8.5", clip_end="", resolution="360")
        self.assertEqual(len(files), 1, log[-5000:])
        self.assertAlmostEqual(float(self.probe(files[0])["format"]["duration"]), 1.5, delta=0.15)

    def test_blank_start_begins_at_zero(self):
        files, log = self.download("open-start", clip_start="", clip_end="2.25", resolution="360")
        self.assertEqual(len(files), 1, log[-5000:])
        self.assertAlmostEqual(float(self.probe(files[0])["format"]["duration"]), 2.25, delta=0.15)

    def test_start_outside_known_duration_produces_no_file(self):
        files, log = self.download("outside", clip_start="11", clip_end="15", resolution="360")
        self.assertEqual(files, [], log[-5000:])


if __name__ == "__main__":
    unittest.main(verbosity=2)
