using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal sealed class ShujinReleaseMenu : IDisposable
{
    private const string Product = "Shujin Lootfilter";
    private const string TaskName = "Shujin Lootfilter - Stable Updates";
    private static readonly Regex Version = new Regex(@"^v(0|[1-9]\d{0,6})(\.(0|[1-9]\d{0,6})){2}$");
    private readonly string state = Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"), "EviMarketFilter");
    private readonly ToolStripMenuItem update;
    private readonly NotifyIcon icon;
    private readonly Timer timer;
    private string offeredVersion, updateMode;
    private bool updateBalloon;
    private DateTime lastResume = DateTime.MinValue;

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr FindWindow(string className, string windowName);

    private static bool GameOpen()
    {
        foreach (var process in Process.GetProcesses())
        {
            using (process)
            {
                if (process.ProcessName.StartsWith("PathOfExile", StringComparison.OrdinalIgnoreCase))
                    return true;
            }
        }
        return false;
    }

    internal ShujinReleaseMenu(ContextMenuStrip menu, NotifyIcon icon)
    {
        this.icon = icon;
        update = new ToolStripMenuItem("Check for software updates", null, OnUpdate);
        menu.Items.Insert(menu.Items.Count - 1, update);
        menu.Items.Insert(menu.Items.Count - 1, new ToolStripSeparator());
        icon.BalloonTipClicked += OnBalloonClicked;
        timer = new Timer { Interval = 3000 };
        timer.Tick += (sender, args) => Poll();
        timer.Start();
        StartCheck(false);
    }

    private string StatePath(string name)
    {
        return Path.Combine(state, name);
    }

    private Dictionary<string, string> Status()
    {
        try
        {
            using (var file = new FileStream(StatePath("software-update.json"), FileMode.Open, FileAccess.Read,
                                            FileShare.ReadWrite | FileShare.Delete))
            using (var reader = new StreamReader(file))
                return new JavaScriptSerializer().Deserialize<Dictionary<string, string>>(reader.ReadToEnd());
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        catch (ArgumentException) { }
        return null;
    }

    private void Poll()
    {
        var status = Status();
        string mode, version;
        if (status == null || !status.TryGetValue("mode", out mode))
            return;
        status.TryGetValue("version", out version);
        updateMode = mode;
        bool offer = (mode == "available" || mode == "failed") && version != null && Version.IsMatch(version);
        update.Text = offer ? "Download update " + version + "…" :
            mode == "queued" || mode == "downloading" ? "Software update queued" :
            mode == "check-failed" ? "Retry software update check" : "Check for software updates";
        if (mode == "queued" && DateTime.UtcNow.Subtract(lastResume).TotalSeconds >= 60)
        {
            lastResume = DateTime.UtcNow;
            if (FindWindow(null, Product) == IntPtr.Zero && !GameOpen())
                StartCheck(false);
        }
        if (!offer || mode == "failed" || version == offeredVersion)
            return;
        offeredVersion = version;
        try
        {
            if (File.Exists(StatePath("offered-release.txt")) && File.ReadAllText(StatePath("offered-release.txt")).Trim() == version)
                return;
            File.WriteAllText(StatePath("offered-release.txt"), version);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        updateBalloon = true;
        icon.ShowBalloonTip(7000, Product + " " + version + " is ready",
            "Click to download, or choose Download update from the tray.", ToolTipIcon.Info);
    }

    private void OnBalloonClicked(object sender, EventArgs args)
    {
        if (updateBalloon && updateMode == "available")
        {
            updateBalloon = false;
            OnUpdate(sender, args);
        }
    }

    internal void ResetBalloon() { updateBalloon = false; }

    private void StartCheck(bool showErrors)
    {
        if (!File.Exists(StatePath("Update-EviMarket.ps1")))
            return;
        try
        {
            using (Process.Start(new ProcessStartInfo("schtasks.exe", "/Run /TN \"" + TaskName + "\"")
            {
                CreateNoWindow = true,
                UseShellExecute = false
            })) { }
        }
        catch (Exception error)
        {
            if (showErrors)
                MessageBox.Show("Could not start the update check. " + error.Message, Product);
        }
    }

    private void OnUpdate(object sender, EventArgs args)
    {
        var status = Status();
        string mode, version;
        if (status == null || !status.TryGetValue("mode", out mode))
        {
            StartCheck(true);
            return;
        }
        if (mode == "queued" || mode == "downloading")
        {
            MessageBox.Show("Your update will install when PoE and the main app window are closed.", Product);
            return;
        }
        if ((mode != "available" && mode != "failed") || !status.TryGetValue("version", out version) || !Version.IsMatch(version))
        {
            StartCheck(true);
            icon.ShowBalloonTip(3500, Product, "Checking for a stable release…", ToolTipIcon.Info);
            return;
        }
        if (MessageBox.Show("Download Shujin Lootfilter " + version + "? The update installs once PoE and the main app window are closed.",
                            Product, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
            return;
        try
        {
            File.WriteAllText(StatePath("approved-release.txt"), version);
            lastResume = DateTime.UtcNow;
            StartCheck(true);
        }
        catch (Exception error)
        {
            MessageBox.Show("Could not save your download choice. " + error.Message, Product);
        }
    }

    public void Dispose()
    {
        timer.Dispose();
        icon.BalloonTipClicked -= OnBalloonClicked;
    }
}
