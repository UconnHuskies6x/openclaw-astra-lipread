//
// LipReadClipBuffer.swift
// Drop into samples/CameraAccess/CameraAccess/OpenClaw/
//
// Hardware-accelerated rolling MP4 ring buffer for Meta Ray-Ban DAT frames.
// Taps directly into StreamSessionViewModel.onDecodedFrame(CVPixelBuffer)
// with minimal RAM overhead (uses hardware H.264 AVAssetWriter into rotating
// temp segments so it stays safe even while the iPhone is locked/backgrounded).
//

import AVFoundation
import CoreMedia
import CoreVideo
import Foundation

final class LipReadClipBuffer: @unchecked Sendable {
  static let shared = LipReadClipBuffer()

  /// Duration of each rolling segment in seconds. Two segments are kept,
  /// guaranteeing at least `segmentDuration` seconds of recent video at all times.
  private let segmentDuration: TimeInterval = 6.0
  private let queue = DispatchQueue(label: "com.visionclaw.lipread.ringbuffer", qos: .utility)

  private var writer: AVAssetWriter?
  private var videoInput: AVAssetWriterInput?
  private var adaptor: AVAssetWriterInputPixelBufferAdaptor?
  private var currentSegmentURL: URL?
  private var previousSegmentURL: URL?
  private var segmentStartTime: CMTime?
  private var lastFramePTS: CMTime?
  private var currentSize: CGSize = .zero
  private var segmentIndex: Int = 0
  private var isPausedForExport = false

  private init() {}

  /// Feed every decoded glasses frame from `StreamSessionViewModel.onDecodedFrame`.
  /// Non-blocking on the caller's thread.
  func append(pixelBuffer: CVPixelBuffer) {
    let pts = CMClockGetTime(CMClockGetHostTimeClock())
    queue.async { [weak self] in
      self?.appendLocked(pixelBuffer: pixelBuffer, pts: pts)
    }
  }

  /// Clear buffered segments (call when the glasses stream stops).
  func reset() {
    queue.async { [weak self] in
      guard let self else { return }
      self.tearDownWriterLocked(deleteCurrent: true)
      if let prev = self.previousSegmentURL {
        try? FileManager.default.removeItem(at: prev)
        self.previousSegmentURL = nil
      }
    }
  }

  /// Export the last `seconds` (up to ~2 * segmentDuration) as a single H.264 MP4 file.
  func exportRecentClip(seconds: TimeInterval = 6.0) async throws -> URL {
    let segmentURLs: [URL] = try await withCheckedThrowingContinuation { cont in
      queue.async { [weak self] in
        guard let self else {
          cont.resume(throwing: LipReadBufferError.noFramesBuffered)
          return
        }
        self.isPausedForExport = true
        self.finalizeCurrentSegmentLocked { finishedURL in
          var urls: [URL] = []
          if let prev = self.previousSegmentURL, FileManager.default.fileExists(atPath: prev.path) {
            urls.append(prev)
          }
          if let finishedURL, FileManager.default.fileExists(atPath: finishedURL.path) {
            urls.append(finishedURL)
          }
          self.isPausedForExport = false
          if urls.isEmpty {
            cont.resume(throwing: LipReadBufferError.noFramesBuffered)
          } else {
            cont.resume(returning: urls)
          }
        }
      }
    }

    return try await stitchAndTrim(segments: segmentURLs, tailSeconds: seconds)
  }

  // MARK: - Internal writer loop (must run on `queue`)

  private func appendLocked(pixelBuffer: CVPixelBuffer, pts: CMTime) {
    guard !isPausedForExport else { return }

    let width = CVPixelBufferGetWidth(pixelBuffer)
    let height = CVPixelBufferGetHeight(pixelBuffer)
    guard width > 0, height > 0 else { return }
    let size = CGSize(width: width, height: height)

    // Rotate if dimensions changed (e.g., DAT bandwidth ladder) or segment duration elapsed.
    if let start = segmentStartTime {
      let elapsed = CMTimeGetSeconds(CMTimeSubtract(pts, start))
      if elapsed >= segmentDuration || size != currentSize {
        rotateSegmentLocked(newSize: size, firstPTS: pts)
      }
    } else {
      startNewSegmentLocked(size: size, firstPTS: pts)
    }

    guard let writer,
          writer.status == .writing,
          let videoInput,
          videoInput.isReadyForMoreMediaData,
          let adaptor else {
      return
    }

    if let last = lastFramePTS, CMTimeCompare(pts, last) <= 0 {
      return
    }
    if adaptor.append(pixelBuffer, withPresentationTime: pts) {
      lastFramePTS = pts
    }
  }

