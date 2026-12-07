"""destaque.py v4.2 - Destaque Win32 por Regiao Oca (SetWindowRgn), sem bloco preto.

Por que a v4.1 exibia um bloco preto no canto superior esquerdo:
- O Tkinter criava uma janela 200x200 preta no (0,0) com -transparentcolor que falhava
  quando WS_EX_LAYERED/WS_EX_TOOLWINDOW era alterado ou quando S['melhor'] ainda era None.

Solucao definitiva v4.2:
- Zero Tkinter e zero colorkey preto: usa 2 janelas Win32 puras com SetWindowRgn
  (CreateRectRgn - miolo interno via CombineRgn RGN_DIFF). O interior da casa
  literalmente NAO EXISTE na janela: e fisicamente impossivel aparecer bloco preto.
- WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW:
  nunca rouba foco e deixa o clique passar direto para o Roblox.
- Verifica se o tabuleiro do Roblox esta visivel na tela antes de exibir o contorno
  (se outro app maximizado cobrir o Roblox, o destaque se oculta com SW_HIDE).
"""

import ctypes
from ctypes import wintypes
import threading
import time

# COLORREF = 0x00BBGGRR
COR_ORIGEM = 0x0081B910    # Verde esmeralda (#10B981)
COR_DESTINO = 0x000B9EF5   # Laranja/ambar (#F59E0B)
COR_PRE = 0x004444EF       # Vermelho premove (#EF4444)
COR_PRE_DEST = 0x008571FB  # Rosa premove (#FB7185)
COR_BORDA = 0x00160D09     # Borda escura de contraste

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

SW_HIDE = 0
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
RGN_DIFF = 4
GA_ROOT = 2
WM_PAINT = 0x000F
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


