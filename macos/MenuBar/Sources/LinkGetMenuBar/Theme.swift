import AppKit
import CoreImage
import CoreImage.CIFilterBuiltins
import LinkGetMenuBarCore
import SwiftUI

// MARK: - Strict Radius Ladder (4 / 6 / 8 / 12 + 9999)

enum LGRadius {
    static let xs: CGFloat = 4
    static let sm: CGFloat = 6
    static let md: CGFloat = 8
    static let lg: CGFloat = 12
    static let pill: CGFloat = 9999
}

// MARK: - Obsidian Dark + Swiss Light Palette

struct LinkGetPalette: Equatable {
    let isDark: Bool

    let canvas: Color
    let surface: Color
    let elevated: Color
    let hover: Color
    let sidebar: Color
    let sidebarActiveFill: Color

    let border: Color
    let borderHover: Color
    let accentRing: Color

    let textPrimary: Color
    let textSecondary: Color
    let textMuted: Color
    let textSubtle: Color

    let accent: Color
    let accentHover: Color
    let accentSoft: Color

    let green: Color
    let greenSoft: Color
    let amber: Color
    let amberSoft: Color
    let red: Color
    let redSoft: Color

    static let obsidianDark = LinkGetPalette(
        isDark: true,
        canvas: Color(hex: 0x08090A),
        surface: Color(hex: 0x121316),
        elevated: Color(hex: 0x17191E),
        hover: Color(hex: 0x1F2229),
        sidebar: Color(hex: 0x0C0D10),
        sidebarActiveFill: Color.white.opacity(0.07),
        border: Color.white.opacity(0.08),
        borderHover: Color.white.opacity(0.15),
        accentRing: Color(hex: 0x5E6AD2),
        textPrimary: Color(hex: 0xF7F8F8),
        textSecondary: Color(hex: 0xD0D6E0),
        textMuted: Color(hex: 0x8A8F98),
        textSubtle: Color(hex: 0x62666D),
        accent: Color(hex: 0x5E6AD2),
        accentHover: Color(hex: 0x6D78E0),
        accentSoft: Color(hex: 0x5E6AD2).opacity(0.16),
        green: Color(hex: 0x46A758),
        greenSoft: Color(hex: 0x46A758).opacity(0.14),
        amber: Color(hex: 0xE5A00D),
        amberSoft: Color(hex: 0xE5A00D).opacity(0.14),
        red: Color(hex: 0xE5484D),
        redSoft: Color(hex: 0xE5484D).opacity(0.14)
    )

    static let swissLight = LinkGetPalette(
        isDark: false,
        canvas: Color(hex: 0xFAFAFB),
        surface: Color(hex: 0xFFFFFF),
        elevated: Color(hex: 0xF3F4F6),
        hover: Color(hex: 0xEAECEF),
        sidebar: Color(hex: 0xF5F6F8),
        sidebarActiveFill: Color.black.opacity(0.06),
        border: Color.black.opacity(0.08),
        borderHover: Color.black.opacity(0.15),
        accentRing: Color(hex: 0x5E6AD2),
        textPrimary: Color(hex: 0x0F1115),
        textSecondary: Color(hex: 0x374151),
        textMuted: Color(hex: 0x4B5563),
        textSubtle: Color(hex: 0x6B7280),
        accent: Color(hex: 0x5E6AD2),
        accentHover: Color(hex: 0x4F5BC4),
        accentSoft: Color(hex: 0x5E6AD2).opacity(0.12),
        green: Color(hex: 0x2F8A42),
        greenSoft: Color(hex: 0x46A758).opacity(0.13),
        amber: Color(hex: 0xB97C00),
        amberSoft: Color(hex: 0xE5A00D).opacity(0.15),
        red: Color(hex: 0xD13438),
        redSoft: Color(hex: 0xE5484D).opacity(0.12)
    )

    static func resolve(_ mode: AppThemeMode, systemScheme: ColorScheme) -> LinkGetPalette {
        switch mode {
        case .dark: return .obsidianDark
        case .light: return .swissLight
        case .system: return systemScheme == .dark ? .obsidianDark : .swissLight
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
                // Downward precision arrow + minimal bar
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
        guard let data = payload.data(using: .utf8) else { return nil }
        let filter = CIFilter.qrCodeGenerator()
        filter.setValue(data, forKey: "inputMessage")
        filter.setValue("M", forKey: "inputCorrectionLevel")
        guard let outputImage = filter.outputImage else { return nil }

        let extent = outputImage.extent
        guard extent.width > 0, extent.height > 0 else { return nil }
        let scale = max(1.0, floor((size * 2.0) / extent.width))
        let transformed = outputImage.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
        guard let cgImage = context.createCGImage(transformed, from: transformed.extent) else { return nil }
        let nsImage = NSImage(cgImage: cgImage, size: NSSize(width: size, height: size))
        return nsImage
    }
}

struct QRCodeImageView: View {
    let payload: String
    var size: CGFloat = 172

