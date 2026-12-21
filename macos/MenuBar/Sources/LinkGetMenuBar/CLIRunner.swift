import Foundation
import LinkGetMenuBarCore

struct CLIExecutionResult: Sendable {
    let exitCode: Int32
    let stdout: Data
    let stderr: String
}

enum CLIRunnerError: Error, LocalizedError {
    case binaryNotFound
    case failed(exitCode: Int32, message: String)

    var errorDescription: String? {
        switch self {
        case .binaryNotFound:
            return "LinkGet CLI binary not found. Set its path in Settings."
        case .failed(let code, let message):
            let clean = LinkDetector.redactSensitive(message)
            return clean.isEmpty ? "CLI exited with status \(code)." : clean
        }
    }
}

private final class OutputAccumulator: @unchecked Sendable {
    private let lock = NSLock()
    private var stdoutBuffer = Data()
    private var stderrBuffer = Data()
    private var pendingStdoutLine = ""
    private var pendingStderrLine = ""
    private let onLine: (@Sendable (String) -> Void)?
    private let onStdoutLine: (@Sendable (String) -> Void)?

    init(
        onLine: (@Sendable (String) -> Void)? = nil,
        onStdoutLine: (@Sendable (String) -> Void)? = nil
    ) {
        self.onLine = onLine
        self.onStdoutLine = onStdoutLine
    }

    func appendStdout(_ chunk: Data) {
        guard !chunk.isEmpty else { return }
        let lines = consume(chunk, isStdout: true)
        emit(lines, isStdout: true)
    }

    func appendStderr(_ chunk: Data) {
        guard !chunk.isEmpty else { return }
        let lines = consume(chunk, isStdout: false)
        emit(lines, isStdout: false)
    }

    func finish(tailOut: Data, tailErr: Data) -> (Data, String) {
        lock.lock()
        var outLines: [String] = []
        var errLines: [String] = []
        if !tailOut.isEmpty {
            outLines.append(contentsOf: consumeLocked(tailOut, buffer: &stdoutBuffer, pending: &pendingStdoutLine, trackLines: onLine != nil || onStdoutLine != nil))
        }
        if !tailErr.isEmpty {
            errLines.append(contentsOf: consumeLocked(tailErr, buffer: &stderrBuffer, pending: &pendingStderrLine, trackLines: onLine != nil))
        }
        if !pendingStdoutLine.isEmpty {
            outLines.append(pendingStdoutLine)
            pendingStdoutLine = ""
        }
        if !pendingStderrLine.isEmpty {
            errLines.append(pendingStderrLine)
            pendingStderrLine = ""
        }
        let out = stdoutBuffer
        let err = String(data: stderrBuffer, encoding: .utf8) ?? ""
        lock.unlock()
        emit(outLines, isStdout: true)
        emit(errLines, isStdout: false)
        return (out, err)
    }

    private func consume(_ chunk: Data, isStdout: Bool) -> [String] {
        lock.lock()
        defer { lock.unlock() }
        if isStdout {
            return consumeLocked(chunk, buffer: &stdoutBuffer, pending: &pendingStdoutLine, trackLines: onLine != nil || onStdoutLine != nil)
        } else {
            return consumeLocked(chunk, buffer: &stderrBuffer, pending: &pendingStderrLine, trackLines: onLine != nil)
        }
    }

    private func consumeLocked(_ chunk: Data, buffer: inout Data, pending: inout String, trackLines: Bool) -> [String] {
        buffer.append(chunk)
        guard trackLines, let text = String(data: chunk, encoding: .utf8) else {
            return []
        }
        pending.append(text)
        var lines: [String] = []
        while let range = pending.range(of: "\n") {
            lines.append(String(pending[..<range.lowerBound]))
            pending.removeSubrange(pending.startIndex..<range.upperBound)
        }
        return lines
    }

    private func emit(_ lines: [String], isStdout: Bool) {
        for line in lines {
            if isStdout, let onStdoutLine {
                onStdoutLine(line)
            }
            if let onLine {
                onLine(line)
            }
        }
    }
}

