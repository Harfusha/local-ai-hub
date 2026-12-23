"""Opt-in WinApp test against a disposable, non-activating Windows Forms window."""
import base64
import ctypes
from ctypes import wintypes
import io
import os
from pathlib import Path
import subprocess
import time

import pytest

from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.automation_adapters import window_identity
from local_ai_hub.automation_service import create_automation_broker


_FORM = """
using System;
using System.IO;
using System.Windows.Forms;
using System.Drawing;
class Fixture : Form {
 protected override bool ShowWithoutActivation { get {return true;} }
 [STAThread] static void Main(){
  var f=new Fixture{Text="Local Hub automation fixture",Width=340,Height=165,ShowInTaskbar=false,StartPosition=FormStartPosition.Manual,Location=new Point(40,40)};
  var input=new TextBox{Name="Input",AccessibleName="SampleInput",Text="initial",Left=16,Top=15,Width=270};
  var button=new Button{Name="Apply",AccessibleName="Apply",Text="Apply",Left=16,Top=55};
  if(Environment.GetEnvironmentVariable("LOCAL_AI_AUTOMATION_PHYSICAL")=="1"){
   f.TopMost=true;
   input.KeyDown += (sender,e)=>{if(e.KeyCode==Keys.Right) File.WriteAllText("pressed","right");};
   button.MouseMove += delegate{File.WriteAllText("hovered","yes");};
  }
  button.Click += delegate{File.WriteAllText("applied",input.Text);input.Text="Saved";};
  f.Controls.Add(input);f.Controls.Add(button);
  var timer=new Timer{Interval=150};
  timer.Tick+=delegate{if(File.Exists("stop"))f.Close();};
  f.Shown+=delegate{File.WriteAllText("hwnd",f.Handle.ToInt64().ToString());timer.Start();};
  var exit=new Timer{Interval=45000};exit.Tick+=delegate{f.Close();};exit.Start();
  Application.Run(f);
 }
}
"""


@pytest.mark.skipif(os.name != "nt" or not os.environ.get("LOCAL_AI_AUTOMATION_WINAPP"),
                    reason="requires an explicit installed Windows WinApp CLI")
@pytest.mark.parametrize("physical", [False, pytest.param(True, marks=pytest.mark.skipif(
    os.environ.get("LOCAL_AI_AUTOMATION_PHYSICAL") != "1", reason="requires an idle interactive desktop",
))])
def test_winapp_owned_form(tmp_path, physical):
    from PIL import Image

    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    (tmp_path / "Fixture.cs").write_text(_FORM, encoding="utf-8")
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/out:Fixture.exe", "Fixture.cs"],
                   cwd=tmp_path, check=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    exe = tmp_path / "Fixture.exe"
    store = ArtifactStore(tmp_path)
    broker = create_automation_broker({
        "server": {"state_dir": str(tmp_path)},
        "automation": {
            "enabled": True, "allowed_targets": [],
            "winapp_executable": os.environ["LOCAL_AI_AUTOMATION_WINAPP"],
            "allowed_applications": {"fixture": str(exe)}, "allow_physical_input": physical,
        },
    }, store)

    def call(**request):
        result = broker.execute(root=str(tmp_path), task_id="owned-winforms", request=request)
        assert result["success"], result.get("error")
        return result["automation"]

    if physical:
        user = ctypes.windll.user32
        last = (wintypes.DWORD * 2)(8, 0)
        assert user.GetLastInputInfo(last)
        if (ctypes.windll.kernel32.GetTickCount() - last[1]) % (2**32) < 15000:
            pytest.skip("desktop is in active use")
        original = wintypes.POINT()
        assert user.GetCursorPos(ctypes.byref(original))
    proc = subprocess.Popen([str(exe)], cwd=tmp_path, creationflags=subprocess.CREATE_NO_WINDOW,
                            env={**os.environ, "LOCAL_AI_AUTOMATION_PHYSICAL": str(int(physical))})
    try:
        handle = tmp_path / "hwnd"
        deadline = time.monotonic() + 6
        while not handle.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        hwnd = int(handle.read_text())
        assert window_identity(hwnd)["pid"] == proc.pid
        session = call(op="open", mode="desktop", application="fixture", window_id=hwnd)
        auth = {key: session[key] for key in ("session_key", "session_id")}

        def act(command, **fields):
            return call(op="act", **auth, request_id=str(time.time_ns()), command=command, **fields)

        assert "SampleInput" in str(act("inspect"))
        assert act("get_value", selector="SampleInput")["text"] == "initial"
        text = "Příliš žluťoučký"
        act("set_value", selector="SampleInput", text=text)
        assert act("get_value", selector="SampleInput")["text"] == text
        if physical:
            act("focus", selector="SampleInput")
            assert user.GetForegroundWindow() == hwnd
            act("press", selector="SampleInput", key="right")
            assert (tmp_path / "pressed").is_file()
            assert user.GetForegroundWindow() == hwnd
            act("hover", selector="Apply")
            assert (tmp_path / "hovered").is_file()
            point = wintypes.POINT()
            assert user.GetCursorPos(ctypes.byref(point))
            assert window_identity(user.WindowFromPoint(point))["pid"] == proc.pid
            assert user.GetForegroundWindow() == hwnd
            act("click", selector="Apply")
        else:
            act("invoke", selector="Apply")
        assert act("get_value", selector="SampleInput")["text"] == "Saved"
        assert (tmp_path / "applied").read_text(encoding="utf-8-sig") == text
        binary = store.get_binary(act("screenshot")["artifact_id"])
        with Image.open(io.BytesIO(base64.b64decode(binary["data_base64"]))) as image:
            assert image.format == "PNG"
            low, high = image.convert("L").getextrema()
            assert low < high
        call(op="close", **auth)
        assert proc.poll() is None
    finally:
        if physical and proc.poll() is None:
            current = wintypes.POINT()
            if user.GetCursorPos(ctypes.byref(current)):
                pid = wintypes.DWORD()
                user.GetWindowThreadProcessId(user.WindowFromPoint(current), ctypes.byref(pid))
                if pid.value == proc.pid:
                    user.SetCursorPos(original.x, original.y)
        (tmp_path / "stop").touch()
        broker.close()
        proc.wait(timeout=6)
