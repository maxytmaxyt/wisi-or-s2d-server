import Foundation
import MobileVLCKit
import SwiftUI
import UIKit

@MainActor
final class VLCPlayerController: NSObject, ObservableObject, VLCMediaPlayerDelegate {
    let mediaPlayer = VLCMediaPlayer()

    @Published var isPlaying = false
    @Published var isBuffering = false
    @Published var playerTracks: [AudioTrack] = []
    @Published var currentTrackIndex: Int32 = -1

    override init() {
        super.init()
        mediaPlayer.delegate = self
    }

    func play(url: URL, networkCachingMs: Int) {
        stop()
        let media = VLCMedia(url: url)
        media.addOptions([
            "network-caching": networkCachingMs,
            "live-caching": networkCachingMs,
            "clock-jitter": 0,
            "clock-synchro": 0,
        ])
        mediaPlayer.media = media
        mediaPlayer.audio?.isMuted = false
        mediaPlayer.audio?.volume = 100
        playerTracks = []
        currentTrackIndex = -1
        mediaPlayer.play()
        isBuffering = true
    }

    func togglePause() {
        if mediaPlayer.isPlaying {
            mediaPlayer.pause()
        } else {
            mediaPlayer.play()
        }
    }

    func stop() {
        if mediaPlayer.isPlaying || mediaPlayer.media != nil {
            mediaPlayer.stop()
            mediaPlayer.media = nil
        }
        isPlaying = false
        isBuffering = false
        playerTracks = []
        currentTrackIndex = -1
    }

    func selectAudioTrack(_ index: Int32) {
        mediaPlayer.currentAudioTrackIndex = index
        currentTrackIndex = index
    }

    func refreshAudioTracks() {
        let names = (mediaPlayer.audioTrackNames as? [String]) ?? []
        let rawIds = (mediaPlayer.audioTrackIndexes as? [NSNumber]) ?? []
        var items = [AudioTrack]()
        for (i, idNum) in rawIds.enumerated() {
            let trackId = idNum.intValue
            if trackId < 0 { continue }
            let title = i < names.count ? names[i] : "Tonspur \(items.count + 1)"
            items.append(AudioTrack(
                index: trackId,
                pid: trackId,
                codec: "",
                lang: "",
                label: title
            ))
        }
        playerTracks = items
        currentTrackIndex = mediaPlayer.currentAudioTrackIndex
    }

    // MARK: - VLCMediaPlayerDelegate

    nonisolated func mediaPlayerStateChanged(_ aNotification: Notification) {
        Task { @MainActor [weak self] in
            guard let self else { return }
            switch self.mediaPlayer.state {
            case .playing:
                self.isPlaying = true
                self.isBuffering = false
                self.mediaPlayer.audio?.isMuted = false
                self.mediaPlayer.audio?.volume = 100
                self.refreshAudioTracks()
            case .opening, .buffering:
                self.isBuffering = true
            case .paused, .stopped, .ended, .error:
                self.isPlaying = false
                self.isBuffering = false
            @unknown default:
                break
            }
        }
    }
}

/// Host-UIView, das beim Größenwechsel (Inline ↔ Vollbild / Rotation) alle
/// internen LibVLC-Sublayers/-Views mitzieht, ohne `drawable` neu zu setzen.
final class VLCCanvasView: UIView {
    override init(frame: CGRect) {
        super.init(frame: frame)
        backgroundColor = .black
        clipsToBounds = true
        autoresizesSubviews = true
    }

    required init?(coder: NSCoder) {
        super.init(coder: coder)
        backgroundColor = .black
        clipsToBounds = true
        autoresizesSubviews = true
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        for subview in subviews {
            subview.frame = bounds
        }
    }
}

struct VLCPlayerView: UIViewRepresentable {
    @ObservedObject var controller: VLCPlayerController

    func makeUIView(context: Context) -> VLCCanvasView {
        let view = VLCCanvasView(frame: .zero)
        controller.mediaPlayer.drawable = view
        return view
    }

    func updateUIView(_ uiView: VLCCanvasView, context: Context) {
        if (controller.mediaPlayer.drawable as AnyObject?) !== uiView {
            controller.mediaPlayer.drawable = uiView
        }
        DispatchQueue.main.async {
            uiView.setNeedsLayout()
            uiView.layoutIfNeeded()
        }
    }
}
