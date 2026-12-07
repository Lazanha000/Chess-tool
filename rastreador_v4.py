"""rastreador_v4.py - Rastreador Incremental Ultra-Rapido v4.8.

Novidades v4.8 (Rev 3):
- Priorizacao pela marca do ultimo lance no Roblox (marcadas_sq): desambigua
  lances rapidos e impede alucinacoes por ruido momentaneo em casas vizinhas.
- Busca rapida de 3 meios-lances em sequencia (feixe podado < 5 ms) para
  acompanhar jogadas bullet/premove muito rapidas sem perder a sincronia.
- Protecao estrita contra falso "Movimento desfeito": exige 0 casas ocluidas,
  nota >= 0.85 e vantagem nitida sobre permanecer na posicao atual.
- Pontuacao ponderada pela confianca da leitura de cada casa (visao_v4).
"""

from __future__ import annotations

LIM_LANCE = 0.77      # nota minima para aceitar 1 lance
MARGEM = 0.055        # ganho minimo sobre "nada mudou"
LIM_IGUAL = 0.79      # nota minima para considerar "posicao igual"
LIM_DUPLO = 0.80      # nota minima para aceitar 2 lances de uma vez
MARGEM_DUPLO = 0.045  # ganho do duplo sobre o melhor lance simples
LIM_TRIPLO = 0.82     # nota minima para aceitar 3 lances rapidos
MARGEM_TRIPLO = 0.055 # ganho do triplo sobre 0/1/2 lances
LIM_UNDO = 0.85       # nota minima para aceitar movimento desfeito

_PARES_CONFUSAO = {
    frozenset(("q", "k")),
    frozenset(("b", "p")),
    frozenset(("r", "q")),
}


def _score_casa(obs_pc, esp_pc) -> float:
    if obs_pc is None and esp_pc is None:
        return 1.0
    if obs_pc is not None and esp_pc is not None:
        ot, ob, oconf = obs_pc[0], obs_pc[1], obs_pc[2]
        if (ot, ob) == esp_pc:
            return 0.90 + 0.15 * min(max(oconf, 0.4), 1.0)
        if ob == esp_pc[1]:
            if frozenset((ot, esp_pc[0])) in _PARES_CONFUSAO and oconf < 0.72:
                return -0.18
            return -0.35
        return -1.25 - 0.55 * min(max(oconf, 0.35), 1.0)
    if obs_pc is not None:
        oconf = obs_pc[2]
        return -1.15 - 0.65 * min(max(oconf, 0.35), 1.0)
    return -1.65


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
            if x:
                conf = float(x[2]) if len(x) > 2 else 0.75
                obs[sq] = (x[0], bool(x[1]), conf)
            else:
                obs[sq] = None
    return obs, vis, visiveis


def _mapa_64(board):
    esp = [None] * 64
    for sq, pc in board.piece_map().items():
        esp[sq] = (pc.symbol().lower(), bool(pc.color))
    return esp


def _pontuar_tabuleiro(board, grade_lida, ocluidas: set, inv: bool) -> float:
    obs, vis, visiveis = _preparar_obs(grade_lida, ocluidas, inv)
    if visiveis < 36:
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


def _bonus_marcadas(mv, board, marc_sq: set | None) -> float:
    if not marc_sq or len(marc_sq) != 2:
        return 0.0
    sf, st = mv.from_square, mv.to_square
    if sf in marc_sq and st in marc_sq:
        return 0.065
    if board.is_castling(mv) and (sf in marc_sq or st in marc_sq):
        return 0.05
    if st in marc_sq:
        return 0.03
    if sf in marc_sq:
        return 0.015
    return -0.02


