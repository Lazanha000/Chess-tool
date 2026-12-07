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
            m, t = max(3, int(s * .11)), max(3, int(round(s * .08)))
            a = img[y0 + m:y0 + m + t, x1 - m - t:x1 - m].reshape(-1, 3)
            b = img[y1 - m - t:y1 - m, x0 + m:x0 + m + t].reshape(-1, 3)
            azul, verde, verm = np.concatenate([a, b]).mean(0)[:3]
            if azul > verde + 12 or (verde > azul + 26 and verm > azul + 22):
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


def _fen_de_pecas(g):
    fen = []
    for lin in g:
        s, vazio = "", 0
        for x in lin:
            if x:
                s += (str(vazio) if vazio else "") + x[0]
                vazio = 0
            else:
                vazio += 1
        fen.append(s + (str(vazio) if vazio else ""))
    return "/".join(fen)


def reparar_fen(casas, inv):
    """Tenta corrigir erros tipicos de leitura (rei duplicado, peao na 1a/8a
    fileira, mais de 8 peoes) removendo as pecas de MENOR confianca.
    Retorna (fen_do_tabuleiro, lista_de_correcoes) ou None se nao mexeu em nada."""
    g = [[None] * 8 for _ in range(8)]
    for r in range(8):
        for c in range(8):
            x = casas[r][c]
            if x:
                t, branca, conf = x[0], x[1], (x[2] if len(x) > 2 else 0.5)
                g[7 - r if inv else r][7 - c if inv else c] = ((t.upper() if branca else t), conf)
    corr = []

    def remover(i, j, motivo):
        corr.append("%s em %s%d" % (motivo, "abcdefgh"[j], 8 - i))
        g[i][j] = None

    for i in (0, 7):
        for j in range(8):
            if g[i][j] and g[i][j][0] in "Pp":
                remover(i, j, "peao impossivel")
    for simb, nome, maximo in (
        ("K", "rei branco extra", 1),
        ("k", "rei preto extra", 1),
        ("P", "peao branco extra", 8),
        ("p", "peao preto extra", 8),
    ):
        pos = [(i, j) for i in range(8) for j in range(8) if g[i][j] and g[i][j][0] == simb]
        if len(pos) > maximo:
            pos.sort(key=lambda ij: g[ij[0]][ij[1]][1])
            for i, j in pos[:len(pos) - maximo]:
                remover(i, j, nome)
    if not corr:
        return None
    return _fen_de_pecas(g), corr


