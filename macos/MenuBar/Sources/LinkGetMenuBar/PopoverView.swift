import AppKit
import LinkGetMenuBarCore
import SwiftUI

struct PopoverView: View {
    @ObservedObject var model: AppModel

    var body: some View {
        VStack(spacing: 0) {
            headerBar
            Divider()
            Group {
                switch model.selectedTab {
                case .quickSave:
                    quickSaveTab
                case .queue:
                    queueTab
                case .history:
                    historyTab
                case .settings:
                    settingsTab
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            if let banner = model.statusBanner, !banner.isEmpty {
                Divider()
                HStack(spacing: 6) {
                    Text(banner)
                        .font(.caption)
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                    Spacer()
                    Button("Dismiss") {
                        model.statusBanner = nil
                    }
                    .buttonStyle(.borderless)
                    .font(.caption2)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
            }
        }
        .frame(width: 380, height: 520)
        .onAppear {
            model.onPopoverAppear()
        }
    }

    private var headerBar: some View {
        VStack(spacing: 8) {
            HStack {
                Label("LinkGet", systemImage: "arrow.down.circle.fill")
                    .font(.headline)
                Spacer()
                if model.isBusy {
                    ProgressView()
                        .controlSize(.small)
                }
                if model.state.activeTaskCount > 0 {
                    Text("\(model.state.activeTaskCount) active")
                        .font(.caption2)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Color.accentColor.opacity(0.15))
                        .cornerRadius(6)
                }
            }
            Picker("Tab", selection: $model.selectedTab) {
                ForEach(PopoverTab.allCases) { tab in
                    Text(tab.rawValue).tag(tab)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
        }
        .padding(12)
    }

    // MARK: - Tab 1: Quick Save

    private var quickSaveTab: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 6) {
                    TextField("Paste URL, share text, magnet, or pan link...", text: $model.urlInput)
                        .textFieldStyle(.roundedBorder)
                    Button {
                        model.pasteFromClipboard()
                    } label: {
                        Image(systemName: "doc.on.clipboard")
                    }
                    .help("Paste from clipboard")
                    Button {
                        Task { await model.scanClipboardQR() }
                    } label: {
                        Image(systemName: "qrcode.viewfinder")
                    }
                    .help("Scan Clipboard QR")
                }

                if let detected = model.detectedInputLink {
                    HStack(spacing: 6) {
                        Image(systemName: "checkmark.seal.fill")
                            .foregroundColor(.green)
                        Text(detected.site)
                            .font(.caption.bold())
                        if let code = detected.passcode {
                            Text("Code: \(code)")
                                .font(.caption2)
                                .padding(.horizontal, 5)
                                .padding(.vertical, 1)
                                .background(Color.secondary.opacity(0.15))
                                .cornerRadius(4)
                        }
                        Spacer()
                    }
                }

                HStack {
                    Picker("Mode", selection: $model.options.mode) {
                        ForEach(QuickSaveMode.allCases) { mode in
                            Text(mode.label).tag(mode)
                        }
                    }
                    Picker("Save to", selection: $model.options.destination) {
                        ForEach(SaveDestination.allCases) { dest in
                            Text(dest.label).tag(dest)
                        }
                    }
                }
                .controlSize(.small)

                if model.options.destination == .folder {
                    TextField("Folder path (e.g. ~/Downloads)", text: $model.options.folderPath)
                        .textFieldStyle(.roundedBorder)
                        .controlSize(.small)
                }

                HStack {
                    Picker("Quality", selection: $model.options.quality) {
                        ForEach(VideoQuality.allCases) { q in
                            Text(q.label).tag(q)
                        }
                    }
                    Picker("Codec", selection: $model.options.codec) {
                        ForEach(VideoCodec.allCases) { c in
                            Text(c.label).tag(c)
                        }
                    }
                }
                .controlSize(.small)

                LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], alignment: .leading, spacing: 6) {
                    Toggle("Allow HDR", isOn: $model.options.allowHDR)
                    Toggle("Save Cover", isOn: $model.options.saveCover)
                    Toggle("Embed Cover", isOn: $model.options.embedCover)
                    Toggle("Subtitles", isOn: $model.options.saveSubs)
                    Toggle("Embed Subs", isOn: $model.options.embedSubs)
                    Toggle("X GIF", isOn: $model.options.gif)
                    Toggle("Danmaku", isOn: $model.options.danmaku)
                    Toggle("Google Drive", isOn: $model.options.gdriveBackup)
                }
                .toggleStyle(.checkbox)
                .controlSize(.small)

                if let summary = model.inspectSummary {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(summary.title)
                            .font(.caption.bold())
                            .lineLimit(2)
                        Text("\(summary.site)\(summary.author.isEmpty ? "" : " · \(summary.author)") · \(summary.formats.count) formats")
                            .font(.caption2)
                            .foregroundColor(.secondary)
                    }
                    .padding(8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.secondary.opacity(0.08))
                    .cornerRadius(6)
                }

