import Foundation

/// Only compiled into the blind-test build (scripts/build-macos.sh, -D BLIND_TEST):
/// what the window is told about permissions, from blind-test.json in that build's
/// data folder. macOS is never asked and nothing is captured here; the service
/// takes its sound from files (blindtest/blind.py).
enum BlindTest {
    static func denied() -> [String] {
        let base = ProcessInfo.processInfo.environment["XDG_DATA_HOME"].map { URL(fileURLWithPath: $0) }
            ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/share")
        let file = base.appendingPathComponent("deban-blind/blind-test.json")
        let settings = (try? Data(contentsOf: file)).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
        return settings?["denied"] as? [String] ?? []
    }

    static func permissionState() -> [String: Any] {
        let missing = denied()
        return ["mic": !missing.contains("microphone"), "micDenied": missing.contains("microphone"),
                "computer": !missing.contains("computer"), "screen": NSNull(), "screenGranted": false]
    }
}
