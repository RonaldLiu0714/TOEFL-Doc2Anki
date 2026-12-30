// Local text extraction on the Mac. Send only the extracted text to stdout.
import Foundation
import PDFKit
import Vision

struct OCRLine {
    let text: String
    let box: CGRect
}

func dehyphenate(_ text: String) -> String {
    var out = text
    let patterns = [
        #"([A-Za-z]{2,})[-‐‑]==[ \t]*\n[ \t]*==([a-z]{2,})"#,
        #"([A-Za-z]{2,})[-‐‑][ \t]*\n[ \t]*([a-z]{2,})"#,
    ]
    for pattern in patterns {
        if let regex = try? NSRegularExpression(pattern: pattern) {
            let range = NSRange(out.startIndex..., in: out)
            out = regex.stringByReplacingMatches(in: out, range: range, withTemplate: "$1$2")
        }
    }
    return out
}

func formatColumn(_ lines: [OCRLine]) -> String {
    guard !lines.isEmpty else { return "" }
    let sorted = lines.sorted { $0.box.midY > $1.box.midY }
    var rows: [[OCRLine]] = []
    for line in sorted {
        if var last = rows.last, let anchor = last.first {
            let tol = 0.5 * max(line.box.height, anchor.box.height)
            if abs(line.box.midY - anchor.box.midY) <= tol {
                last.append(line)
                rows[rows.count - 1] = last
                continue
            }
        }
        rows.append([line])
    }
    let visual = rows.map { row -> (text: String, minY: CGFloat, maxY: CGFloat, height: CGFloat) in
        let ordered = row.sorted { $0.box.minX < $1.box.minX }
        let joined = ordered.map { $0.text }.joined(separator: " ")
        let minY = ordered.map { $0.box.minY }.min() ?? 0
        let maxY = ordered.map { $0.box.maxY }.max() ?? 0
        return (joined, minY, maxY, max(maxY - minY, 0.001))
    }
    let heights = visual.map { $0.height }.sorted()
    let medianHeight = heights[heights.count / 2]
    var out = ""
    for (idx, row) in visual.enumerated() {
        if idx > 0 {
            let gap = visual[idx - 1].minY - row.maxY
            out += gap > 1.5 * medianHeight ? "\n\n" : "\n"
        }
        out += row.text
    }
    return out
}

func orderOCR(_ lines: [OCRLine]) -> String {
    guard lines.count >= 6 else { return formatColumn(lines) }
    let candidates: [CGFloat] = [0.42, 0.46, 0.50, 0.54, 0.58]
    var bestSplit: CGFloat = 0.50
    var bestLeft: [OCRLine] = []
    var bestRight: [OCRLine] = []
    var bestSpanning: [OCRLine] = []
    var found = false

    for split in candidates {
        let left = lines.filter { $0.box.maxX <= split }
        let right = lines.filter { $0.box.minX >= split }
        let spanning = lines.filter { $0.box.minX < split && $0.box.maxX > split }
        if !found
            || spanning.count < bestSpanning.count
            || (spanning.count == bestSpanning.count && abs(split - 0.50) < abs(bestSplit - 0.50))
        {
            bestSplit = split
            bestLeft = left
            bestRight = right
            bestSpanning = spanning
            found = true
        }
    }

    var overlapCount = 0
    for l in bestLeft {
        if bestRight.contains(where: { l.box.minY < $0.box.maxY && l.box.maxY > $0.box.minY }) {
            overlapCount += 1
        }
    }

    let isTwoColumn = bestLeft.count >= 3
        && bestRight.count >= 3
        && bestSpanning.count <= (bestLeft.count + bestRight.count) / 2
        && overlapCount >= 2

    if !isTwoColumn {
        return formatColumn(lines)
    }

    let sortedSpan = bestSpanning.sorted { $0.box.midY > $1.box.midY }
    var chunks: [String] = []
    var upperBound: CGFloat = 2.0

    for span in sortedSpan {
        let bandLeft = bestLeft.filter { $0.box.midY <= upperBound && $0.box.midY > span.box.maxY }
        let bandRight = bestRight.filter { $0.box.midY <= upperBound && $0.box.midY > span.box.maxY }
        let lText = formatColumn(bandLeft)
        let rText = formatColumn(bandRight)
        if !lText.isEmpty { chunks.append(lText) }
        if !rText.isEmpty { chunks.append(rText) }
        chunks.append(span.text)
        upperBound = span.box.minY
    }

    let tailLeft = bestLeft.filter { $0.box.midY <= upperBound }
    let tailRight = bestRight.filter { $0.box.midY <= upperBound }
    let tlText = formatColumn(tailLeft)
    let trText = formatColumn(tailRight)
    if !tlText.isEmpty { chunks.append(tlText) }
    if !trText.isEmpty { chunks.append(trText) }

    return chunks.joined(separator: "\n\n")
}

