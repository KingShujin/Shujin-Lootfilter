using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.WindowsRuntime;
using System.Threading;
using Windows.Globalization;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;

internal sealed class OcrHit
{
    internal string Text;
    internal string RawText;
    internal Rectangle Bounds;
    public override string ToString() { return Text+" at "+Bounds; }
}

internal static class OcrText
{
    private enum InkFilter { Any, Party, White, DeathTitle }
    // A WinRT OCR engine accepts only one recognition at a time. Each reader owns its instance.
    private static readonly ThreadLocal<OcrEngine> Engine=new ThreadLocal<OcrEngine>(CreateEngine);

    private static OcrEngine CreateEngine()
    {
        foreach (Language language in OcrEngine.AvailableRecognizerLanguages)
            if (language.LanguageTag.StartsWith("en",StringComparison.OrdinalIgnoreCase))
                return OcrEngine.TryCreateFromLanguage(language);
        return null;
    }

    internal static string Normalize(string text)
    {
        if (String.IsNullOrWhiteSpace(text)) return null;
        char[] chars=text.Replace('_',' ').Replace('\u2019','\'').ToCharArray();
        for (int i=0;i<chars.Length;i++) if (!Char.IsLetterOrDigit(chars[i]) && chars[i]!='\'' && chars[i]!='-') chars[i]=' ';
        return String.Join(" ",new String(chars).Split((char[])null,StringSplitOptions.RemoveEmptyEntries));
    }

    internal static List<OcrHit> Read(Bitmap image,Rectangle region,double zoom,bool partyInkOnly=false,
        double wordGap=Double.PositiveInfinity)
    {
        return ReadCore(image,region,zoom,wordGap,partyInkOnly?InkFilter.Party:InkFilter.Any);
    }

    internal static List<OcrHit> ReadWhiteInk(Bitmap image,Rectangle region,double zoom)
    {
        return ReadCore(image,region,zoom,Double.PositiveInfinity,InkFilter.White);
    }

    internal static bool DeathTitleInk(int red,int green,int blue)
    {
        return red>=96 && red>=green+60 && red>=blue+60 && green<90 && blue<90;
    }

    internal static List<OcrHit> ReadDeathTitleInk(Bitmap image,Rectangle region,double zoom)
    {
        return ReadCore(image,region,zoom,Double.PositiveInfinity,InkFilter.DeathTitle);
    }

    private static List<OcrHit> ReadCore(Bitmap image,Rectangle region,double zoom,double wordGap,InkFilter filter)
    {
        var hits=new List<OcrHit>();
        if (image==null || zoom<.5 || zoom>5 || Double.IsNaN(zoom)) return hits;
        region.Intersect(new Rectangle(Point.Empty,image.Size));
        if (region.Width<4 || region.Height<4) return hits;
        OcrEngine engine;
        try { engine=Engine.Value; } catch { return hits; }
        if (engine==null) return hits;
        int w=(int)Math.Ceiling(region.Width*zoom),h=(int)Math.Ceiling(region.Height*zoom),pad=10;
        if (w+2*pad>OcrEngine.MaxImageDimension || h+2*pad>OcrEngine.MaxImageDimension) return hits;
        int stride=w+2*pad,lines=h+2*pad;
        byte[] gray=new byte[stride*lines];
        for(int i=0;i<gray.Length;i++) gray[i]=255;
        BitmapData bits=null;
        try
        {
            bits=image.LockBits(region,ImageLockMode.ReadOnly,PixelFormat.Format32bppArgb);
            byte[] row=new byte[region.Width*4]; int previous=-1;
            for(int y=0;y<h;y++)
            {
                int sy=Math.Min(region.Height-1,(int)(y/zoom));
                if (sy!=previous) { Marshal.Copy(IntPtr.Add(bits.Scan0,sy*bits.Stride),row,0,row.Length); previous=sy; }
                int target=(pad+y)*stride+pad;
                for(int x=0;x<w;x++)
                {
                    int src=4*Math.Min(region.Width-1,(int)(x/zoom));
                    int blue=row[src], green=row[src+1], red=row[src+2];
                    int light=Math.Max(blue,Math.Max(green,red));
                    if (filter==InkFilter.Party)
                        light=PoE2Vision.PartyInk(red,green,blue)?Math.Min(255,light+78):0;
                    else if(filter==InkFilter.White)
                    {
                        int darkest=Math.Min(blue,Math.Min(green,red));
                        light=darkest>=135 && light-darkest<=45?darkest:0;
                    }
                    else if(filter==InkFilter.DeathTitle)
                        light=DeathTitleInk(red,green,blue)?255:0;
                    gray[target+x]=(byte)(255-light);
                }
            }
        }
        finally { if(bits!=null) image.UnlockBits(bits); }
        try
        {
            using(var bitmap=new SoftwareBitmap(BitmapPixelFormat.Gray8,stride,lines))
            {
                bitmap.CopyFromBuffer(gray.AsBuffer());
                OcrResult result=engine.RecognizeAsync(bitmap).AsTask().GetAwaiter().GetResult();
                if(result==null) return hits;
                foreach(OcrLine line in result.Lines)
                {
                    var words=new List<string>();
                    double left=Double.MaxValue,top=Double.MaxValue,right=0,bottom=0,previousRight=0;
                    foreach(OcrWord word in line.Words)
                    {
                        var r=word.BoundingRect;
                        if(words.Count>0 && r.X-previousRight>wordGap*zoom)
                        {
                            AddHit(hits,String.Join(" ",words),region,zoom,pad,left,top,right,bottom);
                            words.Clear();
                            left=top=Double.MaxValue; right=bottom=0;
                        }
                        words.Add(word.Text);
                        left=Math.Min(left,r.X); top=Math.Min(top,r.Y); right=Math.Max(right,r.X+r.Width); bottom=Math.Max(bottom,r.Y+r.Height);
                        previousRight=r.X+r.Width;
                    }
                    if(words.Count>0)
                        AddHit(hits,Double.IsPositiveInfinity(wordGap)?line.Text:String.Join(" ",words),
                            region,zoom,pad,left,top,right,bottom);
                }
            }
        }
        catch(COMException) { }
        catch(InvalidOperationException) { }
        catch(ArgumentException) { }
        catch(NotSupportedException) { }
        return hits;
    }

    private static void AddHit(List<OcrHit> hits,string rawText,Rectangle region,double zoom,int pad,
        double left,double top,double right,double bottom)
    {
        string text=Normalize(rawText);
        var bounds=Rectangle.FromLTRB(region.Left+(int)Math.Floor((left-pad)/zoom),
            region.Top+(int)Math.Floor((top-pad)/zoom),region.Left+(int)Math.Ceiling((right-pad)/zoom),
            region.Top+(int)Math.Ceiling((bottom-pad)/zoom));
        bounds.Intersect(region);
        if(!String.IsNullOrEmpty(text) && bounds.Width>0 && bounds.Height>0)
            hits.Add(new OcrHit { Text=text,RawText=rawText,Bounds=bounds });
    }
}
