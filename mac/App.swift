import Cocoa
import WebKit

/// 다른 앱을 쓰는 중에도 한 번에 눌리는 화면.
final class GlimpseView: WKWebView {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

/// 메뉴의 언어. 언어는 화면이 정하고(ui/words.js) 여기에는 다음에 켤 때 쓸 사본만 둔다. 없으면 영어.
enum MenuLanguage {
    private static let key = "menuLanguage"
    static var saved: String {
        get { UserDefaults.standard.string(forKey: key) ?? "en" }
        set { UserDefaults.standard.set(newValue, forKey: key) }
    }

    /// macOS가 메뉴에 직접 넣는 항목도 맥의 언어 대신 앱의 언어로 나오게 한다. 앱을 만들기 전에 불러야 하고, 저장되지 않는다.
    static func apply() {
        UserDefaults.standard.removeObject(forKey: "language")      // 1.9까지 쓰던 값. 맥의 언어를 따라간 것과 고른 것이 섞여 있다
        UserDefaults.standard.setVolatileDomain(["AppleLanguages": [saved == "zh" ? "zh-Hans" : saved]], forName: UserDefaults.argumentDomain)
    }
}

/// 로컬 서버를 실행하고 그 화면을 보여 주는 창. 앱을 끄면 서버도 함께 끝난다.
final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandler, NSWindowDelegate {
    private var window: NSWindow!
    private var panel: NSPanel!      // 다른 창 위에 계속 떠 있는 작은 창
    private var web: WKWebView!
    private let server = Process()
    private var buffer = ""
    private var home: URL?
    private var closing = false
    private var words: [String: String] = [:]      // 메뉴와 안내 창의 문장(ui/lang)

    /// 메뉴와 안내 창의 문장을 읽는다. 파일을 읽지 못하면 영어로 보여 준다.
    private func speak(_ language: String) {
        guard let folder = Bundle.main.resourceURL?.appendingPathComponent("ui/lang") else { return }
        for code in [String(language.prefix(2)).lowercased(), "en"] {
            guard let data = try? Data(contentsOf: folder.appendingPathComponent(code + ".json")),
                  let all = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { continue }
            words = all.compactMapValues { $0 as? String }
            break
        }
        buildMenu()
    }

    private func word(_ key: String) -> String { words[key] ?? key }

    func applicationDidFinishLaunching(_ notification: Notification) {
        speak(MenuLanguage.saved)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1240, height: 800),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "CodeGlimpse"
        window.minSize = NSSize(width: 780, height: 560)
        window.backgroundColor = NSColor(white: 0.03, alpha: 1)
        window.appearance = NSAppearance(named: .darkAqua)
        window.collectionBehavior = [.fullScreenPrimary]
        window.center()
        window.setFrameAutosaveName("main")
        buildPanel()
        let configuration = WKWebViewConfiguration()
        configuration.userContentController.add(self, name: "glimpse")
        web = GlimpseView(frame: window.contentView!.bounds, configuration: configuration)
        web.autoresizingMask = [.width, .height]
        web.navigationDelegate = self
        web.underPageBackgroundColor = window.backgroundColor
        window.contentView!.addSubview(web)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        startServer()
    }

