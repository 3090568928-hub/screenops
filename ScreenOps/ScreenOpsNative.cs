using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.IO;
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

        public static Bitmap RenderGrid(Bitmap src, int originX, int originY, int maxWidth, int gridStep, int minorStep)
        {
            int sw = src.Width;
            int sh = src.Height;
            double scale = (maxWidth > 0 && sw > maxWidth) ? ((double)maxWidth / (double)sw) : 1.0;
            int iw = Math.Max(1, (int)Math.Round(sw * scale));
            int ih = Math.Max(1, (int)Math.Round(sh * scale));

            var dst = new Bitmap(iw, ih, PixelFormat.Format32bppArgb);
            using (var g = Graphics.FromImage(dst))
            {
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;
                g.DrawImage(src, 0, 0, iw, ih);

                if (minorStep > 0 && minorStep < gridStep)
                {
                    using (var minorPen = new Pen(Color.FromArgb(65, 0, 185, 255), 1f))
                    {
                        for (int px = minorStep; px < sw; px += minorStep)
                        {
                            if (gridStep > 0 && (px % gridStep) == 0) continue;
                            int ix = (int)Math.Round(px * scale);
                            g.DrawLine(minorPen, ix, 0, ix, ih);
                        }
                        for (int py = minorStep; py < sh; py += minorStep)
                        {
                            if (gridStep > 0 && (py % gridStep) == 0) continue;
                            int iy = (int)Math.Round(py * scale);
                            g.DrawLine(minorPen, 0, iy, iw, iy);
                        }
                    }
                }

                if (gridStep > 0)
                {
                    Font font;
                    try { font = new Font("Consolas", 9.0f, FontStyle.Bold); }
                    catch { font = new Font(FontFamily.GenericMonospace, 9.0f, FontStyle.Bold); }

                    using (font)
                    using (var majorPen = new Pen(Color.FromArgb(145, 255, 75, 35), 1f))
                    using (var tickPen = new Pen(Color.FromArgb(210, 255, 235, 130), 1.5f))
                    using (var bgBrush = new SolidBrush(Color.FromArgb(185, 16, 16, 20)))
                    using (var edgeBrush = new SolidBrush(Color.FromArgb(255, 255, 235, 130)))
                    using (var interBrush = new SolidBrush(Color.FromArgb(245, 255, 255, 255)))
                    {
                        for (int px = gridStep; px < sw; px += gridStep)
                        {
                            int ix = (int)Math.Round(px * scale);
                            g.DrawLine(majorPen, ix, 0, ix, ih);
                        }
                        for (int py = gridStep; py < sh; py += gridStep)
                        {
                            int iy = (int)Math.Round(py * scale);
                            g.DrawLine(majorPen, 0, iy, iw, iy);
                        }

                        // Top-left origin badge
                        DrawGridBadge(g, string.Format("{0},{1}", originX, originY), 2f, 2f, font, bgBrush, edgeBrush, iw, ih);

                        // Top edge X labels
                        int lastTopX = -1000;
                        for (int px = gridStep; px < sw; px += gridStep)
                        {
                            int ix = (int)Math.Round(px * scale);
                            if (ix - lastTopX < 42) continue;
                            string label = (originX + px).ToString();
                            DrawGridBadge(g, label, ix + 2f, 2f, font, bgBrush, edgeBrush, iw, ih);
                            lastTopX = ix;
                        }

                        // Left edge Y labels
                        int lastLeftY = -1000;
                        for (int py = gridStep; py < sh; py += gridStep)
                        {
                            int iy = (int)Math.Round(py * scale);
                            if (iy - lastLeftY < 24) continue;
                            string label = (originY + py).ToString();
                            DrawGridBadge(g, label, 2f, iy + 2f, font, bgBrush, edgeBrush, iw, ih);
                            lastLeftY = iy;
                        }

                        // Major intersection crosshairs and coordinate tags
                        int stride = (gridStep * scale >= 95.0) ? 1 : 2;
                        int yi = 0;
                        for (int py = gridStep; py < sh; py += gridStep)
                        {
                            yi++;
                            int iy = (int)Math.Round(py * scale);
                            int xi = 0;
                            for (int px = gridStep; px < sw; px += gridStep)
                            {
                                xi++;
                                int ix = (int)Math.Round(px * scale);
                                g.DrawLine(tickPen, ix - 5, iy, ix + 5, iy);
                                g.DrawLine(tickPen, ix, iy - 5, ix, iy + 5);
                                if (((xi % stride) == 0) && ((yi % stride) == 0))
                                {
                                    string tag = string.Format("{0},{1}", originX + px, originY + py);
                                    DrawGridBadge(g, tag, ix + 4f, iy + 3f, font, bgBrush, interBrush, iw, ih);
                                }
                            }
                        }
                    }
                }
            }
            return dst;
        }

        static void DrawGridBadge(Graphics g, string text, float x, float y, Font font, Brush bg, Brush fg, int maxW, int maxH)
        {
            var sz = g.MeasureString(text, font);
            float bw = sz.Width + 2f;
            float bh = sz.Height;
            if (x + bw > maxW) x = Math.Max(0f, maxW - bw - 1f);
            if (y + bh > maxH) y = Math.Max(0f, maxH - bh - 1f);
            g.FillRectangle(bg, x, y, bw, bh);
            g.DrawString(text, font, fg, x + 1f, y);
        }

        public static void ScrollAt(int x, int y, int notches, bool horizontal)
        {
            ScrollAt(x, y, notches, horizontal, (x >= 0 && y >= 0));
        }

        public static void ScrollAt(int x, int y, int notches, bool horizontal, bool moveFirst)
        {
            if (moveFirst) { SetCursorPos(x, y); Thread.Sleep(30); }
            uint flag = horizontal ? MOUSEEVENTF_HWHEEL : MOUSEEVENTF_WHEEL;
            uint data = unchecked((uint)(notches * 120));
            Send(new INPUT[] { Mouse(flag, 0, 0, data) });
        }

        public static void Drag(int x1, int y1, int x2, int y2, int steps, int stepMs)
        {
            Drag(x1, y1, x2, y2, 1, steps, stepMs);
        }

        public static void Drag(int x1, int y1, int x2, int y2, int button, int steps, int stepMs)
        {
            if (steps < 1) steps = 1;
            if (stepMs < 0) stepMs = 0;
            uint down, up;
            if (button == 2) { down = 0x0008; up = 0x0010; }      // right
            else if (button == 3) { down = 0x0020; up = 0x0040; } // middle
            else { down = 0x0002; up = 0x0004; }                  // left
            SetCursorPos(x1, y1);
            Thread.Sleep(30);
            Send(new INPUT[] { Mouse(down, 0, 0, 0) });
            try
            {
                Thread.Sleep(30);
                for (int i = 1; i <= steps; i++)
                {
                    int cx = x1 + (int)Math.Round((x2 - x1) * ((double)i / (double)steps));
                    int cy = y1 + (int)Math.Round((y2 - y1) * ((double)i / (double)steps));
                    SetCursorPos(cx, cy);
                    if (stepMs > 0) Thread.Sleep(stepMs);
                }
                Thread.Sleep(30);
            }
            finally
            {
                Send(new INPUT[] { Mouse(up, 0, 0, 0) });
            }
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

        public static void SaveBitmap(Bitmap bmp, string path, string format, int quality)
        {
            string fmt = string.IsNullOrEmpty(format) ? "png" : format.ToLowerInvariant();
            if (fmt == "jpg" || fmt == "jpeg")
            {
                ImageCodecInfo jpegEnc = null;
                foreach (var c in ImageCodecInfo.GetImageEncoders())
                {
                    if (c.MimeType == "image/jpeg") { jpegEnc = c; break; }
                }
                if (jpegEnc != null)
                {
                    if (quality < 1) quality = 1;
                    if (quality > 100) quality = 100;
                    using (var ep = new EncoderParameters(1))
                    {
                        ep.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, (long)quality);
                        bmp.Save(path, jpegEnc, ep);
                    }
                }
                else
                {
                    bmp.Save(path, ImageFormat.Jpeg);
                }
            }
            else
            {
                bmp.Save(path, ImageFormat.Png);
            }
        }

        public static byte[] BitmapToPngBytes(Bitmap bmp)
        {
            using (var ms = new MemoryStream())
            {
                bmp.Save(ms, ImageFormat.Png);
                return ms.ToArray();
            }
        }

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
