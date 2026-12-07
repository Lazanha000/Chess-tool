"""captura_janela.py - Captura isolada de janela Win32 (v4.2).

Usa PrintWindow(..., PW_RENDERFULLCONTENT=2) para capturar o buffer proprio
da janela escolhida (ex: Roblox), mantendo a leitura em tempo real MESMO
quando outras janelas (WhatsApp, navegador, painel, chat) ficam por cima dela.
"""

from __future__ import annotations
import ctypes
from ctypes import wintypes
import numpy as np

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
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    _u32.GetWindowDC.argtypes = [wintypes.HWND]
    _u32.GetWindowDC.restype = wintypes.HDC
    _u32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _u32.ReleaseDC.restype = ctypes.c_int
    _g32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _g32.CreateCompatibleDC.restype = wintypes.HDC
    _g32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _g32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _g32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _g32.SelectObject.restype = wintypes.HGDIOBJ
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
        if not _u32.IsWindowVisible(hwnd) or _u32.IsIconic(hwnd):
            return True
        comp = _u32.GetWindowTextLengthW(hwnd)
        if comp <= 0:
            return True
        buf = ctypes.create_unicode_buffer(comp + 1)
        _u32.GetWindowTextW(hwnd, buf, comp + 1)
        titulo = buf.value.strip()
        if not titulo or titulo in ("Program Manager", "Settings", "Configurações"):
            return True
        ret = retangulo_janela(hwnd)
        if not ret or ret[2] < 160 or ret[3] < 160:
            return True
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
    encontradas.sort(key=lambda j: (0 if "roblox" in (j["titulo"] + " " + j["processo"]).lower() else 1, j["titulo"].lower()))
    return encontradas


def achar_janela_por_titulo(parte_titulo: str) -> int | None:
    if not parte_titulo:
        return None
    alvo = parte_titulo.lower()
    for j in listar_janelas():
        if alvo in j["titulo"].lower() or alvo in j["processo"].lower():
            return j["hwnd"]
    return None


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

    hwnd_dc = _u32.GetWindowDC(wintypes.HWND(hwnd))
    if not hwnd_dc:
        return None, "Falha ao abrir DC da janela."

    mem_dc = _g32.CreateCompatibleDC(hwnd_dc)
    bmp = _g32.CreateCompatibleBitmap(hwnd_dc, w, h)
    old_obj = _g32.SelectObject(mem_dc, bmp)

    try:
        ok = _u32.PrintWindow(wintypes.HWND(hwnd), mem_dc, PW_RENDERFULLCONTENT)
        if not ok:
            ok = _u32.PrintWindow(wintypes.HWND(hwnd), mem_dc, 0)
        if not ok:
            return None, "PrintWindow nao conseguiu ler a superficie da janela."

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB

        buf = (ctypes.c_ubyte * (w * h * 4))()
        linhas = _g32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
        if linhas == 0:
            return None, "GetDIBits retornou imagem vazia."

        arr = np.frombuffer(buf, dtype=np.uint8).reshape((h, w, 4))
        bgr = np.ascontiguousarray(arr[:, :, :3])
        return bgr, (int(rect.left), int(rect.top), w, h)
    finally:
        _g32.SelectObject(mem_dc, old_obj)
        _g32.DeleteObject(bmp)
        _g32.DeleteDC(mem_dc)
        _u32.ReleaseDC(wintypes.HWND(hwnd), hwnd_dc)
