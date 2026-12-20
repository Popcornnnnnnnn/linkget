import LinkGetMenuBarCore
import SwiftUI

struct MCPHubView: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var model: AppModel
    @State private var pathCopiedFlash: Bool = false

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    private var effectiveBinaryForSnippet: String {
        if let path = model.resolvedCLIPath, !path.isEmpty {
            return path
        }
        return "linkget"
    }

    private var configSnippet: String {
        MCPToolCatalog.generateConfig(
            for: model.selectedMCPClient,
            binaryPath: effectiveBinaryForSnippet
        )
    }

    private var configPathHint: String {
        MCPToolCatalog.configPathHint(for: model.selectedMCPClient)
    }

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 18) {
                WorkspacePageHeader(
                    title: model.t(.navMCP),
                    subtitle: model.t(.mcpSubtitle)
                ) {
                    engineStatusBadge
                }

                // 1-Click Client Config Copy Card
                LinearSurfaceCard(elevated: false, padding: 14) {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack(spacing: 8) {
                            LinearSegmentedControl(
                                options: MCPClientTarget.allCases.map {
                                    LinearSegmentedOption(value: $0, title: $0.rawValue)
                                },
                                selection: $model.selectedMCPClient,
                                compact: true
                            )

                            Spacer(minLength: 8)

                            Button {
                                model.copyMCPConfig()
                            } label: {
                                HStack(spacing: 5) {
                                    Image(systemName: model.mcpCopiedFlash ? "checkmark" : "doc.on.doc")
                                    Text(model.mcpCopiedFlash ? model.t(.mcpConfigCopied) : model.t(.mcpCopyConfig))
                                }
                            }
                            .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                        }

                        // Single-line middle-truncated config path + inline copy icon
                        HStack(spacing: 6) {
                            Image(systemName: "doc.plaintext")
                                .font(.system(size: 10.5))
                                .foregroundStyle(palette.textTertiary)
                            Text(configPathHint)
                                .font(.system(size: 11, design: .monospaced))
                                .foregroundStyle(palette.textSecondary)
                                .lineLimit(1)
                                .truncationMode(.middle)
                            Button {
                                model.copyToClipboard(configPathHint)
                                pathCopiedFlash = true
                                Task {
                                    try? await Task.sleep(nanoseconds: 1_200_000_000)
                                    pathCopiedFlash = false
                                }
                            } label: {
                                Image(systemName: pathCopiedFlash ? "checkmark" : "doc.on.doc")
                                    .font(.system(size: 10.5))
                                    .foregroundStyle(pathCopiedFlash ? palette.greenText : palette.textTertiary)
                            }
                            .buttonStyle(.plain)
                            .help(model.t(.copyAction))

                            Spacer(minLength: 8)

                            if model.resolvedCLIPath == nil {
                                Button(model.lang.isChinese ? "前往设置定位引擎" : "Locate in Settings") {
                                    model.workspaceSection = .settings
                                }
                                .buttonStyle(LinearGhostButtonStyle(compact: true))
                            }
                        }

                        highlightedConfigCodeBlock(configSnippet)
                            .padding(12)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(palette.isDark ? palette.canvas : palette.elevated)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                    .strokeBorder(palette.border, lineWidth: hairline)
                            )
                    }
                }

                // Grouped 20 MCP Tools Showcase
                VStack(alignment: .leading, spacing: 12) {
                    ForEach(MCPToolGroup.allCases) { group in
                        let tools = MCPToolCatalog.tools(in: group)
                        LinearSurfaceCard(elevated: false, padding: 12) {
                            VStack(alignment: .leading, spacing: 10) {
                                HStack(spacing: 7) {
                                    Image(systemName: group.symbolName)
                                        .font(.system(size: 12, weight: .medium))
                                        .foregroundStyle(palette.accentText)
                                    Text(group.title(lang: model.lang))
                                        .font(.system(size: 12.5, weight: .semibold))
                                        .foregroundStyle(palette.textPrimary)
                                    LinearPillBadge(
                                        text: "\(tools.count)",
                                        tint: palette.textSecondary,
                                        background: palette.elevated
                                    )
                                    Spacer()
                                }

                                LazyVGrid(columns: [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)], spacing: 8) {
                                    ForEach(tools) { tool in
                                        VStack(alignment: .leading, spacing: 4) {
                                            HStack(spacing: 6) {
                                                Text(tool.name)
                                                    .font(.system(size: 11.5, weight: .semibold, design: .monospaced))
                                                    .foregroundStyle(palette.textPrimary)
                                                    .lineLimit(1)
                                                Spacer(minLength: 4)
                                                if tool.readOnly {
                                                    LinearPillBadge(
                                                        text: model.t(.readOnlyBadge),
                                                        tint: palette.greenText,
                                                        background: palette.greenSoft
                                                    )
                                                }
                                            }
                                            Text(tool.summary(lang: model.lang))
                                                .font(.system(size: 11))
                                                .foregroundStyle(palette.textSecondary)
                                                .lineLimit(2)
                                        }
                                        .padding(10)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .background(palette.elevated)
                                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                                        .overlay(
                                            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                                .strokeBorder(palette.border, lineWidth: hairline)
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            }
            .padding(22)
        }
        .background(palette.canvas)
    }

    @ViewBuilder
    private var engineStatusBadge: some View {
        if model.cliLoadState == .ready, model.resolvedCLIPath != nil {
            LinearPillBadge(
                text: model.t(.engineReady),
                symbol: "circle.fill",
                tint: palette.greenText,
                background: palette.greenSoft
            )
        } else if model.cliLoadState == .checking {
            LinearPillBadge(
                text: model.t(.engineChecking),
                symbol: "clock",
                tint: palette.accentText,
                background: palette.accentSoft
            )
        } else {
            LinearPillBadge(
                text: model.t(.engineMissing),
                symbol: "exclamationmark.triangle.fill",
                tint: palette.amberText,
                background: palette.amberSoft
            )
        }
    }

    /// Subtle 2-tone JSON / TOML syntax highlighting (keys in accentText, values in textPrimary, punctuation muted)
    private func highlightedConfigCodeBlock(_ source: String) -> some View {
        let lines = source.components(separatedBy: .newlines)
        return VStack(alignment: .leading, spacing: 2) {
            ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                highlightedLine(line)
                    .font(.system(size: 11.5, design: .monospaced))
            }
        }
        .textSelection(.enabled)
    }

    private func highlightedLine(_ line: String) -> Text {
        // JSON key: value line
        if let colonIdx = line.firstIndex(of: ":"), line.contains("\"") {
            let keyPart = String(line[..<colonIdx])
            let restPart = String(line[colonIdx...])
            return Text(keyPart).foregroundColor(palette.accentText)
                + Text(restPart).foregroundColor(palette.textPrimary)
        }
        // TOML key = value line
        if let eqIdx = line.firstIndex(of: "=") {
            let keyPart = String(line[..<eqIdx])
            let restPart = String(line[eqIdx...])
            return Text(keyPart).foregroundColor(palette.accentText)
                + Text(restPart).foregroundColor(palette.textPrimary)
        }
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        if trimmed.hasPrefix("[") && trimmed.hasSuffix("]") {
            return Text(line).foregroundColor(palette.accentText)
        }
        if trimmed == "{" || trimmed == "}" || trimmed == "}," {
            return Text(line).foregroundColor(palette.textTertiary)
        }
        return Text(line).foregroundColor(palette.textPrimary)
    }
}
