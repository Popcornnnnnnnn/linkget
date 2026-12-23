import AppKit
import SwiftUI

/// Liquid Glass on macOS 26 and later. Older systems and older SDKs keep the solid look.
enum LiquidGlass {
    static var isAvailable: Bool {
        #if compiler(>=6.2)
        if #available(macOS 26.0, *) { return true }
        #endif
        return false
    }

    /// Puts a hosting view on a sheet of glass, or returns it unchanged where glass is missing.
    @MainActor
    static func container(around view: NSView, radius: CGFloat) -> NSView {
        #if compiler(>=6.2)
        if #available(macOS 26.0, *) {
            let glass = NSGlassEffectView()
            glass.cornerRadius = radius
            glass.contentView = view
            view.translatesAutoresizingMaskIntoConstraints = false
            NSLayoutConstraint.activate([
                view.topAnchor.constraint(equalTo: glass.topAnchor),
                view.bottomAnchor.constraint(equalTo: glass.bottomAnchor),
                view.leadingAnchor.constraint(equalTo: glass.leadingAnchor),
                view.trailingAnchor.constraint(equalTo: glass.trailingAnchor),
            ])
            return glass
        }
        #endif
        return view
    }

    @MainActor
    static func setRadius(_ radius: CGFloat, of container: NSView?) {
        #if compiler(>=6.2)
        if #available(macOS 26.0, *) { (container as? NSGlassEffectView)?.cornerRadius = radius }
        #endif
    }
}

private struct GlassKey: EnvironmentKey {
    static let defaultValue = false
}

extension EnvironmentValues {
    /// True for views drawn on a glass panel or window.
    var isGlass: Bool {
        get { self[GlassKey.self] }
        set { self[GlassKey.self] = newValue }
    }
}

extension View {
    @ViewBuilder
    func liquidGlass(in shape: some Shape, fill: Color, interactive: Bool = false) -> some View {
        #if compiler(>=6.2)
        if #available(macOS 26.0, *) {
            background(fill, in: shape).glassEffect(.regular.interactive(interactive), in: shape)
        } else {
            self
        }
        #else
        self
        #endif
    }
}

extension LinkGetPalette {
    /// Keeps text readable when a light panel sits over a dark window, or the other way round.
    var glassBase: Color { isDark ? .black.opacity(0.42) : .white.opacity(0.5) }

    /// Opaque fills would look like cut-outs on glass, so every surface becomes a tint.
    var onGlass: LinkGetPalette {
        var glass = self
        let ink = isDark ? Color.white : Color.black
        glass.canvas = .clear
        glass.surface = isDark ? .white.opacity(0.09) : .white.opacity(0.72)
        glass.elevated = ink.opacity(0.065)
        glass.hover = ink.opacity(0.1)
        glass.secondaryControlFill = ink.opacity(0.07)
        glass.secondaryControlBorder = .clear
        glass.textSecondary = ink.opacity(isDark ? 0.66 : 0.62)
        glass.textTertiary = ink.opacity(isDark ? 0.58 : 0.56)
        return glass
    }
}

/// A bar or card that floats above the panel. Solid before macOS 26.
struct Raised: ViewModifier {
    @Environment(\.lgPalette) private var palette
    @Environment(\.isGlass) private var glass
    let radius: CGFloat
    var interactive = false

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        if glass {
            content.liquidGlass(in: shape, fill: palette.surface, interactive: interactive)
        } else {
            content
                .background { shape.fill(palette.surface).shadow(color: .black.opacity(palette.isDark ? 0 : 0.05), radius: 3, y: 1) }
                .overlay(shape.strokeBorder(palette.border, lineWidth: 1))
        }
    }
}

extension View {
    func raised(_ radius: CGFloat, interactive: Bool = false) -> some View {
        modifier(Raised(radius: radius, interactive: interactive))
    }
}

/// Round icon button.
struct GlassIconButton: View {
    @Environment(\.lgPalette) private var palette
    let symbol: String
    let label: String
    var size: CGFloat = 32
    var showsDot = false
    let action: () -> Void

    var body: some View {
        Button(action: action) { GlassIcon(symbol: symbol, size: size, showsDot: showsDot) }
            .buttonStyle(.plain)
            .help(label)
            .accessibilityLabel(label)
    }
}

struct GlassIcon: View {
    @Environment(\.lgPalette) private var palette
    let symbol: String
    var size: CGFloat = 32
    var showsDot = false

    var body: some View {
        Image(systemName: symbol)
            .font(.system(size: size * 0.42, weight: .medium))
            .foregroundStyle(palette.textPrimary)
            .frame(width: size, height: size)
            .contentShape(Circle())
            .raised(size / 2, interactive: true)
            .overlay(alignment: .topTrailing) {
                if showsDot { Circle().fill(palette.amber).frame(width: 8, height: 8) }
            }
    }
}

/// Borderless panel below the status item. `NSPopover` cannot drop its arrow or change its corner radius.
@MainActor
final class GlassPanelController: NSObject, NSWindowDelegate {
    static let cornerRadius: CGFloat = 26
    /// Room for the shadow. The top only has the gap to the menu bar, so icons there stay clickable.
    fileprivate static let margins = NSEdgeInsets(top: 5, left: 32, bottom: 40, right: 32)
    private let panel: KeyPanel
    private var topCenter = CGPoint.zero
    private var contentSize = CGSize(width: 360, height: 320)
    private var lostFocusAt = Date.distantPast
    var onClose: (() -> Void)?

