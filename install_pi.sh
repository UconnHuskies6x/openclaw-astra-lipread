#!/usr/bin/env bash
set -euo pipefail

SKILL_NAME="astra-lip-reader"
TARGET_DIR="${HOME}/.openclaw/skills/${SKILL_NAME}"
DATA_DIR="${HOME}/.openclaw/data/${SKILL_NAME}"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "==> Installing OpenClaw skill '${SKILL_NAME}' into ${TARGET_DIR}"

if ! command -v python3 >/dev/null 2>&1; then
  echo "ERROR: python3 is required." >&2
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "==> ffmpeg not found; installing via apt-get..."
  sudo apt-get update && sudo apt-get install -y ffmpeg
fi

mkdir -p "${TARGET_DIR}/scripts" "${TARGET_DIR}/models" "${DATA_DIR}"
cp "${SRC_DIR}/SKILL.md" "${TARGET_DIR}/SKILL.md"
cp "${SRC_DIR}/requirements.txt" "${TARGET_DIR}/requirements.txt"
cp "${SRC_DIR}/scripts/lip_read.py" "${TARGET_DIR}/scripts/lip_read.py"
cp "${SRC_DIR}/scripts/clip_receiver.py" "${TARGET_DIR}/scripts/clip_receiver.py"
chmod +x "${TARGET_DIR}/scripts/lip_read.py" "${TARGET_DIR}/scripts/clip_receiver.py"

YUNET_FILE="face_detection_yunet_2023mar.onnx"
if [[ -f "${SRC_DIR}/models/${YUNET_FILE}" ]]; then
  cp "${SRC_DIR}/models/${YUNET_FILE}" "${TARGET_DIR}/models/${YUNET_FILE}"
elif [[ ! -f "${TARGET_DIR}/models/${YUNET_FILE}" ]]; then
  echo "==> Downloading OpenCV YuNet face/mouth landmark model (~228 KB)..."
  curl -fsSL "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/${YUNET_FILE}" \
    -o "${TARGET_DIR}/models/${YUNET_FILE}"
fi

echo "==> Creating Python virtual environment at ${TARGET_DIR}/.venv"
python3 -m venv "${TARGET_DIR}/.venv"
"${TARGET_DIR}/.venv/bin/pip" install --upgrade pip
"${TARGET_DIR}/.venv/bin/pip" install -r "${TARGET_DIR}/requirements.txt"

echo ""
echo "Done! Next steps on your Raspberry Pi:"
echo "1. Add your OPENAI_API_KEY (and optional HA_URL / HA_TOKEN) to ~/.openclaw/openclaw.json:"
cat <<'EOF'
   {
     "skills": {
       "entries": {
         "astra-lip-reader": {
           "enabled": true,
           "env": {
             "OPENAI_API_KEY": "sk-...",
             "HA_URL": "http://127.0.0.1:8123",
             "HA_TOKEN": "<home-assistant-long-lived-token>"
           }
         }
       }
     }
   }
EOF
echo "2. Test with a sample video:"
echo "   ${TARGET_DIR}/.venv/bin/python ${TARGET_DIR}/scripts/lip_read.py /path/to/test.mp4 --crop-mouth --json"
echo "3. Start the VisionClaw clip receiver (port 18790):"
echo "   ${TARGET_DIR}/.venv/bin/python ${TARGET_DIR}/scripts/clip_receiver.py --port 18790"
