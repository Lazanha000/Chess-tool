"""Destaque no Roblox: desenha um contorno verde, por cima do jogo, na casa da peça que você deve mover.

Como funciona:
- É uma janela transparente, sem borda, sempre por cima e que NÃO recebe cliques (o mouse atravessa ela).
- Ela é marcada como "excluída da captura de tela" (SetWindowDisplayAffinity). Você a vê no monitor, mas o
  programa não a vê na foto do tabuleiro, então a leitura das peças não é atrapalhada.
- Ao ligar, faz um autoteste: mostra um quadrado verde por meio segundo e confere se ele apareceu na captura.
  Se aparecer (o Windows não escondeu), o destaque se desliga sozinho em vez de arriscar a leitura.
- Só destaca na SUA vez (a cor de baixo na tela é a sua) e só se a posição do painel é a mesma que está na tela.
- Na vez do ADVERSÁRIO, mostra em VERMELHO o lance adiantado (premove): o seu lance depois da resposta que o
  Stockfish espera do adversário. Se o adversário jogar outra coisa, o vermelho some e o destaque normal reaparece.

Este arquivo é opcional: se faltar ou der erro, o xadrez_ao_vivo.py funciona exatamente como antes.
"""
import sys, time, threading
import numpy as np

COR = "#00ff55"        # contorno da casa de ORIGEM (verde)
COR_DESTINO = "#ff9500"  # contorno da casa de DESTINO (laranja)
COR_BORDA = "#003d18"  # fio escuro por fora, para aparecer também em casa clara
PREMOVE = True         # False desliga só o lance adiantado em vermelho (o resto continua igual)
COR_PRE = "#ff1a1a"          # lance adiantado: casa de ORIGEM (vermelho vivo)
COR_PRE_DESTINO = "#ff7f7f"  # lance adiantado: casa de DESTINO (vermelho claro)
COR_BORDA_PRE = "#3d0000"    # fio escuro do vermelho
CHAVE = "#010203"      # cor "transparente" da janela (não pode aparecer no desenho)
COR_TESTE = "#00ff00"  # quadrado do autoteste
LIM_TESTE = 40         # diferença média de cor (0-255) que prova que a janela apareceu na captura
PERIODO = 15           # ms entre atualizações da janela (quanto menor, mais rápido o destaque aparece)
TENTATIVAS_TESTE = 3   # quantas vezes o autoteste tenta antes de desistir
TOPO_A_CADA = 120      # ms: de quanto em quanto tempo a janela é recolocada POR CIMA de tudo (jogo em tela cheia sem borda, etc.)


# ---------------------------------------------------------------- lógica (sem janela, fácil de testar)

def casa_a_destacar(S):
    """Casa de ORIGEM do melhor lance (ex.: 'e2') ou None."""
    m = lance_a_destacar(S)
    return m[0] if m else None


def lance_a_destacar(S):
    """(origem, destino) do melhor lance (ex.: ('e2', 'e4')) ou None se não deve destacar nada agora.
    S é o estado do programa (o dicionário que alimenta o painel)."""
    uci, fen, inv, tela = S.get("melhor"), S.get("fen"), S.get("inv"), S.get("tela_fen")
    if not uci or not fen or inv is None or tela is None:
        return None
    campos = fen.split()
    if len(campos) < 2 or campos[0] != tela:  # a posição do painel não é a que está na tela agora
        return None
    vez_das_brancas = campos[1] == "w"
    if vez_das_brancas == bool(inv):  # inv=True: pretas embaixo (você). Só destaca se for a vez de quem está embaixo
        return None
    return uci[:2], uci[2:4]


def pre_a_destacar(S):
    """(origem, destino) do lance ADIANTADO (premove) ou None. Só aparece na vez do ADVERSÁRIO, e só se a posição
    do painel é a mesma que está na tela. S["pre"] é o 2º lance da linha principal do Stockfish: o seu lance
    depois de o adversário jogar o lance que o Stockfish espera dele."""
    uci, fen, inv, tela = S.get("pre"), S.get("fen"), S.get("inv"), S.get("tela_fen")
    if not uci or not fen or inv is None or tela is None:
        return None
    campos = fen.split()
    if len(campos) < 2 or campos[0] != tela:
        return None
    vez_das_brancas = campos[1] == "w"
    if vez_das_brancas != bool(inv):  # inv=True: pretas embaixo (você). Só vale se for a vez de QUEM NÃO está embaixo
        return None
    return uci[:2], uci[2:4]


