"""rastreador_v4.py - Rastreador Incremental Ultra-Rapido v4.7.

v4.7:
- Adiciona sincronizar_abertura() (< 3 ms) testando 0, 1 e 2 lances legais a partir
  da posicao inicial para travar em tempo real logo no primeiro frame.
- Suporta xeques_sq (halo vermelho do Rei) para priorizar lances de xeque.
"""

from __future__ import annotations

LIM_LANCE = 0.72    # nota minima para aceitar um lance
MARGEM = 0.05       # ganho minimo sobre "nada mudou"
LIM_IGUAL = 0.78    # nota minima para considerar "posicao igual"
LIM_DUPLO = 0.80    # nota minima para aceitar dois lances de uma vez
MARGEM_DUPLO = 0.04 # ganho do duplo sobre o melhor lance simples


def _score_casa(obs_pc, esp_pc) -> float:
    if obs_pc == esp_pc:
        return 1.0
    if obs_pc is not None and esp_pc is not None and obs_pc[1] == esp_pc[1]:
        return -0.35
    return -1.8


def _preparar_obs(grade_lida, ocluidas: set, inv: bool):
    obs = [None] * 64
    vis = [False] * 64
    visiveis = 0
    for sq in range(64):
        rk, fl = sq >> 3, sq & 7
        r, c = (rk, 7 - fl) if inv else (7 - rk, fl)
        if (r, c) not in ocluidas:
            vis[sq] = True
            visiveis += 1
            x = grade_lida[r][c]
            obs[sq] = (x[0], x[1]) if x else None
    return obs, vis, visiveis


def _mapa_64(board):
    esp = [None] * 64
    for sq, pc in board.piece_map().items():
        esp[sq] = (pc.symbol().lower(), bool(pc.color))
    return esp


def _pontuar_tabuleiro(board, grade_lida, ocluidas: set, inv: bool) -> float:
    obs, vis, visiveis = _preparar_obs(grade_lida, ocluidas, inv)
    if visiveis < 40:
        return -999.0
    esp = _mapa_64(board)
    soma = 0.0
    for sq in range(64):
        if vis[sq]:
            soma += _score_casa(obs[sq], esp[sq])
    return soma / visiveis


def _soma_apos_lance(board, mv, esp, obs, vis, soma_base):
    if mv.promotion is None and not board.is_castling(mv) and not board.is_en_passant(mv):
        s_from, s_to = mv.from_square, mv.to_square
        s = soma_base
        if vis[s_from]:
            s += _score_casa(obs[s_from], None) - _score_casa(obs[s_from], esp[s_from])
        if vis[s_to]:
            s += _score_casa(obs[s_to], esp[s_from]) - _score_casa(obs[s_to], esp[s_to])
        return s
    board.push(mv)
    esp2 = _mapa_64(board)
    s = 0.0
    for sq in range(64):
        if vis[sq]:
            s += _score_casa(obs[sq], esp2[sq])
    board.pop()
    return s


