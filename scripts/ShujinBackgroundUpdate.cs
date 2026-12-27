using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Windows.Forms;

internal static class ShujinBackgroundUpdate
{
    internal const string CheckArgument = "--check-app-update";
    internal const string InitializeArgument = "--initialize-app-updates";
    internal static readonly string State = Path.Combine(
        Environment.GetEnvironmentVariable("LOCALAPPDATA"), "EviMarketFilter");

    internal static void Start(bool initialize)
    {
        RefreshUpdaterScript();
        // Keep the running launcher outside App so the updater can replace App.
        var launcher = Path.Combine(State, "ShujinUpdateLauncher.exe");
        if (!File.Exists(launcher))
        {
            var staged = launcher + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.Copy(Application.ExecutablePath, staged);
                try { File.Move(staged, launcher); }
                catch (IOException) { if (!File.Exists(launcher)) throw; }
            }
            finally { if (File.Exists(staged)) File.Delete(staged); }
        }
        using (Process.Start(new ProcessStartInfo(launcher,
                   initialize ? InitializeArgument : CheckArgument)
        {
            UseShellExecute = false,
            CreateNoWindow = true
        })) { }
    }

    private static void RefreshUpdaterScript()
    {
        var installed = Path.Combine(State, "App", "Update-EviMarket.ps1");
        var active = Path.Combine(State, "Update-EviMarket.ps1");
        if (!File.Exists(installed))
            return;
        var contents = File.ReadAllBytes(installed);
        if (File.Exists(active) && contents.SequenceEqual(File.ReadAllBytes(active)))
            return;
        var staged = active + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllBytes(staged, contents);
            if (File.Exists(active))
                File.Replace(staged, active, null);
            else
                File.Move(staged, active);
        }
        finally { if (File.Exists(staged)) File.Delete(staged); }
    }

    internal static ProcessStartInfo PowerShell(string script)
    {
        return new ProcessStartInfo(
            Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
            "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + script + "\"")
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            WorkingDirectory = Path.GetDirectoryName(script)
        };
    }

    private static int RunScript(string script)
    {
        using (var child = Process.Start(PowerShell(script)))
        {
            child.WaitForExit();
            return child.ExitCode;
        }
    }

    internal static int Run(bool initialize)
    {
        try
        {
            if (initialize)
            {
                var repair = Path.Combine(State, "App", "Repair-ShujinUpdateTask.ps1");
                if (RunScript(repair) != 0)
                    Log("Could not migrate the scheduled update task to the background launcher.");
            }
            return RunScript(Path.Combine(State, "Update-EviMarket.ps1"));
        }
        catch (Exception error)
        {
            Log(error.Message);
            return 1;
        }
    }

    private static void Log(string message)
    {
        try
        {
            File.AppendAllText(Path.Combine(State, "app-update.log"),
                DateTimeOffset.Now.ToString("o") + " " + message + Environment.NewLine);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }
}
