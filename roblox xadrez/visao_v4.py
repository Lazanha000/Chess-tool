"""visao_v4.py - Pipeline de Visao Computacional Resiliente v4.1 para Xadrez ao Vivo.

Inclui:
1. Localizacao automatica do tabuleiro dentro da janela capturada (achar_tabuleiro_v4);
2. Aprendizado dinamico da paleta do tabuleiro (imune a HDR, brilho +12..+80 e temas);
3. Deteccao de oclusao por casa (popups internos/externos);
4. Supressao de anel vermelho de xeque e pontos de lance legal;
5. Gate anti-arraste + classificador multifatorial HOG (4x4x8) + silhueta L2 + perfil vertical.
"""

from __future__ import annotations
import cv2
import numpy as np


def _hog_32x32(patch32: np.ndarray) -> np.ndarray:
    """Descritor HOG 4x4x8 (128 dims) invariante a brilho e escurecimento translucido."""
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
    """Converte o dicionario de modelos.npz (32x32 booleanos) para o pacote multifatorial v4."""
    tm_sil, tm_hog, ts_tam, tv_prof, tk_tipo = [], [], [], [], []
    for k, lista in pac_mod.items():
        tipo = k[1]
        for m, tam in lista:
            mf = m.astype(np.float32)
            tm_sil.append(_descritor_silhueta(mf))
            tm_hog.append(_hog_32x32(mf))
            ts_tam.append(tam)
            tv_prof.append(_perfil_vertical(mf))
            tk_tipo.append(tipo)
    return {
        "sil": np.array(tm_sil, dtype=np.float32),
        "hog": np.array(tm_hog, dtype=np.float32),
        "tam": np.array(ts_tam, dtype=np.float32),
        "prof": np.array(tv_prof, dtype=np.float32),
        "tipo": np.array(tk_tipo),
    }


def _cantos_casa(im: np.ndarray):
    h, w = im.shape[:2]
    m, t = max(2, int(h * 0.06)), max(3, int(round(h * 0.09)))
    tr = im[m:m + t, w - m - t:w - m].reshape(-1, 3)
    bl = im[h - m - t:h - m, m:m + t].reshape(-1, 3)
    tl = im[m:m + t, m:m + t].reshape(-1, 3)
    br = im[h - m - t:h - m, w - m - t:w - m].reshape(-1, 3)
    bg_safe = np.median(np.concatenate([tr, bl]), axis=0)
    bg_tl = np.median(tl, axis=0)
    bg_br = np.median(br, axis=0)
    return bg_safe, bg_tl, bg_br


def aprender_paleta(img: np.ndarray):
    """Aprende dinamicamente as cores BGR das casas claras e escuras pela paridade (r+c)%2."""
    h, w = img.shape[:2]
    ys = np.round(np.linspace(0, h, 9)).astype(int)
    xs = np.round(np.linspace(0, w, 9)).astype(int)
    pares, impares = [], []
    cantos = [[None] * 8 for _ in range(8)]
    for r in range(8):
        for c in range(8):
            cel = img[ys[r]:ys[r + 1], xs[c]:xs[c + 1]]
            bg, tl, br = _cantos_casa(cel)
            b, g, rd = float(bg[0]), float(bg[1]), float(bg[2])
            roxo = b > g + 10 and b > rd - 8
            xeque = rd > g + 35 and rd > b + 35
            cantos[r][c] = (bg, tl, br, roxo, xeque)
            if not roxo and not xeque:
                (pares if (r + c) % 2 == 0 else impares).append(bg)
    claro = np.median(np.array(pares), axis=0) if pares else np.array([181.0, 217.0, 240.0])
    escuro = np.median(np.array(impares), axis=0) if impares else np.array([99.0, 136.0, 181.0])
    lum = lambda bgr: 0.114 * bgr[0] + 0.587 * bgr[1] + 0.299 * bgr[2]
    if lum(claro) < lum(escuro):
        claro, escuro = escuro, claro
    return claro, escuro, cantos


