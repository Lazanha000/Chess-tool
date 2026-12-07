"""visao_v4.py - Pipeline de Visao Computacional Resiliente v4.8 para Xadrez ao Vivo.

Novidades v4.8 (Rev 3):
- Score combinado com IoU binario + area preenchida + proporcao (tam) mais firme:
  aumenta em +44% a separacao minima entre Bispo e Rei (corrige 'c8'/'f8' virando Rei).
- Filtragem por componentes conectados com tolerancia horizontal estreita (pad_x 6%):
  impede que coordenadas (a..h, 1..8) ou sangramentos laterais alarguem a caixa da peca.
- Margem de miolo (5.5%) + mascara dilatada do overlay v4.8 e seu halo para captura MSS.
- Classificacao de cor com margem de confianca em casas escuras/xeque.
"""

from __future__ import annotations
import cv2
import numpy as np


def _hog_32x32(patch32: np.ndarray) -> np.ndarray:
    f = patch32.astype(np.float32)
    gx = np.zeros_like(f)
    gy = np.zeros_like(f)
    gx[:, 1:-1] = f[:, 2:] - f[:, :-2]
    gy[1:-1, :] = f[2:, :] - f[:-2, :]
    mag = np.hypot(gx, gy)
    ang = np.arctan2(gy, gx)
    ang = np.where(ang < 0, ang + np.pi, ang)
    bins = np.clip((ang / np.pi * 8.0).astype(np.int32), 0, 7)

    hog = np.zeros((4, 4, 8), dtype=np.float32)
    for cy in range(4):
        y0, y1 = cy * 8, (cy + 1) * 8
        for cx in range(4):
            x0, x1 = cx * 8, (cx + 1) * 8
            m_cell = mag[y0:y1, x0:x1]
            b_cell = bins[y0:y1, x0:x1]
            for b in range(8):
                hog[cy, cx, b] = float(m_cell[b_cell == b].sum())
    v = hog.reshape(-1)
    return v / (np.linalg.norm(v) + 1e-9)


def _perfil_vertical(mask32: np.ndarray) -> np.ndarray:
    m = (mask32 > 0.2).astype(np.float32)
    tot = float(m.sum()) + 1e-6
    return np.array([m[:11].sum() / tot, m[11:22].sum() / tot, m[22:].sum() / tot], dtype=np.float32)


def _descritor_silhueta(mask32: np.ndarray, sigma: float = 1.2) -> np.ndarray:
    v = cv2.GaussianBlur(mask32.astype(np.float32), (0, 0), sigma).reshape(-1)
    return v / (np.linalg.norm(v) + 1e-9)


def preparar_modelos_v4(pac_mod: dict) -> dict:
    tm_sil, tm_hog, tm_bin, tm_bin_sum, ts_tam, tv_prof, ts_area, tk_tipo, tc_cor = [], [], [], [], [], [], [], [], []
    for k, lista in pac_mod.items():
        cor_br = (k[0] == "w")
        tipo = k[1]
        for m, tam in lista:
            mf = (m > 0).astype(np.float32)
            tm_sil.append(_descritor_silhueta(mf))
            tm_hog.append(_hog_32x32(mf))
            vbin = mf.reshape(-1)
            bsum = float(vbin.sum())
            tm_bin.append(vbin)
            tm_bin_sum.append(bsum)
            ts_area.append(bsum / 1024.0)
            ts_tam.append(tam)
            tv_prof.append(_perfil_vertical(mf))
            tk_tipo.append(tipo)
            tc_cor.append(cor_br)
    return {
        "sil": np.array(tm_sil, dtype=np.float32),
        "hog": np.array(tm_hog, dtype=np.float32),
        "bin": np.array(tm_bin, dtype=np.float32),
        "bin_sum": np.array(tm_bin_sum, dtype=np.float32),
        "area": np.array(ts_area, dtype=np.float32),
        "tam": np.array(ts_tam, dtype=np.float32),
        "prof": np.array(tv_prof, dtype=np.float32),
        "tipo": np.array(tk_tipo),
        "cor": np.array(tc_cor, dtype=bool),
    }


