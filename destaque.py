"""destaque.py v4.8 - Destaque Win32 Anti-Aliased (UpdateLayeredWindow ARGB).

Novidades v4.8 (Rev 3 - Blindado contra interferencia em MSS):
- Casa de ORIGEM (peca para mover): cantoneiras L espessas em Ciano-Esmeralda (#00E5A8)
  confinadas a margem externa (0..8%) sem preenchimento interno.
- Casa de DESTINO (para onde mover): moldura dupla em Laranja/Ambar vibrante (#FF8C00)
  com 4 setas/marcas internas nas bordas medias (nao tampa o centro da peca nem os cantos).
- Seta direcional anti-aliased de alta visibilidade conectando Origem -> Destino sem
  contorno preto opaco que engane a visao computacional durante captura MSS.
- Zero preenchimento interno (fill_alpha = 0) para nunca alterar a cor de fundo nos
  cantos de referencia (_cantos_casa) da leitura de casas.
"""

import ctypes
from ctypes import wintypes
import math
import threading
import time

import cv2
import numpy as np

# Cores BGR para desenho ARGB (B, G, R)
BGR_ORIGEM = (168, 229, 0)       # Ciano-Esmeralda (#00E5A8)
BGR_DESTINO = (0, 140, 255)      # Laranja/Ambar (#FF8C00)
BGR_PRE = (92, 59, 255)          # Vermelho coral premove (#FF3B5C)
BGR_PRE_DEST = (249, 121, 232)   # Magenta premove (#E879F9)
BGR_CONTORNO = (22, 26, 38)      # Contorno suave de contraste (alpha reduzido)

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

SW_HIDE = 0
SW_SHOWNA = 8
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
BI_RGB = 0
GWL_EXSTYLE = -20
WM_DESTROY = 0x0002
PM_REMOVE = 0x0001


def retangulo_casa(reg: dict, sq_idx: int, inv: bool):
    rk, fl = sq_idx // 8, sq_idx % 8
    r, c = (rk, 7 - fl) if inv else (7 - rk, fl)
    cw, ch = reg["width"] / 8.0, reg["height"] / 8.0
    return (
        int(round(reg["left"] + c * cw)),
        int(round(reg["top"] + r * ch)),
        max(16, int(round(cw))),
        max(16, int(round(ch))),
    )


def _centro_casa_local(reg: dict, sq_idx: int, inv: bool):
    rk, fl = sq_idx // 8, sq_idx % 8
    r, c = (rk, 7 - fl) if inv else (7 - rk, fl)
    cw, ch = reg["width"] / 8.0, reg["height"] / 8.0
    return (c + 0.5) * cw, (r + 0.5) * ch, cw, ch