func recognize(_ image: CGImage, orientation: CGImagePropertyOrientation = .up) throws -> String {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["en-US"]
    request.usesLanguageCorrection = true
    let handler = VNImageRequestHandler(cgImage: image, orientation: orientation)
    try handler.perform([request])
    let lines = (request.results ?? []).compactMap { obs -> OCRLine? in
        guard let text = obs.topCandidates(1).first?.string else { return nil }
        return OCRLine(text: text, box: obs.boundingBox)
    }
    return dehyphenate(orderOCR(lines))
}

func pageText(_ page: PDFPage) throws -> String {
    guard let text = page.string, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
        let bounds = page.bounds(for: .cropBox)
        let scale = min(3, 3500 / max(bounds.width, bounds.height))
        let size = CGSize(width: bounds.width * scale, height: bounds.height * scale)
        let preview = page.thumbnail(of: size, for: .cropBox)
        guard let image = preview.cgImage(forProposedRect: nil, context: nil, hints: nil)
            else { throw CocoaError(.fileReadCorruptFile) }
        return try recognize(image)
    }
    // Preserve actual annotation ranges, even when a word appears elsewhere.
    var marked = IndexSet()
    for note in page.annotations where note.type == "Highlight" || note.type == "Underline" {
        let points = note.quadrilateralPoints?.map { $0.pointValue } ?? []
        var rects = [note.bounds]
        if !points.isEmpty && points.count % 4 == 0 {
            rects = stride(from: 0, to: points.count, by: 4).map { start in
                var rect = CGRect.null
                for point in points[start..<(start + 4)] {
                    rect = rect.union(CGRect(origin: point, size: .zero))
                }
                return rect.offsetBy(dx: note.bounds.minX, dy: note.bounds.minY)
            }
        }
        for rect in rects {
            guard let selection = page.selection(for: rect.insetBy(dx: 0.5, dy: rect.height * 0.2)) else { continue }
            for i in 0..<selection.numberOfTextRanges(on: page) {
                let range = selection.range(at: i, on: page)
                if Range(range, in: text) != nil {
                    marked.insert(integersIn: range.location..<NSMaxRange(range))
                }
            }
        }
    }
    let result = NSMutableString(string: text)
    for range in marked.rangeView.reversed() {
        result.insert("==", at: range.upperBound)
        result.insert("==", at: range.lowerBound)
    }
    return dehyphenate(result as String)
}

func extract(_ url: URL) throws -> String {
    if url.pathExtension.lowercased() == "pdf" {
        guard let pdf = PDFDocument(url: url), !pdf.isLocked else { throw CocoaError(.fileReadNoPermission) }
        var pages: [String] = []
        for i in 0..<pdf.pageCount {
            guard let page = pdf.page(at: i) else { throw CocoaError(.fileReadCorruptFile) }
            pages.append(try pageText(page))
        }
        return pages.joined(separator: "\n\n")
    }
    guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
          let image = CGImageSourceCreateImageAtIndex(source, 0, nil)
        else { throw CocoaError(.fileReadCorruptFile) }
    let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
    let orientation = CGImagePropertyOrientation(rawValue: props?[kCGImagePropertyOrientation] as? UInt32 ?? 1) ?? .up
    return try recognize(image, orientation: orientation)
}

do {
    guard CommandLine.arguments.count == 2 else { throw CocoaError(.fileReadInvalidFileName) }
    print(try extract(URL(fileURLWithPath: CommandLine.arguments[1])))
} catch {
    FileHandle.standardError.write(Data("Document extraction failed: \(error)\n".utf8))
    exit(1)
}
