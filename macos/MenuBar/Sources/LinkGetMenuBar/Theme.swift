import AppKit
import CoreImage
import CoreImage.CIFilterBuiltins
import LinkGetMenuBarCore
import SwiftUI

// MARK: - Strict Radius Ladder (4 / 6 / 8 / 12 + 9999)

enum LGRadius {
    static let xs: CGFloat = 4
    static let sm: CGFloat = 6
    static let segOuter: CGFloat = 7
    static let segThumb: CGFloat = 5
    static let md: CGFloat = 8
    static let lg: CGFloat = 12
    static let pill: CGFloat = 9999
}

// MARK: - WCAG AA Contrast Palette (Obsidian Dark + Swiss Light 3-Tier)

struct LinkGetPalette: Equatable {
    let isDark: Bool

    let canvas: Color
    let surface: Color
    let elevated: Color
    let hover: Color
    let sidebar: Color
    let sidebarActiveFill: Color
    let segmentedThumb: Color
    let segmentedThumbBorder: Color
    let selectedCardFill: Color
    let secondaryControlFill: Color
    let secondaryControlBorder: Color
    let switchOffTrack: Color
    let switchOffBorder: Color

    let border: Color
    let borderHover: Color
    let accentRing: Color

    let textPrimary: Color
    let textSecondary: Color
    let textTertiary: Color

    // Backwards-compatible semantic aliases (guaranteed >= 4.5:1 AA)
    var textMuted: Color { textSecondary }
    var textSubtle: Color { textTertiary }

    let accent: Color
    let accentHover: Color
    let accentSoft: Color
    let accentText: Color

    let green: Color
    let greenSoft: Color
    let greenText: Color

    let amber: Color
    let amberSoft: Color
    let amberText: Color

    let red: Color
    let redSoft: Color
    let redText: Color

    static let obsidianDark = LinkGetPalette(
        isDark: true,
        canvas: Color(hex: 0x1E1F24),
        surface: Color(hex: 0x26282E),
        elevated: Color(hex: 0x2F323A),
        hover: Color(hex: 0x383B44),
        sidebar: Color(hex: 0x1A1B20),
        sidebarActiveFill: Color.white.opacity(0.11),
        segmentedThumb: Color(hex: 0x3B3E48),
        segmentedThumbBorder: Color.white.opacity(0.16),
        selectedCardFill: Color(hex: 0x4E7BF5).opacity(0.16),
        secondaryControlFill: Color(hex: 0x2E3038),
        secondaryControlBorder: Color.white.opacity(0.12),
        switchOffTrack: Color.white.opacity(0.18),
        switchOffBorder: Color.white.opacity(0.24),
        border: Color.white.opacity(0.085),
        borderHover: Color.white.opacity(0.16),
        accentRing: Color(hex: 0x5B86FA),
        textPrimary: Color(hex: 0xF5F6F8),
        textSecondary: Color(hex: 0xA6ACB8),
        textTertiary: Color(hex: 0x8C92A0),
        accent: Color(hex: 0x4E7BF5),
        accentHover: Color(hex: 0x628CF8),
        accentSoft: Color(hex: 0x4E7BF5).opacity(0.18),
        accentText: Color(hex: 0x89ADFF),
        green: Color(hex: 0x34C759),
        greenSoft: Color(hex: 0x34C759).opacity(0.16),
        greenText: Color(hex: 0x5CE07E),
        amber: Color(hex: 0xFF9F0A),
        amberSoft: Color(hex: 0xFF9F0A).opacity(0.16),
        amberText: Color(hex: 0xFFB84D),
        red: Color(hex: 0xFF453A),
        redSoft: Color(hex: 0xFF453A).opacity(0.16),
        redText: Color(hex: 0xFF7B73)
    )

