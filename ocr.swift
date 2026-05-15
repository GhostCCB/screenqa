import Vision
import AppKit
import Foundation

func eprint(_ msg: String) {
    FileHandle.standardError.write(Data(msg.utf8))
}

guard CommandLine.arguments.count > 1 else {
    eprint("Usage: swift ocr.swift <image_path>\n")
    exit(1)
}

let imagePath = CommandLine.arguments[1]
guard let image = NSImage(contentsOfFile: imagePath),
      let cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    eprint("Error: Cannot load image at \(imagePath)\n")
    exit(1)
}

var resultsText: [String] = []
let semaphore = DispatchSemaphore(value: 0)

let request = VNRecognizeTextRequest { request, error in
    defer { semaphore.signal() }
    if let error = error {
        eprint("OCR Error: \(error.localizedDescription)\n")
        return
    }
    guard let observations = request.results as? [VNRecognizedTextObservation] else {
        return
    }
    for obs in observations {
        if let top = obs.topCandidates(1).first {
            resultsText.append(top.string)
        }
    }
}

request.recognitionLevel = .accurate
request.recognitionLanguages = ["zh-Hans", "zh-Hant", "en"]
request.usesLanguageCorrection = true

let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
do {
    try handler.perform([request])
    semaphore.wait()
} catch {
    eprint("OCR Error: \(error.localizedDescription)\n")
    exit(1)
}

for text in resultsText {
    print(text)
}
