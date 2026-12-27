using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using System.Web.Script.Serialization;

// Read-only desktop adapter for the original FollowLad HoverPriceReader and OCR.
internal sealed class CopiedPriceItem
{
    internal string Name, Rarity;
    internal int Count;
    internal bool FromHover;
}

internal sealed class ExchangePrices
{
    private readonly Dictionary<string, string> names =
        new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    private readonly Dictionary<string, string> uniqueBases =
        new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    private readonly Dictionary<string, string> equipment =
        new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    private readonly Dictionary<string, string> itemKinds =
        new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

    internal ExchangePrices(string snapshot)
    {
        if (!File.Exists(snapshot) || new FileInfo(snapshot).Length > 2 * 1024 * 1024) return;
        var json = new JavaScriptSerializer { MaxJsonLength = 2 * 1024 * 1024 };
        var root = json.DeserializeObject(File.ReadAllText(snapshot)) as IDictionary<string, object>;
        object values;
        if (root == null || !root.TryGetValue("raw_prices", out values)) return;
        var catalog = values as IDictionary<string, object>;
        if (catalog == null) return;
        foreach (string name in catalog.Keys) AddName(name);
        object priced;
        if (root.TryGetValue("item_prices", out priced) && priced is object[])
            foreach (object entry in (object[])priced)
            {
                var row = entry as object[];
                if (row != null && row.Length == 3 && row[0] is string && row[1] is int && (int)row[1] > 0)
                    AddName((string)row[0] + " (Level " + row[1] + ")");
            }

        object records;
        if (!root.TryGetValue("item_catalog", out records)) return;
        var rows = records as object[];
        if (rows == null) return;
        foreach (object row in rows)
        {
            var item = row as IDictionary<string, object>;
            object group, title, basis;
            if (item == null || !item.TryGetValue("category", out group) ||
                !item.TryGetValue("name", out title) || !item.TryGetValue("base", out basis) ||
                !(group is string) || !((string)group).StartsWith("Unique", StringComparison.Ordinal))
                continue;
            var name = title as string;
            var baseType = basis as string;
            if (String.IsNullOrWhiteSpace(name) || String.IsNullOrWhiteSpace(baseType) ||
                String.Equals(name, baseType, StringComparison.OrdinalIgnoreCase) ||
                catalog.ContainsKey(name)) continue;
            string knownBase;
            if (uniqueBases.TryGetValue(name, out knownBase) && knownBase != baseType)
                uniqueBases[name] = null;
            else uniqueBases[name] = baseType;
            AddName(name);
        }
    }

    private void AddName(string name)
    {
        string normalized = OcrText.Normalize(name);
        if (String.IsNullOrEmpty(normalized)) return;
        string previous;
        if (names.TryGetValue(normalized, out previous) && previous != name)
            names[normalized] = null;
        else names[normalized] = name;
    }

    internal string UniqueBase(string name)
    {
        string result;
        return uniqueBases.TryGetValue(name, out result) ? result : null;
    }

    internal string EquipmentBase(string value)
    {
        string result;
        return value != null && equipment.TryGetValue(value, out result) ? result : null;
    }

    internal string ItemKind(string value)
    {
        string result;
        return value != null && itemKinds.TryGetValue(value,out result)?result:null;
    }

    internal void LoadEquipment(string path)
    {
        if (!File.Exists(path) || new FileInfo(path).Length > 4 * 1024 * 1024) return;
        try
        {
            var json = new JavaScriptSerializer { MaxJsonLength = 4 * 1024 * 1024 };
            var root = json.DeserializeObject(File.ReadAllText(path)) as IDictionary<string, object>;
            object rows;
            if (root == null || !root.TryGetValue("result", out rows) || !(rows is object[])) return;
            foreach (object row in (object[])rows)
            {
                var group = row as IDictionary<string, object>;
                object id, entries;
                if (group == null || !group.TryGetValue("id", out id) || !(id is string) ||
                    !group.TryGetValue("entries", out entries) || !(entries is object[])) continue;
                foreach (object value in (object[])entries)
                {
                    var entry = value as IDictionary<string, object>;
                    object basis;
                    if (entry == null || entry.ContainsKey("name") || !entry.TryGetValue("type",out basis) ||
                        !(basis is string)) continue;
                    string normalized=OcrText.Normalize((string)basis);
                    if (normalized == null) continue;
                    string category=(string)id;
                    itemKinds[normalized]=category;
                    if (Array.IndexOf(new[]{"weapon","armour","accessory","flask","jewel"},category)>=0)
                        equipment[normalized]=(string)basis;
                }
            }
        }
        catch (IOException) { }
        catch (InvalidOperationException) { }
        catch (ArgumentException) { }
    }

    internal bool TryFindHoverName(string value, out string name)
    {
        string normalized = OcrText.Normalize(value);
        name = null;
        return normalized != null && names.TryGetValue(normalized, out name) && name != null;
    }
}

internal sealed class GroundPriceItem
{
    public string Name { get; set; }
    public string Base { get; set; }
    public string Rarity { get; set; }
    public int Count { get; set; }
    public bool Unidentified { get; set; }
    public bool Corrupted { get; set; }
    public int ItemLevel { get; set; }
    public int Tier { get; set; }
    public int GemLevel { get; set; }
    public string ItemClass { get; set; }
    public string Effect { get; set; }
    internal Rectangle Header { get; set; }
    internal Rectangle Body { get; set; }
}