    static let swissLight = LinkGetPalette(
        isDark: false,
        canvas: Color(hex: 0xF5F5F7),
        surface: Color(hex: 0xFFFFFF),
        elevated: Color(hex: 0xEAECEF),
        hover: Color(hex: 0xE1E4EA),
        sidebar: Color(hex: 0xECEEF2),
        sidebarActiveFill: Color.black.opacity(0.075),
        segmentedThumb: Color(hex: 0xFFFFFF),
        segmentedThumbBorder: Color.black.opacity(0.12),
        selectedCardFill: Color(hex: 0x3366EE).opacity(0.07),
        secondaryControlFill: Color(hex: 0xFFFFFF),
        secondaryControlBorder: Color.black.opacity(0.12),
        switchOffTrack: Color(hex: 0xCBD2DC),
        switchOffBorder: Color(hex: 0x94A3B8),
        border: Color.black.opacity(0.075),
        borderHover: Color.black.opacity(0.14),
        accentRing: Color(hex: 0x3366EE),
        textPrimary: Color(hex: 0x1D1D1F),
        textSecondary: Color(hex: 0x515863),
        textTertiary: Color(hex: 0x666E7A),
        accent: Color(hex: 0x3366EE),
        accentHover: Color(hex: 0x2656D8),
        accentSoft: Color(hex: 0x3366EE).opacity(0.10),
        accentText: Color(hex: 0x2452CC),
        green: Color(hex: 0x28A745),
        greenSoft: Color(hex: 0x28A745).opacity(0.12),
        greenText: Color(hex: 0x1D7A34),
        amber: Color(hex: 0xC67D00),
        amberSoft: Color(hex: 0xE59A00).opacity(0.14),
        amberText: Color(hex: 0x8A5600),
        red: Color(hex: 0xD93025),
        redSoft: Color(hex: 0xD93025).opacity(0.11),
        redText: Color(hex: 0xB3261E)
    )

    static func resolve(_ mode: AppThemeMode, systemScheme: ColorScheme) -> LinkGetPalette {
        switch mode {
        case .dark: return .obsidianDark
        case .light: return .swissLight
        case .system: return systemScheme == .dark ? .obsidianDark : .swissLight
        }
    }

    static func resolve(_ mode: AppThemeMode, systemIsDark: Bool) -> LinkGetPalette {
        switch mode {
        case .dark: return .obsidianDark
        case .light: return .swissLight
        case .system: return systemIsDark ? .obsidianDark : .swissLight
        }
    }
}

/// Observes the REAL macOS system Light/Dark preference without being polluted by SwiftUI `.preferredColorScheme`.
@MainActor
final class SystemAppearanceMonitor: ObservableObject {
    static let shared = SystemAppearanceMonitor()
    @Published private(set) var isDark: Bool

    private init() {
        self.isDark = Self.readSystemIsDark()
        DistributedNotificationCenter.default().addObserver(
            forName: Notification.Name("AppleInterfaceThemeChangedNotification"),
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in
                self?.isDark = Self.readSystemIsDark()
            }
        }
    }

    static func readSystemIsDark() -> Bool {
        if let style = UserDefaults.standard.string(forKey: "AppleInterfaceStyle") {
            return style.caseInsensitiveCompare("Dark") == .orderedSame
        }
        return false
    }
}

/// True macOS frosted vibrancy backed by `NSVisualEffectView` (used for Ice-style sidebar & Maccy/Stats popover).
struct VisualEffectBlur: NSViewRepresentable {
    var material: NSVisualEffectView.Material
    var blendingMode: NSVisualEffectView.BlendingMode = .behindWindow
    var state: NSVisualEffectView.State = .active

    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.material = material
        view.blendingMode = blendingMode
        view.state = state
        return view
    }

    func updateNSView(_ nsView: NSVisualEffectView, context: Context) {
        nsView.material = material
        nsView.blendingMode = blendingMode
        nsView.state = state
    }
}

/// Maccy-style full-width hoverable native macOS menu row with trailing keyboard shortcut.
struct MaccyMenuRow: View {
    @Environment(\.lgPalette) private var palette
    let title: String
    var symbol: String? = nil
    var tint: Color? = nil
    var shortcut: String? = nil
    var isDestructive: Bool = false
    let action: () -> Void
    @State private var isHovered = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) {
                if let symbol {
                    Image(systemName: symbol)
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundStyle(isHovered ? Color.white : (isDestructive ? palette.redText : (tint ?? palette.textSecondary)))
                        .frame(width: 16)
                }
                Text(title)
                    .font(.system(size: 12.5, weight: .regular))
                    .foregroundStyle(isHovered ? Color.white : (isDestructive ? palette.redText : palette.textPrimary))
                    .lineLimit(1)
                Spacer(minLength: 8)
                if let shortcut {
                    Text(shortcut)
                        .font(.system(size: 11, weight: .regular))
                        .monospacedDigit()
                        .foregroundStyle(isHovered ? Color.white.opacity(0.85) : palette.textTertiary)
                }
            }
            .padding(.horizontal, 9)
            .padding(.vertical, 5.5)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(isHovered ? palette.accent : Color.clear)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { isHovered = $0 }
    }
}

