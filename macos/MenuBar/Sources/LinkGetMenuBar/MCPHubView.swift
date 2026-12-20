import LinkGetMenuBarCore
import SwiftUI

struct MCPHubView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel

    private var configSnippet: String {
        MCPToolCatalog.generateConfig(
            for: model.selectedMCPClient,
            binaryPath: model.resolvedCLIPath ?? "/opt/homebrew/bin/linkget"
        )
    }

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 18) {
                // Header
                HStack(alignment: .firstTextBaseline) {
                    VStack(alignment: .leading, spacing: 3) {
                        HStack(spacing: 8) {
                            Text(model.t(.navMCP))
                                .font(.system(size: 18, weight: .semibold))
                                .foregroundStyle(palette.textPrimary)
                            LinearPillBadge(
                                text: model.t(.mcpToolsCountBadge),
                                symbol: "cpu",
                                tint: palette.accent,
                                background: palette.accentSoft
                            )
                        }
                        Text(model.t(.mcpSubtitle))
                            .font(.system(size: 12))
                            .foregroundStyle(palette.textMuted)
                    }
                    Spacer()
                }

                // 1-Click Client Config Copy Card
                LinearSurfaceCard(elevated: false, padding: 14) {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack(spacing: 8) {
                            HStack(spacing: 3) {
                                ForEach(MCPClientTarget.allCases) { client in
                                    let active = model.selectedMCPClient == client
                                    Button {
                                        withAnimation(.easeOut(duration: 0.14)) {
                                            model.selectedMCPClient = client
                                        }
                                    } label: {
                                        Text(client.rawValue)
                                            .font(.system(size: 11.5, weight: active ? .semibold : .medium))
                                            .foregroundStyle(active ? palette.textPrimary : palette.textMuted)
                                            .padding(.horizontal, 10)
                                            .padding(.vertical, 5)
                                            .background(active ? palette.hover : Color.clear)
                                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                                            .overlay(
                                                RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                                                    .stroke(active ? palette.borderHover : Color.clear, lineWidth: 1)
                                            )
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                            .padding(2)
                            .background(palette.elevated)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                            .overlay(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous).stroke(palette.border, lineWidth: 1))

                            Spacer()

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

                        HStack(spacing: 8) {
                            Text(MCPToolCatalog.configPathHint(for: model.selectedMCPClient))
                                .font(.system(size: 10.5, design: .monospaced))
                                .foregroundStyle(palette.textSubtle)
                            Spacer()
                            LinearPillBadge(
                                text: "\(model.t(.mcpDetectedBinary)): \(model.resolvedCLIPath ?? "/opt/homebrew/bin/linkget")",
                                symbol: "terminal",
                                tint: palette.green,
                                background: palette.greenSoft
                            )
                        }

                        Text(configSnippet)
                            .font(.system(size: 11.5, design: .monospaced))
                            .foregroundStyle(palette.textSecondary)
                            .textSelection(.enabled)
                            .padding(12)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(palette.canvas)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                    .stroke(palette.border, lineWidth: 1)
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
                                        .foregroundStyle(palette.accent)
                                    Text(group.title(lang: model.lang))
                                        .font(.system(size: 12.5, weight: .semibold))
                                        .foregroundStyle(palette.textPrimary)
                                    LinearPillBadge(
                                        text: "\(tools.count)",
                                        tint: palette.textMuted,
                                        background: palette.elevated
                                    )
                                    Spacer()
                                }

                                LazyVGrid(columns: [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)], spacing: 8) {
                                    ForEach(tools) { tool in
                                        VStack(alignment: .leading, spacing: 3) {
                                            HStack(spacing: 6) {
                                                Text(tool.name)
                                                    .font(.system(size: 11.5, weight: .semibold, design: .monospaced))
                                                    .foregroundStyle(palette.textPrimary)
                                                Spacer()
                                                if tool.readOnly {
                                                    Text("RO")
                                                        .font(.system(size: 9, weight: .semibold, design: .monospaced))
                                                        .foregroundStyle(palette.green)
                                                        .padding(.horizontal, 5)
                                                        .padding(.vertical, 1)
                                                        .background(palette.greenSoft)
                                                        .clipShape(Capsule())
                                                }
                                            }
                                            Text(tool.summary(lang: model.lang))
                                                .font(.system(size: 11))
                                                .foregroundStyle(palette.textMuted)
                                                .lineLimit(2)
                                        }
                                        .padding(9)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .background(palette.elevated)
                                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                                        .overlay(
                                            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                                .stroke(palette.border, lineWidth: 1)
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
}