def reconciliar_lance(jogo, grade_lida, ocluidas: set, inv: bool, chess_mod, xeques_sq: set | None = None):
    """Retorna (tipo, dados, nota). tipo: 'igual' | 'lance' | 'duplo' | 'nenhum'."""
    if len(ocluidas) > 20:
        return "nenhum", None, -1.0

    obs, vis, visiveis = _preparar_obs(grade_lida, ocluidas, inv)
    if visiveis < 40:
        return "nenhum", None, -999.0

    esp0 = _mapa_64(jogo)
    soma0 = 0.0
    for sq in range(64):
        if vis[sq]:
            soma0 += _score_casa(obs[sq], esp0[sq])
    nota_atual = soma0 / visiveis

    lances1 = list(jogo.legal_moves)
    melhor_mv, melhor_sc, melhor_obj = None, -999.0, -999.0
    for mv in lances1:
        sc = _soma_apos_lance(jogo, mv, esp0, obs, vis, soma0) / visiveis
        obj = sc
        if xeques_sq and jogo.gives_check(mv):
            jogo.push(mv)
            if jogo.king(jogo.turn) in xeques_sq:
                obj += 0.06
            jogo.pop()
        if obj > melhor_obj:
            melhor_mv, melhor_sc, melhor_obj = mv, sc, obj

    lim_aceitar = 0.68 if (xeques_sq and not jogo.is_check() and melhor_obj > melhor_sc) else LIM_LANCE
    if melhor_mv is not None and melhor_sc >= lim_aceitar and melhor_obj >= nota_atual + MARGEM:
        return "lance", melhor_mv, melhor_sc

    if nota_atual >= LIM_IGUAL and not (xeques_sq and not jogo.is_check()):
        return "igual", None, nota_atual

    base = max(nota_atual, melhor_sc)
    melhor_2, melhor_2_sc, melhor_2_obj = None, -999.0, -999.0
    for mv1 in lances1:
        soma1 = _soma_apos_lance(jogo, mv1, esp0, obs, vis, soma0)
        jogo.push(mv1)
        esp1 = _mapa_64(jogo)
        for mv2 in list(jogo.legal_moves):
            sc = _soma_apos_lance(jogo, mv2, esp1, obs, vis, soma1) / visiveis
            obj = sc
            if xeques_sq and jogo.gives_check(mv2):
                jogo.push(mv2)
                if jogo.king(jogo.turn) in xeques_sq:
                    obj += 0.06
                jogo.pop()
            if obj > melhor_2_obj:
                melhor_2, melhor_2_sc, melhor_2_obj = [mv1, mv2], sc, obj
        jogo.pop()

    if melhor_2 is not None and melhor_2_sc >= LIM_DUPLO and melhor_2_obj >= base + MARGEM_DUPLO:
        return "duplo", melhor_2, melhor_2_sc

    if nota_atual >= LIM_IGUAL:
        return "igual", None, nota_atual

    return "nenhum", None, max(nota_atual, melhor_sc)


def sincronizar_abertura(grade_lida, ocluidas: set, inv: bool, chess_mod, xeques_sq: set | None = None):
    """Testa 0, 1 e 2 lances legais a partir da posicao inicial (< 3 ms) para sincronia imediata."""
    if len(ocluidas) > 20:
        return None
    obs, vis, visiveis = _preparar_obs(grade_lida, ocluidas, inv)
    if visiveis < 40:
        return None

    b0 = chess_mod.Board()
    esp0 = _mapa_64(b0)
    soma0 = 0.0
    for sq in range(64):
        if vis[sq]:
            soma0 += _score_casa(obs[sq], esp0[sq])

    def _bonus_xeque(b):
        if not xeques_sq:
            return 0.0
        k_sq = b.king(b.turn)
        if k_sq in xeques_sq and b.is_check():
            return 0.04
        if not b.is_check():
            return -0.06
        return 0.0

    melhor_sc = soma0 / visiveis
    melhor_obj = melhor_sc + _bonus_xeque(b0)
    melhor_lances = []

    lances1 = list(b0.legal_moves)
    for mv1 in lances1:
        soma1 = _soma_apos_lance(b0, mv1, esp0, obs, vis, soma0)
        sc1 = soma1 / visiveis
        b0.push(mv1)
        obj1 = sc1 + _bonus_xeque(b0)
        if obj1 > melhor_obj:
            melhor_obj, melhor_sc, melhor_lances = obj1, sc1, [mv1]

        esp1 = _mapa_64(b0)
        for mv2 in list(b0.legal_moves):
            sc2 = _soma_apos_lance(b0, mv2, esp1, obs, vis, soma1) / visiveis
            b0.push(mv2)
            obj2 = sc2 + _bonus_xeque(b0)
            b0.pop()
            if obj2 > melhor_obj:
                melhor_obj, melhor_sc, melhor_lances = obj2, sc2, [mv1, mv2]
        b0.pop()

    if melhor_sc < LIM_LANCE:
        return None

    jb = chess_mod.Board()
    sans = []
    for mv in melhor_lances:
        sans.append(jb.san(mv))
        jb.push(mv)
    desc = ("Abertura sincronizada: %s" % " ".join(sans)) if sans else "Posicao inicial sincronizada."
    return jb, desc, melhor_sc