                HStack(spacing: 8) {
                    Button {
                        model.startQuickSave()
                    } label: {
                        Label(model.options.mode.label == "Auto" ? "Download" : model.options.mode.label, systemImage: "arrow.down.circle.fill")
                            .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(model.urlInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

                    Button("Inspect") {
                        Task { await model.runInspect() }
                    }
                    .disabled(model.urlInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

                    Button("Sniff") {
                        model.startQuickSave(overrideMode: .sniff)
                    }
                    .disabled(model.urlInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            .padding(12)
        }
    }

    // MARK: - Tab 2: Queue

    private var queueTab: some View {
        Group {
            if model.state.tasks.isEmpty {
                VStack(spacing: 8) {
                    Image(systemName: "tray")
                        .font(.largeTitle)
                        .foregroundColor(.secondary)
                    Text("No active or recent tasks")
                        .font(.subheadline)
                        .foregroundColor(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVStack(spacing: 8) {
                        ForEach(model.state.tasks) { task in
                            taskRow(task)
                        }
                    }
                    .padding(12)
                }
            }
        }
    }

    private func taskRow(_ task: DownloadTaskItem) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(task.title)
                    .font(.caption.bold())
                    .lineLimit(1)
                Spacer()
                Text(task.status.rawValue.capitalized)
                    .font(.caption2)
                    .foregroundColor(colorForStatus(task.status))
            }

            if !task.status.isTerminal {
                ProgressView(value: task.progress)
                    .progressViewStyle(.linear)
            }

            HStack(spacing: 8) {
                Text(task.site)
                    .font(.caption2)
                    .foregroundColor(.secondary)
                if !task.speedText.isEmpty {
                    Text(task.speedText)
                        .font(.caption2)
                        .foregroundColor(.secondary)
                }
                if !task.etaText.isEmpty {
                    Text("ETA \(task.etaText)")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                }
                Spacer()
                if !task.status.isTerminal {
                    Button("Cancel") {
                        model.cancelTask(task)
                    }
                    .controlSize(.mini)
                } else {
                    if let path = task.outputPath, !path.isEmpty {
                        Button("Finder") {
                            model.revealInFinder(path: path)
                        }
                        .controlSize(.mini)
                    }
                    if task.status == .failed || task.status == .cancelled {
                        Button("Retry") {
                            model.retryTask(task)
                        }
                        .controlSize(.mini)
                    }
                }
            }

            if let err = task.errorMessage, !err.isEmpty {
                Text(err)
                    .font(.caption2)
                    .foregroundColor(.red)
                    .lineLimit(2)
            }
        }
        .padding(8)
        .background(Color.secondary.opacity(0.08))
        .cornerRadius(8)
    }

    private func colorForStatus(_ status: TaskStatus) -> Color {
        switch status {
        case .completed: return .green
        case .failed: return .red
        case .cancelled: return .orange
        case .running, .queued: return .accentColor
        }
    }

    // MARK: - Tab 3: History

    private var historyTab: some View {
        VStack(spacing: 8) {
            HStack(spacing: 6) {
                TextField("Search history...", text: $model.historyQuery)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit {
                        Task { await model.refreshHistory() }
                    }
                Button {
                    Task { await model.refreshHistory() }
                } label: {
                    Image(systemName: "magnifyingglass")
                }
            }
            .padding([.horizontal, .top], 12)

            HStack(spacing: 6) {
                TextField("Site filter", text: $model.historySiteFilter)
                    .textFieldStyle(.roundedBorder)
                TextField("Folder filter", text: $model.historyFolderFilter)
                    .textFieldStyle(.roundedBorder)
            }
            .controlSize(.small)
            .padding(.horizontal, 12)

            let items = model.state.filteredHistory(
                query: model.historyQuery,
                site: model.historySiteFilter,
                folder: model.historyFolderFilter
            )
            if items.isEmpty {
                VStack(spacing: 6) {
                    Text("No matching history entries")
                        .font(.subheadline)
                        .foregroundColor(.secondary)
                    Button("Load History") {
                        Task { await model.refreshHistory() }
                    }
                    .controlSize(.small)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVStack(spacing: 6) {
                        ForEach(items) { item in
                            HStack(spacing: 8) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(item.title)
                                        .font(.caption.bold())
                                        .lineLimit(1)
                                    Text("\(item.site)\(item.folder.isEmpty ? "" : " · \(item.folder)")")
                                        .font(.caption2)
                                        .foregroundColor(.secondary)
                                }
                                Spacer()
                                Button {
                                    model.copyToClipboard(item.url)
                                } label: {
                                    Image(systemName: "doc.on.doc")
                                }
                                .buttonStyle(.borderless)
                                .help("Copy URL")
                                if let path = item.outputPath, !path.isEmpty {
                                    Button {
                                        model.revealInFinder(path: path)
                                    } label: {
                                        Image(systemName: "folder")
                                    }
                                    .buttonStyle(.borderless)
                                    .help("Reveal in Finder")
                                }
                            }
                            .padding(8)
                            .background(Color.secondary.opacity(0.08))
                            .cornerRadius(6)
                        }
                    }
                    .padding(.horizontal, 12)
                    .padding(.bottom, 12)
                }
            }
        }
        .onAppear {
            Task { await model.refreshHistory() }
        }
    }

    // MARK: - Tab 4: Settings

    private var settingsTab: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                GroupBox("CLI Binary") {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Circle()
                                .fill(model.resolvedCLIPath != nil ? Color.green : Color.red)
                                .frame(width: 8, height: 8)
                            Text(model.resolvedCLIPath ?? "linkget not found on PATH")
                                .font(.caption2)
                                .lineLimit(1)
                                .truncationMode(.middle)
                        }
                        TextField("Custom CLI override path (optional)", text: $model.state.settings.cliPathOverride)
                            .textFieldStyle(.roundedBorder)
                            .controlSize(.small)
                            .onSubmit { model.saveSettings() }
                    }
                    .padding(4)
                }

                GroupBox("Automation & Hotkey") {
                    VStack(alignment: .leading, spacing: 6) {
                        Toggle("Auto-watch clipboard for supported links", isOn: $model.state.settings.clipboardWatchEnabled)
                            .onChange(of: model.state.settings.clipboardWatchEnabled) { _ in model.saveSettings() }
                        Toggle("Global hotkey", isOn: $model.state.settings.hotkeyEnabled)
                            .onChange(of: model.state.settings.hotkeyEnabled) { _ in model.saveSettings() }
                        Picker("Shortcut", selection: $model.state.settings.hotkey) {
                            ForEach(HotkeyConfig.presets) { preset in
                                Text(preset.displayLabel).tag(preset)
                            }
                        }
                        .onChange(of: model.state.settings.hotkey) { _ in model.saveSettings() }
                        .disabled(!model.state.settings.hotkeyEnabled)
                    }
                    .controlSize(.small)
                    .padding(4)
                }

                GroupBox("Network & Alerts") {
                    VStack(alignment: .leading, spacing: 6) {
                        TextField("Proxy override (e.g. http://127.0.0.1:7890)", text: $model.state.settings.proxyOverride)
                            .textFieldStyle(.roundedBorder)
                            .onSubmit { model.saveSettings() }
                        Toggle("Completion notifications", isOn: $model.state.settings.notificationsEnabled)
                            .onChange(of: model.state.settings.notificationsEnabled) { _ in model.saveSettings() }
                        Toggle("Completion sound", isOn: $model.state.settings.completionSoundEnabled)
                            .onChange(of: model.state.settings.completionSoundEnabled) { _ in model.saveSettings() }
                    }
                    .controlSize(.small)
                    .padding(4)
                }

                GroupBox("Health (linkget doctor)") {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            if let doc = model.doctorStatus {
                                Image(systemName: doc.healthy ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                                    .foregroundColor(doc.healthy ? .green : .orange)
                                Text(doc.healthy ? "Healthy \(doc.version)" : "Issues detected")
                                    .font(.caption.bold())
                            } else {
                                Text("Not checked yet")
                                    .font(.caption)
                                    .foregroundColor(.secondary)
                            }
                            Spacer()
                            Button("Run Doctor") {
                                Task { await model.runDoctor() }
                            }
                            .controlSize(.small)
                        }
                        if let doc = model.doctorStatus {
                            ForEach(doc.checks) { check in
                                HStack(spacing: 6) {
                                    Image(systemName: check.ok ? "checkmark" : "xmark")
                                        .foregroundColor(check.ok ? .green : .red)
                                        .font(.caption2)
                                    Text(check.name)
                                        .font(.caption2.bold())
                                    Spacer()
                                    Text(check.detail)
                                        .font(.caption2)
                                        .foregroundColor(.secondary)
                                        .lineLimit(1)
                                }
                            }
                        }
                    }
                    .padding(4)
                }

                HStack {
                    Button("Save Settings") {
                        model.saveSettings()
                        model.statusBanner = "Settings saved"
                    }
                    .controlSize(.small)
                    Spacer()
                    Button("Quit LinkGet") {
                        model.shutdownAndQuit()
                    }
                    .controlSize(.small)
                }
            }
            .padding(12)
        }
    }
}