// MARK: - Stats / Apple System Settings Visual Craft Primitives

enum StatsBrandColors {
    static func forSection(_ section: WorkspaceSection) -> Color {
        switch section {
        case .inbox: return Color(hex: 0x007AFF)
        case .library: return Color(hex: 0xFF9500)
        case .cloud: return Color(hex: 0x0EA5E9)
        case .accounts: return Color(hex: 0x34C759)
        case .mcp: return Color(hex: 0xAF52DE)
        case .settings: return Color(hex: 0x64748B)
        }
    }

    static func forPlatform(_ key: String) -> Color {
        let lower = key.lowercased()
        if lower.contains("weixin") || lower.contains("wechat") { return Color(hex: 0x07C160) }
        if lower.contains("bilibili") || lower.contains("b站") { return Color(hex: 0xFB7299) }
        if lower.contains("telegram") || lower == "tg" { return Color(hex: 0x2AABEE) }
        if lower.contains("baidu") || lower.contains("百度") { return Color(hex: 0x2932E1) }
        if lower.contains("quark") || lower.contains("夸克") { return Color(hex: 0x7C3AED) }
        if lower.contains("123") { return Color(hex: 0x06B6D4) }
        if lower.contains("pikpak") { return Color(hex: 0x4F46E5) }
        if lower.contains("mega") { return Color(hex: 0xD9272E) }
        if lower.contains("gdrive") || lower.contains("google") { return Color(hex: 0xF59E0B) }
        if lower.contains("youtube") { return Color(hex: 0xFF3B30) }
        if lower.contains("xiaohongshu") || lower.contains("小红书") { return Color(hex: 0xFF2442) }
        if lower.contains("douyin") || lower.contains("tiktok") { return Color(hex: 0xFF2D55) }
        if lower.contains("torrent") || lower.contains("magnet") { return Color(hex: 0x10B981) }
        return Color(hex: 0x007AFF)
    }
}

/// Crisp macOS System Settings / Stats colorful rounded-square icon tile.
struct MacIconTile: View {
    let symbol: String
    let color: Color
    var size: CGFloat = 24
    var iconScale: CGFloat = 0.52

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.26, style: .continuous)
                .fill(
                    LinearGradient(
                        colors: [color.opacity(0.88), color],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                )
            RoundedRectangle(cornerRadius: size * 0.26, style: .continuous)
                .strokeBorder(Color.white.opacity(0.22), lineWidth: 0.5)
            Image(systemName: symbol)
                .font(.system(size: size * iconScale, weight: .semibold))
                .foregroundStyle(Color.white)
        }
        .frame(width: size, height: size)
        .shadow(color: color.opacity(0.24), radius: 2, y: 1)
    }
}

/// Authentic `Stats`-style circular gauge ring with bold center telemetry value.
struct StatsGaugeRing: View {
    @Environment(\.lgPalette) private var palette
    let progress: Double
    let color: Color
    let centerText: String
    var secondaryColor: Color? = nil
    var size: CGFloat = 48
    var lineWidth: CGFloat = 5.5

    var body: some View {
        ZStack {
            Circle()
                .stroke(
                    palette.isDark ? Color.white.opacity(0.11) : Color.black.opacity(0.08),
                    lineWidth: lineWidth
                )
            Circle()
                .trim(from: 0, to: CGFloat(max(0.04, min(1.0, progress))))
                .stroke(
                    AngularGradient(
                        gradient: Gradient(colors: [secondaryColor ?? color.opacity(0.75), color]),
                        center: .center,
                        startAngle: .degrees(0),
                        endAngle: .degrees(360)
                    ),
                    style: StrokeStyle(lineWidth: lineWidth, lineCap: .round)
                )
                .rotationEffect(.degrees(-90))
                .animation(.easeOut(duration: 0.35), value: progress)

            Text(centerText)
                .font(.system(size: size * 0.24, weight: .bold, design: .rounded))
                .monospacedDigit()
                .foregroundStyle(palette.textPrimary)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
        }
        .frame(width: size, height: size)
    }
}

