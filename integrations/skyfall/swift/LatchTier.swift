import Foundation

/// latch as Skyfall's external rules tier, the Skyfall side of it: ask a local
/// `latch_skyfall.py serve` about a finished request before the cascade runs.
/// `nil` means latch has nothing (no hook commits, latch isn't running, or it was
/// too slow), and Skyfall carries on exactly as before.
///
/// Foundation only, so it drops into SkyfallCore as one file. The JSON is the
/// `latch-skyfall/1` contract in ../README.md; field names follow Skyfall's own
/// `Decision.jsonValue` and `PlannedAction.jsonValue`.
public struct LatchTier: Sendable {
    public var endpoint: URL
    /// latch answers in well under a millisecond; this bounds a hung server.
    public var timeout: TimeInterval

    public init(endpoint: URL = URL(string: "http://127.0.0.1:8061/decide")!, timeout: TimeInterval = 0.25) {
        self.endpoint = endpoint
        self.timeout = timeout
    }

    public struct AppRef: Codable, Sendable, Equatable {
        public var bundleId: String
        public var name: String
        public var url: String?
        enum CodingKeys: String, CodingKey { case bundleId = "bundle_id", name, url }
    }

    /// The steps latch proposes. `open` and `openURL` are Skyfall's own
    /// `PlannedAction.open(app:)` and `.openURL(url:browser:)`; `runHook` is a
    /// shell, AppleScript or Shortcuts hook, which Skyfall has no case for yet.
    public enum Action: Sendable, Equatable {
        case open(app: AppRef)
        case openURL(url: String)
        case runHook(hook: String, kind: String, argv: [String])
    }

    public struct Answer: Sendable {
        public var note: String
        public var p: Double
        /// latch's `destructive`: Skyfall's never-auto-act flag.
        public var needsConfirmation: Bool
        public var actions: [Action]
    }

    struct Wire: Decodable {
        struct WireAction: Decodable {
            var type: String
            var app: AppRef?
            var url: String?
            var hook: String?
            var kind: String?
            var argv: [String]?
        }
        struct WireDecision: Decodable {
            var p: Double?
            var needs_confirmation: Bool
            var note: String?
            var actions: [WireAction]
        }
        var protocol_: String
        var latched: Bool
        var decision: WireDecision?
        enum CodingKeys: String, CodingKey { case protocol_ = "protocol", latched, decision }
    }

    /// Decodes one `/decide` reply. `nil` unless it is a latched decision whose
    /// every step this side understands.
    public static func answer(from data: Data) -> Answer? {
        guard let wire = try? JSONDecoder().decode(Wire.self, from: data),
            wire.protocol_ == "latch-skyfall/1", wire.latched, let d = wire.decision
        else { return nil }
        var actions: [Action] = []
        for a in d.actions {
            switch a.type {
            case "open":
                guard let app = a.app else { return nil }
                actions.append(.open(app: app))
            case "open_url":
                guard let url = a.url else { return nil }
                actions.append(.openURL(url: url))
            case "run_hook":
                guard let hook = a.hook, let kind = a.kind, let argv = a.argv, !argv.isEmpty else { return nil }
                actions.append(.runHook(hook: hook, kind: kind, argv: argv))
            default:
                return nil  // a step from a newer latch: let the cascade decide instead
            }
        }
        guard !actions.isEmpty else { return nil }
        return Answer(note: d.note ?? "latch", p: d.p ?? 1, needsConfirmation: d.needs_confirmation, actions: actions)
    }

    /// `frontName`/`frontBundleId` are Skyfall's `FrontAppInfo`: hooks scoped to an app (latch's
    /// `"front"`, like a per-app keymap.json entry) only apply when it is in front.
    public func decide(_ task: String, frontName: String? = nil, frontBundleId: String? = nil) async -> Answer? {
        guard var parts = URLComponents(url: endpoint, resolvingAgainstBaseURL: false) else { return nil }
        parts.queryItems = [URLQueryItem(name: "task", value: task)]
        if let frontName { parts.queryItems?.append(URLQueryItem(name: "front_name", value: frontName)) }
        if let frontBundleId { parts.queryItems?.append(URLQueryItem(name: "front", value: frontBundleId)) }
        guard let url = parts.url else { return nil }
        var request = URLRequest(url: url, timeoutInterval: timeout)
        request.cachePolicy = .reloadIgnoringLocalCacheData
        do {
            let (data, response) = try await URLSession.shared.data(for: request)
            guard (response as? HTTPURLResponse)?.statusCode == 200 else { return nil }
            return LatchTier.answer(from: data)
        } catch {
            return nil  // latch not running: Skyfall works exactly as without it
        }
    }
}
