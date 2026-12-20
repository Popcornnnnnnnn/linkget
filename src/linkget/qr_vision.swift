import Foundation
import Vision
import AppKit
import ImageIO

struct QrHit {
    let payload: String
    let confidence: Float
}

func emitResult(ok: Bool, codes: [QrHit], error: String? = nil) {
    var payload: [String: Any] = [
        "ok": ok,
        "codes": codes.map { ["payload": $0.payload, "symbology": "qr", "confidence": $0.confidence] }
    ]
    if let error = error {
        payload["error"] = error
    }
    if let data = try? JSONSerialization.data(withJSONObject: payload) {
        FileHandle.standardOutput.write(data)
    }
}

func detectQr(handler: VNImageRequestHandler) throws -> [QrHit] {
    let request = VNDetectBarcodesRequest()
    request.symbologies = [.qr]
    try handler.perform([request])
    let observations = request.results ?? []
    var hits: [QrHit] = []
    for obs in observations {
        if let value = obs.payloadStringValue, !value.isEmpty {
            hits.append(QrHit(payload: value, confidence: obs.confidence))
        }
    }
    return hits
}

let args = Array(CommandLine.arguments.dropFirst())
if args.isEmpty {
    emitResult(ok: false, codes: [], error: "missing_arguments")
    exit(2)
}

if args[0] == "--clipboard" {
    let pasteboard = NSPasteboard.general
    var imageData: Data? = pasteboard.data(forType: .png)
    if imageData == nil {
        imageData = pasteboard.data(forType: .tiff)
    }
    if imageData == nil, let image = NSImage(pasteboard: pasteboard) {
        imageData = image.tiffRepresentation
    }
    guard let data = imageData else {
        emitResult(ok: false, codes: [], error: "no_clipboard_image")
        exit(0)
    }
    do {
        let handler = VNImageRequestHandler(data: data, options: [:])
        let hits = try detectQr(handler: handler)
        emitResult(ok: true, codes: hits)
        exit(0)
    } catch {
        emitResult(ok: false, codes: [], error: "vision_clipboard_failed")
        exit(1)
    }
}

let filePath: String
if args[0] == "--file" {
    guard args.count >= 2 else {
        emitResult(ok: false, codes: [], error: "missing_file_path")
        exit(2)
    }
    filePath = args[1]
} else {
    filePath = args[0]
}

let fileURL = URL(fileURLWithPath: filePath)
guard FileManager.default.fileExists(atPath: filePath) else {
    emitResult(ok: false, codes: [], error: "file_not_found")
    exit(1)
}

do {
    let handler = VNImageRequestHandler(url: fileURL, options: [:])
    let hits = try detectQr(handler: handler)
    emitResult(ok: true, codes: hits)
} catch {
    emitResult(ok: false, codes: [], error: "vision_file_failed")
    exit(1)
}
