# latch as Skyfall's external rules tier

This is a working prototype of the integration I proposed in the main README. latch answers a
finished request before Skyfall's cascade runs. It either returns a decision shaped like
Skyfall's own instant-layer decision, or says it has nothing, and then Skyfall carries on exactly
as it does today. I haven't forked or patched Skyfall. Everything here lives in latch.

- `latch_skyfall.py` is the latch side: a CLI and a small HTTP server on 127.0.0.1.
- `swift/LatchTier.swift` is the Skyfall side: one Foundation-only file that would drop into
  SkyfallCore. `swift/main.swift` is a stand-in for Skyfall's session that calls it.

## How Skyfall decides today

I read Skyfall at commit 119ab22 (24 Dec 2026). The relevant path:

- `cascadeRun` (`swift/Sources/SkyfallCore/Cascade.swift`) walks the accessibility tree, then
  calls `cascadeRules`, then the menu stage, then `cascadeDecide` (the model router and the route's
  turn). A live voice session does the same in `RealSession.decide`
  (`swift/Sources/SkyfallSession/RealSession.swift`): `cascadeRules` first, "so an instant command
  never waits for" the model to load.
- `cascadeRules` → `ruleStages`. Stage 0 is `instantPlan`: the phrase grammar (`parseRequest` in
  `Grammar.swift`: scroll, press, type, close tab, quit, open ..., compounds like "open calculator
  and add 2 and 2"), then per-app keystrokes from `keymap.json`, then the app index for `open ...`.
  Stage 1 is `ruleMatches`, a label equal to the request.
- An instant hit becomes a `Decision` with `stage: .rule`, `actions: [PlannedAction]`, a `note`,
  `continues`, and `needs_confirmation` (set by `finish()` from Skyfall's safety rules, or forced
  by the plan, e.g. a quit always confirms).
- `keymap.json` maps a grammar command ("reload", "new_tab", ...) to a key combo per frontmost
  app's bundle id, with `"*"` for every app. You can change which keys a known command presses, but
  you can't add a command: the grammar is Swift code. The only user file the cascade reads is
  `custom-words.txt`, which rewrites words in the request.

So the instant layer is fast and deterministic, but closed. latch adds the open part: your own
phrases, with typed slots, mapped to Shortcuts, AppleScript, shell, apps and URLs.

## Where latch goes in

One call, at the top of `RealSession.decide` (and of `cascadeRun` for `skyfall act`), before
`cascadeRules`:

```swift
// RealSession.decide, before cascadeRules (sketch, not compiled against Skyfall)
if let answer = await latchTier.decide(task, frontName: frontApp?.name, frontBundleId: frontApp?.bundleId) {
    var decision = Decision(task: task, stage: .rule, p: answer.p, note: answer.note)
    decision.actions = answer.actions.map { action in
        switch action {
        case .open(let app): return .open(app: AppRef(bundleId: app.bundleId, name: app.name, url: app.url))
        case .openURL(let url): return .openURL(url: url, browser: nil)
        case .runHook(_, _, let argv): return .runHook(argv: argv)  // the one new PlannedAction case
        }
    }
    decision = finish(decision, totalStarted: started, frontAppName: frontApp?.name)
    decision.needsConfirmation = decision.needsConfirmation || answer.needsConfirmation
    publish?(decision)
    return decision
}
```

latch goes first because a hook is something you wrote down on purpose. It only answers when
exactly one hook commits on the finished request, so "click archive" or "scroll down" still go to
Skyfall's grammar, rules and model. If latch isn't running, `decide` fails fast and returns `nil`.

The steps still go through Skyfall's live loop and confirmations. `finish()` applies Skyfall's own
safety rules on top, and a latch hook marked `destructive` always sets `needs_confirmation`, which
Skyfall never auto-acts on.

## The contract: `latch-skyfall/1`

`GET http://127.0.0.1:8061/decide?task=<finished request>&front=<bundle id>&front_name=<name>`

`front` and `front_name` are Skyfall's `FrontAppInfo`. A latch hook with `"front": [...]` (app
names or bundle ids) only applies while one of those apps is in front, like a per-app block in
`keymap.json`, and beats an unscoped hook at the same score, the way an app's entry beats `"*"`.
Without them the adapter asks macOS which app is in front.

