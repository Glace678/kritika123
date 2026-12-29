// 【职责】在自己启动的游戏窗口前台按 Ctrl+Shift+F10 打开独立的原生设置窗。
// 【入口】无明确选择时默认启用；设置窗保存下次启动偏好，托盘可随时切换本次会话。
// 【边界】不用注入、输入钩子或读取游戏进程。离开游戏前台即释放注册；选择下次启动才应用。
// 【复核】Win11 窗口/无边框下检查焦点、占键提示、取消和关闭游戏后释放。
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using System.Xml;

namespace KritikaOfflineLauncher
{
internal sealed class InGameSettingsAccess : NativeWindow, IDisposable
{
    private const int HotKeyId = 19;
    private const int HotKeyMessage = 0x0312;
    private const uint ControlShiftNoRepeat = 0x0002 | 0x0004 | 0x4000;
    private readonly Process game;
    private readonly NotifyIcon tray;
    private readonly string root;
    private readonly ContextMenuStrip menu;
    private readonly ToolStripMenuItem toggle;
    private readonly Timer poll = new Timer();
    private PlayerSettingsWindow window;
    private bool registered, disposed;

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool RegisterHotKey(IntPtr handle, int id, uint modifiers, uint key);

    [DllImport("user32.dll")]
    private static extern bool UnregisterHotKey(IntPtr handle, int id);

    internal static void Attach(NotifyIcon tray, Process game, string root)
    {
        new InGameSettingsAccess(tray, game, root);
    }

    private InGameSettingsAccess(NotifyIcon icon, Process launchedGame, string directory)
    {
        tray = icon;
        game = launchedGame;
        root = directory;
        toggle = new ToolStripMenuItem("本次会话游戏内打开设置：Ctrl+Shift+F10");
        toggle.CheckOnClick = true;
        toggle.CheckedChanged += OnToggleChanged;
        menu = tray.ContextMenuStrip;
        menu.Items.Add(toggle);
        menu.Opening += OnMenuOpening;
        poll.Interval = 250;
        poll.Tick += delegate
        {
            TrackFocus();
        };
        LoadShortcutPreference();
        tray.Disposed += OnTrayDisposed;
    }

    private void OnToggleChanged(object sender, EventArgs args)
    {
        SetEnabled();
    }

    private void OnTrayDisposed(object sender, EventArgs args)
    {
        Dispose();
    }

    private void LoadShortcutPreference()
    {
        try
        {
            toggle.Checked = PlayerVideoChoices.ShortcutEnabled(PlayerVideoChoices.Read(root));
        }
        catch (IOException)
        {
            PreferenceUnavailable();
        }
        catch (UnauthorizedAccessException)
        {
            PreferenceUnavailable();
        }
        catch (FormatException)
        {
            PreferenceUnavailable();
        }
        catch (XmlException)
        {
            PreferenceUnavailable();
        }
    }

    private void PreferenceUnavailable()
    {
        FallbackJournal.Observe(FallbackKind.Configuration);
        tray.ShowBalloonTip(2500, "快捷键设置未读到", "本次保持关闭；仍可在托盘手动启用。", ToolTipIcon.Warning);
    }

    private void SetEnabled()
    {
        poll.Enabled = toggle.Checked;
        if (!toggle.Checked)
        {
            ReleaseReceiver();
            return;
        }
        TrackFocus();
    }

    private void EnsureReceiver()
    {
        if (Handle == IntPtr.Zero)
        {
            var parameters = new CreateParams();
            parameters.Parent = new IntPtr(-3); // HWND_MESSAGE: receives just its registered chord
            CreateHandle(parameters);
        }
    }

    private bool GameInFront()
    {
        IntPtr foreground = NativeMethods.GetForegroundWindow();
        uint owner;
        if (foreground == IntPtr.Zero)
        {
            return false;
        }
        NativeMethods.GetWindowThreadProcessId(foreground, out owner);
        return owner == (uint)game.Id;
    }

    // With the shortcut disabled no timer runs. Refresh the menu when it becomes visible.
    private void OnMenuOpening(object sender, System.ComponentModel.CancelEventArgs args)
    {
        if (game.HasExited)
        {
            RetireGame();
        }
    }

    private void RetireGame()
    {
        // Checked is this session, not the player's saved choice for their next launch.
        toggle.Enabled = false;
        toggle.Checked = false; // SetEnabled stops polling and releases the receiver.
    }

    private void TrackFocus()
    {
        if (game.HasExited)
        {
            RetireGame();
            return;
        }
        if (!GameInFront())
        {
            ReleaseKey();
            return;
        }
        if (registered)
        {
            return;
        }
        EnsureReceiver();
        registered = RegisterHotKey(Handle, HotKeyId, ControlShiftNoRepeat, (uint)Keys.F10);
        if (!registered)
        {
            toggle.Checked = false;
            tray.ShowBalloonTip(2500, "热键不可用", "系统未分配该组合键；仍可使用托盘画面设置。", ToolTipIcon.Info);
        }
    }

    private void ReleaseKey()
    {
        if (registered)
        {
            bool released = UnregisterHotKey(Handle, HotKeyId);
            registered = false;
            if (!released && Handle != IntPtr.Zero)
            {
                // The message-only receiver owns the registration; retiring it also frees the chord.
                FallbackJournal.Observe(FallbackKind.Closing);
                DestroyHandle();
            }
        }
    }

    private void ReleaseReceiver()
    {
        ReleaseKey();
        if (Handle != IntPtr.Zero)
        {
            DestroyHandle();
        }
    }

    protected override void WndProc(ref Message message)
    {
        bool shortcut = message.Msg == HotKeyMessage && message.WParam.ToInt32() == HotKeyId;
        // A queued notification can arrive after the user has released the shortcut.
        if (shortcut && registered && !game.HasExited && GameInFront())
        {
            OpenWindow();
            return;
        }
        base.WndProc(ref message);
    }

    private void OpenWindow()
    {
        try
        {
            if (window == null || window.IsDisposed)
            {
                window = new PlayerSettingsWindow(root);
                window.ShowInTaskbar = false;
                window.StartPosition = FormStartPosition.CenterScreen;
                window.Show(new GameOwner(NativeMethods.GetForegroundWindow()));
            }
            window.Activate();
        }
        catch (IOException error) {
            Warn(error);
        }
        catch (UnauthorizedAccessException error) {
            Warn(error);
        }
        catch (FormatException error) {
            Warn(error);
        }
        catch (XmlException error) {
            Warn(error);
        }
    }

    private void Warn(Exception error)
    {
        tray.ShowBalloonTip(2500, "未能打开画面设置", error.Message, ToolTipIcon.Warning);
    }

    public void Dispose()
    {
        if (disposed)
        {
            return;
        }
        disposed = true;
        tray.Disposed -= OnTrayDisposed;
        menu.Opening -= OnMenuOpening;
        toggle.CheckedChanged -= OnToggleChanged;
        poll.Dispose();
        ReleaseReceiver();
        if (window != null)
        {
            window.Dispose();
        }
        // The menu may belong to a still-running host; remove only our own item.
        toggle.Dispose();
    }

    private sealed class GameOwner : IWin32Window
    {
        public IntPtr Handle
        {
            get;
            private set;
        }
        public GameOwner(IntPtr handle)
        {
            Handle = handle;
        }
    }
}
}