def decidir_pre(S, trava):
    """Igual à decidir(), mas para o lance adiantado: depois que o vermelho aparece para uma posição, ele FICA
    enquanto essa posição não mudar, mesmo que a leitura da tela oscile. Devolve (lance, trava, motivo)."""
    fen = S.get("fen")
    m = pre_a_destacar(S)
    inv = bool(S.get("inv"))
    if m:
        return m, {"fen": fen, "m": m, "inv": inv}, "mostrando"
    if trava and fen == trava["fen"] and inv == trava["inv"]:
        return trava["m"], trava, "segurando"
    return None, None, "escondido"


def diagnostico(S):
    """Por que o lance 'normal' não está disponível agora (para o log)."""
    p = []
    if not S.get("melhor"):
        p.append("sem melhor lance (calculando)")
    f, t = S.get("fen"), S.get("tela_fen")
    if f and t is not None and f.split()[0] != t:
        p.append("leitura da tela diferente do painel (%s)" % str(S.get("status", ""))[:60])
    return ", ".join(p) or "outro motivo"


def decidir(S, trava, agora):
    """Decide o que mostrar. Devolve (lance, trava, motivo); lance = (origem, destino) ou None.
    Regra: depois que o contorno aparece para uma posição, ele FICA enquanto essa posição não mudar, mesmo que a
    leitura da tela oscile (o Roblox muda o visual ao clicar numa peça, e isso pode ser lido como outra posição).
    Ele só sai quando a posição muda de verdade (você ou o adversário moveu) ou o painel/jogo é reiniciado."""
    fen = S.get("fen")
    m = lance_a_destacar(S)
    inv = bool(S.get("inv"))
    if m:
        t = trava["t"] if trava and trava["fen"] == fen else agora
        return m, {"fen": fen, "m": m, "inv": inv, "t": t}, "mostrando"
    if trava and fen == trava["fen"] and inv == trava["inv"]:
        return trava["m"], trava, "segurando (%s)" % diagnostico(S)
    return None, None, "escondido: não é a sua vez, ou a posição mudou"


def celula(reg, col, lin):
    """Retângulo (x, y, largura, altura), em pixels da tela, da casa na coluna 'col' e linha 'lin' DA TELA
    (0,0 = canto superior esquerdo do tabuleiro). 'reg' é a região calibrada (config.json)."""
    s = reg["width"] / 8
    x0, x1 = round(col * s), round((col + 1) * s)
    y0, y1 = round(lin * s), round((lin + 1) * s)
    return reg["left"] + x0, reg["top"] + y0, x1 - x0, y1 - y0


def retangulo(reg, casa, inv):
    """Retângulo na tela da casa de xadrez 'casa' (ex.: 'e2'). inv=True: pretas embaixo."""
    c, r = ord(casa[0]) - 97, int(casa[1]) - 1
    return celula(reg, 7 - c, r) if inv else celula(reg, c, 7 - r)


def diferenca(a, b):
    return float(np.abs(a.astype(int) - b.astype(int)).mean())


# ---------------------------------------------------------------- janela (Windows + tkinter)

