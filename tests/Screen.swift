// 앱과 같은 WebKit으로 화면을 띄워 검사 문장을 실행하고 결과를 출력한다. 창은 화면 밖에 두고 앞으로 나오지 않는다.
// 사용법: Screen <주소> <검사할 JavaScript> <너비,너비,...>
import Cocoa
import WebKit

final class Screen: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    private let window = NSWindow(contentRect: NSRect(x: -20000, y: -20000, width: 1240, height: 560), styleMask: .borderless, backing: .buffered, defer: false)
    private let web: WKWebView = {
        let settings = WKWebViewConfiguration()
        settings.websiteDataStore = .nonPersistent()
        // 맥의 언어가 한국어여도 화면은 영어로 시작하는지 보기 위해, 어느 맥에서나 한국어 맥처럼 보이게 한다
        settings.userContentController.addUserScript(WKUserScript(source: "Object.defineProperty(navigator, 'language', { get: () => 'ko-KR' })",
                                                                  injectionTime: .atDocumentStart, forMainFrameOnly: false))
        return WKWebView(frame: NSRect(x: 0, y: 0, width: 1240, height: 560), configuration: settings)
    }()
    private var widths = CommandLine.arguments[3].split(separator: ",").compactMap { Double($0) }

    func applicationDidFinishLaunching(_ notification: Notification) {
        window.contentView = web
        window.orderBack(nil)
        window.setFrameOrigin(NSPoint(x: -20000, y: -20000))
        web.navigationDelegate = self
        web.load(URLRequest(url: URL(string: CommandLine.arguments[1])!))
        DispatchQueue.main.asyncAfter(deadline: .now() + 30) { print("시간 초과"); exit(1) }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { next() }

    private func next() {
        guard !widths.isEmpty else { exit(0) }
        let width = widths.removeFirst()
        window.setContentSize(NSSize(width: width, height: 560))
        web.callAsyncJavaScript(CommandLine.arguments[2], arguments: ["width": width], in: nil, in: .page) { result in
            switch result {
            case .success(let value): print("\(Int(width)) \(value)")
            case .failure(let error): print("\(Int(width)) 오류 \(error)")
            }
            self.next()
        }
    }
}

let app = NSApplication.shared, screen = Screen()
app.delegate = screen
app.setActivationPolicy(.prohibited)
app.run()