internal static class GroundPriceReader
{
    private static readonly Regex Gem = new Regex(@"^Uncut (Skill|Spirit|Support) Gem Level (\d{1,2})$",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    private static readonly Regex Quantity = new Regex(@"^([\d,]+)\s*[x×]\s+(.+)$", RegexOptions.IgnoreCase);
    private static readonly Regex Stack = new Regex(@"\bStack Size\s*[:-]?\s*([\d,]+)\s*/", RegexOptions.IgnoreCase);
    private static readonly Regex Word = new Regex(@"[a-z0-9]{3,}", RegexOptions.IgnoreCase);

    private static int Gap(int coordinate, int first, int last)
    {
        return Math.Max(0, Math.Max(first-coordinate,coordinate-last));
    }

    private static bool Dark(Color color)
    {
        return color.R<106 && color.G<102 && color.B<100;
    }

    private static bool Backed(Bitmap image,Rectangle rect,double scale,bool clippedLabel=false)
    {
        int inset=Math.Max(2,(int)(8*scale));
        int y=rect.Top+rect.Height/2;
        bool left=Dark(image.GetPixel(Math.Max(0,rect.Left-inset),y));
        bool right=Dark(image.GetPixel(Math.Min(image.Width-1,rect.Right+inset),y));
        return clippedLabel ? left || right : left && right;
    }

    private static bool Linked(string title,string label,bool gem)
    {
        if (String.Equals(title,label,StringComparison.OrdinalIgnoreCase)) return true;
        if (title.Length<8 || label.Length<7) return false;
        if (title.StartsWith(label+" ",StringComparison.OrdinalIgnoreCase)) return true;
        // The cursor can obscure the middle of a drop label, including part of a word.
        if (!gem) return false;
        Match fragment=Regex.Match(label,@"^Uncut (\w{3,})",RegexOptions.IgnoreCase);
        Match level=Regex.Match(label,@"\bLevel (\d+)\b",RegexOptions.IgnoreCase);
        if (level.Success && !title.EndsWith(" "+level.Groups[1].Value,StringComparison.Ordinal)) return false;
        return fragment.Success && title.StartsWith("Uncut "+fragment.Groups[1].Value,StringComparison.OrdinalIgnoreCase);
    }

    internal static GroundPriceItem Read(Bitmap image,Point cursor,ExchangePrices prices)
    {
        double scale=image.Height/1440.0;
        double zoom=Math.Min(3,2.4/scale);
        var near=Rectangle.FromLTRB(cursor.X-(int)(286*scale),cursor.Y-(int)(28*scale),
                                   cursor.X+(int)(286*scale),cursor.Y+(int)(28*scale));
        var labels=OcrText.Read(image,near,zoom,wordGap:30*scale).FindAll(hit =>
            Gap(cursor.X,hit.Bounds.Left,hit.Bounds.Right)<=72*scale &&
            Gap(cursor.Y,hit.Bounds.Top,hit.Bounds.Bottom)<=8*scale &&
            hit.Bounds.Height>=9*scale && Backed(image,hit.Bounds,scale,true) &&
            Word.Matches(hit.Text).Count>=2);
        if (labels.Count==0) return null;
        var panel=Rectangle.FromLTRB(image.Width-(int)(620*scale),(int)(650*scale),
                                    image.Width,(int)(1100*scale));
        var drop=ReadPanel(image,prices,labels,near,panel,scale,zoom);
        if (drop!=null) return drop;
        // A long gear tooltip can start well above the default title region.
        panel=Rectangle.FromLTRB(panel.Left,(int)(285*scale),panel.Right,(int)(825*scale));
        return ReadPanel(image,prices,labels,near,panel,scale,zoom);
    }

    private static GroundPriceItem ReadPanel(Bitmap image,ExchangePrices prices,
        List<OcrHit> labels,Rectangle near,Rectangle panel,double scale,double zoom)
    {
        var lines=OcrText.Read(image,panel,zoom,wordGap:40*scale);
        foreach (OcrHit heading in lines)
        {
            if (heading.Bounds.Height<13*scale || near.IntersectsWith(heading.Bounds) ||
                !Backed(image,heading.Bounds,scale)) continue;
            string title=heading.Text,known;
            Match gemLevel=Gem.Match(title);
            bool catalogued=prices.TryFindHoverName(title,out known);
            if (gemLevel.Success && !catalogued)
                known="Uncut "+gemLevel.Groups[1].Value+" Gem (Level "+gemLevel.Groups[2].Value+")";
            string uniqueBase=catalogued?prices.UniqueBase(known):null;
            string basis=uniqueBase ?? prices.EquipmentBase(title);
            int center=heading.Bounds.Left+heading.Bounds.Width/2;
            var body=lines.FindAll(hit=>hit.Bounds.Top>=heading.Bounds.Bottom &&
                hit.Bounds.Top-heading.Bounds.Bottom<177*scale &&
                Math.Abs(hit.Bounds.Left+hit.Bounds.Width/2-center)<108*scale);
            if (body.Count==0 || !body.Exists(hit=>Backed(image,hit.Bounds,scale))) continue;
            bool unidentified=body.Exists(hit=>Regex.IsMatch(hit.Text,@"^Unidentified\b",RegexOptions.IgnoreCase));
            bool corrupted=body.Exists(hit=>String.Equals(hit.Text,"Corrupted",StringComparison.OrdinalIgnoreCase));
            if (!gemLevel.Success && !catalogued && basis==null)
            {
                // Newly installed helpers might not have downloaded the Trade item catalog yet.
                if (!unidentified || !labels.Exists(label=>String.Equals(label.Text,title,StringComparison.OrdinalIgnoreCase)))
                    continue;
                basis=title;
            }
            foreach (OcrHit label in labels)
            {
                Match quantity=Quantity.Match(label.RawText??label.Text);
                string labelName=quantity.Success?OcrText.Normalize(quantity.Groups[2].Value):label.Text;
                if (!Linked(title,labelName,gemLevel.Success) &&
                    (basis==null || !Linked(OcrText.Normalize(basis),labelName,false))) continue;
                int fromLabel=0,fromStack=0;
                if (quantity.Success) Int32.TryParse(quantity.Groups[1].Value.Replace(",",""),out fromLabel);
                foreach (OcrHit line in body)
                {
                    Match stack=Stack.Match(line.RawText??line.Text);
                    if (stack.Success) Int32.TryParse(stack.Groups[1].Value.Replace(",",""),out fromStack);
                }
                if (fromLabel>0 && fromStack>0 && fromLabel!=fromStack) continue;
                string rarity=uniqueBase!=null?"Unique":basis!=null?EquipmentRarity(image,heading.Bounds):"Currency";
                return new GroundPriceItem { Name=known??basis, Base=basis, Rarity=rarity,
                    Count=Math.Max(1,Math.Max(fromLabel,fromStack)),Unidentified=unidentified,Corrupted=corrupted,
                    Header=heading.Bounds };
            }
        }
        return null;
    }

    internal static string EquipmentRarity(Bitmap image,Rectangle bounds)
    {
        var colors=new int[4];
        for (int y=bounds.Top;y<bounds.Bottom;y++)
            for (int x=bounds.Left;x<bounds.Right;x++)
            {
                Color c=image.GetPixel(x,y);
                if (c.B>140 && c.B>c.R+24 && c.B>c.G+24) colors[0]++;
                else if (c.R>164 && c.G>148 && c.G>c.B+38) colors[1]++;
                else if (c.R>158 && c.R>c.G+54 && c.G>c.B+27) colors[2]++;
                else if (c.R>160 && Math.Abs(c.R-c.B)<20 && Math.Abs(c.R-c.G)<20) colors[3]++;
            }
        int greatest=Math.Max(Math.Max(colors[0],colors[1]),Math.Max(colors[2],colors[3]));
        return greatest<12?"Unknown":new[]{"Magic","Rare","Unique","Normal"}[Array.IndexOf(colors,greatest)];
    }
}

internal static class PoE2Vision
{
    // Party-color recognition is never requested by HoverPriceReader.
    internal static bool PartyInk(int red, int green, int blue) { return false; }
}

internal static class VisibleTooltipReader
{
    private const RegexOptions Options=RegexOptions.IgnoreCase|RegexOptions.CultureInvariant;
    private static readonly Regex Property=new Regex(
        @"\b(?:Item Level|Stack Size|Unidentified|Requires|Critical Hit Chance|Attacks Per Second|Energy Shield|Armour|Evasion Rating|Quality|Physical Damage|Mana Cost|Charge[s]?|Corrupted|Waystone Tier|Creates a (?:Skill|Support|Spirit) Gem|Right Click|Maximum Stack)\b",Options);
    private static readonly Regex ItemLevel=new Regex(@"\bItem Level (\d{1,3})\b",Options);
    private static readonly Regex Tier=new Regex(@"\bUnidentified(?: Item)? Tier (\d{1,2})\b",Options);
    private static readonly Regex GemLevel=new Regex(@"^Level (\d{1,2})(?: Max)?$",Options);
    private static readonly Regex Uncut=new Regex(@"^Uncut (?:Skill|Spirit|Support) Gem Level \d{1,2}$",Options);
    private static readonly Regex Stack=new Regex(@"\bStack Size\s*:\s*([\d,]+)\s*/",Options);