def renderizar_overlay_bgra(w: int, h: int, o_sq: int, d_sq: int, inv_f: bool, is_p: bool, mostrar_seta: bool) -> np.ndarray:
    """Desenha o overlay v4.8 em buffer BGRA pre-multiplicado (H, W, 4)."""
    w = max(64, int(w))
    h = max(64, int(h))
    rgb = np.zeros((h, w, 3), dtype=np.uint8)
    alp = np.zeros((h, w), dtype=np.uint8)

    c_orig = BGR_PRE if is_p else BGR_ORIGEM
    c_dest = BGR_PRE_DEST if is_p else BGR_DESTINO
    reg_local = {"left": 0, "top": 0, "width": w, "height": h}

    ox, oy, ow, oh = retangulo_casa(reg_local, o_sq, inv_f)
    dx, dy, dw, dh = retangulo_casa(reg_local, d_sq, inv_f)

    esp = max(4, min(7, int(round(min(ow, oh) * 0.08))))
    canto_len = max(12, int(round(min(ow, oh) * 0.30)))

    def desenhar_moldura(x0, y0, cw, ch, cor, eh_destino=False):
        # Mantem desenho na faixa externa (0..8% da casa), preservando os cantos 11..19%
        pad = 2
        x1 = min(w - 1, x0 + cw - 1 - pad)
        y1 = min(h - 1, y0 + ch - 1 - pad)
        x0 = max(0, x0 + pad)
        y0 = max(0, y0 + pad)
        if x1 <= x0 + 8 or y1 <= y0 + 8:
            return

        # Borda externa fina com halo suave (alpha 95 nao escurece o suficiente para enganar o leitor)
        cv2.rectangle(rgb, (x0, y0), (x1, y1), BGR_CONTORNO, max(2, esp // 2), cv2.LINE_AA)
        cv2.rectangle(alp, (x0, y0), (x1, y1), 95, max(2, esp // 2), cv2.LINE_AA)
        cv2.rectangle(rgb, (x0, y0), (x1, y1), cor, max(2, esp // 3 + 1), cv2.LINE_AA)
        cv2.rectangle(alp, (x0, y0), (x1, y1), 225 if eh_destino else 195, max(2, esp // 3 + 1), cv2.LINE_AA)

        # 4 cantoneiras L espessas e vibrantes
        cantos_pts = [
            ((x0, y0 + canto_len), (x0, y0), (x0 + canto_len, y0)),
            ((x1 - canto_len, y0), (x1, y0), (x1, y0 + canto_len)),
            ((x0, y1 - canto_len), (x0, y1), (x0 + canto_len, y1)),
            ((x1 - canto_len, y1), (x1, y1), (x1 - canto_len, y1)),
        ]
        # Corrigindo ponto final da quarta cantoneira (baixo-direita)
        cantos_pts[3] = ((x1 - canto_len, y1), (x1, y1), (x1, y1 - canto_len))
        for p1, p2, p3 in cantos_pts:
            pts = np.array([p1, p2, p3], dtype=np.int32)
            cv2.polylines(rgb, [pts], False, BGR_CONTORNO, esp + 2, cv2.LINE_AA)
            cv2.polylines(alp, [pts], False, 100, esp + 2, cv2.LINE_AA)
            cv2.polylines(rgb, [pts], False, cor, esp, cv2.LINE_AA)
            cv2.polylines(alp, [pts], False, 248, esp, cv2.LINE_AA)

        if eh_destino:
            # 4 setinhas apontando para dentro nos pontos medios das bordas (longe dos cantos e da peca)
            mx = (x0 + x1) // 2
            my = (y0 + y1) // 2
            tw = max(4, int(round(min(cw, ch) * 0.085)))
            th = max(5, int(round(min(cw, ch) * 0.105)))
            triangulos = [
                np.array([[mx - tw, y0 + 1], [mx + tw, y0 + 1], [mx, y0 + 1 + th]], dtype=np.int32),
                np.array([[mx - tw, y1 - 1], [mx + tw, y1 - 1], [mx, y1 - 1 - th]], dtype=np.int32),
                np.array([[x0 + 1, my - tw], [x0 + 1, my + tw], [x0 + 1 + th, my]], dtype=np.int32),
                np.array([[x1 - 1, my - tw], [x1 - 1, my + tw], [x1 - 1 - th, my]], dtype=np.int32),
            ]
            for tri in triangulos:
                cv2.polylines(rgb, [tri], True, BGR_CONTORNO, 2, cv2.LINE_AA)
                cv2.polylines(alp, [tri], True, 105, 2, cv2.LINE_AA)
                cv2.fillPoly(rgb, [tri], cor, cv2.LINE_AA)
                cv2.fillPoly(alp, [tri], 235, cv2.LINE_AA)

    # Origem: cantoneiras ciano-esmeralda (#00E5A8)
    desenhar_moldura(ox, oy, ow, oh, c_orig, eh_destino=False)
    # Destino: moldura + setinhas de alvo nas bordas em laranja/ambar (#FF8C00)
    desenhar_moldura(dx, dy, dw, dh, c_dest, eh_destino=True)

    # Seta direcional ligando Origem -> Destino (comeca e termina fora do miolo da peca)
    if mostrar_seta and o_sq != d_sq:
        x1, y1, cw, ch = _centro_casa_local(reg_local, o_sq, inv_f)
        x2, y2, _, _ = _centro_casa_local(reg_local, d_sq, inv_f)
        dist = math.hypot(x2 - x1, y2 - y1)
        if dist > 8.0:
            ux, uy = (x2 - x1) / dist, (y2 - y1) / dist
            sq_sz = min(cw, ch)
            recuo_ini = min(dist * 0.32, sq_sz * 0.34)
            recuo_fim = min(dist * 0.28, sq_sz * 0.28)
            sx1, sy1 = int(round(x1 + ux * recuo_ini)), int(round(y1 + uy * recuo_ini))
            sx2, sy2 = int(round(x2 - ux * recuo_fim)), int(round(y2 - uy * recuo_fim))
            seg_dist = math.hypot(sx2 - sx1, sy2 - sy1)
            if seg_dist >= 6.0:
                esp_seta = max(4, min(9, int(round(sq_sz * 0.095))))
                tip = min(0.55, max(0.22, (sq_sz * 0.30) / seg_dist))

                # Halo suave de contraste (alpha 90, nao preto opaco)
                cv2.arrowedLine(rgb, (sx1, sy1), (sx2, sy2), BGR_CONTORNO, esp_seta + 2, cv2.LINE_AA, tipLength=tip)
                cv2.arrowedLine(alp, (sx1, sy1), (sx2, sy2), 90, esp_seta + 2, cv2.LINE_AA, tipLength=tip)

                mx, my = int(round((sx1 + sx2) * 0.5)), int(round((sy1 + sy2) * 0.5))
                cv2.line(rgb, (sx1, sy1), (mx, my), c_orig, esp_seta, cv2.LINE_AA)
                cv2.line(alp, (sx1, sy1), (mx, my), 215, esp_seta, cv2.LINE_AA)
                cv2.arrowedLine(rgb, (mx, my), (sx2, sy2), c_dest, esp_seta, cv2.LINE_AA, tipLength=min(0.80, tip * 1.65))
                cv2.arrowedLine(alp, (mx, my), (sx2, sy2), 235, esp_seta, cv2.LINE_AA, tipLength=min(0.80, tip * 1.65))

    # Pre-multiplica BGR pelo Alpha para UpdateLayeredWindow (AC_SRC_ALPHA)
    bgra = np.empty((h, w, 4), dtype=np.uint8)
    a_f = alp.astype(np.float32) / 255.0
    bgra[..., 0] = np.clip(rgb[..., 0].astype(np.float32) * a_f, 0, 255).astype(np.uint8)
    bgra[..., 1] = np.clip(rgb[..., 1].astype(np.float32) * a_f, 0, 255).astype(np.uint8)
    bgra[..., 2] = np.clip(rgb[..., 2].astype(np.float32) * a_f, 0, 255).astype(np.uint8)
    bgra[..., 3] = alp
    return np.ascontiguousarray(bgra)


class Destaque:
    def __init__(self, estado_dict: dict):
        self.S = estado_dict
        self.reg = None
        self.ativo = False
        self.th = None
        self.pronto = threading.Event()
        self._stop = threading.Event()
        self._acordar = threading.Event()

    def acordar(self):
        self._acordar.set()

    def atualizar_regiao(self, reg: dict):
        self.reg = dict(reg)
        self._acordar.set()

    def ligar(self, reg: dict, _tela=None, _vazia=None):
        self.reg = dict(reg)
        self.ativo = True
        if self.th is None or not self.th.is_alive():
            self._stop.clear()
            self.pronto.clear()
            self.th = threading.Thread(target=self._loop, daemon=True)
            self.th.start()
            self.pronto.wait(1.0)
        self._acordar.set()
        return True, None

    def desligar(self):
        self.ativo = False
        self.S["dest_geometria"] = None
        self._stop.set()
        self._acordar.set()

    def _loop(self):
        if not hasattr(ctypes, "windll"):
            self.pronto.set()
            return
        u32 = ctypes.windll.user32
        g32 = ctypes.windll.gdi32
        k32 = ctypes.windll.kernel32

        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HANDLE),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HANDLE),
            ]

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

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [
                ("BlendOp", ctypes.c_ubyte),
                ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte),
            ]

        class SIZE(ctypes.Structure):
            _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]

        u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u32.DefWindowProcW.restype = LRESULT
        k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k32.GetModuleHandleW.restype = wintypes.HINSTANCE
        u32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        u32.RegisterClassExW.restype = wintypes.ATOM
        u32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        u32.CreateWindowExW.restype = wintypes.HWND
        u32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        u32.SetWindowPos.restype = wintypes.BOOL
        u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u32.ShowWindow.restype = wintypes.BOOL
        u32.UpdateLayeredWindow.argtypes = [
            wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
            ctypes.POINTER(SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
            wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
        ]
        u32.UpdateLayeredWindow.restype = wintypes.BOOL
        u32.GetDC.argtypes = [wintypes.HWND]
        u32.GetDC.restype = wintypes.HDC
        u32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        u32.ReleaseDC.restype = ctypes.c_int
        u32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        u32.PeekMessageW.restype = wintypes.BOOL
        u32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u32.TranslateMessage.restype = wintypes.BOOL
        u32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u32.DispatchMessageW.restype = LRESULT
        u32.DestroyWindow.argtypes = [wintypes.HWND]
        u32.DestroyWindow.restype = wintypes.BOOL
        k32.GetLastError.argtypes = []
        k32.GetLastError.restype = wintypes.DWORD
        u32.GetForegroundWindow.argtypes = []
        u32.GetForegroundWindow.restype = wintypes.HWND
        u32.IsWindowVisible.argtypes = [wintypes.HWND]
        u32.IsWindowVisible.restype = wintypes.BOOL
        u32.IsIconic.argtypes = [wintypes.HWND]
        u32.IsIconic.restype = wintypes.BOOL
        u32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u32.GetWindowLongW.restype = ctypes.c_long
        u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u32.GetWindowRect.restype = wintypes.BOOL

        g32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        g32.CreateCompatibleDC.restype = wintypes.HDC
        g32.DeleteDC.argtypes = [wintypes.HDC]
        g32.DeleteDC.restype = wintypes.BOOL
        g32.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
        ]
        g32.CreateDIBSection.restype = wintypes.HBITMAP
        g32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        g32.SelectObject.restype = wintypes.HGDIOBJ
        g32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        g32.DeleteObject.restype = wintypes.BOOL

        def wndproc(hwnd, msg, wp, lp):
            if msg == WM_DESTROY:
                return 0
            return u32.DefWindowProcW(hwnd, msg, wp, lp)

        proc_cb = WNDPROC(wndproc)
        hinst = k32.GetModuleHandleW(None)
        cls_name = "XadrezDestaqueV48_%d" % int(time.time() * 1000)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0x0003
        wc.lpfnWndProc = proc_cb
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        u32.RegisterClassExW(ctypes.byref(wc))

        ex_style = WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        hw_ov = u32.CreateWindowExW(ex_style, cls_name, "", WS_POPUP, -32000, -32000, 10, 10, None, None, hinst, None)
        if not hw_ov:
            self.S["dest_info"] = "ERRO: o Windows nao criou a janela do destaque (codigo %s)" % k32.GetLastError()
            self.S["status"] = self.S["dest_info"]
            self.pronto.set()
            return

        self.pronto.set()

        dib_w = dib_h = 0
        mem_dc = None
        hbmp = None
        bits_ptr = ctypes.c_void_p()
        ult_chave = None
        visivel = False
        ult_z = 0.0

        def liberar_dib():
            nonlocal dib_w, dib_h, mem_dc, hbmp, bits_ptr
            if hbmp:
                g32.DeleteObject(hbmp)
                hbmp = None
            if mem_dc:
                g32.DeleteDC(mem_dc)
                mem_dc = None
            dib_w = dib_h = 0
            bits_ptr = ctypes.c_void_p()

        def garantir_dib(w, h):
            nonlocal dib_w, dib_h, mem_dc, hbmp, bits_ptr
            if mem_dc and hbmp and dib_w == w and dib_h == h:
                return True
            liberar_dib()
            scr_dc = u32.GetDC(None)
            mem_dc = g32.CreateCompatibleDC(scr_dc)
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = w
            bmi.bmiHeader.biHeight = -h  # top-down
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = BI_RGB
            hbmp = g32.CreateDIBSection(scr_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits_ptr), None, 0)
            u32.ReleaseDC(None, scr_dc)
            if not hbmp or not bits_ptr.value:
                liberar_dib()
                return False
            g32.SelectObject(mem_dc, hbmp)
            dib_w, dib_h = w, h
            return True

        def aplicar_overlay(rg, o_sq, d_sq, inv_f, is_p, com_seta, forcar_z):
            nonlocal ult_chave, visivel
            x = int(rg["left"])
            y = int(rg["top"])
            w = max(64, int(rg["width"]))
            h = max(64, int(rg["height"]))
            chave = (x, y, w, h, o_sq, d_sq, inv_f, is_p, com_seta)
            if ult_chave != chave:
                if not garantir_dib(w, h):
                    return False
                bgra = renderizar_overlay_bgra(w, h, o_sq, d_sq, inv_f, is_p, com_seta)
                ctypes.memmove(bits_ptr.value, bgra.ctypes.data, w * h * 4)
                pt_dst = wintypes.POINT(x, y)
                pt_src = wintypes.POINT(0, 0)
                sz = SIZE(w, h)
                bf = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
                scr_dc = u32.GetDC(None)
                ok = u32.UpdateLayeredWindow(
                    hw_ov, scr_dc, ctypes.byref(pt_dst), ctypes.byref(sz),
                    mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(bf), ULW_ALPHA
                )
                u32.ReleaseDC(None, scr_dc)
                if not ok:
                    return False
                ult_chave = chave
                u32.SetWindowPos(hw_ov, wintypes.HWND(-1), x, y, w, h, SWP_NOACTIVATE)
                u32.ShowWindow(hw_ov, SW_SHOWNA)
            elif forcar_z:
                u32.SetWindowPos(hw_ov, wintypes.HWND(-1), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            self.S["dest_geometria"] = (o_sq, d_sq, inv_f, is_p, com_seta)
            visivel = True
            return True

        def esconder_tudo():
            nonlocal visivel, ult_chave
            self.S["dest_geometria"] = None
            if visivel:
                u32.ShowWindow(hw_ov, SW_HIDE)
                ult_chave = None
                visivel = False

        def tabuleiro_visivel(rg):
            hwnd_alvo = self.S.get("hwnd_alvo")
            if not hwnd_alvo:
                return True
            if u32.IsIconic(wintypes.HWND(hwnd_alvo)):
                return False
            fg = u32.GetForegroundWindow()
            if not fg or int(fg) in (int(hwnd_alvo), int(hw_ov)):
                return True
            if u32.IsWindowVisible(fg) and not u32.IsIconic(fg):
                ex = u32.GetWindowLongW(fg, GWL_EXSTYLE)
                if not (ex & WS_EX_TRANSPARENT):
                    rc = wintypes.RECT()
                    if u32.GetWindowRect(fg, ctypes.byref(rc)):
                        bx0 = int(rg["left"])
                        by0 = int(rg["top"])
                        bx1 = bx0 + int(rg["width"])
                        by1 = by0 + int(rg["height"])
                        area_tab = max(1, (bx1 - bx0) * (by1 - by0))
                        ix0 = max(bx0, rc.left)
                        iy0 = max(by0, rc.top)
                        ix1 = min(bx1, rc.right)
                        iy1 = min(by1, rc.bottom)
                        if ix1 > ix0 and iy1 > iy0:
                            if (ix1 - ix0) * (iy1 - iy0) >= area_tab * 0.65:
                                return False
            return True

        msg = wintypes.MSG()
        erros_seguidos = 0
        try:
            while not self._stop.is_set():
                try:
                    while u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                        u32.TranslateMessage(ctypes.byref(msg))
                        u32.DispatchMessageW(ctypes.byref(msg))
                    rg = dict(self.reg) if (self.ativo and self.reg) else None
                    fen = self.S.get("fen")
                    inv = self.S.get("inv")
                    melhor = self.S.get("melhor")
                    pre = self.S.get("pre")
                    com_seta = bool(self.S.get("seta", True))
                    alvo = None
                    motivo = "ok"
                    if not rg:
                        motivo = "sem regiao do tabuleiro"
                    elif not fen or inv is None:
                        motivo = "tabuleiro ainda nao lido"
                    elif not self.S.get("sinc", True):
                        motivo = "oculto: leitura nao sincronizada com a partida"
                    elif not tabuleiro_visivel(rg):
                        motivo = "oculto: outro app cobre o tabuleiro"
                    else:
                        vez_br = fen.split()[1] == "w"
                        sua_vez = vez_br != bool(inv)
                        mv_uci = melhor if sua_vez else (pre if self.S.get("premove", True) else None)
                        eh_pre = not sua_vez and bool(mv_uci)
                        if mv_uci and len(mv_uci) >= 4:
                            orig = (ord(mv_uci[0]) - 97) + (int(mv_uci[1]) - 1) * 8
                            dest = (ord(mv_uci[2]) - 97) + (int(mv_uci[3]) - 1) * 8
                            alvo = (orig, dest, bool(inv), eh_pre)
                        else:
                            motivo = "calculando lance..." if sua_vez else "aguardando lance do oponente"
                    if alvo:
                        agora = time.time()
                        forcar_z = (not visivel) or (agora - ult_z > 0.45)
                        if forcar_z:
                            ult_z = agora
                        o_sq, d_sq, inv_f, is_p = alvo
                        ok_ov = aplicar_overlay(rg, o_sq, d_sq, inv_f, is_p, com_seta, forcar_z)
                        if ok_ov:
                            self.S["dest_vis"] = "p" if is_p else "l"
                            self.S["dest_real"] = True
                            self.S["dest_info"] = "mostrando %s (v4.8)" % ("premove" if is_p else "melhor lance")
                        else:
                            self.S["dest_info"] = "falha UpdateLayeredWindow"
                    else:
                        esconder_tudo()
                        self.S["dest_vis"] = None
                        self.S["dest_info"] = motivo
                    erros_seguidos = 0
                except Exception as err_volta:
                    erros_seguidos += 1
                    import traceback
                    traceback.print_exc()
                    self.S["dest_info"] = "erro no destaque: %s" % err_volta
                    if erros_seguidos >= 20:
                        raise
                    time.sleep(0.1)
                self._acordar.wait(0.015)
                self._acordar.clear()
        except Exception as err:
            import traceback
            traceback.print_exc()
            self.S["status"] = "Erro no destaque: %s" % err
        finally:
            esconder_tudo()
            liberar_dib()
            try:
                u32.DestroyWindow(hw_ov)
            except Exception:
                pass
