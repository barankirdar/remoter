using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

internal static class ExplorerCapture
{
    [StructLayout(LayoutKind.Sequential)]
    private struct Bounds
    {
        public int Left, Top, Right, Bottom;
    }

    [DllImport("user32.dll")]
    private static extern bool GetWindowRect(IntPtr hwnd, out Bounds bounds);
    [DllImport("user32.dll")]
    private static extern bool PrintWindow(IntPtr hwnd, IntPtr dc, uint flags);
    [DllImport("user32.dll")]
    private static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")]
    private static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")]
    private static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
    [DllImport("user32.dll")]
    private static extern bool CloseDesktop(IntPtr desktop);

    internal static int Run(string project, string output, string errorFile)
    {
        try
        {
            IntPtr desktop = OpenInputDesktop(0, false, 1);
            if (desktop == IntPtr.Zero)
                throw new InvalidOperationException("Windows masaüstü erişilemiyor. Ev laptopunda oturum açık ve kilitsiz olmalı.");
            CloseDesktop(desktop);

            string folder = Path.GetFullPath(project);
            if (!Directory.Exists(folder)) throw new DirectoryNotFoundException(folder);
            var shellType = Type.GetTypeFromProgID("Shell.Application", true);
            dynamic shell = Activator.CreateInstance(shellType);
            try
            {
                var existing = new HashSet<IntPtr>(FindWindows(shell, null));
                using (Process.Start("explorer.exe", "/n,\"" + folder + "\"")) { }
                var deadline = Stopwatch.StartNew();
                while (deadline.Elapsed < TimeSpan.FromSeconds(12))
                {
                    foreach (IntPtr window in FindWindows(shell, folder))
                    {
                        if (existing.Contains(window) || !IsWindowVisible(window) || IsIconic(window)) continue;
                        Thread.Sleep(500);
                        if (!FindWindows(shell, folder).Contains(window)) continue;
                        SaveWindow(window, output);
                        return 0;
                    }
                    Thread.Sleep(250);
                }
                throw new InvalidOperationException("Proje klasörü için yeni bir Dosya Gezgini penceresi bulunamadı.");
            }
            finally
            {
                Marshal.FinalReleaseComObject(shell);
            }
        }
        catch (Exception error)
        {
            File.WriteAllText(errorFile, error.Message);
            return 1;
        }
    }

    private static List<IntPtr> FindWindows(dynamic shell, string folder)
    {
        var matches = new List<IntPtr>();
        dynamic windows = shell.Windows();
        try
        {
            int count = windows.Count;
            for (int index = 0; index < count; index++)
            {
                object item = windows.Item(index);
                if (item == null) continue;
                try
                {
                    dynamic window = item;
                    if (!string.Equals(Path.GetFileName((string)window.FullName), "explorer.exe",
                        StringComparison.OrdinalIgnoreCase)) continue;
                    Uri url;
                    if (folder != null && (!Uri.TryCreate((string)window.LocationURL, UriKind.Absolute, out url) ||
                        !url.IsFile || !string.Equals(url.LocalPath.TrimEnd('\\'), folder.TrimEnd('\\'),
                            StringComparison.OrdinalIgnoreCase))) continue;
                    matches.Add(new IntPtr(Convert.ToInt64(window.HWND)));
                }
                catch (COMException) { }
                finally
                {
                    if (Marshal.IsComObject(item)) Marshal.ReleaseComObject(item);
                }
            }
        }
        finally
        {
            Marshal.FinalReleaseComObject(windows);
        }
        return matches;
    }

    private static void SaveWindow(IntPtr window, string output)
    {
        Bounds bounds;
        if (!GetWindowRect(window, out bounds))
            throw new InvalidOperationException("Pencere boyutu okunamadı.");
        int width = bounds.Right - bounds.Left;
        int height = bounds.Bottom - bounds.Top;
        if (width < 1 || height < 1) throw new InvalidOperationException("Pencere boyutu geçersiz.");
        using (var bitmap = new Bitmap(width, height, PixelFormat.Format24bppRgb))
        {
            using (var graphics = Graphics.FromImage(bitmap))
            {
                IntPtr dc = graphics.GetHdc();
                try
                {
                    if (!PrintWindow(window, dc, 2))
                        throw new InvalidOperationException("Windows pencereyi yakalayamadı.");
                }
                finally
                {
                    graphics.ReleaseHdc(dc);
                }
            }
            var first = bitmap.GetPixel(0, 0);
            for (int y = 0; y < height; y += Math.Max(1, height / 32))
                for (int x = 0; x < width; x += Math.Max(1, width / 32))
                    if (bitmap.GetPixel(x, y) != first)
                    {
                        bitmap.Save(output, ImageFormat.Png);
                        return;
                    }
            throw new InvalidOperationException("Windows boş bir pencere görüntüsü döndürdü.");
        }
    }
}
