"""xadrez_ao_vivo.py v4.2 - Orquestrador Completo com:
- DPI Awareness (_dpi) para alinhamento exato do destaque no Windows 10/11;
- Analise imediata na posicao inicial, apos reset e ao trocar de lado;
- Captura isolada de janela (captura_janela.py) + Visao HOG (visao_v4.py) + Rastreador Bayesiano;
- Entrada no meio da partida (meio_de_partida.py) e pre-analise em segundo plano (pre_analise.py).
"""

import ctypes
import json
import os
import time
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import chess
import chess.engine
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

DIR = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(DIR, "config.json")
TPL = os.path.join(DIR, "modelos.npz")
OPC = os.path.join(DIR, "opcoes.json")
PORT = 8765
TEMPO = 0.25

S = {
    "versao": "4.2",
    "status": "Iniciando Xadrez ao Vivo v4.2…",
    "fen": chess.STARTING_FEN,
    "sans": [],
    "cur": 0,
    "total": 0,
    "inv": None,
    "dest": False,
    "elo": None,
    "elo_min": 1320,
    "elo_max": 3190,
    "premove": True,
    "pre": None,
    "motor_ok": True,
    "ocluidas": [],
    "hwnd_alvo": None,
    "janela_titulo": None,
}

COMANDOS = {"hwnd": None, "lado": None, "reset": False, "elo": None, "dest": None}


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


def analisar_e_publicar(motor, jogo: chess.Board, pre_mod, status_txt: str):
    k = jogo.epd()
    if k in ANDAMENTO:
        ANDAMENTO[k].wait(2.0)
    a = CACHE.get(k)
    if a is None:
        a = calcular(motor, jogo)
        if a is not None:
            CACHE[k] = a
    if a:
        S.update(
            fen=jogo.fen(),
            melhor=a["uci"],
            melhor_san=a["san"],
            cp=a["cp"],
            pv=a["pv"],
            pre=a.get("pre"),
            status=status_txt,
        )
        if pre_mod:
            pre_mod.alvo(jogo, a)
    else:
        S.update(fen=jogo.fen(), melhor=None, melhor_san=None, pv=[], pre=None, status="Fim da partida.")