class Destaque:
    def __init__(self, estado):
        self.S = estado
        self.ativo = False
        self.reg = None
        self.teste_rect = None
        self.trava = None   # o contorno que está sendo segurado (ver decidir)
        self.trava_pre = None  # o mesmo, para o lance adiantado em vermelho (ver decidir_pre)
        self.ult_log, self.logou = None, False
        self.erro = None
        self.th = None
        self.pronto = threading.Event()

    # -- usado pelo programa principal
    def ligar(self, reg, capturar, casa_teste=None):
        """Liga o destaque. 'capturar(regiao)' tira uma foto da tela (a mesma função que o programa usa).
        'casa_teste' = (coluna, linha) NA TELA de uma casa VAZIA onde o quadrado de teste pisca (peça se mexendo ali
        dava falso "falhou"); sem ela usa a do meio. Devolve (ok, mensagem_de_erro)."""
        if sys.platform != "win32":
            return False, "O destaque só funciona no Windows."
        if not self._iniciar():
            return False, self.erro or "Não consegui criar a janela do destaque."
        x, y, w, h = celula(reg, *(casa_teste or (3, 3)))  # uma casa vazia perto do meio, se o programa souber qual
        area = {"left": x, "top": y, "width": w, "height": h}
        self.reg = reg
        for tentativa in range(TENTATIVAS_TESTE):  # o tabuleiro se mexendo durante o teste dava falso "falhou": tenta de novo
            try:
                a = capturar(area); time.sleep(.05); b = capturar(area)
                ruido = diferenca(a, b)
                self.teste_rect = (x, y, w, h)  # a janela mostra um quadrado verde cheio nessa casa
                time.sleep(.5)
                c = capturar(area)
                vis, ret = self.janela_info()  # o Windows está MESMO mostrando a janela, no lugar certo?
            finally:
                self.teste_rect = None
            time.sleep(.2)
            if vis is False or (ret and not self._no_lugar(ret, reg)):
                self._log("autoteste %d/%d: a janela nao esta visivel no lugar certo (visivel=%s, retangulo=%s)" % (tentativa + 1, TENTATIVAS_TESTE, vis, ret))
                time.sleep(.6)
                continue
            if diferenca(c, a) <= LIM_TESTE + ruido:
                self.ativo = True
                return True, None
            self._log("autoteste %d/%d falhou (diferença %.0f, ruído %.0f)" % (tentativa + 1, TENTATIVAS_TESTE, diferenca(c, a), ruido))
            time.sleep(.6)
        self.ativo = False
        if vis is False or (ret and not self._no_lugar(ret, reg)):
            return False, ("O Windows não está mostrando a janela do destaque por cima do Roblox (jogo em tela cheia exclusiva?). "
                           "Use janela ou tela cheia sem borda. Vou tentar de novo sozinho.")
        return False, ("Este Windows não escondeu o destaque da captura de tela (ele atrapalharia a leitura do "
                       "tabuleiro), então o destaque ficou desligado. Se o tabuleiro estava se mexendo durante o "
                       "teste, tente de novo com ele parado.")

    def janela_info(self):
        """(visível, (esquerda, topo, largura, altura)) da janela do destaque, perguntando ao Windows. (None, None) se não deu."""
        try:
            return self._info() if getattr(self, "_info", None) else (None, None)
        except Exception:
            return None, None

    @staticmethod
    def _no_lugar(ret, reg):
        """True se o retângulo real da janela bate (±4 px) com a região do tabuleiro."""
        return (abs(ret[0] - reg["left"]) <= 4 and abs(ret[1] - reg["top"]) <= 4
                and abs(ret[2] - reg["width"]) <= 4 and abs(ret[3] - reg["height"]) <= 4)

    def desligar(self):
        self.ativo = False
        self.trava = None
        self.trava_pre = None

    # -- internos
    def _iniciar(self):
        if self.th is not None and not self.th.is_alive():  # a janela morreu: recomeça
            self.th = None; self.pronto.clear(); self.erro = None
        if self.th is None:
            self.th = threading.Thread(target=self._thread, daemon=True)
            self.th.start()
            self.pronto.wait(8)
        return self.pronto.is_set() and self.erro is None

    def _thread(self):
        try:
            import ctypes
            from ctypes import wintypes
            import tkinter as tk
            u = ctypes.WinDLL("user32", use_last_error=True)  # cópia própria: não mexe nas chamadas do resto do programa
            u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]; u.GetAncestor.restype = wintypes.HWND
            u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]; u.GetWindowLongW.restype = ctypes.c_long
            u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]; u.SetWindowLongW.restype = ctypes.c_long
            u.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
            u.SetWindowDisplayAffinity.restype = wintypes.BOOL
            u.GetForegroundWindow.argtypes = []; u.GetForegroundWindow.restype = wintypes.HWND
            u.SetForegroundWindow.argtypes = [wintypes.HWND]; u.SetForegroundWindow.restype = wintypes.BOOL
            u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
            u.SetWindowPos.restype = wintypes.BOOL
            u.IsWindowVisible.argtypes = [wintypes.HWND]; u.IsWindowVisible.restype = wintypes.BOOL
            u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]; u.GetWindowRect.restype = wintypes.BOOL

            # A janela fica SEMPRE aberta: "escondida" = 1x1 pixel fora da tela. Assim ela é criada de verdade uma
            # única vez e os estilos abaixo são aplicados nela já visível (e sem ficar roubando o foco do jogo).
            FORA = "1x1+-32000+-32000"  # v3.3: antes era "-32000-32000", que no Tk conta a partir do canto direito/baixo da tela
            r = tk.Tk()
            r.overrideredirect(True)
            r.configure(bg=CHAVE)
            r.attributes("-topmost", True)
            r.attributes("-transparentcolor", CHAVE)
            r.geometry(FORA)
            cv = tk.Canvas(r, bg=CHAVE, highlightthickness=0, bd=0)
            cv.pack(fill="both", expand=True)
            antes = u.GetForegroundWindow()
            r.update()
            hwnd = u.GetAncestor(r.winfo_id(), 2)  # 2 = GA_ROOT: a janela de verdade, não o filho interno do Tk
            # GWL_EXSTYLE=-20 | LAYERED 0x80000 | TRANSPARENT 0x20 (o clique atravessa) | TOOLWINDOW 0x80 | NOACTIVATE 0x8000000
            u.SetWindowLongW(hwnd, -20, u.GetWindowLongW(hwnd, -20) | 0x80000 | 0x20 | 0x80 | 0x8000000)
            if antes and u.GetForegroundWindow() == hwnd:  # se a janela nova pegou o foco, devolve ao que estava (o jogo)
                u.SetForegroundWindow(antes)
            if not u.SetWindowDisplayAffinity(hwnd, 0x11):  # WDA_EXCLUDEFROMCAPTURE (Windows 10 versão 2004 ou mais novo)
                self.erro = ("Este Windows é antigo demais para esconder o destaque da captura "
                             "(precisa do Windows 10 versão 2004 ou mais novo). Destaque desativado.")
                self.pronto.set(); r.destroy(); return
        except Exception as e:
            self.erro = "Não consegui criar a janela do destaque (%s: %s)." % (type(e).__name__, e)
            self.pronto.set(); return

        def info():
            """O que o Windows diz da janela: (visível, (esq, topo, larg, alt))."""
            rc = wintypes.RECT()
            if not u.GetWindowRect(hwnd, ctypes.byref(rc)):
                return None, None
            return bool(u.IsWindowVisible(hwnd)), (rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top)
        self._info = info

        est = {"vis": False, "ult": None, "real": None, "conf": 0.0, "n": 0, "motivo": None, "topo": 0.0, "redesenho": 0.0, "sem": None, "avisou": False}

        def por_cima():
            """Recoloca a janela acima de todas as outras (sem roubar o foco do jogo). HWND_TOPMOST=-1;
            NOSIZE 1 | NOMOVE 2 | NOACTIVATE 0x10 | SHOWWINDOW 0x40."""
            try:
                u.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)
            except Exception:
                pass
            est["topo"] = time.time()

        def colocar(x, y, w, h):
            """v3.3: põe a janela EXATAMENTE nesse retângulo, direto pelo Windows. No log da v3.2 o geometry() do Tk
            mudava só o TAMANHO e deixava a janela parada no ponto de "escondida" (fora da tela), por isso o
            autoteste falhava e o destaque nunca ligava. HWND_TOPMOST=-1; NOACTIVATE 0x10 | SHOWWINDOW 0x40."""
            try:
                u.SetWindowPos(hwnd, wintypes.HWND(-1), int(x), int(y), int(w), int(h), 0x0010 | 0x0040)
            except Exception:
                pass

        def anel(x, y, w, h, cor, borda=COR_BORDA):
            e = max(4, round(min(w, h) * .09))
            cv.create_rectangle(x, y, x + w, y + h, fill=borda, outline=borda)                          # fio escuro por fora
            cv.create_rectangle(x + 2, y + 2, x + w - 2, y + h - 2, fill=cor, outline=cor)              # contorno colorido
            cv.create_rectangle(x + 2 + e, y + 2 + e, x + w - 2 - e, y + h - 2 - e, fill=CHAVE, outline=CHAVE)  # miolo transparente
            cv.create_rectangle(x + 2 + e, y + 2 + e, x + w - 2 - e, y + h - 2 - e, fill="", outline=borda)  # fio escuro por dentro

        def desenhar(alvo):
            """A janela cobre o tabuleiro inteiro (transparente e sem clique); aqui se desenha só o que precisa."""
            cv.delete("all")
            rg = self.reg
            if alvo[0] == "t":  # autoteste: uma casa toda preenchida
                x, y, w, h = alvo[1]
                cv.create_rectangle(x - rg["left"], y - rg["top"], x - rg["left"] + w, y - rg["top"] + h,
                                    fill=COR_TESTE, outline=COR_TESTE)
                return
            if alvo[0] == "p":  # lance adiantado: vermelho
                pares = ((alvo[1], COR_PRE, COR_BORDA_PRE), (alvo[2], COR_PRE_DESTINO, COR_BORDA_PRE))
            else:
                pares = ((alvo[1], COR, COR_BORDA), (alvo[2], COR_DESTINO, COR_BORDA))
            for (x, y, w, h), cor, borda in pares:
                anel(x - rg["left"], y - rg["top"], w, h, cor, borda)

        def tick():
            try:
                alvo = None
                if self.teste_rect:
                    alvo = ("t", self.teste_rect)
                elif self.ativo and self.reg:
                    m, self.trava, motivo = decidir(self.S, self.trava, time.time())
                    pre = False
                    if not m and PREMOVE and self.S.get("premove", True):  # não é a sua vez: mostra o lance adiantado em vermelho, se houver
                        m, self.trava_pre, motivo_pre = decidir_pre(self.S, self.trava_pre)
                        if m:
                            pre, motivo = True, "lance adiantado: " + motivo_pre
                    if motivo != est["motivo"]:
                        est["motivo"] = motivo; self._log(motivo + (" %s" % (m,) if m else ""))
                    if m:
                        inv = (self.trava_pre if pre else self.trava)["inv"]
                        alvo = ("p" if pre else "l", retangulo(self.reg, m[0], inv), retangulo(self.reg, m[1], inv))
                    self.S["dest_vis"] = (("p" if pre else "l") if m else None)  # o painel mostra o que está na tela
                    self._vigiar_vez(est, m, pre)
                else:
                    self.S["dest_vis"] = None
                if not alvo:
                    if est["vis"]:
                        r.geometry(FORA); colocar(-32000, -32000, 1, 1); cv.delete("all"); est["vis"] = False; est["ult"] = None
                    est["real"] = None; self.S["dest_real"] = None
                elif alvo != est["ult"] or not est["vis"]:
                    rg = self.reg
                    r.geometry("%dx%d%+d%+d" % (rg["width"], rg["height"], rg["left"], rg["top"]))
                    desenhar(alvo)
                    r.attributes("-topmost", True); por_cima()
                    colocar(rg["left"], rg["top"], rg["width"], rg["height"])
                    est["vis"] = True; est["ult"] = alvo; est["redesenho"] = time.time(); est["conf"] = 0.0
                elif est["vis"]:
                    agora_t = time.time()
                    if agora_t - est["topo"] >= TOPO_A_CADA / 1000.0:  # garante que continua por cima do jogo
                        r.attributes("-topmost", True); por_cima()
                    if agora_t - est["redesenho"] >= 1.0:  # a cada 1 s refaz posição e desenho (se o Windows apagou algo, volta)
                        rg = self.reg
                        r.geometry("%dx%d%+d%+d" % (rg["width"], rg["height"], rg["left"], rg["top"]))
                        desenhar(alvo); colocar(rg["left"], rg["top"], rg["width"], rg["height"]); est["redesenho"] = agora_t
                    if agora_t - est["conf"] >= 1.0:  # confere com o Windows se a janela está mesmo visível, no lugar do tabuleiro
                        est["conf"] = agora_t
                        vis, ret = info()
                        real = None if vis is None else bool(vis and self._no_lugar(ret, self.reg))
                        if real is False:  # v3.3: não está no lugar? posiciona pelo Windows e confere de novo
                            tk_diz = r.winfo_geometry()
                            colocar(self.reg["left"], self.reg["top"], self.reg["width"], self.reg["height"])
                            vis2, ret2 = info()
                            real2 = None if vis2 is None else bool(vis2 and self._no_lugar(ret2, self.reg))
                            self._log("janela fora do lugar (retangulo=%s, Tk dizia %s); corrigida pelo Windows: %s (retangulo=%s)" % (
                                ret, tk_diz, "SIM" if real2 else "NAO", ret2))
                            vis, ret, real = vis2, ret2, real2
                        if real != est["real"]:
                            est["real"] = real
                            self._log("janela %s (visivel=%s, retangulo=%s, esperado=%s)" % (
                                "OK" if real else "NAO ESTA NO LUGAR" if real is False else "sem informacao", vis, ret,
                                (self.reg["left"], self.reg["top"], self.reg["width"], self.reg["height"])))
                        self.S["dest_real"] = real
            except Exception as e:
                self._log("erro na janela: %s: %s" % (type(e).__name__, e))
            r.after(PERIODO, tick)

        self.pronto.set()
        r.after(PERIODO, tick)
        try:
            r.mainloop()
        except Exception as e:
            self._log("a janela do destaque parou: %s: %s" % (type(e).__name__, e))

    def _vigiar_vez(self, est, m, pre):
        """Se é a SUA vez e nenhum contorno está na tela há mais de 1,5 s, anota o motivo no destaque.log (uma vez por
        lance). É o que permite descobrir depois, sem adivinhar, por que a marcação não apareceu."""
        try:
            fen, inv = self.S.get("fen"), self.S.get("inv")
            sua = bool(fen) and inv is not None and (fen.split()[1] == "w") != bool(inv)
            if not sua or (m and not pre):
                est["sem"] = None; est["avisou"] = False
                return
            agora = time.time()
            est["sem"] = est["sem"] or agora
            if not est["avisou"] and agora - est["sem"] >= 1.5:
                est["avisou"] = True
                self._log("SUA VEZ SEM MARCA há %.1fs | %s | status=%s | tela_fen%s" % (
                    agora - est["sem"], diagnostico(self.S), str(self.S.get("status", ""))[:70],
                    "==fen" if (fen or "").split(" ")[0] == self.S.get("tela_fen") else "!=fen"))
        except Exception:
            pass

    def _log(self, msg):
        """Anota em destaque.log o que o destaque fez (só quando muda). Ajuda a descobrir por que sumiu."""
        if msg == self.ult_log:
            return
        self.ult_log = msg
        try:
            import os
            c = os.path.join(os.path.dirname(os.path.abspath(__file__)), "destaque.log")
            try:  # mantém o arquivo pequeno (passou de 300 KB: fica só com o final), mas NUNCA o apaga ao reiniciar
                if os.path.getsize(c) > 300000:
                    fim = open(c, encoding="utf-8", errors="replace").read().splitlines()[-400:]
                    open(c, "w", encoding="utf-8").write("\n".join(fim) + "\n")
            except OSError:
                pass
            with open(c, "a", encoding="utf-8") as f:
                if not self.logou:
                    f.write("\n===== nova sessao %s =====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
                self.logou = True
                f.write("%s  %s\n" % (time.strftime("%H:%M:%S"), msg))
        except Exception:
            pass