class Destaque:
    def __init__(self, estado_dict: dict):
        self.S = estado_dict
        self.reg = None
        self.ativo = False
        self.th = None
        self.pronto = threading.Event()
        self._stop = threading.Event()

    def atualizar_regiao(self, reg: dict):
        self.reg = dict(reg)

    def ligar(self, reg: dict, _tela=None, _vazia=None):
        self.reg = dict(reg)
        self.ativo = True
        if self.th is None or not self.th.is_alive():
            self._stop.clear()
            self.pronto.clear()
            self.th = threading.Thread(target=self._loop, daemon=True)
            self.th.start()
            self.pronto.wait(2.0)
        return True, None

    def desligar(self):
        self.ativo = False
        self._stop.set()

    def _loop(self):
        if not hasattr(ctypes, "windll"):
            self.pronto.set()
            return

        u32 = ctypes.windll.user32
        g32 = ctypes.windll.gdi32
        k32 = ctypes.windll.kernel32

        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u32.DefWindowProcW.restype = LRESULT
        k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k32.GetModuleHandleW.restype = wintypes.HINSTANCE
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
        u32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
        u32.SetWindowRgn.restype = ctypes.c_int
        u32.WindowFromPoint.argtypes = [wintypes.POINT]
        u32.WindowFromPoint.restype = wintypes.HWND
        u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u32.GetAncestor.restype = wintypes.HWND
        u32.IsIconic.argtypes = [wintypes.HWND]
        u32.IsIconic.restype = wintypes.BOOL
        u32.BeginPaint.restype = wintypes.HDC
        u32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
        g32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
        g32.CreateSolidBrush.restype = wintypes.HBRUSH
        g32.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        g32.CreateRectRgn.restype = wintypes.HRGN
        g32.CombineRgn.argtypes = [wintypes.HRGN, wintypes.HRGN, wintypes.HRGN, ctypes.c_int]
        g32.CombineRgn.restype = ctypes.c_int
        g32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        g32.DeleteObject.restype = wintypes.BOOL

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

        class PAINTSTRUCT(ctypes.Structure):
            _fields_ = [
                ("hdc", wintypes.HDC),
                ("fErase", wintypes.BOOL),
                ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL),
                ("fIncUpdate", wintypes.BOOL),
                ("rgbReserved", ctypes.c_byte * 32),
            ]

        cores_janela = {}

        def wndproc(hwnd, msg, wp, lp):
            if msg == WM_PAINT:
                ps = PAINTSTRUCT()
                hdc = u32.BeginPaint(hwnd, ctypes.byref(ps))
                cor = cores_janela.get(int(hwnd), COR_ORIGEM)
                rc = wintypes.RECT()
                u32.GetClientRect(hwnd, ctypes.byref(rc))
                br_borda = g32.CreateSolidBrush(COR_BORDA)
                br_cor = g32.CreateSolidBrush(cor)
                u32.FillRect(hdc, ctypes.byref(rc), br_borda)
                rc_in = wintypes.RECT(rc.left + 2, rc.top + 2, rc.right - 2, rc.bottom - 2)
                u32.FillRect(hdc, ctypes.byref(rc_in), br_cor)
                g32.DeleteObject(br_borda)
                g32.DeleteObject(br_cor)
                u32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            if msg == WM_DESTROY:
                return 0
            return u32.DefWindowProcW(hwnd, msg, wp, lp)

        proc_cb = WNDPROC(wndproc)
        hinst = k32.GetModuleHandleW(None)
        cls_name = "XadrezDestaqueOco_%d" % int(time.time() * 1000)

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = proc_cb
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        u32.RegisterClassExW(ctypes.byref(wc))

        ex_style = WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        hw_orig = u32.CreateWindowExW(ex_style, cls_name, "", WS_POPUP, -32000, -32000, 10, 10, None, None, hinst, None)
        hw_dest = u32.CreateWindowExW(ex_style, cls_name, "", WS_POPUP, -32000, -32000, 10, 10, None, None, hinst, None)

        cores_janela[int(hw_orig)] = COR_ORIGEM
        cores_janela[int(hw_dest)] = COR_DESTINO

        self.pronto.set()

        ult_geom = {int(hw_orig): None, int(hw_dest): None}
        visivel = False

        def aplicar_anel(hwnd, x, y, w, h, cor):
            cores_janela[int(hwnd)] = cor
            esp = max(5, round(min(w, h) * 0.10))
            chave = (x, y, w, h, esp, cor)
            if ult_geom[int(hwnd)] != chave:
                ult_geom[int(hwnd)] = chave
                r_out = g32.CreateRectRgn(0, 0, w, h)
                r_in = g32.CreateRectRgn(esp, esp, max(esp + 1, w - esp), max(esp + 1, h - esp))
                g32.CombineRgn(r_out, r_out, r_in, RGN_DIFF)
                g32.DeleteObject(r_in)
                u32.SetWindowRgn(hwnd, r_out, True)
                u32.SetWindowPos(hwnd, wintypes.HWND(-1), int(x), int(y), int(w), int(h), SWP_NOACTIVATE | SWP_SHOWWINDOW)
                u32.InvalidateRect(hwnd, None, True)
            else:
                u32.SetWindowPos(hwnd, wintypes.HWND(-1), int(x), int(y), int(w), int(h), SWP_NOACTIVATE | SWP_SHOWWINDOW)

        def esconder_tudo():
            nonlocal visivel
            if visivel:
                u32.ShowWindow(hw_orig, SW_HIDE)
                u32.ShowWindow(hw_dest, SW_HIDE)
                ult_geom[int(hw_orig)] = None
                ult_geom[int(hw_dest)] = None
                visivel = False

        def tabuleiro_visivel(rg):
            hwnd_alvo = self.S.get("hwnd_alvo")
            if not hwnd_alvo:
                return True
            if u32.IsIconic(wintypes.HWND(hwnd_alvo)):
                return False
            # Verifica 5 pontos do tabuleiro; se outro app cobrir tudo, oculta o destaque
            cx = rg["left"] + rg["width"] // 2
            cy = rg["top"] + rg["height"] // 2
            dx = rg["width"] // 3
            dy = rg["height"] // 3
            for px, py in ((cx, cy), (cx - dx, cy - dy), (cx + dx, cy - dy), (cx - dx, cy + dy), (cx + dx, cy + dy)):
                pt_hw = u32.WindowFromPoint(wintypes.POINT(int(px), int(py)))
                if pt_hw:
                    raiz = u32.GetAncestor(pt_hw, GA_ROOT)
                    if int(raiz) == int(hwnd_alvo):
                        return True
            return False

        msg = wintypes.MSG()
        try:
            while not self._stop.is_set():
                while u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                    u32.TranslateMessage(ctypes.byref(msg))
                    u32.DispatchMessageW(ctypes.byref(msg))

                rg = dict(self.reg) if (self.ativo and self.reg) else None
                fen = self.S.get("fen")
                inv = self.S.get("inv")
                melhor = self.S.get("melhor")
                pre = self.S.get("pre")

                alvo = None
                eh_pre = False
                if rg and fen and inv is not None and tabuleiro_visivel(rg):
                    vez_br = fen.split()[1] == "w"
                    sua_vez = vez_br != bool(inv)
                    mv_uci = melhor if sua_vez else (pre if self.S.get("premove", True) else None)
                    eh_pre = not sua_vez and bool(mv_uci)
                    if mv_uci and len(mv_uci) >= 4:
                        orig = (ord(mv_uci[0]) - 97) + (int(mv_uci[1]) - 1) * 8
                        dest = (ord(mv_uci[2]) - 97) + (int(mv_uci[3]) - 1) * 8
                        alvo = (orig, dest, bool(inv), eh_pre)

                if alvo:
                    o_sq, d_sq, inv_f, is_p = alvo
                    ox, oy, ow, oh = retangulo_casa(rg, o_sq, inv_f)
                    dx, dy, dw, dh = retangulo_casa(rg, d_sq, inv_f)
                    aplicar_anel(hw_orig, ox, oy, ow, oh, COR_PRE if is_p else COR_ORIGEM)
                    aplicar_anel(hw_dest, dx, dy, dw, dh, COR_PRE_DEST if is_p else COR_DESTINO)
                    visivel = True
                    self.S["dest_vis"] = "p" if is_p else "l"
                    self.S["dest_real"] = True
                else:
                    esconder_tudo()
                    self.S["dest_vis"] = None

                time.sleep(0.035)
        finally:
            try:
                u32.DestroyWindow(hw_orig)
                u32.DestroyWindow(hw_dest)
            except Exception:
                pass
