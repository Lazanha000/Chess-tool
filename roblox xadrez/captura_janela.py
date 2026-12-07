"""captura_janela.py - Captura isolada de janela Win32 + deteccao de oclusao (v4.6).

v4.6: Reutiliza buffer GDI/HBITMAP entre frames (3-5x mais rapido), usa
ClientToScreen caso PrintWindow caia no fallback PW_CLIENTONLY e usa
amostragem de 9 pontos ignorando janelas do proprio processo (destaque.py).
"""

from __future__ import annotations
import ctypes
from ctypes import wintypes
import os
import numpy as np

PW_CLIENTONLY = 0x00000001
PW_RENDERFULLCONTENT = 0x00000002
DWMWA_EXTENDED_FRAME_BOUNDS = 9
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
BI_RGB = 0
DIB_RGB_COLORS = 0

if hasattr(ctypes, "windll"):
    _u32 = ctypes.windll.user32
    _g32 = ctypes.windll.gdi32
    _k32 = ctypes.windll.kernel32
    try:
        _dwm = ctypes.windll.dwmapi
    except Exception:
        _dwm = None
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    _k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    if _dwm:
        _dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        _dwm.DwmGetWindowAttribute.restype = ctypes.c_long
    _u32.IsWindow.argtypes = [wintypes.HWND]
    _u32.IsWindow.restype = wintypes.BOOL
    _u32.IsWindowVisible.argtypes = [wintypes.HWND]
    _u32.IsWindowVisible.restype = wintypes.BOOL
    _u32.IsIconic.argtypes = [wintypes.HWND]
    _u32.IsIconic.restype = wintypes.BOOL
    _u32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _u32.GetWindowTextLengthW.restype = ctypes.c_int
    _u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _u32.GetWindowTextW.restype = ctypes.c_int
    _u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _u32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
    _u32.EnumWindows.restype = wintypes.BOOL
    _u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _u32.GetWindowRect.restype = wintypes.BOOL
    _u32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _u32.ClientToScreen.restype = wintypes.BOOL
    _u32.GetWindowDC.argtypes = [wintypes.HWND]
    _u32.GetWindowDC.restype = wintypes.HDC
    _u32.GetDC.argtypes = [wintypes.HWND]
    _u32.GetDC.restype = wintypes.HDC
    _u32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _u32.ReleaseDC.restype = ctypes.c_int
    _u32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    _u32.PrintWindow.restype = wintypes.BOOL
    _g32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _g32.CreateCompatibleDC.restype = wintypes.HDC
    _g32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _g32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _g32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _g32.SelectObject.restype = wintypes.HGDIOBJ
    _g32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    _g32.GetDIBits.restype = ctypes.c_int
    _g32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _g32.DeleteObject.restype = wintypes.BOOL
    _g32.DeleteDC.argtypes = [wintypes.HDC]
    _g32.DeleteDC.restype = wintypes.BOOL
else:
    _u32 = _g32 = _k32 = _dwm = None


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


def _nome_processo(pid: int) -> str:
    if not _k32 or not pid:
        return ""
    h = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        sz = wintypes.DWORD(260)
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        _k32.CloseHandle(h)


def retangulo_janela(hwnd: int):
    """Retorna (left, top, width, height) real da janela no desktop."""
    if not _u32 or not hwnd or not _u32.IsWindow(hwnd):
        return None
    rect = wintypes.RECT()
    ok = False
    if _dwm:
        try:
            hr = _dwm.DwmGetWindowAttribute(
                wintypes.HWND(hwnd),
                DWMWA_EXTENDED_FRAME_BOUNDS,
                ctypes.byref(rect),
                ctypes.sizeof(rect),
            )
            ok = (hr == 0)
        except Exception:
            ok = False
    if not ok:
        if not _u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
            return None
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return None
    return int(rect.left), int(rect.top), int(w), int(h)


