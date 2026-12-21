// 【模块职责】把同一练习页面挂到系统安全区，转发三档自愿触觉反馈。
// 【上下游】系统前后台、WK 主帧与 UIKit；返回本 View 的合成练习反馈。
// 【不变量】不访问外部页面，不接受 iframe 消息，不把触控写到其他应用。
// 【修改指南】实际触觉、权限弹窗、刘海和动态岛避让需分别上机测。
import UIKit
import WebKit
import Metal

final class PracticeView: UIViewController, WKNavigationDelegate {
    private var panel: WKWebView?
    private let haptics = PracticeFeedback()
    override func viewDidLoad() {
        super.viewDidLoad()
        let config = WKWebViewConfiguration()
        config.setURLSchemeHandler(PracticeAssets(), forURLScheme: "p18practice")
        config.userContentController.add(haptics, name: "p18Touch")
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.translatesAutoresizingMaskIntoConstraints = false
        view.backgroundColor = UIColor(red: 0.04, green: 0.08, blue: 0.13, alpha: 1)
        view.addSubview(web); panel = web
        let safe = view.safeAreaLayoutGuide
        NSLayoutConstraint.activate([
            web.leadingAnchor.constraint(equalTo: safe.leadingAnchor),
            web.trailingAnchor.constraint(equalTo: safe.trailingAnchor),
            web.topAnchor.constraint(equalTo: safe.topAnchor),
            web.bottomAnchor.constraint(equalTo: safe.bottomAnchor)
        ])
        let center = NotificationCenter.default
        for name in [ProcessInfo.thermalStateDidChangeNotification, .NSProcessInfoPowerStateDidChange,
                     UIApplication.didBecomeActiveNotification] {
            center.addObserver(self, selector: #selector(publishFacts), name: name, object: nil)
        }
        web.load(URLRequest(url: PracticeAssets.entry))
    }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let allowed = action.targetFrame?.isMainFrame == true && action.request.url == PracticeAssets.entry
        decisionHandler(allowed ? .allow : .cancel)
    }
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        publishFacts()
    }
    @objc private func publishFacts() {
        guard panel?.url == PracticeAssets.entry, UIApplication.shared.applicationState == .active else { return }
        do {
            let bytes = try JSONSerialization.data(withJSONObject: PracticeFacts.read())
            let ascii = bytes.base64EncodedString()
            let bytesJS = "Uint8Array.from(atob('" + ascii + "'), c => c.charCodeAt(0))"
            let detail = "JSON.parse(new TextDecoder('utf-8').decode(" + bytesJS + "))"
            let script = "window.dispatchEvent(new CustomEvent('p18-facts',{detail:" + detail + "}))"
            panel?.evaluateJavaScript(script, completionHandler: nil)
        } catch {
            NSLog("P18 local practice capability record unavailable")
        }
    }
    func releaseTouches() {
        guard panel?.url == PracticeAssets.entry else { return }
        panel?.evaluateJavaScript("window.dispatchEvent(new Event('blur'))", completionHandler: nil)
    }
    deinit {
        NotificationCenter.default.removeObserver(self)
        panel?.configuration.userContentController.removeScriptMessageHandler(forName: "p18Touch")
    }
}

final class PracticeFeedback: NSObject, WKScriptMessageHandler {
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard UIApplication.shared.applicationState == .active, message.name == "p18Touch",
              message.frameInfo.isMainFrame, message.frameInfo.request.url == PracticeAssets.entry,
              message.webView?.url == PracticeAssets.entry, let value = message.body as? String else { return }
        let style: UIImpactFeedbackGenerator.FeedbackStyle
        switch value {
        case "light": style = .light
        case "medium": style = .medium
        case "strong": style = .heavy
        default: return
        }
        UIImpactFeedbackGenerator(style: style).impactOccurred()
    }
}

// Device capability evidence only: this never claims physical benchmarks or a temperature.
private enum PracticeFacts {
    static func read() -> [String: Any] {
        let process = ProcessInfo.processInfo
        let thermal: String
        switch process.thermalState {
        case .nominal: thermal = "nominal"
        case .fair: thermal = "fair"
        case .serious: thermal = "serious"
        case .critical: thermal = "critical"
        @unknown default: thermal = "unknown"
        }
        var row: [String: Any] = [
            "os": UIDevice.current.userInterfaceIdiom == .pad ? "iPadOS" : "iOS",
            "device": UIDevice.current.model,
            "ram_mib": Int(process.physicalMemory / 1_048_576),
            "refresh_hz": UIScreen.main.maximumFramesPerSecond,
            "power": process.isLowPowerModeEnabled ? "low-power" : "normal",
            "thermal": thermal, "apis": []
        ]
        guard let device = MTLCreateSystemDefaultDevice() else { return row }
        var apis = ["metal"]
        if #available(iOS 16.0, *), device.supportsFamily(.metal3) { apis.append("metal3") }
        row["apis"] = apis
        row["gpu"] = device.name
        row["apple_family"] = familyFloor(device)
        return row
    }

    // The highest threshold explicitly queried, not a claim about a device's exact silicon.
    private static func familyFloor(_ device: MTLDevice) -> Int {
        if #available(iOS 14.0, *), device.supportsFamily(.apple7) { return 7 }
        if #available(iOS 13.0, *), device.supportsFamily(.apple6) { return 6 }
        if device.supportsFeatureSet(.iOS_GPUFamily5_v1) { return 5 }
        if device.supportsFeatureSet(.iOS_GPUFamily4_v1) { return 4 }
        return 0
    }
}
