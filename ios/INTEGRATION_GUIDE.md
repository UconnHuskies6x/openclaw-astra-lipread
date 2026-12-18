# VisionClaw iOS Integration Guide (Meta Ray-Ban → Raspberry Pi → GPT-6.3 Astra)

These 3 Swift files hook into `Intent-Lab/VisionClaw`'s existing iOS app (`samples/CameraAccess/CameraAccess/`) with minimal edits.

## 1. Add the 3 Swift files to your Xcode project
Copy into `samples/CameraAccess/CameraAccess/` and add to the `CameraAccess` target in Xcode:
- `ios/LipReadClipBuffer.swift` → `CameraAccess/OpenClaw/LipReadClipBuffer.swift`
- `ios/AstraLipReadClient.swift` → `CameraAccess/OpenClaw/AstraLipReadClient.swift`
- `ios/LipReadButtonView.swift` → `CameraAccess/Views/Components/LipReadButtonView.swift`

## 2. Hook the 15–24 fps decoded frames in `StreamSessionViewModel.swift`
Open `samples/CameraAccess/CameraAccess/ViewModels/StreamSessionViewModel.swift`:

1. **(Optional, recommended for lip reading)** Bump `requestedFrameRate` from `15` to `24` (one of Meta DAT's legal values: `2, 7, 15, 24, 30`). If Bluetooth drops quality, switch back to `15`:
   ```swift
   private let requestedFrameRate: UInt = 24
   ```
2. Inside `setupVideoDecoder()`, right next to `self.onDecodedFrame?(pixelBuffer)`, feed the ring buffer:
   ```swift
   self.onDecodedFrame?(pixelBuffer)
   LipReadClipBuffer.shared.append(pixelBuffer: pixelBuffer)
   ```
3. Inside `stopSession()`, clear old temp segments:
   ```swift
   LipReadClipBuffer.shared.reset()
   ```

## 3. Add the trigger button to your call view
Open `samples/CameraAccess/CameraAccess/OpenClaw/LiveKitStreamView.swift` (or `Views/StreamView.swift`) and drop `LipReadButtonView()` into the bottom overlay controls:

```swift
LipReadButtonView()
```

## 4. Point it at your Raspberry Pi
`AstraLipReadClient` automatically reuses your existing **OpenClaw Host** and **OpenClaw Gateway Token** from VisionClaw Settings (connecting to port `18790` on the same host where `clip_receiver.py` runs).

> **Voice-triggered option:** Because `clip_receiver.py` also saves the latest clip to `~/.openclaw/data/astra-lip-reader/latest.mp4`, you can ask Gemini Live / OpenClaw *"Run the astra-lip-reader skill on the latest clip"* anytime after a clip is uploaded—or have `LipReadButtonView` trigger and speak the answer directly through your Ray-Ban Bluetooth speakers.
