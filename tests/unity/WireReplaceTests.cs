using System;
using System.IO;
using GameQaKit.Unity;

internal static class GameQaKitFileFaults
{
    internal static int Code, Remaining, Calls;
    internal static string ReplacedSource, ReplacedDestination;
    private sealed class NativeFailure : IOException
    {
        internal NativeFailure(int code) : base("Injected native file replacement failure")
        { HResult=unchecked((int)0x80070000)|code; }
    }
    internal static void Replace(string source,string destination,string backup)
    {
        Calls++;
        if(Remaining-- > 0) throw new NativeFailure(Code);
        // Observe the successful system boundary without introducing unrelated real I/O faults.
        ReplacedSource=source;
        ReplacedDestination=destination;
    }
}

internal static class WireReplaceTests
{
    private static void Check(bool value,string message)
    { if(!value) throw new Exception(message); }
    public static int Main(string[] args)
    {
        string path=Path.Combine(args[0],"status.json");
        foreach(int code in new int[]{5,32,33,1175})
        {
            File.WriteAllText(path,"old");
            GameQaKitFileFaults.Code=code;
            GameQaKitFileFaults.Remaining=1;
            GameQaKitFileFaults.Calls=0;
            Wire.Write(path,System.Text.Encoding.UTF8.GetBytes("new"));
            Check(GameQaKitFileFaults.ReplacedSource==path+".part" && GameQaKitFileFaults.ReplacedDestination==path,
                  "transient replacement did not reach the correct system boundary: "+code);
            Check(File.ReadAllText(path+".part")=="new","staged replacement bytes differ");
            Check(GameQaKitFileFaults.Calls==2,"unexpected transient attempt count: "+code);
            File.Delete(path+".part");
        }
        foreach(int code in new int[]{1175,1176,2})
        {
            File.WriteAllText(path,"old");
            GameQaKitFileFaults.Code=code;
            GameQaKitFileFaults.Remaining=100;
            GameQaKitFileFaults.Calls=0;
            try
            {
                Wire.Write(path,System.Text.Encoding.UTF8.GetBytes("new"));
                throw new Exception("persistent failure incorrectly reported success");
            }
            catch(IOException error)
            {
                Check((System.Runtime.InteropServices.Marshal.GetHRForException(error)&0xffff)==code,
                      "original native error was not preserved");
            }
            Check(GameQaKitFileFaults.Calls==(code==1175 ? 8 : 1),"retry budget or error classification changed");
            Check(File.ReadAllText(path)=="old","persistent failure changed original destination");
            File.Delete(path+".part");
        }
        Console.WriteLine("Wire replacement assertions: passed");
        return 0;
    }
}
