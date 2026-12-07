"""Launch the local MediaPipe detector with a live preview for Unity."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import subprocess
import sys
from tempfile import mkdtemp
from threading import Thread
from time import monotonic

import cv2
from mediapipe_bridge import model_path_for_windows


PREVIEW_PORT = 8766
PREVIEW_INTERVAL = 0.08
TOOLS_DIR = Path(__file__).resolve().parent


class PreviewSource:
    def __init__(self, source):
        self.source = source
        self.fps = source.fps
        self.is_live = source.is_live
        self.latest = None
        self.next_preview = 0.0
        self.closed = False

    def read(self):
        sample = self.source.read()
        status, frame, _, _ = sample
        now = monotonic()
        if status != "ok":
            self.latest = None
        elif now >= self.next_preview:
            self.next_preview = now + PREVIEW_INTERVAL
            height, width = frame.shape[:2]
            if width > 480:
                frame = cv2.resize(frame, (480, max(1, round(height * 480 / width))),
                                   interpolation=cv2.INTER_AREA)
            ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 78])
            if ok:
                self.latest = (now, jpeg.tobytes())
        return sample

    def close(self):
        if not self.closed:
            self.closed = True
            self.latest = None
            self.source.close()


class PreviewRequest(BaseHTTPRequestHandler):
    def do_GET(self):
        if (self.path != "/preview.jpg" or
                self.headers.get("Host") != f"127.0.0.1:{PREVIEW_PORT}" or
                self.headers.get("X-Unity-Preview") != "1"):
            self.send_error(404)
            return

        frame = self.server.preview.latest
        if frame is None or monotonic() - frame[0] > 1.5:
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return

        _, jpeg = frame
        try:
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(jpeg)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(jpeg)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def log_message(self, *_):
        pass


def find_windows_camera(ffmpeg, name):
    # FFmpeg and CameraSource use the same DirectShow device ordering.
    listing = subprocess.run(
        [ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
    )
    found = re.findall(r'"([^"]+)" \(video\)', listing.stderr)
    for index, device in enumerate(found):
        if device.casefold() == name.casefold():
            return index

    available = ", ".join(found) or "none"
    raise ValueError(f'Camera "{name}" is not connected. Available cameras: {available}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("detector_dir", nargs="?", type=Path, default=TOOLS_DIR / "MediaPipe",
                        help="Local MediaPipe checkout")
    camera_choice = parser.add_mutually_exclusive_group()
    camera_choice.add_argument("--camera", default=0, type=int)
    camera_choice.add_argument("--camera-name", help="Exact Windows DirectShow camera name")
    parser.add_argument("--clips-dir", type=Path,
                        help="Dedicated output folder for this session's skeleton clips")
    args = parser.parse_args()

    detector_dir = args.detector_dir.resolve()
    if not (detector_dir / "squat_detector.py").is_file():
        parser.error(f"Cannot find squat_detector.py in {detector_dir}")
    sys.path.insert(0, str(detector_dir))
    sys.path.insert(0, str(TOOLS_DIR / "PythonPackages"))
    import imageio_ffmpeg
    import squat_detector

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    camera = args.camera
    if args.camera_name:
        try:
            camera = find_windows_camera(ffmpeg, args.camera_name)
        except (ValueError, subprocess.TimeoutExpired) as error:
            parser.error(str(error))
    with model_path_for_windows(squat_detector), \
            ThreadingHTTPServer(("127.0.0.1", PREVIEW_PORT), PreviewRequest) as server:
        clips_dir = args.clips_dir
        if clips_dir is None:
            clips_root = TOOLS_DIR.parent / "LocalClips"
            clips_root.mkdir(exist_ok=True)
            clips_dir = Path(mkdtemp(prefix="session-", dir=clips_root))
        print(f"Camera: {args.camera_name or 'DirectShow'} (index {camera})\n"
              f"Unity camera preview: port {PREVIEW_PORT}\n"
              f"Skeleton clips: {clips_dir}\n"
              "Keep this window open while playing. Press Ctrl+C to stop the camera.", flush=True)
        source = PreviewSource(squat_detector.CameraSource(camera))
        server.preview = source
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            squat_detector.main([
                "--source", str(camera), "--headless", "--start-now", "--no-turns",
                "--clip-style", "skeleton", "--clips-dir", str(clips_dir.resolve()),
                "--udp", "127.0.0.1:5005", "--cmd-port", "5006",
            ], source=source)
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            source.close()


if __name__ == "__main__":
    main()
