import AppKit
import Vision

for path in CommandLine.arguments.dropFirst().filter({ $0 != "--" }) {
    guard let image = NSImage(contentsOfFile: path),
          let cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
        fputs("Cannot read \(path)\n", stderr)
        continue
    }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["en-US"]
    request.usesLanguageCorrection = true
    do {
        try VNImageRequestHandler(cgImage: cgImage).perform([request])
    } catch {
        fputs("OCR failed for \(path): \(error)\n", stderr)
        continue
    }
    print("PAGE\t\((path as NSString).lastPathComponent)")
    let rows = (request.results ?? []).compactMap { observation -> (CGFloat, CGFloat, String)? in
        guard let text = observation.topCandidates(1).first?.string else { return nil }
        return (observation.boundingBox.minY, observation.boundingBox.minX, text)
    }.sorted { left, right in
        abs(left.0 - right.0) > 0.008 ? left.0 > right.0 : left.1 < right.1
    }
    for (y, x, text) in rows {
        print(String(format: "%.4f\t%.4f\t%@", y, x, text))
    }
}
