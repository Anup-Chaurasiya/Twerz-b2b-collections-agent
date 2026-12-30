// .NET Framework 4.x Windows Service Control Manager host.
using System;
using System.Diagnostics;
using System.IO;
using System.ServiceProcess;
using System.Threading;

sealed class TwerzDaily : ServiceBase
{
    readonly string python, state;
    readonly ManualResetEvent stopping = new ManualResetEvent(false);
    Thread worker;

    TwerzDaily(string runtime, string checkpoint)
    {
        ServiceName = "TwerzDaily";
        CanShutdown = true;
        AutoLog = false;
        python = Path.GetFullPath(runtime);
        state = Path.GetFullPath(checkpoint);
    }

    int RunOnce()
    {
        var info = new ProcessStartInfo(python, "-I -B -m twerz.tally_daily once \"" + state + "\"");
        info.WorkingDirectory = Path.GetDirectoryName(python);
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        using (var child = Process.Start(info))
        {
            for (int n = 0; n < 180; n++)
            {
                if (child.WaitForExit(500)) return child.ExitCode;
                if (stopping.WaitOne(0)) break;
            }
            try { child.Kill(); } catch (InvalidOperationException) { }
            child.WaitForExit(5000);
            return 1;
        }
    }

    void MonitorDevice()
    {
        int delay = 1;
        while (!stopping.WaitOne(0))
        {
            int result;
            try { result = RunOnce(); }
            catch (Exception) { result = 1; }
            if (stopping.WaitOne(0)) return;
            if (result == 2)
            {
                ExitCode = 5;
                ThreadPool.QueueUserWorkItem(delegate { Stop(); });
                return;
            }
            if (result != 0 && delay == 1)
            {
                try { EventLog.WriteEntry("Daily sync interrupted. Check device and company.", EventLogEntryType.Warning); }
                catch (Exception) { /* Restricted account may lack event log access. */ }
            }
            int minutes = result == 0 ? 5 : delay;
            delay = result == 0 ? 1 : Math.Min(delay * 2, 60);
            if (stopping.WaitOne(TimeSpan.FromMinutes(minutes))) return;
        }
    }

    protected override void OnStart(string[] args)
    {
        stopping.Reset();
        worker = new Thread(MonitorDevice);
        worker.IsBackground = true;
        worker.Start();
    }

    protected override void OnStop()
    {
        stopping.Set();
        if (worker != null) worker.Join(10000);
    }

    protected override void OnShutdown() { OnStop(); }

    static int Main(string[] args)
    {
        if (args.Length != 2 && !(args.Length == 3 && args[2] == "--once")) return 2;
        using (var service = new TwerzDaily(args[0], args[1]))
        {
            if (args.Length == 3) return service.RunOnce();
            ServiceBase.Run(service);
        }
        return 0;
    }
}