struct StatsSegmentSlice: Identifiable {
    let id: String
    let label: String
    let count: Int
    let color: Color
}

/// Authentic `Stats`-style horizontal segmented breakdown bar + colored dot legend.
struct StatsSegmentedMeterBar: View {
    @Environment(\.lgPalette) private var palette
    let slices: [StatsSegmentSlice]
    var barHeight: CGFloat = 7

    private var total: Int {
        max(1, slices.reduce(0) { $0 + max(0, $1.count) })
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            GeometryReader { geo in
                let nonZero = slices.filter { $0.count > 0 }
                let gap: CGFloat = 2
                let available = max(0, geo.size.width - gap * CGFloat(max(0, nonZero.count - 1)))
                HStack(spacing: gap) {
                    if nonZero.isEmpty {
                        Capsule()
                            .fill(palette.isDark ? Color.white.opacity(0.10) : Color.black.opacity(0.08))
                    } else {
                        ForEach(nonZero) { slice in
                            let width = max(6, available * CGFloat(slice.count) / CGFloat(total))
                            RoundedRectangle(cornerRadius: barHeight / 2, style: .continuous)
                                .fill(slice.color)
                                .frame(width: width)
                        }
                    }
                }
            }
            .frame(height: barHeight)

            HStack(spacing: 12) {
                ForEach(slices) { slice in
                    HStack(spacing: 5) {
                        Circle()
                            .fill(slice.color)
                            .frame(width: 6.5, height: 6.5)
                        Text(slice.label)
                            .font(.system(size: 11))
                            .foregroundStyle(palette.textSecondary)
                        Text("\(slice.count)")
                            .font(.system(size: 11, weight: .semibold))
                            .monospacedDigit()
                            .foregroundStyle(palette.textPrimary)
                    }
                }
                Spacer(minLength: 0)
            }
        }
    }
}

/// Keeps the host NSWindow's `NSAppearance` in lockstep with `AppThemeMode` so AppKit menus/chrome match Light/Dark.
struct WindowAppearanceSync: NSViewRepresentable {
    let theme: AppThemeMode

    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        DispatchQueue.main.async {
            apply(to: view.window)
        }
        return view
    }

    func updateNSView(_ nsView: NSView, context: Context) {
        DispatchQueue.main.async {
            apply(to: nsView.window)
        }
    }

    private func apply(to window: NSWindow?) {
        guard let window else { return }
        switch theme {
        case .system:
            window.appearance = nil
        case .dark:
            window.appearance = NSAppearance(named: .darkAqua)
        case .light:
            window.appearance = NSAppearance(named: .aqua)
        }
    }
}

private struct PaletteEnvironmentKey: EnvironmentKey {
    static let defaultValue: LinkGetPalette = .obsidianDark
}

extension EnvironmentValues {
    var lgPalette: LinkGetPalette {
        get { self[PaletteEnvironmentKey.self] }
        set { self[PaletteEnvironmentKey.self] = newValue }
    }
}

extension Color {
    init(hex: UInt32, alpha: Double = 1.0) {
        let r = Double((hex >> 16) & 0xFF) / 255.0
        let g = Double((hex >> 8) & 0xFF) / 255.0
        let b = Double(hex & 0xFF) / 255.0
        self.init(.sRGB, red: r, green: g, blue: b, opacity: alpha)
    }
}

// MARK: - Brand Glyph (Minimal Linear-Grade Geometric Mark)

