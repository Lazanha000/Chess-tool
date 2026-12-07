"""xadrez_ao_vivo.py - Leitura da tela + analise Stockfish + painel web (v4.8).

Novidades v4.8 (Rev 3):
- Auto-localizacao real do tabuleiro mesmo no modo Tela inteira (nao fica preso ao
  recorte fixo do config.json se a janela estiver deslocada em pixels).
- Reconexao automatica com a janela do Roblox caso tenha sido aberta depois do programa.
- Histerese entre PrintWindow e tela direta (evita ping-pong a cada segundo).
- Estabilizacao temporal + uso das casas marcadas do Roblox para lances rapidos e normais
  e bloqueio de falso "desfazer movimento".
- Botao /reler + watchdog automatico de 4.5s anti-travamento.
"""

import ctypes
import json
import os
import time
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import chess
import chess.engine
import cv2
import mss
import numpy as np

import captura_janela
import visao_v4
import rastreador_v4

try:
    import destaque
except ImportError:
    destaque = None
try:
    import meio_de_partida as meio
except ImportError:
    meio = None
try:
    import pre_analise
except ImportError:
    pre_analise = None

VERSAO = "4.8"
DIR = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(DIR, "config.json")
TPL = os.path.join(DIR, "modelos.npz")
OPC = os.path.join(DIR, "opcoes.json")
LOG = os.path.join(DIR, "log.txt")
FALHA_JPG = os.path.join(DIR, "debug_falha.jpg")
PORT = 8765
TEMPO = 0.11
NOTA_MIN_SEMEAR = 0.72

S = {
    "versao": VERSAO,
    "status": "Iniciando Xadrez ao Vivo v%s…" % VERSAO,
    "fen": chess.STARTING_FEN,
    "sans": [],
    "cur": 0,
    "total": 0,
    "inv": None,
    "dest": False,
    "seta": True,
    "elo": None,
    "elo_min": 1320,
    "elo_max": 3190,
    "premove": True,
    "pre": None,
    "motor_ok": True,
    "ocluidas": [],
    "hwnd_alvo": None,
    "janela_titulo": None,
    "sinc": False,
    "captura": None,
    "regiao": None,
    "fen_lido": None,
    "nota": None,
    "dest_info": None,
    "dest_geometria": None,
    "frames": 0,
}

COMANDOS = {
    "hwnd": None,
    "lado": None,
    "reset": False,
    "reler": False,
    "elo": None,
    "dest": None,
    "seta": None,
}
IMG = {"jpg": None, "t": 0.0}
_log_lock = threading.Lock()


def log(msg):
    linha = "%s  %s" % (time.strftime("%H:%M:%S"), msg)
    try:
        with _log_lock:
            if os.path.isfile(LOG) and os.path.getsize(LOG) > 400_000:
                with open(LOG, "r", encoding="utf-8", errors="replace") as f:
                    resto = f.readlines()[-800:]
                with open(LOG, "w", encoding="utf-8") as f:
                    f.writelines(resto)
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(linha + "\n")
    except Exception:
        pass


def log_cauda(n=70):
    try:
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except Exception:
        return "(sem log ainda)"


class Cache(dict):
    def __init__(self):
        super().__init__()
        self.epoca = 0

    def clear(self):
        self.epoca += 1
        super().clear()


CACHE = Cache()
ANDAMENTO = {}


def _dpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def ler_opcoes():
    try:
        return json.load(open(OPC, encoding="utf-8"))
    except Exception:
        return {}


def salvar_opcoes(**kw):
    o = ler_opcoes()
    o.update(kw)
    try:
        json.dump(o, open(OPC, "w", encoding="utf-8"))
    except Exception:
        pass


class MotorSeguro:
    """Stockfish que se reabre sozinho se o processo cair."""

    def __init__(self, caminho):
        self.caminho = caminho
        self.opts = {}
        self.m = None
        self.reinicios = 0
        self._abrir()

    def _abrir(self):
        self.m = chess.engine.SimpleEngine.popen_uci(self.caminho, timeout=8)
        if self.opts:
            try:
                self.m.configure(self.opts)
            except Exception:
                pass

    @property
    def options(self):
        return self.m.options

    def configure(self, opts):
        self.m.configure(opts)
        self.opts.update(opts)

    def analyse(self, *a, **k):
        try:
            return self.m.analyse(*a, **k)
        except Exception as err:
            self.reinicios += 1
            log("Stockfish falhou (%s: %s); reiniciando (%d)" % (type(err).__name__, err, self.reinicios))
            try:
                self.m.close()
            except Exception:
                pass
            self._abrir()
            return self.m.analyse(*a, **k)


def aplicar_elo(motor, elo):
    try:
        if elo >= S["elo_max"]:
            motor.configure({"UCI_LimitStrength": False})
        else:
            motor.configure({"UCI_LimitStrength": True, "UCI_Elo": int(elo)})
        return True
    except Exception:
        return False


def carregar_recursos():
    cfg = json.load(open(CFG, encoding="utf-8"))
    npz = np.load(TPL, allow_pickle=False)
    mod = {}
    for k in npz.files:
        if k.endswith("_m"):
            base = k[:-2]
            ms = npz[k]
            ss = npz[base + "_s"]
            mod[base] = [(ms[i], tuple(ss[i])) for i in range(len(ms))]
    lim = float(npz["lim"]) if "lim" in npz.files else 128.0
    modelos_v4 = visao_v4.preparar_modelos_v4(mod)
    return cfg, modelos_v4, lim


def achar_stockfish():
    txt = os.path.join(DIR, "stockfish_caminho.txt")
    if os.path.isfile(txt):
        c = open(txt, encoding="utf-8").read().strip()
        if os.path.isfile(c):
            return c
    raise FileNotFoundError("Confira stockfish_caminho.txt na pasta do programa.")


