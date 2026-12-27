using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.Text.RegularExpressions;

internal static class HoverPriceReader
{
    private static readonly Regex StackLabel=new Regex(@"\bST[A4]CK\s+S[I1]ZE\b",RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
    private static readonly Regex StackFraction=new Regex(@"^([\d,]+)\s*/\s*[\d,]+$",RegexOptions.CultureInvariant);
    private static readonly Regex ReadStack=new Regex(@"\bST[A4]CK\s+S[I1]ZE\s*[:.]?\s*([\d,]+)\s*/\s*[\d,]+",
        RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);

    internal static bool IsInventoryGrid(Point cursor,Size game)
    {
        double scale=game.Height/1440.0;
        return cursor.X>=game.Width-884*scale && cursor.X<game.Width-12*scale &&
            cursor.Y>=780*scale && cursor.Y<=1140*scale;
    }

    internal static bool SameHover(Point first,Point second)
    {
        return Math.Abs(first.X-second.X)<=5 && Math.Abs(first.Y-second.Y)<=5;
    }

    internal static CopiedPriceItem Capture(Point expected,ExchangePrices prices,Rectangle excluded)
    {
        string reason;
        using(GameFrame frame=GameFrame.CaptureReadOnly(out reason))
        {
            if(frame==null) return null;
            Point? cursor=frame.CursorInClient();
            if(!cursor.HasValue || !SameHover(expected,cursor.Value)) return null;
            return Read(frame.Image,cursor.Value,prices,excluded);
        }
    }

    internal static CopiedPriceItem Read(Bitmap image,Point cursor,ExchangePrices prices,Rectangle excluded)
    {
        if(prices==null || !IsInventoryGrid(cursor,image.Size)) return null;
        double scale=image.Height/1440.0;
        double zoom=Math.Min(3,1.2/scale);
        var header=Rectangle.FromLTRB(image.Width-(int)(672*scale),(int)(46*scale),
            image.Width-(int)(190*scale),(int)(125*scale));
        bool inventory=false;
        foreach(OcrHit hit in OcrText.Read(image,header,zoom))
            if(String.Equals(hit.Text,"Inventory",StringComparison.OrdinalIgnoreCase))
            {
                inventory=true;
                break;
            }
        if(!inventory) return null;

        var region=Rectangle.FromLTRB(cursor.X-(int)(510*scale),cursor.Y-(int)(425*scale),
            cursor.X+(int)(510*scale),cursor.Y+(int)(45*scale));
        List<OcrHit> lines=OcrText.Read(image,region,zoom,wordGap:28*scale);
        OcrHit selected=null;
        int count=1;
        int bestDistance=Int32.MaxValue;
        foreach(OcrHit line in lines)
        {
            if(excluded.IntersectsWith(line.Bounds)) continue;
            Rectangle stackBounds;
            int parsed;
            if(!TryReadStack(line,lines,scale,out stackBounds,out parsed)) continue;
            Point stackCenter=Center(stackBounds);
            if(Math.Abs(stackCenter.X-cursor.X)>335*scale || stackCenter.Y>cursor.Y+36*scale) continue;
            foreach(OcrHit title in lines)
            {
                if(excluded.IntersectsWith(title.Bounds)) continue;
                Point center=Center(title.Bounds);
                int vertical=stackCenter.Y-center.Y;
                if(vertical<12*scale || vertical>68*scale || Math.Abs(center.X-stackCenter.X)>52*scale ||
                    !LooksLikeTitle(image,title.Bounds)) continue;
                int distance=Math.Abs(center.X-cursor.X)+Math.Abs(stackBounds.Bottom-cursor.Y);
                if(distance>=bestDistance) continue;
                selected=title;
                bestDistance=distance;
                count=parsed;
            }
        }

        if(selected!=null) return Item(prices,selected.Text,count);

        // Some exchange items have no readable stack line. Only show a price
        // when the exact item name is indexed and sits on a tooltip title strip.
        foreach(OcrHit title in lines)
        {
            string known;
            if(excluded.IntersectsWith(title.Bounds)) continue;
            Point center=Center(title.Bounds);
            if(Math.Abs(center.X-cursor.X)>300*scale || center.Y>cursor.Y+25*scale ||
                !prices.TryFindHoverName(title.Text,out known) || !LooksLikeTitle(image,title.Bounds)) continue;
            int distance=Math.Abs(center.X-cursor.X)+Math.Abs(center.Y-cursor.Y);
            if(distance>=bestDistance) continue;
            selected=title;
            bestDistance=distance;
        }
        return selected==null?null:Item(prices,selected.Text,1);
    }

    private static bool TryReadStack(OcrHit label,List<OcrHit> lines,double scale,out Rectangle bounds,out int count)
    {
        bounds=label.Bounds;
        count=0;
        string text=label.RawText??label.Text;
        Match match=ReadStack.Match(text);
        if(!match.Success && StackLabel.IsMatch(text))
        {
            foreach(OcrHit part in lines)
            {
                if(part.Bounds.Left<label.Bounds.Right-(int)(6*scale) ||
                    part.Bounds.Left>label.Bounds.Right+(int)(48*scale) ||
                    Math.Abs(Center(part.Bounds).Y-Center(label.Bounds).Y)>11*scale) continue;
                match=StackFraction.Match((part.RawText??part.Text).Trim());
                if(match.Success)
                {
                    bounds=Rectangle.Union(label.Bounds,part.Bounds);
                    break;
                }
            }
        }
        return match.Success && Int32.TryParse(match.Groups[1].Value.Replace(",",""),NumberStyles.None,
            CultureInfo.InvariantCulture,out count) && count>0;
    }

    private static CopiedPriceItem Item(ExchangePrices prices,string text,int count)
    {
        string known;
        bool match=prices.TryFindHoverName(text,out known);
        return new CopiedPriceItem { Name=match?known:text,Rarity="Currency",Count=count,FromHover=true };
    }

    private static Point Center(Rectangle box)
    {
        return new Point(box.Left+box.Width/2,box.Top+box.Height/2);
    }

    private static bool LooksLikeTitle(Bitmap image,Rectangle box)
    {
        if(box.Width<22*image.Height/1440.0 || box.Height<7*image.Height/1440.0) return false;
        double scale=image.Height/1440.0;
        int pad=Math.Max(3,(int)(12*scale));
        int y=box.Top+box.Height/2;
        if(box.Left-pad<0 || box.Right+pad>=image.Width || y<0 || y>=image.Height) return false;
        Color left=image.GetPixel(box.Left-pad,y),right=image.GetPixel(box.Right+pad,y);
        return Dim(left) && Dim(right);
    }

    private static bool Dim(Color color)
    {
        return color.R<120 && color.G<110 && color.B<100;
    }
}
