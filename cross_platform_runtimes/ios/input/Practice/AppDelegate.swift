// 【模块职责】仅启动自有触控练习视图，不依赖原版游戏。
// 【上下游】标准 UIApplication 进入单独的本机页面；无联网、文件选择和后台任务。
// 【不变量】前后台切换会释放触控状态；不替换系统认证行为。
// 【修改指南】只有确认在实际目标系统签名、安装后才记录真机能力。
import UIKit

@UIApplicationMain
final class AppDelegate: UIResponder, UIApplicationDelegate {
    var window: UIWindow?
    private let practice = PracticeView()
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        let main = UIWindow(frame: UIScreen.main.bounds)
        main.rootViewController = practice
        window = main
        main.makeKeyAndVisible()
        return true
    }

    func applicationWillResignActive(_ application: UIApplication) {
        practice.releaseTouches()
    }

    func applicationDidEnterBackground(_ application: UIApplication) {
        practice.handleDidEnterBackground()
    }

    func applicationDidReceiveMemoryWarning(_ application: UIApplication) {
        practice.handleMemoryWarning()
    }
}