    private static int Value(Regex pattern,string text)
    {
        int value;
        Match match=pattern.Match(text);
        return match.Success && Int32.TryParse(match.Groups[1].Value.Replace(",",""),out value)?value:0;
    }

    private static int Center(OcrHit hit) { return hit.Bounds.Left+hit.Bounds.Width/2; }

    private static bool OnDarkStrip(Bitmap image,Rectangle box,double scale)
    {
        int inset=Math.Max(2,(int)(6*scale));
        int y=box.Top+box.Height/2;
        Color left=image.GetPixel(Math.Max(0,box.Left-inset),y);
        Color right=image.GetPixel(Math.Min(image.Width-1,box.Right+inset),y);
        return left.GetBrightness()<.38 && right.GetBrightness()<.38;
    }

    private static bool HasBorder(Bitmap image,OcrHit title,double scale)
    {
        // Item headers have a continuous trim. This also confirms sparse or unknown titles
        // without requiring a specific inventory, vendor, stash, or trade window.
        int center=Center(title), half=(int)Math.Max(title.Bounds.Width/2,65*scale);
        int step=Math.Max(2,(int)(5*scale));
        for (int y=title.Bounds.Bottom;y<Math.Min(image.Height,title.Bounds.Bottom+20*scale);y++)
        {
            int hits=0,samples=0;
            for(int x=Math.Max(0,center-half);x<Math.Min(image.Width,center+half);x+=step)
            {
                Color c=image.GetPixel(x,y);
                if(c.R>=91 && c.G>=66 && c.R>=c.B+18 && c.G>=c.B+9) hits++;
                samples++;
            }
            if (samples>=8 && hits*5>=samples*4) return true;
        }
        return false;
    }

