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

    init(onLine: (@Sendable (String) -> Void)?) {
        self.onLine = onLine
    }

    func appendStdout(_ chunk: Data) {
        guard !chunk.isEmpty else { return }
        let lines = consume(chunk, isStdout: true)
        emit(lines)
    }

    func appendStderr(_ chunk: Data) {
        guard !chunk.isEmpty else { return }
        let lines = consume(chunk, isStdout: false)
        emit(lines)
    }

    func finish(tailOut: Data, tailErr: Data) -> (Data, String) {
        lock.lock()
        var lines: [String] = []
        if !tailOut.isEmpty {
            lines.append(contentsOf: consumeLocked(tailOut, buffer: &stdoutBuffer, pending: &pendingStdoutLine))
        }
        if !tailErr.isEmpty {
            lines.append(contentsOf: consumeLocked(tailErr, buffer: &stderrBuffer, pending: &pendingStderrLine))
        }
        if !pendingStdoutLine.isEmpty {
            lines.append(pendingStdoutLine)
            pendingStdoutLine = ""
        }
        if !pendingStderrLine.isEmpty {
            lines.append(pendingStderrLine)
            pendingStderrLine = ""
        }
        let out = stdoutBuffer
        let err = String(data: stderrBuffer, encoding: .utf8) ?? ""
        lock.unlock()
        emit(lines)
        return (out, err)
    }

    private func consume(_ chunk: Data, isStdout: Bool) -> [String] {
        lock.lock()
        defer { lock.unlock() }
        if isStdout {
            return consumeLocked(chunk, buffer: &stdoutBuffer, pending: &pendingStdoutLine)
        } else {
            return consumeLocked(chunk, buffer: &stderrBuffer, pending: &pendingStderrLine)
        }
    }

    private func consumeLocked(_ chunk: Data, buffer: inout Data, pending: inout String) -> [String] {
        buffer.append(chunk)
        guard onLine != nil, let text = String(data: chunk, encoding: .utf8) else {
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

    private func emit(_ lines: [String]) {
        guard let onLine else { return }
        for line in lines {
            onLine(line)
        }
    }
}

final class CLIRunner: @unchecked Sendable {
    private let lock = NSLock()
    private var runningProcesses: [String: Process] = [:]

    /// Locate `linkget` binary without invoking any shell.
    static func resolveBinary(overridePath: String = "") -> URL? {
        let fm = FileManager.default
        let trimmed = overridePath.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty {
            let expanded = (trimmed as NSString).expandingTildeInPath
            if fm.isExecutableFile(atPath: expanded) {
                return URL(fileURLWithPath: expanded)
            }
        }

        let candidates = [
            "/opt/homebrew/bin/linkget",
            "/usr/local/bin/linkget",
            (NSHomeDirectory() as NSString).appendingPathComponent(".local/bin/linkget"),
        ]
        for path in candidates where fm.isExecutableFile(atPath: path) {
            return URL(fileURLWithPath: path)
        }

        if let envPath = ProcessInfo.processInfo.environment["PATH"] {
            for dir in envPath.split(separator: ":") {
                let candidate = URL(fileURLWithPath: String(dir)).appendingPathComponent("linkget").path
                if fm.isExecutableFile(atPath: candidate) {
                    return URL(fileURLWithPath: candidate)
                }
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
        try await withCheckedThrowingContinuation { continuation in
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

            let accumulator = OutputAccumulator(onLine: onLine)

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

                if let taskID {
                    self?.unregister(taskID: taskID)
                }

                continuation.resume(returning: CLIExecutionResult(
                    exitCode: finished.terminationStatus,
                    stdout: finalOut,
                    stderr: LinkDetector.redactSensitive(finalErr)
                ))
            }

            do {
                try process.run()
                if let taskID {
                    self.register(process, for: taskID)
                }
            } catch {
                stdoutPipe.fileHandleForReading.readabilityHandler = nil
                stderrPipe.fileHandleForReading.readabilityHandler = nil
                continuation.resume(throwing: error)
            }
        }
    }

    func cancel(taskID: String) {
        lock.lock()
        let process = runningProcesses[taskID]
        lock.unlock()
        if let process, process.isRunning {
            process.terminate()
        }
    }

    func cancelAll() {
        lock.lock()
        let active = Array(runningProcesses.values)
        runningProcesses.removeAll()
        lock.unlock()
        for proc in active where proc.isRunning {
            proc.terminate()
        }
    }

    private func register(_ process: Process, for taskID: String) {
        lock.lock()
        runningProcesses[taskID] = process
        lock.unlock()
    }

    private func unregister(taskID: String) {
        lock.lock()
        runningProcesses.removeValue(forKey: taskID)
        lock.unlock()
    }
}
