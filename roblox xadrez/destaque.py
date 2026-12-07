"""destaque.py v4.0 - Sobreposicao Win32 transparente e anti-cintilacao.

Melhorias v4.0:
- WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW para nunca roubar foco do Roblox;
- Redesenho apenas em alteracao real de coordenadas/lance;
- DPI Per-Monitor v2 seguro no Windows 10/11.
"""

import ctypes
from ctypes import wintypes
import threading
import time
import tkinter as tk

CHAVE = "#010203"
COR_ORIGEM = "#10B981"
COR_DESTINO = "#F59E0B"
COR_PRE = "#EF4444"
COR_PRE_DEST = "#FB7185"
COR_BORDA = "#090D16"


def _aplicar_estilo_janela(hwnd: int):
    try:
        u32 = ctypes.windll.user32
        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x00080000
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_NOACTIVATE = 0x08000000
        WS_EX_TOOLWINDOW = 0x00000080
        ex = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        u32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    except Exception:
        pass


def retangulo_casa(reg: dict, sq_idx: int, inv: bool):
    rk, fl = sq_idx // 8, sq_idx % 8
    r, c = (rk, 7 - fl) if inv else (7 - rk, fl)
    cw, ch = reg["width"] / 8.0, reg["height"] / 8.0
    return (
        int(round(reg["left"] + c * cw)),
        int(round(reg["top"] + r * ch)),
        int(round(cw)),
        int(round(ch)),
    )


class Destaque:
    def __init__(self, estado_dict: dict):
        self.S = estado_dict
        self.reg = None
        self.ativo = False
        self.th = None
        self.pronto = threading.Event()
        self._stop = threading.Event()
        self._ult_desenho = None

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
        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-transparentcolor", CHAVE)
        root.configure(bg=CHAVE)
        cv = tk.Canvas(root, bg=CHAVE, highlightthickness=0)
        cv.pack(fill="both", expand=True)
        root.update_idletasks()
        hwnd = root.winfo_id()
        _aplicar_estilo_janela(hwnd)

        def desenhar_anel(x, y, w, h, cor):
            esp = max(4, round(min(w, h) * 0.09))
            cv.create_rectangle(x, y, x + w, y + h, outline=COR_BORDA, width=2)
            cv.create_rectangle(x + 2, y + 2, x + w - 2, y + h - 2, outline=cor, width=esp)

        def tick():
            if self._stop.is_set():
                root.destroy()
                return
            try:
                if self.ativo and self.reg:
                    rg = self.reg
                    fen = self.S.get("fen")
                    inv = self.S.get("inv")
                    melhor = self.S.get("melhor")
                    pre = self.S.get("pre")
                    alvo = None
                    eh_pre = False
                    if fen and inv is not None:
                        vez_br = fen.split()[1] == "w"
                        sua_vez = vez_br != bool(inv)
                        mv_uci = melhor if sua_vez else (pre if self.S.get("premove", True) else None)
                        eh_pre = not sua_vez and bool(mv_uci)
                        if mv_uci and len(mv_uci) >= 4:
                            orig = (ord(mv_uci[0]) - 97) + (int(mv_uci[1]) - 1) * 8
                            dest = (ord(mv_uci[2]) - 97) + (int(mv_uci[3]) - 1) * 8
                            alvo = (orig, dest, bool(inv), eh_pre)

                    if alvo != self._ult_desenho:
                        self._ult_desenho = alvo
                        cv.delete("all")
                        if alvo:
                            root.geometry("%dx%d+%d+%d" % (rg["width"], rg["height"], rg["left"], rg["top"]))
                            o_sq, d_sq, inv_f, is_p = alvo
                            ox, oy, ow, oh = retangulo_casa(rg, o_sq, inv_f)
                            dx, dy, dw, dh = retangulo_casa(rg, d_sq, inv_f)
                            desenhar_anel(ox - rg["left"], oy - rg["top"], ow, oh, COR_PRE if is_p else COR_ORIGEM)
                            desenhar_anel(dx - rg["left"], dy - rg["top"], dw, dh, COR_PRE_DEST if is_p else COR_DESTINO)
                            self.S["dest_vis"] = "p" if is_p else "l"
                            self.S["dest_real"] = True
                        else:
                            root.geometry("1x1+-32000+-32000")
                            self.S["dest_vis"] = None
                    ctypes.windll.user32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)
            except Exception:
                pass
            root.after(45, tick)

        self.pronto.set()
        root.after(45, tick)
        root.mainloop()