def calcular(motor, board: chess.Board):
    if board.is_game_over():
        return None
    t0 = time.time()
    info = motor.analyse(board, chess.engine.Limit(time=TEMPO))
    pv = info.get("pv") or []
    if not pv:
        return None
    mv = pv[0]
    score = info["score"].white()
    cp = score.score(mate_score=10000) or 0
    b2 = board.copy()
    sans_pv = []
    for m in pv[:4]:
        sans_pv.append(b2.san(m))
        b2.push(m)
    pre_uci = pv[1].uci() if len(pv) >= 2 else None
    S["motor_ms"] = int((time.time() - t0) * 1000)
    S["motor_ok"] = True
    return {"uci": mv.uci(), "san": board.san(mv), "cp": cp, "pv": sans_pv, "pre": pre_uci}


class AnalisadorAsync:
    """Roda o Stockfish em thread separada para nunca travar a leitura/destaque."""

    def __init__(self, motor, pre_mod, dest):
        self.motor = motor
        self.pre_mod = pre_mod
        self.dest = dest
        self.seq = 0
        self.lock = threading.Lock()
        self.pedido = None
        self.ev = threading.Event()
        threading.Thread(target=self._rodar, daemon=True).start()

    def _publicar(self, jogo: chess.Board, a: dict, status_txt: str):
        S.update(
            fen=jogo.fen(),
            melhor=a["uci"],
            melhor_san=a["san"],
            cp=a["cp"],
            pv=a["pv"],
            pre=a.get("pre"),
            status=status_txt,
        )
        if self.dest:
            self.dest.acordar()
        if self.pre_mod:
            self.pre_mod.alvo(jogo, a)

    def solicitar(self, jogo: chess.Board, status_txt: str):
        k = jogo.epd()
        a = CACHE.get(k)
        if a is None and k in ANDAMENTO:
            ANDAMENTO[k].wait(0.05)
            a = CACHE.get(k)
        if a is not None:
            with self.lock:
                self.seq += 1
            self._publicar(jogo, a, status_txt)
            return
        if jogo.is_game_over():
            with self.lock:
                self.seq += 1
            S.update(fen=jogo.fen(), melhor=None, melhor_san=None, pv=[], pre=None, status="Fim da partida.")
            if self.dest:
                self.dest.acordar()
            return
        with self.lock:
            self.seq += 1
            seq_atual = self.seq
            self.pedido = (jogo.copy(), k, status_txt, seq_atual)
        S.update(fen=jogo.fen(), melhor=None, status=status_txt)
        if self.dest:
            self.dest.acordar()
        self.ev.set()

    def _rodar(self):
        while True:
            self.ev.wait()
            self.ev.clear()
            with self.lock:
                ped = self.pedido
                self.pedido = None
            if not ped:
                continue
            pos, k, status_txt, seq_atual = ped
            a = CACHE.get(k)
            if a is None:
                try:
                    a = calcular(self.motor, pos)
                except Exception as err:
                    S["motor_ok"] = False
                    S["status"] = "Stockfish nao respondeu: %s" % err
                    log("calcular falhou: %s: %s" % (type(err).__name__, err))
                    continue
                if a is not None:
                    CACHE[k] = a
            with self.lock:
                atual = (seq_atual == self.seq)
            if atual:
                if a:
                    self._publicar(pos, a, status_txt)
                else:
                    S.update(fen=pos.fen(), melhor=None, melhor_san=None, pv=[], pre=None, status="Fim da partida.")
                    if self.dest:
                        self.dest.acordar()