def _herdar_de_anterior(f_lido, jogo_ant, ocluidas, inv=False):
    if jogo_ant is None:
        return None
    t = _tabuleiro(f_lido)
    mudou = []
    mapa = jogo_ant.piece_map()
    inv_map = {sq: pc.symbol() for sq, pc in mapa.items()}
    tem_K = any(t[r][c] == "K" for r in range(8) for c in range(8))
    tem_k = any(t[r][c] == "k" for r in range(8) for c in range(8))
    if ocluidas:
        for r in range(8):
            for c in range(8):
                sq_idx = (7 - r) * 8 + c
                img_rc = (7 - r, 7 - c) if inv else (r, c)
                if not t[r][c] and sq_idx in inv_map and img_rc in ocluidas:
                    t[r][c] = inv_map[sq_idx]
                    mudou.append("ocl")
    if not tem_K:
        sqk = jogo_ant.king(True)
        if sqk is not None:
            r, c = 7 - (sqk // 8), sqk % 8
            if not t[r][c] or t[r][c] in "Qq":
                t[r][c] = "K"
                mudou.append("K")
    if not tem_k:
        sqk = jogo_ant.king(False)
        if sqk is not None:
            r, c = 7 - (sqk // 8), sqk % 8
            if not t[r][c] or t[r][c] in "Qq":
                t[r][c] = "k"
                mudou.append("k")
    if not mudou:
        return None
    fen = []
    for lin in t:
        s, vazio = "", 0
        for x in lin:
            if x:
                s += (str(vazio) if vazio else "") + x
                vazio = 0
            else:
                vazio += 1
        fen.append(s + (str(vazio) if vazio else ""))
    return "/".join(fen)


def _muralha_inicial_corrompida(f_lido):
    """Impede semear posicao inicial falsa (ex: rnkq1bn1/pppppppp/8/8/8/8/PPPPPPPP/RNB2KNR)
    apenas quando nenhum peao saiu e o meio esta completamente vazio."""
    t = _tabuleiro(f_lido)
    meio_vazios = sum(1 for r in range(2, 6) for c in range(8) if t[r][c])
    if meio_vazios > 0:
        return False
    pb = sum(1 for c in range(8) if t[1][c] == "p")
    pw = sum(1 for c in range(8) if t[6][c] == "P")
    if pb == 8 and pw == 8:
        if (t[0][0] != "r" or t[0][3] != "q" or t[0][4] != "k" or t[0][7] != "r"
                or t[7][0] != "R" or t[7][3] != "Q" or t[7][4] != "K" or t[7][7] != "R"):
            return True
    return False


def _reparar_rei_ausente(f_lido):
    """Se exatamente um rei faltou na leitura inicial (trocado por Q ou nao lido),
    gera candidatos plausiveis em e1/e8/g1/g8/c1/c8 para validacao por nota."""
    t = _tabuleiro(f_lido)
    tem_K = any(t[r][c] == "K" for r in range(8) for c in range(8))
    tem_k = any(t[r][c] == "k" for r in range(8) for c in range(8))
    if tem_K and tem_k:
        return []
    out = []

    def _com_rei(rei_ch, row_home):
        cands = []
        qs = [(r, c) for r in range(8) for c in range(8) if t[r][c] == ("Q" if rei_ch == "K" else "q")]
        # Prioriza Q na casa inicial do rei ou Q extra
        qs.sort(key=lambda rc: (0 if rc == (row_home, 4) else (1 if rc[0] == row_home else 2)))
        if len(qs) > 1 or (qs and qs[0] == (row_home, 4)):
            t2 = [lin[:] for lin in t]
            t2[qs[0][0]][qs[0][1]] = rei_ch
            cands.append((_fen_de_pecas_str(t2), " [rei %s recuperado de Q]" % rei_ch))
        for col in (4, 6, 2):
            if t[row_home][col] in ("", "Q", "q"):
                t2 = [lin[:] for lin in t]
                t2[row_home][col] = rei_ch
                cands.append((_fen_de_pecas_str(t2), " [rei %s restaurado]" % rei_ch))
                break
        return cands

    if not tem_K and not tem_k:
        return []
    if not tem_K:
        out.extend(_com_rei("K", 7))
    if not tem_k:
        out.extend(_com_rei("k", 0))
    return out


def _fen_de_pecas_str(t):
    fen = []
    for lin in t:
        s, vazio = "", 0
        for x in lin:
            if x:
                s += (str(vazio) if vazio else "") + x
                vazio = 0
            else:
                vazio += 1
        fen.append(s + (str(vazio) if vazio else ""))
    return "/".join(fen)


def _candidatos_rei_duplicado(casas, inv):
    """Quando ha >1 rei na leitura bruta, gera variantes preservando cada rei candidato
    (priorizando casas naturais e1/g1/c1 e e8/g8/c8) em vez de descartar pelo conf bruto."""
    g0 = [[None] * 8 for _ in range(8)]
    for r in range(8):
        for c in range(8):
            x = casas[r][c]
            if x:
                t, branca, conf = x[0], x[1], (x[2] if len(x) > 2 else 0.5)
                g0[7 - r if inv else r][7 - c if inv else c] = ((t.upper() if branca else t), conf)
    for i in (0, 7):
        for j in range(8):
            if g0[i][j] and g0[i][j][0] in "Pp":
                g0[i][j] = None
    ks_w = [(i, j) for i in range(8) for j in range(8) if g0[i][j] and g0[i][j][0] == "K"]
    ks_b = [(i, j) for i in range(8) for j in range(8) if g0[i][j] and g0[i][j][0] == "k"]
    if len(ks_w) <= 1 and len(ks_b) <= 1:
        return []
    if not ks_w or not ks_b:
        return []

    def _ordena(lista, row_home):
        return sorted(
            lista,
            key=lambda ij: (
                0 if ij == (row_home, 4) else (1 if ij[0] == row_home and ij[1] in (6, 2) else (2 if ij[0] == row_home else 3)),
                -g0[ij[0]][ij[1]][1],
            ),
        )

    out = []
    kw_ord = _ordena(ks_w, 7)[:3]
    kb_ord = _ordena(ks_b, 0)[:3]
    for kw in kw_ord:
        for kb in kb_ord:
            g = [lin[:] for lin in g0]
            for i, j in ks_w:
                if (i, j) != kw:
                    g[i][j] = None
            for i, j in ks_b:
                if (i, j) != kb:
                    g[i][j] = None
            out.append((_fen_de_pecas(g), " [reis alinhados nas casas provaveis]"))
    return out


def semear(f, casas, marc, inv, chess, jogo_ant=None, ocluidas=None, xeques_sq=None):
    if f == chess.STARTING_BOARD_FEN:
        return chess.Board(), "Partida nova."
    if girada(f):
        return None
    v = vez_brancas(casas, marc)
    if v is not None:
        ordem, como = [v, not v], "pela marca do último lance"
    else:
        ordem, como = [not inv, inv], "supus que é a sua vez, pois não achei a marca do último lance"
    tentativas = [(f, "")]
    rep = reparar_fen(casas, inv)
    if rep:
        tentativas.append((rep[0], " [reparo na leitura: %s]" % ", ".join(rep[1])))
    for c_fen, c_txt in _candidatos_rei_duplicado(casas, inv):
        tentativas.append((c_fen, c_txt))
    if jogo_ant is not None:
        her = _herdar_de_anterior(rep[0] if rep else f, jogo_ant, ocluidas, inv)
        if her:
            tentativas.append((her, " [recuperado do tabuleiro anterior]"))
    base_fen = rep[0] if rep else f
    for r_fen, r_txt in _reparar_rei_ausente(base_fen):
        tentativas.append((r_fen, r_txt))
    for fen_t, extra in tentativas:
        if _muralha_inicial_corrompida(fen_t):
            continue
        ordem_t = list(ordem)
        if xeques_sq:
            t_chk = _tabuleiro(fen_t)
            for r_x in range(8):
                for c_x in range(8):
                    sq_x = (7 - r_x) * 8 + c_x
                    if sq_x in xeques_sq:
                        if t_chk[r_x][c_x] == "K":
                            ordem_t = [True, False]
                        elif t_chk[r_x][c_x] == "k":
                            ordem_t = [False, True]
        for i, vez in enumerate(ordem_t):
            try:
                b = chess.Board(fen_completo(fen_t, vez))
            except ValueError:
                continue
            if b.is_valid():
                if xeques_sq and b.king(b.turn) in xeques_sq and not b.is_check():
                    continue
                c2 = como
                if i:
                    c2 = "a outra vez deixaria um rei em xeque"
                return b, "Entrou no meio da partida: vez das %s (%s)%s." % ("brancas" if vez else "pretas", c2, extra)
    return None
