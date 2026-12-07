"""rastreador_v4.py - Rastreador Bayesiano por Lances Legais e Oclusao v4.0.

Elimina definitivamente erros como:
- SEM LEITURA ESTAVEL / LEITURA IMPOSSIVEL quando popups (WhatsApp) ou UI do Roblox cobrem 1..12 casas;
- Lances perdidos ou falsos durante animacoes de arraste;
- Perda de sincronismo apos checagem de xeque ou escurecimento de borda.
"""

from __future__ import annotations


def _pecas_esperadas(board, inv: bool):
    grid = [[None] * 8 for _ in range(8)]
    for sq, pc in board.piece_map().items():
        rk = sq // 8
        fl = sq % 8
        r, c = (rk, 7 - fl) if inv else (7 - rk, fl)
        grid[r][c] = (pc.symbol().lower(), bool(pc.color))
    return grid


def _pontuar_tabuleiro(board, grade_lida, ocluidas: set, inv: bool) -> float:
    esperado = _pecas_esperadas(board, inv)
    nota = 0.0
    visiveis = 0
    for r in range(8):
        for c in range(8):
            if (r, c) in ocluidas:
                continue
            visiveis += 1
            obs = grade_lida[r][c]
            esp = esperado[r][c]
            obs_pc = (obs[0], obs[1]) if obs else None
            if obs_pc == esp:
                nota += 1.0
            elif obs_pc is not None and esp is not None and obs_pc[1] == esp[1]:
                nota -= 0.35
            else:
                nota -= 1.8
    if visiveis < 40:
        return -999.0
    return nota / max(1, visiveis)


def reconciliar_lance(jogo, grade_lida, ocluidas: set, inv: bool, chess_mod):
    """Avalia a posicao atual + todos os lances legais de 1 ply (e 2 plies se necessario)
    ignorando casas ocluidas. Devolve ('igual', None, score), ('lance', move, score),
    ('duplo', [m1, m2], score) ou ('nenhum', None, score).
    """
    if len(ocluidas) > 20:
        return "nenhum", None, -1.0

    nota_atual = _pontuar_tabuleiro(jogo, grade_lida, ocluidas, inv)
    melhor = ("igual", None, nota_atual + 0.02)

    for mv in jogo.legal_moves:
        jogo.push(mv)
        sc = _pontuar_tabuleiro(jogo, grade_lida, ocluidas, inv)
        jogo.pop()
        if sc > melhor[2]:
            melhor = ("lance", mv, sc)

    if melhor[2] >= 0.86:
        return melhor

    # Fallback de 2 lances caso um frame tenha sido pulado durante jogada ultra-rapida
    melhor_2 = melhor
    for mv1 in jogo.legal_moves:
        jogo.push(mv1)
        for mv2 in jogo.legal_moves:
            jogo.push(mv2)
            sc = _pontuar_tabuleiro(jogo, grade_lida, ocluidas, inv)
            jogo.pop()
            if sc > melhor_2[2]:
                melhor_2 = ("duplo", [mv1, mv2], sc)
        jogo.pop()

    if melhor_2[2] >= 0.88:
        return melhor_2

    return "nenhum", None, melhor[2]