    var isShown: Bool { panel.isVisible }
    /// Clicking the status item takes key focus first, which already closed the panel.
    var justClosed: Bool { Date().timeIntervalSince(lostFocusAt) < 0.25 }
    var appearance: NSAppearance? {
        get { panel.appearance }
        set { panel.appearance = newValue }
    }

    init(content: some View) {
        panel = KeyPanel(contentRect: NSRect(x: 0, y: 0, width: 360, height: 320),
                         styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
        super.init()
        panel.level = .popUpMenu
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false // The system shadow follows the square window, not the rounded glass.
        panel.hidesOnDeactivate = false
        panel.isReleasedWhenClosed = false
        panel.animationBehavior = .utilityWindow
        panel.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary, .transient]
        panel.delegate = self
        let root = content
            .onGeometryChange(for: CGSize.self) { $0.size } action: { [weak self] size in
                // Resizing inside the layout pass would leave the content at its old position.
                DispatchQueue.main.async { self?.resize(to: size) }
            }
            .frame(maxHeight: .infinity, alignment: .top)
            .ignoresSafeArea()
        let hosting = NSHostingView(rootView: root)
        hosting.sizingOptions = []
        let backdrop = ShadowView()
        backdrop.onClick = { [weak self] in self?.close() }
        let glass = LiquidGlass.container(around: hosting, radius: Self.cornerRadius)
        glass.translatesAutoresizingMaskIntoConstraints = false
        backdrop.addSubview(glass)
        NSLayoutConstraint.activate([
            glass.topAnchor.constraint(equalTo: backdrop.topAnchor, constant: Self.margins.top),
            glass.bottomAnchor.constraint(equalTo: backdrop.bottomAnchor, constant: -Self.margins.bottom),
            glass.leadingAnchor.constraint(equalTo: backdrop.leadingAnchor, constant: Self.margins.left),
            glass.trailingAnchor.constraint(equalTo: backdrop.trailingAnchor, constant: -Self.margins.right),
        ])
        panel.contentView = backdrop
    }

    func show(below button: NSStatusBarButton) {
        guard let window = button.window else { return }
        let anchor = window.convertToScreen(button.convert(button.bounds, to: nil))
        show(at: CGPoint(x: anchor.midX, y: anchor.minY))
    }

    func show(at point: CGPoint) {
        topCenter = point
        panel.setFrame(frame(for: contentSize), display: true)
        panel.makeKeyAndOrderFront(nil)
    }

    func close() {
        guard panel.isVisible else { return }
        panel.orderOut(nil)
        onClose?()
    }

    func windowDidResignKey(_ notification: Notification) {
        guard panel.isVisible else { return }
        lostFocusAt = Date()
        close()
    }

    private func resize(to measured: CGSize) {
        let size = CGSize(width: ceil(measured.width), height: ceil(measured.height))
        guard size.height > 0, size != contentSize else { return }
        contentSize = size
        panel.setFrame(frame(for: size), display: true)
    }

    /// Keep the top edge in place while the content grows or shrinks.
    private func frame(for size: CGSize) -> NSRect {
        let edge = Self.margins
        var x = topCenter.x - size.width / 2
        if let screen = NSScreen.screens.first(where: { $0.frame.insetBy(dx: -1, dy: -1).contains(topCenter) })?.visibleFrame {
            x = min(max(x, screen.minX + 8), screen.maxX - size.width - 8)
        }
        let height = size.height + edge.top + edge.bottom
        return NSRect(x: x - edge.left, y: topCenter.y - height, width: size.width + edge.left + edge.right, height: height)
    }

    private final class KeyPanel: NSPanel {
        override var canBecomeKey: Bool { true }
        override func cancelOperation(_ sender: Any?) {
            (delegate as? GlassPanelController)?.close()
        }
    }

    /// Draws the shadow around the glass and leaves the inside empty, since glass shows what is behind it.
    private final class ShadowView: NSView {
        var onClick: (() -> Void)?
        private let shadowLayer = CALayer()

        init() {
            super.init(frame: .zero)
            wantsLayer = true
            shadowLayer.shadowColor = .black
            shadowLayer.shadowOpacity = 0.28
            shadowLayer.shadowRadius = 13
            shadowLayer.shadowOffset = CGSize(width: 0, height: -7)
            shadowLayer.mask = CAShapeLayer()
            layer?.addSublayer(shadowLayer)
        }

        required init?(coder: NSCoder) { nil }

        override func layout() {
            super.layout()
            let edge = GlassPanelController.margins
            let glass = CGRect(x: edge.left, y: edge.bottom, width: bounds.width - edge.left - edge.right,
                               height: bounds.height - edge.top - edge.bottom)
            guard glass.width > 0, glass.height > 0 else { return }
            let radius = min(GlassPanelController.cornerRadius, glass.height / 2)
            let shape = CGPath(roundedRect: glass, cornerWidth: radius, cornerHeight: radius, transform: nil)
            let outside = CGMutablePath()
            outside.addRect(bounds)
            outside.addPath(shape)
            CATransaction.begin()
            CATransaction.setDisableActions(true)
            shadowLayer.frame = bounds
            shadowLayer.shadowPath = shape
            if let mask = shadowLayer.mask as? CAShapeLayer {
                mask.frame = bounds
                mask.fillRule = .evenOdd
                mask.path = outside
            }
            CATransaction.commit()
        }

        override func mouseDown(with event: NSEvent) { onClick?() }
    }
}