struct LinkGetLogoGlyph: View {
    var size: CGFloat = 18
    @Environment(\.lgPalette) private var palette

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                .fill(palette.accent)
            Canvas { context, canvasSize in
                let w = canvasSize.width
                let h = canvasSize.height
                var stem = Path()
                stem.move(to: CGPoint(x: w * 0.50, y: h * 0.24))
                stem.addLine(to: CGPoint(x: w * 0.50, y: h * 0.64))
                context.stroke(stem, with: .color(.white), style: StrokeStyle(lineWidth: max(1.5, w * 0.11), lineCap: .round))

                var chevron = Path()
                chevron.move(to: CGPoint(x: w * 0.31, y: h * 0.48))
                chevron.addLine(to: CGPoint(x: w * 0.50, y: h * 0.67))
                chevron.addLine(to: CGPoint(x: w * 0.69, y: h * 0.48))
                context.stroke(chevron, with: .color(.white), style: StrokeStyle(lineWidth: max(1.5, w * 0.11), lineCap: .round, lineJoin: .round))

                var tray = Path()
                tray.move(to: CGPoint(x: w * 0.28, y: h * 0.78))
                tray.addLine(to: CGPoint(x: w * 0.72, y: h * 0.78))
                context.stroke(tray, with: .color(.white.opacity(0.85)), style: StrokeStyle(lineWidth: max(1.4, w * 0.10), lineCap: .round))
            }
        }
        .frame(width: size, height: size)
    }
}

// MARK: - Vector-Sharp CoreImage QR Code Renderer

enum QRCodeRenderer {
    private static let context = CIContext()

    static func makeNSImage(from payload: String, size: CGFloat = 200) -> NSImage? {
        guard let data = payload.data(using: .utf8), !data.isEmpty else { return nil }
        let filter = CIFilter.qrCodeGenerator()
        filter.setValue(data, forKey: "inputMessage")
        filter.setValue("M", forKey: "inputCorrectionLevel")
        guard let outputImage = filter.outputImage else { return nil }

        let extent = outputImage.extent
        guard extent.width > 0, extent.height > 0 else { return nil }
        let scale = max(1.0, floor((size * 2.0) / extent.width))
        let transformed = outputImage.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
        guard let cgImage = context.createCGImage(transformed, from: transformed.extent) else { return nil }
        return NSImage(cgImage: cgImage, size: NSSize(width: size, height: size))
    }
}

struct RemoteQRImageView: View {
    @Environment(\.displayScale) private var displayScale
    let urlString: String
    var size: CGFloat = 172

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        Group {
            if let url = URL(string: urlString),
               let scheme = url.scheme?.lowercased(),
               scheme == "https" || scheme == "http" {
                AsyncImage(url: url) { phase in
                    switch phase {
                    case .empty:
                        ProgressView()
                            .controlSize(.regular)
                    case .success(let image):
                        image
                            .interpolation(.none)
                            .resizable()
                            .scaledToFit()
                    case .failure:
                        Image(systemName: "exclamationmark.triangle")
                            .font(.system(size: size * 0.28))
                            .foregroundStyle(Color.black.opacity(0.45))
                    @unknown default:
                        ProgressView()
                            .controlSize(.regular)
                    }
                }
            } else {
                Image(systemName: "qrcode")
                    .font(.system(size: size * 0.45))
                    .foregroundStyle(Color.black.opacity(0.4))
            }
        }
        .frame(width: size, height: size)
        .padding(12)
        .background(Color.white)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                .strokeBorder(Color.black.opacity(0.10), lineWidth: hairline)
        )
    }
}

struct QRCodeImageView: View {
    @Environment(\.displayScale) private var displayScale
    let payload: String
    var size: CGFloat = 172

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        Group {
            if let nsImage = QRCodeRenderer.makeNSImage(from: payload, size: size) {
                Image(nsImage: nsImage)
                    .interpolation(.none)
                    .resizable()
                    .scaledToFit()
            } else {
                Image(systemName: "qrcode")
                    .font(.system(size: size * 0.45))
                    .foregroundStyle(Color.black.opacity(0.4))
            }
        }
        .frame(width: size, height: size)
        .padding(12)
        .background(Color.white)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                .strokeBorder(Color.black.opacity(0.10), lineWidth: hairline)
        )
    }
}

// MARK: - Unified Workspace Page Header (Eliminates 2-6pt Cross-View Drift)

struct WorkspacePageHeader<Trailing: View>: View {
    @Environment(\.lgPalette) private var palette
    let title: String
    let subtitle: String
    @ViewBuilder let trailing: () -> Trailing

