import AppKit
import Foundation
import LinkGetMenuBarCore
import SwiftUI

struct ScreenCaptureConfig {
    let outputDir: URL
    let defaultTheme: AppThemeMode
    let lang: ResolvedLanguage

    static func parse(arguments: [String]) -> ScreenCaptureConfig? {
        guard let idx = arguments.firstIndex(of: "--capture-screens"),
              idx + 1 < arguments.count else {
            return nil
        }
        let rawDir = arguments[idx + 1]
        let expanded = (rawDir as NSString).expandingTildeInPath
        let outputDir = URL(fileURLWithPath: expanded, isDirectory: true)

        var theme: AppThemeMode = .dark
        if let tIdx = arguments.firstIndex(of: "--theme"), tIdx + 1 < arguments.count {
            let val = arguments[tIdx + 1].lowercased()
            if val == "light" { theme = .light } else { theme = .dark }
        }

        var lang: ResolvedLanguage = .zh
        if let lIdx = arguments.firstIndex(of: "--lang"), lIdx + 1 < arguments.count {
            let val = arguments[lIdx + 1].lowercased()
            if val.hasPrefix("en") { lang = .en } else { lang = .zh }
        }

        return ScreenCaptureConfig(outputDir: outputDir, defaultTheme: theme, lang: lang)
    }
}

/// Render deterministic 2x Retina fixtures in offscreen windows.
@MainActor
enum ScreenCaptureRunner {
    static func run(config: ScreenCaptureConfig) -> Never {
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)

        do {
            try FileManager.default.createDirectory(at: config.outputDir, withIntermediateDirectories: true)
        } catch {
            fputs("Failed to create output dir: \(error.localizedDescription)\n", stderr)
            exit(1)
        }

        let workspaceSize = CommandLine.arguments.contains("--minimum-size") ? CGSize(width: 680, height: 480) : CGSize(width: 860, height: 640)
        let primaryPalette: LinkGetPalette = config.defaultTheme == .light ? .swissLight : .obsidianDark
        var capturedFiles: [String] = []

        func save<V: View>(_ filename: String, size: CGSize? = nil, width: CGFloat? = nil, palette: LinkGetPalette = primaryPalette, view: V) {
            let dest = config.outputDir.appendingPathComponent(filename)
            do {
                try renderToRetinaPNG(view: view, fixedSize: size, preferredWidth: width, isDark: palette.isDark, destination: dest)
                capturedFiles.append(dest.path)
            } catch {
                fputs("Failed to render \(filename): \(error.localizedDescription)\n", stderr)
                exit(1)
            }
        }

        func saveWorkspace(_ filename: String, model: AppModel) {
            save(
                filename,
                size: workspaceSize,
                view: WorkspaceView(model: model, forcedPalette: primaryPalette)
                    .frame(width: workspaceSize.width, height: workspaceSize.height)
            )
        }

        // 01. Popover (active queue + URL token + clipboard banner)
        let popModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        popModel.urlInput = config.lang.isChinese ? "https://b23.tv/CraftLab" : "https://youtu.be/LocalCraft2"
        save("01-popover.png", width: 360, view: PopoverView(model: popModel, forcedPalette: primaryPalette))

        // 02. Popover Empty
        let popEmpty = AppModel.makeEmptySample(lang: config.lang, theme: config.defaultTheme, engineReady: true)
        save("02-popover-empty.png", width: 360, view: PopoverView(model: popEmpty, forcedPalette: primaryPalette))

        // 03. Popover Error + Failed Queue Item
        let popErrModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        popErrModel.urlInput = popModel.urlInput
        guard let failed = popErrModel.state.tasks.first(where: { $0.status == .failed }),
              let diagnosisCode = failed.diagnosisCode else {
            fatalError("Missing failure fixture")
        }
        let failedTitle = failed.title
        popErrModel.activeDiagnosis = ErrorDiagnoser.card(for: diagnosisCode, lang: config.lang)
        popErrModel.activeDiagnosisTaskTitle = failedTitle
        popErrModel.state.replaceTasks([failed])
        save("03-popover-error-queue.png", width: 360, view: PopoverView(model: popErrModel, forcedPalette: primaryPalette))