    internal static GroundPriceItem Read(Bitmap image,Point cursor,List<OcrHit> lines,ExchangePrices prices)
    {
        double scale=image.Height/1440.0;
        GroundPriceItem best=null;
        double bestScore=Double.NegativeInfinity;
        foreach(OcrHit title in lines)
        {
            if(title.Bounds.Height<11*scale || title.Bounds.Width<19*scale ||
               title.Bounds.Contains(cursor) || Property.IsMatch(title.Text) ||
               !OnDarkStrip(image,title.Bounds,scale)) continue;
            string name;
            bool market=prices.TryFindHoverName(title.Text,out name);
            string basis=market?prices.UniqueBase(name):null;
            string kind=prices.ItemKind(title.Text);
            bool uncut=Uncut.IsMatch(title.Text);
            bool border=HasBorder(image,title,scale);
            if (!market && !uncut && basis==null && kind==null && !border) continue;
            OcrHit baseLine=lines.Find(hit=>hit.Bounds.Top>=title.Bounds.Bottom &&
                hit.Bounds.Top-title.Bounds.Bottom<=21*scale && Math.Abs(Center(hit)-Center(title))<=32*scale &&
                prices.EquipmentBase(hit.Text)!=null);
            if (basis==null)
                basis=prices.EquipmentBase(baseLine==null?title.Text:baseLine.Text);
            OcrHit lastHeader=baseLine??title;
            var body=lines.FindAll(hit=>hit.Bounds.Top>=lastHeader.Bounds.Bottom &&
                hit.Bounds.Top-lastHeader.Bounds.Bottom<=320*scale && Math.Abs(Center(hit)-Center(title))<=115*scale);
            int evidence=body.FindAll(hit=>Property.IsMatch(hit.Text)).Count;
            if (evidence==0 && !(border && (market || uncut || kind!=null))) continue;
            if (basis==null && !market && !uncut && kind==null && evidence<2) continue;

            int itemLevel=0,tier=0,level=0,count=0;
            bool unidentified=false,corrupted=false;
            foreach(OcrHit line in body)
            {
                itemLevel=Math.Max(itemLevel,Value(ItemLevel,line.Text));
                tier=Math.Max(tier,Value(Tier,line.Text));
                level=Math.Max(level,Value(GemLevel,line.Text));
                count=Math.Max(count,Value(Stack,line.RawText??line.Text));
                unidentified|=line.Text.StartsWith("Unidentified",StringComparison.OrdinalIgnoreCase);
                corrupted|=String.Equals(line.Text,"Corrupted",StringComparison.OrdinalIgnoreCase);
            }
            // Re-read the confirmation crop at a higher zoom if a visible tier was clipped or garbled.
            if (unidentified && tier==0)
            {
                OcrHit hidden=body.Find(hit=>hit.Text.StartsWith("Unidentified",StringComparison.OrdinalIgnoreCase));
                Rectangle crop=hidden.Bounds;
                crop.Inflate((int)(16*scale),(int)(5*scale));
                foreach(OcrHit hit in OcrText.Read(image,crop,Math.Min(4,2.5/scale)))
                    tier=Math.Max(tier,Value(Tier,hit.Text));
            }
            string currencyTitle=name;
            if (uncut && !market)
                currencyTitle=Regex.Replace(title.Text,@" Level (\d+)$"," (Level $1)",Options);
            bool unique=market && prices.UniqueBase(name)!=null;
            string rarity=unique?"Unique":(uncut || kind=="currency" || market && basis==null)?"Currency":
                kind=="gem"?"Gem":GroundPriceReader.EquipmentRarity(image,title.Bounds);
            if (basis==null && (unidentified || itemLevel>0) && kind!="gem") basis=title.Text;
            if (rarity=="Unique" && !unique && !unidentified) rarity="Unknown";
            double distance=Math.Abs(Center(title)-cursor.X)*.1+
                Math.Max(0,Math.Max(title.Bounds.Top-cursor.Y,cursor.Y-(title.Bounds.Bottom+260*scale)))*.2;
            double score=(market || kind!=null?55:0)+(border?25:0)+Math.Min(8,evidence)*8+
                (baseLine!=null?18:0)+(unidentified?14:0)-distance;
            if (score<=bestScore) continue;
            bestScore=score;
            best=new GroundPriceItem { Name=currencyTitle??(baseLine==null&&basis!=null?basis:title.Text),
                Base=basis, Rarity=rarity, Count=Math.Max(1,count), ItemLevel=itemLevel, Tier=tier, GemLevel=level,
                Unidentified=unidentified,Corrupted=corrupted,Header=lastHeader.Bounds,
                ItemClass=uncut || kind=="gem"?"Skill Gems":kind=="currency" || rarity=="Currency"?
                    "Stackable Currency":kind=="map"?"Waystones":"Equipment" };
        }
        return best;
    }
}

internal sealed class TooltipLayout
{
    public int[] Main { get; set; }
    public int[][] Blockers { get; set; }
    public int Bottom { get; set; }
}

internal sealed class GameFrame : IDisposable
{
    [StructLayout(LayoutKind.Sequential)]
    private struct Rect { internal int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)]
    private struct Pt { internal int X, Y; }
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern bool GetClientRect(IntPtr window, out Rect area);
    [DllImport("user32.dll")] private static extern bool ClientToScreen(IntPtr window, ref Pt point);
    [DllImport("user32.dll")] private static extern bool GetCursorPos(out Pt point);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
    [DllImport("user32.dll")] private static extern bool SetProcessDPIAware();

    private readonly IntPtr window;
    private readonly Point origin;
    internal Bitmap Image { get; private set; }

    private GameFrame(IntPtr window, Point origin, Bitmap image)
    {
        this.window = window;
        this.origin = origin;
        Image = image;
    }

    internal static void SetDpiAwareness() { SetProcessDPIAware(); }

    internal static Point? CurrentRelative(int expectedX, int expectedY)
    {
        IntPtr window = GetForegroundWindow();
        Pt cursor;
        Pt origin = new Pt();
        Rect bounds;
        if (window == IntPtr.Zero || !GetCursorPos(out cursor) ||
            Math.Abs(cursor.X - expectedX) > 5 || Math.Abs(cursor.Y - expectedY) > 5 ||
            !GetClientRect(window, out bounds) || !ClientToScreen(window, ref origin)) return null;
        var relative = new Point(cursor.X - origin.X, cursor.Y - origin.Y);
        return HoverPriceReader.IsInventoryGrid(relative, new Size(bounds.Right, bounds.Bottom))
            ? (Point?)relative : null;
    }

    internal static GameFrame CaptureReadOnly(out string reason)
    {
        reason = null;
        IntPtr window = GetForegroundWindow();
        if (window == IntPtr.Zero) return null;
        uint pid;
        if (GetWindowThreadProcessId(window, out pid) == 0) return null;
        try
        {
            using (var process = Process.GetProcessById((int)pid))
            {
                if (!process.ProcessName.StartsWith("PathOfExile", StringComparison.OrdinalIgnoreCase) ||
                    !String.Equals(process.MainWindowTitle, "Path of Exile 2",
                        StringComparison.OrdinalIgnoreCase)) return null;
            }
        }
        catch (ArgumentException) { return null; }
        catch (InvalidOperationException) { return null; }

        Rect area;
        Pt start = new Pt();
        if (!GetClientRect(window, out area) || !ClientToScreen(window, ref start) ||
            area.Right < 600 || area.Bottom < 450 || area.Right > 7680 || area.Bottom > 4320) return null;
        var bitmap = new Bitmap(area.Right, area.Bottom, PixelFormat.Format32bppArgb);
        try
        {
            var origin = new Point(start.X, start.Y);
            using (Graphics context = Graphics.FromImage(bitmap))
                context.CopyFromScreen(origin, Point.Empty, bitmap.Size, CopyPixelOperation.SourceCopy);
            if (GetForegroundWindow() == window) return new GameFrame(window, origin, bitmap);
        }
        catch (System.ComponentModel.Win32Exception) {}
        bitmap.Dispose();
        return null;
    }

    internal Point? CursorInClient()
    {
        Pt cursor;
        if (GetForegroundWindow() != window || !GetCursorPos(out cursor)) return null;
        return new Point(cursor.X - origin.X, cursor.Y - origin.Y);
    }