    init(
        title: String,
        subtitle: String,
        @ViewBuilder trailing: @escaping () -> Trailing
    ) {
        self.title = title
        self.subtitle = subtitle
        self.trailing = trailing
    }

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            Text(subtitle)
                .font(.system(size: 13, weight: .regular))
                .foregroundStyle(palette.textSecondary)
                .lineLimit(1)
            Spacer(minLength: 8)
            trailing()
        }
    }
}

extension WorkspacePageHeader where Trailing == EmptyView {
    init(title: String, subtitle: String) {
        self.title = title
        self.subtitle = subtitle
        self.trailing = { EmptyView() }
    }
}

// MARK: - Reusable Linear Primitives

struct LinearSurfaceCard<Content: View>: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    var elevated: Bool = false
    var highlighted: Bool = false
    var padding: CGFloat = 12
    @ViewBuilder let content: () -> Content

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        content()
            .padding(padding)
            .background(elevated ? palette.elevated : palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .strokeBorder(
                        highlighted ? palette.accentRing : palette.border,
                        lineWidth: highlighted ? 1.5 : hairline
                    )
            )
            .shadow(
                color: (!palette.isDark && !elevated) ? Color.black.opacity(0.025) : Color.clear,
                radius: 2,
                y: 0.5
            )
    }
}

struct LinearPillBadge: View {
    @Environment(\.displayScale) private var displayScale
    let text: String
    var symbol: String? = nil
    var tint: Color
    var background: Color
    var borderColor: Color? = nil

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        HStack(spacing: 4) {
            if let symbol {
                Image(systemName: symbol)
                    .font(.system(size: 10, weight: .medium))
            }
            Text(text)
                .font(.system(size: 11, weight: .medium))
                .monospacedDigit()
                .lineLimit(1)
        }
        .foregroundStyle(tint)
        .padding(.horizontal, 8)
        .padding(.vertical, 3)
        .background(Capsule().fill(background))
        .overlay(
            Capsule()
                .strokeBorder(borderColor ?? Color.clear, lineWidth: borderColor != nil ? hairline : 0)
        )
        .clipShape(Capsule())
        .fixedSize(horizontal: true, vertical: false)
    }
}

struct LinearSegmentedOption<Value: Hashable>: Identifiable {
    let value: Value
    let title: String
    let symbol: String?

    var id: Value { value }

    init(value: Value, title: String, symbol: String? = nil) {
        self.value = value
        self.title = title
        self.symbol = symbol
    }
}

/// High-contrast native TextField using SwiftUI `prompt:` (guaranteed >= 5.0:1 AA in Dark & Light, zero IME/AX overlap)
struct LinearTextField: View {
    @Environment(\.lgPalette) private var palette
    let placeholder: String
    @Binding var text: String
    var font: Font = .system(size: 12.5)
    var onSubmit: (() -> Void)? = nil

    var body: some View {
        TextField(
            "",
            text: $text,
            prompt: Text(placeholder).foregroundColor(palette.textTertiary)
        )
        .textFieldStyle(.plain)
        .font(font)
        .foregroundStyle(palette.textPrimary)
        .onSubmit {
            onSubmit?()
        }
    }
}

struct LinearSecureField: View {
    @Environment(\.lgPalette) private var palette
    let placeholder: String
    @Binding var text: String
    var font: Font = .system(size: 12.5, design: .monospaced)

    var body: some View {
        SecureField(
            "",
            text: $text,
            prompt: Text(placeholder).foregroundColor(palette.textTertiary)
        )
        .textFieldStyle(.plain)
        .font(font)
        .foregroundStyle(palette.textPrimary)
    }
}