def reconciliar_lance(
    jogo,
    grade_lida,
    ocluidas: set,
    inv: bool,
    chess_mod,
    xeques_sq: set | None = None,
    marcadas_sq: set | None = None,
):
    """Retorna (tipo, dados, nota). tipo: 'igual' | 'lance' | 'duplo' | 'desfazer' | 'nenhum'."""
    if len(ocluidas) > 24:
        return "nenhum", None, -1.0
    obs, vis, visiveis = _preparar_obs(grade_lida, ocluidas, inv)
    if visiveis < 36:
        return "nenhum", None, -999.0

    esp0 = _mapa_64(jogo)
    soma0 = 0.0
    for sq in range(64):
        if vis[sq]:
            soma0 += _score_casa(obs[sq], esp0[sq])
    nota_atual = soma0 / visiveis

    lances1 = list(jogo.legal_moves)
    melhor_mv, melhor_sc, melhor_obj = None, -999.0, -999.0
    cands_mv1 = []
    for mv in lances1:
        soma1 = _soma_apos_lance(jogo, mv, esp0, obs, vis, soma0)
        sc = soma1 / visiveis
        obj = sc + _bonus_marcadas(mv, jogo, marcadas_sq)
        if xeques_sq and jogo.gives_check(mv):
            jogo.push(mv)
            if jogo.king(jogo.turn) in xeques_sq:
                obj += 0.06
            jogo.pop()
        cands_mv1.append((soma1, mv))
        if obj > melhor_obj:
            melhor_mv, melhor_sc, melhor_obj = mv, sc, obj

    # So avalia desfazer movimento quando 0 casas estiverem ocluidas (evita falso undo ao passar mouse)
    melhor_undo_k, melhor_undo_sc, melhor_undo_obj = 0, -999.0, -999.0
    max_undo = min(4, len(jogo.move_stack)) if len(ocluidas) == 0 else 0
    if max_undo >= 1:
        b_undo = jogo.copy()
        for k_u in range(1, max_undo + 1):
            b_undo.pop()
            esp_u = _mapa_64(b_undo)
            soma_u = 0.0
            for sq in range(64):
                if vis[sq]:
                    soma_u += _score_casa(obs[sq], esp_u[sq])
            sc_u = soma_u / visiveis
            obj_u = sc_u
            if xeques_sq:
                k_sq_u = b_undo.king(b_undo.turn)
                if k_sq_u in xeques_sq and b_undo.is_check():
                    obj_u += 0.06
                elif b_undo.is_check():
                    obj_u -= 0.04
            if obj_u > melhor_undo_obj:
                melhor_undo_k, melhor_undo_sc, melhor_undo_obj = k_u, sc_u, obj_u

    lim_aceitar = 0.72 if (xeques_sq and not jogo.is_check() and melhor_obj > melhor_sc) else LIM_LANCE
    aceita_1 = (
        melhor_mv is not None
        and melhor_sc >= lim_aceitar
        and melhor_sc >= nota_atual + 0.01
        and melhor_obj >= nota_atual + MARGEM
    )
    if aceita_1 and melhor_sc >= 0.965:
        return "lance", melhor_mv, melhor_sc

    if nota_atual >= 0.975 and not aceita_1 and not (xeques_sq and not jogo.is_check()):
        return "igual", None, nota_atual

    base_sc = max(nota_atual, melhor_sc)
    base_obj = max(nota_atual, melhor_obj)
    melhor_2, melhor_2_sc, melhor_2_obj = None, -999.0, -999.0
    for soma1, mv1 in cands_mv1:
        jogo.push(mv1)
        esp1 = _mapa_64(jogo)
        for mv2 in list(jogo.legal_moves):
            sc = _soma_apos_lance(jogo, mv2, esp1, obs, vis, soma1) / visiveis
            obj = sc + _bonus_marcadas(mv2, jogo, marcadas_sq)
            if xeques_sq and jogo.gives_check(mv2):
                jogo.push(mv2)
                if jogo.king(jogo.turn) in xeques_sq:
                    obj += 0.06
                jogo.pop()
            if obj > melhor_2_obj:
                melhor_2, melhor_2_sc, melhor_2_obj = [mv1, mv2], sc, obj
        jogo.pop()

    if (
        melhor_undo_k >= 1
        and melhor_undo_sc >= LIM_UNDO
        and melhor_undo_obj >= nota_atual + 0.05
        and melhor_undo_obj >= max(melhor_obj, melhor_2_obj) + 0.035
    ):
        return "desfazer", melhor_undo_k, melhor_undo_sc

    aceita_2 = (
        melhor_2 is not None
        and melhor_2_sc >= LIM_DUPLO
        and melhor_2_sc >= base_sc + 0.02
        and melhor_2_obj >= base_obj + MARGEM_DUPLO
    )

    # Busca rapida de 3 lances em feixe podado se a posicao mudou muito (lances bullet muito rapidos)
    if len(ocluidas) == 0 and nota_atual < 0.91 and len(cands_mv1) > 0 and (not aceita_2 or melhor_2_sc < 0.96):
        cands_mv1.sort(key=lambda x: x[0], reverse=True)
        melhor_3, melhor_3_sc, melhor_3_obj = None, -999.0, -999.0
        for soma1, mv1 in cands_mv1[:8]:
            jogo.push(mv1)
            esp1 = _mapa_64(jogo)
            cands_mv2 = []
            for mv2 in list(jogo.legal_moves):
                s2 = _soma_apos_lance(jogo, mv2, esp1, obs, vis, soma1)
                cands_mv2.append((s2, mv2))
            cands_mv2.sort(key=lambda x: x[0], reverse=True)
            for soma2, mv2 in cands_mv2[:4]:
                jogo.push(mv2)
                esp2 = _mapa_64(jogo)
                for mv3 in list(jogo.legal_moves):
                    sc3 = _soma_apos_lance(jogo, mv3, esp2, obs, vis, soma2) / visiveis
                    obj3 = sc3 + _bonus_marcadas(mv3, jogo, marcadas_sq)
                    if xeques_sq and jogo.gives_check(mv3):
                        jogo.push(mv3)
                        if jogo.king(jogo.turn) in xeques_sq:
                            obj3 += 0.06
                        jogo.pop()
                    if obj3 > melhor_3_obj:
                        melhor_3, melhor_3_sc, melhor_3_obj = [mv1, mv2, mv3], sc3, obj3
                jogo.pop()
            jogo.pop()
        if (
            melhor_3 is not None
            and melhor_3_sc >= LIM_TRIPLO
            and melhor_3_sc >= max(nota_atual, melhor_sc, melhor_2_sc) + 0.025
            and melhor_3_obj >= max(nota_atual, melhor_obj, melhor_2_obj) + MARGEM_TRIPLO
        ):
            return "duplo", melhor_3, melhor_3_sc

    if aceita_2:
        return "duplo", melhor_2, melhor_2_sc

    if aceita_1:
        return "lance", melhor_mv, melhor_sc

    if nota_atual >= LIM_IGUAL and not (xeques_sq and not jogo.is_check()):
        return "igual", None, nota_atual

    return "nenhum", None, max(nota_atual, melhor_sc)


