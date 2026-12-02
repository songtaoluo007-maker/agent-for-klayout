"""Launch KLayout detached and grab a window shot. Used to verify the dock."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import win32com.client
import win32con
import win32gui
import win32ui
from PIL import Image

OUT = Path(__file__).resolve().parents[1] / "out"
OUT.mkdir(exist_ok=True)
SHOT = OUT / "e2e-dock.png"
EXE = Path(os.environ["APPDATA"]) / "KLayout" / "klayout_app.exe"
GDS = Path(r"C:\Users\Administrator\Documents\klayout-panel\samples\00_new.gds")


def launch():
    cmd = 'cmd.exe /c start "" "{exe}" -e "{gds}"'.format(exe=EXE, gds=GDS)
    locator = win32com.client.Dispatch("WbemScripting.SWbemLocator")
    svc = locator.ConnectServer(".", "root\\cimv2")
    startup = svc.Get("Win32_ProcessStartup").SpawnInstance_()
    startup.ShowWindow = 1
    process = svc.Get("Win32_Process")
    in_params = process.Methods_("Create").InParameters.SpawnInstance_()
    in_params.CommandLine = cmd
    in_params.CurrentDirectory = str(GDS.parent)
    in_params.ProcessStartupInformation = startup
    # Environment cannot be set reliably here; smoke uses a sidecar file instead.
    result = process.ExecMethod_("Create", in_params)
    return result.ProcessId, result.ReturnValue


def find_hwnd(timeout_s=25):
    deadline = time.time() + timeout_s
    found = []

    def enum(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd) or ""
        if "KLayout" in title:
            found.append((hwnd, title))

    while time.time() < deadline:
        found.clear()
        win32gui.EnumWindows(enum, None)
        if found:
            return found[0]
        time.sleep(0.4)
    return None, None


def grab(hwnd, path: Path):
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    w, h = max(right - left, 1), max(bottom - top, 1)
    hwnd_dc = win32gui.GetWindowDC(hwnd)
    mfc = win32ui.CreateDCFromHandle(hwnd_dc)
    save = mfc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mfc, w, h)
    save.SelectObject(bmp)
    save.BitBlt((0, 0), (w, h), mfc, (0, 0), win32con.SRCCOPY)
    bits = bmp.GetBitmapBits(True)
    img = Image.frombuffer("RGB", (w, h), bits, "raw", "BGRX", 0, 1)
    img.save(path)
    win32gui.DeleteObject(bmp.GetHandle())
    save.DeleteDC()
    mfc.DeleteDC()
    win32gui.ReleaseDC(hwnd, hwnd_dc)


if __name__ == "__main__":
    if not EXE.exists():
        sys.exit("missing klayout")
    flag = Path.home() / "KLayout" / "agent_channel_smoke.txt"
    flag.write_text("chat", encoding="utf-8")
    print("create", launch())
    hwnd, title = find_hwnd()
    print("hwnd", hwnd, title)
    if not hwnd:
        sys.exit("no window")
    time.sleep(10)
    grab(hwnd, SHOT)
    print("wrote", SHOT, "size", SHOT.stat().st_size)
