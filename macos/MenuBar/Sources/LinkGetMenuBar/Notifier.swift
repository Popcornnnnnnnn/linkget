import AppKit
import Foundation
import LinkGetMenuBarCore
import UserNotifications

enum Notifier {
    private static var isBundledApp: Bool {
        Bundle.main.bundleURL.pathExtension.lowercased() == "app" && Bundle.main.bundleIdentifier != nil
    }

    static func requestPermissionIfBundled() {
        guard isBundledApp else { return }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
    }

    static func notify(title: String, body: String, enabled: Bool, playSound: Bool, soundName: String) {
        let safeTitle = LinkDetector.redactSensitive(title)
        let safeBody = LinkDetector.redactSensitive(body)

        if playSound {
            DispatchQueue.main.async {
                let name = soundName.trimmingCharacters(in: .whitespacesAndNewlines)
                if !name.isEmpty, let sound = NSSound(named: NSSound.Name(name)) {
                    sound.play()
                } else {
                    NSSound.beep()
                }
            }
        }

        guard enabled else { return }

        if isBundledApp {
            let content = UNMutableNotificationContent()
            content.title = safeTitle
            content.body = safeBody
            let request = UNNotificationRequest(
                identifier: UUID().uuidString,
                content: content,
                trigger: nil
            )
            UNUserNotificationCenter.current().add(request)
        } else {
            // Safe unbundled fallback: pass title and body strictly as argv, never interpolated into AppleScript source.
            DispatchQueue.global(qos: .utility).async {
                let proc = Process()
                proc.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
                proc.arguments = [
                    "-e", "on run argv",
                    "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                    "-e", "end run",
                    "--",
                    safeTitle,
                    safeBody,
                ]
                proc.standardOutput = Pipe()
                proc.standardError = Pipe()
                try? proc.run()
            }
        }
    }
}