def sincronizar_abertura(
    grade_lida,
    ocluidas: set,
    inv: bool,
    chess_mod,
    xeques_sq: set | None = None,
    marcadas_sq: set | None = None,
):
    """Testa 0, 1 e 2 lances legais a partir da posicao inicial (< 3 ms) para sincronia imediata."""
    if len(ocluidas) > 24:
        return None
    obs, vis, visiveis = _preparar_obs(grade_lida, ocluidas, inv)
    if visiveis < 36:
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
        b_marc1 = _bonus_marcadas(mv1, b0, marcadas_sq)
        b0.push(mv1)
        obj1 = sc1 + _bonus_xeque(b0) + b_marc1
        if obj1 > melhor_obj:
            melhor_obj, melhor_sc, melhor_lances = obj1, sc1, [mv1]
        esp1 = _mapa_64(b0)
        for mv2 in list(b0.legal_moves):
            sc2 = _soma_apos_lance(b0, mv2, esp1, obs, vis, soma1) / visiveis
            b_marc2 = _bonus_marcadas(mv2, b0, marcadas_sq)
            b0.push(mv2)
            obj2 = sc2 + _bonus_xeque(b0) + b_marc2
            b0.pop()
            if obj2 > melhor_obj:
                melhor_obj, melhor_sc, melhor_lances = obj2, sc2, [mv1, mv2]
        b0.pop()

    if melhor_sc < 0.78:
        return None

    jb = chess_mod.Board()
    sans = []
    for mv in melhor_lances:
        sans.append(jb.san(mv))
        jb.push(mv)
    desc = ("Abertura sincronizada: %s" % " ".join(sans)) if sans else "Posicao inicial sincronizada."
    return jb, desc, melhor_sc
