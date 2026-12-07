"""Xadrez ao vivo: lê o tabuleiro na tela, acompanha a partida e mostra a melhor jogada do Stockfish.

Para abrir, dê dois cliques em iniciar.bat (ele instala o que faltar e mostra um menu).
"""
import sys, os, json, time, glob, shutil, threading, webbrowser, signal, socket, subprocess, asyncio, urllib.request, concurrent.futures, logging, collections
import numpy as np, cv2, mss, chess, chess.engine, chess.pgn
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
try:
    import destaque  # opção "destacar no Roblox" (arquivo destaque.py); se faltar ou der erro, o resto funciona igual
except Exception:
    destaque = None
try:
    import pre_analise  # deixa a melhor jogada pronta antes do lance (arquivo pre_analise.py); se faltar, funciona como antes
except Exception:
    pre_analise = None
try:
    import meio_de_partida as meio  # abrir no meio da partida (arquivo meio_de_partida.py); se faltar, funciona como antes
except Exception:
    meio = None

STOCKFISH = r""  # se o script não achar sozinho, cole aqui o caminho do stockfish .exe
TEMPO = .35  # segundos que o Stockfish pensa em cada posição (menor = mais rápido, maior = mais forte)
DIR = os.path.dirname(os.path.abspath(__file__))
CFG, TPL, PGN = (os.path.join(DIR, n) for n in ("config.json", "modelos.npz", "partida.pgn"))
PORT = 8765
PRE_ANALISE = True  # False desliga a pré-análise (segundo Stockfish em segundo plano); o resto continua igual
VERSAO = 2  # versão do formato dos modelos: se mudar, é preciso calibrar de novo
S = {"status": "Iniciando…", "fen": chess.STARTING_FEN, "sans": [], "cur": 0, "total": 0}


class Cache(dict):
    """Um dict comum que também conta quantas vezes foi esvaziado (a pré-análise usa isso para não guardar resultado velho)."""
    epoca = 0

    def clear(self):
        self.epoca += 1
        super().clear()


cache = Cache()
ANDAMENTO = {}  # posições que a pré-análise está calculando agora (o programa principal espera em vez de recomeçar)
PRE = []  # a pré-análise, se estiver ligada
LADO = []  # pedidos de troca de lado vindos do painel (True = pretas embaixo)
RESET = []  # pedidos do botão "Nova partida"
ELO = []  # pedidos de troca de força do motor vindos do painel
MANUAL = []  # lances feitos com o mouse no painel (ex.: "e2e4")
DEST = []  # pedidos de ligar/desligar o destaque no Roblox vindos do painel (True = ligar)
SAVE = os.path.join(DIR, "save.json")  # o SAVE: força do motor, destaque, lado, tamanho do painel... voltam sozinhos ao abrir
OPC = os.path.join(DIR, "opcoes.json")  # arquivo da versão 3.0: só é lido (uma vez) para trazer o que já estava salvo
SAVE_VERSAO = 1
PADRAO = {"elo": None, "destaque": False, "premove": True, "inv": None, "inv_t": 0.0, "tamanho": None}  # None em elo = máximo
TRAVA_SAVE = threading.Lock()
HWND = None
EMERG = []  # pedidos do botão "Emergência" do painel
MOTOR = []  # o motor principal (o botão de emergência e o vigia precisam alcançá-lo)
PULSO = [time.time()]  # a última vez que o laço principal deu sinal de vida (o vigia confere)
RESSINC = 2.0  # segundos com a MESMA posição não reconhecida na tela até o programa se ressincronizar sozinho
RESSINC_LONGO = 3.0  # se o programa está "perdido" há tanto tempo (mesmo com a tela mudando o tempo todo)...
RESSINC_CURTO = 0.8  # ...basta a posição da tela ficar parada por este tempo para ele se ressincronizar
SEM_ESTAVEL = 8  # segundos vendo o tabuleiro mas sem NENHUMA leitura estável (duas seguidas iguais): vai para o log e para o painel
SEM_ESTAVEL_FATAL = 20  # ...e a partir daqui o programa tenta se recuperar sozinho (reabre a captura e procura o tabuleiro de novo)
RETENTA_DEST = 30  # segundos entre as tentativas de religar o destaque quando ele deveria estar ligado e não está
TRAVADO = 12  # segundos sem sinal de vida do laço principal até o painel avisar que travou
LIMITE_MOTOR = 6  # segundos de tolerância (além do TEMPO) para o Stockfish responder antes de ser reiniciado
TRAVADO_FATAL = 25  # segundos sem sinal de vida do laço principal até o programa INTEIRO se reiniciar sozinho
REINICIAR = 75  # código de saída que significa "abra o programa de novo" (quem fica de fora, em supervisionar(), reabre)
VERSAO_PROGRAMA = "3.4"
FALHAS = [0]  # contador das fotos de falha (falha_1.png ... falha_8.png, em rodízio)
SRV = []  # o servidor do painel (só existe um por programa)
GRAV = [0.0]  # última vez que o config.json foi gravado (evita gravar o tempo todo)
CAND = {"r": None}  # posição nova do tabuleiro vista uma vez; só vale quando é vista a segunda vez igual
S["versao"] = VERSAO_PROGRAMA
S.update(premove=True, tamanho=None, salvo_em=None, motor_ok=True, motor_ms=None, h_tela=0.0, dest_vis=None, dest_real=None, leitura_instavel=0, aviso=None)


def achar_stockfish():
    if STOCKFISH and os.path.isfile(STOCKFISH):
        return STOCKFISH
    lembrado = os.path.join(DIR, "stockfish_caminho.txt")  # a busca em várias pastas é lenta: só na 1ª vez
    try:
        c = open(lembrado, encoding="utf-8").read().strip()
        if os.path.isfile(c):
            return c
    except Exception:
        pass
    p = shutil.which("stockfish")
    if p:
        return p
    h = os.path.expanduser("~")
    for r in (os.environ.get("APPDATA", ""), os.environ.get("LOCALAPPDATA", ""), h + r"\Downloads",
              h + r"\Desktop", "C:\\stockfish", "C:\\Program Files", "C:\\Program Files (x86)"):
        if r and os.path.isdir(r):
            for f in glob.glob(os.path.join(r, "**", "stockfish*.exe"), recursive=True):
                try:
                    open(lembrado, "w", encoding="utf-8").write(f)
                except Exception:
                    pass
                return f
    sys.exit("Stockfish não encontrado. Cole o caminho do .exe na linha STOCKFISH, no topo do script.")


def matar(m):
    """Encerra de vez o processo de um Stockfish (mesmo que ele esteja travado) sem nunca travar quem chamou."""
    if m is None:
        return
    try:
        os.kill(m.transport.get_pid(), signal.SIGTERM)
    except Exception:
        pass

    def fechar():
        try:
            m.close()
        except Exception:
            pass
    threading.Thread(target=fechar, daemon=True).start()


class Motor:
    """O Stockfish principal. Se ele morrer ou travar no meio da partida, é reiniciado sozinho (com a mesma força)."""
    ERROS = (chess.engine.EngineError, chess.engine.EngineTerminatedError, concurrent.futures.TimeoutError,
             TimeoutError, asyncio.TimeoutError, OSError, RuntimeError)

    def __init__(self, caminho):
        self.caminho, self.opcoes, self.m = caminho, {}, None
        self.desde = None  # quando a chamada atual ao Stockfish começou (o vigia derruba o motor se passar do limite)
        self.trava = threading.RLock()
        self.abrir()

    def abrir(self):
        self.m = chess.engine.SimpleEngine.popen_uci(self.caminho, timeout=LIMITE_MOTOR)
        if self.opcoes:
            self.m.configure(self.opcoes)

    def reiniciar(self):
        with self.trava:
            S["motor_reinicios"] = S.get("motor_reinicios", 0) + 1
            velho, self.m = self.m, None
            matar(velho)
            self.abrir()

    @property
    def options(self):
        return self.m.options

    def _tentar(self, f):
        for tentativa in (0, 1):
            self.desde = time.time()
            try:
                return f(self.m)
            except self.ERROS:
                self.desde = None
                S["motor_ok"] = False  # volta a True na próxima análise que der certo
                if tentativa:
                    raise
                self.reiniciar()
            finally:
                self.desde = None

    def configure(self, o):
        self.opcoes.update(o)
        return self._tentar(lambda m: m.configure(o))

    def analyse(self, pos, limite, **kw):
        return self._tentar(lambda m: m.analyse(pos, limite, **kw))

    def play(self, pos, limite):
        return self._tentar(lambda m: m.play(pos, limite))

    def close(self):
        matar(self.m)


_MSS = threading.local()  # uma conexão com a tela por thread, reaproveitada (abrir uma nova a cada foto é lento)


def tela(reg=None):
    for tentativa in (0, 1):
        try:
            if getattr(_MSS, "s", None) is None:
                _MSS.s = mss.mss()
            s = _MSS.s
            return np.ascontiguousarray(np.array(s.grab(reg or s.monitors[1]))[:, :, :3])
        except Exception:
            _MSS.s = None  # recria a conexão e tenta de novo uma vez
            if tentativa:
                raise


def terminal(minimizar):
    """Minimiza/restaura a janela do terminal, para ela não cobrir o tabuleiro na captura."""
    try:
        import ctypes
        if HWND:
            ctypes.windll.user32.ShowWindow(HWND, 6 if minimizar else 9)
    except Exception:
        pass


# ---------------------------------------------------------------- leitura do tabuleiro (visão)

def transicoes(linha, lim=60):
    """Posições (em pixels) onde a cor muda de repente ao longo de uma linha de pixels."""
    d = np.abs(np.diff(linha.astype(int), axis=0)).sum(axis=1)
    idx = np.where(d > lim)[0]
    out, grupo = [], []
    for i in idx:
        if grupo and i - grupo[-1] > 2:
            out.append(np.average(grupo, weights=[d[g] for g in grupo]) + 1); grupo = []
        grupo.append(i)
    if grupo:
        out.append(np.average(grupo, weights=[d[g] for g in grupo]) + 1)
    return out