def tabuleiro_ok_v4(img: np.ndarray) -> bool:
    """Verifica tabuleiro pela alternancia adaptativa de luminancia nos cantos."""
    h, w = img.shape[:2]
    if h < 100 or w < 100:
        return False
    claro, escuro, cantos = aprender_paleta(img)
    lum = lambda bgr: 0.114 * bgr[0] + 0.587 * bgr[1] + 0.299 * bgr[2]
    if lum(claro) - lum(escuro) < 18:
        return False
    certos = 0
    for r in range(8):
        for c in range(8):
            bg, _, _, roxo, xeque = cantos[r][c]
            if roxo or xeque:
                certos += 1
                continue
            esp = claro if (r + c) % 2 == 0 else escuro
            if np.linalg.norm(bg - esp) < 55:
                certos += 1
    return certos >= 40


def achar_tabuleiro_v4(img_janela: np.ndarray):
    """Localiza o quadrado exato (x, y, lado) do tabuleiro dentro de uma imagem de janela inteira,
    usando periodicidade de gradientes (independe de cor fixa de tema ou HDR).
    """
    h, w = img_janela.shape[:2]
    if h < 180 or w < 180:
        return None
    gray = cv2.cvtColor(img_janela, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    prof_x = np.where(gx > 12, gx, 0).sum(axis=0)
    prof_y = np.where(gy > 12, gy, 0).sum(axis=1)

    min_sq = max(24, min(h, w) // 26)
    max_sq = min(180, min(h, w) // 8)

    def melhor_eixo(prof, comp):
        best = None
        for passo in np.arange(min_sq, max_sq + 0.1, 0.5):
            idx = np.rint(np.arange(comp - int(8 * passo))[:, None] + np.arange(1, 8)[None, :] * passo).astype(int)
            if idx.size == 0:
                continue
            vals = prof[np.clip(idx, 0, comp - 1)]
            nota = vals.sum(axis=1) * 0.6 + vals.min(axis=1) * 2.5
            i = int(nota.argmax())
            if best is None or nota[i] > best[0]:
                best = (float(nota[i]), float(i), float(passo))
        return best

    bx = melhor_eixo(prof_x, w)
    by = melhor_eixo(prof_y, h)
    if not bx or not by:
        return None
    t = (bx[2] + by[2]) / 2.0
    x, y, lado = int(round(bx[1])), int(round(by[1])), int(round(8 * t))
    if x < 0 or y < 0 or x + lado > w or y + lado > h:
        return None
    rec = img_janela[y:y + lado, x:x + lado]
    if not tabuleiro_ok_v4(rec):
        return None
    return x, y, lado


def ler_casas_v4(img: np.ndarray, modelos_v4: dict, lim: float):
    """Analisa as 64 casas com mascara de oclusao, limpeza de xeque e classificador HOG+silhueta."""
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

            escurecida = (
                not roxo and not xeque_canto and d_esp > 24
                and 25 < c_lum < e_lum - 22
                and abs(bg[2] / (bg[1] + 1.0) - esp[2] / (esp[1] + 1.0)) < 0.30
            )
            ui_externa = (
                not roxo and not xeque_canto and not escurecida
                and d_min > 36
                and not (bg[2] > bg[0] + 15 and d_min < 55)
            )
            canto_misto = float(np.linalg.norm(tl - bg)) > 42 or float(np.linalg.norm(br - bg)) > 42
            if ui_externa and (canto_misto or d_min > 42):
                ocluidas.add((r, c))
                continue

            mx, my = max(2, int(cw_sq * 0.04)), max(2, int(ch_sq * 0.04))
            miolo = cel[my:ch_sq - my, mx:cw_sq - mx]
            mh, mw = miolo.shape[:2]

            vermelho = miolo[..., 2].astype(np.int16) - np.maximum(miolo[..., 0], miolo[..., 1]).astype(np.int16)
            halo_xeque = vermelho > 36
            if int(halo_xeque.sum()) > int(mh * mw * 0.07):
                xeques.add((r, c))

            gray = cv2.cvtColor(miolo, cv2.COLOR_BGR2GRAY).astype(np.float32)
            bg_lum = lum(bg)
            diff_bg = np.linalg.norm(miolo.astype(np.float32) - bg.astype(np.float32), axis=2)

            b, g_ch, r_ch = miolo[..., 0], miolo[..., 1], miolo[..., 2]
            chroma = np.maximum(np.maximum(b, g_ch), r_ch).astype(np.int16) - np.minimum(np.minimum(b, g_ch), r_ch).astype(np.int16)

            traco_escuro = gray < min(82.0, bg_lum * 0.56)
            corpo_claro = (gray > max(198.0, bg_lum + 18.0)) & (chroma < 36)
            contraste = (diff_bg > (26.0 if escurecida else 38.0)) & (~halo_xeque)

            mk = ((traco_escuro | corpo_claro | contraste) * 255).astype(np.uint8)
            mk[int(mh * 0.78):, int(mw * 0.80):] = 0
            mk[:int(mh * 0.22), :int(mw * 0.16)] = 0
            mk = cv2.morphologyEx(mk, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

            fg_ratio = float((mk > 0).mean())
            if fg_ratio < 0.008:
                continue

            ys_fg, xs_fg = np.where(mk > 0)
            y0, y1 = int(ys_fg.min()), int(ys_fg.max())
            x0, x1 = int(xs_fg.min()), int(xs_fg.max())
            bw, bh = x1 - x0 + 1, y1 - y0 + 1
            rel_w, rel_h = bw / float(mw), bh / float(mh)
            cx = (x0 + x1) / (2.0 * mw)
            cy = (y0 + y1) / (2.0 * mh)
            mean_diff = float(diff_bg[mk > 0].mean())

            if fg_ratio < 0.065 and rel_w < 0.34 and rel_h < 0.34 and abs(cx - 0.5) < 0.16 and abs(cy - 0.5) < 0.16 and mean_diff < 62.0:
                continue

            if fg_ratio > 0.12 and ((y0 <= 1 and y1 >= mh - 2) or (rel_h > 0.92 and rel_w > 0.78)):
                transitorio = True
                continue
            if fg_ratio > 0.08 and mean_diff < 42.0 and not escurecida and (r, c) not in xeques:
                transitorio = True
                continue

            if fg_ratio < 0.055 or bw < 8 or bh < 8:
                if canto_misto and d_min > 30:
                    ocluidas.add((r, c))
                continue

            sub_mk = (mk[y0:y1 + 1, x0:x1 + 1] > 127).astype(np.float32)
            sub_gr = gray[y0:y1 + 1, x0:x1 + 1]
            g_min, g_max = float(sub_gr.min()), float(sub_gr.max())
            sub_norm = (sub_gr - g_min) / max(15.0, g_max - g_min) * sub_mk

            m32 = cv2.resize(sub_mk, (32, 32), interpolation=cv2.INTER_AREA) > 0.5
            g32 = cv2.resize(sub_norm, (32, 32), interpolation=cv2.INTER_AREA)

            v_sil = _descritor_silhueta(m32.astype(np.float32))
            v_hog = _hog_32x32(g32)
            v_prof = _perfil_vertical(m32.astype(np.float32))

            notas = (
                0.52 * (modelos_v4["sil"] @ v_sil)
                + 0.34 * (modelos_v4["hog"] @ v_hog)
                - 0.12 * (np.abs(modelos_v4["tam"][:, 0] - rel_w) + np.abs(modelos_v4["tam"][:, 1] - rel_h))
                - 0.15 * np.abs(modelos_v4["prof"] - v_prof).sum(axis=1)
            )
            idx = int(notas.argmax())
            melhor_nota = float(notas[idx])
            if melhor_nota < 0.44:
                if canto_misto or d_min > 30:
                    ocluidas.add((r, c))
                continue

            iy0, iy1 = y0 + int(bh * 0.25), max(y0 + int(bh * 0.25) + 1, y1 - int(bh * 0.15))
            ix0, ix1 = x0 + int(bw * 0.25), max(x0 + int(bw * 0.25) + 1, x1 - int(bw * 0.25))
            miolo_fg = mk[iy0:iy1, ix0:ix1] > 0
            if int(miolo_fg.sum()) > 0:
                lim_br = (bg_lum + 12.0) if escurecida else 168.0
                eh_branca = float((gray[iy0:iy1, ix0:ix1][miolo_fg] > lim_br).mean()) > 0.34
            else:
                eh_branca = float(gray[mk > 0].mean()) > (claro_lum + escuro_lum) * 0.48

            grade[r][c] = (str(modelos_v4["tipo"][idx]), bool(eh_branca), melhor_nota)

    return grade, ocluidas, xeques, transitorio, marcadas