        // 03b. Several links at once, with more tasks than run together
        let batchModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        batchModel.state.clearPendingClipboard()
        batchModel.state.replaceTasks([])
        for (id, progress) in [("BV1kx411", 0.72), ("BV1mz4y1", 0.35), ("BV1ux411", 0.08), ("BV1qt411", 0), ("BV1hs411", 0)] {
            batchModel.state.enqueueTask(id: id, url: "https://www.bilibili.com/video/\(id)")
            _ = batchModel.state.startQueuedTasks()
            if progress > 0 {
                batchModel.state.applyProgress(taskID: id, update: ProgressUpdate(progress: progress, speedText: "6.2 MB/s", etaText: "12"))
            }
        }
        batchModel.state.enqueueTask(id: "pan", url: "https://pan.baidu.com/s/1LinearDemo", title: config.lang.isChinese ? "课程录像 01.mp4" : "Lecture 01.mp4")
        batchModel.state.failTask(taskID: "pan", error: "baidu: Baidu refused to copy the shared file to your drive (code 111) 当前还有未完成的任务，需完成后才能操作")
        batchModel.urlInput = "https://b23.tv/CraftLab https://v.douyin.com/iRNBho6/ https://youtu.be/LocalCraft2 https://pan.baidu.com/s/1LinearDemo"
        save("03-popover-batch.png", width: 360, view: PopoverView(model: batchModel, forcedPalette: primaryPalette))
        batchModel.workspaceSection = .inbox
        saveWorkspace("04-workspace-batch.png", model: batchModel)
        if let refused = batchModel.state.tasks.first(where: { $0.id == "pan" }) {
            batchModel.explainFailure(of: refused, card: ErrorDiagnoser.card(for: refused, lang: config.lang))
            saveWorkspace("04-workspace-failure.png", model: batchModel)
        }

        // 04. Workspace Inbox (driven by real inspect + list CLI JSON fixtures)
        let inboxModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        inboxModel.workspaceSection = .inbox
        saveWorkspace("04-workspace-inbox.png", model: inboxModel)
        inboxModel.inspectSession.clearInspection()
        inboxModel.previewLoading = true
        saveWorkspace("04-workspace-inbox-loading.png", model: inboxModel)
        inboxModel.previewLoading = false
        inboxModel.previewFailed = true
        saveWorkspace("04-workspace-inbox-retry.png", model: inboxModel)

        // 05. Workspace Inbox Empty
        let inboxEmpty = AppModel.makeEmptySample(lang: config.lang, theme: config.defaultTheme, engineReady: true)
        inboxEmpty.workspaceSection = .inbox
        saveWorkspace("05-workspace-inbox-empty.png", model: inboxEmpty)