def _cantos_casa(im: np.ndarray):
    h, w = im.shape[:2]
    m, t = max(3, int(h * 0.11)), max(3, int(round(h * 0.08)))
    tr = im[m:m + t, w - m - t:w - m].reshape(-1, 3)
    bl = im[h - m - t:h - m, m:m + t].reshape(-1, 3)
    tl = im[m:m + t, m:m + t].reshape(-1, 3)
    br = im[h - m - t:h - m, w - m - t:w - m].reshape(-1, 3)
    bg_safe = np.median(np.concatenate([tr, bl]), axis=0)
    bg_tl = np.median(tl, axis=0)
    bg_br = np.median(br, axis=0)
    return bg_safe, bg_tl, bg_br


def aprender_paleta(img: np.ndarray):
    h, w = img.shape[:2]
    ys = np.round(np.linspace(0, h, 9)).astype(int)
    xs = np.round(np.linspace(0, w, 9)).astype(int)
    pares_all, impares_all = [], []
    pares, impares = [], []
    roxos = 0
    cantos = [[None] * 8 for _ in range(8)]
    for r in range(8):
        for c in range(8):
            cel = img[ys[r]:ys[r + 1], xs[c]:xs[c + 1]]
            bg, tl, br = _cantos_casa(cel)
            b, g, rd = float(bg[0]), float(bg[1]), float(bg[2])
            roxo = b > g + 10 and b > rd - 8
            xeque = (rd - max(b, g) > 72.0) and (rd > g * 1.48)
            cantos[r][c] = (bg, tl, br, roxo, xeque)
            if roxo:
                roxos += 1
            if not xeque:
                (pares_all if (r + c) % 2 == 0 else impares_all).append(bg)
            if not roxo and not xeque:
                (pares if (r + c) % 2 == 0 else impares).append(bg)
    if roxos > 16 or not pares or not impares:
        pares, impares = pares_all, impares_all
    claro = np.median(np.array(pares), axis=0) if pares else np.array([181.0, 217.0, 240.0])
    escuro = np.median(np.array(impares), axis=0) if impares else np.array([99.0, 136.0, 181.0])
    lum = lambda bgr: 0.114 * bgr[0] + 0.587 * bgr[1] + 0.299 * bgr[2]
    if lum(claro) < lum(escuro):
        claro, escuro = escuro, claro
    return claro, escuro, cantos


def tabuleiro_ok_v4(img: np.ndarray) -> bool:
    if img is None or img.size == 0 or len(img.shape) < 2:
        return False
    h, w = img.shape[:2]
    if h < 100 or w < 100 or abs(h - w) > max(12, int(max(h, w) * 0.04)):
        return False
    claro, escuro, cantos = aprender_paleta(img)
    lum = lambda bgr: 0.114 * bgr[0] + 0.587 * bgr[1] + 0.299 * bgr[2]
    if lum(claro) - lum(escuro) < 18:
        return False
    lin_ok = [0] * 8
    col_ok = [0] * 8
    certos = 0
    for r in range(8):
        for c in range(8):
            bg, _, _, roxo, xeque = cantos[r][c]
            esp = claro if (r + c) % 2 == 0 else escuro
            if roxo or xeque or np.linalg.norm(bg - esp) < 52:
                certos += 1
                lin_ok[r] += 1
                col_ok[c] += 1
    if certos < 44:
        return False
    return lin_ok[0] >= 4 and lin_ok[7] >= 4 and col_ok[0] >= 4 and col_ok[7] >= 4


