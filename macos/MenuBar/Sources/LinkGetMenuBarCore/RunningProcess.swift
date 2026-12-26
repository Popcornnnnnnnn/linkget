import Foundation

public enum RunningProcess {
    /// The command line of a running process, empty if macOS does not tell.
    public static func arguments(of pid: pid_t) -> [String] {
        var name = [CTL_KERN, KERN_PROCARGS2, pid]
        var size = 0
        guard sysctl(&name, 3, nil, &size, nil, 0) == 0, size > 4 else { return [] }
        var buffer = [UInt8](repeating: 0, count: size)
        guard sysctl(&name, 3, &buffer, &size, nil, 0) == 0, size > 4 else { return [] }
        // Argument count, executable path, padding, then the arguments, all ending in zero bytes.
        let count = Int(buffer.withUnsafeBytes { $0.loadUnaligned(as: Int32.self) })
        return buffer[4..<size].split(separator: 0).dropFirst().prefix(max(0, count)).map { String(decoding: $0, as: UTF8.self) }
    }
}
