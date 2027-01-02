using System.Diagnostics;
using System.Drawing;
using System.Text;
using System.Text.Json.Nodes;

namespace LocalAiHub.Setup;

internal sealed class Wizard : Form
{
    private static readonly string[] Steps = ["Hardware", "Installation", "Models", "Components", "Coding agents", "Review", "Finish"];
    private const string RecommendedForegroundChoice = "recommended_foreground_models";
    private const string RecommendedSearchChoice = "recommended_search_models";
    private static readonly Color Ink = Color.FromArgb(22, 38, 48);
    private static readonly Color Muted = Color.FromArgb(75, 96, 107);
    private static readonly Color Accent = Color.FromArgb(0, 100, 103);
    private static readonly Color Surface = Color.FromArgb(243, 247, 248);
    private readonly Installer installer;
    private readonly FlowLayoutPanel rail = new() { Dock = DockStyle.Fill, FlowDirection = FlowDirection.TopDown, WrapContents = false, Padding = new(18, 30, 18, 18), BackColor = Surface };
    private readonly TableLayoutPanel page = new() { Dock = DockStyle.Fill, AutoScroll = true, Padding = new(28, 22, 28, 22), ColumnCount = 1 };
    private readonly Label status = new() { AutoSize = true, ForeColor = Color.FromArgb(150, 47, 21), Margin = new(0, 3, 10, 0), MaximumSize = new(650, 0) };
    private readonly Button next = Button("Prepare");
    private readonly Button back = Button("Back");
    private readonly ProgressBar progress = new() { Height = 6, Width = 95, Style = ProgressBarStyle.Marquee, Visible = false };
    private readonly ToolTip help = new();
    private readonly JsonObject request = new() { ["choices"] = new JsonObject() };
    private readonly StringBuilder log = new();
    private TextBox? liveLog;
    private Label? installPhase;
    private JsonObject? inspection;
    private JsonObject? review;
    private JsonObject? result;
    private Action? readPage;
    private int step;
    private bool busy;
    private bool closing;
    private bool customize;
    private bool smoke;
    private JsonObject? nativeHardware;
    private string hardwareError = "";
    private static string DraftPath => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Local AI Hub", "windows-setup-draft.json");
    private JsonObject Choices => request["choices"]!.AsObject();
    private JsonObject Options => inspection!["options"]!.AsObject();
    private JsonObject Settings => request["settings"] as JsonObject ?? CreateSettings();
    private bool ReadinessAccepted => review?["service"] is JsonValue service
        && service.TryGetValue<bool>(out var selected) && result is not null && result.ContainsKey("ready")
        && (selected
            ? result["ready"] is JsonValue ready && ready.TryGetValue<bool>(out var available) && available
            : result["ready"] is null);
    private bool InstallCompleted => (Value(result, "status") is "completed" or "completed_with_manual_steps")
        && result?["exit_code"] is JsonValue exit && exit.TryGetValue<int>(out var code) && code == 0
        && !Flag(result, "needs_repair") && ReadinessAccepted;
    private bool DesktopAvailable => Value(result?["desktop"], "status") == "installed"
        && Value(result?["desktop"], "path") is { Length: > 0 } path && File.Exists(path);

