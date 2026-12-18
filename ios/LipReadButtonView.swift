//
// LipReadButtonView.swift
// Drop into samples/CameraAccess/CameraAccess/Views/Components/
//
// Compact overlay control to trigger "Read last 6s" from the VisionClaw call screen
// and display the latest GPT-6.3 Astra transcript + confidence.
//

import SwiftUI

struct LipReadButtonView: View {
  @ObservedObject private var client = AstraLipReadClient.shared

  var body: some View {
    VStack(spacing: 8) {
      if let transcript = client.lastTranscript, !transcript.isEmpty {
        Text("\(transcript) \(client.lastConfidence.map { "(\($0))" } ?? "")")
          .font(.footnote)
          .foregroundStyle(.white)
          .padding(.horizontal, 12)
          .padding(.vertical, 8)
          .background(.black.opacity(0.72), in: RoundedRectangle(cornerRadius: 12))
          .multilineTextAlignment(.center)
      } else if let error = client.lastError {
        Text(error)
          .font(.caption)
          .foregroundStyle(.red)
          .padding(.horizontal, 10)
          .padding(.vertical, 6)
          .background(.black.opacity(0.72), in: RoundedRectangle(cornerRadius: 10))
      }

      Button {
        Task {
          await client.readRecentLips(seconds: 6.0, silent: true, speakResult: true)
        }
      } label: {
        HStack(spacing: 6) {
          if client.isAnalyzing {
            ProgressView()
              .tint(.white)
              .scaleEffect(0.8)
          } else {
            Image(systemName: "mouth")
          }
          Text(client.isAnalyzing ? "Reading lips…" : "Read Lips (6s)")
            .font(.subheadline.weight(.semibold))
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(.ultraThinMaterial, in: Capsule())
      }
      .disabled(client.isAnalyzing)
    }
  }
}
