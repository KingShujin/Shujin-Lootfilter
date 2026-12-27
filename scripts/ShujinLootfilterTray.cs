using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

internal sealed class LootfilterTray : ApplicationContext
{
    private const string Product = "Shujin Lootfilter";
    private const string UpdateFilterLabel = "Update in-game loot filter";
    private const string TrayMutex = @"Local\ShujinLootfilterTray";
    private readonly NotifyIcon icon;
    private readonly Icon brandIcon;
    private readonly ContextMenuStrip menu;
    private readonly ToolStripMenuItem updateItem;
    private readonly ShujinReleaseMenu releases;
    private readonly string app, python, directory, league;

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length == 1 && (args[0] == ShujinBackgroundUpdate.CheckArgument ||
                                 args[0] == ShujinBackgroundUpdate.InitializeArgument))
            return ShujinBackgroundUpdate.Run(args[0] == ShujinBackgroundUpdate.InitializeArgument);

        if (args.Length != 3 || !File.Exists(args[0]) || !Directory.Exists(args[1]) ||
            String.IsNullOrWhiteSpace(args[2]))
            return 2;

        bool ownsTray;
        using (new Mutex(true, TrayMutex, out ownsTray))
        {
            if (!ownsTray)
                return 0;

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (var tray = new LootfilterTray(args[0], args[1], args[2]))
                Application.Run(tray);
        }
        return 0;
    }

    private LootfilterTray(string python, string directory, string league)
    {
        app = Path.GetDirectoryName(typeof(LootfilterTray).Assembly.Location);
        this.python = python;
        this.directory = directory;
        this.league = league;

        menu = new ContextMenuStrip();
        var open = menu.Items.Add("Open Shujin Lootfilter", null, (sender, args) => OpenSettings(false));
        open.Font = new Font(open.Font, FontStyle.Bold);
        menu.Items.Add("Settings", null, (sender, args) => OpenSettings(true));
        menu.Items.Add(new ToolStripSeparator());
        updateItem = (ToolStripMenuItem)menu.Items.Add(UpdateFilterLabel, null, UpdateFilter);
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Exit tray", null, (sender, args) => ExitThread());

        var iconPath = Path.Combine(app, "shujin_lootfilter.ico");
        if (File.Exists(iconPath))
            brandIcon = new Icon(iconPath, SystemInformation.SmallIconSize);
        icon = new NotifyIcon {
            Icon = brandIcon ?? SystemIcons.Application,
            Text = Product,
            ContextMenuStrip = menu,
            Visible = true
        };
        icon.DoubleClick += (sender, args) => OpenSettings(false);
        if (File.Exists(Path.Combine(app, "release-channel.json")))
            releases = new ShujinReleaseMenu(menu, icon, () => OpenSettings(false, true));
    }

    private static string Quote(string argument)
    {
        return "\"" + Regex.Replace(argument, "(\\\\*)(\"|$)",
            match => match.Groups[1].Value + match.Groups[1].Value +
                (match.Groups[2].Value == "\"" ? "\\\"" : "")) + "\"";
    }

    private Process StartPython(string script, string arguments)
    {
        return Process.Start(new ProcessStartInfo {
            FileName = python,
            Arguments = Quote(Path.Combine(app, script)) + arguments,
            WorkingDirectory = app,
            UseShellExecute = false,
            CreateNoWindow = true
        });
    }

    private void OpenSettings(bool settings, bool minimized = false)
    {
        try
        {
            var arguments = settings ? " --settings" : minimized ? " --minimized" : "";
            using (StartPython("evi_market_helper.py", arguments))
            {
            }
        }
        catch (Exception error)
        {
            MessageBox.Show("Could not open Shujin Lootfilter. " + error.Message, Product,
                            MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    private async void UpdateFilter(object sender, EventArgs args)
    {
        updateItem.Enabled = false;
        updateItem.Text = "Updating loot filter…";
        try
        {
            await Task.Run(() =>
            {
                using (var build = StartPython("refresh_market_filter.py",
                    " --cached --queue-reload --directory " + Quote(directory) + " --league " + Quote(league)))
                {
                    build.WaitForExit();
                    if (build.ExitCode != 0)
                        throw new InvalidOperationException("The rebuild did not finish. See refresh.log.");
                }
            });
        }
        catch (Exception error)
        {
            MessageBox.Show("Could not update the loot filter. " + error.Message, Product,
                            MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        finally
        {
            updateItem.Text = UpdateFilterLabel;
            updateItem.Enabled = true;
        }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            if (releases != null)
                releases.Dispose();
            icon.Visible = false;
            icon.Dispose();
            if (brandIcon != null)
                brandIcon.Dispose();
            menu.Dispose();
        }
        base.Dispose(disposing);
    }
}
