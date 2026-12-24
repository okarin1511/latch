import Foundation

// Decodes latch_skyfall.py output (one JSON object per line on stdin) with the
// Swift side of the integration, integrations/skyfall/swift/LatchTier.swift.
while let line = readLine() {
    guard let answer = LatchTier.answer(from: Data(line.utf8)) else {
        print("cascade")
        continue
    }
    let steps = answer.actions.map { action -> String in
        switch action {
        case .open(let app): return "open \(app.name) [\(app.bundleId)]"
        case .openURL(let url): return "open_url \(url)"
        case .runHook(let hook, let kind, let argv): return "run_hook \(hook) \(kind) \(argv)"
        }
    }
    print("\(answer.note) p=\(answer.p) confirm=\(answer.needsConfirmation): \(steps.joined(separator: "; "))")
}
