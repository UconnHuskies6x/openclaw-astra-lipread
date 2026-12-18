#!/usr/bin/env python3
"""
Lightweight HTTP clip receiver for Raspberry Pi + OpenClaw + VisionClaw.

Accepts raw MP4 uploads from the VisionClaw phone app (POST /clip), saves them to
~/.openclaw/data/astra-lip-reader/latest.mp4, and optionally analyzes them immediately
with lip_read.py (GPT-6.3 Astra) and logs the transcript to Home Assistant.

Zero third-party dependencies (stdlib http.server).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


DEFAULT_DATA_DIR = Path.home() / ".openclaw" / "data" / "astra-lip-reader"
SCRIPT_PATH = Path(__file__).resolve().parent / "lip_read.py"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB safety cap


class ClipReceiverHandler(BaseHTTPRequestHandler):
    server: "ClipHTTPServer"

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _check_auth(self) -> bool:
        expected = self.server.auth_token
        if not expected:
            return True
        header = self.headers.get("Authorization", "")
        return header == f"Bearer {expected}"

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "latest_clip_exists": (self.server.data_dir / "latest.mp4").is_file(),
                    "dry_run": self.server.dry_run,
                },
            )
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_auth():
            self._send_json(401, {"error": "Unauthorized"})
            return

        parsed = urlparse(self.path)
        if parsed.path != "/clip":
            self._send_json(404, {"error": "Not found. Use POST /clip"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "Invalid Content-Length"})
            return

        if length <= 0 or length > MAX_UPLOAD_BYTES:
            self._send_json(
                413 if length > MAX_UPLOAD_BYTES else 400,
                {"error": f"Upload size must be between 1 byte and {MAX_UPLOAD_BYTES} bytes"},
            )
            return

        raw_bytes = self.rfile.read(length)
        self.server.data_dir.mkdir(parents=True, exist_ok=True)
        clip_path = self.server.data_dir / "latest.mp4"
        tmp_path = self.server.data_dir / ".latest.mp4.tmp"
        tmp_path.write_bytes(raw_bytes)
        tmp_path.replace(clip_path)

        qs = parse_qs(parsed.query)
        analyze = qs.get("analyze", ["true"])[0].lower() != "false"
        silent = qs.get("silent", ["false"])[0].lower() == "true"
        crop_mouth = qs.get("crop_mouth", ["true"])[0].lower() != "false"
        ha_log = qs.get("ha_log", ["true" if os.environ.get("HA_TOKEN") else "false"])[0].lower() == "true"
        context = qs.get("context", [None])[0]

        if not analyze:
            self._send_json(
                200,
                {"saved": str(clip_path), "bytes": len(raw_bytes), "analyzed": False},
            )
            return

        cmd = [self.server.python_bin, str(SCRIPT_PATH), str(clip_path), "--json"]
        if crop_mouth:
            cmd.append("--crop-mouth")
        if silent:
            cmd.append("--silent")
        if ha_log:
            cmd.append("--ha-log")
        if context:
            cmd.extend(["--context", context])
        if self.server.dry_run:
            cmd.append("--dry-run")

        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            self._send_json(
                500,
                {
                    "error": "lip_read.py failed",
                    "stderr": proc.stderr.strip(),
                    "saved": str(clip_path),
                },
            )
            return

        try:
            result = json.loads(proc.stdout)
        except json.JSONDecodeError:
            result = {"transcript": proc.stdout.strip()}

        result["saved"] = str(clip_path)
        self._send_json(200, result)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        sys.stderr.write(f"[clip_receiver] {self.address_string()} - {format % args}\n")


class ClipHTTPServer(ThreadingHTTPServer):
    def __init__(
        self,
        server_address: tuple[str, int],
        data_dir: Path,
        auth_token: str | None,
        python_bin: str,
        dry_run: bool,
    ) -> None:
        super().__init__(server_address, ClipReceiverHandler)
        self.data_dir = data_dir
        self.auth_token = auth_token
        self.python_bin = python_bin
        self.dry_run = dry_run


def main() -> int:
    parser = argparse.ArgumentParser(description="Receive VisionClaw MP4 clips on Raspberry Pi.")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=18790, help="Bind port (default: 18790)")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR), help="Directory for uploaded clips")
    parser.add_argument(
        "--token",
        default=os.environ.get("OPENCLAW_GATEWAY_TOKEN") or os.environ.get("LIPREAD_TOKEN"),
        help="Optional Bearer token (defaults to $OPENCLAW_GATEWAY_TOKEN)",
    )
    parser.add_argument("--python", dest="python_bin", default=sys.executable, help="Python binary for lip_read.py")
    parser.add_argument("--dry-run", action="store_true", help="Pass --dry-run to lip_read.py")
    args = parser.parse_args()

    server = ClipHTTPServer(
        (args.host, args.port),
        data_dir=Path(args.data_dir).expanduser(),
        auth_token=args.token,
        python_bin=args.python_bin,
        dry_run=args.dry_run,
    )
    print(f"Astra clip receiver listening on http://{args.host}:{args.port} (POST /clip, GET /health)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