    var body: some View {
        Group {
            if let nsImage = QRCodeRenderer.makeNSImage(from: payload, size: size) {
                Image(nsImage: nsImage)
                    .interpolation(.none)
                    .resizable()
                    .scaledToFit()
            } else {
                Image(systemName: "qrcode")
                    .font(.system(size: size * 0.5))
                    .foregroundStyle(.black)
            }
        }
        .frame(width: size, height: size)
        .padding(12)
        .background(Color.white)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                .stroke(Color.black.opacity(0.08), lineWidth: 1)
        )
    }
}

// MARK: - Reusable Linear Primitives

struct LinearSurfaceCard<Content: View>: View {
    @Environment(\.lgPalette) private var palette
    var elevated: Bool = false
    var highlighted: Bool = false
    var padding: CGFloat = 12
    @ViewBuilder let content: () -> Content

    var body: some View {
        content()
            .padding(padding)
            .background(elevated ? palette.elevated : palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                    .stroke(highlighted ? palette.accentRing : palette.border, lineWidth: 1)
            )
    }
}

struct LinearPillBadge: View {
    let text: String
    var symbol: String? = nil
    var tint: Color
    var background: Color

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
        .background(background)
        .clipShape(Capsule())
    }
}

struct LinearKeyCap: View {
    @Environment(\.lgPalette) private var palette
    let label: String

    var body: some View {
        Text(label)
            .font(.system(size: 10, weight: .medium, design: .rounded))
            .monospacedDigit()
            .foregroundStyle(palette.textMuted)
            .padding(.horizontal, 5)
            .padding(.vertical, 2)
            .background(palette.elevated)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                    .stroke(palette.border, lineWidth: 1)
            )
    }
}

struct LinearPrimaryButtonStyle: ButtonStyle {
    @Environment(\.lgPalette) private var palette
    var compact: Bool = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: compact ? 11.5 : 12.5, weight: .medium))
            .foregroundStyle(Color.white)
            .padding(.horizontal, compact ? 10 : 14)
            .padding(.vertical, compact ? 5 : 7)
            .background(configuration.isPressed ? palette.accentHover : palette.accent)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
            .opacity(configuration.isPressed ? 0.92 : 1.0)
            .animation(.easeOut(duration: 0.14), value: configuration.isPressed)
    }
}

struct LinearGhostButtonStyle: ButtonStyle {
    @Environment(\.lgPalette) private var palette
    var compact: Bool = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: compact ? 11 : 12, weight: .medium))
            .foregroundStyle(palette.textSecondary)
            .padding(.horizontal, compact ? 8 : 10)
            .padding(.vertical, compact ? 4 : 6)
            .background(configuration.isPressed ? palette.hover : palette.elevated)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                    .stroke(configuration.isPressed ? palette.borderHover : palette.border, lineWidth: 1)
            )
            .animation(.easeOut(duration: 0.14), value: configuration.isPressed)
    }
}

struct LinearIconButton: View {
    @Environment(\.lgPalette) private var palette
    let symbol: String
    var help: String = ""
    var active: Bool = false
    let action: () -> Void
    @State private var hovered = false

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(active ? palette.accent : (hovered ? palette.textPrimary : palette.textMuted))
                .frame(width: 26, height: 26)
                .background(hovered ? palette.hover : (active ? palette.accentSoft : Color.clear))
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .stroke(hovered ? palette.border : Color.clear, lineWidth: 1)
                )
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
        .help(help)
        .animation(.easeOut(duration: 0.14), value: hovered)
    }
}

struct LinearHairlineDivider: View {
    @Environment(\.lgPalette) private var palette
    var vertical: Bool = false

    var body: some View {
        if vertical {
            Rectangle()
                .fill(palette.border)
                .frame(width: 1)
        } else {
            Rectangle()
                .fill(palette.border)
                .frame(height: 1)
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

    var body: some View {
        VStack(spacing: 8) {
            Image(systemName: symbol)
                .font(.system(size: 20, weight: .light))
                .foregroundStyle(palette.textSubtle)
            Text(message)
                .font(.system(size: 12))
                .foregroundStyle(palette.textMuted)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 28)
    }
}
