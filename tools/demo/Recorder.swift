// 화면 밖 창에 무대(stage.html)를 띄우고 시계를 한 칸씩 넘기며 1920x1080 화면을 표준 출력으로 내보낸다.
// 사용법: Recorder <stage.html> <각본.json> <시작 프레임> <끝 프레임> <간격>
import Cocoa
import WebKit

final class Recorder: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    private let args = CommandLine.arguments
    private let size = NSSize(width: 1920, height: 1080)
    private var window: NSWindow!
    private var web: WKWebView!
    private var pixels = [UInt8](repeating: 0, count: 1920 * 1080 * 4)

    func applicationDidFinishLaunching(_ notification: Notification) {
        let script = try! String(contentsOfFile: args[2], encoding: .utf8)
        let root = try! JSONSerialization.jsonObject(with: Data(script.utf8)) as! [String: Any]
        let settings = WKWebViewConfiguration()
        settings.websiteDataStore = .nonPersistent()
        settings.userContentController.add(self, name: "glimpse")      // 맥 앱처럼 보이게 해 작은 창 단추가 나온다
        settings.userContentController.add(self, name: "trouble")
        let clock = try! String(contentsOf: URL(fileURLWithPath: args[1]).deletingLastPathComponent().appendingPathComponent("clock.js"), encoding: .utf8)
        settings.userContentController.addUserScript(WKUserScript(source: clock, injectionTime: .atDocumentStart, forMainFrameOnly: false))

        window = NSWindow(contentRect: NSRect(origin: NSPoint(x: -20000, y: -20000), size: size), styleMask: .borderless, backing: .buffered, defer: false)
        web = WKWebView(frame: NSRect(origin: .zero, size: size), configuration: settings)
        web.pageZoom = 1.5      // 1280x720 크기의 화면을 1920x1080에 그린다
        web.navigationDelegate = self
        // 창이 화면 밖에 있어도 화면 갱신을 쉬지 않게 한다
        let awake = NSSelectorFromString("_setWindowOcclusionDetectionEnabled:")
        if web.responds(to: awake) {
            typealias Setter = @convention(c) (AnyObject, Selector, Bool) -> Void
            unsafeBitCast(web.method(for: awake), to: Setter.self)(web, awake, false)
        }
        window.contentView = web
        window.orderBack(nil)
        window.setFrameOrigin(NSPoint(x: -20000, y: -20000))
        let html = try! String(contentsOfFile: args[1], encoding: .utf8).replacingOccurrences(of: "/*각본*/null", with: script.replacingOccurrences(of: "</", with: "<\\/"))
        web.loadHTMLString(html, baseURL: URL(string: root["root"] as! String))
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.name == "trouble" { note("화면 오류: \(message.body)") }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        Task { @MainActor in
            do {
                let first = Int(args[3])!, last = Int(args[4])!, stride = Int(args[5])!
                for frame in 0..<last {
                    let shown = frame >= first && (frame - first) % stride == 0
                    _ = try await web.callAsyncJavaScript("return await step(frame, shown)", arguments: ["frame": frame, "shown": shown], in: nil, contentWorld: .page)
                    if shown { try await shoot() }
                }
                exit(0)
            } catch {
                note("촬영 실패: \(error)")
                exit(1)
            }
        }
    }

    /// 두 배로 그려진 화면을 절반으로 줄여 내보낸다.
    @MainActor private func shoot() async throws {
        let image = try await web.takeSnapshot(configuration: nil)
        guard let source = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else { throw CocoaError(.fileWriteUnknown) }
        pixels.withUnsafeMutableBytes { bytes in
            let context = CGContext(data: bytes.baseAddress, width: 1920, height: 1080, bitsPerComponent: 8, bytesPerRow: 1920 * 4, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                    bitmapInfo: CGImageAlphaInfo.noneSkipFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)!
            context.interpolationQuality = .high
            context.draw(source, in: CGRect(origin: .zero, size: size))
        }
        FileHandle.standardOutput.write(Data(pixels))
        if source.width != 3840 { note("원본 너비 \(source.width)") }
    }

    private func note(_ text: String) { FileHandle.standardError.write(Data((text + "\n").utf8)) }
}

let app = NSApplication.shared, recorder = Recorder()
app.delegate = recorder
app.setActivationPolicy(.prohibited)
app.run()