    internal TooltipLayout TooltipSpan(Rectangle heading)
    {
        if (heading.IsEmpty) return null;
        double scale = Image.Height / 1440.0;
        int center = heading.Left + heading.Width / 2;
        int radius = Math.Max(heading.Width / 2 + 8, (int)(470 * scale));
        int from = Math.Max(0, center - radius);
        int to = Math.Min(Image.Width, center + radius);
        int left = 0, right = 0;
        int gap = Math.Max(3, (int)(9 * scale));
        int minWidth = Math.Max(heading.Width + gap, (int)(115 * scale));
        int scanTop = Math.Max(0, heading.Bottom - (int)(4 * scale));
        int scanBottom = Math.Min(Image.Height, heading.Bottom + (int)(35 * scale));

        // The decorative header has long straight trim. Isolated gold pixels
        // in the world or item text cannot qualify as a panel edge.
        for (int y = scanTop; y < scanBottom; y++)
        {
            int first = -1, last = -1;
            for (int x = from; x < to; x++)
            {
                Color pixel = Image.GetPixel(x, y);
                if (pixel.R < 100 || pixel.G < 76 || pixel.R < pixel.B + 18 || pixel.G < pixel.B + 9)
                    continue;
                if (first < 0 || x - last > gap) first = x;
                last = x;
                if (first <= center && last >= center && last - first >= minWidth && last - first > right - left)
                {
                    left = first;
                    right = last;
                }
            }
        }
        if (right == 0)
        {
            // A plain or partially hidden header still gives us its center.
            // Reserve the normal wide gear panel on either side of it.
            left = from;
            right = to;
        }
        // Corners extend beyond the straight segment. Keep the attachment
        // close to the visual edge while reserving the full decoration.
        int guard = Math.Max(7, (int)(58 * scale));
        left = Math.Max(0, left - guard);
        right = Math.Min(Image.Width, right + guard);
        int top = Math.Max(0, heading.Top - (int)(42 * scale));
        return new TooltipLayout {
            Main = new[] { origin.X + left, origin.Y + top, origin.X + right },
            Blockers = CompanionPanels(left, right, top, scale)
        };
    }

    internal TooltipLayout CopiedTooltipSpan(string title,string basis,List<OcrHit> visible)
    {
        // Confirm the displayed item name before accepting its base line.
        // A comparison panel can contain the same base.
        OcrHit heading = visible.Find(hit => String.Equals(hit.Text,title,StringComparison.OrdinalIgnoreCase));
        if (heading == null) return null;
        double scale = Image.Height / 1440.0;
        int center = heading.Bounds.Left + heading.Bounds.Width / 2;
        OcrHit baseLine = visible.Find(hit =>
            hit.Bounds.Top >= heading.Bounds.Bottom &&
            hit.Bounds.Top - heading.Bounds.Bottom <= 32 * scale &&
            Math.Abs(hit.Bounds.Left + hit.Bounds.Width / 2 - center) <= 36 * scale &&
            String.Equals(hit.Text,basis,StringComparison.OrdinalIgnoreCase));
        return TooltipSpan(baseLine == null ? heading.Bounds : baseLine.Bounds);
    }

    internal TooltipLayout RuneLayout(Rectangle heading, Rectangle body, TooltipLayout host)
    {
        double scale = Image.Height / 1440.0;
        int center = heading.Left + heading.Width / 2;
        int radius = Math.Max(body.Width / 2 + (int)(65 * scale), (int)(300 * scale));
        int left = Math.Max(0, center - radius);
        int right = Math.Min(Image.Width, center + radius);
        int top = Math.Max(0, heading.Top - (int)(12 * scale));
        int bottom = Math.Min(Image.Height, body.Bottom + (int)(20 * scale));
        var blockers = new List<int[]>();
        if (host != null)
        {
            blockers.Add(new[] {host.Main[0], host.Main[2]});
            foreach (int[] panel in host.Blockers)
                if (panel[1] <= origin.X + left || panel[0] >= origin.X + right)
                    blockers.Add(panel);
        }
        return new TooltipLayout {
            Main = new[] { origin.X + left, origin.Y + top, origin.X + right },
            Bottom = origin.Y + bottom,
            Blockers = blockers.ToArray()
        };
    }

    private int[][] CompanionPanels(int left, int right, int top, double scale)
    {
        // Find the repeated straight strokes of other framed game tooltips,
        // including rune and comparison panels with non-gold trim.
        int start = Math.Max(0, top - (int)(72 * scale));
        int stop = Math.Min(Image.Height, top + (int)(510 * scale));
        var area = Rectangle.FromLTRB(0, start, Image.Width, stop);
        var recent = new List<Rectangle>();
        var panels = new List<Rectangle>();
        int minWidth = Math.Max(60, (int)(126 * scale));
        int edgeTolerance = Math.Max(6, (int)(17 * scale));
        int rowTolerance = Math.Max(4, (int)(14 * scale));
        var bits = Image.LockBits(area, ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
        try
        {
            var row = new byte[Image.Width * 4];
            for (int y = start; y < stop; y++)
            {
                Marshal.Copy(IntPtr.Add(bits.Scan0, (y - start) * bits.Stride), row, 0, row.Length);
                recent.RemoveAll(run => y - run.Y > rowTolerance);
                int first = -1, previous = -1;
                for (int x = 0; x <= Image.Width; x++)
                {
                    int offset = x * 4;
                    bool ink = x < Image.Width && Math.Max(row[offset], Math.Max(row[offset+1], row[offset+2])) >= 100;
                    if (ink)
                    {
                        if (first < 0) first = x;
                        previous = x;
                    }
                    if (first < 0 || (x < Image.Width && x - previous <= 2)) continue;
                    int end = previous + 1;
                    int center = first + (end - first) / 2;
                    if (end - first >= minWidth && (center < left || center > right))
                    {
                        var run = new Rectangle(first, y, end - first, 1);
                        var match = recent.Find(other => y - other.Y >= 2 &&
                            Math.Abs(other.Left - first) <= edgeTolerance &&
                            Math.Abs(other.Right - end) <= edgeTolerance);
                        if (!match.IsEmpty && !panels.Exists(panel => Math.Abs(panel.Left - first) <= edgeTolerance &&
                                Math.Abs(panel.Right - end) <= edgeTolerance))
                            panels.Add(Rectangle.Union(run, match));
                        recent.Add(run);
                    }
                    first = -1;
                }
            }
        }
        finally { Image.UnlockBits(bits); }
        int pad = Math.Max(4, (int)(18 * scale));
        return panels.ConvertAll(panel => new[] {origin.X + Math.Max(0, panel.Left-pad),
                                               origin.X + Math.Min(Image.Width, panel.Right+pad)}).ToArray();
    }

    public void Dispose() { Image.Dispose(); }
}

internal static class NativeItemCopy
{
    [StructLayout(LayoutKind.Sequential)]
    private struct Keyboard { internal ushort Key, Scan; internal uint Flags, Time; internal UIntPtr Tag; }
    [StructLayout(LayoutKind.Sequential)]
    private struct Mouse { internal int X, Y; internal uint Data, Flags, Time; internal UIntPtr Tag; }
    [StructLayout(LayoutKind.Explicit)]
    private struct InputData
    {
        [FieldOffset(0)] internal Keyboard Keyboard;
        [FieldOffset(0)] internal Mouse Mouse;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct Input { internal uint Kind; internal InputData Data; }
    [StructLayout(LayoutKind.Sequential)]
    private struct PointNative { internal int X, Y; }

    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern IntPtr GetClipboardOwner();
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
    [DllImport("user32.dll")] private static extern uint GetClipboardSequenceNumber();
    [DllImport("user32.dll")] private static extern bool GetCursorPos(out PointNative point);
    [DllImport("user32.dll")] private static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll")] private static extern IntPtr GetKeyboardLayout(uint thread);
    [DllImport("user32.dll")] private static extern uint MapVirtualKeyEx(uint key, uint type, IntPtr layout);
    [DllImport("user32.dll")] private static extern uint SendInput(uint count, Input[] input, int bytes);
    private static readonly Regex ItemMarker = new Regex(
        @"\b(?:Unidentified|Stack Size|Requires|Item Level|Waystone Tier|Energy Shield|Quality|Armour|Evasion Rating|Critical Hit Chance|Physical Damage|Mana Cost|Charges|Corrupted|Price Check|Uncut Skill Gem|Uncut Spirit Gem|Uncut Support Gem|Engrave)\b",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);
    private static readonly int[] ProtectedKeys = {1, 2, 4, 5, 6, 0x10, 0x11, 0x12, 0x5B, 0x5C};
    private static Input Key(ushort scan, bool release)
    {
        return new Input { Kind=1, Data=new InputData {
            Keyboard=new Keyboard {Scan=scan, Flags=release?10u:8u, Tag=new UIntPtr(0x455650)} } };
    }