    internal Wizard(string? smokeLogDirectory = null)
    {
        installer = new Installer(AppendLog, smokeLogDirectory);
        Text = "Local AI Hub Setup";
        AccessibilityObject.Name = Text;
        StartPosition = FormStartPosition.CenterScreen;
        AutoScaleMode = AutoScaleMode.Dpi;
        MinimizeBox = true;
        MinimumSize = new(790, 585);
        Size = new(1020, 750);
        Font = new("Segoe UI", 10);
        ForeColor = Ink;
        BackColor = Color.White;

        var layout = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 2 };
        layout.ColumnStyles.Add(new(SizeType.Absolute, 202));
        layout.ColumnStyles.Add(new(SizeType.Percent, 100));
        layout.RowStyles.Add(new(SizeType.Percent, 100));
        layout.RowStyles.Add(new(SizeType.AutoSize));
        page.ColumnStyles.Add(new(SizeType.Percent, 100));
        layout.Controls.Add(rail, 0, 0);
        layout.Controls.Add(page, 1, 0);
        var footer = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 4, AutoSize = true, Padding = new(18, 12, 18, 12), BackColor = Surface };
        footer.ColumnStyles.Add(new(SizeType.Percent, 100));
        footer.Controls.Add(status, 0, 0);
        footer.Controls.Add(progress, 1, 0);
        footer.Controls.Add(back, 2, 0);
        footer.Controls.Add(next, 3, 0);
        layout.Controls.Add(footer, 0, 1);
        layout.SetColumnSpan(footer, 2);
        Controls.Add(layout);
        next.BackColor = Accent;
        next.ForeColor = Color.White;
        next.FlatAppearance.BorderColor = Accent;
        AcceptButton = next;
        next.Click += async (_, _) => await Guard(Advance);
        back.Click += async (_, _) => {
            if (step == 6) await Guard(ReviewAgain);
            else GoBack();
        };
        Shown += async (_, _) => {
            if (!smoke) await Guard(async () => {
                if (installer.LogPath is string path) AppendLog($"Full setup log: {path}");
                await DetectHardware();
            });
        };
        FormClosing += (_, e) => {
            if (busy)
            {
                e.Cancel = true;
                status.Text = step == 6
                    ? "Setup is applying changes. Wait for this step to finish before closing the window."
                    : "Setup is preparing this PC. You can close this window when preparation finishes.";
            }
            else closing = true;
        };
        Disposed += (_, _) => { installer.Dispose(); help.Dispose(); };
        Render();
    }

    private static Button Button(string text) => new() {
        Text = text, AutoSize = true, FlatStyle = FlatStyle.Flat, MinimumSize = new(90, 33),
        Margin = new(7, 0, 0, 0), Padding = new(9, 0, 9, 0), BackColor = Color.White, ForeColor = Ink,
    };

    private static string Value(JsonNode? parent, string key, string fallback = "") =>
        parent?[key] is JsonValue value && value.TryGetValue<string>(out var text) ? text : fallback;
    private static bool Flag(JsonNode? parent, string key, bool fallback = false) =>
        parent?[key] is JsonValue value && value.TryGetValue<bool>(out var flag) ? flag : fallback;
    private static string SizeOf(JsonNode? value) =>
        value is JsonValue number && number.TryGetValue<long>(out var size)
            ? $"{size / (1024d * 1024 * 1024):0.##} GiB" : "size unavailable";
    private static IEnumerable<JsonNode> Items(JsonNode? node) =>
        node is JsonArray array ? array.OfType<JsonNode>() : Enumerable.Empty<JsonNode>();
    private static bool ValidatedEstimate(JsonNode? estimate)
    {
        var request = estimate?["request"];
        if (Value(estimate, "status") != "advisory_estimate" || !Flag(estimate, "advisory_only") ||
            Value(estimate, "cli_version") != "1.1.28" || Value(request, "model") != Value(estimate, "model"))
            return false;
        foreach (var key in new[] { "runtime", "format", "context", "quantization" })
            if (estimate?[key] is JsonNode supplied &&
                (request?[key] is not JsonNode returned || supplied.ToJsonString() != returned.ToJsonString()))
                return false;
        var identity = estimate?["identity"];
        foreach (var key in new[] { "model", "runtime", "format", "context", "quantization" })
            if (request?[key] is not JsonNode requested || identity?[key] is not JsonNode observed ||
                requested.ToJsonString() != observed.ToJsonString())
                return false;
        return true;
    }
    private static string EstimateValue(JsonNode? estimates, string key, string unit) =>
        estimates?[key] is JsonValue value && value.TryGetValue<double>(out var number) &&
        double.IsFinite(number) && number >= 0 ? $"{number:0.##} {unit}" : "unknown";

    private void AppendLog(string line)
    {
        installer.RecordLog(line);
        AppendLiveLog(line);
    }

    private void AppendLiveLog(string line)
    {
        if (closing || !IsHandleCreated)
            return;
        if (InvokeRequired)
        {
            try { BeginInvoke(() => AppendLiveLog(line)); }
            catch (InvalidOperationException) when (closing) { }
            return;
        }
        const string stageMarker = "LOCAL_AI_HUB_SETUP_STAGE\t";
        if (line.StartsWith(stageMarker, StringComparison.Ordinal))
        {
            line = line[stageMarker.Length..];
            if (installPhase is not null) installPhase.Text = line;
        }
        log.AppendLine(line);
        if (log.Length > 120_000)
        {
            log.Remove(0, log.Length - 100_000);
            if (liveLog is not null) liveLog.Text = log.ToString();
        }
        else liveLog?.AppendText(line + Environment.NewLine);
    }

    private async Task Guard(Func<Task> action)
    {
        if (busy) return;
        status.Text = "";
        busy = true;
        ControlsEnabled();
        try { await action(); }
        catch (Exception error) when (error is IOException or InvalidOperationException or UnauthorizedAccessException or System.ComponentModel.Win32Exception or System.Text.Json.JsonException)
        {
            status.Text = error.Message;
            AppendLog(error.Message);
        }
        finally
        {
            busy = false;
            ControlsEnabled();
        }
    }

    private void ControlsEnabled()
    {
        next.Enabled = !busy;
        back.Enabled = !busy && step > 0 && !InstallCompleted;
        page.Enabled = !busy || step == 6;
        progress.Visible = busy;
    }

    private async Task Advance()
    {
        readPage?.Invoke();
        switch (step)
        {
            case 0:
                await installer.Prepare();
                await LoadSettings();
                break;
            case 1:
                if (!customize)
                {
                    review = await installer.Request("review", request);
                    step = 5;
                    Render();
                    return;
                }
                if (await ReloadTargetIfChanged()) return;
                await RefreshModels();
                break;
            case 2:
            case 3:
                await RefreshModels();
                break;
            case 4:
                review = await installer.Request("review", request);
                break;
            case 5:
                if (Flag(request, "provision_basalt"))
                    throw new InvalidOperationException("Graphical Basalt provisioning is not yet available. Go back and deselect it to install the native fallback, or use the documented setup CLI.");
                SaveDraft();
                request["review_id"] = Value(review, "review_id");
                step = 6;
                result = null;
                Render();
                try
                {
                    result = await installer.Request("install", request);
                    if (InstallCompleted) RemoveDraft();
                }
                catch { result = new JsonObject { ["status"] = "failed" }; throw; }
                finally { request.Remove("review_id"); Render(); }
                return;
            case 6:
                if (InstallCompleted)
                {
                    if (DesktopAvailable) Open(Value(result?["desktop"], "path"));
                    busy = false;
                    Close();
                    return;
                }
                await ReviewAgain();
                return;
        }
        step++;
        Render();
    }

    private async Task ReviewAgain()
    {
        review = await installer.Request("review", request);
        step = 5;
        Render();
    }

    private void GoBack()
    {
        if (busy || step == 0) return;
        status.Text = "";
        try { readPage?.Invoke(); }
        catch (InvalidOperationException) { }
        step = step == 5 && !customize ? 1 : step - 1;
        Render();
    }

    private void SaveDraft()
    {
        var temporary = "";
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(DraftPath)!);
            temporary = $"{DraftPath}.{Guid.NewGuid():N}.tmp";
            var draft = new JsonObject { ["revision"] = Installer.Revision, ["selection"] = request.DeepClone() };
            File.WriteAllText(temporary, draft.ToJsonString());
            File.Move(temporary, DraftPath, overwrite: true);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            AppendLog($"Could not save your selection for resuming: {error.Message}");
        }
        finally
        {
            if (temporary.Length > 0) TryDelete(temporary);
        }
    }

    private void RemoveDraft() => TryDelete(DraftPath);

    private void TryDelete(string path)
    {
        try { File.Delete(path); }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            AppendLog($"Could not remove setup draft: {error.Message}");
        }
    }

    private async Task ResumeDraft()
    {
        var saved = JsonNode.Parse(await File.ReadAllTextAsync(DraftPath));
        if (Value(saved, "revision") != Installer.Revision || saved?["selection"] is not JsonObject selection)
            throw new InvalidOperationException("The saved setup is for another release. Choose Prepare to start with this version.");
        await installer.Prepare();
        request.Clear();
        foreach (var (key, value) in selection) request[key] = value?.DeepClone();
        request.Remove("profile");
        Choices.Remove("laya_runtime");
        loadedTarget = Value(request, "install_dir");
        loadedConfig = Value(request, "config");
        inspection = await installer.Request("inspect", request);
        customize = true;
        step = 1;
        Render();
    }

    private string loadedTarget = "";
    private string loadedConfig = "";

    private async Task LoadSettings()
    {
        var import = Value(request, "config");
        var input = string.IsNullOrEmpty(import)
            ? new JsonObject { ["install_dir"] = Value(request, "install_dir") }
            : new JsonObject { ["config"] = import, ["install_dir"] = Value(request, "install_dir") };
        inspection = await installer.Request("inspect", input);
        foreach (var key in new[] { "install_dir", "state_dir", "port", "backend", "desktop", "choices" })
            request[key] = inspection[key]?.DeepClone();
        request["skip_ollama_install"] = false;
        request["skip_local_nlp_preload"] = false;
        request.Remove("ollama_models");
        request.Remove("settings");
        request.Remove("agent_paths");
        request.Remove("extra_agent_files");
        loadedTarget = Value(request, "install_dir");
        loadedConfig = import;
        customize |= Flag(inspection, "existing") || import.Length > 0;
        if (!Flag(inspection, "existing") && import.Length == 0) ApplyRecommendations();
    }

    private void ApplyRecommendations()
    {
        request["backend"] = Value(inspection, "recommended_backend");
        foreach (var (key, value) in inspection!["recommended_choices"]!.AsObject())
            Choices[key] = value?.DeepClone();
        Choices.Remove("laya_runtime");
    }

    private async Task<bool> ReloadTargetIfChanged()
    {
        if (Value(request, "install_dir") == loadedTarget && Value(request, "config") == loadedConfig) return false;
        var importChanged = Value(request, "config") != loadedConfig;
        if (importChanged && !string.IsNullOrEmpty(Value(request, "config")) && Value(request, "install_dir") == loadedTarget)
            request["install_dir"] = "";
        await LoadSettings();
        Render();
        return true;
    }

    private async Task RefreshModels()
    {
        var input = request.DeepClone().AsObject();
        input.Remove("ollama_models");
        var candidate = await installer.Request("inspect", input);
        var available = Items(candidate["models"]).Where(model => Value(model, "source") == "Ollama")
            .Select(model => Value(model, "model")).ToHashSet(StringComparer.Ordinal);
        if (request["ollama_models"] is JsonArray selected)
        {
            request["ollama_models"] = new JsonArray(selected.Where(item => item is not null && available.Contains(item.GetValue<string>()))
                .Select(item => item!.DeepClone()).ToArray());
        }
        inspection = candidate;
    }

    private void Render()
    {
        readPage = null;
        liveLog = null;
        installPhase = null;
        page.SuspendLayout();
        rail.SuspendLayout();
        help.RemoveAll();
        Clear(page);
        Clear(rail);
        rail.Controls.Add(new Label {
            Text = "LOCAL AI HUB", AutoSize = true, Font = new(Font, FontStyle.Bold),
            ForeColor = Accent, Margin = new(4, 0, 0, 24),
        });
        for (var index = 0; index < Steps.Length; index++)
        {
            if (!customize && index is 2 or 3 or 4) continue;
            var active = index == step;
            rail.Controls.Add(new Label {
                Text = index == 6 && active && result is null ? "Installing" : Steps[index],
                TextAlign = ContentAlignment.MiddleLeft, Width = 165, Height = 33,
                Padding = new(8, 0, 0, 0), ForeColor = active ? Accent : Muted,
                BackColor = active ? Color.FromArgb(218, 237, 236) : Surface,
                Font = new(Font, active ? FontStyle.Bold : FontStyle.Regular),
            });
        }
        next.Text = step switch {
            0 => "Continue to preparation", 1 when !customize => "Review", 4 => "Review", 5 => "Install",
            6 when result is null => "Installing…",
            6 when InstallCompleted && DesktopAvailable => "Open Hub",
            6 when InstallCompleted => "Finish", 6 => "Review and retry", _ => "Continue",
        };
        switch (step)
        {
            case 0: Hardware(); break;
            case 1: if (customize) Installation(); else Recommended(); break;
            case 2: Models(); break;
            case 3: Components(); break;
            case 4: Agents(); break;
            case 5: Review(); break;
            case 6: Finish(); break;
        }
        rail.ResumeLayout();
        page.ResumeLayout();
        page.AutoScrollPosition = Point.Empty;
        ControlsEnabled();
    }

    private static void Clear(Control parent)
    {
        while (parent.Controls.Count > 0) parent.Controls[0].Dispose();
    }

    private void Add(Control control, int gap = 9)
    {
        control.Margin = new(0, 0, 0, gap);
        if (control is Button)
            control.Anchor = AnchorStyles.Top | AnchorStyles.Left;
        else if (control is TextBox { Multiline: true })
            control.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right;
        else
            control.Dock = DockStyle.Fill;
        page.RowStyles.Add(new(SizeType.AutoSize));
        page.Controls.Add(control, 0, page.RowCount++);
    }

    private void Heading(string title, string description)
    {
        page.RowCount = 0;
        page.RowStyles.Clear();
        Add(new Label { Text = title, AutoSize = true, Font = new(Font.FontFamily, 23, FontStyle.Bold), ForeColor = Ink });
        Paragraph(description, 19);
    }

    private void Paragraph(string text, int gap = 12) =>
        Add(new Label { Text = text, AutoSize = true, ForeColor = Muted, MaximumSize = new(Math.Max(460, ClientSize.Width - 305), 0) }, gap);

    private async Task DetectHardware()
    {
        try
        {
            nativeHardware = await installer.ProbeHardware();
            hardwareError = "";
            AppendLog("Windows hardware inventory is ready.");
        }
        catch (Exception error) when (error is InvalidOperationException or System.ComponentModel.Win32Exception or System.Text.Json.JsonException)
        {
            hardwareError = "Windows could not report all hardware. Hub will check inventory during preparation.";
            AppendLog(error.Message);
        }
        Render();
    }

    private void Hardware()
    {
        Heading("Check this PC", "Review hardware inventory before choosing model and component options.");
        if (nativeHardware is not null)
        {
            var cards = string.Join(", ", Items(nativeHardware["gpus"]).Select(card => card.GetValue<string>()));
            var ram = nativeHardware["ram_gib"]?.GetValue<double>() ?? 0;
            Paragraph($"Processor: {Value(nativeHardware, "cpu", "unknown")}");
            Paragraph($"Memory: {(ram > 0 ? $"{ram:g} GiB" : "unknown")}");
            Paragraph($"Graphics hardware: {(cards.Length > 0 ? cards : "no physical adapter identified by Windows")}");
            if (nativeHardware["other_adapters"]?.GetValue<int>() is int other && other > 0)
                Paragraph($"Additional display adapters reported by Windows: {other}.");
        }
        else Paragraph(hardwareError.Length > 0 ? hardwareError : "Reading the Windows hardware inventory…");
        var retry = Button("Check hardware again");
        retry.Click += async (_, _) => await Guard(async () => { readPage?.Invoke(); await DetectHardware(); });
        Add(retry);
        Paragraph("Continue to check Git and Python and prepare the pinned release.");
        Paragraph("Model and component choices can be reviewed and changed before installation.");
        if (File.Exists(DraftPath))
        {
            var resume = Button("Resume previous setup");
            resume.Click += async (_, _) => await Guard(ResumeDraft);
            Add(resume);
        }
        var output = LogBox();
        output.Height = 125;
        output.Visible = log.Length > 0;
        Add(output);
    }

    private TextBox Field(string label, string value, bool folder = false, bool file = false, bool readOnly = false)
    {
        Add(new Label { Text = label, AutoSize = true }, 3);
        var box = new TextBox { Text = value, AccessibleName = label, ReadOnly = readOnly, Dock = DockStyle.Fill };
        if (!folder && !file) Add(box);
        else
        {
            var row = new TableLayoutPanel { ColumnCount = 2, AutoSize = true };
            row.ColumnStyles.Add(new(SizeType.Percent, 100));
            row.Controls.Add(box, 0, 0);
            var browse = Button("Browse…");
            browse.AccessibleName = $"Browse {label}";
            browse.Enabled = !readOnly;
            browse.Click += (_, _) =>
            {
                if (folder)
                {
                    using var dialog = new FolderBrowserDialog { Description = label, SelectedPath = box.Text };
                    if (dialog.ShowDialog(this) == DialogResult.OK) box.Text = dialog.SelectedPath;
                }
                else
                {
                    using var dialog = new OpenFileDialog { Filter = "Hub configuration (*.toml)|*.toml", Title = label };
                    if (dialog.ShowDialog(this) == DialogResult.OK) box.Text = dialog.FileName;
                }
            };
            row.Controls.Add(browse, 1, 0);
            Add(row);
        }
        return box;
    }

    private CheckBox Checkbox(string label, bool value) => new() { Text = label, Checked = value, AutoSize = true, Margin = new(0, 3, 0, 5) };
    private CheckBox Choice(string key) => Checkbox(Value(Options, key, key), Flag(Choices, key));

    private JsonObject CreateSettings()
    {
        var settings = new JsonObject();
        request["settings"] = settings;
        return settings;
    }

    private void Recommended()
    {
        Heading("Recommended setup", "Install Local AI Hub, add its desktop to the Start menu and start the Hub when you sign in.");
        Paragraph($"Installation folder: {Value(request, "install_dir")}");
        var detected = inspection!["agents"]!.AsObject().Where(agent => Flag(inspection["agents"], agent.Key)).ToArray();
        var clients = string.Join(", ", detected.Select(agent => Value(inspection["agent_names"], agent.Key)));
        var connect = Checkbox("Connect detected coding agents", clients.Length > 0 && Flag(Choices, "agent_config"));
        connect.Enabled = clients.Length > 0;
        Add(connect, 3);
        if (connect.Enabled)
            Paragraph(clients);
        else
            Paragraph("No coding agent was detected. You can connect one later or select a client in custom setup.");
        var suggested = Value(inspection, "recommended_backend", "off");
        var inference = Checkbox(suggested == "ollama" ? "Provision local Ollama models" : suggested == "off" ? "No automatic foreground model for this hardware" : "Provision local native CUDA models",
            suggested != "off" && Value(request, "backend") == suggested && Flag(Choices, "pull_ollama_models"));
        inference.Name = RecommendedForegroundChoice;
        inference.Enabled = suggested != "off";
        var search = Checkbox("Download models for search by meaning", Flag(Choices, "download_hf_models"));
        search.Name = RecommendedSearchChoice;
        Add(inference, 3);
        Paragraph(Value(inspection["recommendation_reasons"], "backend"));
        Add(search, 3);
        Paragraph(Value(inspection["recommendation_reasons"], "download_hf_models"));
        var plannedExtras = inspection["recommended_choices"]!.AsObject()
            .Where(item => item.Key is not ("download_hf_models" or "pull_ollama_models" or "laya_runtime") && Flag(Choices, item.Key))
            .Select(item => Value(Options, item.Key)).ToArray();
        if (plannedExtras.Length > 0) Paragraph($"Optional components selected: {string.Join(", ", plannedExtras)}.");
        Paragraph("Review shows model names, known sizes and the full component list. Downloads wait for your confirmation.");
        var custom = Button("Customize setup");
        custom.Click += (_, _) =>
        {
            readPage?.Invoke();
            customize = true;
            Render();
        };
        Add(custom);
        readPage = () =>
        {
            request["backend"] = inference.Checked ? suggested : "off";
            request["desktop"] = true;
            Choices["service"] = true;
            Choices["agent_config"] = connect.Checked;
            Choices["pull_ollama_models"] = inference.Checked && suggested != "off";
            Choices["download_hf_models"] = search.Checked;
            if (search.Checked) Choices["local_nlp"] = true;
            Choices.Remove("laya_runtime");
        };
    }

    private void Installation()
    {
        var existing = Flag(inspection, "existing");
        Heading(existing ? "Update or repair Local AI Hub" : "Choose installation options",
            existing ? "Setup keeps your current data directory. Review the paths and the components to apply again."
                : "The Hub runtime is required. Choose where to keep it and which entry points to install.");
        var root = Field("Installation folder", Value(request, "install_dir"), folder: true);
        var state = Field("Data and managed model folder", Value(request, "state_dir"), folder: true, readOnly: existing);
        var port = Field("Local port", request["port"]!.ToJsonString());
        var config = Field("Import advanced TOML settings (optional)", Value(request, "config"), file: true);
        Paragraph("Use an existing TOML file for custom model routes, devices, indexing and other advanced settings.");
        var service = Choice("service");
        var desktop = Checkbox("Install the native desktop and Start menu shortcut", Flag(request, "desktop"));
        Add(service);
        Add(desktop);
        Paragraph($"Free on the installation drive: {SizeOf(inspection?["disk_free"])}. Data drive: {SizeOf(inspection?["state_disk_free"])}.");
        var load = Button("Load settings");
        load.Click += async (_, _) => await Guard(async () =>
        {
            request["install_dir"] = root.Text.Trim();
            request["config"] = config.Text.Trim();
            await ReloadTargetIfChanged();
        });
        Add(load);
        readPage = () =>
        {
            if (!int.TryParse(port.Text, out int value) || value is < 1 or > 65535)
                throw new InvalidOperationException("Enter a local port between 1 and 65535.");
            request["install_dir"] = root.Text.Trim();
            request["state_dir"] = state.Text.Trim();
            request["port"] = value;
            request["config"] = config.Text.Trim();
            request["desktop"] = desktop.Checked;
            Choices["service"] = service.Checked;
        };
    }

    private ComboBox Select(string title, string[] items, string selected)
    {
        Add(new Label { Text = title, AutoSize = true }, 3);
        var box = new ComboBox { AccessibleName = title, DropDownStyle = ComboBoxStyle.DropDownList };
        box.Items.AddRange(items);
        box.SelectedIndex = Math.Max(0, Array.IndexOf(items, selected));
        Add(box);
        return box;
    }

    private void Models()
    {
        string[] ids = ["preserve", "off", "external", "managed", "ollama"];
        string[] names = ["Automatic native recommendation or preserve existing configuration", "Core Hub without foreground inference",
            "Existing loopback llama.cpp", "Install managed llama.cpp and its pinned model", "Ollama"];
        Heading("Choose models and backend", "Local inference is optional. The Hub uses detected devices and configured routes to plan choices.");
        var hardware = inspection?["hardware"];
        var gpus = Items(hardware?["gpus"]).Select(item => $"{Value(item, "name", "GPU")} ({item["vram_mb"]?.ToJsonString() ?? "?"} MiB reported)");
        var vram = string.Join(", ", gpus);
        Paragraph($"RAM: {hardware?["ram"]?["total_gb"]?.ToJsonString() ?? "unknown"} GiB. " +
            (vram.Length == 0 ? "No GPU reported." : vram));
        var cpu = hardware?["cpu"];
        var integratedGpus = Items(hardware?["gpus"]).Where(item => item["integrated"]?.GetValue<bool>() == true)
            .Select(item => $"{Value(item, "name", "iGPU")} ({Value(item, "vendor", "unknown vendor")})");
        var npus = Items(hardware?["npus"]).Select(item => $"{Value(item, "name", "NPU")} ({Value(item, "vendor", "unknown vendor")}; {Value(item, "backend", "detected")})");
        Paragraph($"CPU fallback: {Value(cpu, "name", "unknown CPU")} ({Value(cpu, "logical_cores", "?")} logical cores). " +
            $"Integrated GPU: {string.Join(", ", integratedGpus.DefaultIfEmpty("none reported"))}. " +
            $"NPU: {string.Join(", ", npus.DefaultIfEmpty("none reported"))}.");
        var backend = Select("Inference backend", names, names[Math.Max(0, Array.IndexOf(ids, Value(request, "backend")))]);
        var recommended = Value(inspection, "recommended_backend") switch {
            "ollama" => "Ollama", "preserve" => "automatic native CUDA / preserve configuration", _ => "auxiliary tools only"
        };
        Paragraph($"Suggested backend for this hardware: {recommended}. Current preview: {Value(inspection, "effective_backend")}.");
        var allowOllama = Checkbox(Flag(inspection, "ollama_installed") ? "Keep the detected Ollama installation" : "Allow setup to install Ollama when selected",
            !Flag(request, "skip_ollama_install"));
        var pull = Choice("pull_ollama_models");
        var download = Choice("download_hf_models");
        var preload = Checkbox("Prepare embedding and reranking models during setup", !Flag(request, "skip_local_nlp_preload"));
        Add(allowOllama);
        Add(pull);
        Add(download);
        Add(preload);
        var basaltCandidate = Items(inspection?["models"]).FirstOrDefault(item => Value(item, "source") == "Basalt candidate");
        var basalt = Checkbox("Optional Basalt provisioning (explicit CLI prerequisites required)", Flag(request, "provision_basalt"));
        basalt.Enabled = basaltCandidate is not null && Flag(basaltCandidate, "provisioning_available");
        if (!basalt.Enabled) basalt.Checked = false;
        if (basaltCandidate is not null)
        {
            Add(basalt);
            Paragraph($"Basalt pack: {SizeOf(basaltCandidate["bytes"])}; runtime archive: {SizeOf(basaltCandidate["runtime_archive_bytes"])}; private Python environment size not yet known. Native CUDA fallback remains selected.");
        }
        var models = new List<(string Model, CheckBox Control)>();
        var selected = request["ollama_models"] as JsonArray;
        foreach (var item in Items(inspection?["models"]))
        {
            var model = Value(item, "model");
            var source = Value(item, "source");
            var label = $"{model}  ·  {Value(item, "purpose")}  ·  {SizeOf(item["bytes"])}";
            if (source == "Ollama")
            {
                var box = Checkbox(label, selected is null || selected.Any(value => value?.GetValue<string>() == model));
                models.Add((model, box));
                Add(box, 2);
            }
            else Paragraph(label, 5);
        }
        var refresh = Button("Refresh recommendations");
        refresh.Click += async (_, _) => await Guard(async () => { readPage?.Invoke(); await RefreshModels(); Render(); });
        Add(refresh);
        var defaults = Button("Use recommendations");
        defaults.Click += async (_, _) => await Guard(async () =>
        {
            readPage?.Invoke();
            await RefreshModels();
            ApplyRecommendations();
            request.Remove("ollama_models");
            request.Remove("managed_models");
            await RefreshModels();
            Render();
        });
        Add(defaults);
        var roles = Button("Choose model IDs by role…");
        roles.Click += async (_, _) => await Guard(async () =>
        {
            readPage?.Invoke();
            if (!EditModelRoles()) return;
            await RefreshModels();
            Render();
        });
        Add(roles);
        readPage = () =>
        {
            var changedRoute = Value(request, "backend") != ids[backend.SelectedIndex];
            request["backend"] = ids[backend.SelectedIndex];
            request["skip_ollama_install"] = !allowOllama.Checked;
            request["skip_local_nlp_preload"] = !preload.Checked;
            Choices["pull_ollama_models"] = pull.Checked;
            Choices["download_hf_models"] = download.Checked;
            if (changedRoute || !pull.Checked || !basalt.Enabled) request.Remove("provision_basalt");
            else request["provision_basalt"] = basalt.Checked;
            if (changedRoute)
            {
                request.Remove("ollama_models");
                request.Remove("managed_models");
            }
            else if (models.Count > 0)
                request["ollama_models"] = new JsonArray(models.Where(item => item.Control.Checked).Select(item => (JsonNode?)JsonValue.Create(item.Model)).ToArray());
        };
    }

    private bool EditModelRoles()
    {
        using var dialog = new Form {
            Text = "Model roles", StartPosition = FormStartPosition.CenterParent, MinimizeBox = false,
            MaximizeBox = false, Size = new(640, 590), MinimumSize = new(505, 420), Font = Font,
        };
        var fields = new TableLayoutPanel { Dock = DockStyle.Fill, AutoScroll = true, ColumnCount = 2, Padding = new(12) };
        fields.ColumnStyles.Add(new(SizeType.Percent, 40));
        fields.ColumnStyles.Add(new(SizeType.Percent, 60));
        var choices = new Dictionary<string, TextBox>();
        foreach (var (key, option) in inspection!["setting_options"]!.AsObject().Where(item => item.Key.StartsWith("model_", StringComparison.Ordinal)))
        {
            var label = Value(option, "label");
            fields.Controls.Add(new Label { Text = label, AutoSize = true, Margin = new(0, 8, 8, 0) });
            var field = new TextBox {
                AccessibleName = label, Dock = DockStyle.Top, MaxLength = 256,
                PlaceholderText = Value(inspection["settings"], key), Text = Value(Settings, key),
            };
            fields.Controls.Add(field);
            choices.Add(key, field);
        }
        var footer = new FlowLayoutPanel { Dock = DockStyle.Bottom, FlowDirection = FlowDirection.RightToLeft, Height = 49, Padding = new(8) };
        var save = Button("Apply");
        var cancel = Button("Cancel");
        save.DialogResult = DialogResult.OK;
        cancel.DialogResult = DialogResult.Cancel;
        footer.Controls.Add(save);
        footer.Controls.Add(cancel);
        dialog.AcceptButton = save;
        dialog.CancelButton = cancel;
        dialog.Controls.Add(fields);
        dialog.Controls.Add(footer);
        if (dialog.ShowDialog(this) != DialogResult.OK) return false;
        foreach (var (key, field) in choices)
        {
            var model = field.Text.Trim();
            if (model.Length == 0) Settings.Remove(key);
            else Settings[key] = model;
        }
        return true;
    }

    private void Components()
    {
        Heading("Choose optional components", "Select the tools and runtimes you want. Setup checks whether your system supports the selected components.");
        var boxes = new Dictionary<string, CheckBox>();
        foreach (var key in new[] { "local_nlp", "openvino", "laya_runtime", "ast_index", "performance", "profiling",
            "serena", "token_economy", "companion_skills", "antigravity_style_policy" })
        {
            boxes[key] = Choice(key);
            Add(boxes[key], 2);
            Paragraph(Value(inspection?["recommendation_reasons"], key), 8);
        }
        Paragraph("Hub features");
        var featureBoxes = new Dictionary<string, CheckBox>();
        var settingOptions = inspection!["setting_options"]!.AsObject();
        var effective = inspection["settings"]!.AsObject();
        foreach (var (key, setting) in settingOptions)
        {
            var current = Settings[key] ?? effective[key];
            if (current is not JsonValue json || !json.TryGetValue<bool>(out var enabled)) continue;
            var box = Checkbox(Value(setting, "label"), enabled);
            help.SetToolTip(box, Value(setting, "help"));
            featureBoxes.Add(key, box);
            Add(box);
        }
        if (!Flag(inspection, "whisper_available"))
            Paragraph("Audio transcription requires a separate Whisper installation. Whisper was not detected on this PC.");
        var diagnostics = Select(Value(settingOptions["diagnostics"], "label"), ["off", "minimal", "full"],
            Value(Settings, "diagnostics", Value(effective, "diagnostics", "minimal")));
        help.SetToolTip(diagnostics, Value(settingOptions["diagnostics"], "help"));
        var codexPort = Field(Value(settingOptions["codex_http_port"], "label"),
            (Settings["codex_http_port"] ?? effective["codex_http_port"])!.ToJsonString());
        var localHttp = featureBoxes["codex_http"];
        codexPort.Enabled = localHttp.Checked;
        localHttp.CheckedChanged += (_, _) => codexPort.Enabled = localHttp.Checked;
        readPage = () =>
        {
            if (localHttp.Checked && (!int.TryParse(codexPort.Text, out int port) || port is < 1 or > 65535))
                throw new InvalidOperationException("Enter a standalone Codex port between 1 and 65535.");
            foreach (var (key, box) in boxes) Choices[key] = box.Checked;
            foreach (var (key, box) in featureBoxes)
                if (box.Checked != Flag(effective, key) || Settings.ContainsKey(key)) Settings[key] = box.Checked;
            var level = (string)diagnostics.SelectedItem!;
            if (level != Value(effective, "diagnostics") || Settings.ContainsKey("diagnostics")) Settings["diagnostics"] = level;
            if (localHttp.Checked && int.TryParse(codexPort.Text, out var selectedPort)
                && (selectedPort != effective["codex_http_port"]!.GetValue<int>() || Settings.ContainsKey("codex_http_port")))
                Settings["codex_http_port"] = selectedPort;
        };
    }

    private void Agents()
    {
        Heading("Connect coding agents", "Choose each client and its configuration location. For portable or custom installations, select the folder or MCP file that the client reads.");
        var master = Checkbox("Configure coding agents and additional MCP files", Flag(Choices, "agent_config"));
        Add(master);
        var tabs = new TabControl { Height = 360, Multiline = true, AccessibleName = "Coding agents" };
        var boxes = new Dictionary<string, CheckBox>();
        var locations = inspection!["agent_locations"]!.AsObject();
        var fields = new Dictionary<string, TextBox>();
        var initialPaths = new Dictionary<string, string>();
        foreach (var (agent, name) in inspection!["agent_names"]!.AsObject())
        {
            var tab = new TabPage(name!.GetValue<string>()) { UseVisualStyleBackColor = true };
            var list = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, WrapContents = false, Dock = DockStyle.Fill, AutoScroll = true, Padding = new(12) };
            var key = $"agent_{agent}";
            var detected = Flag(inspection["agents"], agent) ? "detected" : "not detected";
            boxes[key] = Checkbox($"Configure {name.GetValue<string>()} ({detected})", Flag(Choices, key));
            list.Controls.Add(boxes[key]);
            foreach (var (id, location) in locations.Where(item => Value(item.Value, "agent") == agent))
            {
                var label = Value(location, "label");
                var initial = Value(request["agent_paths"], id, Flag(location, "custom") ? Value(location, "path") : "");
                initialPaths[id] = initial;
                var path = new TextBox { Text = initial, AccessibleName = label, PlaceholderText = Value(location, "default"), Dock = DockStyle.Fill };
                fields[id] = path;
                list.Controls.Add(new Label { Text = label, AutoSize = true, Margin = new(0, 7, 0, 1) });
                var row = new TableLayoutPanel { ColumnCount = 2, Width = Math.Max(290, ClientSize.Width - 350), Height = 37 };
                row.ColumnStyles.Add(new(SizeType.Percent, 100));
                row.Controls.Add(path, 0, 0);
                var browse = Button("Browse…");
                browse.AccessibleName = $"Browse {label}";
                browse.Click += (_, _) =>
                {
                    if (Value(location, "kind") == "directory")
                    {
                        using var dialog = new FolderBrowserDialog { Description = label, SelectedPath = path.Text };
                        if (dialog.ShowDialog(this) == DialogResult.OK) path.Text = dialog.SelectedPath;
                    }
                    else
                    {
                        var extension = Value(location, "kind");
                        using var dialog = new OpenFileDialog { Filter = $"{label} (*{extension})|*{extension}", Title = label };
                        if (dialog.ShowDialog(this) == DialogResult.OK) path.Text = dialog.FileName;
                    }
                };
                row.Controls.Add(browse, 1, 0);
                list.Controls.Add(row);
                row.Enabled = boxes[key].Checked;
                var parent = boxes[key];
                parent.CheckedChanged += (_, _) => row.Enabled = parent.Checked;
                list.SizeChanged += (_, _) => row.Width = Math.Max(245, list.ClientSize.Width - 48);
            }
            foreach (var (id, _) in Options.Where(pair => pair.Key.StartsWith(key + "_", StringComparison.Ordinal)))
            {
                boxes[id] = Choice(id);
                list.Controls.Add(boxes[id]);
                boxes[id].Enabled = boxes[key].Checked;
                var child = boxes[id];
                var parent = boxes[key];
                parent.CheckedChanged += (_, _) => child.Enabled = parent.Checked;
            }
            tab.Controls.Add(list);
            tabs.TabPages.Add(tab);
        }
        var extra = new TabPage("Other MCP files") { UseVisualStyleBackColor = true };
        var extraPanel = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, WrapContents = false, Dock = DockStyle.Fill, AutoScroll = true, Padding = new(12) };
        extraPanel.Controls.Add(new Label { Text = "Enter one full path per line, or browse to add existing files.", AutoSize = true });
        var extraFields = new Dictionary<string, TextBox>();
        var initialFiles = new Dictionary<string, string>();
        foreach (var (key, labelNode) in inspection["extra_agent_fields"]!.AsObject())
        {
            var label = labelNode!.GetValue<string>();
            var chosen = request["extra_agent_files"] is JsonObject explicitFiles && explicitFiles.ContainsKey(key)
                ? explicitFiles[key] : inspection["extra_agent_files"]?[key];
            var initial = string.Join(Environment.NewLine, Items(chosen).Select(item => item.GetValue<string>()));
            initialFiles[key] = initial;
            var paths = new TextBox { Text = initial, AccessibleName = label, Multiline = true,
                Width = Math.Max(290, ClientSize.Width - 350), Height = 60, ScrollBars = ScrollBars.Vertical };
            extraFields[key] = paths;
            extraPanel.Controls.Add(new Label { Text = label, AutoSize = true, Margin = new(0, 7, 0, 1) });
            extraPanel.Controls.Add(paths);
            extraPanel.SizeChanged += (_, _) => paths.Width = Math.Max(245, extraPanel.ClientSize.Width - 40);
            var browse = Button("Add files…");
            browse.AccessibleName = $"Browse {label}";
            browse.Click += (_, _) =>
            {
                using var dialog = new OpenFileDialog { Filter = "JSON files (*.json)|*.json", Title = label, Multiselect = true };
                if (dialog.ShowDialog(this) == DialogResult.OK)
                    paths.Lines = paths.Lines.Concat(dialog.FileNames).Where(line => !string.IsNullOrWhiteSpace(line)).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
            };
            extraPanel.Controls.Add(browse);
        }
        extra.Controls.Add(extraPanel);
        tabs.TabPages.Add(extra);
        tabs.Enabled = master.Checked;
        master.CheckedChanged += (_, _) => tabs.Enabled = master.Checked;
        Add(tabs);
        readPage = () =>
        {
            Choices["agent_config"] = master.Checked;
            foreach (var (key, box) in boxes) Choices[key] = box.Checked;
            foreach (var (key, field) in fields.Where(item => item.Value.Text.Trim() != initialPaths[item.Key]))
            {
                request["agent_paths"] ??= new JsonObject();
                request["agent_paths"]![key] = field.Text.Trim();
            }
            foreach (var (key, field) in extraFields.Where(item => item.Value.Text != initialFiles[item.Key]))
            {
                request["extra_agent_files"] ??= new JsonObject();
                request["extra_agent_files"]![key] = new JsonArray(field.Lines.Where(line => !string.IsNullOrWhiteSpace(line))
                    .Select(line => (JsonNode?)JsonValue.Create(line.Trim())).ToArray());
            }
        };
    }

    private void Review()
    {
        Heading("Review and install", "Setup applies the choices below to this PC. Go back to change any selection.");
        var lines = new List<string> {
            Flag(review, "existing") ? "Update or repair existing installation" : "New installation",
            $"Installation: {Value(review, "install_dir")}", $"Data: {Value(review, "state_dir")}",
            $"Loopback port: {review?["port"]}",
            $"Backend: {Value(review, "effective_backend")}",
            $"Service at sign-in: {(Flag(review, "service") ? "selected" : "skip")}",
            $"Native desktop: {(Flag(review, "desktop") ? "selected" : "skip")}",
        };
        var hardware = review?["hardware"];
        var cpu = Value(hardware?["cpu"], "name");
        if (cpu.Length > 0) lines.Add($"Processor: {cpu}");
        var adapters = string.Join(", ", Items(hardware?["gpus"]).Select(item => Value(item, "name")));
        if (adapters.Length > 0) lines.Add($"Graphics: {adapters}");
        lines.Add($"Free space on data drive: {SizeOf(review?["state_disk_free"])}");
        if (Value(review, "backend") == Value(review, "recommended_backend"))
            lines.Add(Value(review?["recommendation_reasons"], "backend"));
        if (Value(request, "config").Length != 0) lines.Add($"Imported settings: {Value(request, "config")}");
        if (Value(review, "effective_backend").Contains("ollama", StringComparison.OrdinalIgnoreCase))
            lines.Add(Flag(request, "skip_ollama_install") ? "Ollama package: use an existing installation" : "Ollama package: install if needed");
        if (Flag(Choices, "download_hf_models"))
            lines.Add(Flag(request, "skip_local_nlp_preload") ? "Hugging Face downloads permitted, initial preload skipped" : "Hugging Face downloads permitted");
        lines.Add("");
        var downloads = Items(review?["models"]).Where(item => Flag(item, "selected")).ToArray();
        lines.Add(downloads.Length > 0 ? "Model downloads if missing" : "No model preloads selected");
        foreach (var item in downloads)
            lines.Add($"• {Value(item, "model")} ({Value(item, "source")}, {SizeOf(item["bytes"])})");
        if (downloads.Any(item => item["bytes"] is null))
            lines.Add("Some downloads have no size in the model catalog. Cached models can reduce transfer size.");
        lines.Add("");
        lines.Add("Advisory model sizing estimates");
        var estimates = Items(review?["model_plan"]?["advisory_estimates"]).ToArray();
        if (estimates.Length == 0)
            lines.Add("No sizing estimate is available for selected models.");
        foreach (var item in estimates)
        {
            var model = Value(item, "model", "unknown model");
            var context = item["context"]?.ToJsonString() ?? "not specified";
            var quantization = Value(item, "quantization", "not specified");
            if (!ValidatedEstimate(item))
            {
                lines.Add($"{model}: context {context} tokens; quantization {quantization}; estimate unknown ({Value(item, "reason", "advisory result did not validate")}).");
                continue;
            }
            var values = item["estimates"];
            lines.Add($"{model} — llmfit estimate only; not a fit decision or runtime readiness result.");
            lines.Add($"Context: {context} tokens; quantization: {quantization}.");
            lines.Add($"Memory required estimate: {EstimateValue(values, "memory_required_gb", "GiB")}; memory available estimate: {EstimateValue(values, "memory_available_gb", "GiB")}; speed estimate: {EstimateValue(values, "estimated_tps", "tokens/s")}; confidence: {Value(values, "estimate_confidence", "unknown")}.");
            if (values?["disk_size_gb"] is not null)
                lines.Add($"Model disk-size estimate: {EstimateValue(values, "disk_size_gb", "GiB")}.");
        }
        foreach (var item in Items(review?["models"]).Where(item => Value(item, "source") == "Basalt candidate"))
            lines.Add($"Basalt candidate: {SizeOf(item["minimum_download_bytes"])} pack + archive, plus unknown private Python environment. " +
                (Flag(item, "provisioning_requested") ? "Requested but not available through the graphical installer. Go back and deselect Basalt before installing." : "Not selected; native CUDA fallback retained."));
        lines.Add("");
        lines.Add("Optional components");
        foreach (var (key, label) in Options.Where(pair => !pair.Key.StartsWith("agent_", StringComparison.Ordinal) && pair.Key is not ("service" or "pull_ollama_models" or "download_hf_models")))
            lines.Add($"• {(Flag(Choices, key) ? "Selected" : "Skipped")}: {label!.GetValue<string>()}. {Value(review?["recommendation_reasons"], key)}");
        if (Settings.Count > 0)
        {
            lines.Add("");
            lines.Add("Custom settings");
            foreach (var (key, value) in Settings)
                lines.Add($"• {Value(review?["setting_options"]?[key], "label", key)}: {value}");
        }
        if (Flag(review?["settings"], "transcription") && !Flag(review, "whisper_available"))
            lines.Add("Audio transcription will need the Whisper CLI before first use.");
        lines.Add("");
        lines.Add("Coding agents");
        if (Flag(Choices, "agent_config"))
            foreach (var (agent, name) in inspection!["agent_names"]!.AsObject())
            {
                var prefix = $"agent_{agent}";
                if (!Flag(Choices, prefix)) continue;
                var selectedParts = Options.Where(part => part.Key.StartsWith(prefix + "_", StringComparison.Ordinal) && Flag(Choices, part.Key))
                    .Select(part => part.Value!.GetValue<string>());
                lines.Add($"• {name!.GetValue<string>()}: {string.Join(", ", selectedParts)}");
                if (review?["agent_locations"] is JsonObject targets)
                    foreach (var (id, location) in targets.Where(item => Value(item.Value, "agent") == agent))
                    {
                        if (id == "claude_mcp" && !Flag(Choices, "agent_claude_mcp")) continue;
                        if (id == "devin_rules" && !Flag(Choices, "agent_devin_instructions")) continue;
                        lines.Add($"  {Value(location, "label")}: {Value(location, "path")}");
                    }
            }
        else lines.Add("Agent setup skipped");
        if (Flag(Choices, "agent_config") && review?["extra_agent_files"] is JsonObject extraFiles)
            foreach (var (key, files) in extraFiles)
                foreach (var file in Items(files))
                    lines.Add($"• {Value(review["extra_agent_fields"], key)}: {file.GetValue<string>()}");
        Add(ReadOnlyBox(string.Join(Environment.NewLine, lines), 345, "Installation summary"));
    }

    private static TextBox ReadOnlyBox(string text, int height, string label) => new() {
        Text = text, Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical, Height = height,
        BorderStyle = BorderStyle.FixedSingle, BackColor = Surface, AccessibleName = label,
    };

    private TextBox LogBox()
    {
        liveLog = ReadOnlyBox(log.ToString(), 225, "Setup log");
        liveLog.TextChanged += (_, _) => { if (liveLog is not null) liveLog.Visible = true; };
        if (liveLog.TextLength != 0) { liveLog.SelectionStart = liveLog.TextLength; liveLog.ScrollToCaret(); }
        return liveLog;
    }

    private void Finish()
    {
        var state = Value(result, "status");
        var title = result is null ? "Installing Local AI Hub" : state switch {
            "completed" when !InstallCompleted => "Installation needs your attention",
            "completed" => "Local AI Hub installed",
            "completed_with_manual_steps" => "Installation needs your attention",
            _ => "Installation incomplete",
        };
        var detail = result is null ? "Keep this window open until setup finishes."
            : InstallCompleted ? "Restart any configured coding agents so they reload the Hub settings."
            : "Review the setup log. You can try the installation again from the same wizard.";
        Heading(title, detail);
        if (result is null)
        {
            installPhase = new Label { Text = "Checking the reviewed settings", AutoSize = true, ForeColor = Accent, Font = new(Font, FontStyle.Bold) };
            Add(installPhase);
        }
        if (result?["ready"] is JsonValue ready && ready.TryGetValue<bool>(out var available))
            Paragraph(available ? "The local service responded to its readiness check." : "The local service did not pass its readiness check.");
        else if (result is not null && Flag(review, "service"))
            Paragraph("The local service readiness result is missing or invalid.");
        if (Flag(result, "laya_cpu_verified"))
            Paragraph("Laya passed its readiness check on CPU.");
        foreach (var action in Items(result?["manual_actions"]))
            Paragraph(action.GetValue<string>());
        if (Value(result, "report") is { Length: > 0 } report && File.Exists(report))
        {
            var open = Button("Open setup report");
            open.Click += async (_, _) => await Guard(() => { Open(report); return Task.CompletedTask; });
            Add(open);
        }
        Add(LogBox());
        if (result is not null)
        {
            if (installer.LogPath is string logPath && File.Exists(logPath))
            {
                Paragraph($"Full setup log: {logPath}");
                var openLog = Button("Open full setup log");
                openLog.Click += async (_, _) => await Guard(() => { Open(logPath); return Task.CompletedTask; });
                Add(openLog);
            }
            if (installer.LogError is string logError)
                Paragraph($"The complete log could not be saved: {logError}. Save the available log below before closing.");
            var save = Button("Save setup log…");
            save.Click += async (_, _) => await Guard(() =>
            {
                using var dialog = new SaveFileDialog { Filter = "Text log (*.txt)|*.txt", FileName = "local-ai-hub-setup.txt" };
                if (dialog.ShowDialog(this) != DialogResult.OK) return Task.CompletedTask;
                if (installer.LogPath is string path && File.Exists(path) && installer.LogError is null)
                {
                    installer.SaveLog(dialog.FileName);
                    return Task.CompletedTask;
                }
                return File.WriteAllTextAsync(dialog.FileName, log.ToString());
            });
            Add(save);
        }
    }

    private static void Open(string file) => Process.Start(new ProcessStartInfo(file) { UseShellExecute = true });

    internal void RenderSmoke(JsonObject fixture, JsonObject detected, string screenshotFolder)
    {
        smoke = true;
        nativeHardware = detected;
        inspection = fixture;
        review = fixture;
        foreach (var key in new[] { "install_dir", "state_dir", "port", "backend", "desktop", "choices" })
            request[key] = inspection[key]?.DeepClone();
        step = 0;
        StartPosition = FormStartPosition.Manual;
        Location = new(-32000, -32000);
        ShowInTaskbar = false;
        Show();
        Render();
        SaveSmokeFrame(Path.Combine(screenshotFolder, "hardware.png"));
        if (page.Controls.OfType<ComboBox>().Any(box => box.AccessibleName == "Hardware profile"))
            throw new InvalidOperationException("Hardware profile selector must not be shown.");

        step = 1;
        ApplyRecommendations();
        Render();
        if (page.Controls.Cast<Control>().Any(control => control.Text.Contains("profile", StringComparison.OrdinalIgnoreCase)))
            throw new InvalidOperationException("Hardware profile wording must not be shown on model setup.");
        var recommendedRequest = request.DeepClone().AsObject();
        var recommendedBackend = Value(inspection, "recommended_backend", "off");
        var backendSelector = page.Controls.OfType<ComboBox>().Single(box => box.AccessibleName == "Inference backend");
        var originalBackendIndex = backendSelector.SelectedIndex;
        request["managed_models"] = new JsonArray(JsonValue.Create("stale-model"));
        backendSelector.SelectedIndex = (originalBackendIndex + 1) % backendSelector.Items.Count;
        readPage?.Invoke();
        if (request.ContainsKey("managed_models"))
            throw new InvalidOperationException("Changing inference backend must discard stale managed-model selections.");
        backendSelector.SelectedIndex = originalBackendIndex;
        readPage?.Invoke();
        if (page.Controls.Cast<Control>().Any(control => control.Text.Contains("Laya", StringComparison.OrdinalIgnoreCase)) || Flag(Choices, "laya_runtime"))
            throw new InvalidOperationException("Obsolete Laya model downloads must not be offered.");
        var inference = page.Controls.OfType<CheckBox>().Single(box => box.Name == RecommendedForegroundChoice);
        var search = page.Controls.OfType<CheckBox>().Single(box => box.Name == RecommendedSearchChoice);
        if (inference.Enabled != (recommendedBackend != "off") || inference.Checked || search.Checked ||
            Flag(Choices, "pull_ollama_models") || Flag(Choices, "download_hf_models"))
            throw new InvalidOperationException("Recommended foreground and search model downloads must remain opt-in.");
        search.Checked = true;
        readPage?.Invoke();
        if (!Flag(Choices, "download_hf_models") || Flag(Choices, "pull_ollama_models") || Value(request, "backend") != "off")
            throw new InvalidOperationException("Search model selection must not enable foreground provisioning.");
        if (inference.Enabled)
        {
            inference.Checked = true;
            readPage?.Invoke();
            if (!Flag(Choices, "pull_ollama_models") || Value(request, "backend") != recommendedBackend ||
                !Flag(Choices, "download_hf_models"))
                throw new InvalidOperationException("Explicit foreground selection must retain independent search selection.");
            inference.Checked = false;
            readPage?.Invoke();
        }
        if (Flag(Choices, "pull_ollama_models") || Value(request, "backend") != "off")
            throw new InvalidOperationException("An unchecked or disabled foreground selection must not provision models.");

        search.Checked = false;
        readPage?.Invoke();
        if (Flag(Choices, "download_hf_models"))
            throw new InvalidOperationException("The search opt-out must remain independent of model provisioning.");

        // Render the actual untouched recommendation after exercising opt-in
        // controls. The smoke never carries test choices into later pages.
        request.Clear();
        foreach (var (key, value) in recommendedRequest)
            request[key] = value?.DeepClone();
        Render();
        SaveSmokeFrame(Path.Combine(screenshotFolder, "recommended.png"));
        var estimate = new JsonObject {
            ["model"] = "fixture/model", ["runtime"] = "llamacpp", ["format"] = "gguf",
            ["context"] = 8192, ["quantization"] = "Q4_K_M", ["status"] = "advisory_estimate",
            ["cli_version"] = "1.1.28", ["advisory_only"] = true,
            ["request"] = new JsonObject {
                ["model"] = "fixture/model", ["runtime"] = "llamacpp", ["format"] = "gguf",
                ["context"] = 8192, ["quantization"] = "Q4_K_M",
            },
            ["identity"] = new JsonObject {
                ["model"] = "fixture/model", ["runtime"] = "llamacpp", ["format"] = "gguf",
                ["context"] = 8192, ["quantization"] = "Q4_K_M",
            },
            ["estimates"] = new JsonObject {
                ["memory_required_gb"] = 9.0, ["memory_available_gb"] = 12.0,
                ["estimated_tps"] = 42.0, ["estimate_confidence"] = "estimated", ["disk_size_gb"] = 8.0,
            },
        };
        review = new JsonObject {
            ["backend"] = "off", ["effective_backend"] = "off", ["hardware"] = new JsonObject(),
            ["models"] = new JsonArray(), ["model_plan"] = new JsonObject {
                ["advisory_estimates"] = new JsonArray(estimate.DeepClone()),
            },
        };
        step = 5;
        Render();
        var estimateText = string.Join(" ", page.Controls.Cast<Control>().Select(control => control.Text));
        if (!estimateText.Contains("Memory required estimate: 9 GiB", StringComparison.Ordinal) ||
            !estimateText.Contains("memory available estimate: 12 GiB", StringComparison.Ordinal) ||
            !estimateText.Contains("42 tokens/s", StringComparison.Ordinal) ||
            !estimateText.Contains("confidence: estimated", StringComparison.Ordinal) ||
            !estimateText.Contains("Model disk-size estimate: 8 GiB", StringComparison.Ordinal))
            throw new InvalidOperationException("Validated advisory model estimates were not rendered on Review.");
        estimate["identity"]!["format"] = "awq";
        review["model_plan"]!["advisory_estimates"] = new JsonArray(estimate.DeepClone());
        Render();
        estimateText = string.Join(" ", page.Controls.Cast<Control>().Select(control => control.Text));
        if (!estimateText.Contains("estimate unknown", StringComparison.Ordinal) ||
            estimateText.Contains("Memory required estimate: 9 GiB", StringComparison.Ordinal))
            throw new InvalidOperationException("Mismatched advisory model identity was rendered as valid.");
        review = fixture;
        step = 1;
        Render();
        var guidance = page.Controls.OfType<Button>().Single(button => button.Text == "Customize setup");
        if (!guidance.Enabled) throw new InvalidOperationException("The guided setup must offer customization.");
        guidance.PerformClick();
        if (!customize) throw new InvalidOperationException("Custom setup could not be opened.");
        for (step = 0; step < Steps.Length; step++)
        {
            Render();
            CreateControl();
            page.PerformLayout();
            if (page.Controls.Count < 2) throw new InvalidOperationException($"Wizard step {Steps[step]} is incomplete.");
            if (step == 4)
            {
                var tabs = page.Controls.OfType<TabControl>().Single();
                var codex = tabs.TabPages.Cast<TabPage>().Single(tab => tab.Text == "Codex");
                var codexControls = codex.Controls.OfType<FlowLayoutPanel>().Single().Controls;
                codexControls.OfType<CheckBox>().First().Checked = true;
                var field = codexControls.OfType<TableLayoutPanel>().Single().Controls.OfType<TextBox>().Single();
                if (field.Width < 250) throw new InvalidOperationException("The custom profile path is clipped at the startup size.");
                var custom = Path.Combine(screenshotFolder, "Portable Codex profile");
                field.Text = custom;
                var other = tabs.TabPages.Cast<TabPage>().Single(tab => tab.Text == "Other MCP files");
                var extra = other.Controls.OfType<FlowLayoutPanel>().Single().Controls.OfType<TextBox>()
                    .Single(box => box.AccessibleName == "Additional VS Code MCP JSON files");
                var customFile = Path.Combine(screenshotFolder, "portable-user", "mcp.json");
                extra.Text = customFile;
                readPage?.Invoke();
                if (Value(request["agent_paths"], "codex") != custom ||
                    Items(request["extra_agent_files"]?["extra_vscode_mcp_paths"]).Single().GetValue<string>() != customFile)
                    throw new InvalidOperationException("The selected configuration paths did not reach the installation request.");
                tabs.SelectedTab = codex;
            }
            if (step == 6)
            {
                AppendLog("LOCAL_AI_HUB_SETUP_STAGE\tChecking the inference backend and selected models");
                if (installPhase?.Text != "Checking the inference backend and selected models")
                    throw new InvalidOperationException("The installation page did not show the current phase.");
            }
            SaveSmokeFrame(Path.Combine(screenshotFolder, $"step-{step}.png"));
        }
        step = 6;
        review = new JsonObject { ["service"] = true };
        result = new JsonObject {
            ["status"] = "completed", ["exit_code"] = 0, ["needs_repair"] = false,
        };
        if (InstallCompleted)
            throw new InvalidOperationException("Selected service requires a readiness result.");
        result["ready"] = false;
        Render();
        if (InstallCompleted || next.Text != "Review and retry" || !back.Enabled)
            throw new InvalidOperationException("Failed readiness must prevent completion.");
        SaveSmokeFrame(Path.Combine(screenshotFolder, "readiness-failed.png"));
        result["ready"] = "true";
        if (InstallCompleted)
            throw new InvalidOperationException("Invalid readiness must prevent completion.");
        result["ready"] = true;
        if (!InstallCompleted)
            throw new InvalidOperationException("Verified readiness must allow completion.");
        review["service"] = false;
        result["ready"] = null;
        if (!InstallCompleted)
            throw new InvalidOperationException("Unselected service must allow null readiness.");
        review["service"] = true;
        result = new JsonObject {
            ["status"] = "completed_with_manual_steps", ["exit_code"] = 0, ["ready"] = true,
            ["needs_repair"] = true, ["manual_actions"] = new JsonArray("Desktop installation failed."),
        };
        Render();
        if (next.Text != "Review and retry" || !back.Enabled)
            throw new InvalidOperationException("A partial component failure must offer repair.");
        SaveSmokeFrame(Path.Combine(screenshotFolder, "repair-result.png"));
        result["needs_repair"] = false;
        result["manual_actions"] = new JsonArray("Activate the Hub plugin in your coding agent.");
        Render();
        if (next.Text != "Finish" || back.Enabled)
            throw new InvalidOperationException("Manual client activation must not require another installation.");
        if (installer.LogPath is not string fullLog || !File.Exists(fullLog))
            throw new InvalidOperationException("Setup must retain its complete log outside the temporary checkout.");
        var savedLog = Path.Combine(screenshotFolder, "saved-setup.log");
        installer.SaveLog(savedLog);
        if (!File.ReadAllText(savedLog).Contains("Checking the inference backend", StringComparison.Ordinal))
            throw new InvalidOperationException("Saving the complete setup log must preserve the installation output while its writer is open.");
    }

    private void SaveSmokeFrame(string path)
    {
        using var frame = new Bitmap(Width, Height);
        DrawToBitmap(frame, new Rectangle(Point.Empty, Size));
        frame.Save(path, System.Drawing.Imaging.ImageFormat.Png);
    }
}