def listar_janelas() -> list[dict]:
    """Lista todas as janelas visiveis com titulo para selecao na aba do painel."""
    if not _u32:
        return []
    encontradas = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if not _u32.IsWindowVisible(hwnd):
            return True
        comp = _u32.GetWindowTextLengthW(hwnd)
        if comp <= 0:
            return True
        buf = ctypes.create_unicode_buffer(comp + 1)
        _u32.GetWindowTextW(hwnd, buf, comp + 1)
        titulo = buf.value.strip()
        if not titulo or titulo in ("Program Manager", "Settings", "Configurações"):
            return True
        minimizada = bool(_u32.IsIconic(hwnd))
        ret = retangulo_janela(hwnd)
        if not minimizada and (not ret or ret[2] < 160 or ret[3] < 160):
            return True
        if not ret:
            ret = (0, 0, 0, 0)
        pid = wintypes.DWORD(0)
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc = _nome_processo(int(pid.value))
        encontradas.append({
            "hwnd": int(hwnd),
            "titulo": titulo,
            "processo": proc,
            "left": ret[0],
            "top": ret[1],
            "width": ret[2],
            "height": ret[3],
        })
        return True

    _u32.EnumWindows(EnumWindowsProc(callback), 0)

    def _prio(j):
        p = j["processo"].lower()
        t = j["titulo"].lower()
        if "robloxplayerbeta" in p or ("windows10universal" in p and "roblox" in t):
            return (0, t)
        if t == "roblox" and p not in ("explorer.exe", "powershell.exe", "cmd.exe", "windowsterminal.exe"):
            return (1, t)
        if "roblox" in p:
            return (2, t)
        if "roblox" in t and p not in ("explorer.exe", "powershell.exe", "cmd.exe", "windowsterminal.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe", "code.exe"):
            return (3, t)
        return (4, t)

    encontradas.sort(key=_prio)
    return encontradas


def achar_janela_por_titulo(parte_titulo: str) -> int | None:
    if not parte_titulo:
        return None
    alvo = parte_titulo.lower()
    ignorados = {"explorer.exe", "powershell.exe", "cmd.exe", "windowsterminal.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe", "code.exe"}
    janelas = listar_janelas()
    if alvo == "roblox":
        for j in janelas:
            p = j["processo"].lower()
            t = j["titulo"].lower()
            if "robloxplayerbeta" in p or ("windows10universal" in p and "roblox" in t):
                return j["hwnd"]
        for j in janelas:
            if j["titulo"].lower() == "roblox" and j["processo"].lower() not in ignorados:
                return j["hwnd"]
    for j in janelas:
        if j["processo"].lower() in ignorados:
            continue
        if alvo in j["titulo"].lower() or alvo in j["processo"].lower():
            return j["hwnd"]
    return None


_GDI_CACHE = {"w": 0, "h": 0, "mem_dc": None, "bmp": None, "old": None, "buf": None}


def _obter_buffer_gdi(ref_dc, w: int, h: int):
    c = _GDI_CACHE
    if c["w"] == w and c["h"] == h and c["mem_dc"] and c["bmp"]:
        return c["mem_dc"], c["bmp"], c["buf"]
    if c["mem_dc"]:
        try:
            if c["old"]:
                _g32.SelectObject(c["mem_dc"], c["old"])
            if c["bmp"]:
                _g32.DeleteObject(c["bmp"])
            _g32.DeleteDC(c["mem_dc"])
        except Exception:
            pass
    mem_dc = _g32.CreateCompatibleDC(ref_dc)
    bmp = _g32.CreateCompatibleBitmap(ref_dc, w, h)
    old_obj = _g32.SelectObject(mem_dc, bmp)
    buf = (ctypes.c_ubyte * (w * h * 4))()
    c.update({"w": w, "h": h, "mem_dc": mem_dc, "bmp": bmp, "old": old_obj, "buf": buf})
    return mem_dc, bmp, buf


