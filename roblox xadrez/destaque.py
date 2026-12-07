"""destaque.py v4.6 - Destaque Win32 instantaneo por Regiao Oca (SetWindowRgn).

v4.6:
- Borda fina (4-5px, <= 5.5% da casa) com contorno externo nitido de 1px.
- UpdateWindow() apos InvalidateRect para pintura imediata sem esperar DWM.
- Acordar imediato por Event + zero colorkey preto.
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
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

SW_HIDE = 0
SW_SHOWNA = 8
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
RGN_DIFF = 4
LWA_ALPHA = 0x00000002
GWL_EXSTYLE = -20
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
        self._stop.set()
        self._acordar.set()

    def _loop(self):
        if not hasattr(ctypes, "windll"):
            self.pronto.set()
            return

        u32 = ctypes.windll.user32
        g32 = ctypes.windll.gdi32
        k32 = ctypes.windll.kernel32
        try:
            dwm = ctypes.windll.dwmapi
        except Exception:
            dwm = None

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

        class PAINTSTRUCT(ctypes.Structure):
            _fields_ = [
                ("hdc", wintypes.HDC),
                ("fErase", wintypes.BOOL),
                ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL),
                ("fIncUpdate", wintypes.BOOL),
                ("rgbReserved", ctypes.c_byte * 32),
            ]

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
        u32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
        u32.SetWindowRgn.restype = ctypes.c_int
        u32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT), wintypes.BOOL]
        u32.InvalidateRect.restype = wintypes.BOOL
        u32.UpdateWindow.argtypes = [wintypes.HWND]
        u32.UpdateWindow.restype = wintypes.BOOL
        u32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u32.GetClientRect.restype = wintypes.BOOL
        u32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        u32.BeginPaint.restype = wintypes.HDC
        u32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        u32.EndPaint.restype = wintypes.BOOL
        u32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
        u32.FillRect.restype = ctypes.c_int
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
        u32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
        u32.SetLayeredWindowAttributes.restype = wintypes.BOOL
        u32.IsWindowVisible.argtypes = [wintypes.HWND]
        u32.IsWindowVisible.restype = wintypes.BOOL
        u32.IsIconic.argtypes = [wintypes.HWND]
        u32.IsIconic.restype = wintypes.BOOL
        u32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u32.GetWindowLongW.restype = ctypes.c_long
        u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u32.GetWindowRect.restype = wintypes.BOOL
        g32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
        g32.CreateSolidBrush.restype = wintypes.HBRUSH
        g32.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        g32.CreateRectRgn.restype = wintypes.HRGN
        g32.CombineRgn.argtypes = [wintypes.HRGN, wintypes.HRGN, wintypes.HRGN, ctypes.c_int]
        g32.CombineRgn.restype = ctypes.c_int
        g32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        g32.DeleteObject.restype = wintypes.BOOL

        cores_janela = {}

        def wndproc(hwnd, msg, wp, lp):
            if msg == WM_PAINT:
                ps = PAINTSTRUCT()
                hdc = u32.BeginPaint(hwnd, ctypes.byref(ps))
                if hdc:
                    cor = cores_janela.get(int(hwnd), COR_ORIGEM)
                    rc = wintypes.RECT()
                    u32.GetClientRect(hwnd, ctypes.byref(rc))
                    br_borda = g32.CreateSolidBrush(COR_BORDA)
                    br_cor = g32.CreateSolidBrush(cor)
                    u32.FillRect(hdc, ctypes.byref(rc), br_borda)
                    rc_in = wintypes.RECT(rc.left + 1, rc.top + 1, max(rc.left + 1, rc.right - 1), max(rc.top + 1, rc.bottom - 1))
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
        wc.style = 0x0003
        wc.lpfnWndProc = proc_cb
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        u32.RegisterClassExW(ctypes.byref(wc))

        ex_style = WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        hw_orig = u32.CreateWindowExW(ex_style, cls_name, "", WS_POPUP, -32000, -32000, 10, 10, None, None, hinst, None)
        hw_dest = u32.CreateWindowExW(ex_style, cls_name, "", WS_POPUP, -32000, -32000, 10, 10, None, None, hinst, None)
        if not hw_orig or not hw_dest:
            self.S["dest_info"] = "ERRO: o Windows nao criou as janelas do destaque (codigo %s)" % k32.GetLastError()
            self.S["status"] = self.S["dest_info"]
            self.pronto.set()
            return
        u32.SetLayeredWindowAttributes(hw_orig, 0, 240, LWA_ALPHA)
        u32.SetLayeredWindowAttributes(hw_dest, 0, 240, LWA_ALPHA)

        cores_janela[int(hw_orig)] = COR_ORIGEM
        cores_janela[int(hw_dest)] = COR_DESTINO

        self.pronto.set()

        ult_geom = {int(hw_orig): None, int(hw_dest): None}
        visivel = False
        ult_z = 0.0

        def aplicar_anel(hwnd, x, y, w, h, cor, forcar_z):
            cores_janela[int(hwnd)] = cor
            esp = max(4, min(5, round(min(w, h) * 0.055)))
            chave = (x, y, w, h, esp, cor)
            if ult_geom[int(hwnd)] != chave:
                ult_geom[int(hwnd)] = chave
                r_out = g32.CreateRectRgn(0, 0, int(w), int(h))
                r_in = g32.CreateRectRgn(esp, esp, max(esp + 1, int(w) - esp), max(esp + 1, int(h) - esp))
                g32.CombineRgn(r_out, r_out, r_in, RGN_DIFF)
                g32.DeleteObject(r_in)
                u32.SetWindowRgn(hwnd, r_out, False)
                u32.SetWindowPos(hwnd, wintypes.HWND(-1), int(x), int(y), int(w), int(h), SWP_NOACTIVATE)
                u32.ShowWindow(hwnd, SW_SHOWNA)
                u32.InvalidateRect(hwnd, None, True)
                u32.UpdateWindow(hwnd)
            elif forcar_z:
                u32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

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
            fg = u32.GetForegroundWindow()
            if not fg or int(fg) in (int(hwnd_alvo), int(hw_orig), int(hw_dest)):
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
                        ox, oy, ow, oh = retangulo_casa(rg, o_sq, inv_f)
                        dx, dy, dw, dh = retangulo_casa(rg, d_sq, inv_f)
                        aplicar_anel(hw_orig, ox, oy, ow, oh, COR_PRE if is_p else COR_ORIGEM, forcar_z)
                        aplicar_anel(hw_dest, dx, dy, dw, dh, COR_PRE_DEST if is_p else COR_DESTINO, forcar_z)
                        visivel = True
                        self.S["dest_vis"] = "p" if is_p else "l"
                        self.S["dest_real"] = True
                        self.S["dest_info"] = "mostrando %s" % ("premove" if is_p else "melhor lance")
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
            try:
                u32.DestroyWindow(hw_orig)
                u32.DestroyWindow(hw_dest)
            except Exception:
                pass
