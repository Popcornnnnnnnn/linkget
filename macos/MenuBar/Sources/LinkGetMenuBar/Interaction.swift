import SwiftUI

// Hover, press and click areas, the same for every control.

/// Tints a control under the pointer, and a little more while it is pressed.
private struct Feedback<S: Shape>: ViewModifier {
    @Environment(\.lgPalette) private var palette
    @Environment(\.isEnabled) private var isEnabled
    @State private var hovered = false
    let shape: S
    let pressed: Bool
    let onColor: Bool

    func body(content: Content) -> some View {
        let ink = palette.isDark || onColor ? Color.white : .black
        let level = !isEnabled ? 0 : pressed ? 0.1 : hovered ? 0.045 : 0
        content
            .overlay { shape.fill(ink.opacity(onColor ? level * 2 : level)).allowsHitTesting(false).accessibilityHidden(true) }
            // Appears at once and fades out, so the highlight never trails the pointer.
            .animation(hovered || pressed ? nil : .easeOut(duration: 0.15), value: level)
            .onHover { hovered = $0 }
    }
}

extension View {
    func feedback(_ shape: some Shape, pressed: Bool = false, onColor: Bool = false) -> some View {
        modifier(Feedback(shape: shape, pressed: pressed, onColor: onColor))
    }

    func pressScale(_ pressed: Bool) -> some View { modifier(PressScale(pressed: pressed)) }

    /// Whole row as one button. The highlight reaches `outset` past the text on both sides.
    func rowButton(outset: CGFloat = 8, radius: CGFloat = 10, inset: CGFloat = 0) -> some View {
        buttonStyle(RowStyle(outset: outset, radius: radius, inset: inset)).padding(.horizontal, -outset)
    }

    /// Like `rowButton`, for rows that can also be dragged or contain their own buttons.
    func rowTap(perform action: @escaping () -> Void) -> some View {
        modifier(RowHighlight(outset: 8, radius: 10, inset: 0, pressed: false)).onTapGesture(perform: action).padding(.horizontal, -8)
    }

    /// Small icon with a comfortable click area. It takes only `layout` points of width, so rows keep their alignment.
    func iconButton(layout: CGFloat = 20, size: CGFloat = 28) -> some View {
        buttonStyle(IconStyle(size: size)).padding(.horizontal, (layout - size) / 2)
    }

    /// Text without a background until the pointer is over it.
    func quietButton() -> some View { buttonStyle(QuietStyle()).padding(.horizontal, -9) }

    /// For a label that draws its own background. Near misses count too.
    func shapedButton(_ shape: some Shape, onColor: Bool = false) -> some View {
        buttonStyle(ShapedStyle(shape: shape, onColor: onColor)).padding(-4)
    }
}

private struct PressScale: ViewModifier {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    let pressed: Bool

    func body(content: Content) -> some View {
        content.scaleEffect(pressed && !reduceMotion ? 0.97 : 1).animation(.easeOut(duration: 0.1), value: pressed)
    }
}

extension View {
    /// Menus draw custom button styles wrongly, so they keep the plain one and get their feedback from outside.
    func menuButton(_ label: String, value: String = "", shape: some Shape = Circle(), outset: CGFloat = 0) -> some View {
        menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden)
            .accessibilityLabel(label).accessibilityValue(value).feedback(shape).padding(.horizontal, -outset)
    }

    /// Lets the empty parts of a menu's label open it, and keeps it one element for VoiceOver.
    func menuArea(outset: CGFloat = 0) -> some View {
        padding(.horizontal, outset).background(.white.opacity(0.001))
            .accessibilityElement(children: .ignore)
    }
}

// A button gets no clicks in negative padding inside its own style. The modifiers above add it outside.

private struct RowHighlight: ViewModifier {
    let outset: CGFloat
    let radius: CGFloat
    let inset: CGFloat
    let pressed: Bool

    func body(content: Content) -> some View {
        content.padding(.horizontal, outset).contentShape(Rectangle())
            .feedback(RoundedRectangle(cornerRadius: radius, style: .continuous).inset(by: inset), pressed: pressed)
    }
}

private struct RowStyle: ButtonStyle {
    let outset: CGFloat
    let radius: CGFloat
    let inset: CGFloat

    func makeBody(configuration: Configuration) -> some View {
        configuration.label.modifier(RowHighlight(outset: outset, radius: radius, inset: inset, pressed: configuration.isPressed))
    }
}

private struct IconStyle: ButtonStyle {
    let size: CGFloat

    func makeBody(configuration: Configuration) -> some View {
        configuration.label.frame(width: size, height: size).contentShape(Rectangle())
            .feedback(Circle(), pressed: configuration.isPressed)
    }
}

private struct QuietStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.lineLimit(1).padding(.horizontal, 9).frame(height: 26).contentShape(Rectangle())
            .feedback(Capsule(), pressed: configuration.isPressed)
    }
}

private struct ShapedStyle<S: Shape>: ButtonStyle {
    let shape: S
    let onColor: Bool

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .feedback(shape, pressed: configuration.isPressed, onColor: onColor)
            .pressScale(configuration.isPressed)
            .padding(4).contentShape(Rectangle())
    }
}

/// Switch that toggles from anywhere in its row.
struct RowSwitchStyle: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button { configuration.isOn.toggle() } label: {
            HStack(spacing: 12) {
                configuration.label.frame(maxWidth: .infinity, alignment: .leading)
                Toggle("", isOn: configuration.$isOn).labelsHidden().toggleStyle(.switch).allowsHitTesting(false)
            }
        }
        .rowButton()
        .accessibilityRepresentation { Toggle(isOn: configuration.$isOn) { configuration.label } }
    }
}
