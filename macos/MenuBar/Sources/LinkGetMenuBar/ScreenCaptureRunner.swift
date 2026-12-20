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

/// Renders 14 realistic LinkGet screens at 2x Retina into deterministic PNGs and exits with code 0.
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

        let workspaceSize = CGSize(width: 940, height: 640)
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

        // 01. Popover (content-adaptive height, zero vertical void)
        let popModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        popModel.showAdvancedOptions = false
        save("01-popover.png", width: 400, view: PopoverView(model: popModel, forcedPalette: primaryPalette))

        // 02. Workspace Inbox & Queue (tabbed inspector + queue clearly visible above the fold)
        let inboxModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        inboxModel.workspaceSection = .inbox
        save("02-workspace-inbox.png", size: workspaceSize,
             view: WorkspaceView(model: inboxModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 03. Workspace Library & Reader (rich rendered Markdown)
        let libraryModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        libraryModel.workspaceSection = .library
        save("03-workspace-library.png", size: workspaceSize,
             view: WorkspaceView(model: libraryModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 04. Workspace Cloud & Magnet
        let cloudModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        cloudModel.workspaceSection = .cloud
        cloudModel.cloudSubTab = .pan
        save("04-workspace-cloud.png", size: workspaceSize,
             view: WorkspaceView(model: cloudModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 05. Workspace Accounts
        let accountsModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        accountsModel.workspaceSection = .accounts
        save("05-workspace-accounts.png", size: workspaceSize,
             view: WorkspaceView(model: accountsModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 06. Workspace AI & MCP
        let mcpModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        mcpModel.workspaceSection = .mcp
        save("06-workspace-mcp.png", size: workspaceSize,
             view: WorkspaceView(model: mcpModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 07. Workspace Settings & Doctor
        let settingsModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        settingsModel.workspaceSection = .settings
        save("07-workspace-settings.png", size: workspaceSize,
             view: WorkspaceView(model: settingsModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 08. Command Palette Overlay (full uncapped list, next group peeking)
        let paletteModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        paletteModel.workspaceSection = .inbox
        paletteModel.isCommandPaletteOpen = true
        save("08-command-palette.png", size: workspaceSize,
             view: WorkspaceView(model: paletteModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 09. Onboarding Step 1 (Consumer-first + collapsed ready pill)
        let ob1 = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        ob1.workspaceSection = .inbox
        ob1.isOnboardingVisible = true
        ob1.onboardingStep = 0
        save("09-onboarding-step1.png", size: workspaceSize,
             view: WorkspaceView(model: ob1, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 10. Onboarding Step 2 (Destination & permissions)
        let ob2 = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        ob2.workspaceSection = .inbox
        ob2.isOnboardingVisible = true
        ob2.onboardingStep = 1
        save("10-onboarding-step2.png", size: workspaceSize,
             view: WorkspaceView(model: ob2, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 11. Onboarding Step 3 (Optional Accounts & Shortcuts)
        let ob3 = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        ob3.workspaceSection = .inbox
        ob3.isOnboardingVisible = true
        ob3.onboardingStep = 2
        save("11-onboarding-step3.png", size: workspaceSize,
             view: WorkspaceView(model: ob3, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 12. Native CoreImage QR Sheet + 24-Code Human Error Diagnosis Card Composite
        let diagCard = ErrorDiagnoser.card(for: "weixin_hy_token_missing", lang: config.lang)
        let qrSession = QRLoginSessionState(
            platformKey: "bilibili",
            platformTitle: config.lang.isChinese ? "B站" : "Bilibili",
            qrPayloadURL: "https://passport.bilibili.com/h5-app/passport/login/scan?navhide=1&qrcode_key=linkget_linear_2026_preview",
            phase: .waiting,
            remainingSeconds: 164
        )
        let compositeView = ZStack {
            primaryPalette.canvas
            HStack(alignment: .center, spacing: 24) {
                QRLoginSheetView(
                    session: qrSession,
                    lang: config.lang,
                    onRefresh: {},
                    onClose: {}
                )
                VStack(alignment: .leading, spacing: 14) {
                    ErrorDiagnosisCardView(
                        card: diagCard,
                        lang: config.lang,
                        compact: false,
                        onFix: {},
                        onCopyCommand: {}
                    )
                    ErrorDiagnosisCardView(
                        card: ErrorDiagnoser.card(for: "proxy_overseas_timeout", lang: config.lang),
                        lang: config.lang,
                        compact: true,
                        onFix: {},
                        onCopyCommand: {}
                    )
                }
                .frame(width: 490)
            }
            .padding(28)
        }
        .frame(width: workspaceSize.width, height: workspaceSize.height)
        .environment(\.lgPalette, primaryPalette)
        .preferredColorScheme(primaryPalette.isDark ? .dark : .light)
        save("12-qr-and-diagnosis.png", size: workspaceSize, view: compositeView)

        // 13. Honest Empty & Unchecked States (No false-positive green tools or fake CLI path)
        let emptyModel = AppModel.makeEmptySample(lang: config.lang, theme: config.defaultTheme)
        emptyModel.workspaceSection = .settings
        save("13-empty-states.png", size: workspaceSize,
             view: WorkspaceView(model: emptyModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 14. Popover with Inline Diagnosis & Failed Queue Item
        let popErrModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        popErrModel.showAdvancedOptions = false
        popErrModel.activeDiagnosis = ErrorDiagnoser.card(for: "weixin_hy_token_missing", lang: config.lang)
        popErrModel.state.replaceTasks([
            DownloadTaskItem(
                id: "t-fail-pop",
                url: "https://weixin.qq.com/sph/AbCdEf987654",
                title: config.lang.isChinese ? "微信视频号：独立开发者访谈实录" : "WeChat Channels: Indie Builder Interview",
                site: "WeChat Channels",
                mode: .video,
                status: .failed,
                progress: 0.0,
                errorMessage: "weixin hy_token missing",
                diagnosisCode: "weixin_hy_token_missing"
            )
        ])
        save("14-popover-error-queue.png", width: 400, view: PopoverView(model: popErrModel, forcedPalette: primaryPalette))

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
            targetSize = CGSize(width: w, height: max(220, ceil(fit.height)))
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
