---
name: astra-lip-reader
description: Analyze a short 24 fps video clip from Meta Ray-Ban glasses (via VisionClaw) using mouth-cropping and OpenAI GPT-6.3 Astra (video_read) to transcribe speech/lip movements and optionally log results to Home Assistant.
metadata: {"openclaw":{"requires":{"bins":["python3","ffmpeg"],"env":["OPENAI_API_KEY"]},"os":["linux","darwin"]}}
---

# Astra Lip Reader (Meta Ray-Ban + VisionClaw + Home Assistant)

Use this skill when the user asks to read someone's lips, decode what a person just said in a recorded Meta Ray-Ban clip, or inspect the latest buffered clip uploaded by VisionClaw.

## Prerequisites
- `OPENAI_API_KEY` must be configured in `~/.openclaw/openclaw.json` under `skills.entries.astra-lip-reader.env` (or exported in the environment).
- Optional Home Assistant logging: set `HA_URL` (e.g., `http://127.0.0.1:8123`) and `HA_TOKEN` (Home Assistant Long-Lived Access Token).
- Clips uploaded by VisionClaw's phone bridge are saved by default under `~/.openclaw/data/astra-lip-reader/latest.mp4` (or pass an explicit file path).

## Execution Steps
1. Locate the target clip path (use the path provided by the tool call, or default to `~/.openclaw/data/astra-lip-reader/latest.mp4`).
2. Run the analyzer script using the skill's virtual environment:
   ```bash
   ~/.openclaw/skills/astra-lip-reader/.venv/bin/python \
     ~/.openclaw/skills/astra-lip-reader/scripts/lip_read.py \
     "<VIDEO_PATH>" \
     --crop-mouth \
     --json
   ```
   - Add `--silent` **only** if the user explicitly asks for pure silent lip reading (stripping audio). By default, keep the audio track so GPT-6.3 Astra can fuse faint/noisy audio with lip motion.
   - Add `--context "<short hint>"` if the user gave conversational context (e.g., `"ordering coffee at a loud cafe"`).
   - Add `--ha-log` if Home Assistant logging is configured and desired.
3. Read the JSON output:
   - Return the `transcript` concisely so VisionClaw / Gemini Live can speak it back through the Meta Ray-Ban speakers.
   - Include the `confidence` (`high`, `medium`, or `low`) and clearly mention when lip reading is uncertain rather than stating guesses as fact.
