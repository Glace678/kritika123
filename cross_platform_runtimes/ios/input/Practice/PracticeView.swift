// 【模块职责】把同一练习页面挂到系统安全区，转发三档自愿触觉反馈。
// 【上下游】系统前后台、WK 主帧与 UIKit；返回本 View 的合成练习反馈。
// 【不变量】不访问外部页面，不接受 iframe 消息，不把触控写到其他应用。
// 【修改指南】实际触觉、权限弹窗、刘海和动态岛避让需分别上机测。
import UIKit
import WebKit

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
        web.load(URLRequest(url: PracticeAssets.entry))
    }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let allowed = action.targetFrame?.isMainFrame == true && action.request.url == PracticeAssets.entry
        decisionHandler(allowed ? .allow : .cancel)
    }
    func releaseTouches() {
        guard panel?.url == PracticeAssets.entry else { return }
        panel?.evaluateJavaScript("window.dispatchEvent(new Event('blur'))", completionHandler: nil)
    }
    deinit {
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
