"""Abrir o programa no MEIO de uma partida (qualquer posição) e já analisar."""

import numpy as np


def marcadas(img):
    h, w = img.shape[:2]
    ys = np.round(np.linspace(0, h, 9)).astype(int)
    xs = np.round(np.linspace(0, w, 9)).astype(int)
    out = []
    for l in range(8):
        for c in range(8):
            y0, y1, x0, x1 = ys[l], ys[l + 1], xs[c], xs[c + 1]
            s = y1 - y0
            m, t = max(2, int(s * .07)), max(3, int(round(s * .09)))
            a = img[y0 + m:y0 + m + t, x1 - m - t:x1 - m].reshape(-1, 3)
            b = img[y1 - m - t:y1 - m, x0 + m:x0 + m + t].reshape(-1, 3)
            azul, verde = np.concatenate([a, b]).mean(0)[:2]
            if azul > verde + 12:
                out.append((l, c))
    return out if len(out) == 2 else []


def vez_brancas(casas, marc):
    com = [casas[l][c] for l, c in marc if casas[l][c]]
    return (not com[0][1]) if len(com) == 1 else None


def lado(casas):
    br, pr = [], []
    for r in range(8):
        for c in range(8):
            x = casas[r][c]
            if x:
                (br if x[1] else pr).append(r)
    if len(br) < 2 or len(pr) < 2:
        return None
    d = float(np.mean(br) - np.mean(pr))
    return None if abs(d) < .5 else d < 0


def _tabuleiro(f):
    t = []
    for lin in f.split("/"):
        r = []
        for ch in lin:
            r += [""] * int(ch) if ch.isdigit() else [ch]
        t.append(r)
    return t


def fen_completo(f, vez_das_brancas):
    t = _tabuleiro(f)
    roque = ""
    if t[7][4] == "K":
        roque += ("K" if t[7][7] == "R" else "") + ("Q" if t[7][0] == "R" else "")
    if t[0][4] == "k":
        roque += ("k" if t[0][7] == "r" else "") + ("q" if t[0][0] == "r" else "")
    return "%s %s %s - 0 1" % (f, "w" if vez_das_brancas else "b", roque or "-")


def girada(f):
    try:
        t = _tabuleiro(f)
        br = [8 - r for r in range(8) for c in range(8) if t[r][c] == "P"]
        pr = [8 - r for r in range(8) for c in range(8) if t[r][c] == "p"]
        if len(br) < 3 or len(pr) < 3:
            return False
        return float(np.mean(br)) > float(np.mean(pr)) + 1.5
    except Exception:
        return False


def semear(f, casas, marc, inv, chess):
    if f == chess.STARTING_BOARD_FEN:
        return chess.Board(), "Partida nova."
    if girada(f):
        return None
    v = vez_brancas(casas, marc)
    if v is not None:
        ordem, como = [v, not v], "pela marca do último lance"
    else:
        ordem, como = [not inv, inv], "supus que é a sua vez, pois não achei a marca do último lance"
    for i, vez in enumerate(ordem):
        try:
            b = chess.Board(fen_completo(f, vez))
        except ValueError:
            continue
        if b.is_valid():
            if i:
                como = "a outra vez deixaria um rei em xeque"
            return b, "Entrou no meio da partida: vez das %s (%s)." % ("brancas" if vez else "pretas", como)
    return None