    private func buildPanel() {
        let area = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1200, height: 800)
        panel = NSPanel(contentRect: NSRect(x: area.maxX - 460, y: area.minY + 20, width: 440, height: 320),
                        styleMask: [.titled, .closable, .resizable, .utilityWindow, .nonactivatingPanel],
                        backing: .buffered, defer: true)
        panel.title = "CodeGlimpse"
        panel.minSize = NSSize(width: 300, height: 200)
        panel.backgroundColor = window.backgroundColor
        panel.appearance = window.appearance
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.isReleasedWhenClosed = false
        panel.delegate = self
        panel.setFrameUsingName("mini")
        panel.setFrameAutosaveName("mini")
    }

    /// 화면이 보내는 알림: 화면의 언어(켤 때와 바꿀 때), 또는 "작은 창"과 "크게" 단추(같은 화면을 두 창 사이에서 옮긴다).
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        if let language = (message.body as? [String: String])?["language"] {
            MenuLanguage.saved = language
            speak(language)
            return
        }
        show(mini: message.body as? String == "mini")
    }

    private func show(mini: Bool) {
        let from: NSWindow = mini ? window : panel
        let to: NSWindow = mini ? panel : window
        guard web.window !== to else { return }
        if mini, window.styleMask.contains(.fullScreen) {      // 전체 화면이 끝난 뒤에 옮긴다
            window.toggleFullScreen(nil)
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { self.show(mini: true) }
            return
        }
        web.removeFromSuperview()
        web.frame = to.contentView!.bounds
        to.contentView!.addSubview(web)
        if mini {
            panel.orderFrontRegardless()
        } else {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        }
        from.orderOut(nil)
    }

    /// 작은 창의 닫기 단추는 앱을 끄지 않고 큰 창으로 되돌린다.
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        web.evaluateJavaScript("setMini(false)")
        return false
    }

    private func buildMenu() {
        let menu = NSMenu()
        func add(_ title: String, _ entries: [(String, Selector, String)]) {
            let item = NSMenuItem()
            let sub = NSMenu(title: title)
            for (name, action, key) in entries { sub.addItem(withTitle: name, action: action, keyEquivalent: key) }
            item.submenu = sub
            menu.addItem(item)
        }
        add("CodeGlimpse", [(word("mac.quit"), #selector(NSApplication.terminate(_:)), "q")])
        add(word("mac.edit"), [(word("mac.copy"), #selector(NSText.copy(_:)), "c"), (word("mac.paste"), #selector(NSText.paste(_:)), "v"),
                               (word("mac.all"), #selector(NSText.selectAll(_:)), "a")])
        add(word("mac.window"), [(word("mac.close"), #selector(NSWindow.performClose(_:)), "w"),
                                 (word("mac.minimize"), #selector(NSWindow.performMiniaturize(_:)), "m")])
        NSApp.mainMenu = menu
    }

    private func startServer() {
        guard let resources = Bundle.main.resourceURL else { return }
        let folder = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/CodeGlimpse")
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let log = folder.appendingPathComponent("server.log")
        FileManager.default.createFile(atPath: log.path, contents: nil)
        let output = Pipe()
        server.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        // -B: 앱 묶음 안에 캐시 파일을 만들면 코드 서명이 깨진다.
        server.arguments = ["-B", resources.appendingPathComponent("server.py").path, "--child"]
        server.standardOutput = output
        server.standardError = try? FileHandle(forWritingTo: log)
        output.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            let text = String(decoding: data, as: UTF8.self)
            DispatchQueue.main.async { self?.read(text) }
        }
        server.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async { self?.stopped() }
        }
        do { try server.run() } catch { stopped() }
    }

    private func read(_ text: String) {
        buffer += text
        guard home == nil, let end = buffer.firstIndex(of: "\n") else { return }
        let words = buffer[..<end].split(separator: " ")
        guard words.count == 2, words[0] == "READY", let url = URL(string: String(words[1])) else { return }
        home = url
        web.load(URLRequest(url: url))
    }

    private func stopped() {
        guard !closing else { return }
        closing = true
        let alert = NSAlert()
        alert.messageText = word("mac.stopped")
        alert.informativeText = word("mac.stopped.why")
        alert.addButton(withTitle: word("mac.ok"))
        alert.runModal()
        NSApp.terminate(nil)
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        decisionHandler(url?.host == home?.host && url?.port == home?.port ? .allow : .cancel)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        if let home = home { webView.load(URLRequest(url: home)) }
    }

    /// 큰 창을 닫으면 앱을 끈다. 작은 창으로 바꿀 때 큰 창이 숨는 것은 닫은 것이 아니다.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { web.window !== panel }

    /// Dock 아이콘을 누르면 지금 쓰는 창을 다시 보여 준다.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if web.window === panel { panel.orderFrontRegardless() } else { window.makeKeyAndOrderFront(nil) }
        return false
    }

    func applicationWillTerminate(_ notification: Notification) {
        closing = true
        if server.isRunning { server.terminate() }
    }
}

MenuLanguage.apply()
let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
