"""xadrez_ao_vivo.py v4.0 - Orquestrador Resiliente com Visao v4 + Rastreador Bayesiano.

Mantem compatibilidade 100% com config.json, modelos.npz, save.json e stockfish_caminho.txt existentes.
"""

import json
import os
import sys
import time
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import chess
import chess.engine
import chess.pgn
import cv2
import mss
import numpy as np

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

DIR = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(DIR, "config.json")
TPL = os.path.join(DIR, "modelos.npz")
PGN = os.path.join(DIR, "partida.pgn")
SAVE = os.path.join(DIR, "save.json")
PORT = 8765
TEMPO = 0.25

S = {
    "versao": "4.0",
    "status": "Iniciando Xadrez ao Vivo v4.0…",
    "fen": chess.STARTING_FEN,
    "sans": [],
    "cur": 0,
    "total": 0,
    "inv": None,
    "dest": False,
    "premove": True,
    "motor_ok": True,
    "leitura_instavel": 0,
    "ocluidas": [],
}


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


def analisar(motor, board: chess.Board):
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
    S["motor_ms"] = int((time.time() - t0) * 1000)
    S["motor_ok"] = True
    return {"uci": mv.uci(), "san": board.san(mv), "cp": cp, "pv": [board.san(m) for m in pv[:4]]}


def main():
    cfg, modelos_v4, lim = carregar_recursos()
    sf_path = achar_stockfish()
    motor = chess.engine.SimpleEngine.popen_uci(sf_path, timeout=6)
    jogo = chess.Board()
    inv = None
    dest = destaque.Destaque(S) if destaque else None

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/estado"):
                body = json.dumps(S).encode("utf-8")
                ctype = "application/json"
            else:
                body = open(os.path.join(DIR, "painel.html"), "rb").read()
                ctype = "text/html; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    sct = mss.mss()
    frames_estaveis = 0
    ultimo_lance_cand = None

    while True:
        time.sleep(0.03)
        raw = np.ascontiguousarray(np.array(sct.grab(cfg))[:, :, :3])
        if not visao_v4.tabuleiro_ok_v4(raw):
            S["status"] = "Procurando tabuleiro…"
            continue

        grade, ocluidas, xeques, transitorio, marcadas = visao_v4.ler_casas_v4(raw, modelos_v4, lim)
        S["ocluidas"] = [chess.square_name(chess.square(c if not inv else 7 - c, 7 - r if not inv else r)) for r, c in ocluidas]

        if transitorio:
            frames_estaveis = 0
            continue

        if inv is None:
            inv = False if not meio else (meio.lado(grade) or False)
            S["inv"] = inv

        tipo, dados, confianca = rastreador_v4.reconciliar_lance(jogo, grade, ocluidas, bool(inv), chess)
        if tipo in ("lance", "duplo"):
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
                a = analisar(motor, jogo)
                S.update(
                    fen=jogo.fen(),
                    melhor=a["uci"] if a else None,
                    melhor_san=a["san"] if a else None,
                    cp=a["cp"] if a else 0,
                    pv=a["pv"] if a else [],
                    status="Acompanhando v4.0 (oclusoes isoladas: %d)" % len(ocluidas),
                )
        elif tipo == "igual":
            S["status"] = "Estavel v4.0" + (" (%d casas ocluidas ignoradas)" % len(ocluidas) if ocluidas else "")


if __name__ == "__main__":
    main()