def montar_debug(raw, grade, ocluidas):
    """Imagem do tabuleiro lido, com a peca que o programa 'viu' em cada casa."""
    try:
        im = raw.copy()
        h, w = im.shape[:2]
        for i in range(1, 8):
            cv2.line(im, (int(w * i / 8), 0), (int(w * i / 8), h), (90, 90, 90), 1)
            cv2.line(im, (0, int(h * i / 8)), (w, int(h * i / 8)), (90, 90, 90), 1)
        esc = max(0.5, h / 520.0)
        for r in range(8):
            for c in range(8):
                cx, cy = int(w * (c + 0.5) / 8), int(h * (r + 0.5) / 8)
                if (r, c) in ocluidas:
                    cv2.putText(im, "X", (cx - 8, cy + 8), cv2.FONT_HERSHEY_SIMPLEX, esc * 1.2, (0, 0, 255), 2)
                    continue
                x = grade[r][c]
                if x:
                    t = x[0].upper() if x[1] else x[0]
                    cv2.putText(im, t, (cx - 10, cy + 10), cv2.FONT_HERSHEY_SIMPLEX, esc * 1.3, (0, 0, 0), 5)
                    cv2.putText(im, t, (cx - 10, cy + 10), cv2.FONT_HERSHEY_SIMPLEX, esc * 1.3,
                                (60, 255, 60) if x[1] else (60, 160, 255), 2)
        ok, buf = cv2.imencode(".jpg", im, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
        return buf.tobytes() if ok else None
    except Exception:
        return None


def main():
    _dpi()
    log("=== Xadrez ao Vivo v%s iniciado ===" % VERSAO)
    cfg, modelos_v4, lim = carregar_recursos()
    sf_path = achar_stockfish()
    motor = MotorSeguro(sf_path)
    log("Stockfish: %s" % sf_path)

    jogo = chess.Board()
    inv = None
    dest = destaque.Destaque(S) if destaque else None
    regiao = None

    try:
        o = motor.options.get("UCI_Elo")
        if o is not None and o.min is not None:
            S["elo_min"], S["elo_max"] = int(o.min), int(o.max)
    except Exception:
        pass

    opc = ler_opcoes()
    S["elo"] = max(S["elo_min"], min(S["elo_max"], int(opc.get("elo", S["elo_max"]))))
    aplicar_elo(motor, S["elo"])
    S["dest"] = bool(opc.get("destaque", True)) and dest is not None
    S["seta"] = bool(opc.get("seta", True))

    pre_mod = None
    if pre_analise:
        try:
            pre_mod = pre_analise.Pre(sf_path, chess, CACHE, S, TEMPO, calcular, ANDAMENTO, alternativas=3)
        except Exception:
            pre_mod = None

    hwnd_auto = captura_janela.achar_janela_por_titulo("Roblox")
    auto_buscar_janela = (hwnd_auto is None)
    if hwnd_auto:
        S["hwnd_alvo"] = hwnd_auto
        for j in captura_janela.listar_janelas():
            if j["hwnd"] == hwnd_auto:
                S["janela_titulo"] = j["titulo"]
                break
        log("Janela alvo automatica: %s" % S["janela_titulo"])

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            u = urlparse(self.path)
            code = 200
            if u.path == "/estado":
                s_copy = dict(S)
                s_copy.pop("dest_geometria", None)
                body = json.dumps(s_copy).encode("utf-8")
                ctype = "application/json"
            elif u.path == "/janelas":
                body = json.dumps(captura_janela.listar_janelas()).encode("utf-8")
                ctype = "application/json"
            elif u.path == "/janela":
                qs = parse_qs(u.query)
                COMANDOS["hwnd"] = int((qs.get("hwnd") or ["0"])[0])
                body = b"ok"
                ctype = "text/plain"
            elif u.path == "/lado":
                COMANDOS["lado"] = (u.query == "p")
                body = b"ok"
                ctype = "text/plain"
            elif u.path == "/elo":
                try:
                    COMANDOS["elo"] = int((parse_qs(u.query).get("v") or ["0"])[0])
                except ValueError:
                    pass
                body = b"ok"
                ctype = "text/plain"
            elif u.path == "/destaque":
                COMANDOS["dest"] = (parse_qs(u.query).get("v") or ["0"])[0] == "1"
                body = b"ok"
                ctype = "text/plain"
            elif u.path == "/seta":
                COMANDOS["seta"] = (parse_qs(u.query).get("v") or ["0"])[0] == "1"
                body = b"ok"
                ctype = "text/plain"
            elif u.path == "/reset":
                COMANDOS["reset"] = True
                body = b"ok"
                ctype = "text/plain"
            elif u.path == "/reler":
                COMANDOS["reler"] = True
                body = b"ok"
                ctype = "text/plain"
            elif u.path == "/leitura.jpg":
                if IMG["jpg"]:
                    body = IMG["jpg"]
                    ctype = "image/jpeg"
                else:
                    body = b""
                    ctype = "text/plain"
                    code = 404
            elif u.path == "/log":
                body = log_cauda().encode("utf-8")
                ctype = "text/plain; charset=utf-8"
            else:
                body = open(os.path.join(DIR, "painel.html"), "rb").read()
                ctype = "text/html; charset=utf-8"
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    webbrowser.open("http://localhost:%d" % PORT)

    analisador = AnalisadorAsync(motor, pre_mod, dest)
    analisador.solicitar(jogo, "Aguardando tabuleiro…")
    sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()

    def img_por_tela(hw):
        rect = captura_janela.rect_bruto(hw)
        if rect is None:
            return None, "Janela selecionada foi fechada."
        if captura_janela.esta_minimizada(hw):
            return None, "Janela minimizada: restaure a janela do Roblox."
        l, t, w, h = rect
        if w < 100 or h < 100:
            return None, "Janela pequena demais."
        mon = sct.monitors[0]
        ml, mt = int(mon["left"]), int(mon["top"])
        mr, mb = ml + int(mon["width"]), mt + int(mon["height"])
        cl, ct = max(l, ml), max(t, mt)
        cr, cb = min(l + w, mr), min(t + h, mb)
        cw, ch = cr - cl, cb - ct
        if cw < 100 or ch < 100:
            return None, "Janela fora da tela visivel."
        shot = sct.grab({"left": cl, "top": ct, "width": cw, "height": ch})
        arr = np.array(shot)[:, :, :3]
        return np.ascontiguousarray(arr), (cl, ct, cw, ch)

    def _tentar_achar_roblox_janela():
        hw_r = captura_janela.achar_janela_por_titulo("Roblox")
        if hw_r:
            S["hwnd_alvo"] = hw_r
            S["janela_titulo"] = None
            for j in captura_janela.listar_janelas():
                if j["hwnd"] == hw_r:
                    S["janela_titulo"] = j["titulo"]
                    break
            log("Janela Roblox conectada automaticamente: %s" % (S["janela_titulo"] or hw_r))
            return True
        return False

    frames_estaveis = 0
    ultimo_lance_cand = None
    ultimo_fen_frame = None
    frames_nova_partida = 0
    falhas_sem_match = 0
    sem_match_desde = None
    cand_semear = None
    cand_semear_n = 0
    falhas_tab_tela = 0
    tab_tela = None
    tab_tela_fixa = None
    falhas_tab_fixa = 0
    inicial_publicado = False
    turno_incerto = False
    forcar_limpo_prox = False
    ultima_busca = 0.0
    ultima_busca_fixa = 0.0
    ultima_busca_win = 0.0
    ultimo_watchdog = 0.0
    transit_ini = None
    transit_avisado = False
    dest_ultima_tentativa = -10.0
    ultimo_status_log = None
    ultimo_status_t = 0.0
    ultima_semente_log = 0.0
    ultima_falha_img = 0.0
    captura_anterior = None
    ultima_troca_cap = 0.0

    def _xeques_sq(xqs, inv_f):
        out = set()
        for r, c in xqs:
            out.add(chess.square(7 - c if inv_f else c, r if inv_f else 7 - r))
        return out

    def _parece_inicial(grade_l, ocl_l, inv_f, fen_l):
        if fen_l == chess.STARTING_BOARD_FEN:
            return True
        if len(ocl_l) > 8:
            return False
        ranks = fen_l.split("/")
        meio_vazias = sum(1 for rk in ranks[2:6] if rk == "8")
        if meio_vazias < 4:
            return False
        pb = ranks[1].count("p")
        pw = ranks[6].count("P")
        if pb < 7 or pw < 7:
            return False
        sc0 = rastreador_v4._pontuar_tabuleiro(chess.Board(), grade_l, ocl_l, inv_f)
        return sc0 >= 0.84

    def _executar_releitura(motivo_log: str):
        nonlocal jogo, inv, tab_tela, falhas_tab_tela, tab_tela_fixa, falhas_tab_fixa, regiao
        nonlocal falhas_sem_match, sem_match_desde, cand_semear, cand_semear_n
        nonlocal frames_estaveis, ultimo_lance_cand, ultimo_fen_frame, frames_nova_partida
        nonlocal inicial_publicado, turno_incerto, transit_ini, transit_avisado, forcar_limpo_prox
        CACHE.clear()
        tab_tela = None
        falhas_tab_tela = 0
        tab_tela_fixa = None
        falhas_tab_fixa = 0
        regiao = None
        inv = None
        S["inv"] = None
        S["sinc"] = False
        S["regiao"] = None
        S["melhor"] = None
        S["melhor_san"] = None
        S["pre"] = None
        S["pv"] = []
        S["dest_geometria"] = None
        falhas_sem_match = 0
        sem_match_desde = None
        cand_semear = None
        cand_semear_n = 0
        frames_estaveis = 0
        ultimo_lance_cand = None
        ultimo_fen_frame = None
        frames_nova_partida = 0
        inicial_publicado = False
        turno_incerto = False
        transit_ini = None
        transit_avisado = False
        forcar_limpo_prox = True
        if S["hwnd_alvo"] is None and auto_buscar_janela:
            _tentar_achar_roblox_janela()
        S["status"] = "Relendo tabuleiro atual da tela…"
        if dest:
            dest.acordar()
        log(motivo_log)

    while True:
        time.sleep(0.012)
        agora = time.time()
        if pre_mod:
            pre_mod.destravar(1.0)
        if S["status"] != ultimo_status_log and agora - ultimo_status_t > 0.3:
            ultimo_status_log = S["status"]
            ultimo_status_t = agora
            log("status: %s" % S["status"])

        if COMANDOS["reset"]:
            COMANDOS["reset"] = False
            jogo = chess.Board()
            CACHE.clear()
            falhas_sem_match = 0
            sem_match_desde = None
            cand_semear = None
            cand_semear_n = 0
            frames_estaveis = 0
            ultimo_lance_cand = None
            ultimo_fen_frame = None
            frames_nova_partida = 0
            inicial_publicado = False
            turno_incerto = False
            forcar_limpo_prox = False
            S["sinc"] = False
            log("Nova partida (botao)")
            analisador.solicitar(jogo, "Partida zerada.")

        if COMANDOS["reler"]:
            COMANDOS["reler"] = False
            _executar_releitura("Releitura forcada pelo botao: resetando visao e capturando tabuleiro atual")

        if COMANDOS["elo"] is not None:
            e = max(S["elo_min"], min(S["elo_max"], COMANDOS["elo"]))
            COMANDOS["elo"] = None
            if e != S["elo"] and aplicar_elo(motor, e):
                S["elo"] = e
                CACHE.clear()
                salvar_opcoes(elo=e)
                analisador.solicitar(jogo, S["status"])

        if COMANDOS["dest"] is not None:
            S["dest"] = bool(COMANDOS["dest"]) and dest is not None
            COMANDOS["dest"] = None
            salvar_opcoes(destaque=S["dest"])
            if dest:
                dest.acordar()

        if COMANDOS["seta"] is not None:
            S["seta"] = bool(COMANDOS["seta"])
            COMANDOS["seta"] = None
            salvar_opcoes(seta=S["seta"])
            if dest:
                dest.acordar()

        if COMANDOS["lado"] is not None:
            inv = S["inv"] = bool(COMANDOS["lado"])
            COMANDOS["lado"] = None
            falhas_sem_match = 0
            log("Lado definido pelo botao: %s embaixo" % ("pretas" if inv else "brancas"))
            analisador.solicitar(jogo, "Lado atualizado.")

        if COMANDOS["hwnd"] is not None:
            hw = COMANDOS["hwnd"]
            COMANDOS["hwnd"] = None
            tab_tela = None
            falhas_tab_tela = 0
            tab_tela_fixa = None
            falhas_tab_fixa = 0
            regiao = None
            captura_anterior = None
            S["regiao"] = None
            S["fen_lido"] = None
            S["nota"] = None
            if dest:
                dest.acordar()
            if hw == 0:
                S["hwnd_alvo"] = None
                S["janela_titulo"] = None
                auto_buscar_janela = False
            else:
                S["hwnd_alvo"] = hw
                auto_buscar_janela = False
                S["janela_titulo"] = None
                for j in captura_janela.listar_janelas():
                    if j["hwnd"] == hw:
                        S["janela_titulo"] = j["titulo"]
                        break
            log("Janela alvo: %s" % (S["janela_titulo"] or "tela inteira"))

        # Se o programa iniciou antes do Roblox abrir, tenta reconectar automaticamente a cada 2s
        if S["hwnd_alvo"] is None and auto_buscar_janela and (agora - ultima_busca_win) >= 2.0:
            ultima_busca_win = agora
            if _tentar_achar_roblox_janela():
                tab_tela_fixa = None
                tab_tela = None
                falhas_tab_tela = 0
                regiao = None

        extra_cap = ""
        if S["hwnd_alvo"]:
            hw = S["hwnd_alvo"]
            rect = captura_janela.rect_bruto(hw)
            if rect is None:
                S["captura"] = None
                S["hwnd_alvo"] = None
                S["janela_titulo"] = None
                auto_buscar_janela = True
                S["status"] = "Janela selecionada foi fechada: buscando Roblox / tela inteira…"
                time.sleep(0.2)
                continue
            reg_t = (tab_tela[0], tab_tela[1], tab_tela[2], tab_tela[2]) if tab_tela else rect
            pts = captura_janela.pontos_descobertos(hw, *reg_t)
            descoberta = (pts >= 5)
            # Histerese evita troca frenetica entre PrintWindow e tela direta a cada 1s
            if captura_anterior == "tela (direta)" and pts >= 4 and (agora - ultima_troca_cap) < 0.8:
                ordem = ["tela", "janela"]
            elif captura_anterior == "PrintWindow" and pts < 6 and (agora - ultima_troca_cap) < 0.8:
                ordem = ["janela", "tela"] if pts >= 4 else ["janela"]
            elif descoberta:
                ordem = ["tela", "janela"]
            elif pts >= 4:
                ordem = ["janela", "tela"]
            else:
                ordem = ["janela"]
            pode_buscar = (agora - ultima_busca) >= 0.25
            buscou = False
            img_win = info_win = metodo = None
            tx_ach = ty_ach = tl_ach = 0
            msg_erro = None
            for m in ordem:
                try:
                    if m == "tela":
                        im, inf = img_por_tela(hw)
                    else:
                        im, inf = captura_janela.capturar_janela(hw)
                except Exception as err:
                    msg_erro = "%s: %s" % (m, err)
                    continue
                if im is None:
                    msg_erro = str(inf)
                    continue
                if float(im[::16, ::16].mean()) < 2.0:
                    msg_erro = "imagem preta via %s" % m
                    continue
                wx0, wy0, ww, wh = inf
                ok = False
                if tab_tela is not None:
                    tx0, ty0, tl0 = tab_tela[0] - wx0, tab_tela[1] - wy0, tab_tela[2]
                    if tx0 >= 0 and ty0 >= 0 and tx0 + tl0 <= ww and ty0 + tl0 <= wh:
                        if visao_v4.tabuleiro_ok_v4(im[ty0:ty0 + tl0, tx0:tx0 + tl0]):
                            ok = True
                            falhas_tab_tela = 0
                            tx_ach, ty_ach, tl_ach = tx0, ty0, tl0
                        else:
                            falhas_tab_tela += 1
                    else:
                        falhas_tab_tela += 1
                if not ok and (tab_tela is None or falhas_tab_tela >= 3) and (pode_buscar or captura_anterior is None):
                    buscou = True
                    ach = visao_v4.achar_tabuleiro_v4(im)
                    if ach:
                        tab_tela = (wx0 + ach[0], wy0 + ach[1], ach[2])
                        falhas_tab_tela = 0
                        tx_ach, ty_ach, tl_ach = ach
                        ok = True
                        log("Tabuleiro encontrado via %s: x=%d y=%d lado=%d" % (m, ach[0], ach[1], ach[2]))
                if ok:
                    img_win, info_win, metodo = im, inf, m
                    break
            if buscou:
                ultima_busca = time.time()
            if img_win is None:
                falhas_sem_match = 0
                frames_estaveis = 0
                ultimo_lance_cand = None
                S["captura"] = None
                if msg_erro:
                    S["status"] = "Janela '%s': %s" % (S["janela_titulo"] or "alvo", msg_erro)
                else:
                    S["status"] = "Janela '%s' capturada (aguardando tabuleiro…)" % (S["janela_titulo"] or "alvo")
                time.sleep(0.05)
                continue
            wx, wy, ww, wh = info_win
            raw = img_win[ty_ach:ty_ach + tl_ach, tx_ach:tx_ach + tl_ach]
            nova = {"left": wx + tx_ach, "top": wy + ty_ach, "width": tl_ach, "height": tl_ach}
            if nova != regiao:
                regiao = nova
                S["regiao"] = nova
                if dest:
                    dest.atualizar_regiao(regiao)
            S["captura"] = "tela (direta)" if metodo == "tela" else "PrintWindow"
            if metodo == "janela" and not descoberta:
                extra_cap = " · Roblox coberto, lendo via PrintWindow"
        else:
            # Modo Tela inteira: tenta regiao auto-alinhada, senao config.json e busca automatica na tela
            raw = None
            cand_reg = tab_tela_fixa or cfg
            try:
                raw_try = np.ascontiguousarray(np.array(sct.grab(cand_reg))[:, :, :3])
                if visao_v4.tabuleiro_ok_v4(raw_try):
                    raw = raw_try
                    falhas_tab_fixa = 0
                    regiao = dict(cand_reg)
                else:
                    falhas_tab_fixa += 1
            except Exception:
                falhas_tab_fixa += 1

            if raw is None and (tab_tela_fixa is None or falhas_tab_fixa >= 2) and (agora - ultima_busca_fixa) >= 0.35:
                ultima_busca_fixa = agora
                mon_all = sct.monitors[0]
                ml, mt = int(mon_all["left"]), int(mon_all["top"])
                mr, mb = ml + int(mon_all["width"]), mt + int(mon_all["height"])
                pad = 150
                rx0 = max(ml, int(cfg["left"]) - pad)
                ry0 = max(mt, int(cfg["top"]) - pad)
                rx1 = min(mr, int(cfg["left"]) + int(cfg["width"]) + pad)
                ry1 = min(mb, int(cfg["top"]) + int(cfg["height"]) + pad)
                ach = None
                if rx1 - rx0 >= 200 and ry1 - ry0 >= 200:
                    roi = np.ascontiguousarray(np.array(sct.grab({"left": rx0, "top": ry0, "width": rx1 - rx0, "height": ry1 - ry0}))[:, :, :3])
                    a_roi = visao_v4.achar_tabuleiro_v4(roi)
                    if a_roi:
                        ach = (rx0 + a_roi[0], ry0 + a_roi[1], a_roi[2])
                if ach is None:
                    mon_p = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                    tela_im = np.ascontiguousarray(np.array(sct.grab(mon_p))[:, :, :3])
                    a_tela = visao_v4.achar_tabuleiro_v4(tela_im)
                    if a_tela:
                        ach = (int(mon_p["left"]) + a_tela[0], int(mon_p["top"]) + a_tela[1], a_tela[2])
                if ach:
                    tab_tela_fixa = {"left": ach[0], "top": ach[1], "width": ach[2], "height": ach[2]}
                    falhas_tab_fixa = 0
                    regiao = dict(tab_tela_fixa)
                    raw = np.ascontiguousarray(np.array(sct.grab(regiao))[:, :, :3])
                    log("Tabuleiro localizado na tela: x=%d y=%d lado=%d" % (ach[0], ach[1], ach[2]))

            if raw is None:
                S["status"] = "Procurando tabuleiro na tela…"
                time.sleep(0.05)
                continue

            S["regiao"] = regiao
            S["captura"] = "tela inteira (auto)" if tab_tela_fixa else "tela inteira (config)"
            if dest:
                dest.atualizar_regiao(regiao)

        if S["captura"] != captura_anterior:
            captura_anterior = S["captura"]
            ultima_troca_cap = agora
            log("Captura agora: %s" % S["captura"])

        if dest:
            if S["dest"] and regiao:
                vivo = dest.th is not None and dest.th.is_alive()
                if (not dest.ativo or not vivo) and agora - dest_ultima_tentativa > 1.0:
                    dest_ultima_tentativa = agora
                    if dest.th is not None and not vivo and dest.ativo:
                        log("Destaque parou sozinho (%s); religando" % S.get("dest_info"))
                    if vivo:
                        dest.desligar()
                        dest.th.join(0.5)
                    dest.ativo = False
                    dest.ligar(regiao)
            elif not S["dest"] and dest.ativo:
                dest.desligar()

        S["frames"] += 1
        dest_geo_ativa = S.get("dest_geometria") if (S["captura"] and "PrintWindow" not in S["captura"]) else None
        grade, ocluidas, xeques, transitorio, marcadas = visao_v4.ler_casas_v4(raw, modelos_v4, lim, dest_geo=dest_geo_ativa)
        if inv is not None:
            S["ocluidas"] = [chess.square_name(chess.square(c if not inv else 7 - c, 7 - r if inv else r)) for r, c in ocluidas]
        if agora - IMG["t"] > 0.45:
            IMG["t"] = agora
            jpg = montar_debug(raw, grade, ocluidas)
            if jpg:
                IMG["jpg"] = jpg

        if len(ocluidas) >= 6:
            frames_estaveis = 0
            frames_nova_partida = 0
            ultimo_fen_frame = None
            if S["sinc"] and len(ocluidas) >= 8:
                S["sinc"] = False
                if dest:
                    dest.acordar()
            S["status"] = "Tabuleiro parcialmente coberto (%d casas ocluídas)…" % len(ocluidas)
            continue

        ignorar_transit = False
        if transitorio:
            if transit_ini is None:
                transit_ini = agora
            if agora - transit_ini < 0.7:
                frames_estaveis = 0
                frames_nova_partida = 0
                ultimo_fen_frame = None
                continue
            ignorar_transit = True
            if not transit_avisado:
                transit_avisado = True
                log("Leitura 'transitoria' prolongada: ignorando o filtro de transicao")
        else:
            transit_ini = None
            transit_avisado = False

        if inv is None:
            if transitorio and not ignorar_transit:
                continue
            lado_det = meio.lado(grade) if meio else None
            cands_inv = [lado_det] if lado_det is not None else [False, True]
            sincronizou_ini = False
            for inv_cand in cands_inv:
                fen_ini = visao_v4.fen_de_grade(grade, bool(inv_cand))
                S["fen_lido"] = fen_ini
                xqs_ini = _xeques_sq(xeques, bool(inv_cand))
                mrq_ini = _xeques_sq(marcadas, bool(inv_cand))
                if _parece_inicial(grade, ocluidas, bool(inv_cand), fen_ini):
                    inv = S["inv"] = bool(inv_cand)
                    jogo = chess.Board()
                    forcar_limpo_prox = False
                    S["sinc"] = True
                    S["nota"] = round(float(rastreador_v4._pontuar_tabuleiro(jogo, grade, ocluidas, bool(inv))), 3)
                    CACHE.clear()
                    ultimo_fen_frame = fen_ini
                    log("Lado detectado (inicial): %s embaixo" % ("pretas" if inv else "brancas"))
                    analisador.solicitar(jogo, "Partida nova.")
                    inicial_publicado = True
                    turno_incerto = False
                    sincronizou_ini = True
                    break
                ab = rastreador_v4.sincronizar_abertura(
                    grade, ocluidas, bool(inv_cand), chess, xeques_sq=xqs_ini, marcadas_sq=mrq_ini
                )
                if ab:
                    jb, desc, sc_ab = ab
                    inv = S["inv"] = bool(inv_cand)
                    jogo = jb
                    forcar_limpo_prox = False
                    S["sinc"] = True
                    S["nota"] = round(float(sc_ab), 3)
                    CACHE.clear()
                    ultimo_fen_frame = fen_ini
                    log("Lado detectado (abertura): %s embaixo · %s" % ("pretas" if inv else "brancas", desc))
                    analisador.solicitar(jogo, desc)
                    inicial_publicado = True
                    turno_incerto = False
                    sincronizou_ini = True
                    break
                if meio:
                    res = meio.semear(
                        fen_ini, grade, marcadas, bool(inv_cand), chess,
                        ocluidas=ocluidas, xeques_sq=xqs_ini, forcar_limpo=forcar_limpo_prox
                    )
                    if res:
                        sc_ini = rastreador_v4._pontuar_tabuleiro(res[0], grade, ocluidas, bool(inv_cand))
                        S["nota"] = round(float(sc_ini), 3)
                        if sc_ini >= NOTA_MIN_SEMEAR:
                            inv = S["inv"] = bool(inv_cand)
                            jogo, nota_txt = res
                            forcar_limpo_prox = False
                            CACHE.clear()
                            S["sinc"] = True
                            ultimo_fen_frame = fen_ini
                            log("Lado detectado: %s embaixo" % ("pretas" if inv else "brancas"))
                            log("Entrada no meio da partida: %s" % jogo.fen())
                            analisador.solicitar(jogo, nota_txt)
                            inicial_publicado = True
                            turno_incerto = (meio.vez_brancas(grade, marcadas) is None and not xqs_ini)
                            sincronizou_ini = True
                            break
            if not sincronizou_ini:
                if meio:
                    S["status"] = "Tabuleiro detectado, sincronizando com a partida…"
                    if agora - ultima_semente_log > 5.0:
                        ultima_semente_log = agora
                        log("Aguardando sincronia inicial. FEN lido: %s" % (S["fen_lido"] or "-"))
                    continue
                inv = S["inv"] = bool(cands_inv[0])

        fen_lido_chk = visao_v4.fen_de_grade(grade, bool(inv))
        S["fen_lido"] = fen_lido_chk
        quadro_estavel = (fen_lido_chk == ultimo_fen_frame)
        ultimo_fen_frame = fen_lido_chk

        if jogo.board_fen() != chess.STARTING_BOARD_FEN and _parece_inicial(grade, ocluidas, bool(inv), fen_lido_chk):
            sc_ini_chk = rastreador_v4._pontuar_tabuleiro(chess.Board(), grade, ocluidas, bool(inv))
            sc_atual_chk = rastreador_v4._pontuar_tabuleiro(jogo, grade, ocluidas, bool(inv))
            if sc_ini_chk >= sc_atual_chk + 0.08:
                frames_nova_partida += 1
            else:
                frames_nova_partida = 0
            if frames_nova_partida >= 3:
                jogo = chess.Board()
                CACHE.clear()
                falhas_sem_match = 0
                sem_match_desde = None
                cand_semear = None
                cand_semear_n = 0
                frames_estaveis = 0
                ultimo_lance_cand = None
                frames_nova_partida = 0
                turno_incerto = False
                forcar_limpo_prox = False
                S["sinc"] = True
                log("Nova partida detectada pela posicao inicial (sc_ini=%.2f > sc_atual=%.2f)" % (sc_ini_chk, sc_atual_chk))
                analisador.solicitar(jogo, "Nova partida detectada.")
                continue
        else:
            frames_nova_partida = 0

        xqs_atual = _xeques_sq(xeques, bool(inv))
        mrq_atual = _xeques_sq(marcadas, bool(inv))
        tipo, dados, nota = rastreador_v4.reconciliar_lance(
            jogo, grade, ocluidas, bool(inv), chess, xeques_sq=xqs_atual, marcadas_sq=mrq_atual
        )
        S["nota"] = round(float(nota), 3)
        if tipo == "nenhum" and (turno_incerto or falhas_sem_match >= 2 or (xqs_atual and not jogo.is_check())):
            jogo_alt = jogo.copy()
            jogo_alt.turn = not jogo_alt.turn
            t2, d2, c2 = rastreador_v4.reconciliar_lance(
                jogo_alt, grade, ocluidas, bool(inv), chess, xeques_sq=xqs_atual, marcadas_sq=mrq_atual
            )
            if t2 in ("lance", "duplo"):
                jogo = jogo_alt
                tipo, dados, nota = t2, d2, c2
                turno_incerto = False

        if tipo in ("lance", "duplo", "desfazer"):
            falhas_sem_match = 0
            sem_match_desde = None
            cand_semear = None
            cand_semear_n = 0
            turno_incerto = False
            chave = "%s:%s" % (tipo, dados)
            if chave == ultimo_lance_cand:
                frames_estaveis += 1
            else:
                ultimo_lance_cand = chave
                frames_estaveis = 1

            if tipo == "desfazer":
                precisa = 3
                pode_executar = (len(ocluidas) == 0 and not transitorio and quadro_estavel)
            elif tipo == "duplo":
                precisa = 2
                pode_executar = (quadro_estavel or nota >= 0.93)
            else:
                if nota >= 0.94 and len(ocluidas) == 0 and not transitorio and quadro_estavel:
                    precisa = 1
                elif nota < 0.84 or len(ocluidas) > 0:
                    precisa = 3
                else:
                    precisa = 2
                pode_executar = True

            if frames_estaveis >= precisa and pode_executar:
                if tipo == "lance":
                    try:
                        log("Lance lido: %s (nota %.2f)" % (jogo.san(dados), nota))
                    except Exception:
                        pass
                    jogo.push(dados)
                elif tipo == "duplo":
                    log("%d lances rapidos lidos de uma vez (nota %.2f)" % (len(dados), nota))
                    for m in dados:
                        jogo.push(m)
                else:
                    qtd_u = int(dados)
                    for _ in range(min(qtd_u, len(jogo.move_stack))):
                        jogo.pop()
                    log("Movimento desfeito detectado (%d meio-lance(s); nota %.2f)" % (qtd_u, nota))
                frames_estaveis = 0
                ultimo_lance_cand = None
                inicial_publicado = True
                S["sinc"] = True
                analisador.solicitar(jogo, "Lendo %s (v%s)%s" % (S["janela_titulo"] or "tela", VERSAO, extra_cap))
        elif tipo == "igual":
            falhas_sem_match = 0
            sem_match_desde = None
            cand_semear = None
            cand_semear_n = 0
            frames_estaveis = 0
            ultimo_lance_cand = None
            if not S["sinc"]:
                log("Sincronizado com a partida (nota %.2f)" % nota)
                if dest:
                    dest.acordar()
            S["sinc"] = True
            if not inicial_publicado or (not S.get("melhor") and not jogo.is_game_over()):
                analisador.solicitar(jogo, "Estável v%s · %s" % (VERSAO, S["janela_titulo"] or "Tela inteira"))
                inicial_publicado = True
            else:
                extra = " · %d casa(s) ocluída(s)" % len(ocluidas) if ocluidas else ""
                S["status"] = "Estável v%s · %s%s%s" % (VERSAO, S["janela_titulo"] or "Tela inteira", extra, extra_cap)
        else:
            falhas_sem_match += 1
            if sem_match_desde is None:
                sem_match_desde = agora
            sem_match_t = agora - sem_match_desde
            if sem_match_t >= 1.2 and S["sinc"]:
                S["sinc"] = False
                if dest:
                    dest.acordar()
                log("Perdeu a sincronia (nota %.2f, %d ocluidas); destaque oculto ate resincronizar" % (nota, len(ocluidas)))

            if sem_match_t >= 4.5 and (agora - ultimo_watchdog) >= 4.5:
                ultimo_watchdog = agora
                _executar_releitura("Watchdog v4.8: leitura sem sincronia ha %.1fs; re-enquadrando tabuleiro automaticamente" % sem_match_t)
                continue

            if (not S["sinc"] or sem_match_t >= 1.0) and meio:
                lado_lido = meio.lado(grade)
                if lado_lido is not None and inv != lado_lido:
                    if not S["sinc"] and sem_match_t >= 1.2 and len(ocluidas) <= 2 and not transitorio and quadro_estavel:
                        fen_alt = visao_v4.fen_de_grade(grade, bool(lado_lido))
                        if meio.girada(fen_lido_chk) or not meio.girada(fen_alt):
                            inv = S["inv"] = bool(lado_lido)
                            log("Lado corrigido: %s embaixo" % ("pretas" if inv else "brancas"))
                            fen_lido_chk = fen_alt
                            xqs_atual = _xeques_sq(xeques, bool(inv))
                            mrq_atual = _xeques_sq(marcadas, bool(inv))
                res_semear = None
                sc_semear = -999.0
                ab_rs = rastreador_v4.sincronizar_abertura(
                    grade, ocluidas, bool(inv), chess, xeques_sq=xqs_atual, marcadas_sq=mrq_atual
                )
                if ab_rs:
                    res_semear = (ab_rs[0], ab_rs[1])
                    sc_semear = ab_rs[2]
                else:
                    usar_limpo = forcar_limpo_prox or (sem_match_t >= 2.0)
                    res_semear = meio.semear(
                        fen_lido_chk, grade, marcadas, bool(inv), chess,
                        jogo_ant=None if usar_limpo else jogo,
                        ocluidas=ocluidas, xeques_sq=xqs_atual, forcar_limpo=usar_limpo
                    )
                    if res_semear:
                        sc_semear = rastreador_v4._pontuar_tabuleiro(res_semear[0], grade, ocluidas, bool(inv))
                nota_min = 0.74 if not inicial_publicado else 0.78
                if res_semear and sc_semear >= nota_min:
                    jb, nota_txt = res_semear
                    epd_cand = jb.board_fen()
                    if epd_cand == cand_semear:
                        cand_semear_n += 1
                    else:
                        cand_semear = epd_cand
                        cand_semear_n = 1
                    if not inicial_publicado or sc_semear >= 0.86 or (cand_semear_n >= 2 and quadro_estavel):
                        jogo = jb
                        falhas_sem_match = 0
                        sem_match_desde = None
                        cand_semear = None
                        cand_semear_n = 0
                        frames_estaveis = 0
                        ultimo_lance_cand = None
                        forcar_limpo_prox = False
                        turno_incerto = (meio.vez_brancas(grade, marcadas) is None and not xqs_atual)
                        CACHE.clear()
                        S["sinc"] = True
                        log("Ressincronizou (nota %.2f): %s" % (sc_semear, nota_txt))
                        analisador.solicitar(jogo, nota_txt)
                        inicial_publicado = True
                else:
                    cand_semear = None
                    cand_semear_n = 0
                    if agora - ultima_semente_log > 5.0:
                        ultima_semente_log = agora
                        log("Nao consegui sincronizar (nota %.2f, %d ocluidas). FEN lido: %s" % (nota, len(ocluidas), fen_lido_chk))
                    if not S["sinc"]:
                        S["status"] = "Sem sincronia com a partida (clique em 'Reler tabuleiro atual' ou veja Diagnóstico)%s" % extra_cap
                        if agora - ultima_falha_img > 30.0:
                            ultima_falha_img = agora
                            try:
                                if IMG["jpg"]:
                                    with open(FALHA_JPG, "wb") as f:
                                        f.write(IMG["jpg"])
                            except Exception:
                                pass


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception:
        log("ERRO FATAL:\n" + traceback.format_exc())
        traceback.print_exc()
        print("\nO programa parou por um erro. Os detalhes estao em log.txt (mesma pasta).")
