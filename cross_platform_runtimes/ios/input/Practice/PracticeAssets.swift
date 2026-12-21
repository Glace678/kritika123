// 【模块职责】限定 WKWebView 只看应用内明确打包的六个文件。
// 【上下游】固定 p18practice://local/ 请求到 Bundle，不读取用户目录或网络。
// 【不变量】不接受目录、转义拼接、查询、其他来源或不同的资源扩展。
// 【修改指南】保持与 workshop 与 Android 清单相同；不增加通用 Web 代理。
import Foundation
import WebKit

final class PracticeAssets: NSObject, WKURLSchemeHandler {
    static let entry = URL(string: "p18practice://local/index.html")!
    private let allowed = [
        "index.html": "text/html", "style.css": "text/css",
        "layout.js": "application/javascript", "gestures.js": "application/javascript",
        "paint.js": "application/javascript", "practice.js": "application/javascript",
        "tier-data.js": "application/javascript", "host.js": "application/javascript"
    ]
    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        guard let url = task.request.url, task.request.httpMethod == "GET" else {
            task.didFailWithError(URLError(.unsupportedURL)); return
        }
        let name = url.lastPathComponent
        guard url.absoluteString == "p18practice://local/" + name, let mime = allowed[name],
              let file = Bundle.main.url(forResource: name, withExtension: nil,
                                         subdirectory: "touch_practice") else {
            task.didFailWithError(URLError(.fileDoesNotExist)); return
        }
        do {
            let bytes = try Data(contentsOf: file)
            let response = URLResponse(url: url, mimeType: mime, expectedContentLength: bytes.count,
                                       textEncodingName: "utf-8")
            task.didReceive(response); task.didReceive(bytes); task.didFinish()
        } catch {
            task.didFailWithError(error)
        }
    }
    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) {
        // Synchronous local handlers never retain a task or start a delayed callback.
    }
}