    internal static bool HasTooltip(Bitmap image, Point cursor, out List<OcrHit> lines)
    {
        double scale=image.Height/1440.0;
        // Rune panes can sit beyond the entire width of the host item panel.
        // Scan both sides in the same frame so socketed augments win before copy.
        var region=Rectangle.FromLTRB(cursor.X-(int)(1540*scale), cursor.Y-(int)(860*scale),
                                      cursor.X+(int)(1540*scale), cursor.Y+(int)(325*scale));
        lines=OcrText.Read(image, region, Math.Min(2.2, 1.10/scale), wordGap: 23*scale);
        foreach (OcrHit line in lines)
        {
            if (!ItemMarker.IsMatch(line.Text) ||
                Math.Abs(line.Bounds.Left+line.Bounds.Width/2-cursor.X)>490*scale) continue;
            int border=Math.Max(2,(int)(10*scale));
            int left=line.Bounds.Left-border,right=line.Bounds.Right+border;
            int y=line.Bounds.Top+line.Bounds.Height/2;
            if (left<0 || right>=image.Width || y<0 || y>=image.Height) continue;
            Color a=image.GetPixel(left,y), b=image.GetPixel(right,y);
            if (a.R<100 && a.G<96 && a.B<94 && b.R<100 && b.G<96 && b.B<94) return true;
        }
        return false;
    }

    private static bool OverItemPanel(Bitmap image, Point point)
    {
        double scale=image.Height/1440.0;
        Rectangle header;
        string panel;
        if (point.X>=image.Width-900*scale && point.Y>=135*scale && point.Y<=1155*scale)
        {
            header=Rectangle.FromLTRB(image.Width-(int)(725*scale),(int)(45*scale),
                                     image.Width-(int)(165*scale),(int)(125*scale));
            panel="Inventory";
        }
        else if (point.X<=925*scale && point.Y>=130*scale && point.Y<=1180*scale)
        {
            header=Rectangle.FromLTRB(0,(int)(40*scale),(int)(880*scale),(int)(125*scale));
            panel="Stash";
        }
        else return false;
        foreach (OcrHit row in OcrText.Read(image,header,Math.Min(2.2,1.3/scale)))
            if (Regex.IsMatch(row.Text,@"\b"+panel+@"\b",RegexOptions.IgnoreCase)) return true;
        return false;
    }

    private static bool IsStillHere(IntPtr window, int x, int y)
    {
        PointNative cursor;
        return GetForegroundWindow()==window && GetCursorPos(out cursor) &&
            Math.Abs(cursor.X-x)<=4 && Math.Abs(cursor.Y-y)<=4;
    }

    private static bool CanCopy(IntPtr window, int x, int y)
    {
        if (!IsStillHere(window,x,y)) return false;
        foreach (int key in ProtectedKeys)
            if (GetAsyncKeyState(key)<0) return false;
        return true;
    }

    private static DataObject CopyClipboard()
    {
        IDataObject current=Clipboard.GetDataObject();
        if (current==null) return new DataObject();
        var copy=new DataObject();
        foreach (string format in current.GetFormats(false))
        {
            object data=current.GetData(format,false);
            if (data==null) return null;
            if (data is Bitmap) data=new Bitmap((Bitmap)data);
            else if (data is MemoryStream)
            {
                var stream=(MemoryStream)data;
                if (stream.Length>8*1024*1024) return null;
                data=new MemoryStream(stream.ToArray());
            }
            else if (data is string[])
                data=((string[])data).Clone();
            else if (!(data is string) && !(data is byte[]))
                return null;
            copy.SetData(format,false,data);
        }
        return copy;
    }

    private static bool MatchesVisibleItem(string text, List<OcrHit> visible)
    {
        var lines=text.Split(new[]{'\r','\n'},StringSplitOptions.RemoveEmptyEntries);
        if (lines.Length<3 || !lines[1].StartsWith("Rarity:",StringComparison.Ordinal)) return false;
        for (int index=2;index<Math.Min(lines.Length,4);index++)
        {
            string title=OcrText.Normalize(lines[index]);
            if (String.IsNullOrWhiteSpace(title) || title.Length<5) continue;
            foreach (OcrHit hit in visible)
                if (String.Equals(hit.Text,title,StringComparison.OrdinalIgnoreCase)) return true;
        }
        return false;
    }

