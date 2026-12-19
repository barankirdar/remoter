using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Threading;
using System.Windows.Forms;

internal sealed class RemoterGui : Form
{
    private readonly string root = AppDomain.CurrentDomain.BaseDirectory;
    private readonly long startedAtMs = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
    private readonly Label status = new Label();
    private readonly Label lastCheck = new Label();
    private readonly Button start = new Button();
    private readonly Button stop = new Button();
    private readonly NumericUpDown interval = new NumericUpDown();
    private readonly TextBox output = new TextBox();
    private readonly StringBuilder startupOutput = new StringBuilder();
    private Process worker;
    private Process goalWorker;
    private readonly TextBox goal = new TextBox();
    private readonly Button runGoal = new Button();
    private readonly Button cancelGoal = new Button();
    private string stopFile;
    private bool closeAfterStop;
    private bool stopping;
    private bool ready;

    private string PollSettingsPath
    {
        get { return Path.Combine(root, ".remoter-local", "poll-seconds.txt"); }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length == 4 && args[0] == "--capture-explorer")
            return ExplorerCapture.Run(args[1], args[2], args[3]);
        bool first;
        using (var instance = new Mutex(true, "Local\\Remoter-GUI", out first))
        {
            if (!first)
            {
                MessageBox.Show("Remoter zaten açık.", "Remoter");
                return 1;
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new RemoterGui());
        }
        return 0;
    }

    private RemoterGui()
    {
        Text = "Remoter v1.1";
        ClientSize = new Size(510, 435);
        MinimumSize = new Size(510, 465);
        StartPosition = FormStartPosition.CenterScreen;
        Font = new Font("Segoe UI", 10);
        status.SetBounds(16, 15, 430, 25);
        status.Text = "Durum: Kapalı";
        lastCheck.SetBounds(16, 43, 430, 25);
        lastCheck.Text = "Son Gmail kontrolü: —";
        var intervalLabel = new Label { Text = "Kontrol aralığı (sn)" };
        intervalLabel.SetBounds(16, 70, 148, 25);
        interval.SetBounds(166, 69, 70, 25);
        interval.Minimum = 1;
        interval.Maximum = 3600;
        interval.Value = ReadInterval();
        var saveInterval = new Button { Text = "Aralığı güncelle" };
        saveInterval.SetBounds(245, 66, 145, 31);
        saveInterval.Click += (sender, args) => SaveInterval();
        start.Text = "Başlat";
        start.SetBounds(16, 102, 100, 33);
        start.Click += (sender, args) => StartWorker();
        stop.Text = "Durdur";
        stop.SetBounds(124, 102, 100, 33);
        stop.Enabled = false;
        stop.Click += (sender, args) => StopWorker();
        var goalLabel = new Label { Text = "Screenshot goal (one request per line)" };
        goalLabel.SetBounds(16, 144, 462, 24);
        goal.SetBounds(16, 170, 478, 58);
        goal.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right;
        goal.Multiline = true;
        goal.MaxLength = 2048;
        goal.Text = "Take a screenshot of the project folder";
        runGoal.Text = "Run goal";
        runGoal.SetBounds(16, 234, 100, 33);
        runGoal.Click += (sender, args) => StartGoal();
        cancelGoal.Text = "Cancel goal";
        cancelGoal.SetBounds(124, 234, 110, 33);
        cancelGoal.Enabled = false;
        cancelGoal.Click += (sender, args) => CancelGoal();
        Controls.AddRange(new Control[] { goalLabel, goal, runGoal, cancelGoal });
        output.SetBounds(16, 277, 478, 142);
        output.Anchor = AnchorStyles.Top | AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right;
        output.Multiline = true;
        output.ReadOnly = true;
        output.ScrollBars = ScrollBars.Vertical;
        Controls.AddRange(new Control[] { status, lastCheck, intervalLabel, interval, saveInterval, start, stop, output });
        FormClosing += (sender, args) =>
        {
            if (worker == null && goalWorker == null) return;
            args.Cancel = true;
            closeAfterStop = true;
            if (worker != null) StopWorker();
            CancelGoal();
        };
    }

    private void StartGoal()
    {
        if (string.IsNullOrWhiteSpace(goal.Text) || goalWorker != null) return;
        var script = Path.Combine(root, "src", "goal.mjs");
        var bundledNode = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
            @".cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe");
        var info = new ProcessStartInfo(File.Exists(bundledNode) ? bundledNode : "node.exe",
            "\"" + script + "\" .");
        info.WorkingDirectory = root;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardInput = true;
        info.RedirectStandardOutput = true;
        info.RedirectStandardError = true;
        info.StandardOutputEncoding = Encoding.UTF8;
        info.StandardErrorEncoding = Encoding.UTF8;
        info.EnvironmentVariables["REMOTER_GOAL"] = goal.Text;
        info.EnvironmentVariables["REMOTER_GUI_EXE"] = Application.ExecutablePath;
        var process = new Process { StartInfo = info, EnableRaisingEvents = true };
        process.OutputDataReceived += (sender, args) => ReceiveGoal(args.Data);
        process.ErrorDataReceived += (sender, args) => ReceiveGoal(args.Data);
        process.Exited += (sender, args) =>
        {
            process.WaitForExit();
            BeginInvoke((Action)(() =>
            {
                process.Dispose();
                goalWorker = null;
                runGoal.Enabled = true;
                cancelGoal.Enabled = false;
                if (closeAfterStop && worker == null) Close();
            }));
        };
        try
        {
            process.Start();
            goalWorker = process;
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            runGoal.Enabled = false;
            cancelGoal.Enabled = true;
        }
        catch (Exception error)
        {
            process.Dispose();
            goalWorker = null;
            Append(error.Message);
        }
    }

    private void ReceiveGoal(string line)
    {
        if (line != null) BeginInvoke((Action)(() => Append(line)));
    }

    private void CancelGoal()
    {
        if (goalWorker == null || !cancelGoal.Enabled) return;
        cancelGoal.Enabled = false;
        try { goalWorker.StandardInput.WriteLine("cancel"); }
        catch (IOException) { }
    }

    private int ReadInterval()
    {
        try
        {
            int seconds;
            if (int.TryParse(File.ReadAllText(PollSettingsPath), out seconds) && seconds >= 1 && seconds <= 3600)
                return seconds;
        }
        catch (IOException) { }
        return 5;
    }

    private void SaveInterval()
    {
        try
        {
            File.WriteAllText(PollSettingsPath, interval.Value.ToString("0", System.Globalization.CultureInfo.InvariantCulture));
            if (ready) Append("Kontrol aralığı güncellendi: " + interval.Value + " sn.");
        }
        catch (IOException error)
        {
            MessageBox.Show(error.Message, "Remoter");
        }
    }

    private void StartWorker()
    {
        var config = Path.Combine(root, ".remoter-local");
        var script = Path.Combine(root, "Start-Remoter.ps1");
        if (!File.Exists(script) || !Directory.Exists(config))
        {
            status.Text = "Durum: Kurulum klasörü eksik";
            return;
        }
        output.Clear();
        startupOutput.Clear();
        ready = false;
        lastCheck.Text = "Son Gmail kontrolü: —";
        stopFile = Path.Combine(config, "stop-" + Guid.NewGuid().ToString("N") + ".flag");
        var info = new ProcessStartInfo("powershell.exe",
            "-NoProfile -File \"" + script + "\" -Project . -Config .\\.remoter-local");
        info.WorkingDirectory = root;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardOutput = true;
        info.RedirectStandardError = true;
        info.StandardOutputEncoding = Encoding.UTF8;
        info.StandardErrorEncoding = Encoding.UTF8;
        info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        info.EnvironmentVariables["REMOTER_STOP_FILE"] = stopFile;
        info.EnvironmentVariables["REMOTER_GUI_EXE"] = Application.ExecutablePath;
        info.EnvironmentVariables["REMOTER_STARTED_AT_MS"] =
            startedAtMs.ToString(System.Globalization.CultureInfo.InvariantCulture);
        var process = new Process { StartInfo = info, EnableRaisingEvents = true };
        process.OutputDataReceived += (sender, args) => Receive(args.Data);
        process.ErrorDataReceived += (sender, args) => Receive(args.Data);
        process.Exited += (sender, args) => BeginInvoke((Action)(() => WorkerExited(process)));
        try
        {
            process.Start();
            worker = process;
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            start.Enabled = false;
            stop.Enabled = true;
            status.Text = "Durum: Başlatılıyor";
        }
        catch (Exception error)
        {
            process.Dispose();
            status.Text = "Durum: Başlatılamadı";
            Append(error.Message);
        }
    }

    private void Receive(string line)
    {
        if (line == null) return;
        BeginInvoke((Action)(() =>
        {
            if (!ready)
            {
                if (line == "baratonremoteev@gmail.com görev bekliyor.")
                {
                    ready = true;
                    Append(line);
                }
                else if (startupOutput.Length < 16000)
                {
                    startupOutput.AppendLine(line);
                }
                return;
            }
            if (line.StartsWith("REMOTER_CHECK ", StringComparison.Ordinal))
            {
                lastCheck.Text = "Son Gmail kontrolü: " + line.Substring("REMOTER_CHECK ".Length);
                if (!stopping) status.Text = "Durum: Gmail izleniyor";
            }
            else if (line == "REMOTER_BUSY")
            {
                if (!stopping) status.Text = "Durum: Codex görevi çalışıyor";
            }
            else if (line == "REMOTER_SENT")
            {
                Append("E-posta yanıtı gönderildi.");
                if (!stopping) status.Text = "Durum: Gmail izleniyor";
            }
            else if (line.StartsWith("REMOTER_APPROVAL ", StringComparison.Ordinal))
            {
                string message = line.Substring("REMOTER_APPROVAL ".Length);
                if (!stopping) status.Text = message.StartsWith("Waiting ")
                    ? "Durum: E-posta onayı bekleniyor" : "Durum: Codex görevi çalışıyor";
                Append(message);
            }
            else if (line.StartsWith("Gmail kuyruğu hatası:", StringComparison.Ordinal))
            {
                status.Text = "Durum: Gmail hatası";
                Append(line);
            }
            else
            {
                Append(line);
            }
        }));
    }

    private void Append(string line)
    {
        if (output.TextLength > 16000) output.Clear();
        output.AppendText(line + Environment.NewLine);
    }

    private void StopWorker()
    {
        if (stopping) return;
        try
        {
            File.WriteAllText(stopFile, "");
            stopping = true;
            stop.Enabled = false;
            status.Text = "Durum: Durduruluyor, varsa görev tamamlanacak";
        }
        catch (IOException error)
        {
            Append(error.Message);
        }
    }

    private void WorkerExited(Process process)
    {
        int exitCode = process.ExitCode;
        process.Dispose();
        worker = null;
        if (!ready && startupOutput.Length > 0) Append(startupOutput.ToString().TrimEnd());
        ready = false;
        if (File.Exists(stopFile)) File.Delete(stopFile);
        stopping = false;
        start.Enabled = true;
        stop.Enabled = false;
        status.Text = exitCode == 0 ? "Durum: Kapalı" : "Durum: Hata ile durdu (" + exitCode + ")";
        if (closeAfterStop && goalWorker == null) Close();
    }
}
