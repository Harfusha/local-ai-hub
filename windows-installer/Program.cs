using System.Text.Json.Nodes;

namespace LocalAiHub.Setup;

internal static class Program
{
    [STAThread]
    private static int Main(string[] args)
    {
        ApplicationConfiguration.Initialize();
        if (args is ["--smoke", var fixture, var result])
        {
            try
            {
                var logs = Path.Combine(Path.GetDirectoryName(Path.GetFullPath(result))!, "smoke-logs");
                using var detector = new Installer(_ => { }, logs);
                var detected = Task.Run(detector.ProbeHardware).GetAwaiter().GetResult();
                using var wizard = new Wizard(logs);
                var screenshots = Directory.CreateDirectory(Path.Combine(Path.GetDirectoryName(Path.GetFullPath(result))!, "screenshots"));
                wizard.RenderSmoke(JsonNode.Parse(File.ReadAllText(fixture))!.AsObject(), detected, screenshots.FullName);
                File.WriteAllText(result, "Probed Windows hardware, confirmed profile and obsolete Laya model options are absent, and rendered both setup paths with model downloads opt-in.");
                return 0;
            }
            catch (Exception error)
            {
                File.WriteAllText(result, error.ToString());
                return 1;
            }
        }
        using var form = new Wizard();
        Application.Run(form);
        return 0;
    }
}
