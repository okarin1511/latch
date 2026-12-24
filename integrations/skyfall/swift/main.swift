import Foundation

// Stand-in for Skyfall's RealSession.decide: ask latch first, fall through to
// the cascade when it has nothing. Build and run against a running adapter:
//   swiftc -O swift/LatchTier.swift swift/main.swift -o /tmp/latch-tier-demo
//   /tmp/latch-tier-demo "open calculator" "click archive"
// LATCH_SKYFALL_URL overrides the endpoint (default http://127.0.0.1:8061/decide).

var tier = LatchTier()
if let env = ProcessInfo.processInfo.environment["LATCH_SKYFALL_URL"], let url = URL(string: env) {
    tier.endpoint = url
}
for task in CommandLine.arguments.dropFirst() {
    let started = Date()
    let answer = await tier.decide(task)
    let ms = Date().timeIntervalSince(started) * 1000
    guard let answer else {
        print("\(task): latch has nothing -> Skyfall's cascade (\(String(format: "%.1f", ms)) ms)")
        continue
    }
    let steps = answer.actions.map { action -> String in
        switch action {
        case .open(let app): return "open \(app.name) [\(app.bundleId)]"
        case .openURL(let url): return "open_url \(url)"
        case .runHook(let hook, _, let argv): return "run_hook \(hook): \(argv.joined(separator: " "))"
        }
    }
    let confirm = answer.needsConfirmation ? " (needs confirmation)" : ""
    print("\(task): \(answer.note) p=\(answer.p)\(confirm) -> \(steps.joined(separator: "; ")) (\(String(format: "%.1f", ms)) ms)")
}