        // 06. Workspace Library (driven by real history --json fixture)
        let article = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".md")
        let libraryModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme, articleFile: article)
        do {
            try (libraryModel.selectedHistoryEntry?.previewMarkdown ?? "").write(to: article, atomically: true, encoding: .utf8)
        } catch {
            fputs("Failed to create sample article: \(error.localizedDescription)\n", stderr)
            exit(1)
        }
        libraryModel.workspaceSection = .library
        saveWorkspace("06-workspace-library.png", model: libraryModel)

        // 07. Workspace Library Empty
        let libraryEmpty = AppModel.makeEmptySample(lang: config.lang, theme: config.defaultTheme, engineReady: true)
        libraryEmpty.workspaceSection = .library
        saveWorkspace("07-workspace-library-empty.png", model: libraryEmpty)

        // 08. Workspace Cloud (driven by real pan ls --json fixture)
        let cloudModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        cloudModel.seedPicker(.pan)
        saveWorkspace("08-workspace-cloud.png", model: cloudModel)

        for picker in [InboxPicker.torrent, .telegram] {
            let model = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
            model.seedPicker(picker)
            saveWorkspace("08-workspace-\(picker.rawValue).png", model: model)
        }
        libraryModel.libraryGridMode = false
        libraryModel.selectedHistoryID = "102"
        saveWorkspace("06-workspace-list.png", model: libraryModel)
        try? FileManager.default.removeItem(at: article)

        // 09. Workspace Accounts (3 compact sections + connected mix)
        let accountsModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        accountsModel.workspaceSection = .accounts
        saveWorkspace("09-workspace-accounts.png", model: accountsModel)

        // 10. Workspace Accounts Empty (all fresh unconnected/setup states)
        let accountsEmpty = AppModel.makeEmptySample(lang: config.lang, theme: config.defaultTheme, engineReady: true)
        accountsEmpty.workspaceSection = .accounts
        saveWorkspace("10-workspace-accounts-empty.png", model: accountsEmpty)

        // 11. Workspace AI & MCP
        let mcpModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        mcpModel.openSettings(.ai)
        saveWorkspace("11-workspace-mcp.png", model: mcpModel)

        // 12. Workspace Settings & Doctor (healthy)
        let settingsModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        settingsModel.workspaceSection = .settings
        saveWorkspace("12-workspace-settings.png", model: settingsModel)

        // 13. Command Palette Overlay
        let paletteModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        paletteModel.workspaceSection = .inbox
        paletteModel.isCommandPaletteOpen = true
        saveWorkspace("13-command-palette.png", model: paletteModel)

        // 14. Onboarding Step 1 (over clean Empty Inbox!)
        saveWorkspace("14-onboarding-step1.png", model: AppModel.makeOnboardingBackdropSample(lang: config.lang, theme: config.defaultTheme, step: 0))

        // 15. Onboarding Step 2 (over clean Empty Inbox!)
        saveWorkspace("15-onboarding-step2.png", model: AppModel.makeOnboardingBackdropSample(lang: config.lang, theme: config.defaultTheme, step: 1))

        // 16. Onboarding Step 3 (over clean Empty Inbox, compact cards!)
        saveWorkspace("16-onboarding-step3.png", model: AppModel.makeOnboardingBackdropSample(lang: config.lang, theme: config.defaultTheme, step: 2))

        // 17. QR States (Waiting + Expired + Confirmed) & Clean Consumer Diagnosis Cards
        let qrWaiting = QRLoginSessionState(
            platformKey: config.lang.isChinese ? "bilibili" : "telegram",
            platformTitle: config.lang.isChinese ? "B站" : "Telegram",
            qrPayloadURL: config.lang.isChinese ? "https://passport.bilibili.com/h5-app/passport/login/scan?qrcode_key=linkget_preview" : "tg://login?token=linkget_preview",
            sessionID: "qr_sess_01",
            phase: .waiting,
            remainingSeconds: 164
        )
        let qrExpired = QRLoginSessionState(
            platformKey: config.lang.isChinese ? "baidu" : "telegram",
            platformTitle: config.lang.isChinese ? "百度网盘" : "Telegram",
            qrPayloadURL: "",
            phase: .expired,
            remainingSeconds: 0
        )
        let qrConfirmed = QRLoginSessionState(
            platformKey: config.lang.isChinese ? "quark" : "telegram",
            platformTitle: config.lang.isChinese ? "夸克网盘" : "Telegram",
            qrPayloadURL: "",
            phase: .confirmed,
            remainingSeconds: 0,
            accountLabel: config.lang.isChinese ? "夸克账号 · 已连接" : "Telegram · Connected"
        )
        let diagnosis = ErrorDiagnoser.card(for: diagnosisCode, lang: config.lang)
        let diagProxy = ErrorDiagnoser.card(for: "proxy_overseas_timeout", lang: config.lang)

        let qrAndDiagComposite = ZStack {
            primaryPalette.canvas
            VStack(spacing: 16) {
                HStack(alignment: .top, spacing: 14) {
                    QRLoginSheetView(session: qrWaiting, lang: config.lang, cardWidth: 286, onRefresh: {}, onClose: {})
                    QRLoginSheetView(session: qrExpired, lang: config.lang, cardWidth: 286, onRefresh: {}, onClose: {})
                    QRLoginSheetView(session: qrConfirmed, lang: config.lang, cardWidth: 286, onRefresh: {}, onClose: {})
                }
                HStack(alignment: .top, spacing: 14) {
                    ErrorDiagnosisCardView(
                        card: diagnosis,
                        lang: config.lang,
                        compact: false,
                        linkedTaskTitle: failedTitle,
                        onFix: {},
                        onCopyCommand: {},
                        onDismiss: {}
                    )
                    .frame(maxWidth: .infinity)

                    ErrorDiagnosisCardView(
                        card: diagProxy,
                        lang: config.lang,
                        compact: false,
                        onFix: {},
                        onCopyCommand: {},
                        onDismiss: {}
                    )
                    .frame(maxWidth: .infinity)
                }
            }
            .padding(22)
        }
        .frame(width: workspaceSize.width, height: workspaceSize.height)
        .environment(\.lgPalette, primaryPalette)
        .preferredColorScheme(primaryPalette.isDark ? .dark : .light)
        save("17-qr-states-and-diagnosis.png", size: workspaceSize, view: qrAndDiagComposite)

        // 18. Settings Missing Engine (Honest unchecked/missing downloader state)
        let missingEngineModel = AppModel.makeEmptySample(lang: config.lang, theme: config.defaultTheme, engineReady: false)
        missingEngineModel.workspaceSection = .settings
        saveWorkspace("18-settings-missing-engine.png", model: missingEngineModel)

        // 19. Settings Cloud Sync & Version Updates preview
        let syncUpdatesModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        syncUpdatesModel.workspaceSection = .settings
        save(
            "19-settings-sync-and-updates.png",
            size: workspaceSize,
            view: ZStack {
                primaryPalette.canvas
                SettingsView(model: syncUpdatesModel, initialOpenGroups: [.sync, .updates])
            }
            .frame(width: workspaceSize.width, height: workspaceSize.height)
            .environment(\.lgPalette, primaryPalette)
            .preferredColorScheme(primaryPalette.isDark ? .dark : .light)
        )

        for path in capturedFiles {
            print(path)
        }
        fflush(stdout)
        exit(0)
    }

    private static func renderToRetinaPNG<V: View>(
        view: V,
        fixedSize: CGSize?,
        preferredWidth: CGFloat?,
        isDark: Bool,
        destination: URL
    ) throws {
        let appearance = NSAppearance(named: isDark ? .darkAqua : .aqua)
        let hostingView = NSHostingView(rootView: view)
        hostingView.appearance = appearance
        hostingView.wantsLayer = true

        let targetSize: CGSize
        if let fixedSize {
            targetSize = fixedSize
        } else {
            let w = preferredWidth ?? 400
            hostingView.frame = NSRect(origin: .zero, size: CGSize(width: w, height: 1000))
            hostingView.layoutSubtreeIfNeeded()
            let fit = hostingView.fittingSize
            targetSize = CGSize(width: w, height: min(610, max(220, ceil(fit.height))))
        }
        hostingView.frame = NSRect(origin: .zero, size: targetSize)

        let window = NSWindow(
            contentRect: NSRect(origin: CGPoint(x: -10000, y: -10000), size: targetSize),
            styleMask: [.borderless],
            backing: .buffered,
            defer: false
        )
        window.appearance = appearance
        window.isOpaque = true
        window.backgroundColor = isDark
            ? NSColor(srgbRed: 8.0 / 255.0, green: 9.0 / 255.0, blue: 10.0 / 255.0, alpha: 1.0)
            : NSColor(srgbRed: 246.0 / 255.0, green: 247.0 / 255.0, blue: 249.0 / 255.0, alpha: 1.0)
        window.contentView = hostingView
        window.layoutIfNeeded()
        hostingView.layoutSubtreeIfNeeded()

        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.08))
        window.makeFirstResponder(nil)
        hostingView.layoutSubtreeIfNeeded()

        let scale = 2
        let pixelWidth = Int(targetSize.width) * scale
        let pixelHeight = Int(targetSize.height) * scale

        guard let rep = NSBitmapImageRep(
            bitmapDataPlanes: nil,
            pixelsWide: pixelWidth,
            pixelsHigh: pixelHeight,
            bitsPerSample: 8,
            samplesPerPixel: 4,
            hasAlpha: true,
            isPlanar: false,
            colorSpaceName: .deviceRGB,
            bytesPerRow: 0,
            bitsPerPixel: 0
        ) else {
            throw NSError(domain: "LinkGetScreenCapture", code: 1, userInfo: [NSLocalizedDescriptionKey: "Failed to allocate bitmap"])
        }
        rep.size = targetSize

        NSGraphicsContext.saveGraphicsState()
        if let ctx = NSGraphicsContext(bitmapImageRep: rep) {
            NSGraphicsContext.current = ctx
            ctx.imageInterpolation = .high
            hostingView.cacheDisplay(in: hostingView.bounds, to: rep)
        }
        NSGraphicsContext.restoreGraphicsState()

        window.orderOut(nil)

        guard let pngData = rep.representation(using: .png, properties: [:]) else {
            throw NSError(domain: "LinkGetScreenCapture", code: 2, userInfo: [NSLocalizedDescriptionKey: "Failed to encode PNG"])
        }
        try pngData.write(to: destination, options: .atomic)
    }
}