  private func startNewSegmentLocked(size: CGSize, firstPTS: CMTime) {
    let dir = FileManager.default.temporaryDirectory
      .appendingPathComponent("visionclaw-lipread", isDirectory: true)
    try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

    segmentIndex &+= 1
    let url = dir.appendingPathComponent("seg_\(segmentIndex).mp4")
    try? FileManager.default.removeItem(at: url)

    do {
      let newWriter = try AVAssetWriter(outputURL: url, fileType: .mp4)
      let settings: [String: Any] = [
        AVVideoCodecKey: AVVideoCodecType.h264,
        AVVideoWidthKey: Int(size.width),
        AVVideoHeightKey: Int(size.height),
        AVVideoCompressionPropertiesKey: [
          AVVideoAverageBitRateKey: 2_500_000,
          AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel,
        ],
      ]
      let input = AVAssetWriterInput(mediaType: .video, outputSettings: settings)
      input.expectsMediaDataInRealTime = true

      let newAdaptor = AVAssetWriterInputPixelBufferAdaptor(
        assetWriterInput: input,
        sourcePixelBufferAttributes: nil
      )

      guard newWriter.canAdd(input) else { return }
      newWriter.add(input)
      guard newWriter.startWriting() else { return }
      newWriter.startSession(atSourceTime: firstPTS)

      self.writer = newWriter
      self.videoInput = input
      self.adaptor = newAdaptor
      self.currentSegmentURL = url
      self.segmentStartTime = firstPTS
      self.lastFramePTS = nil
      self.currentSize = size
    } catch {
      NSLog("[LipRead] Failed to start AVAssetWriter: %@", String(describing: error))
    }
  }

  private func rotateSegmentLocked(newSize: CGSize, firstPTS: CMTime) {
    let finishingWriter = self.writer
    let finishingInput = self.videoInput
    let finishingURL = self.currentSegmentURL
    let oldPrevious = self.previousSegmentURL

    self.writer = nil
    self.videoInput = nil
    self.adaptor = nil
    self.currentSegmentURL = nil
    self.segmentStartTime = nil
    self.lastFramePTS = nil

    if let finishingWriter, let finishingInput, let finishingURL {
      finishingInput.markAsFinished()
      finishingWriter.finishWriting { [weak self] in
        self?.queue.async {
          if let oldPrevious, oldPrevious != finishingURL {
            try? FileManager.default.removeItem(at: oldPrevious)
          }
          self?.previousSegmentURL = finishingURL
        }
      }
    }

    startNewSegmentLocked(size: newSize, firstPTS: firstPTS)
  }

  private func finalizeCurrentSegmentLocked(completion: @escaping (URL?) -> Void) {
    guard let finishingWriter = self.writer,
          let finishingInput = self.videoInput,
          let finishingURL = self.currentSegmentURL else {
      completion(nil)
      return
    }
    self.writer = nil
    self.videoInput = nil
    self.adaptor = nil
    self.currentSegmentURL = nil
    self.segmentStartTime = nil
    self.lastFramePTS = nil

    finishingInput.markAsFinished()
    finishingWriter.finishWriting {
      completion(finishingWriter.status == .completed ? finishingURL : nil)
    }
  }

  private func tearDownWriterLocked(deleteCurrent: Bool) {
    writer?.cancelWriting()
    if deleteCurrent, let url = currentSegmentURL {
      try? FileManager.default.removeItem(at: url)
    }
    writer = nil
    videoInput = nil
    adaptor = nil
    currentSegmentURL = nil
    segmentStartTime = nil
    lastFramePTS = nil
  }

  // MARK: - Stitch & trim to exact trailing window

  private func stitchAndTrim(segments: [URL], tailSeconds: TimeInterval) async throws -> URL {
    let composition = AVMutableComposition()
    guard let compTrack = composition.addMutableTrack(
      withMediaType: .video,
      preferredTrackID: kCMPersistentTrackID_Invalid
    ) else {
      throw LipReadBufferError.exportFailed("Unable to create composition track")
    }

    var cursor = CMTime.zero
    for url in segments {
      let asset = AVURLAsset(url: url)
      let tracks = try await asset.loadTracks(withMediaType: .video)
      guard let track = tracks.first else { continue }
      let duration = try await asset.load(.duration)
      guard duration.isValid, CMTimeGetSeconds(duration) > 0.05 else { continue }
      try compTrack.insertTimeRange(
        CMTimeRange(start: .zero, duration: duration),
        of: track,
        at: cursor
      )
      cursor = CMTimeAdd(cursor, duration)
    }

    let totalSeconds = CMTimeGetSeconds(cursor)
    guard totalSeconds > 0.1 else {
      throw LipReadBufferError.noFramesBuffered
    }

    let startSec = max(0, totalSeconds - tailSeconds)
    let range = CMTimeRange(
      start: CMTime(seconds: startSec, preferredTimescale: 600),
      end: cursor
    )

    let outURL = FileManager.default.temporaryDirectory
      .appendingPathComponent("lipread_export_\(UUID().uuidString).mp4")
    try? FileManager.default.removeItem(at: outURL)

    guard let exporter = AVAssetExportSession(
      asset: composition,
      presetName: AVAssetExportPresetPassthrough
    ) ?? AVAssetExportSession(asset: composition, presetName: AVAssetExportPresetHighestQuality) else {
      throw LipReadBufferError.exportFailed("Unable to create AVAssetExportSession")
    }

    exporter.outputURL = outURL
    exporter.outputFileType = .mp4
    exporter.timeRange = range
    exporter.shouldOptimizeForNetworkUse = true

    await exporter.export()
    if exporter.status == .completed {
      return outURL
    }
    throw LipReadBufferError.exportFailed(exporter.error?.localizedDescription ?? "Unknown export error")
  }
}

enum LipReadBufferError: LocalizedError {
  case noFramesBuffered
  case exportFailed(String)

  var errorDescription: String? {
    switch self {
    case .noFramesBuffered:
      return "No glasses video frames buffered yet. Wait a couple seconds while streaming."
    case .exportFailed(let reason):
      return "Failed to export buffered clip: \(reason)"
    }
  }
}