    private static readonly Regex AugmentEffect = new Regex(
        @"^(Armour|Martial Weapon|Caster Weapon|Weapon|Helmet|Gloves|Boots|Body Armour|Shield|Focus)(?![A-Za-z])",
        RegexOptions.IgnoreCase | RegexOptions.Compiled);

    internal static GroundPriceItem SocketedAugment(List<OcrHit> lines, ExchangePrices prices)
    {
        foreach (OcrHit label in lines)
        {
            string kind;
            if (String.Equals(label.Text, "Rune", StringComparison.OrdinalIgnoreCase)) kind = "Rune";
            else if (String.Equals(label.Text, "Soul Core", StringComparison.OrdinalIgnoreCase)) kind = "Soul Core";
            else continue;
            int center = label.Bounds.Left + label.Bounds.Width / 2;
            int unit = Math.Max(10, label.Bounds.Height);
            OcrHit title = lines.Find(hit => hit.Bounds.Bottom <= label.Bounds.Top &&
                label.Bounds.Top - hit.Bounds.Bottom <= unit * 3 &&
                Math.Abs(hit.Bounds.Left + hit.Bounds.Width / 2 - center) < unit * 2 &&
                (hit.Text.EndsWith(kind, StringComparison.OrdinalIgnoreCase) ||
                 kind == "Soul Core" && hit.Text.StartsWith("Soul Core of ", StringComparison.OrdinalIgnoreCase)) &&
                !String.Equals(hit.Text, kind, StringComparison.OrdinalIgnoreCase));
            if (title == null) continue;
            OcrHit effect = lines.Find(hit => hit.Bounds.Top >= label.Bounds.Bottom &&
                hit.Bounds.Top - label.Bounds.Bottom < unit * 4 &&
                Math.Abs(hit.Bounds.Left + hit.Bounds.Width / 2 - center) < unit * 5 &&
                AugmentEffect.IsMatch(hit.RawText ?? hit.Text));
            if (effect == null) continue;
            string name;
            if (!prices.TryFindHoverName(title.Text, out name))
                name = title.Text;
            return new GroundPriceItem {
                Name=name, Base=name, Rarity="Currency", Count=1, ItemClass=kind+"s",
                Header=title.Bounds, Body=effect.Bounds,
                Effect=Regex.Replace(effect.RawText ?? effect.Text,
                    @"^([A-Za-z ]+?)[^A-Za-z0-9 +:%]+\s*(?=[0-9])", "$1: +")
            };
        }
        return null;
    }

    internal static string TryRead(int x, int y, ExchangePrices prices, out GroundPriceItem ground,
                                   out GroundPriceItem tooltipOnly,out string diagnostic,out TooltipLayout tooltipSpan,
                                   Action<GroundPriceItem, TooltipLayout> preview = null)
    {
        ground=null;
        tooltipOnly=null;
        tooltipSpan=null;
        diagnostic="moving-or-input-held";
        IntPtr window=GetForegroundWindow();
        if (window==IntPtr.Zero || !IsStillHere(window,x,y)) return null;
        string reason;
        List<OcrHit> visible;
        using (GameFrame frame=GameFrame.CaptureReadOnly(out reason))
        {
            if (frame==null) { diagnostic="game-capture-unavailable"; return null; }
            Point? point=frame.CursorInClient();
            if (!point.HasValue) return null;
            bool tooltip=HasTooltip(frame.Image,point.Value,out visible);
            GroundPriceItem shown = VisibleTooltipReader.Read(frame.Image,point.Value,visible,prices);
            GroundPriceItem rune = SocketedAugment(visible,prices);
            TooltipLayout shownLayout = shown == null ? null : frame.TooltipSpan(shown.Header);
            if (rune != null && IsStillHere(window,x,y))
            {
                if (shown == null || Math.Abs(shown.Header.Left - rune.Header.Left) < 45)
                {
                    int center = rune.Header.Left + rune.Header.Width / 2;
                    var hostLines = visible.FindAll(hit => hit.Bounds.Right < center - rune.Header.Width / 2
                                                         || hit.Bounds.Left > center + rune.Header.Width / 2);
                    GroundPriceItem host = VisibleTooltipReader.Read(frame.Image,point.Value,hostLines,prices);
                    shownLayout = host == null ? null : frame.TooltipSpan(host.Header);
                }
                tooltipOnly=rune;
                tooltipSpan=frame.RuneLayout(rune.Header,rune.Body,shownLayout);
                diagnostic="socketed-augment-read";
                return null;
            }
            if (shownLayout != null && preview != null && IsStillHere(window,x,y))
                preview(shown,shownLayout);
            bool itemPanel=shown == null && OverItemPanel(frame.Image,point.Value);
            if (shown == null && !itemPanel)
            {
                ground=GroundPriceReader.Read(frame.Image,point.Value,prices);
                if (ground!=null && IsStillHere(window,x,y))
                { diagnostic="ground-tooltip-read"; tooltipSpan=frame.TooltipSpan(ground.Header); return null; }
                ground=null;
            }
            string text=null;
            if ((tooltip || shown != null || itemPanel) && CanCopy(window,x,y))
                text=CopyNative(window,x,y,itemPanel,visible,out diagnostic);
            else if (!tooltip && !itemPanel)
                diagnostic="no-tooltip-markers";
            if (text!=null)
            {
                string[] names = text.Split(new[] { "\r\n", "\n" }, StringSplitOptions.None);
                string title = names.Length > 2 ? OcrText.Normalize(names[2]) : "";
                string basis = names.Length > 3 ? OcrText.Normalize(names[3]) : "";
                tooltipSpan = frame.CopiedTooltipSpan(title,basis,visible);
                if (tooltipSpan == null && shown != null &&
                    String.Equals(OcrText.Normalize(shown.Name), title, StringComparison.OrdinalIgnoreCase))
                    tooltipSpan = shownLayout;
                return text;
            }
            if (!IsStillHere(window,x,y)) return null;
            tooltipOnly=shown;
            if (tooltipOnly!=null)
            {
                if (IsStillHere(window,x,y))
                {
                    diagnostic="visible-tooltip-read/"+diagnostic;
                    tooltipSpan=shownLayout;
                }
                else tooltipOnly=null;
            }
            return null;
        }
    }