def main():
    _dpi()
    cfg, modelos_v4, lim = carregar_recursos()
    sf_path = achar_stockfish()
    motor = chess.engine.SimpleEngine.popen_uci(sf_path, timeout=6)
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

    pre_mod = None
    if pre_analise:
        try:
            pre_mod = pre_analise.Pre(sf_path, chess, CACHE, S, TEMPO, calcular, ANDAMENTO)
        except Exception:
            pre_mod = None

    hwnd_auto = captura_janela.achar_janela_por_titulo("Roblox")
    if hwnd_auto:
        S["hwnd_alvo"] = hwnd_auto
        for j in captura_janela.listar_janelas():
            if j["hwnd"] == hwnd_auto:
                S["janela_titulo"] = j["titulo"]
                break

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/estado":
                body = json.dumps(S).encode("utf-8")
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
            elif u.path == "/reset":
                COMANDOS["reset"] = True
                body = b"ok"
                ctype = "text/plain"
            else:
                body = open(os.path.join(DIR, "painel.html"), "rb").read()
                ctype = "text/html; charset=utf-8"
            self.send_response(200)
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

    # Analisa a posicao inicial imediatamente para o painel nao abrir vazio
    analisar_e_publicar(motor, jogo, pre_mod, "Aguardando tabuleiro…")

    sct = mss.mss()
    frames_estaveis = 0
    ultimo_lance_cand = None
    falhas_sem_match = 0
    tab_na_janela = None
    inicial_publicado = False

    while True:
        time.sleep(0.03)
        if COMANDOS["reset"]:
            COMANDOS["reset"] = False
            jogo = chess.Board()
            CACHE.clear()
            falhas_sem_match = 0
            frames_estaveis = 0
            ultimo_lance_cand = None
            inicial_publicado = False
            analisar_e_publicar(motor, jogo, pre_mod, "Partida zerada.")

        if COMANDOS["elo"] is not None:
            e = max(S["elo_min"], min(S["elo_max"], COMANDOS["elo"]))
            COMANDOS["elo"] = None
            if e != S["elo"] and aplicar_elo(motor, e):
                S["elo"] = e
                CACHE.clear()
                salvar_opcoes(elo=e)
                analisar_e_publicar(motor, jogo, pre_mod, S["status"])

        if COMANDOS["dest"] is not None:
            S["dest"] = bool(COMANDOS["dest"]) and dest is not None
            COMANDOS["dest"] = None
            salvar_opcoes(destaque=S["dest"])

        if dest:
            if S["dest"] and regiao and not dest.ativo:
                if dest.th is not None and dest.th.is_alive():
                    dest.th.join(0.3)
                dest.ligar(regiao)
            elif not S["dest"] and dest.ativo:
                dest.desligar()

        if COMANDOS["lado"] is not None:
            inv = S["inv"] = bool(COMANDOS["lado"])
            COMANDOS["lado"] = None
            falhas_sem_match = 0
            analisar_e_publicar(motor, jogo, pre_mod, "Lado atualizado.")

        if COMANDOS["hwnd"] is not None:
            hw = COMANDOS["hwnd"]
            COMANDOS["hwnd"] = None
            tab_na_janela = None
            if hw == 0:
                S["hwnd_alvo"] = None
                S["janela_titulo"] = None
            else:
                S["hwnd_alvo"] = hw
                S["janela_titulo"] = None
                for j in captura_janela.listar_janelas():
                    if j["hwnd"] == hw:
                        S["janela_titulo"] = j["titulo"]
                        break

        if S["hwnd_alvo"]:
            img_win, info_win = captura_janela.capturar_janela(S["hwnd_alvo"])
            if img_win is None:
                S["status"] = "Janela isolada: %s" % info_win
                continue
            wx, wy, ww, wh = info_win
            if tab_na_janela is None or not visao_v4.tabuleiro_ok_v4(
                img_win[tab_na_janela[1]:tab_na_janela[1] + tab_na_janela[2], tab_na_janela[0]:tab_na_janela[0] + tab_na_janela[2]]
            ):
                ach = visao_v4.achar_tabuleiro_v4(img_win)
                if not ach:
                    S["status"] = "Janela '%s' capturada (aguardando tabuleiro…)" % (S["janela_titulo"] or "alvo")
                    continue
                tab_na_janela = ach
            tx, ty, tl = tab_na_janela
            raw = img_win[ty:ty + tl, tx:tx + tl]
            nova = {"left": wx + tx, "top": wy + ty, "width": tl, "height": tl}
            if nova != regiao:
                regiao = nova
                if dest:
                    dest.atualizar_regiao(regiao)
        else:
            regiao = {"left": cfg["left"], "top": cfg["top"], "width": cfg["width"], "height": cfg["height"]}
            if dest:
                dest.atualizar_regiao(regiao)
            raw = np.ascontiguousarray(np.array(sct.grab(cfg))[:, :, :3])
            if not visao_v4.tabuleiro_ok_v4(raw):
                S["status"] = "Procurando tabuleiro na tela…"
                continue

        grade, ocluidas, xeques, transitorio, marcadas = visao_v4.ler_casas_v4(raw, modelos_v4, lim)
        if inv is not None:
            S["ocluidas"] = [chess.square_name(chess.square(c if not inv else 7 - c, 7 - r if not inv else r)) for r, c in ocluidas]

        if transitorio:
            frames_estaveis = 0
            continue

        if inv is None:
            inv = False if not meio else (meio.lado(grade) or False)
            S["inv"] = inv
            analisar_e_publicar(motor, jogo, pre_mod, "Tabuleiro detectado (v4.2).")
            inicial_publicado = True

        tipo, dados, confianca = rastreador_v4.reconciliar_lance(jogo, grade, ocluidas, bool(inv), chess)
        if tipo in ("lance", "duplo"):
            falhas_sem_match = 0
            chave = str(dados)
            if chave == ultimo_lance_cand:
                frames_estaveis += 1
            else:
                ultimo_lance_cand = chave
                frames_estaveis = 1

            if frames_estaveis >= 2:
                if tipo == "lance":
                    jogo.push(dados)
                else:
                    for m in dados:
                        jogo.push(m)
                frames_estaveis = 0
                ultimo_lance_cand = None
                inicial_publicado = True
                analisar_e_publicar(motor, jogo, pre_mod, "Lendo %s (v4.2)" % (S["janela_titulo"] or "tela"))
        elif tipo == "igual":
            falhas_sem_match = 0
            if not inicial_publicado or not S.get("melhor"):
                analisar_e_publicar(motor, jogo, pre_mod, "Estável v4.2 · %s" % (S["janela_titulo"] or "Tela inteira"))
                inicial_publicado = True
            else:
                extra = " · %d casa(s) ocluída(s)" % len(ocluidas) if ocluidas else ""
                S["status"] = "Estável v4.2 · %s%s" % (S["janela_titulo"] or "Tela inteira", extra)
        else:
            falhas_sem_match += 1
            if falhas_sem_match >= 4 and meio:
                fen_lido = visao_v4.fen_de_grade(grade, bool(inv))
                res_semear = meio.semear(
                    fen_lido,
                    [[(c[0], c[1]) if c else None for c in lin] for lin in grade],
                    marcadas,
                    bool(inv),
                    chess,
                )
                if res_semear:
                    jogo, nota = res_semear
                    falhas_sem_match = 0
                    CACHE.clear()
                    analisar_e_publicar(motor, jogo, pre_mod, nota)


if __name__ == "__main__":
    main()
