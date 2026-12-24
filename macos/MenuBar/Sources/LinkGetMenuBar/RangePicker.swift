import LinkGetMenuBarCore
import SwiftUI

/// Chooses images or episodes of the link in the input.
struct RangePicker: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var model: AppModel
    let tab: InboxInspectorTab
    let summary: InspectSummary
    private var hairline: CGFloat { 1 / max(1, displayScale) }

    var body: some View {
        ScrollView {
            if tab == .gallery { gallery(summary.galleryItems) }
            if tab == .collection, let collection = summary.collection { episodes(collection) }
        }.padding(16).frame(width: 600, height: 320)
    }

    private func gallery(_ items: [GalleryMediaItem]) -> some View {
        let countText = model.lang.isChinese
            ? "已选 \(model.selectedGalleryIndices.count) / \(items.count) 张"
            : "\(model.selectedGalleryIndices.count) of \(items.count) selected"

        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                LinearPillBadge(
                    text: countText,
                    tint: palette.accentText,
                    background: palette.accentSoft
                )
                Spacer()
                Button(model.t(.gallerySelectAll)) {
                    model.selectedGalleryIndices = Set(items.map(\.index))
                }
                .buttonStyle(LinearGhostButtonStyle(compact: true))
                Button(model.t(.galleryClearSelection)) {
                    model.selectedGalleryIndices.removeAll()
                }
                .buttonStyle(LinearGhostButtonStyle(compact: true))
            }

            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 6), spacing: 8) {
                ForEach(items) { item in
                    let checked = model.selectedGalleryIndices.contains(item.index)
                    Button {
                        if checked {
                            model.selectedGalleryIndices.remove(item.index)
                        } else {
                            model.selectedGalleryIndices.insert(item.index)
                        }
                    } label: {
                        VStack(alignment: .leading, spacing: 6) {
                            ZStack(alignment: .topTrailing) {
                                RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                                    .fill(palette.elevated)
                                    .frame(height: 50)
                                    .overlay(
                                        Image(systemName: item.mediaType == "gif" ? "play.rectangle" : "photo")
                                            .font(.system(size: 15, weight: .light))
                                            .foregroundStyle(checked ? palette.accentText : palette.textTertiary)
                                    )

                                HStack {
                                    Text("#\(item.index)")
                                        .font(.system(size: 9.5, weight: .semibold))
                                        .monospacedDigit()
                                        .foregroundStyle(palette.textSecondary)
                                        .padding(.horizontal, 5)
                                        .padding(.vertical, 2)
                                        .background(Capsule().fill(palette.surface.opacity(0.9)))
                                        .clipShape(Capsule())
                                    Spacer()
                                    Image(systemName: checked ? "checkmark.circle.fill" : "circle")
                                        .font(.system(size: 12))
                                        .foregroundStyle(checked ? palette.accent : palette.textTertiary)
                                }
                                .padding(5)
                            }

                            Text(item.label)
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(palette.textPrimary)
                                .lineLimit(1)
                            Text(item.dimensions)
                                .font(.system(size: 9.5))
                                .monospacedDigit()
                                .foregroundStyle(palette.textTertiary)
                                .lineLimit(1)
                        }
                        .padding(6)
                        .padding(.bottom, 4)
                        .background(checked ? palette.selectedCardFill : palette.surface)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                .strokeBorder(
                                    checked ? palette.accentRing : palette.border,
                                    lineWidth: checked ? 1.5 : hairline
                                )
                        )
                    }
                    .shapedButton(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                }
            }
        }
    }

    private func episodes(_ collection: CollectionSummary) -> some View {
        let filteredEpisodes = model.filteredCollectionEpisodes
        let selectedCount = model.effectiveSelectedEpisodeIndices.count
        let countText = model.lang.isChinese
            ? "已选 \(selectedCount) / \(filteredEpisodes.count) 集"
            : "\(selectedCount) of \(filteredEpisodes.count) selected"

        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                LinearPillBadge(
                    text: countText,
                    tint: palette.accentText,
                    background: palette.accentSoft
                )

                Spacer()

                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textSecondary)
                    LinearTextField(
                        placeholder: model.t(.collectionFilterPlaceholder),
                        text: $model.collectionFilter,
                        font: .system(size: 11.5)
                    )
                    .frame(minWidth: 196, maxWidth: 230)
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 5)
                .background(palette.elevated)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                        .strokeBorder(palette.border, lineWidth: hairline)
                )

                Toggle(isOn: $model.collectionAfterCurrent) {
                    Text(model.t(.collectionAfterCurrent))
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(palette.textSecondary)
                }
                .toggleStyle(.checkbox)
                .tint(palette.accent)
                .controlSize(.small)
            }

            VStack(spacing: 4) {
                ForEach(filteredEpisodes) { ep in
                    let checked = model.selectedEpisodeIndices.contains(ep.index)
                    Button {
                        if checked {
                            model.selectedEpisodeIndices.remove(ep.index)
                        } else {
                            model.selectedEpisodeIndices.insert(ep.index)
                        }
                    } label: {
                        HStack(spacing: 10) {
                            Image(systemName: checked ? "checkmark.square.fill" : "square")
                                .font(.system(size: 12))
                                .foregroundStyle(checked ? palette.accent : palette.textTertiary)

                            Text(String(format: "P%02d", ep.index))
                                .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                                .monospacedDigit()
                                .foregroundStyle(ep.isCurrent ? palette.accentText : palette.textSecondary)
                                .frame(width: 28, alignment: .leading)

                            Text(ep.title)
                                .font(.system(size: 12))
                                .foregroundStyle(palette.textPrimary)
                                .lineLimit(1)

                            if ep.isCurrent {
                                LinearPillBadge(
                                    text: model.t(.current),
                                    tint: palette.accentText,
                                    background: palette.accentSoft
                                )
                            }

                            Spacer()

                            Text(ep.durationText)
                                .font(.system(size: 11))
                                .monospacedDigit()
                                .foregroundStyle(palette.textTertiary)
                        }
                        .padding(.horizontal, 8)
                        .padding(.vertical, 6)
                        .background(checked ? palette.elevated : Color.clear)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                    }
                    .rowButton(outset: 0, radius: LGRadius.xs)
                }
            }
        }
    }
}