```json
{
  "protocol": "latch-skyfall/1",
  "latched": true,
  "decision": {
    "task": "open calculator", "stage": "rule", "element": null, "click": null, "p": 1.0,
    "needs_confirmation": false, "timings": {"rule_ms": 0.556, "total_ms": 0.556}, "vision": null,
    "note": "latch: open_app (open {app:appname})",
    "actions": [{"type": "open", "app": {"bundle_id": "com.apple.calculator", "name": "Calculator",
                 "url": "file:///System/Applications/Calculator.app/"}}],
    "route": null, "continues": false
  },
  "latch": {"hook": "open_app", "score": 1.0, "decision": "commit", "slots": {"app": "Calculator"},
            "why": ["open:exact", "calculator>{app}:exact"], "argv": ["open", "-a", "Calculator"]}
}
```

`decision` uses the field names of Skyfall's `Decision.jsonValue`, and its actions those of
`PlannedAction.jsonValue`. When latch has nothing, `latched` is false, `decision` is null, and
`reason` says why.

| latch hook kind | Skyfall action |
| --- | --- |
| `open_app` | `{"type": "open", "app": AppRef}`, with the bundle id read from the app's Info.plist |
| `url` | `{"type": "open_url", "url": ..., "browser": null}` |
| `shell`, `osascript`, `shortcut` | `{"type": "run_hook", "hook", "kind", "argv"}`, a new action. Skyfall has no step that runs a command, so this would be its one new `PlannedAction` case. Slot values in `argv` are already escaped by latch. |

`LatchTier.answer(from:)` returns `nil` for an action type it doesn't know, so a newer latch can
never make Skyfall do something half-understood.

## Try it

```sh
cd integrations/skyfall
flint run latch_skyfall.py serve            # or python3; http://127.0.0.1:8061/decide?task=...
swiftc -O swift/LatchTier.swift swift/main.swift -o /tmp/latch-tier-demo
/tmp/latch-tier-demo "open calculator" "please set volume to thirty" "search for flint compiler" \
  "quit safari" "click archive" "new note about the launch plan"
```

With the demo registry and the adapter under Flint:

```
open calculator: latch: open_app (open {app:appname}) p=1.0 -> open Calculator [com.apple.calculator] (17.6 ms)
please set volume to thirty: latch: volume_set (set volume to {n:int}) p=1.0 -> run_hook volume_set: osascript -e set volume output volume 30 (1.7 ms)
search for flint compiler: latch: web_search (search for {text:rest}) p=1.0 -> open_url https://duckduckgo.com/?q=flint%20compiler (1.1 ms)
quit safari: latch: quit_app (quit {app:appname}) p=1.0 (needs confirmation) -> run_hook quit_app: osascript -e tell application "Safari" to quit (0.8 ms)
click archive: latch has nothing -> Skyfall's cascade (0.8 ms)
new note about the launch plan: latch: new_note (new note about {text:rest}) p=1.0 -> run_hook new_note: osascript -e tell application "Notes" to make new note with properties {body:"the launch plan"} (0.7 ms)
```

The first request pays for URLSession's setup. After that a round trip is about 1 ms, most of it
HTTP. `latch_skyfall.py decide "<task>"` prints one decision without a server, and `decide -` reads
one task per line. `tests/run.sh` checks that the adapter gives the same decisions under Flint and
python3, and that the Swift side decodes them into the same steps.

## Safety

The adapter never executes anything. It binds 127.0.0.1 only, checks the Host header (against DNS
rebinding), and only answers questions. Skyfall would perform the steps through its own live loop,
with its confirmations.

## Not done

- No Skyfall patch. The Swift above is a sketch of the call site. `LatchTier.swift` itself compiles
  and runs, but not inside Skyfall.
- `run_hook` needs the new `PlannedAction` case, plus a confirmation policy for it in Skyfall's
  `Safety.swift`. [PROPOSAL.md](PROPOSAL.md) drafts that change. It hasn't been sent.
- Partial transcripts: Skyfall's voice session could POST each partial to `latch serve`'s
  `/api/transcript` (`{"text", "final", "front"}`, as `latch listen --serve` does) to drive the
  live view while the user speaks. latch's side of that works; the Skyfall side isn't written.