    private static string CopyNative(IntPtr window,int x,int y,bool itemPanel,List<OcrHit> visible,
        out string diagnostic)
    {
        diagnostic="native-input-unavailable";
        uint process;
        uint thread=GetWindowThreadProcessId(window,out process);
        IntPtr layout=GetKeyboardLayout(thread);
        ushort control=(ushort)MapVirtualKeyEx(0xA2,0,layout), copy=(ushort)MapVirtualKeyEx(0x43,0,layout);
        if (control==0 || copy==0 || !CanCopy(window,x,y)) return null;
        Input[] chord={Key(control,false),Key(copy,false),Key(copy,true),Key(control,true)};

        diagnostic="clipboard-unavailable";
        uint sequence=GetClipboardSequenceNumber();
        DataObject saved;
        try { saved=CopyClipboard(); }
        catch (ExternalException) { return null; }
        if (saved==null || sequence!=GetClipboardSequenceNumber() || !CanCopy(window,x,y)) return null;
        uint owned=0;
        diagnostic="native-copy-no-reply";
        try
        {
            int bytes=Marshal.SizeOf(typeof(Input));
            uint sent=SendInput((uint)chord.Length,chord,bytes);
            if (sent!=chord.Length)
            {
                if (sent>0) SendInput(2,new[]{Key(copy,true),Key(control,true)},bytes);
                return null;
            }
            for (int poll=0;poll<16;poll++)
            {
                Thread.Sleep(12);
                uint tick=GetClipboardSequenceNumber();
                if (tick==sequence) continue;
                IntPtr owner=GetClipboardOwner();
                uint ownerPid=0;
                bool gameOwns=owner!=IntPtr.Zero && GetWindowThreadProcessId(owner,out ownerPid)!=0 &&
                    ownerPid==process;
                if (gameOwns) owned=tick;
                diagnostic="copy-was-not-item-text";
                string text=Clipboard.GetText(TextDataFormat.UnicodeText);
                if (!CanCopy(window,x,y) || tick!=GetClipboardSequenceNumber() ||
                    text.Length>32768 || !text.StartsWith("Item Class:",StringComparison.Ordinal)) return null;

                // Some clipboard providers forward the game's copy through a
                // different owner window. Require a matching visible title.
                bool itemText=Regex.IsMatch(text,@"\AItem Class: [^\r\n]+\r?\nRarity: [^\r\n]+\r?\n[^\r\n]+");
                if (!itemText || (!gameOwns && !itemPanel && !MatchesVisibleItem(text,visible)))
                { diagnostic="clipboard-forwarded-without-visible-match"; return null; }
                owned=tick;
                diagnostic=gameOwns?"native-item-copied":"native-item-copied-via-provider";
                return text;
            }
            return null;
        }
        catch (ExternalException) { return null; }
        finally
        {
            if (owned!=0 && GetClipboardSequenceNumber()==owned)
            {
                try
                {
                    if (saved.GetFormats(false).Length==0) Clipboard.Clear();
                    else Clipboard.SetDataObject(saved,true,4,10);
                }
                catch (ExternalException) { }
            }
        }
    }
}

internal static class EviMarketHover
{
    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length < 1 || args.Length > 2) return 2;
        bool native = args.Length == 2 && args[1] == "--full-item";
        GameFrame.SetDpiAwareness();
        Console.InputEncoding = new UTF8Encoding(false);
        Console.OutputEncoding = new UTF8Encoding(false);
        var json = new JavaScriptSerializer();
        string line;
        DateTime lastSnapshot = DateTime.MinValue;
        DateTime lastItems = DateTime.MinValue;
        string itemsPath=Path.Combine(Path.GetDirectoryName(Path.GetFullPath(args[0])),"trade2-items.json");
        ExchangePrices prices = null;
        while ((line = Console.ReadLine()) != null)
        {
            string output = "null";
            try
            {
                string[] coords = line.Split(' ');
                int x, y;
                bool stream = coords.Length == 3 && coords[2] == "preview";
                if ((coords.Length == 2 || stream) && Int32.TryParse(coords[0], out x) && Int32.TryParse(coords[1], out y))
                {
                    DateTime version = File.GetLastWriteTimeUtc(args[0]);
                    DateTime itemsVersion=File.GetLastWriteTimeUtc(itemsPath);
                    if (prices == null || version != lastSnapshot || itemsVersion!=lastItems)
                    {
                        prices = new ExchangePrices(args[0]);
                        prices.LoadEquipment(itemsPath);
                        lastSnapshot = version;
                        lastItems=itemsVersion;
                    }
                    string diagnostic = "legacy";
                    GroundPriceItem ground=null;
                    GroundPriceItem tooltip=null;
                    TooltipLayout tooltipSpan=null;
                    Action<GroundPriceItem, TooltipLayout> preview = null;
                    if (stream)
                        preview = (item, layout) => {
                            Console.WriteLine(json.Serialize(new { preview = true, tooltip = item, tooltipSpan = layout }));
                            Console.Out.Flush();
                        };
                    string text = native ? NativeItemCopy.TryRead(x,y,prices,out ground,out tooltip,out diagnostic,out tooltipSpan,preview) : null;
                    if (!String.IsNullOrEmpty(text)) output = json.Serialize(new { itemText=text, diagnostic, tooltipSpan });
                    else if (ground!=null) output=json.Serialize(new { ground, diagnostic, tooltipSpan });
                    else if (tooltip!=null) output=json.Serialize(new { tooltip, diagnostic, tooltipSpan });
                    else if (native) output = json.Serialize(new { diagnostic });
                    Point? relative = text == null && ground==null && tooltip==null ? GameFrame.CurrentRelative(x, y) : null;
                    if (relative.HasValue)
                    {
                        CopiedPriceItem item = HoverPriceReader.Capture(relative.Value, prices, Rectangle.Empty);
                        string known;
                        if (item != null && prices.TryFindHoverName(item.Name, out known))
                            output = json.Serialize(new { name=known, count=item.Count, uniqueBase=prices.UniqueBase(known), diagnostic });
                    }
                }
            }
            catch (Exception error)
            {
                if (error is OutOfMemoryException) throw; Console.Error.WriteLine(error.GetType().Name);
            }
            Console.WriteLine(output);
            Console.Out.Flush();
        }
        return 0;
    }
}
