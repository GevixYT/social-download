r"""Opt-in network smoke: framed host -> YouTube -> MP4/MP3 -> ffprobe.

Run: .venv\Scripts\python tests\smoke_live.py --live
Output is kept under .qa-downloads; user settings/history are never loaded.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import queue
import struct
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Explicitly enable network and sample downloads")
    parser.add_argument("--url", default="https://www.youtube.com/watch?v=jNQXAC9IVRw")
    parser.add_argument("--clip-start", default="")
    parser.add_argument("--clip-end", default="")
    args = parser.parse_args()
    if not args.live:
        parser.error("Use --live to enable the YouTube smoke test.")
    clip = {"clip_start": args.clip_start, "clip_end": args.clip_end}
    runtime = json.loads((ROOT / "install" / "runtime.json").read_text(encoding="utf-8-sig"))
    output_dir = ROOT / ".qa-downloads"
    output_dir.mkdir(exist_ok=True)
    runtime["data_dir"] = str(ROOT / ".qa-state")
    runtime_file = ROOT / ".qa-runtime.json"
    runtime_file.write_text(json.dumps(runtime), encoding="utf-8")
    environment = dict(os.environ, YT_LOCAL_RUNTIME=str(runtime_file))
    process = subprocess.Popen([sys.executable, "-u", str(ROOT / "native" / "host.py")],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment)
    messages = queue.Queue()

    def read():
        try:
            while True:
                header = process.stdout.read(4)
                if not header:
                    return
                size = struct.unpack("<I", header)[0]
                messages.put(json.loads(process.stdout.read(size)))
        finally:
            messages.put({"reader_closed": True})

    threading.Thread(target=read, daemon=True).start()
    serial = 0
    events = []

    def request(action, payload=None):
        nonlocal serial
        serial += 1
        request_id = str(serial)
        data = json.dumps({"id": request_id, "action": action, "payload": payload or {}}).encode()
        process.stdin.write(struct.pack("<I", len(data)) + data)
        process.stdin.flush()
        until = time.monotonic() + 180
        while time.monotonic() < until:
            message = messages.get(timeout=180)
            if message.get("reader_closed"):
                raise AssertionError("Host closed: " + process.stderr.read().decode("utf-8", "replace"))
            if message.get("id") == request_id:
                if not message.get("ok"):
                    raise AssertionError(message.get("error"))
                return message["result"]
            events.append(message)
        raise AssertionError("Request timeout")

    def wait_job(job_id):
        until = time.monotonic() + 240
        while time.monotonic() < until:
            result = request("list")
            job = next(job for job in result["jobs"] if job["id"] == job_id)
            if job["status"] in {"failed", "cancelled"}:
                raise AssertionError(json.dumps(job, ensure_ascii=False))
            if job["status"] == "completed":
                return job
            time.sleep(0.5)
        request("cancel", {"job_id": job_id})
        raise AssertionError("Download timeout")

    try:
        hello = request("hello")
        assert all(hello[name]["available"] for name in ("ytdlp", "ffmpeg", "node")), hello
        print("hello:", hello["ytdlp"]["version"], flush=True)
        info = request("analyze", {"url": args.url})
        assert info["formats"] and info["heights"], info
        print("analyze:", info["title"], info["heights"], flush=True)
        video = request("enqueue", {"url": args.url, "mode": "video", "container": "mp4", "resolution": "360",
                                    "download_dir": str(output_dir), "metadata": True, **clip})
        video = wait_job(video["id"])
        audio = request("enqueue", {"url": args.url, "mode": "audio", "audio_format": "mp3", "audio_quality": "192",
                                    "download_dir": str(output_dir), "metadata": True, **clip})
        audio = wait_job(audio["id"])
        ffprobe = Path(runtime["ffmpeg"]).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
        results = []
        for mode, job in (("video", video), ("audio", audio)):
            path = Path(job["files"][0])
            assert path.is_file() and path.stat().st_size > 1000
            probe = subprocess.run([str(ffprobe), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                                   capture_output=True, encoding="utf-8", check=True)
            streams = json.loads(probe.stdout)["streams"]
            kinds = [s["codec_type"] for s in streams]
            assert "audio" in kinds
            if mode == "video":
                assert "video" in kinds
                assert max(s.get("height", 0) for s in streams) <= 360
                assert path.suffix == ".mp4"
            else:
                assert "video" not in kinds and path.suffix == ".mp3"
            actual_duration = float(json.loads(probe.stdout)["format"]["duration"])
            if args.clip_start or args.clip_end:
                spec = importlib.util.spec_from_file_location("live_clip_host", ROOT / "native" / "host.py")
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                begin = module.parse_timestamp(args.clip_start) or 0
                end = module.parse_timestamp(args.clip_end)
                expected = min(end if end is not None else info["duration"], info["duration"]) - begin
                assert abs(actual_duration - expected) < 0.25, (actual_duration, expected)
            results.append({"mode": mode, "file": str(path), "bytes": path.stat().st_size,
                            "duration": actual_duration,
                            "streams": [{k: s.get(k) for k in ("codec_type", "codec_name", "height", "sample_rate")} for s in streams]})
            print("verified:", mode, path.name, kinds, flush=True)
        report = {"video": info["title"], "versions": {n: hello[n]["version"] for n in ("ytdlp", "ffmpeg", "node")},
                  "results": results, "progress_events": sum(e.get("event") == "job" for e in events)}
        report["clip"] = clip
        report_name = ".qa-live-clip-result.json" if args.clip_start or args.clip_end else ".qa-live-result.json"
        (ROOT / report_name).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False), flush=True)
    finally:
        process.stdin.close()
        process.wait(timeout=20)
        stderr = process.stderr.read().decode("utf-8", "replace")
        if stderr:
            print(stderr, file=sys.stderr)


if __name__ == "__main__":
    main()
