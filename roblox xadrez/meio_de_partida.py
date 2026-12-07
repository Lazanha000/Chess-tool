"""Abrir o programa no MEIO de uma partida (qualquer posição) e já analisar.

Sem este arquivo, o programa só acompanha partidas que ele viu começar do zero. Aqui ele aprende, ao ver uma posição
que não reconhece (e ainda não tem lances registrados), a partir de onde começar:
- quem está embaixo na tela: compara a altura média das peças brancas e pretas (as brancas costumam estar mais perto
  da base). É um palpite: o painel mostra o aviso e você corrige com o botão Brancas/Pretas se estiver errado;
- de quem é a vez: pela marca roxa do último lance (a peça que está numa das duas casas marcadas é de quem acabou
  de jogar). Sem marca legível, supõe que é a sua vez (a de quem está embaixo);
- roques: considera que existem se o rei e a torre estão nas casas de origem (não dá para saber o histórico).

Este arquivo é opcional: se faltar ou der erro, o xadrez_ao_vivo.py funciona como antes.
"""
import numpy as np


def marcadas(img):
    """Casas (linha, coluna DA TELA) com a marca roxa do último lance. Só vale se achar exatamente 2; senão, []."""
    h, w = img.shape[:2]
    ys = np.round(np.linspace(0, h, 9)).astype(int)
    xs = np.round(np.linspace(0, w, 9)).astype(int)
    out = []
    for l in range(8):
        for c in range(8):
            y0, y1, x0, x1 = ys[l], ys[l + 1], xs[c], xs[c + 1]
            s = y1 - y0
            m, t = max(2, int(s * .07)), max(3, int(round(s * .09)))
            # cantos sem peça nem letra/número: superior direito e inferior esquerdo da casa
            a = img[y0 + m:y0 + m + t, x1 - m - t:x1 - m].reshape(-1, 3)
            b = img[y1 - m - t:y1 - m, x0 + m:x0 + m + t].reshape(-1, 3)
            azul, verde = np.concatenate([a, b]).mean(0)[:2]  # BGR: [0]=azul, [1]=verde
            if azul > verde + 12:  # casa normal é bege/marrom (azul < verde); a marca roxa tem azul > verde
                out.append((l, c))
    return out if len(out) == 2 else []


def vez_brancas(casas, marc):
    """True/False = é a vez das brancas/pretas, pela marca do último lance; None se não der para saber.
    'casas' é a leitura da tela: casas[linha][coluna] = None ou (tipo, é_branca)."""
    com = [casas[l][c] for l, c in marc if casas[l][c]]
    return (not com[0][1]) if len(com) == 1 else None  # quem está na casa marcada acabou de jogar


def lado(casas):
    """True = pretas embaixo, False = brancas embaixo, None = não deu para decidir (aí você escolhe no painel)."""
    br, pr = [], []
    for r in range(8):
        for c in range(8):
            x = casas[r][c]
            if x:
                (br if x[1] else pr).append(r)
    if len(br) < 2 or len(pr) < 2:
        return None
    d = float(np.mean(br) - np.mean(pr))  # >0: as brancas estão mais perto da base da tela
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
    """FEN inteiro a partir só das peças: vez, roques prováveis (rei e torre nas casas de origem), sem en passant."""
    t = _tabuleiro(f)
    roque = ""
    if t[7][4] == "K":
        roque += ("K" if t[7][7] == "R" else "") + ("Q" if t[7][0] == "R" else "")
    if t[0][4] == "k":
        roque += ("k" if t[0][7] == "r" else "") + ("q" if t[0][0] == "r" else "")
    return "%s %s %s - 0 1" % (f, "w" if vez_das_brancas else "b", roque or "-")


def girada(f):
    """True se a posição 'f' (só as peças, já orientada com o lado de baixo que o programa supõe) parece estar GIRADA 180°:
    os peões brancos aparecem, em média, bem mais avançados que os pretos. Acontece quando o lado de baixo está errado
    (uma posição girada passa em is_valid() do python-chess, então só as cores das peças denunciam o erro)."""
    try:
        t = _tabuleiro(f)
        br = [8 - r for r in range(8) for c in range(8) if t[r][c] == "P"]  # fileira real (1 a 8) de cada peão branco
        pr = [8 - r for r in range(8) for c in range(8) if t[r][c] == "p"]
        if len(br) < 3 or len(pr) < 3:
            return False
        return float(np.mean(br)) > float(np.mean(pr)) + 1.5
    except Exception:
        return False


def semear(f, casas, marc, inv, chess):
    """Cria a partida a partir da posição lida 'f' (só as peças). Devolve (chess.Board, nota) ou None se a posição
    não for um tabuleiro possível (aí o programa continua esperando)."""
    if f == chess.STARTING_BOARD_FEN:
        return chess.Board(), "Partida nova."
    if girada(f):  # as cores contradizem o lado de baixo: não aceita uma posição de cabeça para baixo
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