def cadeia(pos, passo, n, centro, tol=2.0):
    """Acha n transições igualmente espaçadas por 'passo' (±tol), cujo meio fica mais perto de 'centro'."""
    melhor = None
    for t in pos:
        achados = []
        for j in range(n):
            q = [p for p in pos if abs(p - (t + j * passo)) <= tol]
            if not q:
                break
            achados.append(min(q, key=lambda p: abs(p - (t + j * passo))))
        if len(achados) == n:
            res = sum(abs(a - (t + j * passo)) for j, a in enumerate(achados))
            nota = abs(achados[n // 2] - centro) + 3 * res
            if melhor is None or nota < melhor[0]:
                melhor = (nota, achados)
    return melhor


def grade(im, x0, y0, lado):
    """Acha a grade exata do tabuleiro numa foto 'im'. (x0, y0, lado) é a área marcada (aproximada), na posição inicial.
    Devolve (esquerda, topo, tamanho_da_casa) com decimais, ou None."""
    L = float(lado)
    alturas = [y0 + L * f for f in (.30, .34, .42, .46, .54, .58, .66, .70)]  # só as fileiras 3 a 6, vazias no começo
    ajustes = []
    for y in alturas:
        pos = transicoes(im[int(round(y))])
        cand = [c for c in (cadeia(pos, passo, 7, x0 + L / 2) for passo in np.arange(L / 8 * .9, L / 8 * 1.1, .25)) if c]
        if cand:
            s, b = np.polyfit(np.arange(1, 8), min(cand, key=lambda c: c[0])[1], 1)  # x = b + s*k  (k=1 é a divisa a|b)
            ajustes.append((s, b))
    if len(ajustes) < 3:
        return None
    s = float(np.median([a[0] for a in ajustes])); esq = float(np.median([a[1] for a in ajustes])) # esq = x da borda esquerda
    # vertical: divisas entre as fileiras 5|4, 4|3... usa colunas fora do centro (d, e) para não pegar peças
    meios = []
    for c in (0, 1, 2, 5, 6, 7):
        x = int(round(esq + (c + .5) * s))
        if not 0 <= x < im.shape[1]:
            continue
        pos = [p for p in transicoes(im[:, x]) if abs(p - (y0 + L / 2)) < s * 1.6]
        for t in pos:
            if any(abs(p - (t - s)) < 2 for p in pos) and any(abs(p - (t + s)) < 2 for p in pos):
                meios.append(t)
    if len(meios) < 2:
        return None
    meio = float(np.median(meios))
    return esq, meio - 4 * s, s


def fundo_bgr(im):
    """Cor de fundo da casa (mediana de dois cantos livres de peça): bege, marrom ou roxo do último lance."""
    h, w = im.shape[:2]
    m, t = max(2, int(h * .07)), max(3, int(round(h * .09)))
    a = im[m:m + t, w - m - t:w - m].reshape(-1, 3)
    b = im[h - m - t:h - m, m:m + t].reshape(-1, 3)
    return np.median(np.concatenate([a, b]), axis=0)


def casa(im, apagar=None, minimo=.04):
    """(silhueta 32x32 normalizada, cinza médio, (largura, altura) relativas) ou None se a casa está vazia.
    v3.2: o limite de \"peça branca\" é medido em cada casa a partir do fundo dela (antes era fixo em 40, e o roxo do
    último lance, com saturação 43, ficava a 3 pontos de virar \"torre branca fantasma\")."""
    h, w = im.shape[:2]; mx, my = int(w * .03), int(h * .03)
    bg = cv2.cvtColor(np.uint8([[fundo_bgr(im)]]), cv2.COLOR_BGR2HSV)[0, 0].astype(int)
    c = im[my:h - my, mx:w - mx]
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV).astype(int)
    sat, val = hsv[..., 1], hsv[..., 2]
    lim_s = int(np.clip(bg[1] - 8, 15, 40))  # peça branca é bem menos saturada que o fundo da casa (folga de 8 pontos)
    mk = (((val < 90) | ((sat < lim_s) & (val > 120))) * 255).astype(np.uint8)
    if apagar:  # v3.4: parte da cartola do rei de baixo que invade esta casa (nao e peca)
        x0, y0, x1, y1 = apagar
        mk[max(0, int(y0) - my):max(0, int(y1) - my), max(0, int(x0) - mx):max(0, int(x1) - mx)] = 0
    mk = cv2.morphologyEx(mk, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    cs, _ = cv2.findContours(mk, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    areas = [cv2.contourArea(k) for k in cs]
    if not areas:
        return None
    cs = [k for k, a in zip(cs, areas) if a > .01 * mk.size and a >= .2 * max(areas)]
    cheio = np.zeros_like(mk); cv2.drawContours(cheio, cs, -1, 255, -1)
    if cheio.mean() / 255 < minimo:
        return None
    ys, xs = np.where(cheio > 0)
    sub = cheio[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    g = cv2.cvtColor(c, cv2.COLOR_BGR2GRAY)
    return (cv2.resize(sub, (32, 32), interpolation=cv2.INTER_AREA) > 127, float(g[cheio > 0].mean()),
            ((xs.max() - xs.min() + 1) / w, (ys.max() - ys.min() + 1) / h))


def fatiar(img, dx=0, dy=0):
    """Divide a foto do tabuleiro em 8x8 casas usando divisas com decimais (o lado nem sempre é múltiplo de 8)."""
    h, w = img.shape[:2]
    ys = np.clip(np.round(np.linspace(0, h, 9)).astype(int) + dy, 0, h)
    xs = np.clip(np.round(np.linspace(0, w, 9)).astype(int) + dx, 0, w)
    return [[casa(img[ys[r]:ys[r + 1], xs[c]:xs[c + 1]]) for c in range(8)] for r in range(8)]


PESO = 0.05  # peso (pequeno) da diferença de tamanho entre a peça lida e o modelo


def construir(tab):
    """Cria os modelos das peças a partir da foto do tabuleiro na posição inicial (qualquer lado embaixo).
    Devolve (modelos, limite_de_cinza, pretas_embaixo) ou levanta ValueError com o motivo."""
    cel = fatiar(tab)
    for r in (0, 1, 6, 7):
        if any(cel[r][c] is None for c in range(8)):
            raise ValueError("Há casa vazia onde devia haver peça: confira se a partida está na posição inicial.")
    cima = np.mean([cel[r][c][1] for r in (0, 1) for c in range(8)])
    baixo = np.mean([cel[r][c][1] for r in (6, 7) for c in range(8)])
    pretas = baixo < cima  # quem tem o cinza mais escuro está embaixo
    fundo = "rnbkqbnr" if pretas else "rnbqkbnr"
    c_cima, c_baixo = ("w", "b") if pretas else ("b", "w")
    mod, cinzas = {}, {True: [], False: []}
    for dx in (-1, 0, 1):  # varia o corte em 1 pixel: o modelo aprende a tolerar pequenas diferenças de recorte
        for dy in (-1, 0, 1):
            cel = fatiar(tab, dx, dy)
            for c in range(8):
                for r, cor, t in ((0, c_cima, fundo[c]), (1, c_cima, "p"), (6, c_baixo, "p"), (7, c_baixo, fundo[c])):
                    if cel[r][c] is None:
                        continue
                    m, g, tam = cel[r][c]
                    mod.setdefault(cor + t, []).append((m, tam)); cinzas[cor == "w"].append(g)
    lim = (np.mean(cinzas[True]) + np.mean(cinzas[False])) / 2
    return mod, float(lim), bool(pretas)


SIGMA = 1.2


def descritor(m):
    """Silhueta borrada e normalizada: tolera diferenças de 1 pixel no contorno."""
    v = cv2.GaussianBlur(m.astype(np.float32), (0, 0), SIGMA).reshape(-1)
    return v / (np.linalg.norm(v) + 1e-9)


def empacotar(mod):
    """Junta todos os modelos em matrizes, para comparar uma casa com todos de uma vez."""
    tm, ts, tk = [], [], []
    for k, lista in mod.items():
        for m, tam in lista:
            tm.append(descritor(m)); ts.append(tam); tk.append(k[1])
    return np.array(tm, np.float32), np.array(ts, np.float32), np.array(tk)


def classificar(c, pac, lim):
    """(tipo 'pnbrqk', é_branca, nota) de uma casa lida por casa()."""
    tm, ts, tk = pac
    m, g, (w, h) = c
    nota = tm @ descritor(m) - PESO * (np.abs(ts[:, 0] - w) + np.abs(ts[:, 1] - h))
    return str(tk[int(nota.argmax())]), g > lim, float(nota.max())


NOTA_MIN = 0.90  # v3.4: abaixo disso a "peca" nao parece nenhuma peca (faixa "Watching", icone do olho...): vira casa vazia


def achar_chapeus(img):
    """v3.4: a cartola do rei (cosmetico do Roblox) tem uma faixa vermelha. Devolve {(linha, coluna): (x_centro, y_topo_da_faixa)}.
    A cartola cobre a cabeca do rei: sem isso o rei era lido como torre/dama, e a parte de cima da cartola invadia a casa de cima."""
    h, w = img.shape[:2]; cw, ch = w / 8.0, h / 8.0
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    v = ((hsv[..., 0] <= 8) | (hsv[..., 0] >= 172)) & (hsv[..., 1] >= 120) & (hsv[..., 2] >= 80)
    n, _, st, ce = cv2.connectedComponentsWithStats(v.astype(np.uint8), connectivity=8)
    out = {}
    for i in range(1, n):
        x, y, bw, bh, a = st[i]
        if .25 * cw <= bw <= .7 * cw and .05 * ch <= bh <= .22 * ch and a >= .6 * bw * bh:
            r, c = int((y + bh / 2) // ch), int((x + bw / 2) // cw)
            if 0 <= r < 8 and 0 <= c < 8:
                out[(r, c)] = (float(ce[i][0]), float(y))
    return out


def cor_do_rei(cel):
    """True se o rei com cartola desta casa e branco: olha so o pedestal (metade de baixo), longe da cartola preta."""
    h, w = cel.shape[:2]
    bg = cv2.cvtColor(np.uint8([[fundo_bgr(cel)]]), cv2.COLOR_BGR2HSV)[0, 0].astype(int)
    sub = cv2.cvtColor(cel[int(h * .55):int(h * .95), int(w * .15):int(w * .85)], cv2.COLOR_BGR2HSV).astype(int)
    lim_s = int(np.clip(bg[1] - 8, 15, 40))
    claro = ((sub[..., 1] < lim_s) & (sub[..., 2] > 120)).sum()
    escuro = (sub[..., 2] < 90).sum()
    return bool(claro > escuro)


def ler_casas(img, pac, lim, ref=None):
    """Le as 64 casas da foto: cada uma vira None (vazia) ou (tipo 'pnbrqk', e_branca).
    v3.4: trata a cartola do rei, ignora "pecas" que nao parecem peca e conserta contagem errada de reis."""
    h, w = img.shape[:2]; cw, ch = w / 8.0, h / 8.0
    ys = np.round(np.linspace(0, h, 9)).astype(int); xs = np.round(np.linspace(0, w, 9)).astype(int)
    chap = achar_chapeus(img)
    g = [[None] * 8 for _ in range(8)]
    info = {}  # (r, c) -> (nota do rei, melhor tipo que nao e rei)
    tm, ts, tk = pac
    for r in range(8):
        for c in range(8):
            cel = img[ys[r]:ys[r + 1], xs[c]:xs[c + 1]]
            if (r, c) in chap:
                g[r][c] = ("k", cor_do_rei(cel)); continue
            apagar = None
            b = chap.get((r + 1, c))  # cartola do rei da casa de baixo: a coroa sobe para esta casa
            if b is not None:
                apagar = (b[0] - .31 * cw - xs[c], b[1] - .52 * ch - ys[r], b[0] + .31 * cw - xs[c], ys[r + 1] - ys[r])
                if apagar[1] >= apagar[3]:
                    apagar = None
            if apagar:
                if casa(cel, apagar, .008) is None:
                    continue  # so sobrou cartola: casa vazia
                # sobrou um pedaco de peca escondida atras da cartola: nao da para ler a forma; usa a partida conhecida
                if ref is not None and ref[r][c]:
                    g[r][c] = ref[r][c]; continue
                if ref is not None:
                    continue
                cs = casa(cel)  # sem partida conhecida ainda: melhor palpite (forma inteira)
                if cs is None:
                    continue
                m, gr, (ww, hh) = cs
                nota = tm @ descritor(m) - PESO * (np.abs(ts[:, 0] - ww) + np.abs(ts[:, 1] - hh))
                g[r][c] = (str(tk[int(nota.argmax())]), bool(gr > lim)); continue
            cs = casa(cel)
            if cs is None:
                continue
            m, gr, (ww, hh) = cs
            nota = tm @ descritor(m) - PESO * (np.abs(ts[:, 0] - ww) + np.abs(ts[:, 1] - hh))
            i = int(nota.argmax())
            if float(nota[i]) < NOTA_MIN:
                continue  # nao parece peca nenhuma (faixa do modo espectador, icone, dedo...): vazia
            g[r][c] = (str(tk[i]), bool(gr > lim))
            sem = np.where(tk != "k", nota, -9)
            info[(r, c)] = (float(nota[tk == "k"].max()) if (tk == "k").any() else -9, str(tk[int(sem.argmax())]))
    for cor in (True, False):  # cada lado tem exatamente 1 rei: se a leitura diz outra coisa, conserta pela melhor nota de rei
        reis = [(r, c) for r in range(8) for c in range(8) if g[r][c] and g[r][c][0] == "k" and g[r][c][1] == cor]
        if len(reis) == 1:
            continue
        if not reis:
            cand = [(info[p][0], p) for p in info if g[p[0]][p[1]][1] == cor and g[p[0]][p[1]][0] in "rqbn"]
            if cand:
                _, (r, c) = max(cand); g[r][c] = ("k", cor)
        else:
            reis.sort(key=lambda p: -info.get(p, (9, ""))[0])
            for (r, c) in reis[1:]:
                if (r, c) in info:
                    g[r][c] = (info[(r, c)][1], cor)
    return g


def ref_tela(jogo, inv):
    """Grade 8x8 (no formato de ler_casas) da partida conhecida, como ela aparece na tela com o lado 'inv' embaixo."""
    g = [[None] * 8 for _ in range(8)]
    for sq, pc in jogo.piece_map().items():
        rk, fl = chess.square_rank(sq), chess.square_file(sq)
        r, c = (rk, 7 - fl) if inv else (7 - rk, fl)
        g[r][c] = (pc.symbol().lower(), bool(pc.color))
    return g


def fen_de(casas, inv=False):
    """Monta a parte de posição do FEN a partir das casas lidas. inv=True: pretas embaixo na tela."""
    g = [[""] * 8 for _ in range(8)]
    for r in range(8):
        for c in range(8):
            if casas[r][c]:
                t, branca = casas[r][c]
                g[7 - r if inv else r][7 - c if inv else c] = t.upper() if branca else t
    fen = []
    for lin in g:
        s, vazio = "", 0
        for x in lin:
            if x:
                s += (str(vazio) if vazio else "") + x; vazio = 0
            else:
                vazio += 1
        fen.append(s + (str(vazio) if vazio else ""))
    return "/".join(fen)


def ler(img, pac, lim, inv=False):
    return fen_de(ler_casas(img, pac, lim), inv)


def medir(reg):
    """Acha a grade exata do tabuleiro perto da área marcada com o mouse (que pode estar uns pixels fora).
    Devolve a região exata do tabuleiro, ou None se não achou."""
    m = int(reg["width"] * .12)
    amp = {"left": reg["left"] - m, "top": reg["top"] - m, "width": reg["width"] + 2 * m, "height": reg["height"] + 2 * m}
    g = grade(tela(amp), m, m, reg["width"])
    if not g:
        return None
    esq, topo, s = g
    lado = int(round(8 * s))
    return {"left": amp["left"] + int(round(esq)), "top": amp["top"] + int(round(topo)), "width": lado, "height": lado}


CLARO, ESCURO = np.array([181, 217, 240]), np.array([99, 136, 181])  # BGR das casas claras e escuras do Roblox


def _perfil(im):
    """Quantas vezes, em cada coluna e em cada linha da tela, uma casa clara encosta numa casa escura (divisas do tabuleiro)."""
    a = im.astype(np.int16)
    cl = np.abs(a - CLARO).sum(2) < 30
    es = np.abs(a - ESCURO).sum(2) < 30
    h, v = np.zeros(cl.shape[1] - 2), np.zeros(cl.shape[0] - 2)
    for g in (1, 2):  # 2 = tolera um pixel de borda suavizada entre as casas
        x = ((cl[:, :-g] & es[:, g:]) | (es[:, :-g] & cl[:, g:])).sum(0)
        n = min(h.size, x.size); h[:n] += x[:n]
        y = ((cl[:-g] & es[g:]) | (es[:-g] & cl[g:])).sum(1)
        n = min(v.size, y.size); v[:n] += y[:n]
    k = np.ones(3)
    return np.convolve(h, k, "same"), np.convolve(v, k, "same")


def _divisas(P, tamanhos):
    """(posição da 1ª divisa, tamanho da casa): 7 divisas igualmente espaçadas, todas bem marcadas no perfil P."""
    n, melhor = P.size, None
    xs = np.arange(n)
    for t in tamanhos:
        idx = np.rint(xs[:, None] + np.arange(7)[None, :] * t).astype(int)
        vals = np.where((idx[:, -1] < n)[:, None], P[np.minimum(idx, n - 1)], 0)
        nota = np.where((vals > 1.5 * t).all(1), vals.sum(1), 0)
        i = int(nota.argmax())
        if nota[i] > 0 and (melhor is None or nota[i] > melhor[0]):
            melhor = (float(nota[i]), i, float(t))
    return melhor


def tabuleiro_ok(img):
    """True se a foto 'img' parece mesmo um tabuleiro do Roblox na grade 8x8 (cantos das casas alternando claro/escuro)."""
    h, w = img.shape[:2]
    if h < 100 or w < 100:
        return False
    ys, xs = np.linspace(0, h, 9), np.linspace(0, w, 9)
    certos = 0
    for r in range(8):
        for c in range(8):
            y0, y1, x0, x1 = int(ys[r]), int(ys[r + 1]), int(xs[c]), int(xs[c + 1])
            m, t = max(2, int((y1 - y0) * .07)), max(3, int(round((y1 - y0) * .09)))
            a = img[y0 + m:y0 + m + t, x1 - m - t:x1 - m].reshape(-1, 3)  # cantos sem peça nem letra/número
            b = img[y1 - m - t:y1 - m, x0 + m:x0 + m + t].reshape(-1, 3)
            cor = np.concatenate([a, b]).mean(0)
            if np.abs(cor - (CLARO if (r + c) % 2 == 0 else ESCURO)).sum() < 60:
                certos += 1
    return certos >= 52


def achar_tabuleiro(im, faixa=(24, 150)):
    """Procura a grade exata do tabuleiro do Roblox numa foto 'im'. 'faixa' = menor e maior tamanho de casa aceitos.
    Devolve (esquerda, topo, lado) ou None."""
    h, v = _perfil(im)
    gx = _divisas(h, np.arange(faixa[0], faixa[1], .25))
    if not gx:
        return None
    gy = _divisas(v, np.arange(gx[2] - .5, gx[2] + .51, .125))
    if not gy:
        return None
    t = (gx[2] + gy[2]) / 2
    x, y, lado = int(round(gx[1] - t)), int(round(gy[1] - t)), int(round(8 * t))
    if x < 0 or y < 0 or x + lado > im.shape[1] or y + lado > im.shape[0] or not tabuleiro_ok(im[y:y + lado, x:x + lado]):
        return None
    return x, y, lado


def gravar_cfg(cfg, forcar=False):
    """Grava o config.json (no máximo a cada 5 s, para não ficar escrevendo o tempo todo)."""
    if not forcar and time.time() - GRAV[0] < 5:
        return
    GRAV[0] = time.time()
    try:
        json.dump({k: int(cfg[k]) for k in ("left", "top", "width", "height")}, open(CFG + ".tmp", "w"))
        os.replace(CFG + ".tmp", CFG)
    except Exception:
        pass


def localizar(cfg, confirmar=True):
    """Procura o tabuleiro na tela inteira. Se ele mudou de lugar ou de tamanho (janela do Roblox mexida), atualiza 'cfg'
    e devolve True. Com confirmar=True, o lugar novo só vale se for visto igual duas vezes seguidas (evita a região
    ficar pulando entre dois lugares, como acontecia antes)."""
    try:
        img = tela()
        try:
            m = _MSS.s.monitors[1]
        except Exception:
            m = {"left": 0, "top": 0}
        r = achar_tabuleiro(img)
        if not r:
            CAND["r"] = None
            return False
        novo = {"left": int(r[0] + m["left"]), "top": int(r[1] + m["top"]), "width": int(r[2]), "height": int(r[2])}
        if all(abs(novo[k] - cfg[k]) <= 2 for k in novo):
            CAND["r"] = None
            return False
        if confirmar:
            c = CAND["r"]
            if not c or any(abs(novo[k] - c[k]) > 2 for k in novo):
                CAND["r"] = novo  # primeira vez que viu este lugar: espera ver de novo
                return False
        CAND["r"] = None
        cfg.update(novo)
        gravar_cfg(cfg, True)
        diagnostico_log("TABULEIRO ENCONTRADO EM " + str(novo))
        return True
    except Exception:
        return False


def alinhar(cfg):
    """Confere, com uma foto um pouco maior que o tabuleiro, se a região lida ainda bate EXATAMENTE com a grade do
    tabuleiro (a janela do Roblox pode ter se mexido ou mudado de tamanho alguns pixels). Corrige 'cfg' na hora.
    Devolve True se corrigiu."""
    try:
        w = int(cfg["width"]); m = max(10, int(w * .08))
        amp = {"left": cfg["left"] - m, "top": cfg["top"] - m, "width": w + 2 * m, "height": w + 2 * m}
        im = tela(amp)
        t0 = w / 8.0
        r = achar_tabuleiro(im, (t0 * .88, t0 * 1.12))
        if not r:
            return False
        novo = {"left": int(amp["left"] + r[0]), "top": int(amp["top"] + r[1]), "width": int(r[2]), "height": int(r[2])}
        if all(abs(novo[k] - cfg[k]) <= 1 for k in novo):
            return False
        cfg.update(novo)
        gravar_cfg(cfg)
        return True
    except Exception:
        return False


def plausivel(f):
    """False se a leitura 'f' (só as peças, como no FEN) não pode ser um tabuleiro de verdade: acontece quando algo
    cobre o tabuleiro e o programa 'enxerga' peças inventadas (ex.: 'rrrrrrrr/rrrrrrrr/...')."""
    try:
        linhas = f.split("/")
        if len(linhas) != 8:
            return False
        n = {}
        for i, lin in enumerate(linhas):
            for ch in lin:
                if ch.isdigit():
                    continue
                n[ch] = n.get(ch, 0) + 1
                if ch in "pP" and i in (0, 7):
                    return False  # peão na primeira ou na última fileira não existe
        for pecas in ("PNBRQK", "pnbrqk"):
            c = [n.get(x, 0) for x in pecas]  # peões, cavalos, bispos, torres, damas, rei
            if c[5] != 1 or c[0] > 8 or sum(c) > 16 or max(c[1:4]) > 10 or c[4] > 9:
                return False
        return True
    except Exception:
        return False


def salvar_modelos(mod, lim):
    d = {"versao": np.array(VERSAO), "lim": np.array(lim)}
    for k, lista in mod.items():
        d[k + "_m"] = np.array([m for m, _ in lista]); d[k + "_s"] = np.array([t for _, t in lista], np.float32)
    np.savez(TPL, **d)


def carregar():
    try:
        z = np.load(TPL)
        if int(z["versao"]) != VERSAO:
            raise ValueError("modelos antigos")
        mod = {f[:-2]: [(m, tuple(t)) for m, t in zip(z[f], z[f[:-2] + "_s"])] for f in z.files if f.endswith("_m")}
        lim = float(z["lim"])
        cfg = json.load(open(CFG))
    except Exception:
        sys.exit("\nA calibração está ausente ou é de uma versão antiga. Faça a opção 2 (Calibrar) e tente de novo.")
    return cfg, empacotar(mod), lim


def calibrar():
    import ctypes

    def ponto(msg):
        print(msg)
        for i in range(5, 0, -1):
            print("  lendo a posição do mouse em", i, "…", end="\r"); time.sleep(1)

        class P(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        p = P(); ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
        print("  ok:", p.x, p.y, "              ")
        return p.x, p.y

    print("A partida precisa estar na POSIÇÃO INICIAL (nenhum lance feito), com o tabuleiro todo visível.")
    print("Não precisa clicar, só posicionar o mouse. Pode ser de brancas ou de pretas.\n")
    x1, y1 = ponto("1) Coloque o mouse no CANTO SUPERIOR ESQUERDO do tabuleiro.")
    x2, y2 = ponto("2) Agora no CANTO INFERIOR DIREITO do tabuleiro.")
    lado = min(abs(x2 - x1), abs(y2 - y1))
    print("\nMinimizando esta janela por alguns segundos para fotografar o tabuleiro…")
    terminal(True); time.sleep(1.5)
    marca = {"left": min(x1, x2), "top": min(y1, y2), "width": lado, "height": lado}
    reg = medir(marca)
    if not reg:
        print("Não consegui achar as bordas exatas; usando a área marcada.")
        reg = marca
    tab = tela(reg)
    terminal(False)
    cv2.imwrite(os.path.join(DIR, "calibracao.png"), tab)
    try:
        mod, lim, pretas = construir(tab)
    except ValueError as e:
        sys.exit("\n" + str(e))
    salvar_modelos(mod, lim)
    json.dump({k: int(v) for k, v in reg.items()}, open(CFG + ".tmp", "w")); os.replace(CFG + ".tmp", CFG)
    print("Calibrado e salvo (tabuleiro de %dx%d px, %s embaixo)." % (reg["width"], reg["width"], "pretas" if pretas else "brancas"))
    print("Abra o calibracao.png: deve mostrar o tabuleiro inteiro, sem sobra nem corte. Depois use a opção 3.")


def ver():
    cfg, pac, lim = carregar()
    print("\nMinimizando esta janela por 3 segundos para ver o tabuleiro. Deixe o jogo visível na tela.")
    time.sleep(1); terminal(True); time.sleep(2)
    img = tela(cfg); terminal(False)
    cv2.imwrite(os.path.join(DIR, "captura.png"), img)
    casas = ler_casas(img, pac, lim)
    for o in (False, True):
        print("\nLeitura se as", "PRETAS" if o else "BRANCAS", "estiverem embaixo:")
        print(chess.Board(fen_de(casas, o) + " w - - 0 1"))
    print("\nEscolha a leitura que bate com o tabuleiro do jogo. Se nenhuma bater, mande o arquivo captura.png (na pasta) para mim.")


# ---------------------------------------------------------------- partida e engine

def achar(b, f, tol=1):
    """Acha 1 ou 2 lances legais que levam a posição 'b' até a posição lida na tela ('f').
    Tolera até 'tol' casas lidas errado e nunca inventa lance se nada mudou."""
    alvo = chess.Board(f + " w - - 0 1")
    if alvo.king(True) is None or alvo.king(False) is None:
        return None  # sem os dois reis: tabuleiro coberto ou mal lido
    tp = alvo.piece_map()

    def dif(x):
        pm = x.piece_map()
        return sum(1 for q in set(pm) | set(tp) if pm.get(q) != tp.get(q))
    d0 = dif(b)
    if d0 == 0:
        return None
    cand = []
    for m in list(b.legal_moves):
        b.push(m)
        d = dif(b)
        cand.append((d, 1, [m], b.board_fen()))
        if d == 0:  # caso comum: um lance explica tudo
            b.pop(); return [m]
        b.pop()
    for m in list(b.legal_moves):
        b.push(m)
        for m2 in list(b.legal_moves):
            b.push(m2); cand.append((dif(b), 2, [m, m2], b.board_fen())); b.pop()
        b.pop()
    if not cand:
        return None
    cand.sort(key=lambda c: c[:2])
    d, n, ms, fen = cand[0]
    if d > tol or d + 2 > d0:
        return None
    if any(c[:2] == (d, n) and c[3] != fen for c in cand[1:]):
        return None  # ambíguo: espera uma leitura melhor
    return ms


def sincronizar(jogo, fens, f):
    """Atualiza a partida ('jogo' e 'fens') para a posição lida na tela. Devolve o lance atual (índice) ou None."""
    if fens and f == fens[-1]:  # é a posição atual: fica no fim da partida
        return len(fens) - 1
    if f in fens:  # posição já conhecida (o jogo voltou ou avançou pelas setas)...
        novos = achar(jogo.copy(), f)
        if novos:  # ...mas se a partida pode ter CHEGADO nela por 1-2 lances (posição repetida), é o fim da partida
            for m in novos:
                jogo.push(m); fens.append(jogo.board_fen())
            return len(fens) - 1
        return len(fens) - 1 - fens[::-1].index(f)
    for k in range(min(len(jogo.move_stack), 6) + 1):  # k > 0: variante (alguém voltou um lance e jogou outro)
        b = jogo.copy()
        for _ in range(k):
            b.pop()
        novos = achar(b, f)
        if novos:
            for _ in range(k):
                jogo.pop()
            del fens[len(jogo.move_stack) + 1:]
            for m in novos:
                jogo.push(m); fens.append(jogo.board_fen())
            return len(fens) - 1
    return None


def calcular(motor, pos):
    """A análise do Stockfish para 'pos' (sem olhar o cache). Devolve None se a partida acabou."""
    if pos.is_game_over():
        return None
    i = motor.analyse(pos, chess.engine.Limit(time=TEMPO))
    pv, p, sans = list(i.get("pv") or []), pos.copy(), []
    if not pv:  # o motor respondeu sem a linha de lances: pede só o melhor lance
        pv = [motor.play(pos, chess.engine.Limit(time=TEMPO)).move]
    sc = i.get("score") or chess.engine.PovScore(chess.engine.Cp(0), pos.turn)
    for m in pv[:6]:
        sans.append(p.san(m)); p.push(m)
    return {"uci": pv[0].uci(), "san": sans[0], "pv": sans, "pts": sc.white(),
            "pre": pv[1].uci() if len(pv) > 1 else None}  # pre: seu lance DEPOIS da resposta esperada do adversário


# ---------------------------------------------------------------- v3.3: quando o Stockfish morre
class _Cauda(logging.Handler):
    """Guarda as últimas linhas da conversa com o Stockfish (o que o programa mandou e o que ele respondeu)."""
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.fila = collections.deque(maxlen=40)

    def emit(self, r):
        try:
            self.fila.append("%s %s" % (time.strftime("%H:%M:%S"), r.getMessage()[:240]))
        except Exception:
            pass


CAUDA = _Cauda()
try:
    logging.getLogger("chess.engine").addHandler(CAUDA)
    logging.getLogger("chess.engine").setLevel(logging.DEBUG)
except Exception:
    pass
MORTES = set()  # posições em que o Stockfish já morreu (o log completo sai só na 1ª vez de cada uma)
SONDAGENS = [0]


def _sondar_uma(caminho, cmds, espera=1.2):
    """Roda o Stockfish 'na mão' (sem o python-chess): manda os comandos, espera um pouco e devolve (código_se_morreu, texto)."""
    p = subprocess.Popen([caminho], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    morreu = None
    try:
        p.stdin.write("\n".join(cmds) + "\n"); p.stdin.flush()
        t0 = time.time()
        while time.time() - t0 < espera and p.poll() is None:
            time.sleep(.05)
        morreu = p.poll()
        if morreu is None:
            try:
                p.stdin.write("quit\n"); p.stdin.flush()
            except Exception:
                pass
            try:
                p.wait(3)
            except Exception:
                p.kill()
    except Exception:
        pass
    try:
        if p.poll() is None:
            p.kill()
        out = p.stdout.read()
    except Exception:
        out = ""
    return morreu, out


def sondar_stockfish(caminho, pos, opcoes):
    """Descobre POR QUE o Stockfish morre: roda ele sozinho, fora do programa, em 4 situações, e anota no diagnostico.log o
    código de saída e o texto que ele escreveu. A comparação entre os 4 casos mostra se o culpado é a posição, o histórico
    de lances ou a força limitada."""
    try:
        sets = []
        for k, v in (opcoes or {}).items():
            sets.append("setoption name %s value %s" % (k, str(v).lower() if isinstance(v, bool) else v))
        base = ["uci"] + sets + ["isready"]
        raiz = pos.root().fen()
        lances = " ".join(m.uci() for m in pos.move_stack)
        casos = [
            ("posição atual, força como a sua", base + ["position fen " + pos.fen(), "go depth 12"]),
            ("posição atual, SEM limite de força", ["uci", "isready", "position fen " + pos.fen(), "go depth 12"]),
            ("posição inicial, força como a sua", base + ["position startpos", "go depth 12"]),
            ("raiz + lances (como o programa manda)", base + ["position fen %s%s" % (raiz, (" moves " + lances) if lances else ""), "go depth 12"]),
        ]
        for nome, cmds in casos:
            cod, out = _sondar_uma(caminho, cmds)
            linhas = [l.strip() for l in (out or "").splitlines() if l.strip()]
            ruins = [l for l in linhas if "error" in l.lower() or "fail" in l.lower() or "illegal" in l.lower()]
            diagnostico_log("SONDAGEM [%s]: %s | bestmove=%s | erros=%s | final=%s" % (
                nome, ("MORREU, código %s" % cod) if cod is not None else "ficou vivo",
                "sim" if any(l.startswith("bestmove") for l in linhas) else "NAO",
                " // ".join(ruins[:3])[:300] or "-", " // ".join(linhas[-3:])[:300]))
    except Exception as e:
        diagnostico_log("SONDAGEM falhou: %s: %s" % (type(e).__name__, e))


def registrar_morte(motor, pos, e):
    """Anota no diagnostico.log em qual posição o Stockfish morreu e o que ele estava ouvindo/dizendo; e investiga por quê."""
    try:
        fen = pos.fen()
        nova = fen not in MORTES
        MORTES.add(fen)
        diagnostico_log("STOCKFISH MORREU (%s) | posição=%s | raiz=%s | lances=%s | opções=%s" % (
            type(e).__name__, fen, pos.root().fen(), " ".join(m.uci() for m in pos.move_stack)[:200], motor.opcoes))
        if nova:
            diagnostico_log("CONVERSA COM O STOCKFISH (últimas linhas): " + " || ".join(list(CAUDA.fila)[-25:]))
            if SONDAGENS[0] < 3:
                SONDAGENS[0] += 1
                threading.Thread(target=sondar_stockfish, args=(motor.caminho, pos.copy(), dict(motor.opcoes)), daemon=True).start()
    except Exception:
        pass


def sem_limite(motor, pos):
    """Se o Stockfish morre numa posição com a força limitada, tenta UMA vez sem o limite: a análise sai mais forte, mas o
    marcador continua funcionando. Devolve (deu_certo, análise). Depois volta para a força que você escolheu."""
    if not motor.opcoes.get("UCI_LimitStrength"):
        return False, None
    guardadas = dict(motor.opcoes)
    try:
        motor.opcoes = {k: v for k, v in guardadas.items() if k not in ("UCI_LimitStrength", "UCI_Elo")}
        motor.reiniciar()
        r = calcular(motor, pos)
        diagnostico_log("TENTATIVA sem limite de força: FUNCIONOU nesta posição (a análise dela é de força máxima)")
        return True, r
    except Motor.ERROS as e:
        diagnostico_log("TENTATIVA sem limite de força: TAMBÉM FALHOU (%s)" % type(e).__name__)
        return False, None
    finally:
        motor.opcoes = guardadas
        try:
            motor.reiniciar()
        except Exception:
            pass


def analisar(motor, pos):
    k = pos.epd()
    if k not in cache:
        ev = ANDAMENTO.get(k)
        if ev is not None:  # a pré-análise já está calculando esta mesma posição: espera o resto em vez de recomeçar
            ev.wait(TEMPO + 1)
        if k not in cache:
            t0 = time.time()
            try:
                cache[k] = calcular(motor, pos)
            except Motor.ERROS as e:  # v3.3: o Stockfish morreu (duas vezes) nesta posição
                registrar_morte(motor, pos, e)
                deu, r = sem_limite(motor, pos)
                if not deu:
                    raise
                cache[k] = r
            S["motor_ok"], S["motor_ms"] = True, int((time.time() - t0) * 1000)
    return cache[k]


def valor(pos, a):
    """Avaliação em centipeões, do ponto de vista das brancas."""
    if a:
        return a["pts"].score(mate_score=10000)
    return (-10000 if pos.turn else 10000) if pos.is_checkmate() else 0


def texto(a):
    s = a["pts"]
    return "#%d" % s.mate() if s.is_mate() else "%+.2f" % (s.score() / 100)


def atualizar(motor, jogo, cur):
    pos = jogo.copy()
    while len(pos.move_stack) > cur:
        pos.pop()
    b = jogo.root(); sans = []  # root(): a posição onde a partida começou (a inicial, ou a lida no meio da partida)
    for m in jogo.move_stack:
        sans.append(b.san(m)); b.push(m)
    base = dict(fen=pos.fen(), sans=sans, cur=cur, total=len(sans), ult=pos.peek().uci() if pos.move_stack else None)
    mudou = S.get("fen") != base["fen"]
    k = pos.epd()
    if k in cache:  # já analisada (pré-análise ou visita anterior): lance e análise entram JUNTOS, o destaque não pisca
        a = cache[k]
    else:  # o lance aparece na hora; a análise do Stockfish chega logo depois
        S.update(base, status="Calculando a melhor jogada…", melhor=None, melhor_san=None, pv=None,
                 av="", rotulo=None, melhor_antes=None, leitura=None, pre=None)
        a = analisar(motor, pos)
    ant_rot = {} if mudou else {"rotulo": S.get("rotulo"), "melhor_antes": S.get("melhor_antes")}
    novo = dict(base, leitura=None, rotulo=ant_rot.get("rotulo"), melhor_antes=ant_rot.get("melhor_antes"))
    if a:
        novo.update(melhor=a["uci"], melhor_san=a["san"], pv=a["pv"], av=texto(a), cp=valor(pos, a),
                    status="Acompanhando a partida", pre=a.get("pre"))
    else:
        novo.update(melhor=None, melhor_san=None, pv=None, pre=None, av="fim", cp=valor(pos, None), status="Fim da partida")
    if mudou:
        novo.update(rotulo=None, melhor_antes=None)
    S.update(novo)  # uma troca só: quem lê o estado (o destaque, o painel) nunca vê a posição nova sem o lance
    if a and PRE:  # já pode pré-analisar o que vem depois, enquanto você/o adversário pensa
        PRE[0].alvo(pos, a)
    if cur:
        ant = pos.copy(); jog = ant.pop()
        aa = analisar(motor, ant)
        if aa:
            d = valor(ant, aa) - valor(pos, a)
            perda = d if ant.turn else -d
            S["rotulo"] = ("melhor" if jog.uci() == aa["uci"] else "blunder" if perda > 300 else "erro" if perda > 150
                           else "imprecisao" if perda > 70 else "bom")
            S["melhor_antes"] = aa["san"]


def salvar_pgn(jogo):
    with open(PGN, "w", encoding="utf-8") as f:
        f.write(str(chess.pgn.Game.from_board(jogo)))


def apagar_pgn():
    try:
        os.remove(PGN)
    except Exception:
        pass


def guardar_pgn(jogo):
    """Mantém o partida.pgn igual à partida de agora: grava se há lances (ou se a partida começou no meio), apaga se é
    uma partida nova ainda sem lances. Nunca deixa uma partida velha no disco."""
    try:
        if jogo.move_stack or jogo.root().board_fen() != chess.STARTING_BOARD_FEN:
            salvar_pgn(jogo)
        else:
            apagar_pgn()
    except Exception:
        pass


def reconhece(jogo, fens, f):
    """True se a posição lida 'f' bate com a partida (é uma posição conhecida ou 1-2 lances à frente), SEM alterar a partida."""
    try:
        if f in fens:
            return True
        for k in range(min(len(jogo.move_stack), 6) + 1):
            b = jogo.copy()
            for _ in range(k):
                b.pop()
            if achar(b, f):
                return True
    except Exception:
        pass
    return False


def expandir(f):
    """Posição (só as peças) -> lista de 64 casas ('' = vazia)."""
    g = []
    for lin in f.split("/"):
        for ch in lin:
            g += [""] * int(ch) if ch.isdigit() else [ch]
    return g


def casas_que_mudam(fs):
    """Nomes (a8..h1, como na tela) das casas que diferem entre as leituras de 'fs'. Serve para o log dizer o que oscila."""
    try:
        gs = [expandir(x) for x in fs]
        return sorted({"abcdefgh"[i % 8] + str(8 - i // 8) for i in range(64) if len({g[i] for g in gs}) > 1})
    except Exception:
        return []



def diagnostico_log(msg, img=None):
    """Anota em diagnostico.log (e guarda a foto do tabuleiro em falha_N.png, em rodízio de 8) o que deu errado."""
    try:
        with open(os.path.join(DIR, "diagnostico.log"), "a", encoding="utf-8") as fh:
            fh.write("%s  %s\n" % (time.strftime("%H:%M:%S"), msg))
        if img is not None:
            FALHAS[0] = FALHAS[0] % 8 + 1
            cv2.imwrite(os.path.join(DIR, "falha_%d.png" % FALHAS[0]), img)
    except Exception:
        pass


def limpar_diagnostico():
    """Mantém o diagnostico.log pequeno: se passar de 400 KB, fica só com o final."""
    try:
        c = os.path.join(DIR, "diagnostico.log")
        if os.path.getsize(c) > 400000:
            linhas = open(c, encoding="utf-8", errors="replace").read().splitlines()[-300:]
            open(c, "w", encoding="utf-8").write("\n".join(linhas) + "\n")
    except Exception:
        pass


def _ler_json(caminho):
    try:
        with open(caminho, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def _limpar_save(d):
    """Confere campo por campo o que veio do arquivo: o que estiver estragado ou fora do normal volta ao padrão."""
    o = dict(PADRAO)
    if not isinstance(d, dict):
        return o
    def num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if num(d.get("elo")) and 100 <= d["elo"] <= 4000:
        o["elo"] = int(d["elo"])
    for k in ("destaque", "premove"):
        if isinstance(d.get(k), bool):
            o[k] = d[k]
    if isinstance(d.get("inv"), bool):
        o["inv"] = d["inv"]
    if num(d.get("inv_t")) and d["inv_t"] >= 0:
        o["inv_t"] = float(d["inv_t"])
    if num(d.get("tamanho")) and 200 <= d["tamanho"] <= 3000:
        o["tamanho"] = int(d["tamanho"])
    return o


def save_ler():
    """As configurações salvas. Tenta o save.json, depois a cópia de segurança (save.json.bak), depois o opcoes.json da
    versão 3.0 (migração); se nada servir, usa os padrões. Nunca levanta erro."""
    for c in (SAVE, SAVE + ".bak", OPC):
        d = _ler_json(c)
        if d is not None:
            return _limpar_save(d)
    return dict(PADRAO)


def save_gravar(**kw):
    """Grava NA HORA o que mudou, de forma segura: arquivo temporário, cópia de segurança do save anterior e só então a
    troca. Se o computador apagar no meio, o save antigo continua inteiro. Devolve True se gravou."""
    with TRAVA_SAVE:
        try:
            d = save_ler(); d.update(kw); d = _limpar_save(d); d["versao"] = SAVE_VERSAO
            tmp = SAVE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, indent=1); f.flush(); os.fsync(f.fileno())
            if _ler_json(SAVE) is not None:
                shutil.copy2(SAVE, SAVE + ".bak")
            os.replace(tmp, SAVE)
            S["salvo_em"] = time.strftime("%H:%M:%S")
            return True
        except Exception as e:
            diagnostico_log("NAO CONSEGUI SALVAR as configuracoes: %s: %s" % (type(e).__name__, e))
            return False


def opc_ler():
    return save_ler()


def opc_gravar(**kw):
    """Lembra escolhas (destaque, força do motor, lado...) entre um reinício e outro."""
    return save_gravar(**kw)


def retomar_pgn():
    """Se há uma partida salva há pouco tempo (partida.pgn), continua dela: o histórico de lances não se perde num
    reinício. Devolve (tabuleiro_com_os_lances, lista_de_fens) ou None."""
    try:
        if time.time() - os.path.getmtime(PGN) > 12 * 3600:
            return None
        with open(PGN, encoding="utf-8") as f:
            g = chess.pgn.read_game(f)
        if g is None:
            return None
        b = g.board(); fens = [b.board_fen()]
        for m in g.mainline_moves():
            b.push(m); fens.append(b.board_fen())
        return b, fens
    except Exception:
        return None


def aplicar_elo(motor, v):
    mx = S.get("elo_max")
    if mx and v >= mx:
        motor.configure({"UCI_LimitStrength": False})
    else:
        motor.configure({"UCI_LimitStrength": True, "UCI_Elo": v})
    S["elo"] = v


def encerrar_processo(codigo, motivo, atraso=0.0):
    """Fecha o programa de vez (derrubando os Stockfish junto, para não sobrar nenhum escondido). Quem fica de fora,
    em supervisionar(), reabre o programa na hora se o código for REINICIAR."""
    try:
        diagnostico_log("SAINDO (código %s): %s" % (codigo, motivo))
        S["status"] = "Reiniciando o programa inteiro… (%s)" % motivo
    except Exception:
        pass
    if atraso:
        time.sleep(atraso)
    try:
        for m in list(MOTOR):
            matar(m.m)
        for p in list(PRE):
            p.reiniciar()
    except Exception:
        pass
    time.sleep(.3)
    os._exit(codigo)


def reiniciar_processo(motivo, atraso=0.0):
    encerrar_processo(REINICIAR, motivo, atraso)


def vigia():
    """Confere a cada segundo se o laço principal ainda dá sinal de vida.
    - Stockfish demorando demais numa análise: derruba só o motor (o programa abre outro sozinho).
    - Laço principal parado por muito tempo, por qualquer motivo: reinicia o programa INTEIRO (nunca fica congelado)."""
    ja = False
    while True:
        time.sleep(1)
        try:
            agora = time.time()
            parado = agora - PULSO[0]
            if parado > TRAVADO_FATAL:
                reiniciar_processo("o laço principal ficou %d s sem responder" % parado)
            if parado > TRAVADO and not ja:
                ja = True
                for m in MOTOR:
                    matar(m.m)
                for p in PRE:
                    p.reiniciar()
            elif parado <= TRAVADO:
                ja = False
            for m in MOTOR:
                if m.desde and agora - m.desde > TEMPO + LIMITE_MOTOR + 3:
                    m.desde = None
                    matar(m.m)
            for p in PRE:
                p.destravar(TRAVADO)
        except Exception:
            pass


def teste_motor(motor):
    """Prova que o Stockfish abre, responde e devolve um lance (3 tentativas, reabrindo o motor entre elas)."""
    for n in (1, 2, 3):
        try:
            r = motor.play(chess.Board(), chess.engine.Limit(time=.15))
            if r.move is not None:
                return True
        except Exception as e:
            diagnostico_log("TESTE DO STOCKFISH falhou (%d/3): %s: %s" % (n, type(e).__name__, e))
            try:
                motor.reiniciar()
            except Exception:
                pass
            time.sleep(.5)
    return False


def teste_tela():
    """True se a captura de tela devolve uma imagem de verdade (e não uma tela toda preta ou toda igual)."""
    try:
        im = tela()
        return im.size > 0 and float(im.std()) > 2.0
    except Exception as e:
        diagnostico_log("TESTE DA TELA falhou: %s: %s" % (type(e).__name__, e))
        return False


def casa_vazia(casas):
    """(coluna, linha) NA TELA de uma casa vazia perto do meio do tabuleiro: é onde o autoteste do destaque pisca o
    quadrado verde (numa casa vazia, peça se mexendo não causa falso \"falhou\"). Sem casa vazia, usa a do meio."""
    melhor = None
    try:
        for r in range(2, 6):
            for c in range(8):
                if casas[r][c] is None:
                    d = abs(r - 3.5) + abs(c - 3.5)
                    if melhor is None or d < melhor[0]:
                        melhor = (d, c, r)
    except Exception:
        pass
    return (melhor[1], melhor[2]) if melhor else (3, 3)


def rodar(inv=None, sem_navegador=False):
    cfg, pac, lim = carregar()
    limpar_diagnostico()
    iniciar_servidor()  # primeiro de tudo: se já existe outra cópia aberta, para aqui com um aviso claro
    print("Procurando o Stockfish…")
    caminho = achar_stockfish()
    motor = Motor(caminho); MOTOR[:] = [motor]
    if not teste_motor(motor):
        sys.exit("\nO Stockfish abriu mas não respondeu (%s).\nConfira o caminho em stockfish_caminho.txt e se o arquivo abre sozinho." % caminho)
    S["aviso"] = None if teste_tela() else "A captura de tela voltou vazia/preta: o jogo pode estar em tela cheia exclusiva. Use janela ou tela cheia sem borda."
    if S["aviso"]:
        print("AVISO:", S["aviso"]); diagnostico_log("AVISO: " + S["aviso"])
    try:
        o = motor.options["UCI_Elo"]; S["elo_min"], S["elo_max"] = o.min, o.max
        S["elo"] = o.max
    except Exception:
        pass
    opc = opc_ler()  # o SAVE: tudo que você deixou ligado/ajustado da última vez
    diagnostico_log("SAVE carregado: " + json.dumps(opc))
    try:
        v = opc.get("elo")
        if v and S.get("elo_max"):
            aplicar_elo(motor, int(min(max(v, S["elo_min"]), S["elo_max"])))  # a força escolhida continua depois de um reinício
    except Exception:
        pass
    S["premove"], S["tamanho"] = bool(opc.get("premove", True)), opc.get("tamanho")
    # v3.2: o lado salvo NÃO é mais aplicado ao abrir (você alterna brancas/pretas ao acaso: errava ~50% das vezes e o
    # programa lia o tabuleiro girado). O lado vem da tela: posição inicial, partida salva confirmada pela tela, ou palpite.
    if PRE_ANALISE and pre_analise and not PRE:
        try:
            PRE.append(pre_analise.Pre(caminho, chess, cache, S, TEMPO, calcular, ANDAMENTO))
        except Exception:
            pass
    dest = destaque.Destaque(S) if destaque else None
    S.update(dest=False, dest_msg=None, dest_ok=dest is not None)
    dest_quer = bool(dest and opc.get("destaque"))  # estava ligado da última vez: liga assim que o tabuleiro for lido
    ult_dest, ult_casas = 0.0, None
    PULSO[0] = time.time()
    threading.Thread(target=vigia, daemon=True).start()
    if not sem_navegador:
        webbrowser.open("http://localhost:%d" % PORT)
    print("Pronto! O painel está em http://localhost:%d  Esta janela vai minimizar. Para parar, volte a ela e aperte CTRL+C." % PORT)
    print("IMPORTANTE: nada pode cobrir o tabuleiro do Roblox (nem o painel). Coloque o painel ao lado ou em outro monitor.")
    time.sleep(3 if not sem_navegador else 1); terminal(True)
    PULSO[0] = time.time()
    time.sleep(.7)
    localizar(cfg, False)  # a janela do Roblox pode ter mudado de tamanho ou de lugar desde a calibração
    PULSO[0] = time.time()

    def reiniciar_tudo():
        """Recuperação automática leve: reabre os motores e a captura de tela, esvazia o cache. A partida é mantida."""
        motor.reiniciar()
        for p in PRE:
            p.reiniciar()
        _MSS.s = None
        cache.clear(); ANDAMENTO.clear()

    cand = retomar_pgn()  # partida do arquivo: só volta para o painel se a TELA confirmar que é a mesma partida
    jogo = chess.Board(); fens = [jogo.board_fen()]
    cand_leit, cand_n = None, 0
    t_estavel, avisou_est, lidas = time.time(), False, []  # última leitura estável (duas seguidas iguais)
    visto = estavel = None
    mal_desde, ult_busca, ok_agora, ult_alinha = None, 0, True, 0  # o tabuleiro está mesmo onde o programa lê?
    perdido = None  # (leitura da tela que não bate com a partida, desde quando); serve para se ressincronizar sozinho
    t_erro, erros, moles = 0, 0, []
    lado_nota, lado_visto = "", None  # aviso de que o lado de baixo foi detectado sozinho; última leitura do lado
    ult_nao, ult_inv = (None, 0), 0
    S["inv"] = inv
    atualizar(motor, jogo, len(jogo.move_stack))
    while True:
        time.sleep(.01)
        PULSO[0] = time.time()
        try:
            if dest and S.get("dest") and dest.th is not None and not dest.th.is_alive():
                DEST.append(True)  # a janela do destaque morreu: liga de novo
            if dest and dest_quer and not S.get("dest") and not DEST and ult_casas is not None and ok_agora \
                    and time.time() - ult_dest > RETENTA_DEST:
                ult_dest = time.time(); DEST.append(True)  # deveria estar ligado e não está (autoteste falhou, ou acabou de abrir): tenta de novo
            if RESET:  # botão "Nova partida" do painel
                RESET.clear(); jogo = chess.Board(); fens = [jogo.board_fen()]; cache.clear(); visto = estavel = perdido = None
                S["nota"] = None; cand = None
                apagar_pgn()
                atualizar(motor, jogo, 0); S["status"] = "Partida zerada. Aguardando uma partida nova…"; continue
            if ELO:  # força do motor escolhida no painel
                v = ELO[-1]; ELO.clear()
                aplicar_elo(motor, v); opc_gravar(elo=v)
                cache.clear(); atualizar(motor, jogo, S["cur"]); continue
            if DEST:  # opção "Destacar no Roblox" do painel (o autoteste roda aqui, com a leitura pausada)
                v = DEST[-1]; DEST.clear(); ult_dest = time.time()
                if dest is not None:
                    dest_quer = bool(v)
                if dest is None:
                    S["dest"], S["dest_msg"] = False, "O arquivo destaque.py não está na pasta."
                elif v:
                    S["dest"], S["dest_msg"] = dest.ligar(cfg, tela, casa_vazia(ult_casas) if ult_casas else None)
                else:
                    dest.desligar(); S["dest"], S["dest_msg"] = False, None
                if S["dest"] or not v:  # lembra a escolha (uma falha de teste não apaga a preferência)
                    opc_gravar(destaque=bool(S["dest"]))
                continue
            if LADO:  # troca de lado pedida no painel
                inv = S["inv"] = LADO[-1]; LADO.clear(); visto = estavel = perdido = None; lado_nota = ""
            if MANUAL:  # lances feitos com o mouse no painel
                mudou = False
                while MANUAL:
                    try:
                        m = chess.Move.from_uci(MANUAL.pop(0))
                    except ValueError:
                        continue
                    pc = jogo.piece_at(m.from_square)
                    if pc and pc.piece_type == chess.PAWN and chess.square_rank(m.to_square) in (0, 7):
                        m.promotion = chess.QUEEN
                    if m in jogo.legal_moves:
                        jogo.push(m); fens.append(jogo.board_fen()); mudou = True
                if mudou:
                    atualizar(motor, jogo, len(fens) - 1); salvar_pgn(jogo)
                continue
            img = tela(cfg)
            ok_agora = tabuleiro_ok(img)
            agora = time.time()
            if not ok_agora or agora - ult_alinha >= .4:  # a cada 0,4 s confere se a região ainda bate certinho com o tabuleiro
                ult_alinha = agora
                if alinhar(cfg):
                    img = tela(cfg); ok_agora = tabuleiro_ok(img)
            if ok_agora:
                mal_desde = None; S["h_tela"] = time.time()
            else:  # a região lida não é um tabuleiro: a janela do Roblox mudou de lugar ou de tamanho, ou algo cobriu
                mal_desde = mal_desde or time.time()
                if time.time() - ult_busca >= .5:
                    ult_busca = time.time()
                    if localizar(cfg):
                        visto = estavel = None; mal_desde = None
                        continue
                if time.time() - mal_desde < 4:
                    S["status"] = "Procurando o tabuleiro na tela… (não cubra o tabuleiro com outras janelas)"
                    continue
            agora = time.time()
            if not ok_agora:
                t_estavel = agora; avisou_est = False; S["leitura_instavel"] = 0  # sem tabuleiro na tela não é falha de leitura
            elif agora - t_estavel > SEM_ESTAVEL:  # vejo o tabuleiro, mas nenhuma leitura fica estável: avisa em vez de ficar calado
                S["leitura_instavel"] = int(agora - t_estavel)
                if not avisou_est:
                    avisou_est = True
                    diagnostico_log("SEM LEITURA ESTAVEL ha %ds | casas que oscilam: %s | status=%s | ultimas leituras: %s" % (
                        agora - t_estavel, ",".join(casas_que_mudam(lidas)) or "?", str(S.get("status", ""))[:60], lidas[-3:]), img)
                if agora - t_estavel > SEM_ESTAVEL_FATAL:  # tenta se recuperar: reabre a captura e procura o tabuleiro de novo
                    diagnostico_log("SEM LEITURA ESTAVEL ha %ds: reabrindo a captura e procurando o tabuleiro" % (agora - t_estavel))
                    _MSS.s = None; localizar(cfg, False)
                    visto = estavel = perdido = None; t_estavel = time.time(); avisou_est = False; lidas = []
                    continue
            casas = ler_casas(img, pac, lim, ref_tela(jogo, inv) if (inv is not None and jogo.move_stack) else None)
            ult_casas = casas
            if not plausivel(fen_de(casas, False)):  # leitura impossível (tabuleiro coberto?): ignora, nunca vira "partida"
                if time.time() - ult_inv > 5:
                    ult_inv = time.time()
                    diagnostico_log("LEITURA IMPOSSIVEL (ignorada) | tela=%s | tabuleiro_ok=%s" % (fen_de(casas, False), ok_agora))
                S["status"] = "Não estou conseguindo ler o tabuleiro (algo cobre ou mexe nele?). Esperando…"
                visto = None
                continue
            if cand and not jogo.move_stack:  # partida do arquivo: só vale se a tela confirmar (e a tela também diz o lado)
                leit = fen_de(casas, False)
                if leit != cand_leit:
                    cand_leit, cand_n = leit, 0
                cand_n += 1
                if cand_n == 2:  # a mesma leitura duas vezes seguidas: decide uma vez só (a conta é pesada)
                    if any(fen_de(casas, o) == chess.STARTING_BOARD_FEN for o in (False, True)):
                        cand = None; apagar_pgn()  # a tela mostra a posição inicial: é partida nova
                        diagnostico_log("PGN velho descartado: a tela mostra partida nova")
                    else:
                        ach = []
                        for o in ((False, True) if inv is None else (inv,)):
                            fo = fen_de(casas, o)
                            b2, f2 = cand[0].copy(), list(cand[1])
                            r = sincronizar(b2, f2, fo)
                            if r is not None:
                                ach.append((o, b2, f2, r))
                        if len(ach) == 1:
                            o, jogo, fens, r = ach[0]
                            inv = S["inv"] = o; cand = None; cache.clear(); visto = estavel = perdido = None
                            S["nota"] = "Partida retomada do arquivo e confirmada pela tela."
                            diagnostico_log("PARTIDA RETOMADA do arquivo (%d lances), confirmada pela tela; lado: %s" % (
                                len(jogo.move_stack), "pretas" if o else "brancas"))
                            atualizar(motor, jogo, r)
                            if r == len(fens) - 1:
                                guardar_pgn(jogo)
                            continue
                        if not ach:
                            cand = None  # a tela não bate com o arquivo (partida velha): esquece, sem apagar o arquivo agora
                            diagnostico_log("PGN velho ignorado: a posição da tela não bate com ele")
            if inv is None or not jogo.move_stack:  # antes do 1º lance, descobre quem está embaixo
                for o in (False, True):
                    if o != inv and fen_de(casas, o) == chess.STARTING_BOARD_FEN:
                        inv = S["inv"] = o
            if inv is None and meio:  # aberto no meio da partida: tenta descobrir sozinho quem está embaixo
                g = meio.lado(casas)
                g, lado_visto = (g if g == lado_visto else None), g  # só vale se duas leituras seguidas concordam
                if g is not None:
                    inv = S["inv"] = g
                    lado_nota = "Lado de baixo detectado sozinho (%s): confira, e corrija no painel se estiver errado. " % (
                        "pretas" if g else "brancas")
            if inv is None:  # não deu para decidir: quem escolhe é você, no painel
                S["status"] = "Escolha no painel quem está embaixo: Brancas ou Pretas"; t_estavel = time.time(); continue
            f = fen_de(casas, inv)
            if f != visto:
                visto = f; lidas.append(f); lidas[:] = lidas[-8:]; continue  # só age quando duas leituras seguidas coincidem
            t_estavel = time.time(); avisou_est = False; S["leitura_instavel"] = 0  # leitura estável: o relógio recomeça
            if f == estavel:
                agora = time.time()
                if (perdido and perdido[0] == f and meio and ok_agora
                        and (agora - perdido[1] >= RESSINC or (agora - perdido[2] >= RESSINC_LONGO and agora - perdido[1] >= RESSINC_CURTO))):
                    if localizar(cfg):  # o tabuleiro mudou de lugar: lê de novo no lugar certo
                        visto = estavel = perdido = None
                        continue
                    perdido = (f, time.time(), perdido[2])  # a tela segue igual e não bate com a partida: recomeça a partir dela
                    f2 = fen_de(casas, not inv)
                    if meio.girada(f) and not meio.girada(f2):  # lado errado: a tela, lida do outro lado, faz sentido
                        inv = S["inv"] = not inv; visto = estavel = perdido = None
                        diagnostico_log("LADO CORRIGIDO (ressincronizacao): as cores das pecas contradiziam a orientacao | tela=%s" % f)
                        continue
                    novo = meio.semear(f, casas, meio.marcadas(img), inv, chess)
                    if novo:
                        jogo, nota = novo; fens = [jogo.board_fen()]; cache.clear(); perdido = None; guardar_pgn(jogo)
                        S["nota"] = "Ressincronizado sozinho com a tela. " + nota
                        diagnostico_log("RESSINCRONIZOU | " + nota)
                        atualizar(motor, jogo, 0)
                continue
            estavel = f
            S["tela_fen"] = f  # o que está na tela agora (o destaque só aparece se bater com a posição do painel)
            if f == chess.STARTING_BOARD_FEN and jogo.move_stack:  # partida nova
                jogo = chess.Board(); fens = [f]; cache.clear(); cur = 0; S["nota"] = None
                apagar_pgn()  # partida nova: o arquivo da anterior não pode voltar
            else:
                cur = sincronizar(jogo, fens, f)
                if cur is None:
                    for o in (False, True):  # partida nova com o outro lado embaixo?
                        if o != inv and fen_de(casas, o) == chess.STARTING_BOARD_FEN:
                            inv = S["inv"] = o; visto = estavel = None; break
                    else:
                        f2 = fen_de(casas, not inv)  # será que o lado de baixo está trocado? lida do outro lado, a tela bate com a partida?
                        if (jogo.move_stack and reconhece(jogo, fens, f2)) or (meio and meio.girada(f) and not meio.girada(f2)):
                            inv = S["inv"] = not inv; visto = estavel = perdido = None
                            diagnostico_log("LADO CORRIGIDO: lida do outro lado a tela faz sentido | era=%s tela=%s" % (
                                "pretas" if not inv else "brancas", f))
                            continue
                        novo = None
                        if meio and ok_agora and not jogo.move_stack:  # sem lances: recomeça da posição lida
                            novo = meio.semear(f, casas, meio.marcadas(img), inv, chess)
                        if novo:
                            jogo, nota = novo; fens = [jogo.board_fen()]; cache.clear(); cur = 0
                            S["nota"] = lado_nota + nota; perdido = None; guardar_pgn(jogo)
                        else:
                            perdido = (f, time.time(), perdido[2] if perdido else time.time())
                            if f != ult_nao[0] or time.time() - ult_nao[1] > 5:  # só anota quando muda (não enche o log)
                                ult_nao = (f, time.time())
                                diagnostico_log("NAO RECONHECIDA | tela=%s | partida=%s | lances=%d" % (f, jogo.board_fen(), len(jogo.move_stack)), img)
                            S["leitura"] = f
                            S["status"] = ("Aguardando uma partida nova (posição inicial)…" if not jogo.move_stack else
                                           "Posição não reconhecida: confira se nada cobre o tabuleiro, ou mova a peça pelo painel")
                    if cur is None:
                        continue
                if cur == len(fens) - 1:
                    guardar_pgn(jogo)  # a partida do disco é sempre a de agora (antes só gravava depois do 1º lance)
            perdido = None
            atualizar(motor, jogo, cur)
        except KeyboardInterrupt:
            raise
        except Exception as e:  # nunca morre calado: o motivo aparece no painel
            S["status"] = "Erro: %s: %s" % (type(e).__name__, e)
            diagnostico_log("ERRO %s: %s" % (type(e).__name__, e))
            visto = estavel = None  # tenta de novo a mesma tela
            agora = time.time(); erros = erros + 1 if agora - t_erro < 10 else 1; t_erro = agora
            if erros >= 3:  # 3 erros seguidos: reinicia o motor e a captura sozinho
                erros = 0
                moles.append(agora); moles[:] = [t for t in moles if agora - t < 120]
                if len(moles) >= 3:  # nem assim resolveu: reinicia o programa inteiro
                    reiniciar_processo("3 recuperações seguidas em 2 minutos")
                try:
                    reiniciar_tudo()
                except Exception:
                    pass
            time.sleep(1)


class H(BaseHTTPRequestHandler):
    def do_GET(s):
        if s.path.startswith("/reset"):
            RESET.append(1)
            corpo, tipo = b"ok", "text/plain"
        elif s.path.startswith("/lance"):
            q = s.path.split("?")[-1]
            if len(q) in (4, 5):
                MANUAL.append(q)
            corpo, tipo = b"ok", "text/plain"
        elif s.path.startswith("/elo"):
            try:
                v = int(s.path.split("?")[-1])
                if 100 <= v <= 4000:
                    ELO.append(v); save_gravar(elo=v)  # o SAVE é gravado na hora, sem esperar o laço principal
            except ValueError:
                pass
            corpo, tipo = b"ok", "text/plain"
        elif s.path.startswith("/destaque"):
            v = s.path.endswith("1")
            DEST.append(v); save_gravar(destaque=v)  # fica salvo o que você ESCOLHEU (mesmo que o teste falhe hoje)
            corpo, tipo = b"ok", "text/plain"
        elif s.path.startswith("/premove"):
            v = s.path.endswith("1")
            S["premove"] = v; save_gravar(premove=v)
            corpo, tipo = b"ok", "text/plain"
        elif s.path.startswith("/tamanho"):
            try:
                v = int(s.path.split("?")[-1])
                if 200 <= v <= 3000:
                    S["tamanho"] = v; save_gravar(tamanho=v)
            except ValueError:
                pass
            corpo, tipo = b"ok", "text/plain"
        elif s.path.startswith("/lado"):
            v = s.path.endswith("p")
            LADO.append(v); save_gravar(inv=v, inv_t=time.time())
            corpo, tipo = b"ok", "text/plain"
        elif s.path.startswith("/emergencia"):
            # Emergência de verdade: fecha o programa INTEIRO (Stockfish junto) e o supervisor o reabre em poucos segundos.
            # Não depende do laço principal estar vivo: roda numa thread própria.
            S["status"] = "Emergência pedida: reiniciando o programa inteiro…"
            threading.Thread(target=reiniciar_processo, args=("botão de emergência", .4), daemon=True).start()
            corpo, tipo = b"ok", "text/plain"
        elif s.path.startswith("/encerrar"):
            threading.Thread(target=encerrar_processo, args=(0, "outra cópia pediu para fechar", .2), daemon=True).start()
            corpo, tipo = b"ok", "text/plain"
        elif s.path.startswith("/estado"):
            d = dict(S); t = time.time() - PULSO[0]; d["travado"] = int(t) if t > TRAVADO - 2 else 0
            d["tela_ok"] = time.time() - S.get("h_tela", 0) < 2.5  # o tabuleiro foi achado e lido agora há pouco?
            d.pop("h_tela", None)  # (muda a todo instante: o painel só precisa do sim/não acima)
            corpo, tipo = json.dumps(d).encode(), "application/json"
        else:
            corpo, tipo = open(os.path.join(DIR, "painel.html"), "rb").read(), "text/html; charset=utf-8"
        s.send_response(200); s.send_header("Content-Type", tipo); s.send_header("Cache-Control", "no-store")
        s.send_header("Content-Length", str(len(corpo)))
        s.end_headers(); s.wfile.write(corpo)

    def log_message(s, *a):
        pass


class Servidor(ThreadingHTTPServer):
    """O servidor do painel. No Windows, o normal deixa DUAS cópias do programa usarem a mesma porta (o painel e o botão
    de emergência passavam a falar com uma cópia ao acaso). Aqui a porta é exclusiva: só uma cópia consegue abrir."""
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def iniciar_servidor():
    if SRV:
        return
    srv = None
    for _ in range(20):  # uma cópia que acabou de fechar pode levar alguns segundos para soltar a porta
        try:
            srv = Servidor(("127.0.0.1", PORT), H)
            break
        except OSError:
            try:  # se for uma cópia nova deste programa, pede para ela fechar
                urllib.request.urlopen("http://127.0.0.1:%d/encerrar" % PORT, timeout=1).read()
            except Exception:
                pass
            time.sleep(1)
    if srv is None:
        sys.exit("\nJá existe outra cópia do Xadrez ao vivo aberta (a porta %d está ocupada).\n"
                 "Feche todas as janelas pretas antigas (ou reinicie o computador) e abra o iniciar.bat de novo." % PORT)
    SRV.append(srv)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


# ---------------------------------------------------------------- supervisor (fica de fora e reabre o programa se ele cair)

def _dpi():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # coordenadas em pixels reais, iguais às da captura
    except Exception:
        pass


def encerrar_outras_copias():
    """Fecha qualquer outra cópia deste programa que ficou aberta (a mais nova sempre vence). Era isso que deixava
    duas cópias lendo a tela ao mesmo tempo e brigando entre si."""
    if os.name != "nt":
        return
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*xadrez_ao_vivo*' "
          "-and $_.ProcessId -ne %d -and $_.ProcessId -ne %d } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force "
          "-ErrorAction SilentlyContinue }" % (os.getpid(), os.getppid()))
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, timeout=25,
                       creationflags=0x08000000)
    except Exception:
        pass


def matar_arvore(p):
    """Derruba o programa e tudo que ele abriu (os Stockfish também)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, timeout=15, creationflags=0x08000000)
        else:
            p.kill()
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


def saude():
    """True se o programa responde e o laço principal está vivo."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/estado" % PORT, timeout=4) as r:
            d = json.loads(r.read().decode("utf-8"))
        return int(d.get("travado", 0)) < TRAVADO_FATAL
    except Exception:
        return False


def supervisionar():
    """Abre o programa de verdade (num processo separado) e o reabre sozinho se ele cair, travar ou se você apertar
    Emergência. O painel no navegador reconecta sozinho."""
    script = os.path.abspath(__file__)
    reinicios, curtos, primeira = 0, 0, True
    while True:
        env = dict(os.environ, XADREZ_REINICIOS=str(reinicios), XADREZ_HWND=str(HWND or 0))
        args = [sys.executable, script, "--trabalhador"] + ([] if primeira else ["--sem-navegador"])
        t0 = time.time(); falhas = 0
        p = subprocess.Popen(args, env=env, cwd=DIR)
        try:
            while p.poll() is None:
                time.sleep(2)
                if p.poll() is not None:
                    break
                if saude():
                    falhas = 0
                elif time.time() - t0 > 60:  # no primeiro minuto o programa ainda está abrindo
                    falhas += 1
                    if falhas >= 5:
                        print("\nO programa parou de responder. Reiniciando sozinho…")
                        diagnostico_log("SUPERVISOR: programa sem resposta, derrubado e reaberto")
                        matar_arvore(p)
                        break
        except KeyboardInterrupt:
            try:
                p.wait(timeout=4)  # o programa também recebe o CTRL+C e fecha sozinho
            except Exception:
                matar_arvore(p)
            print("\nParado.")
            return
        try:
            codigo = p.wait(timeout=10)
        except Exception:
            matar_arvore(p); codigo = -1
        if codigo in (0, 3221225786, -1073741510):  # saída normal ou CTRL+C
            return
        reinicios += 1; primeira = False
        curtos = curtos + 1 if (codigo != REINICIAR and time.time() - t0 < 20) else 0  # só erro de verdade conta como "caiu ao abrir"
        if curtos >= 3:
            print("\nO programa fechou 3 vezes seguidas logo ao abrir. Leia a mensagem acima (ou o diagnostico.log) e tente de novo.")
            return
        print("\n[%s] Reiniciando o programa (%s)…" % (time.strftime("%H:%M:%S"),
              "pedido de reinício" if codigo == REINICIAR else "ele fechou por erro, código %s" % codigo))
        time.sleep(1)


def trabalhador():
    """O programa de verdade: roda sob supervisionar() (ou seja, nunca direto)."""
    global HWND
    _dpi()
    try:
        HWND = int(os.environ.get("XADREZ_HWND", "0")) or None
    except ValueError:
        HWND = None
    try:
        S["reinicios"] = int(os.environ.get("XADREZ_REINICIOS", "0") or 0)
    except ValueError:
        pass
    try:
        rodar(sem_navegador="--sem-navegador" in sys.argv)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            for m in MOTOR:
                matar(m.m)
            for p in PRE:
                p.reiniciar()
        except Exception:
            pass
    os._exit(0)


def menu():
    global HWND
    _dpi()
    try:
        import ctypes
        HWND = ctypes.windll.user32.GetForegroundWindow()
    except Exception:
        pass
    encerrar_outras_copias()
    while True:
        pronto = os.path.isfile(CFG) and os.path.isfile(TPL)
        print("\n=== XADREZ AO VIVO ===")
        print("1) Iniciar: abre o painel e acompanha a partida" + ("" if pronto else "   (faça a opção 2 antes)"))
        print("2) Calibrar: só na primeira vez, ou se mudar o tamanho da janela do jogo")
        print("3) Testar leitura: mostra aqui o que o programa enxerga no tabuleiro")
        print("0) Sair")
        op = input("Digite o número e aperte ENTER: ").strip()
        if op == "0":
            return
        if op in ("1", "3") and not pronto:
            print("\nPrimeiro faça a opção 2 (calibrar)."); continue
        try:
            {"1": supervisionar, "2": calibrar, "3": ver}.get(op, lambda: print("Opção inválida."))()
        except KeyboardInterrupt:
            print("\nParado.")


if __name__ == "__main__":
    if "--trabalhador" in sys.argv:
        trabalhador()
    else:
        menu()