private final class CancellableProcessBox: @unchecked Sendable {
    private let lock = NSLock()
    private var process: Process?
    private var cancelled = false

    func attach(_ process: Process) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        if cancelled {
            return false
        }
        self.process = process
        return true
    }

    func cancel() {
        lock.lock()
        cancelled = true
        let active = process
        lock.unlock()
        if let active, active.isRunning {
            active.terminate()
        }
    }

    var isCancelled: Bool {
        lock.lock()
        defer { lock.unlock() }
        return cancelled
    }

    func detach() {
        lock.lock()
        process = nil
        lock.unlock()
    }
}

private final class OnceContinuation: @unchecked Sendable {
    private let lock = NSLock()
    private var continuation: CheckedContinuation<CLIExecutionResult, Error>?

    init(_ continuation: CheckedContinuation<CLIExecutionResult, Error>) {
        self.continuation = continuation
    }

    func resume(_ result: Result<CLIExecutionResult, Error>) {
        lock.lock()
        let active = continuation
        continuation = nil
        lock.unlock()
        guard let active else { return }
        switch result {
        case .success(let value):
            active.resume(returning: value)
        case .failure(let error):
            active.resume(throwing: error)
        }
    }
}

final class CLIRunner: @unchecked Sendable {
    private let lock = NSLock()
    private var runningProcesses: [String: Process] = [:]
    private var cancelledTaskIDs: Set<String> = []

    private static let verificationCacheLock = NSLock()
    private static var verificationCache: [String: (mtime: Date?, valid: Bool)] = [:]

    /// Verifies that `url` is genuinely the `linkget` CLI by running `<path> --version`
    /// and checking exit code 0 + output containing "linkget" (rejects `/usr/bin/true`, etc.).
    static func verifyLinkGetBinary(at url: URL) -> Bool {
        verifyBinary(at: url, requireModernCommands: false)
    }

