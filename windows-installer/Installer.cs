using System.Diagnostics;
using System.Reflection;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace LocalAiHub.Setup;

internal sealed class Installer : IDisposable
{
    private const string Repository = "https://github.com/Harfusha/local-ai-hub.git";
    private readonly string scratch = Directory.CreateTempSubdirectory("LocalAIHubSetup-").FullName;
    private readonly Action<string> writeLog;
    private readonly object logLock = new();
    private StreamWriter? logWriter;
    private string? git;
    private string? python;
    private string Source => Path.Combine(scratch, "source");
    private string Work => Path.Combine(scratch, "work");
    internal static string Revision { get; } = Assembly.GetExecutingAssembly()
        .GetCustomAttributes<AssemblyMetadataAttribute>().Single(item => item.Key == "HubRevision").Value!;
    internal string? LogPath { get; }
    internal string? LogError { get; private set; }

    internal Installer(Action<string> writeLog, string? smokeLogDirectory = null)
    {
        this.writeLog = writeLog;
        var name = $"setup-{DateTime.UtcNow:yyyyMMdd-HHmmss}-{Guid.NewGuid():N}.log";
        var directories = smokeLogDirectory is null ? new[] {
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Local AI Hub", "Setup logs"),
            Path.GetTempPath(),
        } : new[] { smokeLogDirectory };
        foreach (var directory in directories)
        {
            if (!Path.IsPathFullyQualified(directory)) continue;
            try
            {
                Directory.CreateDirectory(directory);
                var path = Path.Combine(directory, name);
                logWriter = new StreamWriter(new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.ReadWrite), new UTF8Encoding(false)) { AutoFlush = true };
                LogPath = path;
                LogError = null;
                break;
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException)
            {
                LogError = error.Message;
            }
        }
    }

    internal void RecordLog(string message)
    {
        lock (logLock)
        {
            if (logWriter is null) return;
            try { logWriter.WriteLine($"{DateTimeOffset.Now:O} {message}"); }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException)
            {
                LogError = error.Message;
                try { logWriter.Dispose(); } catch (IOException) { }
                logWriter = null;
            }
        }
    }

    internal void SaveLog(string destination)
    {
        lock (logLock)
        {
            if (LogPath is not string path)
                throw new InvalidOperationException("The complete setup log is unavailable.");
            if (string.Equals(Path.GetFullPath(destination), Path.GetFullPath(path), StringComparison.OrdinalIgnoreCase))
                return;
            logWriter?.Flush();
            // The writer stays open while setup runs. Readers must allow its
            // write access as well as being allowed by the writer's share mode.
            using var source = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
            using var target = new FileStream(destination, FileMode.Create, FileAccess.Write, FileShare.Read);
            source.CopyTo(target);
        }
    }

    internal async Task<JsonObject> ProbeHardware()
    {
        var powershell = Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "powershell.exe");
        const string query = """
            [Console]::OutputEncoding = [Text.Encoding]::UTF8
            $cpu = Get-CimInstance Win32_Processor -OperationTimeoutSec 4 -ErrorAction SilentlyContinue | Select-Object -First 1
            $system = Get-CimInstance Win32_ComputerSystem -OperationTimeoutSec 4 -ErrorAction SilentlyContinue
            $adapters = @(Get-CimInstance Win32_VideoController -OperationTimeoutSec 4 -ErrorAction SilentlyContinue |
                Where-Object Name)
            $graphics = @($adapters | Where-Object PNPDeviceID -Like 'PCI\*' | Select-Object -ExpandProperty Name -Unique)
            [pscustomobject]@{
                cpu = $cpu.Name
                ram_gib = [Math]::Round($system.TotalPhysicalMemory / 1GB, 1)
                gpus = $graphics
                other_adapters = @($adapters | Where-Object PNPDeviceID -NotLike 'PCI\*').Count
            } | ConvertTo-Json -Compress
            """;
        var result = await Run(powershell, scratch, ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", query],
            live: false, timeout: TimeSpan.FromSeconds(15));
        if (result.Code != 0)
            throw new InvalidOperationException("Windows could not query hardware information.");
        return JsonNode.Parse(result.Output)!.AsObject();
    }

    internal async Task Prepare()
    {
        writeLog("Checking required software: Git and Python.");
        git = FindGit();
        if (git is null)
        {
            await InstallPackage("Git.Git", "Git");
            git = FindGit() ?? throw new InvalidOperationException("Git is installed but unavailable. Reopen this installer.");
        }
        writeLog("Git is available.");
        python = await FindPython();
        if (python is null)
        {
            await InstallPackage("Python.Python.3.14", "Python 3.14");
            python = await FindPython() ?? throw new InvalidOperationException("Python is installed but unavailable. Reopen this installer.");
        }
        writeLog("A supported Python is available.");
        FolderInPath(git);
        Directory.CreateDirectory(Source);
        Directory.CreateDirectory(Work);
        if (!Directory.Exists(Path.Combine(Source, ".git")))
            await Git("init", "--quiet");
        var head = await Run(git, Source, ["rev-parse", "--verify", "HEAD"], false);
        if (head.Code != 0 || head.Output.Trim() != Revision)
        {
            writeLog($"Downloading release source {Revision[..12]}…");
            await Git("fetch", "--quiet", "--depth=1", "--no-tags", Repository, Revision);
            await Git("checkout", "--quiet", "--detach", "FETCH_HEAD");
        }
        await VerifySource();
        writeLog("Release source verified.");
    }

    internal async Task<JsonObject> Request(string action, JsonObject request)
    {
        await VerifySource();
        var input = Path.Combine(Work, "request.json");
        var output = Path.Combine(Work, "result.json");
        File.Delete(output);
        await File.WriteAllTextAsync(input, request.ToJsonString());
        var result = await Run(python!, Source,
            ["-I", "-u", Path.Combine(Source, "tools", "windows_setup.py"), action, input, output, "--revision", Revision]);
        if (!File.Exists(output))
            throw new InvalidOperationException($"Setup returned exit code {result.Code} without a result. See the installation log.");
        var response = JsonNode.Parse(await File.ReadAllTextAsync(output))!.AsObject();
        if (response["error"] is JsonNode error)
            throw new InvalidOperationException(error.GetValue<string>());
        if (result.Code != 0 && action != "install")
            throw new InvalidOperationException($"Setup returned exit code {result.Code}. See the installation log.");
        if (result.Code != 0)
        {
            response["status"] = "failed";
            response["exit_code"] = result.Code;
            response["needs_repair"] = true;
        }
        return response;
    }

    private async Task VerifySource()
    {
        if (!Regex.IsMatch(Revision, "^[0-9a-f]{40}$"))
            throw new InvalidOperationException("This installer has no valid release revision.");
        var head = await Git("rev-parse", "--verify", "HEAD");
        var status = await Git("status", "--porcelain=v1", "--untracked-files=all");
        if (head.Trim() != Revision || status.Trim().Length != 0)
            throw new InvalidOperationException("Setup source does not match the clean release checkpoint. Close the wizard and try again.");
    }

    private async Task<string> Git(params string[] args)
    {
        var result = await Run(git!, Source, ["-c", $"core.hooksPath={Path.Combine(scratch, "no-hooks")}", .. args], false);
        if (result.Code != 0)
            throw new InvalidOperationException($"Git {args[0]} failed. {result.Output.Trim()}");
        return result.Output;
    }

    private async Task InstallPackage(string id, string name)
    {
        var winget = FindExecutable("winget.exe", allowAlias: true)
            ?? throw new InvalidOperationException("Windows App Installer (winget) is unavailable. Enable App Installer, then retry.");
        writeLog($"Installing required component: {name}…");
        var result = await Run(winget, scratch, [
            "install", "--source", "winget", "--id", id, "--exact", "--silent",
            "--accept-source-agreements", "--accept-package-agreements", "--disable-interactivity",
        ]);
        if (result.Code != 0)
            throw new InvalidOperationException($"{name} could not be installed (winget exit code {result.Code}). See the installation log.");
    }

    private static string? FindGit()
    {
        var locations = new[] {
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs"),
        };
        return FindExecutable("git.exe") ?? locations.Select(path => Path.Combine(path, "Git", "cmd", "git.exe")).FirstOrDefault(File.Exists);
    }

    private async Task<string?> FindPython()
    {
        var pythonRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Python");
        var programFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        var versions = new[] { "314", "313", "312", "311" };
        var candidates = new[] { FindExecutable("python.exe") }
            .Concat(versions.Select(version => Path.Combine(pythonRoot, $"Python{version}", "python.exe")))
            .Concat(versions.Select(version => Path.Combine(programFiles, $"Python{version}", "python.exe")));
        foreach (var candidate in candidates.OfType<string>().Distinct(StringComparer.OrdinalIgnoreCase).Where(File.Exists))
        {
            var result = await Run(candidate, scratch,
                ["-I", "-c", "import sys, venv, ensurepip; raise SystemExit(sys.version_info < (3, 11))"], false);
            if (result.Code == 0)
                return candidate;
        }
        var launcher = FindExecutable("py.exe", allowAlias: true);
        if (launcher is not null)
        {
            var result = await Run(launcher, scratch, ["-3", "-I", "-c",
                "import sys, venv, ensurepip; print(sys.executable); raise SystemExit(sys.version_info < (3, 11))"], false);
            if (result.Code == 0 && File.Exists(result.Output.Trim()))
                return result.Output.Trim();
        }
        return null;
    }

    private static string? FindExecutable(string name, bool allowAlias = false)
    {
        var path = Environment.GetEnvironmentVariable("PATH") ?? "";
        var aliases = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Microsoft", "WindowsApps");
        foreach (var folder in path.Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries).Append(aliases))
        {
            var clean = folder.Trim('"');
            if (!Path.IsPathFullyQualified(clean) || !allowAlias && clean.Contains("WindowsApps", StringComparison.OrdinalIgnoreCase))
                continue;
            var candidate = Path.Combine(clean, name);
            if (File.Exists(candidate))
                return candidate;
        }
        return null;
    }

    private static void FolderInPath(string executable)
    {
        Environment.SetEnvironmentVariable("PATH", $"{Path.GetDirectoryName(executable)};{Environment.GetEnvironmentVariable("PATH")}");
    }

    private async Task<(int Code, string Output)> Run(string executable, string directory, string[] arguments,
        bool live = true, TimeSpan? timeout = null)
    {
        var start = new ProcessStartInfo(executable) {
            WorkingDirectory = directory, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true, RedirectStandardInput = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8,
        };
        foreach (var argument in arguments)
            start.ArgumentList.Add(argument);
        start.Environment["PYTHONUTF8"] = "1";
        start.Environment["GIT_TERMINAL_PROMPT"] = "0";
        // A caller's repository overrides must never redirect staging into another checkout.
        foreach (string key in new[] { "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
            "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG_COUNT" })
            start.Environment.Remove(key);
        using var process = Process.Start(start) ?? throw new InvalidOperationException($"Cannot start {executable}.");
        process.StandardInput.Close();
        var output = new StringBuilder();
        async Task Read(StreamReader reader)
        {
            while (await reader.ReadLineAsync().ConfigureAwait(false) is string line)
            {
                if (live) writeLog(line);
                else lock (output) output.AppendLine(line);
            }
        }
        using var limit = new CancellationTokenSource();
        if (timeout is TimeSpan duration) limit.CancelAfter(duration);
        var streams = Task.WhenAll(Read(process.StandardOutput), Read(process.StandardError));
        try { await process.WaitForExitAsync(limit.Token); }
        catch (OperationCanceledException) when (limit.IsCancellationRequested)
        {
            if (!process.HasExited) process.Kill(entireProcessTree: true);
            await process.WaitForExitAsync();
            await streams;
            throw new InvalidOperationException("Hardware detection timed out.");
        }
        await streams;
        return (process.ExitCode, output.ToString());
    }

    public void Dispose()
    {
        lock (logLock)
        {
            try { logWriter?.Dispose(); }
            catch (IOException) { }
            logWriter = null;
        }
        try { Directory.Delete(scratch, recursive: true); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }
}