def capturar_janela(hwnd: int):
    """Captura exclusivamente o conteudo da janela 'hwnd' (mesmo coberta por outros apps)."""
    if not _u32 or not _g32:
        return None, "Win32 disponivel apenas no Windows."
    if not hwnd or not _u32.IsWindow(hwnd):
        return None, "Janela selecionada foi fechada."
    if _u32.IsIconic(hwnd):
        return None, "Janela minimizada: restaure a janela (pode deixar outras por cima)."

    rect = wintypes.RECT()
    if not _u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        return None, "Falha ao consultar coordenadas da janela."
    w = int(rect.right - rect.left)
    h = int(rect.bottom - rect.top)
    if w < 100 or h < 100:
        return None, "Janela pequena demais."

    ref_dc = _u32.GetDC(None)
    dc_owner = None
    if not ref_dc:
        ref_dc = _u32.GetWindowDC(wintypes.HWND(hwnd))
        dc_owner = wintypes.HWND(hwnd)
    if not ref_dc:
        return None, "Falha ao abrir DC de captura."

    try:
        mem_dc, bmp, buf = _obter_buffer_gdi(ref_dc, w, h)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB

        bgr = None
        bgr_info = None
        for flags in (PW_RENDERFULLCONTENT, PW_CLIENTONLY | PW_RENDERFULLCONTENT, 0):
            ok = _u32.PrintWindow(wintypes.HWND(hwnd), mem_dc, flags)
            if not ok:
                continue
            linhas = _g32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
            if linhas == 0:
                continue
            arr = np.frombuffer(buf, dtype=np.uint8).reshape((h, w, 4))
            cand = np.ascontiguousarray(arr[:, :, :3])
            lx, ty = int(rect.left), int(rect.top)
            if flags & PW_CLIENTONLY:
                pt = wintypes.POINT(0, 0)
                if _u32.ClientToScreen(wintypes.HWND(hwnd), ctypes.byref(pt)):
                    lx, ty = int(pt.x), int(pt.y)
            if float(cand[::16, ::16].mean()) >= 1.5:
                return cand, (lx, ty, w, h)
            bgr = cand
            bgr_info = (lx, ty, w, h)
        if bgr is not None and bgr_info is not None:
            return bgr, bgr_info
        return None, "PrintWindow nao conseguiu ler a superficie da janela."
    finally:
        _u32.ReleaseDC(dc_owner, ref_dc)


# ---------------------------------------------------------------- v4.4
if hasattr(ctypes, "windll"):
    _u32.WindowFromPoint.argtypes = [wintypes.POINT]
    _u32.WindowFromPoint.restype = wintypes.HWND
    _u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _u32.GetAncestor.restype = wintypes.HWND

GA_ROOT = 2
_MEU_PID = os.getpid()


def rect_bruto(hwnd: int):
    """(left, top, width, height) da janela em coordenadas de tela (mesma base do PrintWindow)."""
    if not _u32 or not hwnd or not _u32.IsWindow(hwnd):
        return None
    rect = wintypes.RECT()
    if not _u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        return None
    w, h = int(rect.right - rect.left), int(rect.bottom - rect.top)
    if w <= 0 or h <= 0:
        return None
    return int(rect.left), int(rect.top), w, h


def esta_minimizada(hwnd: int) -> bool:
    return bool(_u32 and hwnd and _u32.IsIconic(wintypes.HWND(hwnd)))


def _pid_da_janela(h) -> int:
    pid = wintypes.DWORD(0)
    _u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    return int(pid.value)


def pontos_descobertos(hwnd: int, left: int, top: int, width: int, height: int) -> int:
    """Conta quantos de 9 pontos da area pertencem visivelmente a janela alvo (0..9)."""
    try:
        if not _u32 or not hwnd:
            return 0
        pid_alvo = _pid_da_janela(wintypes.HWND(hwnd))
        coords = (0.18, 0.5, 0.82)
        ok = 0
        for fx in coords:
            for fy in coords:
                pt = wintypes.POINT(int(left + width * fx), int(top + height * fy))
                h = _u32.WindowFromPoint(pt)
                if not h:
                    continue
                raiz = _u32.GetAncestor(h, GA_ROOT) or h
                pid_r = _pid_da_janela(raiz)
                if int(raiz) == int(hwnd) or pid_r == pid_alvo or pid_r == _MEU_PID:
                    ok += 1
        return ok
    except Exception:
        return 0


def area_descoberta(hwnd: int, left: int, top: int, width: int, height: int) -> bool:
    return pontos_descobertos(hwnd, left, top, width, height) >= 5
