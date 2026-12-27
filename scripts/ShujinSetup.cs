using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Principal;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class ShujinSetup
{
    private const string Product = "Shujin Lootfilter";
    private static readonly string State = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "EviMarketFilter");

    [STAThread]
    private static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        var version = Assembly.GetExecutingAssembly().GetName().Version;
        var installed = File.Exists(Path.Combine(State, @"App\evi_market_helper.py"));
        var sid = WindowsIdentity.GetCurrent().User.Value;
        bool ownsSetup;
        using (new Mutex(true, @"Local\ShujinLootfilterSetup-" + sid, out ownsSetup))
        {
            if (!ownsSetup)
            {
                MessageBox.Show("Shujin setup is already open.", Product);
                return 1;
            }
            try
            {
                var installedVersion = ReadInstalledVersion();
                var allowInstall = installedVersion == null || installedVersion <= version;
                DialogResult choice;
                using (var options = CreateOptions(installed, allowInstall, version, installedVersion))
                    choice = options.ShowDialog();
                if (choice == DialogResult.Cancel)
                    return 0;
                if (choice == DialogResult.Yes)
                {
                    RunWithProgress("Removing Shujin Lootfilter…", "Uninstall-Shujin.ps1");
                    MessageBox.Show("Shujin Lootfilter was removed. Your filter settings and backups are still saved.", Product);
                }
                else
                {
                    RunWithProgress(installed ? "Updating Shujin Lootfilter…" : "Installing Shujin Lootfilter…",
                                    "Install-EviMarket.ps1");
                }
                return 0;
            }
            catch (Exception error)
            {
                MessageBox.Show(error.Message, Product, MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }
    }

    private static void RunWithProgress(string status, string script)
    {
        Exception failure = null;
        using (var dialog = new Form {
            Text = Product + " Setup", FormBorderStyle = FormBorderStyle.FixedDialog,
            StartPosition = FormStartPosition.CenterScreen, ControlBox = false,
            ClientSize = new Size(420, 100), AutoScaleMode = AutoScaleMode.Dpi,
            Font = SystemFonts.MessageBoxFont
        })
        {
            dialog.Controls.Add(new Label { Left = 20, Top = 20, Width = 380, Height = 24, Text = status });
            dialog.Controls.Add(new ProgressBar {
                Left = 20, Top = 50, Width = 380, Height = 18, Style = ProgressBarStyle.Marquee
            });
            dialog.Shown += async (sender, args) =>
            {
                try { await Task.Run(() => RunPackage(script)); }
                catch (Exception error) { failure = error; }
                finally { dialog.DialogResult = DialogResult.OK; }
            };
            dialog.ShowDialog();
        }
        if (failure != null)
            throw failure;
    }

    private static Version ReadInstalledVersion()
    {
        var channel = Path.Combine(State, @"App\release-channel.json");
        if (!File.Exists(channel))
            return null;
        var data = new System.Web.Script.Serialization.JavaScriptSerializer()
            .Deserialize<System.Collections.Generic.Dictionary<string, object>>(File.ReadAllText(channel));
        object raw;
        Version version;
        return data.TryGetValue("version", out raw) && raw is string &&
            Version.TryParse(((string)raw).TrimStart('v'), out version) ? version : null;
    }

    private static Form CreateOptions(bool installed, bool allowInstall, Version version, Version installedVersion)
    {
        var dialog = new Form {
            Text = Product + " Setup", FormBorderStyle = FormBorderStyle.FixedDialog,
            StartPosition = FormStartPosition.CenterScreen, MaximizeBox = false, MinimizeBox = false,
            ClientSize = new Size(420, 144), AutoScaleMode = AutoScaleMode.Dpi,
            Font = SystemFonts.MessageBoxFont, Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath)
        };
        var status = new Label { Left = 20, Top = 22, Width = 380, Height = 65 };
        status.Text = installed
            ? (installedVersion == null ? Product : Product + " " + installedVersion.ToString(3)) +
                "\r\n" +
                (allowInstall ? "Update the app or remove it from this PC." : "You can remove the installed copy from this PC.")
            : "Install " + Product + " " + version.ToString(3) + " for your Windows account.";
        dialog.Controls.Add(status);
        var cancel = new Button { Text = "Cancel", DialogResult = DialogResult.Cancel, Left = 312, Top = 98, Width = 88 };
        dialog.Controls.Add(cancel);
        dialog.CancelButton = cancel;
        if (installed)
        {
            var remove = new Button { Text = "Remove", DialogResult = DialogResult.Yes, Left = 216, Top = 98, Width = 88 };
            dialog.Controls.Add(remove);
        }
        if (allowInstall)
        {
            var install = new Button {
                Text = installed ? "Update" : "Install", DialogResult = DialogResult.OK,
                Left = installed ? 120 : 216, Top = 98, Width = 88
            };
            dialog.Controls.Add(install);
            dialog.AcceptButton = install;
        }
        return dialog;
    }

    private static void RunPackage(string script)
    {
        var scratch = Path.Combine(Path.GetTempPath(), "shujin-setup-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(scratch);
        try
        {
            var zip = Path.Combine(scratch, "package.zip");
            using (var source = Assembly.GetExecutingAssembly().GetManifestResourceStream("ShujinInstaller.zip"))
            using (var destination = File.Create(zip))
                source.CopyTo(destination);
            var package = Path.Combine(scratch, "package");
            ZipFile.ExtractToDirectory(zip, package);
            var log = Path.Combine(scratch, "setup.log");
            var info = new ProcessStartInfo {
                FileName = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
                Arguments = "-NoLogo -NoProfile -STA -ExecutionPolicy Bypass -File \"" + Path.Combine(package, "app", script) + "\"",
                WorkingDirectory = package, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true
            };
            using (var process = Process.Start(info))
            {
                var output = process.StandardOutput.ReadToEndAsync();
                var errors = process.StandardError.ReadToEndAsync();
                process.WaitForExit();
                var details = output.Result + Environment.NewLine + errors.Result;
                File.WriteAllText(log, details);
                Directory.CreateDirectory(State);
                File.Copy(log, Path.Combine(State, "setup.log"), true);
                if (process.ExitCode != 0)
                    throw new InvalidOperationException("Setup could not finish. See setup.log in " + State + ".");
            }
        }
        finally
        {
            try { Directory.Delete(scratch, true); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }

}