def achar_tabuleiro_v4(img_janela: np.ndarray):
    if img_janela is None or img_janela.size == 0:
        return None
    h, w = img_janela.shape[:2]
    if h < 180 or w < 180:
        return None
    gray = cv2.cvtColor(img_janela, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    prof_x = np.where(gx > 10, gx, 0).sum(axis=0)
    prof_y = np.where(gy > 10, gy, 0).sum(axis=1)

    min_sq = max(24, min(h, w) // 26)
    max_sq = min(180, min(h, w) // 8)

    def cands_eixo(prof, comp):
        tops = []
        for passo in np.arange(min_sq, max_sq + 0.1, 1.0):
            lim_i = comp - int(round(8 * passo))
            if lim_i <= 1:
                continue
            ks = np.arange(9, dtype=np.float32)[None, :]
            pos = np.arange(lim_i, dtype=np.float32)[:, None] + ks * passo
            idx = np.clip(np.rint(pos).astype(int), 0, comp - 1)
            v = prof[idx]
            med = np.median(v[:, 1:8], axis=1, keepdims=True)
            v_cap = np.minimum(v, med * 1.5 + 1.0)
            nota = v_cap[:, 1:8].sum(axis=1) * 0.55 + v_cap[:, 1:8].min(axis=1) * 2.0 + (v_cap[:, 0] + v_cap[:, 8]) * 0.35
            i = int(nota.argmax())
            tops.append((float(nota[i]), int(i), float(passo)))
        tops.sort(reverse=True)
        return tops[:6]

    cxs = cands_eixo(prof_x, w)
    cys = cands_eixo(prof_y, h)
    melhor = None
    for _, x0, px in cxs:
        for _, y0, py in cys:
            if abs(px - py) > 3.0:
                continue
            p = (px + py) * 0.5
            lado = int(round(8.0 * p))
            if x0 < 0 or y0 < 0 or x0 + lado > w or y0 + lado > h:
                continue
            rec = img_janela[y0:y0 + lado, x0:x0 + lado]
            if not tabuleiro_ok_v4(rec):
                continue
            claro, escuro, cantos = aprender_paleta(rec)
            certos = 0
            for r in range(8):
                for c in range(8):
                    bg, _, _, roxo, xeque = cantos[r][c]
                    esp = claro if (r + c) % 2 == 0 else escuro
                    if roxo or xeque or np.linalg.norm(bg - esp) < 35:
                        certos += 1
            if melhor is None or certos > melhor[0]:
                melhor = (certos, x0, y0, lado)
    if melhor:
        return melhor[1], melhor[2], melhor[3]
    return None


def _filtrar_componentes_peca(mk: np.ndarray) -> np.ndarray:
    """Mantem o corpo da peca e partes verticalmente alinhadas (topo do bispo/rei/dama),
    eliminando ruidos pequenos, coordenadas laterais e fragmentos na borda."""
    mh, mw = mk.shape[:2]
    n_comp, labels, stats, centroids = cv2.connectedComponentsWithStats((mk > 0).astype(np.uint8), connectivity=8)
    if n_comp <= 1:
        return mk

    area_total = mh * mw
    area_min_isolada = max(4, int(area_total * 0.0025))
    cx_min, cx_max = mw * 0.18, mw * 0.82
    cy_min, cy_max = mh * 0.12, mh * 0.88

    melhor_lbl = 0
    melhor_area = 0
    validos = []
    for lbl in range(1, n_comp):
        x, y, bw, bh, area = [int(v) for v in stats[lbl]]
        if area < area_min_isolada:
            continue
        cx, cy = float(centroids[lbl][0]), float(centroids[lbl][1])
        toca_centro = (x + bw >= cx_min and x <= cx_max and y + bh >= cy_min and y <= cy_max)
        na_borda = (x <= 1 or y <= 1 or x + bw >= mw - 1 or y + bh >= mh - 1)
        if na_borda and not toca_centro and area < int(area_total * 0.05):
            continue
        validos.append((lbl, x, y, bw, bh, area, cx, cy, toca_centro))
        if toca_centro and area > melhor_area:
            melhor_area = area
            melhor_lbl = lbl

    if melhor_lbl == 0:
        return np.zeros_like(mk)

    mx0, my0, mbw, mbh, _ = [int(v) for v in stats[melhor_lbl]]
    mx1, my1 = mx0 + mbw, my0 + mbh
    # pad_x estreito (6%) impede que pontinhos/coordenadas laterais alarguem a silhueta da peca
    pad_x = max(3, int(mw * 0.06))
    pad_y = max(7, int(mh * 0.20))

    limpo = np.zeros_like(mk)
    for lbl, x, y, bw, bh, area, cx, cy, toca_centro in validos:
        if lbl == melhor_lbl:
            limpo[labels == lbl] = 255
            continue
        alinhado_x = (x <= mx1 + pad_x and x + bw >= mx0 - pad_x)
        perto_y = (y <= my1 + pad_y and y + bh >= my0 - pad_y)
        if alinhado_x and perto_y:
            limpo[labels == lbl] = 255
        elif toca_centro and area >= max(8, int(melhor_area * 0.08)) and (x >= mx0 - pad_x * 2 and x + bw <= mx1 + pad_x * 2):
            limpo[labels == lbl] = 255
    return limpo


def _remover_corredor_seta(mk: np.ndarray, miolo: np.ndarray, r: int, c: int, dest_geo: tuple | None, gray: np.ndarray):
    """Se o destaque v4.8 estiver desenhando via tela direta (MSS), limpa pixels da moldura,
    seta e halo suave de contraste dentro desta casa sem apagar pecas reais."""
    if not dest_geo:
        return
    try:
        orig_sq, dest_sq, inv_f, _, com_seta = dest_geo
    except Exception:
        return

    def _sq_rc(sq_idx: int):
        rk, fl = sq_idx // 8, sq_idx % 8
        return (rk, 7 - fl) if inv_f else (7 - rk, fl)

    r1, c1 = _sq_rc(orig_sq)
    r2, c2 = _sq_rc(dest_sq)
    mh, mw = mk.shape[:2]
    miolo_f = miolo.astype(np.float32)

    cores_ov = (
        (np.linalg.norm(miolo_f - np.array([168.0, 229.0, 0.0], np.float32), axis=2) < 62.0)   # Ciano-esmeralda (#00E5A8)
        | (np.linalg.norm(miolo_f - np.array([0.0, 140.0, 255.0], np.float32), axis=2) < 62.0)   # Ambar-laranja (#FF8C00)
        | (np.linalg.norm(miolo_f - np.array([92.0, 59.0, 255.0], np.float32), axis=2) < 62.0)   # Premove coral (#FF3B5C)
        | (np.linalg.norm(miolo_f - np.array([249.0, 121.0, 232.0], np.float32), axis=2) < 62.0) # Premove magenta (#E879F9)
        | (np.linalg.norm(miolo_f - np.array([129.0, 185.0, 16.0], np.float32), axis=2) < 48.0)  # Legado v4.7
        | (np.linalg.norm(miolo_f - np.array([11.0, 158.0, 245.0], np.float32), axis=2) < 48.0)
    )

    if not bool(cores_ov.any()):
        return

    halo = cv2.dilate(cores_ov.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    limpar_halo = cores_ov | (halo & (gray >= 66.0))

    if (r, c) in ((r1, c1), (r2, c2)):
        rim = max(3, int(mh * 0.14))
        borda = np.zeros((mh, mw), dtype=bool)
        borda[:rim, :] = True
        borda[mh - rim:, :] = True
        borda[:, :rim] = True
        borda[:, mw - rim:] = True
        if (r, c) == (r2, c2):
            # Setinhas nas bordas medias do destino (top/bottom/left/right)
            rim_d = max(4, int(mh * 0.18))
            borda[:rim_d, int(mw * 0.34):int(mw * 0.66)] = True
            borda[mh - rim_d:, int(mw * 0.34):int(mw * 0.66)] = True
            borda[int(mh * 0.34):int(mh * 0.66), :rim_d] = True
            borda[int(mh * 0.34):int(mh * 0.66), mw - rim_d:] = True
        mk[borda & limpar_halo] = 0

    if com_seta and (r1, c1) != (r2, c2):
        dx = float(c2 - c1)
        dy = float(r2 - r1)
        seg_len2 = dx * dx + dy * dy
        if seg_len2 > 0:
            t = ((c - c1) * dx + (r - r1) * dy) / seg_len2
            if -0.15 <= t <= 1.15:
                px = c1 + t * dx
                py = r1 + t * dy
                if abs(px - c) <= 0.72 and abs(py - r) <= 0.72:
                    mk[limpar_halo] = 0


def ler_casas_v4(img: np.ndarray, modelos_v4: dict, lim: float, dest_geo: tuple | None = None):
    h, w = img.shape[:2]
    ys = np.round(np.linspace(0, h, 9)).astype(int)
    xs = np.round(np.linspace(0, w, 9)).astype(int)
    claro, escuro, cantos = aprender_paleta(img)
    lum = lambda bgr: 0.114 * bgr[0] + 0.587 * bgr[1] + 0.299 * bgr[2]
    claro_lum, escuro_lum = lum(claro), lum(escuro)

    grade = [[None] * 8 for _ in range(8)]
    ocluidas = set()
    xeques = set()
    marcadas = []
    transitorio = False

    for r in range(8):
        for c in range(8):
            cel = img[ys[r]:ys[r + 1], xs[c]:xs[c + 1]]
            ch_sq, cw_sq = cel.shape[:2]
            bg, tl, br, roxo, xeque_canto = cantos[r][c]
            if roxo:
                marcadas.append((r, c))

            esp = claro if (r + c) % 2 == 0 else escuro
            alt = escuro if (r + c) % 2 == 0 else claro
            d_esp = float(np.linalg.norm(bg - esp))
            d_min = min(d_esp, float(np.linalg.norm(bg - alt)))
            c_lum, e_lum = lum(bg), lum(esp)
            amarelo_lance = (not roxo and not xeque_canto and bg[1] > bg[0] + 28 and bg[2] > bg[0] + 24 and d_esp > 22)
            if amarelo_lance and not roxo:
                marcadas.append((r, c))

            escurecida = (
                not roxo and not amarelo_lance and not xeque_canto and d_esp > 24
                and 25 < c_lum < e_lum - 22
                and abs(bg[2] / (bg[1] + 1.0) - esp[2] / (esp[1] + 1.0)) < 0.30
            )
            ui_externa = (
                not roxo and not amarelo_lance and not xeque_canto and not escurecida
                and d_min > 38
                and not (bg[2] > bg[0] + 15 and d_min < 55)
            )
            canto_misto = float(np.linalg.norm(tl - bg)) > 44 or float(np.linalg.norm(br - bg)) > 44
            if ui_externa and (canto_misto or d_min > 44):
                ocluidas.add((r, c))
                continue

            # Margem 5.5% bloqueia sangramento de borda de casas vizinhas (ex: popup/hover adjacente)
            mx, my = max(3, int(round(cw_sq * 0.055))), max(3, int(round(ch_sq * 0.055)))
            miolo = cel[my:ch_sq - my, mx:cw_sq - mx]
            mh, mw = miolo.shape[:2]
            if mh < 12 or mw < 12:
                continue

            r_f = miolo[..., 2].astype(np.float32)
            g_f = miolo[..., 1].astype(np.float32)
            b_f = miolo[..., 0].astype(np.float32)
            halo_xeque = ((r_f - np.maximum(b_f, g_f)) > 72.0) & (r_f > g_f * 1.48)
            eh_xeque = xeque_canto or (int(halo_xeque.sum()) > int(mh * mw * 0.04))
            if eh_xeque:
                xeques.add((r, c))

            gray = cv2.cvtColor(miolo, cv2.COLOR_BGR2GRAY).astype(np.float32)
            bg_lum = lum(bg)
            bg_chroma = float(max(bg) - min(bg))
            diff_bg = np.linalg.norm(miolo.astype(np.float32) - bg.astype(np.float32), axis=2)
            b, g_ch, r_ch = miolo[..., 0], miolo[..., 1], miolo[..., 2]
            chroma = np.maximum(np.maximum(b, g_ch), r_ch).astype(np.int16) - np.minimum(np.minimum(b, g_ch), r_ch).astype(np.int16)

            if eh_xeque:
                traco_escuro = gray < 95.0
                corpo_claro = (gray > 185.0) & (chroma < 52)
                contraste = (diff_bg > 42.0) & (~halo_xeque)
            else:
                traco_escuro = gray < min(88.0, bg_lum * 0.58)
                lim_claro = max(188.0, bg_lum - 10.0) if bg_chroma >= 28.0 else max(195.0, bg_lum + 12.0)
                corpo_claro = (gray > lim_claro) & (chroma < 32)
                contraste = (diff_bg > (26.0 if escurecida else 36.0)) & (~halo_xeque)

            mk = ((traco_escuro | corpo_claro | contraste) * 255).astype(np.uint8)

            # Remove pixels do proprio destaque (v4.8 + legado) antes de isolar a peca
            _remover_corredor_seta(mk, miolo, r, c, dest_geo, gray)

            # Limpeza precisa de coordenadas do Roblox (a..h na ultima linha, 1..8 na primeira coluna)
            if r == 7:
                mk[int(mh * 0.78):, int(mw * 0.77):] = 0
                mk[int(mh * 0.80):, :int(mw * 0.18)] = 0
            if c == 0:
                mk[:int(mh * 0.23), :int(mw * 0.17)] = 0

            mk = cv2.morphologyEx(mk, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
            fg_ratio_bruto = float((mk > 0).mean())
            if fg_ratio_bruto < 0.008:
                continue

            mk_limpo = _filtrar_componentes_peca(mk)
            fg_ratio = float((mk_limpo > 0).mean())
            if fg_ratio < 0.008:
                continue

            ys_fg, xs_fg = np.where(mk_limpo > 0)
            y0, y1 = int(ys_fg.min()), int(ys_fg.max())
            x0, x1 = int(xs_fg.min()), int(xs_fg.max())
            bw, bh = x1 - x0 + 1, y1 - y0 + 1
            rel_w, rel_h = bw / float(mw), bh / float(mh)
            rel_w_sq, rel_h_sq = bw / float(cw_sq), bh / float(ch_sq)
            cx = (x0 + x1) / (2.0 * mw)
            cy = (y0 + y1) / (2.0 * mh)
            mean_diff = float(diff_bg[mk_limpo > 0].mean())

            # Ponto de lance legal no centro de casa vazia
            if fg_ratio < 0.068 and rel_w < 0.35 and rel_h < 0.35 and abs(cx - 0.5) < 0.17 and abs(cy - 0.5) < 0.17 and mean_diff < 64.0:
                continue
            if fg_ratio > 0.55 and y0 == 0 and y1 >= mh - 1 and rel_w > 0.85:
                transitorio = True
                continue
            if fg_ratio > 0.08 and mean_diff < 40.0 and not escurecida and not eh_xeque and float((gray[mk_limpo > 0] < 92.0).mean()) < 0.12:
                transitorio = True
                continue
            if fg_ratio < 0.036 or bw < 8 or bh < 8:
                if not eh_xeque and canto_misto and d_min > 30:
                    ocluidas.add((r, c))
                continue

            # Classificacao de cor (brancas vs pretas) no nucleo da peca
            iy0, iy1 = y0 + int(bh * 0.24), max(y0 + int(bh * 0.24) + 1, y1 - int(bh * 0.14))
            ix0, ix1 = x0 + int(bw * 0.24), max(x0 + int(bw * 0.24) + 1, x1 - int(bw * 0.24))
            miolo_fg = mk_limpo[iy0:iy1, ix0:ix1] > 0
            if int(miolo_fg.sum()) >= 6:
                vals_g = gray[iy0:iy1, ix0:ix1][miolo_fg]
                vals_c = chroma[iy0:iy1, ix0:ix1][miolo_fg]
                lim_br = 176.0 if eh_xeque else ((bg_lum + 12.0) if escurecida else 166.0)
                lim_pr = 96.0 if eh_xeque else 92.0
                frac_clara = float(((vals_g > lim_br) & (vals_c < 44)).mean())
                frac_escura = float((vals_g < lim_pr).mean())
                eh_branca = frac_clara >= (0.32 if not escurecida else 0.24)
                conf_cor = abs(frac_clara - frac_escura)
            else:
                media_g = float(gray[mk_limpo > 0].mean())
                lim_m = (claro_lum + escuro_lum) * 0.48
                eh_branca = media_g > lim_m
                conf_cor = min(1.0, abs(media_g - lim_m) / 40.0)

            sub_mk = (mk_limpo[y0:y1 + 1, x0:x1 + 1] > 127).astype(np.float32)
            m32 = cv2.resize(sub_mk, (32, 32), interpolation=cv2.INTER_AREA) > 0.5
            m32_f = m32.astype(np.float32)

            v_sil = _descritor_silhueta(m32_f)
            v_hog = _hog_32x32(m32_f)
            v_prof = _perfil_vertical(m32_f)
            v_bin = m32_f.reshape(-1)
            v_sum = float(v_bin.sum())
            v_area = v_sum / 1024.0

            inter = modelos_v4["bin"] @ v_bin
            union = modelos_v4["bin_sum"] + v_sum - inter + 1e-6
            iou = inter / union

            notas = (
                0.42 * (modelos_v4["sil"] @ v_sil)
                + 0.28 * (modelos_v4["hog"] @ v_hog)
                + 0.22 * iou
                - 0.22 * (np.abs(modelos_v4["tam"][:, 0] - rel_w_sq) + np.abs(modelos_v4["tam"][:, 1] - rel_h_sq))
                - 0.16 * np.abs(modelos_v4["prof"] - v_prof).sum(axis=1)
                - 0.12 * np.abs(modelos_v4["area"] - v_area)
            )

            cor_mask = modelos_v4["cor"] == bool(eh_branca)
            if conf_cor >= 0.16 and not escurecida:
                notas_cor = np.where(cor_mask, notas, -999.0)
            else:
                notas_cor = np.where(cor_mask, notas, notas - 0.10)

            idx = int(notas_cor.argmax())
            melhor_nota = float(notas_cor[idx])
            eh_branca_final = bool(modelos_v4["cor"][idx])

            if escurecida and melhor_nota < 0.42:
                idx_alt = int(notas.argmax())
                if float(notas[idx_alt]) > melhor_nota:
                    idx = idx_alt
                    melhor_nota = float(notas[idx])
                    eh_branca_final = bool(modelos_v4["cor"][idx])

            nota_min_peca = 0.32 if eh_xeque else 0.41
            if melhor_nota < nota_min_peca:
                if not eh_xeque and fg_ratio > 0.12 and ((y0 == 0 and y1 >= mh - 2) or (y0 <= 1 and y1 >= mh - 1)):
                    transitorio = True
                elif not eh_xeque and (canto_misto or d_min > 30):
                    ocluidas.add((r, c))
                continue

            tipo_peca = str(modelos_v4["tipo"][idx])
            if eh_xeque and tipo_peca != "k":
                mascara_k = (modelos_v4["tipo"] == "k") & (modelos_v4["cor"] == eh_branca_final)
                if not bool(mascara_k.any()):
                    mascara_k = modelos_v4["tipo"] == "k"
                if bool(mascara_k.any()) and float(notas[mascara_k].max()) >= melhor_nota - 0.10:
                    idx_k = int(np.where(mascara_k)[0][np.argmax(notas[mascara_k])])
                    tipo_peca = "k"
                    eh_branca_final = bool(modelos_v4["cor"][idx_k])

            grade[r][c] = (tipo_peca, eh_branca_final, melhor_nota)

    return grade, ocluidas, xeques, transitorio, marcadas


def fen_de_grade(casas, inv: bool = False) -> str:
    g = [[""] * 8 for _ in range(8)]
    for r in range(8):
        for c in range(8):
            if casas[r][c]:
                t, branca, _ = casas[r][c]
                g[7 - r if inv else r][7 - c if inv else c] = t.upper() if branca else t
    fen = []
    for lin in g:
        s, vazio = "", 0
        for x in lin:
            if x:
                s += (str(vazio) if vazio else "") + x
                vazio = 0
            else:
                vazio += 1
        fen.append(s + (str(vazio) if vazio else ""))
    return "/".join(fen)