    private static func verifyBinary(at url: URL, requireModernCommands: Bool) -> Bool {
        let fm = FileManager.default
        let path = url.path
        guard fm.isExecutableFile(atPath: path) else { return false }

        let cacheKey = requireModernCommands ? "\(path)#modern" : path
        let mtime = (try? fm.attributesOfItem(atPath: path)[.modificationDate]) as? Date
        verificationCacheLock.lock()
        if let cached = verificationCache[cacheKey], cached.mtime == mtime {
            verificationCacheLock.unlock()
            return cached.valid
        }
        verificationCacheLock.unlock()

        func runProbe(_ args: [String]) -> (status: Int32, combined: String)? {
            let proc = Process()
            proc.executableURL = url
            proc.arguments = args
            var env = ProcessInfo.processInfo.environment
            let defaultPath = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
            if let existing = env["PATH"], !existing.isEmpty {
                env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:\(existing)"
            } else {
                env["PATH"] = defaultPath
            }
            env["LINKGET_NON_INTERACTIVE"] = "1"
            proc.environment = env

            let outPipe = Pipe()
            let errPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = errPipe

            let done = DispatchSemaphore(value: 0)
            proc.terminationHandler = { _ in done.signal() }

            do {
                try proc.run()
                if done.wait(timeout: .now() + 2.5) == .timedOut {
                    if proc.isRunning { proc.terminate() }
                    return nil
                }
                let outText = String(data: outPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
                let errText = String(data: errPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
                return (proc.terminationStatus, "\(outText)\n\(errText)".lowercased())
            } catch {
                return nil
            }
        }

        var valid = false
        if let ver = runProbe(["--version"]), ver.status == 0, ver.combined.contains("linkget") {
            if requireModernCommands {
                if let help = runProbe(["auth", "status", "--json"]), help.status == 0, help.combined.contains("platforms") {
                    valid = true
                }
            } else {
                valid = true
            }
        }

        verificationCacheLock.lock()
        verificationCache[cacheKey] = (mtime: mtime, valid: valid)
        verificationCacheLock.unlock()
        return valid
    }

    static func clearBinaryVerificationCache() {
        verificationCacheLock.lock()
        verificationCache.removeAll()
        verificationCacheLock.unlock()
    }

    /// Locate a verified `linkget` binary without invoking any shell.
    /// Prefers `~/.local/bin/linkget` and binaries supporting modern `auth status --json` over older Cellar builds.
    static func resolveBinary(overridePath: String = "") -> URL? {
        let trimmed = overridePath.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty {
            let expanded = (trimmed as NSString).expandingTildeInPath
            let url = URL(fileURLWithPath: expanded)
            return verifyLinkGetBinary(at: url) ? url : nil
        }

        var candidates: [String] = [
            (NSHomeDirectory() as NSString).appendingPathComponent(".local/bin/linkget"),
            "/opt/homebrew/bin/linkget",
            "/usr/local/bin/linkget",
        ]
        if let envPath = ProcessInfo.processInfo.environment["PATH"] {
            for dir in envPath.split(separator: ":") {
                let candidate = URL(fileURLWithPath: String(dir)).appendingPathComponent("linkget").path
                if !candidates.contains(candidate) {
                    candidates.append(candidate)
                }
            }
        }

        // Pass 1: prefer a binary that supports modern MenuBar commands (`auth status --json`).
        for path in candidates {
            let url = URL(fileURLWithPath: path)
            if verifyBinary(at: url, requireModernCommands: true) {
                return url
            }
        }
        // Pass 2: fallback to any verified `linkget` binary.
        for path in candidates {
            let url = URL(fileURLWithPath: path)
            if verifyBinary(at: url, requireModernCommands: false) {
                return url
            }
        }
        return nil
    }

    func run(
        executable: URL,
        arguments: [String],
        taskID: String? = nil,
        proxyOverride: String = "",
        onLine: (@Sendable (String) -> Void)? = nil
    ) async throws -> CLIExecutionResult {
        try await execute(
            executable: executable,
            arguments: arguments,
            taskID: taskID,
            proxyOverride: proxyOverride,
            onLine: onLine,
            onStdoutLine: nil
        )
    }

    /// Launches ONE live streaming subprocess (e.g. `--qr-stream --json`) delivering each flushed stdout NDJSON line immediately.
    func runStreaming(
        executable: URL,
        arguments: [String],
        taskID: String? = nil,
        proxyOverride: String = "",
        onStdoutLine: @escaping @Sendable (String) -> Void
    ) async throws -> CLIExecutionResult {
        try await execute(
            executable: executable,
            arguments: arguments,
            taskID: taskID,
            proxyOverride: proxyOverride,
            onLine: nil,
            onStdoutLine: onStdoutLine
        )
    }

    private func execute(
        executable: URL,
        arguments: [String],
        taskID: String?,
        proxyOverride: String,
        onLine: (@Sendable (String) -> Void)?,
        onStdoutLine: (@Sendable (String) -> Void)?
    ) async throws -> CLIExecutionResult {
        try Task.checkCancellation()
        if let taskID, consumePreCancel(taskID: taskID) {
            throw CancellationError()
        }
        let processBox = CancellableProcessBox()

        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                let once = OnceContinuation(continuation)

                if let taskID, self.consumePreCancel(taskID: taskID) {
                    once.resume(.failure(CancellationError()))
                    return
                }

                let process = Process()
                process.executableURL = executable
                process.arguments = arguments

                // Inherit a clean PATH including Homebrew so ffmpeg/yt-dlp are discoverable from Finder-launched .app bundles.
                var env = ProcessInfo.processInfo.environment
                let defaultPath = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
                if let existing = env["PATH"], !existing.isEmpty {
                    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:\(existing)"
                } else {
                    env["PATH"] = defaultPath
                }
                env["LINKGET_NON_INTERACTIVE"] = "1"
                env["PYTHONUNBUFFERED"] = "1"
                // Never let an inherited IDE/agent BROWSER hook hijack macOS OAuth browser launches from the GUI app.
                env.removeValue(forKey: "BROWSER")
                let cleanProxy = proxyOverride.trimmingCharacters(in: .whitespacesAndNewlines)
                if !cleanProxy.isEmpty {
                    env["HTTP_PROXY"] = cleanProxy
                    env["HTTPS_PROXY"] = cleanProxy
                    env["ALL_PROXY"] = cleanProxy
                }
                process.environment = env

                let stdoutPipe = Pipe()
                let stderrPipe = Pipe()
                process.standardOutput = stdoutPipe
                process.standardError = stderrPipe

                let accumulator = OutputAccumulator(onLine: onLine, onStdoutLine: onStdoutLine)

                stdoutPipe.fileHandleForReading.readabilityHandler = { handle in
                    accumulator.appendStdout(handle.availableData)
                }

                stderrPipe.fileHandleForReading.readabilityHandler = { handle in
                    accumulator.appendStderr(handle.availableData)
                }

                process.terminationHandler = { [weak self] finished in
                    stdoutPipe.fileHandleForReading.readabilityHandler = nil
                    stderrPipe.fileHandleForReading.readabilityHandler = nil

                    let tailOut = stdoutPipe.fileHandleForReading.readDataToEndOfFile()
                    let tailErr = stderrPipe.fileHandleForReading.readDataToEndOfFile()
                    let (finalOut, finalErr) = accumulator.finish(tailOut: tailOut, tailErr: tailErr)

                    processBox.detach()
                    let wasTaskCancelled = taskID.map { self?.unregister(taskID: $0) ?? false } ?? false

                    if processBox.isCancelled || wasTaskCancelled {
                        once.resume(.failure(CancellationError()))
                    } else {
                        once.resume(.success(CLIExecutionResult(
                            exitCode: finished.terminationStatus,
                            stdout: finalOut,
                            stderr: LinkDetector.redactSensitive(finalErr)
                        )))
                    }
                }

                guard processBox.attach(process) else {
                    stdoutPipe.fileHandleForReading.readabilityHandler = nil
                    stderrPipe.fileHandleForReading.readabilityHandler = nil
                    once.resume(.failure(CancellationError()))
                    return
                }

                do {
                    try process.run()
                    if let taskID {
                        let cancelledDuringLaunch = self.registerOrDetectCancel(process, for: taskID)
                        if cancelledDuringLaunch {
                            processBox.cancel()
                            if process.isRunning {
                                process.terminate()
                            }
                            return
                        }
                    }
                    if processBox.isCancelled, process.isRunning {
                        process.terminate()
                    }
                } catch {
                    processBox.detach()
                    if let taskID {
                        _ = self.unregister(taskID: taskID)
                    }
                    stdoutPipe.fileHandleForReading.readabilityHandler = nil
                    stderrPipe.fileHandleForReading.readabilityHandler = nil
                    once.resume(.failure(error))
                }
            }
        } onCancel: {
            processBox.cancel()
            if let taskID {
                self.cancel(taskID: taskID)
            }
        }
    }

    func cancel(taskID: String) {
        lock.lock()
        cancelledTaskIDs.insert(taskID)
        let process = runningProcesses[taskID]
        lock.unlock()
        if let process, process.isRunning {
            process.terminate()
        }
    }

    func cancelAll() {
        lock.lock()
        for key in runningProcesses.keys {
            cancelledTaskIDs.insert(key)
        }
        let active = Array(runningProcesses.values)
        runningProcesses.removeAll()
        lock.unlock()
        for proc in active where proc.isRunning {
            proc.terminate()
        }
    }

    private func consumePreCancel(taskID: String) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return cancelledTaskIDs.remove(taskID) != nil
    }

    private func registerOrDetectCancel(_ process: Process, for taskID: String) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        if cancelledTaskIDs.contains(taskID) {
            return true
        }
        runningProcesses[taskID] = process
        return false
    }

    private func unregister(taskID: String) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        runningProcesses.removeValue(forKey: taskID)
        return cancelledTaskIDs.remove(taskID) != nil
    }
}
