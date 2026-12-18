//
// AstraLipReadClient.swift
// Drop into samples/CameraAccess/CameraAccess/OpenClaw/
//
// Uploads a buffered MP4 clip from LipReadClipBuffer to the Raspberry Pi
// clip_receiver.py endpoint (port 18790) using VisionClaw's existing
// OpenClaw host and gateway token from GeminiConfig.
//

import AVFoundation
import Combine
import Foundation

struct AstraLipReadResponse: Decodable {
  let transcript: String
  let confidence: String?
  let notes: String?
  let usedAudio: Bool?

  enum CodingKeys: String, CodingKey {
    case transcript
    case confidence
    case notes
    case usedAudio = "used_audio"
  }
}

enum AstraLipReadError: LocalizedError {
  case invalidURL
  case serverError(Int, String)

  var errorDescription: String? {
    switch self {
    case .invalidURL:
      return "Invalid Raspberry Pi clip receiver URL. Check OpenClaw Host in Settings."
    case .serverError(let code, let body):
      return "Raspberry Pi returned HTTP \(code): \(body)"
    }
  }
}

@MainActor
final class AstraLipReadClient: ObservableObject {
  static let shared = AstraLipReadClient()

  @Published private(set) var isAnalyzing = false
  @Published private(set) var lastTranscript: String?
  @Published private(set) var lastConfidence: String?
  @Published private(set) var lastError: String?

  /// Port running scripts/clip_receiver.py on your Raspberry Pi.
  var receiverPort: Int = 18790

  private let synthesizer = AVSpeechSynthesizer()

  private init() {}

  /// Export the last `seconds` from the glasses ring buffer, upload to the Pi,
  /// run GPT-6.3 Astra lip reading, and optionally speak the result to the glasses.
  func readRecentLips(
    seconds: TimeInterval = 6.0,
    silent: Bool = true,
    context: String? = nil,
    speakResult: Bool = true
  ) async {
    guard !isAnalyzing else { return }
    isAnalyzing = true
    lastError = nil
    defer { isAnalyzing = false }

    do {
      let clipURL = try await LipReadClipBuffer.shared.exportRecentClip(seconds: seconds)
      defer { try? FileManager.default.removeItem(at: clipURL) }

      let response = try await uploadClip(
        fileURL: clipURL,
        silent: silent,
        context: context
      )
      lastTranscript = response.transcript
      lastConfidence = response.confidence

      if speakResult {
        let spoken = response.transcript.isEmpty
          ? "I couldn't read their lips clearly."
          : response.transcript
        speak(spoken)
      }
    } catch {
      lastError = error.localizedDescription
      NSLog("[LipRead] Error: %@", error.localizedDescription)
    }
  }

  private func uploadClip(
    fileURL: URL,
    silent: Bool,
    context: String?
  ) async throws -> AstraLipReadResponse {
    // Reuse OpenClaw host from VisionClaw Settings (e.g. "http://raspberrypi.local")
    let rawHost = GeminiConfig.openClawHost.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
    guard var components = URLComponents(string: "\(rawHost):\(receiverPort)/clip") else {
      throw AstraLipReadError.invalidURL
    }
    var queryItems = [
      URLQueryItem(name: "crop_mouth", value: "true"),
      URLQueryItem(name: "analyze", value: "true"),
      URLQueryItem(name: "silent", value: silent ? "true" : "false"),
    ]
    if let context, !context.isEmpty {
      queryItems.append(URLQueryItem(name: "context", value: context))
    }
    components.queryItems = queryItems

    guard let url = components.url else {
      throw AstraLipReadError.invalidURL
    }

    let videoData = try Data(contentsOf: fileURL)
    var request = URLRequest(url: url)
    request.httpMethod = "POST"
    request.timeoutInterval = 90
    request.setValue("video/mp4", forHTTPHeaderField: "Content-Type")
    let token = GeminiConfig.openClawGatewayToken
    if !token.isEmpty {
      request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
    }

    let (data, response) = try await URLSession.shared.upload(for: request, from: videoData)
    guard let http = response as? HTTPURLResponse else {
      throw AstraLipReadError.serverError(0, "Non-HTTP response")
    }
    guard (200..<300).contains(http.statusCode) else {
      let body = String(data: data, encoding: .utf8) ?? ""
      throw AstraLipReadError.serverError(http.statusCode, body)
    }

    return try JSONDecoder().decode(AstraLipReadResponse.self, from: data)
  }

  /// Speaks through the active Bluetooth audio route (Meta Ray-Ban speakers).
  private func speak(_ text: String) {
    let utterance = AVSpeechUtterance(string: text)
    utterance.rate = AVSpeechUtteranceDefaultSpeechRate
    synthesizer.stopSpeaking(at: .immediate)
    synthesizer.speak(utterance)
  }
}