/// Unified Segmented Control (`cornerRadius: 7` outer well, `5` active thumb with crisp Dark/Light elevation)
struct LinearSegmentedControl<Value: Hashable>: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    let options: [LinearSegmentedOption<Value>]
    @Binding var selection: Value
    var expand: Bool = false
    var compact: Bool = false
    var onChange: ((Value) -> Void)? = nil

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        HStack(spacing: 2) {
            ForEach(options) { opt in
                let active = selection == opt.value
                Button {
                    withAnimation(.easeOut(duration: 0.14)) {
                        selection = opt.value
                        onChange?(opt.value)
                    }
                } label: {
                    HStack(spacing: 4) {
                        if let symbol = opt.symbol {
                            Image(systemName: symbol)
                                .font(.system(size: compact ? 10 : 11, weight: active ? .semibold : .regular))
                        }
                        Text(opt.title)
                            .font(.system(size: compact ? 11 : 11.5, weight: active ? .semibold : .medium))
                            .lineLimit(1)
                    }
                    .foregroundStyle(active ? palette.textPrimary : palette.textSecondary)
                    .padding(.horizontal, expand ? 6 : (compact ? 8 : 10))
                    .padding(.vertical, compact ? 4 : 5)
                    .frame(maxWidth: expand ? .infinity : nil)
                    .background(
                        RoundedRectangle(cornerRadius: LGRadius.segThumb, style: .continuous)
                            .fill(active ? palette.segmentedThumb : Color.clear)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.segThumb, style: .continuous)
                            .strokeBorder(
                                active ? palette.segmentedThumbBorder : Color.clear,
                                lineWidth: active ? 1.0 : 0
                            )
                    )
                    .shadow(
                        color: (active && !palette.isDark) ? Color.black.opacity(0.08) : Color.clear,
                        radius: 3,
                        y: 1
                    )
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(active ? [.isButton, .isSelected] : [.isButton])
            }
        }
        .padding(2)
        .background(
            RoundedRectangle(cornerRadius: LGRadius.segOuter, style: .continuous)
                .fill(palette.elevated)
        )
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.segOuter, style: .continuous)
                .strokeBorder(palette.border, lineWidth: hairline)
        )
    }
}

struct LinearKeyCap: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    let label: String

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        Text(label)
            .font(.system(size: 10, weight: .medium, design: .rounded))
            .monospacedDigit()
            .foregroundStyle(palette.textSecondary)
            .padding(.horizontal, 5)
            .padding(.vertical, 2)
            .background(palette.elevated)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                    .strokeBorder(palette.border, lineWidth: hairline)
            )
            .fixedSize(horizontal: true, vertical: false)
    }
}

struct LinearPrimaryButtonStyle: ButtonStyle {
    @Environment(\.lgPalette) private var palette
    @Environment(\.isEnabled) private var isEnabled
    var compact: Bool = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .lineLimit(1)
            .font(.system(size: compact ? 11.5 : 12.5, weight: .semibold))
            .foregroundStyle(isEnabled ? Color.white : Color.white.opacity(0.75))
            .padding(.horizontal, compact ? 10 : 14)
            .padding(.vertical, compact ? 5 : 7)
            .background(
                isEnabled
                    ? (configuration.isPressed ? palette.accentHover : palette.accent)
                    : palette.accent.opacity(0.38)
            )
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
            .opacity(configuration.isPressed ? 0.92 : 1.0)
            .animation(.easeOut(duration: 0.14), value: configuration.isPressed)
    }
}

struct LinearGhostButtonStyle: ButtonStyle {
    @Environment(\.lgPalette) private var palette
    @Environment(\.isEnabled) private var isEnabled
    @Environment(\.displayScale) private var displayScale
    var compact: Bool = false

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .lineLimit(1)
            .font(.system(size: compact ? 11 : 12, weight: .medium))
            .foregroundStyle(isEnabled ? palette.textPrimary : palette.textTertiary)
            .padding(.horizontal, compact ? 8.5 : 11)
            .padding(.vertical, compact ? 4.5 : 6)
            .background(
                configuration.isPressed
                    ? palette.hover
                    : palette.secondaryControlFill
            )
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                    .strokeBorder(
                        configuration.isPressed ? palette.borderHover : palette.secondaryControlBorder,
                        lineWidth: palette.isDark ? hairline : 1.0
                    )
            )
            .shadow(
                color: (!palette.isDark && isEnabled && !configuration.isPressed) ? Color.black.opacity(0.04) : Color.clear,
                radius: 2,
                y: 1
            )
            .opacity(isEnabled ? 1.0 : 0.5)
            .animation(.easeOut(duration: 0.14), value: configuration.isPressed)
    }
}

