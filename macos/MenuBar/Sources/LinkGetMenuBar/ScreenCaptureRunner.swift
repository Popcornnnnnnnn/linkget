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

/// Renders realistic populated LinkGet views at 2x Retina into deterministic PNGs and exits with code 0.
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

        let popoverSize = CGSize(width: 400, height: 540)
        let workspaceSize = CGSize(width: 940, height: 640)
        let primaryPalette: LinkGetPalette = config.defaultTheme == .light ? .swissLight : .obsidianDark

        var capturedFiles: [String] = []

        func save<V: View>(_ filename: String, size: CGSize, palette: LinkGetPalette, view: V) {
            let dest = config.outputDir.appendingPathComponent(filename)
            do {
                try renderToRetinaPNG(view: view, size: size, isDark: palette.isDark, destination: dest)
                capturedFiles.append(dest.path)
            } catch {
                fputs("Failed to render \(filename): \(error.localizedDescription)\n", stderr)
                exit(1)
            }
        }

        // 01. Popover Dark
        let popDarkModel = AppModel.makeSample(lang: config.lang, theme: .dark)
        popDarkModel.showAdvancedOptions = false
        save("01-popover-dark.png", size: popoverSize, palette: .obsidianDark,
             view: PopoverView(model: popDarkModel, forcedPalette: .obsidianDark))

        // 02. Popover Light
        let popLightModel = AppModel.makeSample(lang: config.lang, theme: .light)
        popLightModel.showAdvancedOptions = false
        save("02-popover-light.png", size: popoverSize, palette: .swissLight,
             view: PopoverView(model: popLightModel, forcedPalette: .swissLight))

        // 03. Workspace Inbox Dark
        let inboxDarkModel = AppModel.makeSample(lang: config.lang, theme: .dark)
        inboxDarkModel.workspaceSection = .inbox
        save("03-workspace-inbox-dark.png", size: workspaceSize, palette: .obsidianDark,
             view: WorkspaceView(model: inboxDarkModel, forcedPalette: .obsidianDark).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 04. Workspace Inbox Light
        let inboxLightModel = AppModel.makeSample(lang: config.lang, theme: .light)
        inboxLightModel.workspaceSection = .inbox
        save("04-workspace-inbox-light.png", size: workspaceSize, palette: .swissLight,
             view: WorkspaceView(model: inboxLightModel, forcedPalette: .swissLight).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 05. Workspace Library & Reader
        let libraryModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        libraryModel.workspaceSection = .library
        save("05-workspace-library-dark.png", size: workspaceSize, palette: primaryPalette,
             view: WorkspaceView(model: libraryModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 06. Workspace Cloud · BT · TG
        let cloudModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        cloudModel.workspaceSection = .cloud
        cloudModel.cloudSubTab = .pan
        save("06-workspace-cloud-dark.png", size: workspaceSize, palette: primaryPalette,
             view: WorkspaceView(model: cloudModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 07. Workspace Accounts & Guides
        let accountsModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        accountsModel.workspaceSection = .accounts
        save("07-workspace-accounts-dark.png", size: workspaceSize, palette: primaryPalette,
             view: WorkspaceView(model: accountsModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 08. Workspace AI & MCP
        let mcpModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        mcpModel.workspaceSection = .mcp
        save("08-workspace-mcp-dark.png", size: workspaceSize, palette: primaryPalette,
             view: WorkspaceView(model: mcpModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 09. Workspace Settings & Doctor
        let settingsModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        settingsModel.workspaceSection = .settings
        save("09-workspace-settings-dark.png", size: workspaceSize, palette: primaryPalette,
             view: WorkspaceView(model: settingsModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 10. Command Palette Overlay
        let paletteModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        paletteModel.workspaceSection = .inbox
        paletteModel.isCommandPaletteOpen = true
        save("10-command-palette-dark.png", size: workspaceSize, palette: primaryPalette,
             view: WorkspaceView(model: paletteModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 11. First-Run Onboarding Overlay
        let onboardingModel = AppModel.makeSample(lang: config.lang, theme: config.defaultTheme)
        onboardingModel.workspaceSection = .inbox
        onboardingModel.isOnboardingVisible = true
        onboardingModel.onboardingStep = 0
        save("11-onboarding-dark.png", size: workspaceSize, palette: primaryPalette,
             view: WorkspaceView(model: onboardingModel, forcedPalette: primaryPalette).frame(width: workspaceSize.width, height: workspaceSize.height))

        // 12. Native CoreImage QR Sheet + 24-Code Human Error Diagnosis Card Composite
        let diagCard = ErrorDiagnoser.card(for: "weixin_hy_token_missing", lang: config.lang)
        let qrSession = QRLoginSessionState(
            platformKey: "bilibili",
            platformTitle: config.lang.isChinese ? "B站 (Bilibili)" : "Bilibili",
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
                        card: ErrorDiagnoser.card(for: "proxy_gfw_timeout", lang: config.lang),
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

        save("12-qr-and-diagnosis-dark.png", size: workspaceSize, palette: primaryPalette, view: compositeView)

        for path in capturedFiles {
            print(path)
        }
        fflush(stdout)
        exit(0)
    }

    private static func renderToRetinaPNG<V: View>(
        view: V,
        size: CGSize,
        isDark: Bool,
        destination: URL
    ) throws {
        let appearance = NSAppearance(named: isDark ? .darkAqua : .aqua)
        let hostingView = NSHostingView(rootView: view)
        hostingView.appearance = appearance
        hostingView.frame = NSRect(origin: .zero, size: size)
        hostingView.wantsLayer = true

        let window = NSWindow(
            contentRect: NSRect(origin: CGPoint(x: -10000, y: -10000), size: size),
            styleMask: [.borderless],
            backing: .buffered,
            defer: false
        )
        window.appearance = appearance
        window.isOpaque = true
        window.backgroundColor = isDark
            ? NSColor(srgbRed: 8.0 / 255.0, green: 9.0 / 255.0, blue: 10.0 / 255.0, alpha: 1.0)
            : NSColor(srgbRed: 250.0 / 255.0, green: 250.0 / 251.0, blue: 251.0 / 255.0, alpha: 1.0)
        window.contentView = hostingView
        window.layoutIfNeeded()
        hostingView.layoutSubtreeIfNeeded()

        // Pump main RunLoop briefly so SwiftUI layout & CoreImage textures settle cleanly.
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.08))
        hostingView.layoutSubtreeIfNeeded()

        let scale = 2
        let pixelWidth = Int(size.width) * scale
        let pixelHeight = Int(size.height) * scale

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
        rep.size = size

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
