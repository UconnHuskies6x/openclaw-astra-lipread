#!/usr/bin/env python3
"""
Astra Lip Reader — Mouth-crop preprocessor + OpenAI GPT-6.3 Astra (video_read) analyzer.

Designed to run on a Raspberry Pi (ARM64 Linux) as an OpenClaw skill backing
Meta Ray-Ban smart glasses + VisionClaw + Home Assistant.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


DEFAULT_MODEL = "gpt-6.3-astra"
DEFAULT_CLIP_PATH = Path.home() / ".openclaw" / "data" / "astra-lip-reader" / "latest.mp4"


def check_ffmpeg() -> str:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found on PATH. Install it with: sudo apt-get install -y ffmpeg")
    return ffmpeg


DEFAULT_YUNET_MODEL = Path(__file__).resolve().parent.parent / "models" / "face_detection_yunet_2023mar.onnx"


def detect_mouth_bbox(video_path: Path, sample_frames: int = 12) -> tuple[int, int, int, int] | None:
    """
    Sample frames across the clip and return a smoothed crop box (x, y, w, h)
    centered on the speaker's mouth.

    Primary detector: OpenCV FaceDetectorYN (YuNet) using exact left/right mouth landmarks
    (works on OpenCV 4.8+ and OpenCV 5.x).
    Fallback detector: cv2.CascadeClassifier (OpenCV 4.x only).
    Returns None if no face is detected (caller falls back to full frame).
    """
    import cv2  # type: ignore
    import numpy as np  # type: ignore

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video file: {video_path}")

    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if width <= 0 or height <= 0:
        cap.release()
        return None

    yunet = None
    if hasattr(cv2, "FaceDetectorYN") and DEFAULT_YUNET_MODEL.is_file():
        yunet = cv2.FaceDetectorYN.create(
            str(DEFAULT_YUNET_MODEL), "", (width, height), score_threshold=0.6
        )

    face_cascade = None
    if yunet is None and hasattr(cv2, "CascadeClassifier"):
        cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        cand = cv2.CascadeClassifier(str(cascade_path))
        if not cand.empty():
            face_cascade = cand

    if yunet is None and face_cascade is None:
        cap.release()
        return None

    indices = (
        np.linspace(0, max(frame_count - 1, 0), min(sample_frames, max(frame_count, 1)), dtype=int)
        if frame_count > 0
        else list(range(sample_frames))
    )

    boxes: list[tuple[int, int, int, int]] = []
    for idx in indices:
        if frame_count > 0:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(idx))
        ok, frame = cap.read()
        if not ok or frame is None:
            continue

        if yunet is not None:
            fh_cur, fw_cur = frame.shape[:2]
            yunet.setInputSize((fw_cur, fh_cur))
            _, faces = yunet.detect(frame)
            if faces is None or len(faces) == 0:
                continue
            # Pick the largest (closest) face in frame.
            face = max(faces, key=lambda f: float(f[2]) * float(f[3]))
            face_w, face_h = float(face[2]), float(face[3])
            # YuNet landmarks: [10,11] = right mouth corner, [12,13] = left mouth corner
            mouth_cx = (float(face[10]) + float(face[12])) / 2.0
            mouth_cy = (float(face[11]) + float(face[13])) / 2.0
            crop_w = max(face_w * 0.85, abs(float(face[12]) - float(face[10])) * 2.4, 96.0)
            crop_h = max(face_h * 0.55, crop_w * 0.75, 96.0)
            mx = max(0, int(mouth_cx - crop_w / 2.0))
            my = max(0, int(mouth_cy - crop_h / 2.0))
            mw = min(fw_cur - mx, int(crop_w))
            mh = min(fh_cur - my, int(crop_h))
            if mw >= 32 and mh >= 32:
                boxes.append((mx, my, mw, mh))
        elif face_cascade is not None:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = face_cascade.detectMultiScale(
                gray, scaleFactor=1.15, minNeighbors=4, minSize=(48, 48)
            )
            if len(faces) == 0:
                continue
            fx, fy, fw, fh = max(faces, key=lambda b: int(b[2]) * int(b[3]))
            mx = max(0, int(fx - fw * 0.12))
            my = max(0, int(fy + fh * 0.45))
            mw = min(width - mx, int(fw * 1.24))
            mh = min(height - my, int(fh * 0.65))
            if mw >= 32 and mh >= 32:
                boxes.append((mx, my, mw, mh))

    cap.release()

    if not boxes:
        return None

    arr = np.array(boxes, dtype=float)
    x = int(np.median(arr[:, 0]))
    y = int(np.median(arr[:, 1]))
    w = int(np.median(arr[:, 2]))
    h = int(np.median(arr[:, 3]))

    # Make dimensions even for H.264 yuv420p encoding.
    w = max(64, w - (w % 2))
    h = max(64, h - (h % 2))
    x = max(0, min(x, max(0, width - w)))
    y = max(0, min(y, max(0, height - h)))
    return (x, y, w, h)


def preprocess_clip(
    input_path: Path,
    output_path: Path,
    crop_mouth: bool = True,
    strip_audio: bool = False,
    target_size: int = 384,
    max_seconds: float = 12.0,
) -> dict[str, Any]:
    """
    Optionally crop around the speaker's mouth, cap clip duration to control token cost,
    and re-encode to a clean H.264 MP4 preserving 24 fps (and audio unless strip_audio=True).
    """
    ffmpeg = check_ffmpeg()

    bbox = detect_mouth_bbox(input_path) if crop_mouth else None
    filters: list[str] = []
    if bbox is not None:
        x, y, w, h = bbox
        filters.append(f"crop={w}:{h}:{x}:{y}")
        filters.append(
            f"scale='min({target_size},iw)':'min({target_size},ih)':force_original_aspect_ratio=decrease"
        )
        filters.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")

    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(input_path),
        "-t",
        str(max_seconds),
    ]

    if filters:
        cmd.extend(["-vf", ",".join(filters)])

    cmd.extend(
        [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
        ]
    )

    if strip_audio:
        cmd.append("-an")
    else:
        cmd.extend(["-c:a", "aac", "-b:a", "64k"])

    cmd.append(str(output_path))

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg preprocessing failed:\n{proc.stderr.strip()}")

    return {
        "cropped": bbox is not None,
        "mouth_bbox": list(bbox) if bbox is not None else None,
        "audio_stripped": strip_audio,
        "output_bytes": output_path.stat().st_size,
    }


def build_prompt(context: str | None, silent: bool) -> str:
    mode_note = (
        "This clip has no audio. Use high frame-rate inspection (12-24 fps) via video_read "
        "to carefully inspect lip, jaw, and tongue motion."
        if silent
        else "Use video_read to inspect both the audio track (even if faint or noisy) AND "
        "high frame-rate video frames (10-16 fps) of the speaker's mouth to fuse audio and lip motion."
    )
    ctx_note = f"\nConversational context from the wearer: {context}" if context else ""

    return (
        "You are assisting a Meta Ray-Ban smart glasses wearer by transcribing what the speaker "
        "in this short video clip is saying.\n"
        f"{mode_note}{ctx_note}\n\n"
        "Respond ONLY with a valid JSON object matching this schema:\n"
        "{\n"
        '  "transcript": "best transcription of what was spoken (or empty string if unreadable)",\n'
        '  "confidence": "high | medium | low",\n'
        '  "used_audio": true or false,\n'
        '  "notes": "brief 1-sentence note on clarity, ambiguity, or homophenes"\n'
        "}\n"
        "Be honest about uncertainty. Do not hallucinate words you cannot support from the clip."
    )


def analyze_with_astra(
    video_path: Path,
    model: str = DEFAULT_MODEL,
    context: str | None = None,
    silent: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """
    Upload the preprocessed MP4 via OpenAI Files API (purpose='user_data'),
    invoke GPT-6.3 Astra via the Responses API with the server-executed video_read tool,
    and delete the uploaded file immediately after.
    """
    prompt = build_prompt(context=context, silent=silent)

    request_preview = {
        "model": model,
        "tools": [{"type": "video_read", "execution": "server"}],
        "input": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_video_reference",
                        "execution": "server",
                        "file_id": "<uploaded-file-id>",
                    },
                    {"type": "input_text", "text": prompt},
                ],
            }
        ],
    }

    if dry_run:
        return {
            "dry_run": True,
            "transcript": "[dry-run] API call skipped; preprocessed clip and payload verified.",
            "confidence": "low",
            "used_audio": not silent,
            "notes": "Dry-run mode did not contact OpenAI.",
            "request_preview": request_preview,
        }

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENAI_API_KEY is not set. Export OPENAI_API_KEY or configure it in ~/.openclaw/openclaw.json."
        )

    from openai import OpenAI  # type: ignore

    client = OpenAI(api_key=api_key)
    uploaded_id: str | None = None
    try:
        with video_path.open("rb") as f:
            uploaded = client.files.create(
                file=f,
                purpose="user_data",
                expires_after={"anchor": "created_at", "seconds": 3600},
            )
        uploaded_id = uploaded.id

        response = client.responses.create(
            model=model,
            tools=[{"type": "video_read", "execution": "server"}],
            input=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_video_reference",
                            "execution": "server",
                            "file_id": uploaded_id,
                        },
                        {"type": "input_text", "text": prompt},
                    ],
                }
            ],
        )

        raw_text = (getattr(response, "output_text", None) or "").strip()
        parsed = _parse_json_response(raw_text)
        usage = getattr(response, "usage", None)
        if usage is not None:
            parsed["usage"] = {
                "input_tokens": getattr(usage, "input_tokens", None),
                "output_tokens": getattr(usage, "output_tokens", None),
                "total_tokens": getattr(usage, "total_tokens", None),
            }
        parsed["model"] = model
        return parsed
    finally:
        if uploaded_id:
            try:
                client.files.delete(uploaded_id)
            except Exception:
                # File also has a 1-hour expires_after fallback.
                pass


def _parse_json_response(raw_text: str) -> dict[str, Any]:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict) and "transcript" in data:
            return data
    except json.JSONDecodeError:
        pass
    return {
        "transcript": raw_text,
        "confidence": "low",
        "used_audio": None,
        "notes": "Model returned non-JSON text; passed through verbatim.",
    }


def log_to_home_assistant(result: dict[str, Any]) -> dict[str, Any] | None:
    """
    Publish the latest transcript to Home Assistant as sensor.glasses_lip_read
    if HA_URL and HA_TOKEN are configured.
    """
    ha_url = os.environ.get("HA_URL", "").rstrip("/")
    ha_token = os.environ.get("HA_TOKEN", "")
    if not ha_url or not ha_token:
        return None

    transcript = str(result.get("transcript", ""))
    payload = {
        "state": transcript[:255] if transcript else "unreadable",
        "attributes": {
            "friendly_name": "Glasses Lip Read Transcript",
            "full_transcript": transcript,
            "confidence": result.get("confidence", "low"),
            "notes": result.get("notes", ""),
            "model": result.get("model", DEFAULT_MODEL),
        },
    }
    req = urllib.request.Request(
        f"{ha_url}/api/states/sensor.glasses_lip_read",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {ha_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return {"status": resp.status, "entity": "sensor.glasses_lip_read"}
    except urllib.error.URLError as exc:
        return {"error": str(exc), "entity": "sensor.glasses_lip_read"}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Mouth-crop and analyze a Meta Ray-Ban clip using OpenAI GPT-6.3 Astra (video_read)."
    )
    parser.add_argument(
        "video",
        nargs="?",
        default=str(DEFAULT_CLIP_PATH),
        help=f"Path to input MP4/MOV clip (default: {DEFAULT_CLIP_PATH})",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"OpenAI model ID (default: {DEFAULT_MODEL})")
    parser.add_argument("--crop-mouth", action="store_true", help="Detect face and crop tightly around the mouth")
    parser.add_argument("--silent", action="store_true", help="Strip audio track before uploading (pure lip reading)")
    parser.add_argument("--context", default=None, help="Optional short conversational context hint")
    parser.add_argument("--max-seconds", type=float, default=12.0, help="Max clip duration to analyze (default: 12s)")
    parser.add_argument("--ha-log", action="store_true", help="Also post transcript to Home Assistant sensor.glasses_lip_read")
    parser.add_argument("--dry-run", action="store_true", help="Run preprocessing and print request payload without calling OpenAI")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Print structured JSON output")
    args = parser.parse_args()

    input_path = Path(args.video).expanduser().resolve()
    if not input_path.is_file():
        err = {"error": f"Video file not found: {input_path}"}
        print(json.dumps(err) if args.as_json else err["error"], file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="astra_lipread_") as tmpdir:
        processed_path = Path(tmpdir) / "processed.mp4"
        prep_meta = preprocess_clip(
            input_path=input_path,
            output_path=processed_path,
            crop_mouth=args.crop_mouth,
            strip_audio=args.silent,
            max_seconds=args.max_seconds,
        )
        result = analyze_with_astra(
            video_path=processed_path,
            model=args.model,
            context=args.context,
            silent=args.silent,
            dry_run=args.dry_run,
        )
        result["preprocessing"] = prep_meta

    if args.ha_log:
        result["home_assistant"] = log_to_home_assistant(result)

    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        conf = result.get("confidence", "unknown")
        print(f"[{conf}] {result.get('transcript', '')}")
        if result.get("notes"):
            print(f"Notes: {result['notes']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
