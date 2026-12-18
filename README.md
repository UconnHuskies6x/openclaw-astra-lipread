# OpenClaw Astra Lip Reader (`astra-lip-reader`)

An OpenClaw skill + Raspberry Pi clip receiver that connects **Meta Ray-Ban smart glasses + VisionClaw + Gemini Live + Home Assistant** to **OpenAI GPT-6.3 Astra** (`gpt-6.3-astra`) via the Responses API `video_read` tool.

## How it works

```text
Meta Ray-Ban (24 fps)
   │  Meta DAT SDK
   ▼
VisionClaw (Phone: Gemini Live + 5-10s 24 fps buffer)
   │  POST /clip (MP4 + Bearer token)
   ▼
Raspberry Pi (clip_receiver.py :18790 + OpenClaw :18789)
   │  1. OpenCV face/mouth crop + H.264 encode (ffmpeg)
   │  2. OpenAI Files API (purpose="user_data", 1h TTL) -> GPT-6.3 Astra (video_read)
   │  3. Auto-delete uploaded file + optional Home Assistant sensor.glasses_lip_read update
   ▼
JSON transcript returned to VisionClaw -> spoken back in glasses via Gemini Live
```

## Install on your Raspberry Pi

```bash
chmod +x install_pi.sh
./install_pi.sh
```

## Configure OpenClaw (`~/.openclaw/openclaw.json`)

Add your OpenAI API key (and optional Home Assistant credentials) under `skills.entries.astra-lip-reader`:

```json5
{
  skills: {
    entries: {
      "astra-lip-reader": {
        enabled: true,
        env: {
          OPENAI_API_KEY: "sk-...",
          // Optional: log transcripts to Home Assistant sensor.glasses_lip_read
          HA_URL: "http://127.0.0.1:8123",
          HA_TOKEN: "<your-ha-long-lived-access-token>"
        }
      }
    }
  }
}
```

## CLI Usage

```bash
# Default (keeps faint/noisy audio + crops mouth for best accuracy):
~/.openclaw/skills/astra-lip-reader/.venv/bin/python \
  ~/.openclaw/skills/astra-lip-reader/scripts/lip_read.py \
  clip.mp4 --crop-mouth --ha-log --json

# Pure silent lip reading (strips audio before upload):
~/.openclaw/skills/astra-lip-reader/.venv/bin/python \
  ~/.openclaw/skills/astra-lip-reader/scripts/lip_read.py \
  clip.mp4 --crop-mouth --silent --json

# Offline dry-run (tests mouth-crop + ffmpeg + payload without calling OpenAI):
~/.openclaw/skills/astra-lip-reader/.venv/bin/python \
  ~/.openclaw/skills/astra-lip-reader/scripts/lip_read.py \
  clip.mp4 --crop-mouth --dry-run --json
```

## VisionClaw Clip Receiver API

Start the receiver on the Pi (alongside OpenClaw on port `18789`):

```bash
OPENAI_API_KEY="sk-..." \
OPENCLAW_GATEWAY_TOKEN="your-token" \
~/.openclaw/skills/astra-lip-reader/.venv/bin/python \
  ~/.openclaw/skills/astra-lip-reader/scripts/clip_receiver.py --port 18790
```

Upload a clip from VisionClaw (or test with `curl`):

```bash
curl -X POST "http://<pi-ip>:18790/clip?crop_mouth=true&analyze=true" \
  -H "Authorization: Bearer your-token" \
  -H "Content-Type: video/mp4" \
  --data-binary @test_clip.mp4
```

### Auto-start on Raspberry Pi boot (`systemd`)

`install_pi.sh` installs `~/.config/systemd/user/astra-clip-receiver.service` and creates `~/.openclaw/astra-lip-reader.env` (`chmod 600`).

1. Edit `~/.openclaw/astra-lip-reader.env` with your `OPENAI_API_KEY`, `OPENCLAW_GATEWAY_TOKEN`, and optional `HA_URL` / `HA_TOKEN`.
2. Enable auto-start at boot (including before SSH login):
   ```bash
   sudo loginctl enable-linger "$USER"
   systemctl --user daemon-reload
   systemctl --user enable --now astra-clip-receiver.service
   ```
3. Check logs anytime:
   ```bash
   journalctl --user -u astra-clip-receiver.service -f
   ```

## iOS VisionClaw Integration (`ios/`)

This repo also includes the iPhone-side rolling buffer and upload client tailored for `Intent-Lab/VisionClaw`:
- `ios/LipReadClipBuffer.swift` — Hardware H.264 rolling MP4 ring buffer fed by `StreamSessionViewModel.onDecodedFrame`
- `ios/AstraLipReadClient.swift` — Uploads the last 6s clip to your Raspberry Pi (`:18790/clip`) and speaks the Astra transcript into your Ray-Ban speakers
- `ios/LipReadButtonView.swift` — Drop-in SwiftUI overlay button + transcript banner
- See [`ios/INTEGRATION_GUIDE.md`](ios/INTEGRATION_GUIDE.md) for the exact 3-step Xcode wiring instructions.

