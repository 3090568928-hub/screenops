#Requires -Version 5.1
<#
    ScreenOps - Windows screen operation toolkit for PowerShell 5.1+
    Zero third-party dependencies: UIAutomation + GDI + Win32 + WinRT OCR.
    Part of https://github.com/3090568928-hub/screenops
#>

Set-StrictMode -Off
$script:ScreenOpsVersion = '1.0.0'

# ---------------------------------------------------------------------------
# Native layer (C#): windows, GDI capture, SendInput, UIA helpers
# ---------------------------------------------------------------------------
if (-not ('ScreenOps.Native' -as [type])) {
    Add-Type -ReferencedAssemblies 'System','System.Core','System.Drawing','System.Windows.Forms','WindowsBase','UIAutomationClient','UIAutomationTypes' -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace ScreenOps
{
    public class WinInfo
    {
        public long Handle;
        public string HandleHex;
        public string Title;
        public int X, Y, Width, Height;
        public uint Pid;
        public string Process;
        public bool Minimized, Maximized, Visible;
        public override string ToString()
        {
            return string.Format("{0} [{1}x{2}+{3}+{4}] pid={5} {6}", HandleHex, Width, Height, X, Y, Pid, Title);
        }
    }

    public static class Native
    {
        // ---- structs ----
        [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
        [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
        [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx, dy; public uint mouseData, dwFlags, time; public IntPtr dwExtraInfo; }
        [StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort wVk, wScan; public uint dwFlags, time; public IntPtr dwExtraInfo; }
        [StructLayout(LayoutKind.Sequential)] public struct HARDWAREINPUT { public uint uMsg; public ushort wParamL, wParamH; }
        [StructLayout(LayoutKind.Explicit)] public struct INPUTUNION
        {
            [FieldOffset(0)] public MOUSEINPUT mi;
            [FieldOffset(0)] public KEYBDINPUT ki;
            [FieldOffset(0)] public HARDWAREINPUT hi;
        }
        [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public INPUTUNION U; }

        public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

        // ---- user32 ----
        [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lParam);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
        [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
        [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
        [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h);
        [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
        [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
        [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
        [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
        [DllImport("user32.dll")] public static extern IntPtr SetActiveWindow(IntPtr h);
        [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool attach);
        [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
        [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
        [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
        [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p);
        [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
        [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr hdc, uint flags);
        [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
        [DllImport("user32.dll")] public static extern int GetSystemMetrics(int i);
        [DllImport("user32.dll")] public static extern uint SendInput(uint n, INPUT[] inputs, int size);
        [DllImport("user32.dll")] public static extern bool PostMessageW(IntPtr h, uint msg, IntPtr w, IntPtr l);

        // ---- flags ----
        const uint INPUT_MOUSE = 0, INPUT_KEYBOARD = 1;
        const uint MOUSEEVENTF_WHEEL = 0x0800;
        const uint MOUSEEVENTF_HWHEEL = 0x1000;
        const uint KEYEVENTF_KEYUP = 0x0002;
        const uint KEYEVENTF_UNICODE = 0x0004;
        const uint SWP_NOSIZE = 0x0001, SWP_NOZORDER = 0x0004, SWP_NOACTIVATE = 0x0010;
        const uint WM_CLOSE = 0x0010;

        public static void InitDpi() { try { SetProcessDPIAware(); } catch { } }

        // ---- window list ----
        public static WinInfo[] ListWindows(bool includeInvisible)
        {
            var list = new List<WinInfo>();
            EnumWindows(delegate(IntPtr h, IntPtr l)
            {
                bool vis = IsWindowVisible(h);
                if (!vis && !includeInvisible) return true;
                var sb = new StringBuilder(1024);
                GetWindowTextW(h, sb, 1024);
                if (sb.Length == 0) return true;
                var wi = Describe(h);
                wi.Visible = vis;
                list.Add(wi);
                return true;
            }, IntPtr.Zero);
            return list.ToArray();
        }

        public static WinInfo Describe(long handle) { return Describe(new IntPtr(handle)); }

        public static WinInfo Describe(IntPtr h)
        {
            var wi = new WinInfo();
            wi.Handle = h.ToInt64();
            wi.HandleHex = "0x" + h.ToInt64().ToString("X");
            var sb = new StringBuilder(1024);
            GetWindowTextW(h, sb, 1024);
            wi.Title = sb.ToString();
            RECT r;
            if (GetWindowRect(h, out r)) { wi.X = r.L; wi.Y = r.T; wi.Width = r.R - r.L; wi.Height = r.B - r.T; }
            uint pid = 0;
            GetWindowThreadProcessId(h, out pid);
            wi.Pid = pid;
            try { wi.Process = Process.GetProcessById((int)pid).ProcessName; } catch { wi.Process = ""; }
            wi.Minimized = IsIconic(h);
            wi.Maximized = IsZoomed(h);
            wi.Visible = IsWindowVisible(h);
            return wi;
        }

        public static long GetForeground() { return GetForegroundWindow().ToInt64(); }

        public static bool Focus(long handle)
        {
            var h = new IntPtr(handle);
            if (IsIconic(h)) ShowWindow(h, 9 /*SW_RESTORE*/);
            if (GetForegroundWindow() == h) return true;

            uint dummy;
            uint fgThread = GetWindowThreadProcessId(GetForegroundWindow(), out dummy);
            uint targetThread = GetWindowThreadProcessId(h, out dummy);
            uint self = GetCurrentThreadId();

            bool a1 = false, a2 = false;
            if (fgThread != 0 && fgThread != targetThread) a1 = AttachThreadInput(fgThread, targetThread, true);
            if (self != targetThread) a2 = AttachThreadInput(self, targetThread, true);
            try
            {
                BringWindowToTop(h);
                SetForegroundWindow(h);
                SetActiveWindow(h);
                SetForegroundWindow(h);
            }
            finally
            {
                if (a1) AttachThreadInput(fgThread, targetThread, false);
                if (a2) AttachThreadInput(self, targetThread, false);
            }
            System.Threading.Thread.Sleep(60);
            return GetForegroundWindow() == h;
        }

        public static bool SetWindowPos2(long handle, int x, int y, int cx, int cy)
        {
            uint f = SWP_NOZORDER | SWP_NOACTIVATE;
            if (cx <= 0 || cy <= 0) f |= SWP_NOSIZE;
            return SetWindowPos(new IntPtr(handle), IntPtr.Zero, x, y, cx, cy, f);
        }

        public static bool Minimize(long handle) { return ShowWindow(new IntPtr(handle), 6); }
        public static bool Maximize(long handle) { return ShowWindow(new IntPtr(handle), 3); }
        public static bool Restore(long handle) { return ShowWindow(new IntPtr(handle), 9); }
        public static bool CloseWindow(long handle) { return PostMessageW(new IntPtr(handle), WM_CLOSE, IntPtr.Zero, IntPtr.Zero); }

        public static int[] GetCursor()
        {
            POINT p; GetCursorPos(out p); return new int[] { p.X, p.Y };
        }

        public static int[] GetVirtualScreen()
        {
            int x = GetSystemMetrics(76), y = GetSystemMetrics(77), w = GetSystemMetrics(78), h = GetSystemMetrics(79);
            if (w == 0) { w = GetSystemMetrics(0); h = GetSystemMetrics(1); x = 0; y = 0; }
            return new int[] { x, y, w, h };
        }

        // ---- capture ----
        public static Bitmap CaptureScreen(int x, int y, int w, int h)
        {
            if (w <= 0 || h <= 0) { var vs = GetVirtualScreen(); x = vs[0]; y = vs[1]; w = vs[2]; h = vs[3]; }
            var bmp = new Bitmap(w, h, PixelFormat.Format32bppArgb);
            using (var g = Graphics.FromImage(bmp))
            {
                g.CopyFromScreen(x, y, 0, 0, new Size(w, h), CopyPixelOperation.SourceCopy);
            }
            return bmp;
        }

        public static Bitmap CaptureWindow(long handle)
        {
            var h = new IntPtr(handle);
            RECT r;
            if (!GetWindowRect(h, out r)) return null;
            int w = r.R - r.L, ht = r.B - r.T;
            if (w <= 0 || ht <= 0) return null;
            var bmp = new Bitmap(w, ht, PixelFormat.Format32bppArgb);
            bool ok = false;
            using (var g = Graphics.FromImage(bmp))
            {
                IntPtr hdc = g.GetHdc();
                try { ok = PrintWindow(h, hdc, 2 /*PW_RENDERFULLCONTENT*/); }
                finally { g.ReleaseHdc(hdc); }
                if (!ok)
                {
                    try { g.CopyFromScreen(r.L, r.T, 0, 0, new Size(w, ht), CopyPixelOperation.SourceCopy); }
                    catch { }
                }
            }
            return bmp;
        }

        // ---- input ----
        static void Send(INPUT[] inputs) { SendInput((uint)inputs.Length, inputs, Marshal.SizeOf(typeof(INPUT))); }

        static INPUT Mouse(uint flags, int dx, int dy, uint data)
        {
            var i = new INPUT();
            i.type = INPUT_MOUSE;
            i.U.mi.dx = dx; i.U.mi.dy = dy; i.U.mi.dwFlags = flags; i.U.mi.mouseData = data;
            return i;
        }

        static INPUT Key(ushort vk, ushort scan, uint flags)
        {
            var i = new INPUT();
            i.type = INPUT_KEYBOARD;
            i.U.ki.wVk = vk; i.U.ki.wScan = scan; i.U.ki.dwFlags = flags;
            return i;
        }

        public static void MoveTo(int x, int y) { SetCursorPos(x, y); }

        public static void ClickAt(int x, int y, int button, int count, int delayMs)
        {
            SetCursorPos(x, y);
            Thread.Sleep(40);
            uint down, up;
            if (button == 2) { down = 0x0008; up = 0x0010; }        // right
            else if (button == 3) { down = 0x0020; up = 0x0040; }    // middle
            else { down = 0x0002; up = 0x0004; }                      // left
            if (count < 1) count = 1;
            for (int i = 0; i < count; i++)
            {
                Send(new INPUT[] { Mouse(down, 0, 0, 0) });
                Thread.Sleep(15);
                Send(new INPUT[] { Mouse(up, 0, 0, 0) });
                if (i < count - 1) Thread.Sleep(delayMs);
            }
        }

        public static void ScrollAt(int x, int y, int notches, bool horizontal)
        {
            if (x >= 0 && y >= 0) { SetCursorPos(x, y); Thread.Sleep(30); }
            uint flag = horizontal ? MOUSEEVENTF_HWHEEL : MOUSEEVENTF_WHEEL;
            uint data = (uint)(notches * 120);
            Send(new INPUT[] { Mouse(flag, 0, 0, data) });
        }

        public static void Drag(int x1, int y1, int x2, int y2, int steps, int stepMs)
        {
            if (steps < 1) steps = 12;
            SetCursorPos(x1, y1);
            Thread.Sleep(40);
            Send(new INPUT[] { Mouse(0x0002, 0, 0, 0) });
            Thread.Sleep(40);
            for (int i = 1; i <= steps; i++)
            {
                int cx = x1 + (x2 - x1) * i / steps;
                int cy = y1 + (y2 - y1) * i / steps;
                SetCursorPos(cx, cy);
                Thread.Sleep(stepMs);
            }
            Thread.Sleep(40);
            Send(new INPUT[] { Mouse(0x0004, 0, 0, 0) });
        }

        public static void SendUnicodeText(string text, int delayMs)
        {
            foreach (char c in text)
            {
                if (c == '\r') continue;
                if (c == '\n') { TapKey(0x0D, ref delayMs); continue; }
                if (c == '\t') { TapKey(0x09, ref delayMs); continue; }
                Send(new INPUT[] { Key(0, c, KEYEVENTF_UNICODE) });
                Send(new INPUT[] { Key(0, c, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP) });
                if (delayMs > 0) Thread.Sleep(delayMs);
            }
        }

        static void TapKey(ushort vk, ref int delayMs)
        {
            Send(new INPUT[] { Key(vk, 0, 0) });
            Thread.Sleep(20);
            Send(new INPUT[] { Key(vk, 0, KEYEVENTF_KEYUP) });
            if (delayMs > 0) Thread.Sleep(delayMs);
        }

        public static void TapKey(ushort vk) { int d = 0; TapKey(vk, ref d); }

        public static void KeyDown(ushort vk) { Send(new INPUT[] { Key(vk, 0, 0) }); }
        public static void KeyUp(ushort vk) { Send(new INPUT[] { Key(vk, 0, KEYEVENTF_KEYUP) }); }

        public static bool PixelsAllBlack(Bitmap bmp)
        {
            int w = bmp.Width, h = bmp.Height, black = 0, total = 0;
            for (int y = 0; y < h; y += Math.Max(1, h / 10))
                for (int x = 0; x < w; x += Math.Max(1, w / 10))
                {
                    var p = bmp.GetPixel(x, y);
                    total++;
                    if (p.R == 0 && p.G == 0 && p.B == 0) black++;
                }
            return total > 0 && black == total;
        }
    }

    // Thin UIA wrapper so PowerShell only sees strings and numbers.
    public static class Ui
    {
        public class Node
        {
            public int Index;
            public string Name;
            public string ControlType;
            public string AutomationId;
            public string ClassName;
            public int X, Y, Width, Height;
            public bool Enabled, Offscreen, HasInvoke, HasValue, IsFocusable;
            public int Depth;
            public override string ToString()
            {
                return string.Format("#{0} {1} \"{2}\" [{3}x{4}+{5}+{6}]", Index, ControlType, Name, Width, Height, X, Y);
            }
        }

        public static System.Windows.Automation.AutomationElement Root()
        {
            return System.Windows.Automation.AutomationElement.RootElement;
        }

        public static System.Windows.Automation.AutomationElement FromHandle(long h)
        {
            return System.Windows.Automation.AutomationElement.FromHandle(new IntPtr(h));
        }

        public static Node Describe(System.Windows.Automation.AutomationElement el, int index)
        {
            var n = new Node();
            n.Index = index;
            try
            {
                var cur = el.Current;
                n.Name = cur.Name;
                n.ControlType = cur.ControlType.ProgrammaticName.Replace("ControlType.", "");
                n.AutomationId = cur.AutomationId;
                n.ClassName = cur.ClassName;
                var r = cur.BoundingRectangle;
                n.X = (int)r.X; n.Y = (int)r.Y; n.Width = (int)r.Width; n.Height = (int)r.Height;
                n.Enabled = cur.IsEnabled;
                n.Offscreen = cur.IsOffscreen;
                n.IsFocusable = cur.IsKeyboardFocusable;
                object p;
                n.HasInvoke = el.TryGetCurrentPattern(System.Windows.Automation.InvokePattern.Pattern, out p);
                object v;
                n.HasValue = el.TryGetCurrentPattern(System.Windows.Automation.ValuePattern.Pattern, out v);
            }
            catch { n.Name = n.Name ?? ""; n.ControlType = n.ControlType ?? ""; }
            return n;
        }

        public static Node[] Tree(long handle, int maxNodes, bool includeOffscreen)
        {
            var root = FromHandle(handle);
            var list = new List<Node>();
            Walk(root, 0, list, maxNodes, includeOffscreen, 0);
            return list.ToArray();
        }

        static void Walk(System.Windows.Automation.AutomationElement el, int depth, List<Node> list, int maxNodes, bool includeOffscreen, int counter)
        {
            if (list.Count >= maxNodes) return;
            var n = Describe(el, list.Count);
            n.Depth = depth;
            if (includeOffscreen || !n.Offscreen) list.Add(n);
            if (n.Offscreen && !includeOffscreen) return;
            if (depth >= 24) return;
            System.Windows.Automation.AutomationElement child = System.Windows.Automation.TreeWalker.ControlViewWalker.GetFirstChild(el);
            while (child != null && list.Count < maxNodes)
            {
                Walk(child, depth + 1, list, maxNodes, includeOffscreen, 0);
                child = System.Windows.Automation.TreeWalker.ControlViewWalker.GetNextSibling(child);
            }
        }

        public static Node[] Find(long handle, string name, string controlType, bool exact)
        {
            var root = FromHandle(handle);
            var results = new List<Node>();
            var all = Tree(handle, 4000, true);
            foreach (var n in all)
            {
                bool okName = true;
                if (!string.IsNullOrEmpty(name))
                {
                    if (n.Name == null) okName = false;
                    else okName = exact
                        ? string.Equals(n.Name, name, StringComparison.OrdinalIgnoreCase)
                        : n.Name.IndexOf(name, StringComparison.OrdinalIgnoreCase) >= 0;
                }
                bool okType = string.IsNullOrEmpty(controlType) ||
                    string.Equals(n.ControlType, controlType, StringComparison.OrdinalIgnoreCase);
                if (okName && okType) results.Add(n);
                if (results.Count >= 200) break;
            }
            return results.ToArray();
        }

        public static bool InvokeByName(long handle, string name, bool exact, out string how)
        {
            var root = FromHandle(handle);
            var nodes = Find(handle, name, null, exact);
            if (nodes.Length == 0) { how = "not-found"; return false; }
            // Rebuild the walkable element for the winning node index.
            var target = Nth(root, nodes[0].Index);
            if (target == null) { how = "resolve-failed"; return false; }
            object p;
            if (target.TryGetCurrentPattern(System.Windows.Automation.InvokePattern.Pattern, out p))
            {
                ((System.Windows.Automation.InvokePattern)p).Invoke();
                how = "invoke";
                return true;
            }
            try
            {
                var pt = target.GetClickablePoint();
                Native.ClickAt((int)pt.X, (int)pt.Y, 1, 1, 0);
                how = "click-point";
                return true;
            }
            catch { how = "no-pattern"; return false; }
        }

        static System.Windows.Automation.AutomationElement Nth(System.Windows.Automation.AutomationElement root, int index)
        {
            int i = -1;
            return NthWalk(root, ref i, index, 0);
        }

        static System.Windows.Automation.AutomationElement NthWalk(System.Windows.Automation.AutomationElement el, ref int counter, int target, int depth)
        {
            counter++;
            if (counter == target) return el;
            if (depth >= 24) return null;
            var child = System.Windows.Automation.TreeWalker.ControlViewWalker.GetFirstChild(el);
            while (child != null)
            {
                var found = NthWalk(child, ref counter, target, depth + 1);
                if (found != null) return found;
                if (counter > target) return null;
                child = System.Windows.Automation.TreeWalker.ControlViewWalker.GetNextSibling(child);
            }
            return null;
        }

        public static string SetValueByName(long handle, string name, string value, bool exact)
        {
            var root = FromHandle(handle);
            var nodes = Find(handle, name, null, exact);
            if (nodes.Length == 0) return "not-found";
            var target = Nth(root, nodes[0].Index);
            if (target == null) return "resolve-failed";
            object p;
            if (!target.TryGetCurrentPattern(System.Windows.Automation.ValuePattern.Pattern, out p)) return "no-value-pattern";
            try
            {
                ((System.Windows.Automation.ValuePattern)p).SetValue(value);
                return "ok";
            }
            catch (Exception ex) { return "failed: " + ex.Message; }
        }

        public static int CountDescendants(long handle)
        {
            var root = FromHandle(handle);
            return root.FindAll(System.Windows.Automation.TreeScope.Descendants,
                System.Windows.Automation.Condition.TrueCondition).Count;
        }
    }
}
'@
}

# DPI awareness must be set before any capture so pixels match screen coordinates.
[ScreenOps.Native]::InitDpi() | Out-Null

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

$script:VkMap = @{
    'ctrl' = 0x11; 'control' = 0x11; 'alt' = 0x12; 'shift' = 0x10; 'win' = 0x5B; 'lwin' = 0x5B; 'rwin' = 0x5C
    'enter' = 0x0D; 'return' = 0x0D; 'tab' = 0x09; 'esc' = 0x1B; 'escape' = 0x1B; 'space' = 0x20
    'backspace' = 0x08; 'bs' = 0x08; 'delete' = 0x2E; 'del' = 0x2E; 'insert' = 0x2D; 'ins' = 0x2D
    'home' = 0x24; 'end' = 0x23; 'pageup' = 0x21; 'pgup' = 0x21; 'pagedown' = 0x22; 'pgdn' = 0x22
    'left' = 0x25; 'up' = 0x26; 'right' = 0x27; 'down' = 0x28
    'printscreen' = 0x2C; 'capslock' = 0x14; 'numlock' = 0x90; 'scrolllock' = 0x91
    'pause' = 0x13; 'apps' = 0x5D; 'menu' = 0x5D
    'f1' = 0x70; 'f2' = 0x71; 'f3' = 0x72; 'f4' = 0x73; 'f5' = 0x74; 'f6' = 0x75
    'f7' = 0x76; 'f8' = 0x77; 'f9' = 0x78; 'f10' = 0x79; 'f11' = 0x7A; 'f12' = 0x7B
}

function ConvertTo-ScreenVk {
    param([string]$Token)
    $t = $Token.Trim().ToLowerInvariant()
    if ($script:VkMap.ContainsKey($t)) { return [int]$script:VkMap[$t] }
    if ($t.Length -eq 1) {
        $ch = $t.ToUpperInvariant()[0]
        if ([char]::IsLetterOrDigit($ch)) { return [int][char]$ch }
        switch ($ch) {
            ' '  { return 0x20 }; ';' { return 0xBA }; '=' { return 0xBB }; ',' { return 0xBC }
            '-'  { return 0xBD }; '.' { return 0xBE }; '/' { return 0xBF }; '`' { return 0xC0 }
            '['  { return 0xDB }; '\' { return 0xDC }; ']' { return 0xDD }; "'" { return 0xDE }
        }
    }
    throw "Unknown key token: '$Token'"
}

function Resolve-ScreenWindow {
    param(
        [string]$Title,
        $Hwnd,
        [switch]$AllowMinimized
    )
    if ($Hwnd) {
        $h = [long]$Hwnd
        $info = [ScreenOps.Native]::Describe($h)
        if (-not $info -or -not $info.HandleHex) { throw "No window with handle $Hwnd" }
        return $info
    }
    if ([string]::IsNullOrWhiteSpace($Title)) {
        $fg = [ScreenOps.Native]::GetForeground()
        return [ScreenOps.Native]::Describe($fg)
    }
    $all = [ScreenOps.Native]::ListWindows($true)
    $match = @($all | Where-Object { $_.Title -and $_.Title.IndexOf($Title, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
    if ($match.Count -eq 0) { throw "No window title matching '$Title'. Use Get-ScreenWindow to list candidates." }
    if (-not $AllowMinimized) {
        $live = @($match | Where-Object { -not $_.Minimized })
        if ($live.Count -gt 0) { $match = $live }
    }
    return $match[0]
}

function Save-ScreenBitmap {
    param(
        [System.Drawing.Bitmap]$Bitmap,
        [string]$Path,
        [string]$Format = 'png',
        [int]$Quality = 90
    )
    if (-not $Path) {
        $dir = Join-Path ([System.IO.Path]::GetTempPath()) 'screenops'
        if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        $Path = Join-Path $dir ("shot-{0}.{1}" -f (Get-Date -Format 'yyyyMMdd-HHmmss-fff'), $Format)
    }
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    switch ($Format.ToLowerInvariant()) {
        'jpg' { $enc = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
                $ps = New-Object System.Drawing.Imaging.EncoderParameters 1
                $ps.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter ([System.Drawing.Imaging.Encoder]::Quality), ([long]$Quality)
                $Bitmap.Save($Path, $enc, $ps) }
        'jpeg' { $Bitmap.Save($Path, [System.Drawing.Imaging.ImageFormat]::Jpeg) }
        default { $Bitmap.Save($Path, [System.Drawing.Imaging.ImageFormat]::Png) }
    }
    return (Resolve-Path $Path).Path
}

# ---------------------------------------------------------------------------
# Read: capture
# ---------------------------------------------------------------------------

function Get-ScreenShot {
    <#
    .SYNOPSIS  Capture the screen, a window, or a region to an image file.
    .EXAMPLE   Get-ScreenShot -Path .\shot.png
    .EXAMPLE   Get-ScreenShot -Window 'Notepad' -Path .\np.png
    .EXAMPLE   Get-ScreenShot -Region 100,100,800,600 -Path .\crop.png -PassThru
    #>
    [CmdletBinding()]
    param(
        [string]$Path,
        [string]$Window,
        $Hwnd,
        [int[]]$Region,
        [ValidateSet('png','jpg')][string]$Format = 'png',
        [int]$Quality = 90,
        [switch]$PassThru
    )
    if ($Region -and $Region.Count -eq 4) {
        $bmp = [ScreenOps.Native]::CaptureScreen($Region[0], $Region[1], $Region[2], $Region[3])
        $source = "region:$($Region -join ',')"
        $rect = $Region
    }
    elseif ($Window -or $Hwnd) {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd
        $bmp = [ScreenOps.Native]::CaptureWindow($info.Handle)
        if (-not $bmp) { throw "Failed to capture window $($info.HandleHex)" }
        if ([ScreenOps.Native]::PixelsAllBlack($bmp)) {
            $bmp.Dispose()
            $bmp = [ScreenOps.Native]::CaptureScreen($info.X, $info.Y, $info.Width, $info.Height)
        }
        $source = "window:$($info.HandleHex)"
        $rect = @($info.X, $info.Y, $info.Width, $info.Height)
    }
    else {
        $bmp = [ScreenOps.Native]::CaptureScreen(0, 0, 0, 0)
        $source = 'screen'
        $rect = [ScreenOps.Native]::GetVirtualScreen()
    }
    $file = Save-ScreenBitmap -Bitmap $bmp -Path $Path -Format $Format -Quality $Quality
    $w = $bmp.Width; $h = $bmp.Height
    $bmp.Dispose()
    $result = [pscustomobject]@{
        Path = $file
        Width = $w
        Height = $h
        Source = $source
        Rect = $rect
        Bytes = (Get-Item $file).Length
    }
    if ($PassThru) { return $result }
    return $result.Path
}

# ---------------------------------------------------------------------------
# Read: windows and controls
# ---------------------------------------------------------------------------

function Get-ScreenWindow {
    <#
    .SYNOPSIS  List top-level windows, optionally filtered by title substring.
    .EXAMPLE   Get-ScreenWindow | Format-Table HandleHex,Title,Width,Height
    .EXAMPLE   Get-ScreenWindow -Title edge
    #>
    [CmdletBinding()]
    param(
        [string]$Title,
        [switch]$IncludeHidden,
        [switch]$IncludeMinimized
    )
    $all = [ScreenOps.Native]::ListWindows([bool]$IncludeHidden)
    $out = @()
    foreach ($w in $all) {
        if (-not $IncludeMinimized -and $w.Minimized) { continue }
        if ($Title -and ($w.Title -notmatch [regex]::Escape($Title))) { continue }
        $out += [pscustomobject]@{
            HandleHex = $w.HandleHex
            Handle    = $w.Handle
            Title     = $w.Title
            Process   = $w.Process
            Pid       = $w.Pid
            X         = $w.X
            Y         = $w.Y
            Width     = $w.Width
            Height    = $w.Height
            Minimized = $w.Minimized
            Maximized = $w.Maximized
        }
    }
    return $out
}

function Get-ScreenControl {
    <#
    .SYNOPSIS  Dump the UIA control tree of a window (the "controls" view).
    .EXAMPLE   Get-ScreenControl -Window 'Notepad' | Format-Table
    .EXAMPLE   Get-ScreenControl -Window 'Chrome' -Name 'Address' -ControlType Edit
    #>
    [CmdletBinding()]
    param(
        [string]$Window,
        $Hwnd,
        [int]$Max = 400,
        [string]$Name,
        [string]$ControlType,
        [switch]$IncludeOffscreen,
        [switch]$Exact
    )
    $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
    if ($Name -or $ControlType) {
        $nodes = [ScreenOps.Ui]::Find($info.Handle, $Name, $ControlType, [bool]$Exact)
    }
    else {
        $nodes = [ScreenOps.Ui]::Tree($info.Handle, $Max, [bool]$IncludeOffscreen)
    }
    $out = @()
    foreach ($n in $nodes) {
        $out += [pscustomobject]@{
            Index        = $n.Index
            Depth        = $n.Depth
            ControlType  = $n.ControlType
            Name         = $n.Name
            AutomationId = $n.AutomationId
            Class        = $n.ClassName
            X            = $n.X
            Y            = $n.Y
            Width        = $n.Width
            Height       = $n.Height
            Enabled      = $n.Enabled
            Offscreen    = $n.Offscreen
            Invokable    = $n.HasInvoke
            HasValue     = $n.HasValue
        }
    }
    return $out
}

function Get-ScreenCursor {
    <#
    .SYNOPSIS  Current pointer position in physical screen pixels.
    #>
    [CmdletBinding()]
    param()
    $p = [ScreenOps.Native]::GetCursor()
    return [pscustomobject]@{ X = $p[0]; Y = $p[1] }
}

# ---------------------------------------------------------------------------
# Read: OCR
# ---------------------------------------------------------------------------

$script:AwaitMethod = $null
function Invoke-WinRtAwait {
    param($Operation, [Type]$ResultType)
    if (-not ('System.WindowsRuntimeSystemExtensions' -as [type])) {
        Add-Type -AssemblyName System.Runtime.WindowsRuntime
    }
    if (-not $script:AwaitMethod) {
        $script:AwaitMethod = [System.WindowsRuntimeSystemExtensions].GetMethods() |
            Where-Object {
                $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
                $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
            } | Select-Object -First 1
    }
    $netTask = $script:AwaitMethod.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

function Get-ScreenOcr {
    <#
    .SYNOPSIS  OCR the screen, a window, or a region using the built-in Windows OCR engine.
    .EXAMPLE   Get-ScreenOcr -Window 'Notepad' | Select-Object Text,X,Y
    .EXAMPLE   Get-ScreenOcr -Region 0,0,800,400 -Language en-US
    .EXAMPLE   (Get-ScreenOcr).Text -join "`n"
    #>
    [CmdletBinding()]
    param(
        [string]$Window,
        $Hwnd,
        [int[]]$Region,
        [string]$Language,
        [int]$MinWordConfidence = 0,
        [switch]$AsText
    )
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
    $null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage, ContentType = WindowsRuntime]

    $offsetX = 0; $offsetY = 0
    if ($Region -and $Region.Count -eq 4) {
        $bmp = [ScreenOps.Native]::CaptureScreen($Region[0], $Region[1], $Region[2], $Region[3])
        $offsetX = $Region[0]; $offsetY = $Region[1]
    }
    elseif ($Window -or $Hwnd) {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd
        $bmp = [ScreenOps.Native]::CaptureWindow($info.Handle)
        if (-not $bmp) { throw "Failed to capture window $($info.HandleHex)" }
        $offsetX = $info.X; $offsetY = $info.Y
    }
    else {
        $bmp = [ScreenOps.Native]::CaptureScreen(0, 0, 0, 0)
    }

    $ms = New-Object System.IO.MemoryStream
    $bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
    $w = $bmp.Width; $h = $bmp.Height
    $bmp.Dispose()
    $bytes = $ms.ToArray(); $ms.Dispose()

    $ras = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $dw = New-Object Windows.Storage.Streams.DataWriter -ArgumentList $ras
    $dw.WriteBytes($bytes)
    Invoke-WinRtAwait ($dw.StoreAsync()) ([uint32]) | Out-Null
    $dw.DetachStream() | Out-Null
    $ras.Seek(0)

    $decoder = Invoke-WinRtAwait ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $sb = Invoke-WinRtAwait ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

    if ($Language) {
        $lang = New-Object Windows.Globalization.Language -ArgumentList $Language
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
    }
    else {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    }
    if (-not $engine) {
        $avail = ([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag }) -join ', '
        throw "No OCR engine for language '$Language'. Available: $avail"
    }

    $result = Invoke-WinRtAwait ($engine.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])

    $rows = New-Object System.Collections.ArrayList
    $offsetX = [int]$offsetX; $offsetY = [int]$offsetY
    foreach ($line in $result.Lines) {
        $wordList = New-Object System.Collections.Generic.List[string]
        $x = 0; $y = 0; $w2 = 0; $h2 = 0
        $words = @($line.Words)
        if ($words.Count -gt 0) {
            foreach ($word in $words) { [void]$wordList.Add([string]$word.Text) }
            $r = $words[0].BoundingRect
            $rx = [double](@($r.X)[0]); $ry = [double](@($r.Y)[0])
            $rw = [double](@($r.Width)[0]); $rh = [double](@($r.Height)[0])
            $x = [int]($offsetX + $rx); $y = [int]($offsetY + $ry)
            $w2 = [int]$rw; $h2 = [int]$rh
        }
        [void]$rows.Add([pscustomobject]@{
            Text   = [string]$line.Text
            Words  = $wordList.ToArray()
            X      = $x
            Y      = $y
            Width  = $w2
            Height = $h2
        })
    }
    if ($AsText) { return ((($rows | ForEach-Object { $_.Text }) -join "`n")) }
    return $rows.ToArray()
}

# ---------------------------------------------------------------------------
# Act: pointer
# ---------------------------------------------------------------------------

function Set-ScreenCursor {
    <#
    .SYNOPSIS  Move the pointer to absolute screen pixels.
    #>
    [CmdletBinding()]
    param([Parameter(Mandatory)][int]$X, [Parameter(Mandatory)][int]$Y)
    [ScreenOps.Native]::MoveTo($X, $Y)
    Start-Sleep -Milliseconds 30
    return (Get-ScreenCursor)
}

function Invoke-ScreenClick {
    <#
    .SYNOPSIS  Click at coordinates, a control index, or a control name.
    .EXAMPLE   Invoke-ScreenClick -X 200 -Y 300
    .EXAMPLE   Invoke-ScreenClick -Name 'Sign in' -Window 'Edge'
    .EXAMPLE   Invoke-ScreenClick -Index 12 -Window 'Notepad' -Button Right
    #>
    [CmdletBinding(DefaultParameterSetName = 'Point')]
    param(
        [Parameter(ParameterSetName = 'Point', Mandatory)][int]$X,
        [Parameter(ParameterSetName = 'Point', Mandatory)][int]$Y,
        [Parameter(ParameterSetName = 'Index', Mandatory)][int]$Index,
        [Parameter(ParameterSetName = 'Name', Mandatory)][string]$Name,
        [string]$Window,
        $Hwnd,
        [ValidateSet('Left','Right','Middle')][string]$Button = 'Left',
        [int]$Count = 1,
        [int]$DelayMs = 120,
        [switch]$Exact,
        [switch]$NoInvoke
    )
    $btn = switch ($Button) { 'Right' { 2 } 'Middle' { 3 } default { 1 } }

    if ($PSCmdlet.ParameterSetName -eq 'Name') {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
        if (-not $NoInvoke -and $btn -eq 1 -and $Count -eq 1) {
            $how = ''
            if ([ScreenOps.Ui]::InvokeByName($info.Handle, $Name, [bool]$Exact, [ref]$how)) {
                return [pscustomobject]@{ Action = 'click'; Target = "name:$Name"; Method = $how; Window = $info.HandleHex }
            }
        }
        $hits = @(Get-ScreenControl -Hwnd $info.Handle -Name $Name -Exact:$Exact -Max 4000)
        if ($hits.Count -eq 0) { throw "No control named '$Name' in window $($info.HandleHex)" }
        $t = $hits[0]
        $cx = [int]($t.X + $t.Width / 2); $cy = [int]($t.Y + $t.Height / 2)
        [ScreenOps.Native]::ClickAt($cx, $cy, $btn, $Count, $DelayMs)
        return [pscustomobject]@{ Action = 'click'; Target = "name:$Name"; Method = 'point'; X = $cx; Y = $cy; Window = $info.HandleHex }
    }

    if ($PSCmdlet.ParameterSetName -eq 'Index') {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
        $nodes = [ScreenOps.Ui]::Tree($info.Handle, 4000, $true)
        $t = $nodes | Where-Object { $_.Index -eq $Index } | Select-Object -First 1
        if (-not $t) { throw "No control with index $Index in window $($info.HandleHex)" }
        $cx = [int]($t.X + $t.Width / 2); $cy = [int]($t.Y + $t.Height / 2)
        [ScreenOps.Native]::ClickAt($cx, $cy, $btn, $Count, $DelayMs)
        return [pscustomobject]@{ Action = 'click'; Target = "index:$Index"; Control = $t.ControlType; Name = $t.Name; Method = 'point'; X = $cx; Y = $cy; Window = $info.HandleHex }
    }

    [ScreenOps.Native]::ClickAt($X, $Y, $btn, $Count, $DelayMs)
    return [pscustomobject]@{ Action = 'click'; Target = 'point'; X = $X; Y = $Y; Button = $Button; Count = $Count }
}

function Invoke-ScreenDrag {
    <#
    .SYNOPSIS  Drag from one point to another with intermediate steps.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][int]$FromX,
        [Parameter(Mandatory)][int]$FromY,
        [Parameter(Mandatory)][int]$ToX,
        [Parameter(Mandatory)][int]$ToY,
        [int]$Steps = 15,
        [int]$StepMs = 12
    )
    [ScreenOps.Native]::Drag($FromX, $FromY, $ToX, $ToY, $Steps, $StepMs)
    return [pscustomobject]@{ Action = 'drag'; From = "$FromX,$FromY"; To = "$ToX,$ToY" }
}

function Invoke-ScreenScroll {
    <#
    .SYNOPSIS  Scroll at a point. Positive notches scroll down / right.
    .EXAMPLE   Invoke-ScreenScroll -X 600 -Y 500 -Notches 3
    #>
    [CmdletBinding()]
    param(
        [int]$X = -1,
        [int]$Y = -1,
        [int]$Notches = 3,
        [switch]$Horizontal
    )
    [ScreenOps.Native]::ScrollAt($X, $Y, $Notches, [bool]$Horizontal)
    return [pscustomobject]@{ Action = 'scroll'; Notches = $Notches; Horizontal = [bool]$Horizontal }
}

# ---------------------------------------------------------------------------
# Act: keyboard
# ---------------------------------------------------------------------------

function Send-ScreenText {
    <#
    .SYNOPSIS  Type text into the focused control. Unicode-safe (Chinese, symbols).
    .EXAMPLE   Send-ScreenText -Text 'hello 世界'
    .EXAMPLE   Send-ScreenText -Window 'Notepad' -ClickAt 900,400 -Text 'first line'
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory, ValueFromPipeline)][string]$Text,
        [string]$Window,
        $Hwnd,
        [int[]]$ClickAt,
        [int]$DelayMs = 0,
        [int]$SettleMs = 150
    )
    if ($Window -or $Hwnd) {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
        [void][ScreenOps.Native]::Focus($info.Handle)
        Start-Sleep -Milliseconds $SettleMs
    }
    if ($ClickAt -and $ClickAt.Count -eq 2) {
        [ScreenOps.Native]::ClickAt([int]$ClickAt[0], [int]$ClickAt[1], 1, 1, 80)
        Start-Sleep -Milliseconds 150
    }
    [ScreenOps.Native]::SendUnicodeText($Text, $DelayMs)
    return [pscustomobject]@{ Action = 'type'; Length = $Text.Length }
}

function Send-ScreenKey {
    <#
    .SYNOPSIS  Send a key chord such as 'ctrl+s', 'alt+tab', 'enter', 'f5'.
    .EXAMPLE   Send-ScreenKey -Chord 'ctrl+shift+esc'
    .EXAMPLE   Send-ScreenKey -Chord 'enter'
    .EXAMPLE   Send-ScreenKey -Chord 'ctrl+a' -Window 'Notepad'
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory, ValueFromPipeline)][string]$Chord,
        [string]$Window,
        $Hwnd,
        [int]$HoldMs = 30
    )
    if ($Window -or $Hwnd) {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
        [void][ScreenOps.Native]::Focus($info.Handle)
        Start-Sleep -Milliseconds 150
    }
    $tokens = $Chord -split '\+'
    $vks = @()
    foreach ($t in $tokens) { if ($t.Trim()) { $vks += (ConvertTo-ScreenVk -Token $t) } }
    if ($vks.Count -eq 0) { throw "Empty chord: '$Chord'" }
    foreach ($vk in $vks) { [ScreenOps.Native]::KeyDown([uint16]$vk) }
    Start-Sleep -Milliseconds $HoldMs
    for ($i = $vks.Count - 1; $i -ge 0; $i--) { [ScreenOps.Native]::KeyUp([uint16]$vks[$i]) }
    return [pscustomobject]@{ Action = 'key'; Chord = $Chord; Vks = $vks }
}

# ---------------------------------------------------------------------------
# Act: window management
# ---------------------------------------------------------------------------

function Set-ScreenWindowState {
    <#
    .SYNOPSIS  Focus, minimize, maximize, restore, or close a window.
    #>
    [CmdletBinding()]
    param(
        [string]$Window,
        $Hwnd,
        [Parameter(Mandatory)][ValidateSet('Focus','Minimize','Maximize','Restore','Close')][string]$State
    )
    $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
    switch ($State) {
        'Focus'    { [void][ScreenOps.Native]::Focus($info.Handle) }
        'Minimize' { [void][ScreenOps.Native]::Minimize($info.Handle) }
        'Maximize' { [void][ScreenOps.Native]::Maximize($info.Handle) }
        'Restore'  { [void][ScreenOps.Native]::Restore($info.Handle) }
        'Close'    { [void][ScreenOps.Native]::CloseWindow($info.Handle) }
    }
    Start-Sleep -Milliseconds 120
    return [pscustomobject]@{ Action = $State; Window = $info.HandleHex; Title = $info.Title }
}

function Move-ScreenWindow {
    <#
    .SYNOPSIS  Move and optionally resize a window.
    #>
    [CmdletBinding()]
    param(
        [string]$Window,
        $Hwnd,
        [Parameter(Mandatory)][int]$X,
        [Parameter(Mandatory)][int]$Y,
        [int]$Width = 0,
        [int]$Height = 0
    )
    $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
    [void][ScreenOps.Native]::SetWindowPos2($info.Handle, $X, $Y, $Width, $Height)
    Start-Sleep -Milliseconds 100
    return (Get-ScreenWindow -IncludeMinimized | Where-Object { $_.Handle -eq $info.Handle } | Select-Object -First 1)
}

# ---------------------------------------------------------------------------
# Act: set value on a control
# ---------------------------------------------------------------------------

function Set-ScreenValue {
    <#
    .SYNOPSIS  Set a UIA ValuePattern control's text directly (no keystrokes).
    .EXAMPLE   Set-ScreenValue -Window 'Edge' -Name 'Address and search bar' -Value 'https://example.com'
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$Value,
        [string]$Window,
        $Hwnd,
        [switch]$Exact
    )
    $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
    $status = [ScreenOps.Ui]::SetValueByName($info.Handle, $Name, $Value, [bool]$Exact)
    if ($status -ne 'ok') {
        switch ($status) {
            'not-found'        { throw "No control named '$Name' in window $($info.HandleHex)" }
            'no-value-pattern' { throw "Control '$Name' does not expose a ValuePattern; focus it and use Send-ScreenText instead" }
            default            { throw "Could not set value on '$Name': $status" }
        }
    }
    return [pscustomobject]@{ Action = 'set-value'; Name = $Name; Value = $Value; Window = $info.HandleHex }
}

# ---------------------------------------------------------------------------
# Wait
# ---------------------------------------------------------------------------

function Wait-ScreenWindow {
    <#
    .SYNOPSIS  Block until a window title appears (or disappears with -Gone).
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Title,
        [int]$TimeoutSeconds = 30,
        [int]$IntervalMs = 250,
        [switch]$Gone
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        $hit = @(Get-ScreenWindow -Title $Title -IncludeHidden -IncludeMinimized)
        if ($Gone) { if ($hit.Count -eq 0) { return $true } }
        else { if ($hit.Count -gt 0) { return $hit[0] } }
        Start-Sleep -Milliseconds $IntervalMs
    } while ((Get-Date) -lt $deadline)
    if ($Gone) { throw "Window matching '$Title' still present after ${TimeoutSeconds}s" }
    throw "Window matching '$Title' did not appear within ${TimeoutSeconds}s"
}

function Wait-ScreenText {
    <#
    .SYNOPSIS  Block until OCR sees the given text (or it disappears with -Gone).
    .EXAMPLE   Wait-ScreenText -Text 'Installation complete' -TimeoutSeconds 600
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Text,
        [string]$Window,
        $Hwnd,
        [int[]]$Region,
        [int]$TimeoutSeconds = 60,
        [int]$IntervalMs = 1000,
        [switch]$Gone,
        [switch]$CaseSensitive
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        try {
            $lines = @(Get-ScreenOcr -Window $Window -Hwnd $Hwnd -Region $Region)
            $hay = ($lines | ForEach-Object { $_.Text }) -join "`n"
            $cmp = if ($CaseSensitive) { [StringComparison]::Ordinal } else { [StringComparison]::OrdinalIgnoreCase }
            $found = $hay.IndexOf($Text, $cmp) -ge 0
            if ($Gone) { if (-not $found) { return $true } }
            else { if ($found) { return $true } }
        }
        catch { }
        Start-Sleep -Milliseconds $IntervalMs
    } while ((Get-Date) -lt $deadline)
    if ($Gone) { throw "Text '$Text' still visible after ${TimeoutSeconds}s" }
    throw "Text '$Text' not seen within ${TimeoutSeconds}s"
}

# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------

function Test-ScreenOps {
    <#
    .SYNOPSIS  Self-check every capability layer and report pass/fail.
    #>
    [CmdletBinding()]
    param([switch]$Quiet)
    $rows = @()
    function Add-Row($name, $ok, $detail) {
        $script:doctorRows += [pscustomobject]@{ Check = $name; Result = $(if ($ok) { 'PASS' } else { 'FAIL' }); Detail = $detail }
    }
    $script:doctorRows = @()

    $psv = $PSVersionTable.PSVersion.ToString()
    Add-Row 'PowerShell' ($PSVersionTable.PSVersion.Major -ge 5) "v$psv ($($PSVersionTable.PSEdition))"
    Add-Row 'Native layer' ('ScreenOps.Native' -as [type] -ne $null) 'C# P/Invoke loaded'
    Add-Row 'UIAutomation' ('ScreenOps.Ui' -as [type] -ne $null) 'control tree + patterns'

    try { $vs = [ScreenOps.Native]::GetVirtualScreen(); Add-Row 'Capture' $true "virtual screen $($vs[2])x$($vs[3])" }
    catch { Add-Row 'Capture' $false $_.Exception.Message }

    try { $bmp = [ScreenOps.Native]::CaptureScreen(0, 0, 64, 64); $bmp.Dispose(); Add-Row 'GDIScreen' $true 'bitmap ok' }
    catch { Add-Row 'GDIScreen' $false $_.Exception.Message }

    try { $w = @([ScreenOps.Native]::ListWindows($false)); Add-Row 'EnumWindows' ($w.Count -gt 0) "$($w.Count) visible windows" }
    catch { Add-Row 'EnumWindows' $false $_.Exception.Message }

    try { [ScreenOps.Native]::MoveTo(0, 0); $p = [ScreenOps.Native]::GetCursor(); Add-Row 'Pointer' $true "cursor $($p[0]),$($p[1])" }
    catch { Add-Row 'Pointer' $false $_.Exception.Message }

    try {
        $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
        $langs = ([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag }) -join ','
        Add-Row 'OCR' ([bool]$langs) "languages: $langs"
    }
    catch { Add-Row 'OCR' $false $_.Exception.Message }

    try { $n = [ScreenOps.Ui]::Tree([ScreenOps.Native]::GetForeground(), 20, $true); Add-Row 'UITree' ($n.Length -gt 0) "$($n.Length) nodes in foreground" }
    catch { Add-Row 'UITree' $false $_.Exception.Message }

    if ($Quiet) { return ($script:doctorRows | Where-Object { $_.Result -eq 'FAIL' }).Count -eq 0 }
    return $script:doctorRows
}

Export-ModuleMember -Function @(
    'Get-ScreenShot','Get-ScreenWindow','Get-ScreenControl','Get-ScreenCursor',
    'Get-ScreenOcr','Wait-ScreenWindow','Wait-ScreenText',
    'Set-ScreenCursor','Invoke-ScreenClick','Invoke-ScreenDrag','Invoke-ScreenScroll',
    'Send-ScreenText','Send-ScreenKey','Set-ScreenValue',
    'Set-ScreenWindowState','Move-ScreenWindow','Test-ScreenOps'
)