/// Refined Indigo-tinted bordered CTA for secondary-tier actions (e.g. unconnected platform cards)
struct LinearSoftAccentButtonStyle: ButtonStyle {
    @Environment(\.lgPalette) private var palette
    @Environment(\.isEnabled) private var isEnabled
    @Environment(\.displayScale) private var displayScale
    var compact: Bool = false

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: compact ? 11.5 : 12, weight: .semibold))
            .foregroundStyle(isEnabled ? palette.accentText : palette.textTertiary)
            .padding(.horizontal, compact ? 9 : 12)
            .padding(.vertical, compact ? 5 : 6.5)
            .background(
                configuration.isPressed
                    ? palette.accent.opacity(palette.isDark ? 0.24 : 0.16)
                    : palette.accentSoft
            )
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                    .strokeBorder(palette.accent.opacity(palette.isDark ? 0.34 : 0.32), lineWidth: palette.isDark ? hairline : 1.0)
            )
            .opacity(isEnabled ? 1.0 : 0.5)
            .animation(.easeOut(duration: 0.14), value: configuration.isPressed)
    }
}

struct LinearIconButton: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    let symbol: String
    var help: String = ""
    var active: Bool = false
    let action: () -> Void
    @State private var hovered = false

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(active ? palette.accentText : (hovered ? palette.textPrimary : palette.textSecondary))
                .frame(width: 26, height: 26)
                .background(hovered ? palette.hover : (active ? palette.accentSoft : Color.clear))
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(hovered ? palette.border : Color.clear, lineWidth: hairline)
                )
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
        .help(help)
        .animation(.easeOut(duration: 0.14), value: hovered)
    }
}

struct LinearSwitchToggleStyle: ToggleStyle {
    @Environment(\.lgPalette) private var palette
    var lang: ResolvedLanguage = .zh

    func makeBody(configuration: Configuration) -> some View {
        let stateLabel = configuration.isOn
            ? (lang.isChinese ? "已开启" : "On")
            : (lang.isChinese ? "已关闭" : "Off")
        return Button {
            withAnimation(.easeOut(duration: 0.14)) {
                configuration.isOn.toggle()
            }
        } label: {
            ZStack(alignment: configuration.isOn ? .trailing : .leading) {
                Capsule()
                    .fill(configuration.isOn ? palette.accent : palette.switchOffTrack)
                    .overlay(
                        Capsule()
                            .strokeBorder(
                                configuration.isOn ? Color.clear : palette.switchOffBorder,
                                lineWidth: 1.0
                            )
                    )
                    .frame(width: 30, height: 17)

                Circle()
                    .fill(Color.white)
                    .frame(width: 13, height: 13)
                    .shadow(color: Color.black.opacity(0.22), radius: 1.5, y: 0.5)
                    .padding(2)
            }
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(configuration.isOn ? [.isButton, .isSelected] : [.isButton])
        .accessibilityValue(stateLabel)
    }
}

struct LinearHairlineDivider: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    var vertical: Bool = false

    private var thickness: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        if vertical {
            Rectangle()
                .fill(palette.border)
                .frame(width: thickness)
        } else {
            Rectangle()
                .fill(palette.border)
                .frame(height: thickness)
        }
    }
}

struct LinearProgressBar: View {
    @Environment(\.lgPalette) private var palette
    let progress: Double
    var tint: Color? = nil

    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .leading) {
                RoundedRectangle(cornerRadius: LGRadius.pill)
                    .fill(palette.hover)
                RoundedRectangle(cornerRadius: LGRadius.pill)
                    .fill(tint ?? palette.accent)
                    .frame(width: max(2, geo.size.width * min(max(progress, 0), 1)))
            }
        }
        .frame(height: 4)
    }
}

struct LinearEmptyState: View {
    @Environment(\.lgPalette) private var palette
    let symbol: String
    let message: String
    var subtitle: String? = nil

    var body: some View {
        VStack(spacing: 8) {
            Image(systemName: symbol)
                .font(.system(size: 20, weight: .light))
                .foregroundStyle(palette.textTertiary)
            Text(message)
                .font(.system(size: 12.5, weight: .medium))
                .foregroundStyle(palette.textSecondary)
                .multilineTextAlignment(.center)
            if let subtitle, !subtitle.isEmpty {
                Text(subtitle)
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.textTertiary)
                    .multilineTextAlignment(.center)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 28)
    }
}
