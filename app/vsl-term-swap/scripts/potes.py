"""Troca de potes numa VSL: parte local (sem crédito).

Subcomandos (o app D1 Avatar Creator chama um por vez e lê os JSON):
  detectar  --video V --refs a.png [b.png ...] --proj P
            cortes de cena, nota de "tem o pote antigo" por plano (DINOv2),
            planos repetidos agrupados -> P/planos.json + miniaturas
  quadros   --proj P            1 quadro em resolução cheia por grupo marcado -> P/grupos/<g>/orig.png
  legendas  --proj P            blocos de legenda gravados (tempo, caixa, estilo) -> P/legendas.json
  montar    --proj P            vídeo final (b-rolls + capas + legendas novas + áudio novo) e XML do Premiere

Saída de progresso: linhas "PROG <0..1> <texto>" no stdout."""
import argparse, json, math, os, shutil, subprocess, sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
# VSL_SKILL_HOME: o app roda estes scripts da pasta DELE; o FFmpeg privado
# (e o ambiente Python) continuam na pasta da skill
FFMPEG_DIR = Path(os.environ.get("VSL_SKILL_HOME") or HERE.parent) / "ffmpeg-win" / "bin"
if FFMPEG_DIR.exists():
    os.environ["PATH"] = str(FFMPEG_DIR) + os.pathsep + os.environ.get("PATH", "")
# sem janela de console e em prioridade abaixo do normal: várias leituras de
# vídeo 1080p ao mesmo tempo chegaram a travar o computador do usuário
NOWIN = (0x08000000 | 0x00004000) if os.name == "nt" else 0


def prog(f, txt):
    print(f"PROG {max(0.0, min(1.0, f)):.3f} {txt}", flush=True)


def run(cmd, **kw):
    return subprocess.run(cmd, creationflags=NOWIN, **kw)


def probe(video):
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height,r_frame_rate:format=duration", "-of", "json", video],
            capture_output=True, text=True)
    j = json.loads(r.stdout)
    s = j["streams"][0]
    a, b = s["r_frame_rate"].split("/")
    return {"w": int(s["width"]), "h": int(s["height"]),
            "fps": float(a) / float(b or 1), "dur": float(j["format"]["duration"])}


def frames(video, fps, w, h, ss=None, t=None):
    """Gera quadros RGB uint8 (h, w, 3) a `fps` quadros/s."""
    cmd = ["ffmpeg", "-v", "error"]
    if ss is not None:
        cmd += ["-ss", f"{ss:.3f}"]
    cmd += ["-i", video]
    if t is not None:
        cmd += ["-t", f"{t:.3f}"]
    cmd += ["-vf", f"fps={fps},scale={w}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, creationflags=NOWIN)
    n = w * h * 3
    try:
        while True:
            buf = p.stdout.read(n)
            if len(buf) < n:
                break
            yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    finally:
        p.stdout.close()
        p.wait()


def cortes_exatos(video, fps, tempos, passo=0.1, on_prog=None):
    """Quadro EXATO de cada corte de cena.

    A busca dos cortes lê o vídeo a 10 quadros/s: num vídeo de 30 fps o corte
    achado pode estar até 2 quadros antes ou depois do verdadeiro, e o b-roll
    do pote novo entrava/saía fora do lugar — 1 ou 2 quadros do pote ANTIGO
    escapando na borda da cena. Aqui cada corte é reaberto na taxa nativa: lê
    os quadros de (t - passo) até t e fica com o par de quadros vizinhos que
    mais muda. Devolve, na ordem de `tempos`, o índice do PRIMEIRO quadro do
    plano novo.
    """
    from concurrent.futures import ThreadPoolExecutor
    w, h = 48, 86

    def um(tc):
        k_hi = int(round(tc * fps))
        ka = max(0, int(math.floor((tc - passo) * fps)) - 1)
        kb = k_hi + 1
        n = kb - ka + 1
        try:
            q = _ler_quadros(video, ka, n, fps, w, h)
        except Exception:
            return k_hi
        if len(q) < 3:
            return k_hi
        d = np.abs(q[1:] - q[:-1]).mean(axis=(1, 2))
        j = int(np.argmax(d))
        if d[j] < 6.0:                      # sem corte seco ali (fusão lenta): fica o estimado
            return k_hi
        return ka + j + 1

    out = [None] * len(tempos)
    with ThreadPoolExecutor(max_workers=3) as ex:
        for i, k in enumerate(ex.map(um, tempos)):
            out[i] = k
            if on_prog and i % 20 == 0:
                on_prog(i / max(1, len(tempos)))
    return out


def garantir_cortes_exatos(proj, P=None):
    """Projeto antigo (cortes a 10/s): acerta as bordas dos planos no quadro."""
    proj = Path(proj)
    P = P or load_json(proj / "planos.json")
    if not P or P.get("exato"):
        return P
    fps = float(P["fps"]); pl = P["planos"]
    ks = cortes_exatos(P["video"], fps, [p["t0"] for p in pl[1:]],
                       on_prog=lambda f: prog(0.02 + 0.05 * f, "acertando os cortes no quadro"))
    ks = [0] + ks
    total = int(round(P["dur"] * fps))
    for i, p in enumerate(pl):
        f0 = ks[i]; f1 = ks[i + 1] if i + 1 < len(pl) else total
        if f1 <= f0:                        # nunca inverte nem zera um plano
            f1 = f0 + 1
            if i + 1 < len(pl): ks[i + 1] = f1
        p["f0"], p["f1"] = int(f0), int(f1)
        p["t0"], p["t1"] = round(f0 / fps, 5), round(f1 / fps, 5)
    P["exato"] = True
    save_json(proj / "planos.json", P)
    return P


def _ler_quadros(video, k0, n, fps, w=64, h=114):
    """n quadros a partir do índice k0, pequenos e em cinza (n, h, w).

    A busca por tempo do ffmpeg ("-ss") devolve o quadro ANTERIOR em arquivos
    com quadros B (medido: exata no original, 1 quadro atrasada no MP4 que o
    próprio app gera). Por isso a busca só aproxima (meio segundo antes) e os
    quadros são escolhidos pelo carimbo de tempo original, mantido com
    -copyts: quadro k = o que tem tempo entre (k-0.5)/fps e (k+0.5)/fps."""
    k0 = max(0, int(k0))
    ini = max(0.0, (k0 - 15) / fps)
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{ini:.5f}", "-copyts", "-i", video,
           "-vf", f"select='between(t,{(k0 - 0.5) / fps:.6f},{(k0 + n - 0.5) / fps:.6f})',"
                  f"scale={w}:{h}:flags=area,format=gray",
           "-fps_mode", "passthrough", "-frames:v", str(n), "-f", "rawvideo", "-"]
    buf = run(cmd, capture_output=True).stdout
    m = len(buf) // (w * h)
    return np.frombuffer(buf[:m * w * h], np.uint8).reshape(m, h, w).astype(np.float32)


def conferir_bordas(original, saida, brolls, fps):
    """Confere, no vídeo PRONTO, o primeiro e o último quadro de cada trecho de
    pote novo e os dois quadros de fora. Dentro do trecho o quadro tem de ser
    diferente do original (b-roll no ar); fora, igual (b-roll não invadiu o
    vizinho). Devolve [(nome, tempo, problema)]."""
    from concurrent.futures import ThreadPoolExecutor
    faixas = [(int(round(x["t0"] * fps)), int(round(x["t1"] * fps))) for x in brolls]
    coberto = lambda k: any(a <= k < c for a, c in faixas)     # quadro dentro de OUTRO b-roll

    def um(b):
        f0, f1 = int(round(b["t0"] * fps)), int(round(b["t1"] * fps))
        prob = []
        try:
            for k0, rot in ((f0 - 1, "começo"), (f1 - 1, "fim")):
                if k0 < 0:
                    continue
                o = _ler_quadros(original, k0, 2, fps); y = _ler_quadros(saida, k0, 2, fps)
                if len(o) < 2 or len(y) < 2:
                    continue
                corte = slice(0, int(o.shape[1] * 0.6))          # sem a faixa da legenda
                d = [float(np.abs(o[i][corte] - y[i][corte]).mean()) for i in (0, 1)]
                dentro, fora = (d[1], d[0]) if rot == "começo" else (d[0], d[1])
                if dentro < 1.2:
                    prob.append((b["nome"], (f0 if rot == "começo" else f1 - 1) / fps,
                                 f"pote antigo no {rot} do trecho"))
                if fora > 6.0 and rot == "começo" and f0 > 0 and not coberto(f0 - 1):
                    prob.append((b["nome"], (f0 - 1) / fps, "b-roll entrou 1 quadro antes do corte"))
                if fora > 6.0 and rot == "fim" and not coberto(f1):
                    prob.append((b["nome"], f1 / fps, "b-roll passou 1 quadro do corte"))
        except Exception:
            pass
        return prob

    out = []
    with ThreadPoolExecutor(max_workers=2) as ex:
        for r in ex.map(um, brolls):
            out += r
    return out


# --------------------------------------------------------------------------
# lettering animado: o texto gráfico da cena original volta por cima do b-roll
# --------------------------------------------------------------------------
def _quadros_cheios(video, k0, n, fps, w, h):
    """Gera n quadros RGB (h, w, 3) a partir do índice k0, na resolução pedida."""
    k0 = max(0, int(k0))
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, (k0 - 15) / fps):.5f}", "-copyts", "-i", video,
           "-vf", f"select='between(t,{(k0 - 0.5) / fps:.6f},{(k0 + n - 0.5) / fps:.6f})',"
                  f"scale={w}:{h}:flags=bicubic+accurate_rnd+full_chroma_int", "-fps_mode", "passthrough", "-frames:v", str(n),
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, creationflags=NOWIN)
    tam = w * h * 3
    try:
        while True:
            buf = pr.stdout.read(tam)
            if len(buf) < tam:
                break
            yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    finally:
        pr.stdout.close(); pr.wait()


_COR = {}


def cor_do_video(ref):
    """Argumentos do ffmpeg para gravar quadros RGB com a MESMA cor do vídeo `ref`.

    Os quadros são lidos em RGB pela matriz do vídeo (BT.709 nos vídeos HD) e,
    sem isto, eram gravados de volta pela matriz padrão (BT.601): a placa que
    apaga a legenda e o trecho com lettering ficavam com um leve desvio de tom
    em relação ao resto do vídeo — dava para ver a emenda."""
    ref = str(ref)
    if ref not in _COR:
        esp = faixa = ""
        try:
            r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                     "stream=color_space,color_range", "-of", "json", ref], capture_output=True, text=True)
            st = (json.loads(r.stdout or "{}").get("streams") or [{}])[0]
            esp, faixa = st.get("color_space") or "", st.get("color_range") or ""
        except Exception:
            pass
        fx = "pc" if faixa in ("pc", "jpeg", "full") else "tv"
        if esp == "bt709":
            _COR[ref] = (f"scale=out_color_matrix=bt709:out_range={fx}:flags=accurate_rnd+full_chroma_int",
                         ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                          "-color_range", fx])
        else:
            _COR[ref] = (f"scale=out_color_matrix=bt601:out_range={fx}:flags=accurate_rnd+full_chroma_int", ["-color_range", fx])
    return _COR[ref]


def _gravador(tmp, W, H, fps_f, ref):
    """ffmpeg que recebe quadros RGB pela entrada e grava um clipe com a cor de `ref`."""
    vf, marcas = cor_do_video(ref)
    return subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                             "-s", f"{W}x{H}", "-r", fps_f, "-i", "-", "-vf", vf + ",format=yuv420p",
                             "-c:v", "libx264", "-crf", "14", "-preset", "fast", *marcas, tmp],
                            stdin=subprocess.PIPE, creationflags=NOWIN)


def _hsv(rgb):
    """(h 0-1, s 0-1, v 0-1) de um array RGB uint8 (..., 3)."""
    x = rgb.astype(np.float32) / 255.0
    mx = x.max(-1); mn = x.min(-1); d = mx - mn
    v = mx; s_ = np.where(mx > 1e-6, d / np.maximum(mx, 1e-6), 0)
    r, g, b = x[..., 0], x[..., 1], x[..., 2]
    hh = np.zeros_like(mx)
    m = d > 1e-6
    rm = m & (mx == r); gm = m & (mx == g) & ~rm; bm = m & ~rm & ~gm
    hh[rm] = ((g - b)[rm] / d[rm]) % 6
    hh[gm] = (b - r)[gm] / d[gm] + 2
    hh[bm] = (r - g)[bm] / d[bm] + 4
    return hh / 6.0, s_, v


def cor_do_lettering(quadro, caixa):
    """Cor chapada das letras dentro da caixa (x0, y0, x1, y1): o grupo de cor
    viva (ou branco) mais frequente. Devolve (r, g, b) ou None."""
    x0, y0, x1, y1 = [int(v) for v in caixa]
    rec = quadro[max(0, y0):y1, max(0, x0):x1]
    if rec.size == 0:
        return None
    px = rec.reshape(-1, 3)
    hh, ss, vv = _hsv(px)
    vivos = (ss > 0.55) & (vv > 0.55)
    if vivos.mean() >= 0.06:
        hist = np.bincount((hh[vivos] * 36).astype(int) % 36, minlength=36)
        k = int(np.argmax(hist))
        sel = vivos & (np.abs(((hh * 36 - k + 18) % 36) - 18) <= 1.5)
        if sel.sum() >= 30:
            return tuple(int(v) for v in np.median(px[sel], axis=0))
    brancos = (ss < 0.18) & (vv > 0.86)
    if brancos.mean() >= 0.08:
        return tuple(int(v) for v in np.median(px[brancos], axis=0))
    return None


def _nucleo(quadro, cor, regiao, tol):
    """Recorte da região e o mapa 0..1 dos pixels na cor das letras."""
    H, W = quadro.shape[:2]
    x0, y0, x1, y1 = [int(v) for v in regiao]
    x0, y0 = max(0, x0), max(0, y0); x1, y1 = min(W, x1), min(H, y1)
    if x1 <= x0 or y1 <= y0:
        return None
    rec = quadro[y0:y1, x0:x1].astype(np.float32)
    dist = np.sqrt(((rec - np.array(cor, np.float32)) ** 2).sum(-1))
    return (x0, y0, x1, y1), rec, np.clip((tol * 1.35 - dist) / (tol * 0.35), 0, 1)


def largura_contorno(quadro, cor, regiao, tol=62):
    """Largura do contorno escuro das letras, em fração da altura do texto
    (0 = letra sem contorno). Mede anel por anel em volta das letras até o
    anel deixar de ser escuro."""
    from PIL import Image, ImageFilter
    r = _nucleo(quadro, cor, regiao, tol)
    if r is None:
        return 0.0
    _, rec, nuc = r
    duro = nuc > 0.5
    if duro.sum() < 200:
        return 0.0
    ys = np.where(duro.any(1))[0]
    alt = max(8, int(ys.max() - ys.min() + 1))
    escuro = rec.max(-1) < 80
    ant = duro.copy(); im = Image.fromarray(duro.astype(np.uint8) * 255)
    larg = 0
    for k in range(1, max(6, int(alt * 0.12)) + 1):
        im = im.filter(ImageFilter.MaxFilter(3))
        cur = np.asarray(im) > 0
        anel = cur & ~ant
        if anel.sum() < 30:
            break
        # o 1º anel é a transição letra/contorno (cor intermediária): não decide
        if k >= 2 and escuro[anel].mean() < 0.55:
            break
        if k >= 2:
            larg = k
        ant = cur
    if larg < 2:
        return 0.0
    return larg / alt


def mascara_lettering(quadro, cor, regiao, tol=62, contorno_rel=0.0):
    """Alfa (0..1, h x w) do lettering no quadro: as letras (pixels na cor
    delas) e, quando há contorno, o conjunto letra + contorno INTEIRO — pegar
    só os pixels escuros deixava a transição letra/contorno de fora e o
    contorno saía fino e serrilhado."""
    from PIL import Image, ImageFilter
    H, W = quadro.shape[:2]
    alfa = np.zeros((H, W), np.float32)
    r = _nucleo(quadro, cor, regiao, tol)
    if r is None:
        return alfa
    (x0, y0, x1, y1), rec, nuc = r
    duro = nuc > 0.5
    if duro.sum() < 40:                                    # nada de letra neste quadro
        return alfa
    a = nuc
    if contorno_rel > 0:
        ys = np.where(duro.any(1))[0]
        alt = int(ys.max() - ys.min() + 1)
        k = int(round(contorno_rel * alt)) + 1             # acompanha o tamanho na animação
        if k >= 1:
            cheio = np.asarray(Image.fromarray(duro.astype(np.uint8) * 255).filter(
                ImageFilter.MaxFilter(2 * min(k, 40) + 1)), np.float32) / 255.0
            a = np.maximum(a, cheio)
    a = np.asarray(Image.fromarray((a * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.8)),
                   np.float32) / 255.0
    alfa[y0:y1, x0:x1] = np.maximum(a, nuc)
    return alfa


def achar_lettering(quadros_amostra, texto):
    """Onde está o lettering `texto` nos quadros de amostra.

    Devolve {"camadas": [{"cor", "cont"}], "regiao", "caixas", "quadros"} ou
    None. Um lettering pode ter MAIS DE UMA cor ("$33" verde + "PER BOTTLE"
    branco): cada cor é uma camada. Antes a cor era a mediana de todas as
    caixas — verde com branco dava um cinza-esverdeado que não existia na tela
    e o lettering saía vazio."""
    import re as _re, difflib
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception:
        return None
    ocr = RapidOCR()
    alvo = _re.sub(r"[^a-z0-9$%]", "", texto.lower())
    if not alvo:
        return None
    achados = []                                           # (quadro, caixa, cor)
    for qi, q in enumerate(quadros_amostra):
        res, _ = ocr(q[:, :, ::-1])
        for box, txt, conf in (res or []):
            t = _re.sub(r"[^a-z0-9$%]", "", txt.lower())
            if not t:
                continue
            if t in alvo or alvo in t or difflib.SequenceMatcher(None, t, alvo).ratio() >= 0.7:
                xs = [p_[0] for p_ in box]; ys = [p_[1] for p_ in box]
                cx = (min(xs), min(ys), max(xs), max(ys))
                c = cor_do_lettering(q, cx)
                if c is not None:
                    achados.append((qi, cx, c))
    if not achados:
        return None
    grupos = []                                            # cores parecidas = a mesma camada
    for qi, cx, c in achados:
        for g in grupos:
            if np.sqrt(((np.array(g["cores"]).mean(0) - np.array(c)) ** 2).sum()) < 80:
                g["cores"].append(c); g["caixas"].append(cx); g["onde"].append(qi)
                break
        else:
            grupos.append({"cores": [c], "caixas": [cx], "onde": [qi]})
    H, W = quadros_amostra[0].shape[:2]
    caixas = [cx for _, cx, _ in achados]
    x0 = min(c[0] for c in caixas); y0 = min(c[1] for c in caixas)
    x1 = max(c[2] for c in caixas); y1 = max(c[3] for c in caixas)
    # folga: para os lados e para cima, o brilho e o contorno; para baixo, o que
    # costuma vir junto do texto (setas, sublinhado, risco)
    mx, ma, mb = (x1 - x0) * 0.25, (y1 - y0) * 0.35, (y1 - y0) * 1.0
    regiao = (max(0, x0 - mx), max(0, y0 - ma), min(W, x1 + mx), min(H, y1 + mb))
    camadas = []
    for g in grupos:
        cor = tuple(int(v) for v in np.median(np.array(g["cores"]), axis=0))
        cont = float(np.median([largura_contorno(quadros_amostra[qi], cor, regiao) for qi in sorted(set(g["onde"]))]))
        camadas.append({"cor": cor, "cont": cont})
    return {"camadas": camadas, "regiao": regiao, "caixas": caixas, "quadros": sorted({qi for qi, _, _ in achados})}


def _chave_larga(quadro, cor):
    """0..1: pixels da FAMÍLIA da cor do lettering, com folga grande — só é
    usada dentro do molde do lettering, onde não há o que confundir. Pega o
    lettering no meio da animação de entrada (borrado, meio transparente,
    amarelado por um clarão)."""
    h, s_, v = _hsv(quadro)
    ch, cs, cv_ = _hsv(np.array(cor, np.uint8).reshape(1, 1, 3))
    ch, cs, cv_ = float(ch[0, 0]), float(cs[0, 0]), float(cv_[0, 0])
    if cs < 0.25:                                          # branco/cinza claro
        return np.clip((v - 0.62) / 0.2, 0, 1) * np.clip((0.42 - s_) / 0.2, 0, 1)
    dh = np.abs(((h - ch + 0.5) % 1.0) - 0.5)
    return np.clip((0.15 - dh) / 0.05, 0, 1) * np.clip((s_ - 0.25) / 0.2, 0, 1) * np.clip((v - 0.35) / 0.2, 0, 1)


def _molde_lettering(amostra, ach):
    """Forma do lettering parado (0..1, por camada), tirada dos quadros em que
    o OCR leu o texto: união dos quadros, só os pedaços encostados no texto."""
    import cv2
    H, W = amostra[0].shape[:2]
    cx0 = min(c[0] for c in ach["caixas"]); cy0 = min(c[1] for c in ach["caixas"])
    cx1 = max(c[2] for c in ach["caixas"]); cy1 = max(c[3] for c in ach["caixas"])
    alt = max(8.0, float(np.median([c[3] - c[1] for c in ach["caixas"]])))
    perto = np.zeros((H, W), np.uint8)                      # o texto com folga: o que encosta nele é do lettering
    g = int(alt * 0.45)
    for c in ach["caixas"]:
        perto[max(0, int(c[1]) - g):int(c[3]) + g, max(0, int(c[0]) - g):int(c[2]) + g] = 1
    moldes = []
    for cam in ach["camadas"]:
        m = np.zeros((H, W), np.float32)
        for qi in ach["quadros"]:
            m = np.maximum(m, mascara_lettering(amostra[qi], cam["cor"], ach["regiao"], contorno_rel=cam["cont"]))
        duro = (m > 0.5).astype(np.uint8)
        n, rot, est, _ = cv2.connectedComponentsWithStats(duro, connectivity=8)
        fica = np.zeros(n, bool)
        for k in range(1, n):
            x, y, w, h, area = est[k]
            if area < 30:
                continue
            if perto[y:y + h, x:x + w][rot[y:y + h, x:x + w] == k].any():
                fica[k] = True
        m = m * fica[rot]
        moldes.append(m)
    centro = ((cx0 + cx1) / 2.0, (cy0 + cy1) / 2.0)
    return moldes, centro


ESCALAS_LET = [round(1.07 ** k, 4) for k in range(-20, 21)]      # 0,26x a 3,9x


def _escala_do_quadro(chaves_p, moldes_p, centro_p, candidatas):
    """Em que tamanho o lettering está neste quadro (1 = parado; maior ou menor
    = animação de entrada/saída) e quão bem o molde explica o que se vê.
    Devolve (nota 0..1, escala)."""
    import cv2
    h, w = moldes_p[0].shape
    melhor = (0.0, 1.0)
    for e in candidatas:
        M = np.float32([[e, 0, centro_p[0] * (1 - e)], [0, e, centro_p[1] * (1 - e)]])
        inter = uni = 0.0
        for K, T in zip(chaves_p, moldes_p):
            Te = T if e == 1.0 else cv2.warpAffine(T, M, (w, h), flags=cv2.INTER_LINEAR)
            if Te.sum() < 12:
                continue
            perto = cv2.dilate(Te, np.ones((21, 21), np.uint8)) > 0.3     # anel largo: cor de lettering sobrando em volta = tamanho errado
            Kp = K * perto
            inter += float(np.minimum(Kp, Te).sum())
            uni += float(np.maximum(Kp, Te).sum())
        nota = inter / uni if uni > 0 else 0.0
        if e == 1.0:
            nota *= 1.08                                    # empate: fica parado
        if nota > melhor[0]:
            melhor = (nota, e)
    return melhor


def _caminho_do_lettering(chaves, moldes_p, centro_p, limiar=0.20):
    """Tamanho do lettering em CADA quadro do trecho e se ele está na tela.

    Parte do quadro em que o lettering está mais nítido e parado e anda para
    trás e para a frente: de um quadro para o vizinho o tamanho só pode mudar
    até 30%. Sem essa amarra, num quadro difícil (clarão, lettering maior que a
    tela) a busca caía num tamanho qualquer e saíam pedaços soltos de letra."""
    n = len(chaves)
    paradas = [_escala_do_quadro([k.astype(np.float32) / 255.0 for k in chaves[i]], moldes_p, centro_p, [1.0])[0]
               for i in range(n)]
    anc = int(np.argmax(paradas))
    esc = [1.0] * n
    tem = [False] * n
    tem[anc] = paradas[anc] >= limiar
    for passo in (-1, 1):
        viz = 1.0
        i = anc + passo
        while 0 <= i < n:
            cand = [e for e in ESCALAS_LET if viz / 1.3 <= e <= viz * 1.3]
            if 1.0 not in cand and viz / 1.3 <= 1.0 <= viz * 1.3:
                cand.append(1.0)
            # animação já bem longe do tamanho parado não volta atrás: o lettering que
            # entra enorme e encolhe era lido "pequeno" no quadro do clarão
            if viz >= 1.28:
                cand = [e for e in cand if e >= viz / 1.075]
            elif viz <= 0.78:
                cand = [e for e in cand if e <= viz * 1.075]
            nota, e = _escala_do_quadro([k.astype(np.float32) / 255.0 for k in chaves[i]], moldes_p, centro_p, cand)
            # fora do tamanho parado (animação) a exigência é maior: melhor o lettering
            # aparecer 1 quadro depois do que sair em pedaços no tamanho errado
            if nota >= (limiar if abs(e - 1.0) < 0.02 else max(limiar, 0.32)):
                esc[i], tem[i], viz = e, True, e
            else:
                esc[i] = viz
            if os.environ.get("VSL_LET_DEBUG"):
                print(f"   quadro {i}: nota {nota:.2f} escala {e:.2f} -> {'sim' if tem[i] else 'não'}", flush=True)
            i += passo
    return esc, tem


def _igualar_fundo(b, o, fora, sig_ant):
    """Deixa o quadro novo com o mesmo tratamento do original naquele quadro:
    escurecimento, tinta de cor, clarão e desfoque que o editor pôs atrás do
    lettering. `fora` = onde NÃO há lettering (medida feita só ali)."""
    import cv2
    pq = (b.shape[1] // 8, b.shape[0] // 8)
    bp = cv2.resize(b, pq, interpolation=cv2.INTER_AREA).astype(np.float32)
    op = cv2.resize(o, pq, interpolation=cv2.INTER_AREA).astype(np.float32)
    fp = cv2.resize(fora.astype(np.uint8), pq, interpolation=cv2.INTER_NEAREST) > 0
    if fp.sum() < 200:
        return b, 0.0, (1.0, 0.0)
    out = b.astype(np.float32)
    ganhos = []
    for c in range(3):
        pb = np.percentile(bp[..., c][fp], (8, 50, 92)); po = np.percentile(op[..., c][fp], (8, 50, 92))
        g = float(np.clip((po[2] - po[0] + 2.0) / (pb[2] - pb[0] + 2.0), 0.08, 2.5))
        out[..., c] = (out[..., c] - pb[1]) * g + po[1]
        bp[..., c] = (bp[..., c] - pb[1]) * g + po[1]
        ganhos.append(g)
    out = np.clip(out, 0, 255)
    # desfoque: o mesmo nível de detalhe fino do original
    # longe do lettering: a borda e o brilho das letras contam como "detalhe" e escondem o desfoque
    fl = cv2.erode(fp.astype(np.uint8), np.ones((13, 13), np.uint8)) > 0
    if fl.sum() >= 200:
        fp = fl
    lo = cv2.Laplacian(op.mean(-1), cv2.CV_32F)[fp].var()
    lb = cv2.Laplacian(np.clip(bp, 0, 255).mean(-1), cv2.CV_32F)[fp].var()
    sig = 0.0
    if lb > 1e-3 and lo < lb * 0.55:
        gb = np.clip(bp, 0, 255).mean(-1)
        melhor = (abs(math.log((lb + 1e-3) / (lo + 1e-3))), 0.0)
        for s_ in (0.6, 1.0, 1.5, 2.2, 3.2, 4.5, 6.5):       # em pixels do quadro 1/8
            v = cv2.Laplacian(cv2.GaussianBlur(gb, (0, 0), s_), cv2.CV_32F)[fp].var()
            d = abs(math.log((v + 1e-3) / (lo + 1e-3)))
            if d < melhor[0]:
                melhor = (d, s_ * 8.0)
        sig = melhor[1]
    if sig_ant is not None:                                 # sem pulo de um quadro para o outro
        sig = 0.5 * sig + 0.5 * sig_ant
    if sig >= 8.0:                                          # desfoque forte: em 1/4 fica igual e 10x mais rápido
        h_, w_ = out.shape[:2]
        peq = cv2.resize(out, (w_ // 4, h_ // 4), interpolation=cv2.INTER_AREA)
        out = cv2.resize(cv2.GaussianBlur(peq, (0, 0), sig / 4.0), (w_, h_), interpolation=cv2.INTER_LINEAR)
    elif sig >= 2.0:
        out = cv2.GaussianBlur(out, (0, 0), sig)
    return out.astype(np.uint8), sig, (float(np.mean(ganhos)), 0.0)


def compor_lettering(video, fps, f0, f1, broll, ss, W, H, texto, saida):
    """Clipe pronto do trecho [f0, f1): o b-roll com o lettering ORIGINAL por
    cima, quadro a quadro, e o fundo com o mesmo tratamento do original.

    - As letras vêm do próprio vídeo original (cor, brilho, borrão de
      movimento), recortadas pelo MOLDE do lettering parado, ampliado ou
      reduzido para o tamanho em que ele está em cada quadro da animação. Fora
      do molde nada do vídeo original passa — o pote antigo não volta.
    - O fundo novo recebe o escurecimento, a tinta e o desfoque que o editor
      pôs atrás do lettering no original, medidos quadro a quadro.
    Devolve True se compôs."""
    import cv2
    nq = f1 - f0
    idx = sorted({f0 + int(nq * q) for q in (0.3, 0.5, 0.7, 0.85, 0.95)})
    amostra = []
    for k in idx:
        amostra += list(_quadros_cheios(video, k, 1, fps, W, H))
    if not amostra:
        return False
    ach = achar_lettering(amostra, texto)
    if ach is None:
        return False
    moldes, centro = _molde_lettering(amostra, ach)
    if sum(float((m > 0.5).sum()) for m in moldes) < 200:
        return False
    R = 4                                                   # a busca do tamanho é feita em 1/4
    pq = (W // R, H // R)
    moldes_p = [cv2.resize(m, pq, interpolation=cv2.INTER_AREA) for m in moldes]
    centro_p = (centro[0] / R, centro[1] / R)
    k_d = max(3, int(0.006 * H))
    nucleo = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k_d + 1,) * 2)
    k_f = max(5, int(0.012 * H))
    fecha = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k_f + 1,) * 2)
    moldes_d = [cv2.dilate(m, nucleo) for m in moldes]      # molde com folga, no tamanho parado
    # 1ª passada (quadros pequenos): onde está a cor do lettering em cada quadro
    chaves = []
    for op in _quadros_cheios(video, f0, nq, fps, pq[0], pq[1]):
        chaves.append([(_chave_larga(op, cam["cor"]) * 255).astype(np.uint8) for cam in ach["camadas"]])
    if not chaves:
        return False
    esc_q, tem_q = _caminho_do_lettering(chaves, moldes_p, centro_p)
    del chaves
    # 2ª passada: compõe
    d = nq / fps
    cd = _dur(broll) - 0.05 - ss
    fps_f = "30000/1001" if abs(fps - 29.97) < 0.01 else f"{fps:g}"
    vf = f"fps={fps_f},scale={W}:{H}:flags=lanczos+accurate_rnd+full_chroma_int,setsar=1"
    if d > cd:
        vf = f"setpts=(PTS-STARTPTS)*{(d + 2 / fps) / cd:.5f}," + vf
    lei = subprocess.Popen(["ffmpeg", "-v", "error", "-ss", f"{ss:.3f}", "-i", broll, "-vf", vf,
                            "-frames:v", str(nq + 2), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NOWIN)
    Path(saida).parent.mkdir(parents=True, exist_ok=True)
    tmp = str(saida) + ".tmp.mp4"
    esc = _gravador(tmp, W, H, fps_f, broll)
    tam = W * H * 3
    ult = ult2 = None; usados = 0; sig_ant = None
    try:
        for i, o in enumerate(_quadros_cheios(video, f0, nq, fps, W, H)):
            buf = lei.stdout.read(tam)
            b = np.frombuffer(buf, np.uint8).reshape(H, W, 3) if len(buf) == tam else ult
            if b is None:
                break
            ult = b
            alfa = np.zeros((H, W), np.float32)
            if i < len(tem_q) and tem_q[i]:
                e = esc_q[i]
                parado = abs(e - 1.0) < 0.02
                M = np.float32([[e, 0, centro[0] * (1 - e)], [0, e, centro[1] * (1 - e)]])
                for cam, md, m0 in zip(ach["camadas"], moldes_d, moldes):
                    if parado:
                        a = mascara_lettering(o, cam["cor"], ach["regiao"], contorno_rel=cam["cont"])
                        a = a * np.clip(md * 2.0, 0, 1)
                        # falha estreita no meio da letra (um brilho que passa): fecha, só dentro da letra
                        a = np.maximum(a, cv2.morphologyEx(a, cv2.MORPH_CLOSE, fecha) * (m0 > 0.5))
                        # letra com a cor alterada por um clarão/tinta: vale a família da cor, dentro da letra
                        a = np.maximum(a, _chave_larga(o, cam["cor"]) * (m0 > 0.5))
                    else:
                        T = cv2.warpAffine(md, M, (W, H), flags=cv2.INTER_LINEAR)
                        a = _chave_larga(o, cam["cor"]) * np.clip(T * 2.0, 0, 1)
                    alfa = np.maximum(alfa, a)
            fora = cv2.dilate(alfa, nucleo) < 0.04
            b2, sig_ant, _ = _igualar_fundo(b, o, fora, sig_ant)
            if alfa.max() > 0:
                a3 = alfa[..., None]
                b2 = (b2.astype(np.float32) * (1 - a3) + o.astype(np.float32) * a3).astype(np.uint8)
                usados += 1
            esc.stdin.write(b2.tobytes())
            ult2 = b2
        if ult2 is not None:                        # 2 quadros de folga no fim (a montagem corta)
            esc.stdin.write(ult2.tobytes()); esc.stdin.write(ult2.tobytes())
    finally:
        try: esc.stdin.close()
        except Exception: pass
        esc.wait(); lei.stdout.close(); lei.wait()
    if usados == 0 or not os.path.exists(tmp):
        try: os.remove(tmp)
        except OSError: pass
        return False
    os.replace(tmp, saida)
    return True


def _apagar_letras(rec, contorno, tam):
    """Apaga a legenda de um recorte RGB (no lugar): só os pixels das letras
    (preenchimento + contorno + um pouco da sombra) são refeitos.

    A versão anterior alargava a máscara em ~27 px e reconstruía em resolução
    cheia: as letras viravam uma mancha de listras do tamanho da linha inteira.
    Aqui a folga é o contorno mais a sombra curta, o preenchimento é calculado
    em meia resolução (sai liso, sem listra) e entra com a borda esfumada. A
    legenda nova é escrita no mesmo lugar e cobre quase tudo o que foi refeito."""
    import cv2
    mk = _so_letra(rec).astype(np.uint8) * 255
    if not mk.any():
        return False
    k = int(contorno + max(3, tam // 14) + 1)
    mk = cv2.dilate(mk, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1)))
    h, w = rec.shape[:2]
    hw, hh = max(2, w // 2), max(2, h // 2)
    peq = cv2.resize(np.ascontiguousarray(rec[:, :, ::-1]), (hw, hh), interpolation=cv2.INTER_AREA)
    mpeq = (cv2.resize(mk, (hw, hh), interpolation=cv2.INTER_LINEAR) > 0).astype(np.uint8) * 255
    cheio = cv2.inpaint(peq, mpeq, 4, cv2.INPAINT_TELEA)
    cheio = cv2.resize(cheio, (w, h), interpolation=cv2.INTER_CUBIC)[:, :, ::-1]
    alfa = cv2.GaussianBlur(mk, (0, 0), 2.0).astype(np.float32)[..., None] / 255.0
    alfa = np.clip(alfa * 1.6, 0, 1)                     # miolo totalmente trocado, só a borda esfuma
    rec[:] = (rec.astype(np.float32) * (1 - alfa) + cheio.astype(np.float32) * alfa + 0.5).astype(np.uint8)
    return True


def compor_placa(video, fps, f0, f1, caixa, W, H, contorno, saida, cor=None, tam=72):
    """Clipe do trecho [f0, f1) com a legenda ANTIGA apagada.

    cor=None: legenda solta sobre a imagem — as letras são apagadas uma a uma
    (ver _apagar_letras) e o fundo em volta fica intacto.
    cor=[r,g,b]: legenda dentro de uma caixa de cor chapada — o miolo da caixa
    é repintado com a cor dela (não sobra marca nenhuma) e a caixa continua
    sendo a do vídeo original."""
    x0, y0, x1, y1 = [int(v) for v in caixa]
    x0, y0 = max(0, x0), max(0, y0); x1, y1 = min(W, x1), min(H, y1)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return False
    nq = f1 - f0
    Path(saida).parent.mkdir(parents=True, exist_ok=True)
    tmp = str(saida) + ".tmp.mp4"
    fps_f = "30000/1001" if abs(fps - 29.97) < 0.01 else f"{fps:g}"
    esc = _gravador(tmp, W, H, fps_f, video)
    feitos, ult = 0, None
    try:
        for o in _quadros_cheios(video, f0, nq, fps, W, H):
            q = o.copy()
            rec = q[y0:y1, x0:x1]
            if cor is not None:
                rec[:] = np.array(cor, np.uint8)
                feitos += 1
            elif _apagar_letras(rec, contorno, tam):
                feitos += 1
            ult = q
            esc.stdin.write(q.tobytes())
        if ult is not None:
            esc.stdin.write(ult.tobytes()); esc.stdin.write(ult.tobytes())
    finally:
        try: esc.stdin.close()
        except Exception: pass
        esc.wait()
    if feitos == 0 or not os.path.exists(tmp):
        try: os.remove(tmp)
        except OSError: pass
        return False
    os.replace(tmp, saida)
    return True


def save_json(path, obj):
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


# --------------------------------------------------------------------------
# detectar
# --------------------------------------------------------------------------
class Dino:
    """Notas de semelhança por pedaço de imagem (DINOv2 pequeno, ~90 MB)."""

    def __init__(self):
        import torch
        from transformers import AutoModel
        self.torch = torch
        torch.set_num_threads(max(1, (os.cpu_count() or 4) - 1))
        # "eager": a atenção padrão (sdpa) quebra no PyTorch ROCm das placas AMD
        self.m = AutoModel.from_pretrained("facebook/dinov2-small", attn_implementation="eager").eval()
        self.dev = "cpu"
        if os.environ.get("POTES_DEVICE", "auto") != "cpu":
            try:
                if torch.cuda.is_available():
                    m = self.m.to("cuda")
                    with torch.no_grad():
                        m(pixel_values=torch.zeros(1, 3, 224, 224, device="cuda"))
                    self.dev = "cuda"
            except Exception:
                self.m = self.m.to("cpu"); self.dev = "cpu"
        # na CPU a resolução cheia custa ~2,5 s por quadro: lado menor de 168 px (~0,2 s)
        self.larg = 252 if self.dev == "cuda" else 168
        self.mean = np.array([0.485, 0.456, 0.406], np.float32)
        self.std = np.array([0.229, 0.224, 0.225], np.float32)

    def patches(self, rgb_list):
        """Lista de imagens RGB uint8 (lado múltiplo de 14) -> lista de (n, 384) normalizados."""
        torch = self.torch
        out = []
        for i in range(0, len(rgb_list), 8):
            lote = rgb_list[i:i + 8]
            shp = {a.shape for a in lote}
            grupos = [lote] if len(shp) == 1 else [[a] for a in lote]
            for g in grupos:
                x = np.stack([(a.astype(np.float32) / 255 - self.mean) / self.std for a in g])
                x = torch.from_numpy(x).permute(0, 3, 1, 2).to(self.dev)
                with torch.no_grad():
                    h = self.m(pixel_values=x).last_hidden_state[:, 1:, :]
                h = torch.nn.functional.normalize(h.float(), dim=-1).cpu()
                out += [t.numpy() for t in h]
        return out


def _ref_imgs(paths):
    from PIL import Image
    out = []
    for p in paths:
        im = Image.open(p).convert("RGB")
        w, h = im.size
        esc = 224 / max(w, h)                          # pote inteiro em ~224 px no lado maior
        nw, nh = max(14, round(w * esc / 14) * 14), max(14, round(h * esc / 14) * 14)
        out.append(np.asarray(im.resize((nw, nh), Image.BICUBIC)))
    return out


def cmd_detectar(a):
    proj = Path(a.proj)
    (proj / "miniaturas").mkdir(parents=True, exist_ok=True)
    info = probe(a.video)
    W, H, DUR = info["w"], info["h"], info["dur"]
    prog(0.01, "abrindo o modelo de imagem")
    dino = Dino()
    refs = dino.patches(_ref_imgs(a.refs))

    # quadros pequenos a 10/s para os cortes; a cada 5º (2/s) vai para o DINO
    FPS = 10
    sw = 54; sh = int(round(sw * H / W / 2)) * 2
    dw = dino.larg; dh = int(round(dw * H / W / 14)) * 14
    prog(0.02, f"modelo na {'placa de vídeo' if dino.dev == 'cuda' else 'CPU'}")
    prev = None; dif = []; frac = []; minis = []; notas = []; desv = []
    lote_img, lote_idx = [], []
    # "retrato" compacto de cada quadro lido pelo modelo (grade 7x4 de
    # descritores): é o que diz, no fim, se duas cenas são parecidas
    gh_, gw_ = dh // 14, dw // 14
    nh_, nw_ = (7, 4) if gh_ >= gw_ else (4, 7)
    lin_ = np.array_split(np.arange(gh_), nh_); col_ = np.array_split(np.arange(gw_), nw_)
    retratos = {}

    def retrato(fp):
        g = fp.reshape(gh_, gw_, -1)
        c = np.stack([np.stack([g[r][:, c_].mean((0, 1)) for c_ in col_]) for r in lin_])
        c /= np.linalg.norm(c, axis=-1, keepdims=True) + 1e-9
        return c.astype(np.float16)

    def flush():
        if not lote_img:
            return
        for idx, fp in zip(lote_idx, dino.patches(lote_img)):
            s = []
            for r in refs:
                sim = r @ fp.T                          # (n_ref, n_quadro)
                s.append(float(np.mean(np.max(sim, axis=1))))
            notas.append((idx, max(s)))
            try:
                retratos[idx] = retrato(fp)
            except Exception:
                pass
        lote_img.clear(); lote_idx.clear()

    total = int(DUR * FPS)
    for i, f in enumerate(frames(a.video, FPS, dw, dh)):
        small = np.asarray(f[::max(1, dh // sh), ::max(1, dw // sw)][:sh, :sw], np.float32)
        if prev is not None:
            d = np.abs(small - prev).mean(axis=2)
            dif.append(float(d.mean())); frac.append(float((d > 28).mean()))
        else:
            dif.append(0.0); frac.append(0.0)
        prev = small
        g = small.mean(axis=2)
        desv.append(float(g.std()))
        g = (g - g.mean()) / (g.std() + 1e-6)
        minis.append(g.astype(np.float16))
        if i % 5 == 2:
            lote_img.append(f); lote_idx.append(i)
            if len(lote_img) >= 16:
                flush()
        if i % 200 == 0:
            prog(0.02 + 0.9 * i / max(1, total), f"lendo o vídeo {i / FPS / 60:.0f}/{DUR / 60:.0f} min")
    flush()
    n = len(minis)

    # cortes: muita área mudando de uma vez (legenda sozinha não muda 40% do quadro)
    # Corte FALSO: um lettering grande entrando na tela ("$300" de meia tela)
    # muda mais de 40% do quadro e era lido como troca de cena. A mesma cena
    # virava dois planos e dois grupos (um deles de 0,17 s), cada um com um
    # vídeo novo diferente — a cena "pulava" no meio. Num corte de verdade o
    # quadro inteiro muda; num lettering que entra, mais da metade dos pontos
    # continua igual. Quadro liso (preto ou branco de uma passagem) não serve
    # de comparação: ali o corte vale. A conferência é feita NA HORA de aceitar
    # o corte — feita depois, o corte falso (o borrão de uma passagem) segurava
    # a vaga e o corte de verdade, um quadro adiante, nunca era visto.
    def falso(i):
        if desv[i - 1] < 8 or desv[i] < 8:
            return False
        a_, b_ = minis[i - 1].astype(np.float32), minis[i].astype(np.float32)
        return float((np.abs(a_ - b_) < 0.35).mean()) >= 0.5

    cortes = [0]; n_falsos = 0
    for i in range(1, n):
        if frac[i] > 0.40 and dif[i] > 18 and i - cortes[-1] >= 2:
            if falso(i):
                n_falsos += 1
                continue
            cortes.append(i)
    cortes.append(n)
    if n_falsos:
        print(f"  {n_falsos} mudança(s) de lettering dentro da mesma cena: não viraram corte", flush=True)
    nota_q = dict(notas)
    planos = []
    for k in range(len(cortes) - 1):
        i0, i1 = cortes[k], cortes[k + 1]
        ns = [nota_q[j] for j in range(i0, i1) if j in nota_q]
        if not ns:                                      # plano curto: nota do quadro mais perto
            j = min(nota_q, key=lambda q: abs(q - (i0 + i1) / 2))
            ns = [nota_q[j]]
        planos.append({"id": len(planos), "t0": round(i0 / FPS, 3), "t1": round(i1 / FPS, 3),
                       "nota": round(float(np.percentile(ns, 75)), 4)})
    planos[-1]["t1"] = round(DUR, 3)

    # limiar automático: vale mais pegar a mais (o usuário desmarca) que deixar passar
    v = np.array([p["nota"] for p in planos])
    base = float(np.median(v)); mad = float(np.median(np.abs(v - base))) + 1e-4
    lim = base + max(4 * mad, 0.04)
    for p in planos:
        p["pote"] = bool(p["nota"] >= lim)
        p["z"] = round((p["nota"] - base) / mad, 2)

    # Lasca: 2 a 10 quadros de passagem (o borrão do zoom) colados numa cena de
    # pote. Sozinha virava um grupo próprio — uma imagem e um vídeo novos para
    # 0,1 s — ou ficava sem vídeo, com o pote antigo aparecendo por uns quadros.
    # Ela entra na cena de pote vizinha: o vídeo novo cobre a passagem também.
    def lasca(p):
        return p["t1"] - p["t0"] < 0.4
    n_lascas = 0; mexeu = True
    while mexeu:
        mexeu = False
        for i, p in enumerate(planos):
            if not (p["pote"] and lasca(p)):
                continue
            prox = planos[i + 1] if i + 1 < len(planos) else None
            ant = planos[i - 1] if i else None
            if prox is not None and prox["pote"] and not lasca(prox):
                prox["t0"] = p["t0"]
            elif ant is not None and ant["pote"] and not lasca(ant):
                ant["t1"] = p["t1"]
            else:
                continue
            del planos[i]; n_lascas += 1; mexeu = True
            break
    if n_lascas:
        for k, p in enumerate(planos):
            p["id"] = k
        print(f"  {n_lascas} trecho(s) de passagem juntado(s) à cena de pote vizinha", flush=True)

    # planos repetidos (a mesma filmagem usada de novo): agrupa os marcados
    def assin(p):
        i0, i1 = int(p["t0"] * FPS), max(int(p["t0"] * FPS) + 1, int(p["t1"] * FPS))
        idx = sorted({i0 + (i1 - i0) * q // 4 for q in (1, 2, 3)})
        return [minis[min(j, n - 1)].astype(np.float32).ravel() for j in idx]

    marc = [p for p in planos if p["nota"] >= base + 2 * mad]
    sig = {p["id"]: assin(p) for p in marc}
    pai = {p["id"]: p["id"] for p in marc}

    def raiz(x):
        while pai[x] != x:
            pai[x] = pai[pai[x]]; x = pai[x]
        return x
    for ai in range(len(marc)):
        for bi in range(ai + 1, len(marc)):
            pa, pb = marc[ai]["id"], marc[bi]["id"]
            c = max(float(np.dot(x, y)) / x.size for x in sig[pa] for y in sig[pb])
            if c > 0.80:
                pai[raiz(pb)] = raiz(pa)
    # Cenas PARECIDAS (pedido do usuário): a mesma filmagem aparece várias
    # vezes na VSL com outra legenda, com zoom, com um letreiro por cima ou
    # num outro momento do clipe. Pela comparação de pixels acima cada uma
    # virava um grupo — uma imagem e um vídeo novos para cenas que podiam usar
    # o mesmo. Aqui as cenas marcadas são comparadas pelo que o modelo de
    # imagem "vê" (sem a faixa da legenda): parecidas no conjunto E na posição
    # das coisas no quadro entram no mesmo grupo. Limites medidos numa VSL
    # real nas duas resoluções do modelo (placa de vídeo e CPU).
    n_parecidas = 0
    modo = getattr(a, "reuso", "parecida") or "parecida"
    if modo != "nao" and retratos:
        fino = dino.larg >= 250
        if modo == "igual":                             # só a mesma filmagem, mesmo enquadramento
            LIM_G, LIM_L = (0.955, 0.935) if fino else (0.94, 0.905)
        else:
            # (mais frouxo que isso juntava a cena do pote com a MESMA cena
            # com o preço escrito por cima — e o preço sumia do vídeo)
            LIM_G, LIM_L = (0.94, 0.86) if fino else (0.93, 0.82)
        ks_ret = sorted(retratos)
        manter = np.ones(nh_, bool)
        manter[-(2 if nh_ >= 7 else 1):] = False        # faixa de baixo: é onde a legenda muda
        desc = {}
        for p in marc:
            i0, i1 = int(p["t0"] * FPS), max(int(p["t0"] * FPS) + 1, int(p["t1"] * FPS))
            dentro = [k for k in ks_ret if i0 <= k < i1]
            meio = (i0 + i1) / 2
            k = min(dentro or ks_ret, key=lambda q: abs(q - meio))
            if not dentro and abs(k - meio) > FPS:      # cena curta sem quadro lido por perto
                continue
            c = retratos[k].astype(np.float32)[manter]
            v = c.reshape(-1, c.shape[-1]).mean(0)
            desc[p["id"]] = (c, v / (np.linalg.norm(v) + 1e-9))
        ids = sorted(desc)
        sim_g = {}
        pares = []
        for x in range(len(ids)):
            for y in range(x + 1, len(ids)):
                ca, va = desc[ids[x]]; cb, vb = desc[ids[y]]
                g_ = float(va @ vb)
                sim_g[(ids[x], ids[y])] = sim_g[(ids[y], ids[x])] = g_
                if g_ >= LIM_G and float((ca * cb).sum(-1).mean()) >= LIM_L:
                    pares.append((g_, ids[x], ids[y]))
        # junta do par mais parecido para o menos; um grupo só cresce se TODAS
        # as cenas dele são parecidas com a que entra (sem "A parece B, B
        # parece C" virar um grupo com A e C diferentes)
        membros = {}
        for p in marc:
            membros.setdefault(raiz(p["id"]), []).append(p["id"])
        for g_, x, y in sorted(pares, reverse=True):
            rx, ry = raiz(x), raiz(y)
            if rx == ry:
                continue
            ok = all(sim_g.get((u, v), 1.0) >= LIM_G - 0.04
                     for u in membros[rx] for v in membros[ry] if u in desc and v in desc)
            if ok:
                pai[ry] = rx
                membros[rx] += membros.pop(ry)
                n_parecidas += 1
    if n_parecidas:
        print(f"  {n_parecidas} cena(s) parecida(s) com outra: vão reaproveitar a mesma imagem e o "
              "mesmo vídeo", flush=True)
    nomes = {}
    for p in planos:
        if p["id"] in pai:
            r = raiz(p["id"])
            nomes.setdefault(r, f"G{len(nomes) + 1:02d}")
            p["grupo"] = nomes[r]
        else:
            p["grupo"] = None

    # miniaturas (quadro do meio de cada plano)
    prog(0.93, "gerando miniaturas")
    for p in planos:
        t = (p["t0"] + p["t1"]) / 2
        p["mini"] = f"miniaturas/p{p['id']:04d}.jpg"
        run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", a.video, "-frames:v", "1",
             "-vf", "scale=216:-2", "-q:v", "4", str(proj / p["mini"])])
    P = {"video": a.video, "w": W, "h": H, "fps": info["fps"],
         "dur": DUR, "limiar": round(lim, 4), "planos": planos, "parecidas": n_parecidas,
         "reuso": modo}
    save_json(proj / "planos.json", P)
    prog(0.97, "acertando os cortes no quadro")
    garantir_cortes_exatos(proj, P)
    print(f"OK planos={len(planos)} marcados={sum(p['pote'] for p in planos)} "
          f"grupos={len(nomes)}", flush=True)


# --------------------------------------------------------------------------
# legendas
# --------------------------------------------------------------------------
# (nome na tela, arquivo, variação) — as livres vêm junto em scripts/fontes
FONTES = [
    ("Nunito ExtraBold", "Nunito[wght].ttf", "ExtraBold"),
    ("Nunito Black", "Nunito[wght].ttf", "Black"),
    ("Poppins SemiBold", "Poppins-SemiBold.ttf", None),
    ("Poppins Bold", "Poppins-Bold.ttf", None),
    ("Poppins ExtraBold", "Poppins-ExtraBold.ttf", None),
    ("Montserrat Bold", "Montserrat-Bold.ttf", None),
    ("Montserrat ExtraBold", "Montserrat-ExtraBold.ttf", None),
    ("Montserrat Black", "Montserrat-Black.ttf", None),
    ("Inter Bold", "Inter_24pt-Bold.ttf", None),
    ("Inter ExtraBold", "Inter_24pt-ExtraBold.ttf", None),
    ("Open Sans Bold", "OpenSans[wdth,wght].ttf", "Bold"),
    ("Roboto Bold", "Roboto-VariableFont_wdth,wght.ttf", "Bold"),
    ("Calibri Bold", "calibrib.ttf", None),
    ("Arial Bold", "arialbd.ttf", None),
    ("Arial Black", "ariblk.ttf", None),
    ("Impact", "impact.ttf", None),
]


def _dirs_fontes():
    d = [HERE / "fontes"]
    la = os.environ.get("LOCALAPPDATA")
    if la:
        d.append(Path(la) / "Microsoft" / "Windows" / "Fonts")
    d += [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
          Path.home() / "Library" / "Fonts", Path("/Library/Fonts"),
          Path("/System/Library/Fonts/Supplemental")]
    return d


def fontes_disponiveis():
    out = {}
    for nome, arq, var in FONTES:
        for d in _dirs_fontes():
            if (d / arq).exists():
                out[nome] = (str(d / arq), var)
                break
    return out


_FCACHE = {}


def fonte(nome, tam):
    from PIL import ImageFont
    k = (nome, int(tam))
    if k not in _FCACHE:
        arq, var = fontes_disponiveis()[nome]
        f = ImageFont.truetype(arq, int(tam))
        if var:
            try:
                f.set_variation_by_name(var)
            except Exception:
                pass
        _FCACHE[k] = f
    return _FCACHE[k]


def mascara_texto(a):
    """Pixels de letra de legenda: claros (branco/amarelo) com vizinho escuro perto
    (contorno, sombra ou caixa). a = RGB uint8 (h, w, 3)."""
    a = a.astype(np.int16)
    mx, mn = a.max(2), a.min(2)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    claro = ((mn > 205) & (mx - mn < 40)) | ((r > 210) & (g > 180) & (b < 110))
    esc = mx < 95
    viz = np.zeros_like(esc)
    for d in (2, 4):
        viz[d:] |= esc[:-d]; viz[:-d] |= esc[d:]
        viz[:, d:] |= esc[:, :-d]; viz[:, :-d] |= esc[:, d:]
    return claro & viz


def _faixas(perfil, lim):
    """Trechos contínuos onde perfil > lim -> [(i0, i1)]."""
    out, i0 = [], None
    for i, v in enumerate(perfil):
        if v > lim and i0 is None:
            i0 = i
        elif v <= lim and i0 is not None:
            out.append((i0, i)); i0 = None
    if i0 is not None:
        out.append((i0, len(perfil)))
    return out


def detectar_blocos(video, W, H, dur, prog_ini=0.0, prog_fim=0.5):
    """Blocos de legenda gravada: [{t0,t1,box,linhas:[(y0,y1)],estilo}] em pixels do vídeo."""
    FPS = 5
    sw = 360; sh = int(round(sw * H / W / 2)) * 2
    esc = W / sw
    masks, rgbs = [], []
    total = int(dur * FPS)
    for i, f in enumerate(frames(video, FPS, sw, sh)):
        m = mascara_texto(f)
        m[: int(sh * 0.08)] = False                     # topo: logo/selo, não legenda
        masks.append(np.packbits(m, axis=None))
        rgbs.append(f[::2, ::2].copy())
        if i % 250 == 0:
            prog(prog_ini + (prog_fim - prog_ini) * 0.8 * i / max(1, total),
                 f"procurando legendas {i / FPS / 60:.0f}/{dur / 60:.0f} min")
    n = len(masks)
    unp = lambda k: np.unpackbits(masks[k])[: sh * sw].reshape(sh, sw).astype(bool)
    # faixa da legenda: linhas onde texto aparece com frequência
    freq = np.zeros(sh)
    for k in range(0, n, 2):
        freq += (unp(k).sum(1) > 2)
    freq /= max(1, (n + 1) // 2)
    sm = np.convolve(freq, np.ones(9) / 9, mode="same")
    pico = int(np.argmax(sm))
    y0 = pico; y1 = pico
    while y0 > 0 and sm[y0 - 1] > sm[pico] * 0.12:
        y0 -= 1
    while y1 < sh - 1 and sm[y1 + 1] > sm[pico] * 0.12:
        y1 += 1
    y0 = max(0, y0 - 6); y1 = min(sh, y1 + 6)
    blocos, cur = [], None

    def sim(m1, m2):
        u = (m1 | m2).sum()
        return 1.0 if u == 0 else (m1 & m2).sum() / u
    for k in range(n):
        m = unp(k)[y0:y1]
        tem = m.sum() > 60
        if cur is not None:
            if tem and sim(cur["m"], m) > 0.40:
                cur["k1"] = k + 1; cur["ks"].append(k); cur["m"] = m
                continue
            blocos.append(cur); cur = None
        if tem:
            cur = {"k0": k, "k1": k + 1, "ks": [k], "m": m}
    if cur:
        blocos.append(cur)
    out = []
    for b in blocos:
        if len(b["ks"]) < 2:
            continue
        kmeio = b["ks"][len(b["ks"]) // 2]
        m = unp(kmeio)
        m[:y0] = False; m[y1:] = False
        ys, xs = np.where(m)
        if len(xs) < 40:
            continue
        bx = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
        linhas = [(a0, a1) for a0, a1 in _faixas(m[bx[1]:bx[3]].sum(1), 1) if a1 - a0 >= 4]
        linhas = [(bx[1] + a0, bx[1] + a1) for a0, a1 in linhas]
        # estilo: caixa sólida (cor parada atrás do texto), translúcida (escurece) ou nenhuma
        rg = rgbs[kmeio].astype(np.int16)
        x0, yy0, x1, yy1 = [v // 2 for v in bx]
        pad = 6
        dentro = rg[max(0, yy0 - pad // 2):yy1 + pad // 2, max(0, x0 - pad):x1 + pad]
        md = mascara_texto(dentro.astype(np.uint8))
        fundo = dentro[~md] if (~md).any() else dentro.reshape(-1, 3)
        fundo = fundo[(fundo.max(1) < 200)] if len(fundo) else fundo
        estilo = {"caixa": None}
        if len(fundo) > 30:
            std = float(fundo.std(0).mean()); cor = [int(v) for v in np.median(fundo, 0)]
            if std < 10 and max(cor) > 40:
                estilo["caixa"] = {"tipo": "solida", "cor": cor}
            else:
                fora = rg[max(0, yy0 - 3 * pad):max(0, yy0 - pad), max(0, x0 - pad):x1 + pad]
                if fora.size and fundo.mean() < 0.55 * fora.mean() and fundo.mean() < 70:
                    estilo["caixa"] = {"tipo": "translucida", "cor": [0, 0, 0],
                                       "alfa": round(1 - fundo.mean() / max(1.0, fora.mean()), 2)}
        out.append({"t0": round(b["k0"] / FPS, 2), "t1": round(b["k1"] / FPS, 2),
                    "box": [round(v * esc) for v in bx],
                    "linhas": [[round(a0 * esc), round(a1 * esc)] for a0, a1 in linhas],
                    "estilo": estilo})
    return out, [round(y0 * esc), round(y1 * esc)]


def _ler_faixa(video, k0, n, fps, W, H, y0, y1, sw=360):
    """n quadros RGB só da faixa da legenda [y0, y1), reduzidos a sw de largura."""
    k0 = max(0, int(k0))
    y0 = max(0, int(y0)); y1 = min(H, int(y1))
    sh = max(2, int(round((y1 - y0) * sw / W / 2)) * 2)
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, (k0 - 15) / fps):.5f}", "-copyts", "-i", video,
           "-vf", f"select='between(t,{(k0 - 0.5) / fps:.6f},{(k0 + n - 0.5) / fps:.6f})',"
                  f"crop={W}:{y1 - y0}:0:{y0},scale={sw}:{sh}:flags=area",
           "-fps_mode", "passthrough", "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    buf = run(cmd, capture_output=True).stdout
    m = len(buf) // (sw * sh * 3)
    return np.frombuffer(buf[:m * sw * sh * 3], np.uint8).reshape(m, sh, sw, 3)


def blocos_no_quadro(video, fps, W, H, blocos, faixa, on_prog=None):
    """Acerta o início e o fim de cada bloco de legenda no quadro exato.

    Os blocos são achados a 5 quadros/s: a troca de uma legenda pela outra
    pode estar até 5 quadros (num vídeo de 30 fps) antes do instante anotado.
    A legenda nova entrava atrasada e a placa que apaga a antiga começava
    depois dela — a legenda ANTIGA aparecia por alguns quadros. Aqui cada
    fronteira é reaberta na taxa nativa: fica o par de quadros vizinhos em
    que o desenho das letras mais muda."""
    from concurrent.futures import ThreadPoolExecutor
    PASSO = 0.2
    y0, y1 = faixa
    tempos = sorted({round(b["t0"], 2) for b in blocos} | {round(b["t1"], 2) for b in blocos})

    def um(tb):
        k_hi = int(round(tb * fps))
        ka = max(0, int(math.floor((tb - PASSO) * fps)) - 1)
        n = k_hi + 1 - ka + 1
        try:
            q = _ler_faixa(video, ka, n, fps, W, H, y0, y1)
        except Exception:
            return k_hi
        if len(q) < 3:
            return k_hi
        ms = [mascara_texto(f) for f in q]
        d = [int((ms[i + 1] ^ ms[i]).sum()) for i in range(len(ms) - 1)]
        j = int(np.argmax(d))
        if d[j] < 40:                       # nada mudou ali: fica o estimado
            return k_hi
        return ka + j + 1

    exato = {}
    with ThreadPoolExecutor(max_workers=3) as ex:
        for i, (tb, k) in enumerate(zip(tempos, ex.map(um, tempos))):
            exato[tb] = k
            if on_prog and i % 40 == 0:
                on_prog(i / max(1, len(tempos)))
    for b in blocos:
        f0, f1 = exato[round(b["t0"], 2)], exato[round(b["t1"], 2)]
        if f1 <= f0:
            f1 = f0 + 1
        b["t0"], b["t1"] = round(f0 / fps, 5), round(f1 / fps, 5)
    return blocos


def _medida_linha(nome, tam):
    """Altura em px da faixa de tinta de 'Ag' numa linha, no tamanho dado."""
    from PIL import Image, ImageDraw
    f = fonte(nome, tam)
    im = Image.new("L", (tam * 4, tam * 3)); d = ImageDraw.Draw(im)
    d.text((10, tam), "Hxdg", font=f, fill=255)
    ys = np.where(np.asarray(im).max(1) > 0)[0]
    return int(ys.max() - ys.min() + 1) if len(ys) else tam


def _fonte_que_cabe(texto, estilo, W):
    """Linhas e fonte finais de uma legenda: as linhas vêm como na original;
    só são repartidas se passarem da largura, e NUNCA passam de max_linhas
    (a VSL que só tem legenda de 2 linhas não ganha legenda de 3: a fonte
    diminui para caber). Devolve (linhas, fonte, tamanho)."""
    from PIL import Image, ImageDraw
    import legtexto
    nome, tam = estilo["fonte"], int(estilo["tamanho"])
    d0 = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    linhas = [l for l in (texto if isinstance(texto, list) else [texto]) if l and l.strip()]
    maxw = float(estilo.get("largura_max") or W * 0.9)
    cont = int(estilo.get("contorno", 0))
    maxw = max(40.0, min(maxw, W - 2 * cont - 8))
    max_l = int(estilo.get("max_linhas") or max(2, len(linhas)))
    f = fonte(nome, tam)
    ls, fator = legtexto.ajustar_linhas(linhas, max_l, maxw, lambda t: d0.textlength(t, font=f))
    if fator < 0.999:
        tam = max(10, int(tam * fator))
        f = fonte(nome, tam)
        while tam > 10 and max(d0.textlength(l, font=f) for l in ls) > maxw:
            tam -= 1
            f = fonte(nome, tam)
    return ls, f, tam


def render_legenda(texto, estilo, W, H, out):
    """PNG RGBA do tamanho do vídeo com a legenda no lugar e estilo dados."""
    from PIL import Image, ImageDraw, ImageFilter
    linhas, f, tam = _fonte_que_cabe(texto, estilo, W)
    if not linhas:
        Image.new("RGBA", (W, H), (0, 0, 0, 0)).save(out)
        return []
    d0 = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    passo = estilo["passo"] * tam / max(1, int(estilo["tamanho"]))
    cx, cy = estilo["cx"], estilo["cy"]
    top = cy - passo * len(linhas) / 2
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cx_ = estilo.get("caixa")
    if cx_ and not estilo.get("caixa_pronta"):
        a = int(255 * (cx_.get("alfa", 1.0) if cx_["tipo"] == "translucida" else 1.0))
        cx_d = ImageDraw.Draw(im)
        if cx_.get("ret"):                   # caixa medida na original: mesma posição e tamanho
            x0, y0, x1, y1 = cx_["ret"]
            larg = max(d0.textlength(l, font=f) for l in linhas)
            folga = max(0, (x1 - x0) - larg) / 2
            if folga < tam * 0.25:           # texto novo mais largo: a caixa cresce junto
                x0, x1 = cx - larg / 2 - tam * 0.45, cx + larg / 2 + tam * 0.45
            cx_d.rounded_rectangle([x0, y0, x1, y1], radius=int(cx_.get("raio", tam * 0.3)),
                                   fill=tuple(cx_["cor"]) + (a,))
        else:
            larg = max(d0.textlength(l, font=f) for l in linhas)
            px, py = estilo.get("pad_x", int(tam * 0.45)), estilo.get("pad_y", int(tam * 0.25))
            cx_d.rounded_rectangle([cx - larg / 2 - px, top - py, cx + larg / 2 + px,
                                    top + passo * len(linhas) + py],
                                   radius=estilo.get("raio", int(tam * 0.3)), fill=tuple(cx_["cor"]) + (a,))
    txt = Image.new("RGBA", (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(txt)
    cont = int(round(estilo.get("contorno", 0) * tam / max(1, int(estilo["tamanho"]))))
    for i, l in enumerate(linhas):
        d.text((cx, top + i * passo + passo / 2), l, font=f, fill=tuple(estilo.get("cor", [255, 255, 255])) + (255,),
               anchor="mm", stroke_width=cont, stroke_fill=(0, 0, 0, 255))
    if estilo.get("sombra"):
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if "sombra_raio" in estilo:          # sombra medida na legenda original
            esc_ = tam / max(1, int(estilo["tamanho"]))
            forca = float(estilo.get("sombra_forca", 0.8))
            sh.putalpha(txt.split()[3].filter(ImageFilter.GaussianBlur(max(0.6, estilo["sombra_raio"] * esc_)))
                        .point(lambda v: int(min(255, v * forca))))
            sh = sh.transform(sh.size, Image.AFFINE, (1, 0, -estilo.get("sombra_dx", 0) * esc_,
                                                      0, 1, -estilo.get("sombra_dy", 0) * esc_))
        else:
            sh.putalpha(txt.split()[3].filter(ImageFilter.GaussianBlur(max(2, tam // 12))).point(lambda v: int(v * 0.75)))
            sh = sh.transform(sh.size, Image.AFFINE, (1, 0, -max(1, tam // 26), 0, 1, -max(1, tam // 18)))
        im = Image.alpha_composite(im, sh)
    im = Image.alpha_composite(im, txt)
    im.save(out)
    return linhas


def _palavras_novas(work, audio, uniones_janela):
    """Palavras do áudio novo: as originais fora das frases trocadas e, dentro de cada
    frase trocada, o texto novo com os tempos lidos no áudio novo."""
    import difflib, re
    sys.path.insert(0, str(HERE))
    words = load_json(Path(work) / "words_all.json", [])
    units = load_json(Path(work) / "units.json", [])
    stats = {(s["a"], s["b"]): s for s in load_json(Path(work) / "splice_stats.json", [])}
    trocadas = []
    for u in units:
        s = stats.get((u["a"], u["b"]))
        if not s:
            continue
        trocadas.append((s["i0"], s["i1"], u["text"]))
    fora = [w for w in words if not any(a - 0.02 < (w[1] + w[2]) / 2 < b + 0.02 for a, b, _ in trocadas)]
    novas = []
    precisa = [t for t in trocadas if any(t[0] < z and t[1] > a for a, z in uniones_janela)]
    if precisa:
        import backends
        m = backends.whisper_model()
        tmp = str(Path(work) / "_potes_w.wav")
        norm = lambda w: re.sub(r"[^a-z0-9$%']", "", w.lower().replace("’", "'"))
        for a, b, texto in precisa:
            a0 = max(0.0, a - 0.3)
            run(["ffmpeg", "-v", "error", "-y", "-ss", f"{a0:.3f}", "-to", f"{b + 0.3:.3f}", "-i", audio,
                 "-ac", "1", "-ar", "16000", tmp], check=True)
            sg, _ = m.transcribe(tmp, language="en", beam_size=5, word_timestamps=True,
                                 condition_on_previous_text=False)
            asr = [[w.word.strip(), a0 + w.start, a0 + w.end] for s in sg for w in (s.words or [])]
            toks = texto.split()
            tm = [None] * len(toks)
            sm = difflib.SequenceMatcher(None, [norm(t) for t in toks], [norm(w[0]) for w in asr], autojunk=False)
            for op, i1, i2, j1, j2 in sm.get_opcodes():
                if op == "equal":
                    for k in range(i2 - i1):
                        tm[i1 + k] = (asr[j1 + k][1], asr[j1 + k][2])
                elif op == "replace" and j2 > j1:
                    t0, t1 = asr[j1][1], asr[j2 - 1][2]; n = i2 - i1
                    for k in range(n):
                        tm[i1 + k] = (t0 + (t1 - t0) * k / n, t0 + (t1 - t0) * (k + 1) / n)
            # sem âncora: reparte o vão entre as vizinhas ancoradas (ou a frase toda)
            for i in range(len(toks)):
                if tm[i] is None:
                    p = next((j for j in range(i - 1, -1, -1) if tm[j]), None)
                    q = next((j for j in range(i + 1, len(toks)) if tm[j]), None)
                    ta = tm[p][1] if p is not None else a
                    tb = tm[q][0] if q is not None else b
                    lo = (p if p is not None else -1) + 1; hi = q if q is not None else len(toks)
                    k, n = i - lo, max(1, hi - lo)
                    tm[i] = (ta + (tb - ta) * k / n, ta + (tb - ta) * (k + 1) / n)
            novas += [[t, round(x[0], 3), round(x[1], 3)] for t, x in zip(toks, tm)]
    else:
        novas = []
    tudo = sorted(fora + novas, key=lambda w: w[1])
    return tudo, trocadas


def _ocorrencias_antigas(work):
    """Tempos [t0,t1] em que o termo antigo é falado no áudio ORIGINAL."""
    import re
    words = load_json(Path(work) / "words_all.json", [])
    sw = load_json(Path(work) / "swaps.json", {}) or {}
    regs = [re.compile(t["find"], re.I if t.get("ignorecase", True) else 0) for t in sw.get("terms", [])]
    txt, pos = "", []
    for i, w in enumerate(words):
        if txt:
            txt += " "
        pos.append((len(txt), len(txt) + len(w[0]), i)); txt += w[0]
    occ = []
    for r in regs:
        for m in r.finditer(txt):
            ids = [i for a, b, i in pos if a < m.end() and b > m.start()]
            if ids:
                occ.append([words[ids[0]][1], words[ids[-1]][2]])
    return sorted(occ)


def _ocr_linhas(res):
    its = sorted((q[0][0][1], q[0][2][1], q[0][0][0], q[1]) for q in (res or []))
    out = []
    for y0, y1, x, t in its:
        if out and y0 < out[-1][1] - 0.3 * (y1 - y0):
            out[-1][2].append((x, t)); out[-1][1] = max(out[-1][1], y1)
        else:
            out.append([y0, y1, [(x, t)]])
    return [" ".join(t for _, t in sorted(l[2])).strip() for l in out]


def _so_letra(crop):
    """Letra inteira (preenchimento claro perto do contorno) -> máscara bool."""
    from PIL import Image, ImageFilter
    mk = mascara_texto(crop)
    perto = np.array(Image.fromarray((mk * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(9))) > 0
    a = crop.astype(np.int16)
    claro = ((a.min(2) > 170) & ((a.max(2) - a.min(2)) < 60)) | \
        ((a[..., 0] > 200) & (a[..., 1] > 170) & (a[..., 2] < 120))
    return claro & perto


def _recortes_dos_blocos(video, W, H, faixa, blocos, idxs, origem=None, mx=24):
    """Uma passada no vídeo: recorte da faixa da legenda (resolução cheia) no meio de cada bloco pedido.
    origem (dict, opcional) recebe {bloco: (x, y)} — o canto do recorte no vídeo.
    mx = folga para os lados (a caixa de fundo da legenda é mais larga que o texto)."""
    y0, y1 = max(0, faixa[0] - 20), min(H, faixa[1] + 20)
    y1 -= (y1 - y0) % 2
    alvo = {}
    for i in idxs:
        b = blocos[i]
        k = int(round((b["t0"] + b["t1"]) / 2 * 5))
        alvo.setdefault(k, []).append(i)
    out = {}
    if not alvo:
        return out
    cmd = ["ffmpeg", "-v", "error", "-i", video, "-vf", f"fps=5,crop={W}:{y1 - y0}:0:{y0}",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, creationflags=NOWIN)
    n = W * (y1 - y0) * 3
    k, ult = 0, max(alvo)
    try:
        while k <= ult:
            buf = p.stdout.read(n)
            if len(buf) < n:
                break
            if k in alvo:
                fr = np.frombuffer(buf, np.uint8).reshape(y1 - y0, W, 3)
                for i in alvo[k]:
                    bx0, by0, bx1, by1 = blocos[i]["box"]
                    m = 24
                    cy0, cx0 = max(0, by0 - y0 - m), max(0, bx0 - mx)
                    out[i] = fr[cy0:max(0, by1 - y0 + m), cx0:min(W, bx1 + mx)].copy()
                    if origem is not None:
                        origem[i] = (cx0, y0 + cy0)
            k += 1
    finally:
        p.stdout.close(); p.kill(); p.wait()
    return out


def _norm(w):
    import re
    return re.sub(r"[^a-z0-9$%']", "", w.lower().replace("’", "'"))


_CURTAS = {"i", "a", "to", "of", "in", "on", "at", "is", "it", "be", "we", "he", "me", "my", "so", "no",
           "up", "or", "an", "as", "by", "do", "go", "if", "us", "am", "oh", "ok"}


def _pont(palavra, lida):
    """Palavra do áudio com a pontuação final que a legenda mostrava."""
    base = palavra.rstrip(".,!?;:")
    fim = lida[len(lida.rstrip(".,!?;:")):]
    return base + fim


def _corrigir_ocr(linhas, asr):
    """Acerta o texto lido na imagem com as palavras ouvidas no áudio original, sem
    trocar palavra por outra: junta pedaços ("P" "eak" -> "Peak"), conserta letra
    trocada ("aduIt" -> "adult"), descarta lixo e repõe palavra curta perdida no meio.
    linhas = [[token, ...], ...] -> [[token, ...], ...] (mesma quebra de linha)."""
    import difflib
    A = [w[0] for w in asr]
    nA = [_norm(w) for w in A]
    setA = set(nA)
    ratio = lambda x, y: difflib.SequenceMatcher(None, x, y).ratio()

    def estranho(t):
        t = t.strip(".,!?;:\"'")
        return t.isalpha() and not (t.islower() or t.isupper() or t.istitle())
    toks = [(t, li) for li, l in enumerate(linhas) for t in l]
    T, i = [], 0
    while i < len(toks):
        t, li = toks[i]
        feito = False
        # 3 ou 2 pedaços que juntos formam uma palavra ouvida ("Y" "ou", "Honey" "P" "eak")
        for n in (3, 2):
            pedaco = toks[i:i + n]
            if len(pedaco) != n or not all(x[1] == li for x in pedaco) or _norm(t) in setA:
                continue
            # o OCR às vezes repete a letra do corte ("HoneyPe" + "eak"): tenta sem a repetida
            simples = "".join(x[0] for x in pedaco)
            sem_rep = pedaco[0][0]
            for x in pedaco[1:]:
                sem_rep += x[0][1:] if sem_rep and x[0] and sem_rep[-1].lower() == x[0][0].lower() else x[0]
            junto = next((j for j in (simples, sem_rep) if _norm(j) in setA), None)
            if junto:
                T.append((junto, li)); i += n; feito = True
                break
        if feito:
            continue
        # pedaço solto de 1-2 letras grudado na próxima ("P" + "eak")
        if i + 1 < len(toks) and toks[i + 1][1] == li and len(_norm(t)) <= 2 and _norm(t) not in _CURTAS:
            m = _norm(t + toks[i + 1][0])
            if len(m) >= 3 and any(m in x for x in nA):
                T.append((t + toks[i + 1][0], li)); i += 2
                continue
        T.append((t, li)); i += 1
    out = []
    for t, li in T:
        n = _norm(t)
        if not n:
            continue
        if n in setA:
            a_ = A[nA.index(n)]
            out.append((_pont(a_, t) if estranho(t) else t, li))
            continue
        if A:
            j = max(range(len(A)), key=lambda q: ratio(n, nA[q]))
            if len(n) >= 3 and ratio(n, nA[j]) >= 0.75:
                out.append((_pont(A[j], t), li))
                continue
        limpo = t.strip(".,!?;:\"'").replace("'", "").isalpha() or n.replace("$", "").replace("%", "").isdigit()
        if (len(n) >= 3 and limpo) or n in _CURTAS:
            out.append((t, li))
    if A and out:
        nO = [_norm(t) for t, _ in out]
        ops = difflib.SequenceMatcher(None, nO, nA, autojunk=False).get_opcodes()
        res = []
        for k, (op, i1, i2, j1, j2) in enumerate(ops):
            if op != "insert":
                res += out[i1:i2]
            elif 0 < k < len(ops) - 1 and j2 - j1 <= 1 and ops[k - 1][0] == "equal" \
                    and ops[k + 1][0] == "equal" and nA[j1] in _CURTAS:
                res.append((A[j1], res[-1][1] if res else 0))
        out = res
    novas = [[] for _ in linhas]
    for t, li in out:
        novas[li].append(t)
    return [l for l in novas if l]


def _trocar_nomes(linhas_seq, work):
    """Aplica as trocas (mesma regra do áudio) na sequência de linhas de legenda; o
    nome quebrado entre duas linhas/blocos vai inteiro para onde começa."""
    import re
    sw = load_json(Path(work) / "swaps.json", {}) or {}
    regs = [(re.compile(t["find"], re.I if t.get("ignorecase", True) else 0), t["replace"])
            for t in sw.get("terms", [])]
    g, faixas = "", []
    for t in linhas_seq:
        if g:
            g += " "
        faixas.append((len(g), len(g) + len(t))); g += t
    marcas = []
    for r, rep in regs:
        for m in r.finditer(g):
            if not any(m.start() < f and m.end() > s for s, f, _ in marcas):
                marcas.append((m.start(), m.end(), rep))
    novos = []
    for s, f in faixas:
        o, i = "", s
        while i < f:
            mk = next((x for x in marcas if x[0] <= i < x[1]), None)
            if mk:
                if mk[0] == i:
                    o += mk[2]
                i = min(f, mk[1])
            else:
                o += g[i]; i += 1
        novos.append(re.sub(r"\s+", " ", o).strip())
    return novos


def _contorno_px(crop, letra):
    """Espessura do contorno escuro em volta da letra (px)."""
    from PIL import Image, ImageFilter
    a = crop.astype(np.int16)
    esc = a.max(2) < 75
    ant = letra
    fr = []
    for k in range(1, 18):
        d = np.array(Image.fromarray((letra * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(2 * k + 1))) > 0
        anel = d & ~ant
        fr.append((esc & anel).sum() / max(1, anel.sum()))
        ant = d
    # anel a anel, a fração escura sobe (borda suavizada), fica alta no contorno e
    # cai quando sai dele; o contorno acaba onde ela cai abaixo de 85% do pico
    pico = max(fr) if fr else 0
    if pico < 0.6:
        return 0
    k0 = fr.index(pico)
    for k in range(k0, len(fr)):
        if fr[k] < 0.85 * pico:
            return k
    return len(fr)


def _nota_fonte(nome, texto, m):
    """Compara UMA linha da legenda original (máscara das letras) com o mesmo
    texto escrito na fonte: (semelhança da forma 0..1, altura prevista/real,
    tamanho da fonte). A escala é uma só para largura e altura — esticar o
    desenho para caber (como era antes) fazia qualquer fonte "caber" e a
    escolhida saía errada (Open Sans numa legenda em Arial)."""
    from PIL import Image, ImageDraw
    REF = 120
    f = fonte(nome, REF)
    d0 = ImageDraw.Draw(Image.new("L", (1, 1)))
    bb = d0.textbbox((0, 0), texto, font=f)
    im = Image.new("L", (bb[2] - bb[0] + 8, bb[3] - bb[1] + 8))
    ImageDraw.Draw(im).text((4 - bb[0], 4 - bb[1]), texto, font=f, fill=255)
    r = np.asarray(im)
    ry, rx = np.where(r > 127)
    ys, xs = np.where(m)
    if not len(ry) or not len(ys):
        return None
    r = r[ry.min():ry.max() + 1, rx.min():rx.max() + 1]
    mm = m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = mm.shape
    if w < 20 or h < 8:
        return None
    k = w / r.shape[1]
    rh = max(1, int(round(r.shape[0] * k)))
    rr = np.asarray(Image.fromarray(r).resize((w, rh), Image.BICUBIC)) > 127
    folga = 12
    base_ = np.zeros((h + 2 * folga + max(0, rh - h), w), bool)
    base_[folga:folga + h] = mm
    melhor = 0.0
    for dy in range(-8, 9):
        y0 = folga + dy
        if y0 < 0 or y0 + rh > base_.shape[0]:
            continue
        b = np.zeros_like(base_)
        b[y0:y0 + rh] = rr
        melhor = max(melhor, float((base_ & b).sum()) / max(1, int((base_ | b).sum())))
    return melhor, rh / h, REF * k


def _escolher_fonte(amostras):
    """amostras = [(texto de 1 linha, máscara da letra)]. Devolve (fonte,
    {fonte: nota}, tamanho). A nota é a semelhança da forma das letras, com
    desconto quando a altura não bate; o tamanho sai da largura medida."""
    disp = fontes_disponiveis()
    padrao = next((n for n in ("Arial Bold", "Montserrat ExtraBold") if n in disp), next(iter(disp)))
    if not amostras:
        return padrao, {}, 60
    por_fonte = {}
    for nome in disp:
        for k, (texto, m) in enumerate(amostras):
            try:
                r = _nota_fonte(nome, texto, m)
            except Exception:
                r = None
            if r:
                por_fonte.setdefault(nome, {})[k] = r
    if not por_fonte:
        return padrao, {}, 60
    # amostra em que NENHUMA fonte chega perto está suja (pegou o rótulo junto): fora
    boas = [k for k in range(len(amostras))
            if max((v[k][0] for v in por_fonte.values() if k in v), default=0) >= 0.55]
    if not boas:
        boas = list(range(len(amostras)))
    notas, tams = {}, {}
    for nome, v in por_fonte.items():
        rs = [v[k] for k in boas if k in v]
        if not rs:
            continue
        iou = float(np.median([x[0] for x in rs]))
        alt = float(np.median([abs(np.log(x[1])) for x in rs]))
        notas[nome] = round(iou - 0.5 * alt, 4)
        tams[nome] = float(np.median([x[2] for x in rs]))
    if not notas:
        return padrao, {}, 60
    melhor = max(notas, key=notas.get)
    return melhor, notas, int(round(tams[melhor]))


def _medir_contorno_sombra(crop, letra):
    """Contorno e sombra da legenda original, medidos nos pixels em volta das
    letras: para cima e para a esquerda só existe o contorno; para baixo e
    para a direita, contorno + sombra projetada.
    Devolve {"contorno", "dx", "dy", "raio", "forca"} ou None."""
    import cv2
    lt = letra.astype(np.uint8)
    if lt.sum() < 200:
        return None
    lum = crop.astype(np.float32).mean(2)
    dist = cv2.distanceTransform(1 - lt, cv2.DIST_L2, 5)
    longe = (dist > 24) & (dist < 40)
    if longe.sum() < 200:
        return None
    ref = float(np.median(lum[longe]))
    if ref < 70:                             # fundo escuro: não dá para ver contorno nem sombra
        return None
    perfis = {}
    for nome, (dy, dx) in (("cima", (-1, 0)), ("baixo", (1, 0)), ("esq", (0, -1)), ("dir", (0, 1))):
        v = []
        for d in range(1, 21):
            sel = (np.roll(lt, (dy * d, dx * d), (0, 1)) > 0) & (dist > d - 1.2) & (dist < d + 0.4)
            v.append(1 - float(np.median(lum[sel])) / ref if sel.sum() > 30 else None)
        perfis[nome] = v

    def borda(v, nivel):
        """Distância em que o escurecimento cai abaixo de `nivel` (interpolada)."""
        ant = None
        for d, x in enumerate(v, 1):
            if x is None:
                continue
            if d >= 2 and x < nivel:
                if ant is not None and ant[1] > x:
                    return ant[0] + (ant[1] - nivel) / (ant[1] - x) * (d - ant[0])
                return float(d)
            ant = (d, x)
        return None
    c1, c2 = borda(perfis["cima"], 0.5), borda(perfis["esq"], 0.5)
    b1, b2 = borda(perfis["baixo"], 0.5), borda(perfis["dir"], 0.5)
    if c1 is None or c2 is None:
        return None
    cont = (c1 + c2) / 2 - 0.5
    out = {"contorno": max(0.0, cont), "dx": 0.0, "dy": 0.0, "raio": 0.0, "forca": 0.0}
    if b1 is not None and b2 is not None:
        dy, dx = b1 - c1, b2 - c2
        if dx > 1.0 or dy > 1.0:
            q1, q2 = borda(perfis["dir"], 0.75), borda(perfis["dir"], 0.25)
            raio = max(1.0, (q2 - q1) / 1.35) if q1 is not None and q2 is not None and q2 > q1 else 2.0
            forte = [x for x in perfis["dir"][int(c2 + 1):int(c2 + 3)] if x is not None]
            out.update(dx=max(0.0, dx), dy=max(0.0, dy), raio=raio,
                       forca=float(min(1.0, max(forte))) if forte else 0.8)
    return out


def _ocr_linhas_caixas(res):
    """Leitura da imagem em linhas, com a caixa de cada uma:
    [{"y0","y1","x0","x1","toks":[...]}] de cima para baixo (pixels do recorte)."""
    its = []
    for q in (res or []):
        xs = [pt[0] for pt in q[0]]; ys = [pt[1] for pt in q[0]]
        t = str(q[1]).strip()
        if t:
            its.append([min(ys), max(ys), min(xs), max(xs), t])
    its.sort(key=lambda v: ((v[0] + v[1]) / 2, v[2]))
    out = []
    for y0, y1, x0, x1, t in its:
        cy = (y0 + y1) / 2
        if out and out[-1]["y0"] + 0.25 * (out[-1]["y1"] - out[-1]["y0"]) < cy < out[-1]["y1"] - 0.25 * (
                out[-1]["y1"] - out[-1]["y0"]):
            l = out[-1]
            l["segs"].append((x0, t)); l["x0"] = min(l["x0"], x0); l["x1"] = max(l["x1"], x1)
            l["y0"] = min(l["y0"], y0); l["y1"] = max(l["y1"], y1)
        else:
            out.append({"y0": y0, "y1": y1, "x0": x0, "x1": x1, "segs": [(x0, t)]})
    for l in out:
        l["toks"] = " ".join(t for _, t in sorted(l["segs"])).split()
        del l["segs"]
    return [l for l in out if l["toks"]]


def _caixa_de_fundo(crop, letra, ret, cont):
    """A legenda tem uma caixa de cor chapada atrás do texto? Olha o recorte em
    resolução cheia: o fundo em volta das letras tem de ser uma cor só E acabar
    numa borda (em cima e embaixo) onde a imagem muda. Fundo escuro de uma cena
    escura, ou o rótulo do pote atrás do texto, NÃO é caixa — desenhar uma ali
    deixava uma tarja que a legenda original não tem.
    ret = (x0, y0, x1, y1) do texto no recorte. Devolve None ou
    {"tipo": "solida", "cor": [r,g,b], "ret": [x0,y0,x1,y1] no recorte, "raio": px}."""
    from PIL import Image, ImageFilter
    h, w = crop.shape[:2]
    x0, y0, x1, y1 = [int(v) for v in ret]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 - x0 < 20 or y1 - y0 < 10:
        return None
    k = int(cont) + 4
    gorda = np.array(Image.fromarray((letra * 255).astype(np.uint8)).filter(
        ImageFilter.MaxFilter(2 * k + 1))) > 0
    a = crop.astype(np.int16)
    dentro = a[y0:y1, x0:x1][~gorda[y0:y1, x0:x1]]
    if len(dentro) < 200:
        return None
    cor = np.median(dentro, 0)
    igual = np.abs(a - cor).max(2) < 22                 # pixels na cor do fundo
    if (igual[y0:y1, x0:x1] | gorda[y0:y1, x0:x1]).mean() < 0.97:
        return None                                      # fundo não é uma cor só
    livre = igual | gorda

    def cheia(fatia):
        return fatia.size > 0 and fatia.mean() >= 0.94
    limite = int(1.6 * max(20, (y1 - y0) / max(1, round((y1 - y0) / 80.0))))
    t, b_, l, r = y0, y1, x0, x1
    while t > 0 and y0 - t < limite and cheia(livre[t - 1, x0:x1]):
        t -= 1
    while b_ < h and b_ - y1 < limite and cheia(livre[b_, x0:x1]):
        b_ += 1
    while l > 0 and x0 - l < limite and cheia(livre[t:b_, l - 1]):
        l -= 1
    while r < w and r - x1 < limite and cheia(livre[t:b_, r]):
        r += 1
    # borda de verdade: logo depois da caixa a imagem é outra (nos dois lados de cima/baixo)
    def muda(fatia):
        return fatia.size > 0 and fatia.mean() < 0.45
    em_cima = t > 0 and y0 - t < limite and muda(igual[max(0, t - 4):t, x0:x1])
    embaixo = b_ < h and b_ - y1 < limite and muda(igual[b_:min(h, b_ + 4), x0:x1])
    if not (em_cima and embaixo):
        return None
    if (t == 0 or b_ == h) or min(y0 - t, b_ - y1) < 3:
        return None
    # canto arredondado: quantos pixels da primeira linha da caixa não são dela
    lin = igual[t + 1, l:r]
    raio = 0
    while raio < len(lin) // 3 and not lin[raio]:
        raio += 1
    return {"tipo": "solida", "cor": [int(v) for v in cor], "ret": [int(l), int(t), int(r), int(b_)],
            "raio": int(raio if raio >= 3 else max(4, 0.12 * (b_ - t)))}


def _cor_da_letra(crop, letra):
    px = crop[letra]
    if len(px) < 50:
        return [255, 255, 255]
    c = np.median(px, 0)
    if c.min() > 215:
        return [255, 255, 255]
    return [int(v) for v in c]


def _max_linhas(contagens):
    """Maior número de linhas que a VSL usa DE VERDADE: o que aparece em pelo
    menos 3% das legendas (uma leitura errada com 3 linhas não vira regra)."""
    tot = sum(contagens.values())
    m = 1
    for n_, q in contagens.items():
        if n_ >= 1 and q >= max(3, 0.03 * tot):
            m = max(m, n_)
    return m


def cmd_legendas(a):
    import re, difflib
    import legtexto
    proj = Path(a.proj)
    P = load_json(proj / "planos.json")
    video, W, H, dur = P["video"], P["w"], P["h"], P["dur"]
    chave = f"{video}|{os.path.getsize(video)}|{os.path.getmtime(video)}"
    cache = load_json(proj / "_blocos.json", {}) or {}
    if cache.get("chave") == chave and cache.get("exato") == 1:
        blocos, faixa = cache["blocos"], cache["faixa"]
    else:
        if cache.get("chave") == chave:
            blocos, faixa = cache["blocos"], cache["faixa"]        # análise antiga: só acerta os tempos
        else:
            blocos, faixa = detectar_blocos(video, W, H, dur, 0.0, 0.42)
        blocos = blocos_no_quadro(video, float(P["fps"]), W, H, blocos, faixa,
                                  on_prog=lambda f: prog(0.42 + 0.08 * f, "acertando as legendas no quadro"))
        save_json(proj / "_blocos.json", {"chave": chave, "blocos": blocos, "faixa": faixa, "exato": 1})
    blocos = json.loads(json.dumps(blocos))
    prog(0.52, f"{len(blocos)} blocos de legenda")
    jan = []
    for p in sorted((p for p in P["planos"] if p.get("pote")), key=lambda p: p["t0"]):
        if jan and p["t0"] - jan[-1][1] < 0.15:
            jan[-1][1] = max(jan[-1][1], p["t1"])
        else:
            jan.append([p["t0"], p["t1"]])
    sw = load_json(Path(a.work) / "swaps.json", {}) or {}
    termos = sw.get("terms", [])
    # O QUE FOI FALADO manda no texto da legenda (pedido do usuário: áudio e
    # transcrição acima de tudo). A leitura da imagem só diz quais palavras
    # cada legenda mostra e onde ela quebra a linha.
    words = legtexto.juntar_tokens(load_json(Path(a.work) / "words_all.json", []))
    if not words:
        raise SystemExit("não achei a transcrição palavra por palavra (words_all.json): "
                         "prepare o áudio na aba VSL antes de analisar as legendas")
    vocab = {legtexto.norm(w[0]).strip("'") for w in words}
    try:
        vocab |= {legtexto.norm(x).strip("'") for x in
                  (Path(a.work) / "transcript.txt").read_text("utf-8").split()}
    except OSError:
        pass
    # onde o nome antigo é FALADO (pela transcrição palavra por palavra, tolerando grafia)
    toks_fala = [w[0] for w in words]
    occ = []
    _n, _tinha = legtexto.trocar_nomes(toks_fala, termos)
    for j, tem in enumerate(_tinha):
        if tem:
            if occ and words[j][1] - occ[-1][1] < 0.6:
                occ[-1][1] = words[j][2]
            else:
                occ.append([words[j][1], words[j][2]])

    def toca(b):
        return [j for j in jan if b["t1"] > j[0] + 0.05 and b["t0"] < j[1] - 0.05]

    def perto(b):
        return any(o[0] - 3 < b["t1"] and o[1] + 3 > b["t0"] for o in occ)
    quero = {i for i, b in enumerate(blocos) if toca(b) or perto(b)}
    quero |= {i + d for i in list(quero) for d in (-1, 1) if 0 <= i + d < len(blocos)}
    um = [i for i, b in enumerate(blocos) if len(b["linhas"]) == 1 and not b["estilo"]["caixa"]
          and b["t1"] - b["t0"] > 0.6]
    amostra_ids = set(um[:: max(1, len(um) // 16)][:16])
    prog(0.55, f"lendo {len(quero | amostra_ids)} legendas")
    origem = {}
    crops = _recortes_dos_blocos(video, W, H, faixa, blocos, sorted(quero | amostra_ids),
                                 origem=origem, mx=int(W * 0.09))
    from rapidocr_onnxruntime import RapidOCR
    ocr = RapidOCR()
    lidos = {}
    for n_, i in enumerate(sorted(crops)):
        letra = _so_letra(crops[i])
        img = np.where(letra, 0, 255).astype(np.uint8)
        try:
            res, _ = ocr(np.stack([img] * 3, -1))
        except Exception:
            res = None
        lidos[i] = (_ocr_linhas_caixas(res), letra, crops[i])
        if n_ % 10 == 0:
            prog(0.55 + 0.30 * n_ / max(1, len(crops)), f"lendo legendas {n_}/{len(crops)}")
    prog(0.86, "casando as legendas com o que foi falado")
    entrada = [{"t0": b["t0"], "t1": b["t1"], "npix": len(b["linhas"]),
                "linhas": [l["toks"] for l in lidos[i][0]] if i in lidos else []}
               for i, b in enumerate(blocos)]
    al = legtexto.alinhar_blocos(entrada, words, vocab=vocab)
    pont = legtexto.estilo_do_texto(entrada)["pontuacao"]
    # texto original (falado) e novo (com o nome trocado), na ordem do vídeo
    ordem = sorted((i for i in lidos if i in quero), key=lambda i: blocos[i]["t0"])
    seq, dono = [], []
    for i in ordem:
        orig = legtexto.texto_das_linhas(al[i]["linhas"], pont)
        blocos[i]["linhas_txt"] = orig
        blocos[i]["texto"] = " ".join(orig)
        blocos[i]["lido"] = [" ".join(l["toks"]) for l in lidos[i][0]]
        for l in orig:
            seq.append(l); dono.append(i)
    novas, tinha = legtexto.trocar_nomes(seq, termos)
    for i in ordem:
        blocos[i]["linhas_novas"] = [t for t, d in zip(novas, dono) if d == i and t]
        blocos[i]["texto_novo"] = " ".join(blocos[i]["linhas_novas"])
        blocos[i]["mudou"] = any(m for m, d in zip(tinha, dono) if d == i)
    # geometria de cada legenda: as linhas que a leitura achou E que casam com a fala
    # (o rótulo do pote lido como "legenda" não entra na caixa nem no estilo)
    amostras, conts, cores, medidas = [], [], [], []
    alt_lin, passos, largs = [], [], []
    centros = {}                             # n de linhas -> [cy]
    for i in sorted(lidos):
        linhas_ocr, letra, crop = lidos[i]
        ox, oy = origem.get(i, (0, 0))
        # linha "boa" = a maior parte das letras lidas está no que foi falado
        # naquela legenda ("Sentinel'Honey F Peak" é legenda; "Vletary Suppemcnt"
        # é o rótulo do pote lido junto)
        fala = "".join(legtexto.letras(words[it["j"]][0]) for l in al[i]["linhas"] for it in l
                       if it.get("j") is not None)
        boas = []
        for l in linhas_ocr:
            lt_ = "".join(legtexto.letras(t) for t in l["toks"])
            if len(lt_) < 2 or not fala:
                continue
            sm_ = difflib.SequenceMatcher(None, lt_, fala, autojunk=False)
            casam = sum(n3 for _a, _b, n3 in sm_.get_matching_blocks() if n3 >= 3)
            if casam >= 0.6 * len(lt_):
                boas.append(l)
        if not boas:
            continue
        b = blocos[i]
        rx0, ry0 = min(l["x0"] for l in boas), min(l["y0"] for l in boas)
        rx1, ry1 = max(l["x1"] for l in boas), max(l["y1"] for l in boas)
        # caixa do texto pelas LETRAS dentro das linhas boas (a caixa do leitor tem folga)
        sub = letra[int(max(0, ry0)):int(ry1) + 1, int(max(0, rx0)):int(rx1) + 1]
        ys, xs = np.where(sub)
        if len(xs) < 40:
            continue
        tx0, ty0 = int(max(0, rx0)) + int(xs.min()), int(max(0, ry0)) + int(ys.min())
        tx1, ty1 = int(max(0, rx0)) + int(xs.max()) + 1, int(max(0, ry0)) + int(ys.max()) + 1
        b["cap_box"] = [ox + tx0, oy + ty0, ox + tx1, oy + ty1]
        b["cap_linhas"] = len(boas)
        largs.append(tx1 - tx0)
        centros.setdefault(len(boas), []).append((oy + ty0 + oy + ty1) / 2)
        if len(boas) >= 2:
            cs = [(l["y0"] + l["y1"]) / 2 for l in boas]
            passos += [cs[k + 1] - cs[k] for k in range(len(cs) - 1)]
        cont_i = _contorno_px(crop, letra)
        try:
            ms = _medir_contorno_sombra(crop, letra)
        except Exception:
            ms = None
        if ms:
            medidas.append(ms)
        cx_ = None
        try:
            cx_ = _caixa_de_fundo(crop, letra, (tx0, ty0, tx1, ty1), cont_i or 4)
        except Exception:
            cx_ = None
        if cx_:
            r0 = cx_["ret"]
            cx_["ret"] = [ox + r0[0], oy + r0[1], ox + r0[2], oy + r0[3]]
        b["estilo"] = {"caixa": cx_}
        # amostra de fonte: linha lida igual à fala, sem caixa de fundo
        if cx_ is None and letra.sum() > 80:
            conts.append(cont_i); cores.append(_cor_da_letra(crop, letra))
            for l, tl in zip(boas, al[i]["linhas"] if len(boas) == len(al[i]["linhas"]) else []):
                lido_txt = " ".join(l["toks"])
                falado = " ".join(words[it["j"]][0] for it in tl if it.get("j") is not None)
                if legtexto.letras(lido_txt) != legtexto.letras(falado) or len(legtexto.letras(lido_txt)) < 6:
                    continue
                m = np.zeros_like(letra)
                ya, yb = int(max(0, l["y0"] - 2)), int(l["y1"] + 3)
                xa, xb = int(max(0, l["x0"] - 2)), int(l["x1"] + 3)
                m[ya:yb, xa:xb] = letra[ya:yb, xa:xb]
                if m.sum() > 80:
                    ys2 = np.where(m.any(1))[0]
                    alt_lin.append(int(ys2.max() - ys2.min() + 1))
                    amostras.append((legtexto.texto_das_linhas([tl], pont)[0], m))
    prog(0.92, "comparando fontes com a legenda original")
    amostras = amostras[:: max(1, len(amostras) // 14)][:14]
    nome_fonte, notas, tam = _escolher_fonte(amostras)
    cont = int(np.median(conts)) if conts else max(2, round(tam * 0.06))
    cor = [int(v) for v in np.median(np.array(cores), 0)] if cores else [255, 255, 255]
    if min(cor) > 215:
        cor = [255, 255, 255]
    contagens = {}
    for i in ordem:
        nl = blocos[i].get("cap_linhas")
        if nl:
            contagens[nl] = contagens.get(nl, 0) + 1
    if not contagens:
        for b in blocos:
            contagens[len(b["linhas"])] = contagens.get(len(b["linhas"]), 0) + 1
    max_l = _max_linhas(contagens)
    if not passos:
        passos = [b["linhas"][1][0] - b["linhas"][0][0] for b in blocos if len(b["linhas"]) >= 2]
    sombra = {}
    if len(medidas) >= 3:
        md = lambda k: float(np.median([m[k] for m in medidas]))
        cont = int(round(md("contorno")))
        tem = [m for m in medidas if m["forca"] > 0.25]
        if len(tem) * 2 >= len(medidas):
            ms_ = lambda k: float(np.median([m[k] for m in tem]))
            sombra = {"sombra_dx": round(ms_("dx"), 1), "sombra_dy": round(ms_("dy"), 1),
                      "sombra_raio": round(ms_("raio"), 1), "sombra_forca": round(ms_("forca"), 2)}
        else:
            sombra = {"sombra_forca": 0.0}
    base = {"fonte": nome_fonte, "tamanho": tam, **sombra,
            "passo": float(np.median(passos)) if passos else round(tam * 1.15),
            "largura_max": float(max(np.percentile(largs, 97), W * 0.5)) if largs else W * 0.86,
            "cor": cor, "contorno": cont, "sombra": sombra.get("sombra_forca", 1) > 0,
            "max_linhas": int(max_l),
            "centros": {str(k): float(np.median(v)) for k, v in centros.items()}}
    # Onde apagar a legenda antiga: a faixa em que as legendas desta VSL ficam
    # (centro e altura medidos), não só as linhas que a leitura achou — uma
    # linha que a leitura perdeu ficava inteira na tela, por baixo da nova.
    cy_g = base["centros"].get(str(max_l)) or (base["centros"].get("1") if base["centros"] else None)
    if cy_g is not None:
        meia = base["passo"] * max_l / 2 + 0.15 * base["passo"]
        for i in ordem:
            b = blocos[i]
            if (b.get("estilo") or {}).get("caixa"):
                continue
            x0, y0, x1, y1 = b.get("cap_box") or b["box"]
            dx0, dx1 = b["box"][0], b["box"][2]
            b["apagar_box"] = [int(max(W * 0.02, min(x0, dx0))), int(min(y0, cy_g - meia)),
                               int(min(W * 0.98, max(x1, dx1))), int(max(y1, cy_g + meia))]
    render = []
    for i in ordem:
        b = blocos[i]
        tx, novo = b.get("texto", ""), b.get("texto_novo", "")
        if not novo:
            continue
        mudou = bool(b.get("mudou"))
        item = {"texto": novo, "linhas": b.get("linhas_novas") or [novo], "original": tx, "bloco": i,
                "mudou": mudou}
        # dentro da cena de pote o quadro é o vídeo novo (sem legenda): desenha a
        # legenda. Fora dela a legenda original continua na imagem: só mexe
        # quando o nome antigo está escrito — aí apaga a antiga e escreve a nova.
        # Os dois pedaços NUNCA se sobrepõem (a placa que apaga a legenda é feita
        # do vídeo original; por cima de uma cena de pote ela trazia o pote antigo).
        dentro = []
        for j0, j1 in toca(b):
            t0, t1 = max(b["t0"], j0), min(b["t1"], j1)
            if t1 - t0 > 0.1:
                dentro.append([t0, t1])
                render.append(dict(item, t0=round(t0, 5), t1=round(t1, 5), cobrir=False,
                                   motivo="cena de pote"))
        if mudou:
            t = b["t0"]
            for t0, t1 in sorted(dentro) + [[b["t1"], b["t1"]]]:
                if t0 - t > 0.1:
                    render.append(dict(item, t0=round(t, 5), t1=round(t0, 5), cobrir=True,
                                       motivo="nome antigo na legenda"))
                t = max(t, t1)
    render.sort(key=lambda r: r["t0"])
    # nenhuma legenda refeita pode continuar com o nome antigo
    sobras = legtexto.sobras_do_nome(" ".join(r["texto"] for r in render), termos)
    save_json(proj / "legendas.json", {"faixa": faixa, "blocos": blocos, "estilo": base,
                                       "notas_fontes": notas, "fontes": list(fontes_disponiveis()),
                                       "janelas": jan, "ocorrencias": occ, "render": render,
                                       "sobras_nome": sobras, "texto_do_audio": True})
    for sb in sobras[:10]:
        print(f"  ATENÇÃO: o nome antigo continua numa legenda: “{sb}”", flush=True)
    cob = sum(r["cobrir"] for r in render)
    print(f"OK blocos={len(blocos)} lidos={len(lidos)} desenhar={len(render)} cobrir={cob} "
          f"fonte={nome_fonte} tam={tam} contorno={cont} linhas_max={max_l} sobras={len(sobras)}", flush=True)


def estilo_do_bloco(L, r):
    """Estilo final de um trecho: o da legenda ORIGINAL (fonte, tamanho,
    contorno, cor, número de linhas) na posição em que ela estava."""
    e = dict(L["estilo"])
    b = L["blocos"][r["bloco"]]
    x0, y0, x1, y1 = b.get("cap_box") or b["box"]
    e["cx"] = (x0 + x1) / 2
    e["cy"] = (y0 + y1) / 2
    # a leitura perdeu uma linha da legenda original: o centro medido está
    # torto. Vale o centro que as legendas com esse número de linhas usam.
    nl = len([l for l in (r.get("linhas") or []) if l])
    if b.get("cap_linhas") and nl and nl != b["cap_linhas"]:
        c = (e.get("centros") or {}).get(str(nl))
        if c is not None:
            e["cy"] = float(c)
    if not b.get("cap_box"):                 # legenda que a leitura não achou: caixa do detector
        c = (e.get("centros") or {}).get(str(nl))
        if c is not None:
            e["cy"] = float(c)
    e["cy"] += float(e.get("cy_ajuste", 0))
    cx_ = (b.get("estilo") or {}).get("caixa")
    if cx_ and cx_.get("tipo") == "solida" and not e.get("sem_caixa"):
        e["caixa"] = cx_
        e["contorno"] = 0
        e["sombra"] = False
        if cx_.get("ret"):
            e["largura_max"] = max(60.0, (cx_["ret"][2] - cx_["ret"][0]) - 0.5 * e["tamanho"])
            e["cx"] = (cx_["ret"][0] + cx_["ret"][2]) / 2
    e.update(r.get("ajuste", {}))
    return e


def cmd_previa(a):
    """Lado a lado: legenda original x nova (a velha apagada), para conferir o estilo."""
    from PIL import Image, ImageFilter
    proj = Path(a.proj)
    P = load_json(proj / "planos.json"); L = load_json(proj / "legendas.json")
    W, H, video = P["w"], P["h"], P["video"]
    rs = [r for r in L.get("render", []) if r.get("texto")]
    muda = [r for r in rs if r["texto"] != r.get("original")]
    igual = [r for r in rs if r["texto"] == r.get("original")]
    rs = muda[:4] + igual[:: max(1, len(igual) // 3)][:6 - min(4, len(muda))]
    tiles = []
    (proj / "_previa").mkdir(exist_ok=True)
    for k, r in enumerate(rs[:6]):
        b = L["blocos"][r["bloco"]]
        t = (b["t0"] + b["t1"]) / 2
        q = run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1",
                 "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
        if len(q.stdout) < W * H * 3:
            continue
        fr = Image.frombytes("RGB", (W, H), q.stdout[: W * H * 3])
        e = estilo_do_bloco(L, r)
        png = proj / "_previa" / f"p{k}.png"
        render_legenda(r.get("linhas") or r["texto"], e, W, H, png)
        x0, y0, x1, y1 = b["box"]
        m = int(H * 0.012)
        limpo = fr.copy()
        caixa = (max(0, x0 - m), max(0, y0 - m), min(W, x1 + m), min(H, y1 + m))
        limpo.paste(fr.crop(caixa).filter(ImageFilter.GaussianBlur(28)), caixa[:2])
        pad = int(H * 0.05)
        reg = (0, max(0, y0 - pad), W, min(H, y1 + pad))
        orig = fr.crop(reg)
        novo = Image.alpha_composite(limpo.convert("RGBA"), Image.open(png)).crop(reg)
        tiles.append((orig, novo))
    if not tiles:
        print("OK previa vazia", flush=True)
        return
    tw = 540
    rows = []
    for o, nv in tiles:
        s = tw / o.width
        o = o.resize((tw, int(o.height * s))); nv = nv.convert("RGB").resize((tw, int(nv.height * s)))
        row = Image.new("RGB", (tw * 2 + 8, o.height), (30, 30, 30))
        row.paste(o, (0, 0)); row.paste(nv, (tw + 8, 0)); rows.append(row)
    out = Image.new("RGB", (tw * 2 + 8, sum(r.height + 8 for r in rows)), (30, 30, 30))
    y = 0
    for r in rows:
        out.paste(r, (0, y)); y += r.height + 8
    out.save(proj / "previa_legendas.jpg", quality=88)
    print("OK previa", flush=True)


# --------------------------------------------------------------------------
# montar: vídeo final + XML
# --------------------------------------------------------------------------
def codificador(W, H, fps_f):
    """Codificador H.264 mais rápido que funciona NESTA máquina e NESTE
    tamanho: o da placa de vídeo (AMD/NVIDIA) quando existe, senão o x264 em
    modo rápido. A montagem de uma VSL de 15 min levava 12 min só no x264
    'medium'; o vídeo final é para conferir e subir, o corte fino sai do XML."""
    testes = (
        ["h264_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", "18", "-qp_p", "20", "-qp_b", "22"],
        ["h264_nvenc", "-preset", "p5", "-rc", "constqp", "-qp", "19"],
    )
    if os.environ.get("VSL_ENCODER", "") != "x264":
        for enc in testes:
            try:
                r = run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c=gray:s={W}x{H}:r={fps_f}",
                         "-frames:v", "6", "-c:v", *enc, "-pix_fmt", "yuv420p", "-f", "null", "-"],
                        capture_output=True, timeout=40)
                if r.returncode == 0:
                    return enc
            except Exception:
                pass
    return ["libx264", "-crf", "18", "-preset", "veryfast"]


def _opcao_filtro_em_arquivo():
    """Como passar o filtro por arquivo: "-/filter_complex" no FFmpeg 7 em
    diante (o da skill é o 7.1); "-filter_complex_script" nos anteriores."""
    try:
        import re
        r = run(["ffmpeg", "-version"], capture_output=True, text=True)
        m = re.search(r"ffmpeg version n?(\d+)\.", r.stdout or "")
        if m and int(m.group(1)) < 7:
            return ["-filter_complex_script"]
    except Exception:
        pass
    return ["-/filter_complex"]


def _dur(p):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p],
            capture_output=True, text=True)
    return float(r.stdout.strip())


def _plano_montagem(proj):
    """b-rolls finais: cada plano marcado usa o vídeo aprovado do seu grupo."""
    P = garantir_cortes_exatos(proj); G = load_json(proj / "grupos.json", {}) or {}
    brolls, faltam = [], []
    for p in P["planos"]:
        if not p.get("pote"):
            continue
        g = G.get(p.get("grupo") or f"P{p['id']}", {})
        v = g.get("video")
        if v and os.path.exists(v) and g.get("aprovado"):
            brolls.append({"file": v, "t0": p["t0"], "t1": p["t1"], "nome": p.get("grupo") or f"P{p['id']}",
                           "ss": float(g.get("ss", 0))})
        else:
            faltam.append(p)
    # planos vizinhos do mesmo grupo viram um trecho só (sem pulo no meio)
    brolls.sort(key=lambda b: b["t0"])
    junto = []
    for b in brolls:
        if junto and junto[-1]["file"] == b["file"] and b["t0"] - junto[-1]["t1"] < 0.05:
            junto[-1]["t1"] = b["t1"]
        else:
            junto.append(dict(b))
    return P, junto, faltam


def cmd_montar(a):
    proj = Path(a.proj).resolve()
    a.audio = os.path.abspath(a.audio); a.saida = os.path.abspath(a.saida)
    if a.xml:
        a.xml = os.path.abspath(a.xml)
    P, brolls, faltam = _plano_montagem(proj)
    W, H, video = P["w"], P["h"], P["video"]
    # lettering animado da cena original por cima do b-roll (preço, número, chamada)
    G_ = load_json(proj / "grupos.json", {}) or {}
    V_ = load_json(proj / "visao.json", {}) or {}

    def texto_let(b):
        """Lettering deste trecho: o que foi lido NELE; senão, o do grupo."""
        for x in (V_.get(b["nome"]) or {}).get("lettering_planos") or []:
            if x["t0"] < b["t1"] - 0.05 and x["t1"] > b["t0"] + 0.05:
                return x["texto"]
        return (G_.get(b["nome"]) or {}).get("lettering") or ""
    com_let = [b for b in brolls if texto_let(b)]
    for i, b in enumerate(com_let):
        prog(0.01 + 0.03 * i / len(com_let), f"lettering da cena {b['nome']}")
        fps_ = float(P["fps"])
        f0_, f1_ = int(round(b["t0"] * fps_)), int(round(b["t1"] * fps_))
        dst = proj / "lettering" / f"{b['nome']}_{f0_}_{f1_}_v2.mp4"
        try:
            feito = dst.exists() and dst.stat().st_mtime >= os.path.getmtime(b["file"])
            if not feito:
                feito = compor_lettering(video, fps_, f0_, f1_, b["file"], float(b.get("ss", 0)),
                                         W, H, texto_let(b), dst)
            if feito:
                b["file"], b["ss"], b["lettering"] = str(dst), 0.0, True
                print(f"  lettering “{texto_let(b)}” refeito sobre {b['nome']} "
                      f"({(f1_ - f0_) / fps_:.1f} s)", flush=True)
            else:
                print(f"  lettering de {b['nome']} não foi achado no trecho: ficou sem", flush=True)
        except Exception as e:
            print(f"  lettering de {b['nome']} falhou: {str(e)[:120]}", flush=True)
    L = load_json(proj / "legendas.json", {}) or {}
    capdir = proj / "legendas_png"
    if capdir.exists():
        shutil.rmtree(capdir, ignore_errors=True)
    capdir.mkdir(parents=True, exist_ok=True)
    fps_ = float(P["fps"])
    qd_ = lambda t: int(round(t * fps_))
    # Onde o quadro é REALMENTE o vídeo novo (em quadros). A legenda refeita
    # entra ali sem apagar nada (o vídeo novo não tem legenda). Fora dali o
    # quadro é o original, com a legenda antiga gravada: só mexe quando ela
    # mostra o nome antigo — apaga e escreve a nova. Cena de pote que ficou sem
    # vídeo aprovado é quadro original: escrever por cima dava legenda dobrada.
    cob = []
    for b in sorted(brolls, key=lambda b: b["t0"]):
        f0, f1 = qd_(b["t0"]), qd_(b["t1"])
        if cob and f0 <= cob[-1][1]:
            cob[-1][1] = max(cob[-1][1], f1)
        elif f1 > f0:
            cob.append([f0, f1])

    def partes(f0, f1):
        dentro, fora, t = [], [], f0
        for c0, c1 in cob:
            a0, a1 = max(f0, c0), min(f1, c1)
            if a1 <= a0:
                continue
            if a0 > t:
                fora.append((t, a0))
            dentro.append((a0, a1)); t = max(t, a1)
        if t < f1:
            fora.append((t, f1))
        return dentro, fora
    pngs, capas = [], []
    cont_ = int((L.get("estilo") or {}).get("contorno", 6) or 6)
    tam_ = int((L.get("estilo") or {}).get("tamanho", 72) or 72)
    for k, r in enumerate(L.get("render", [])):
        if r.get("desligado") or not r.get("texto"):
            continue
        mudou = r.get("mudou", r["texto"] != r.get("original"))
        dentro, fora = partes(qd_(r["t0"]), qd_(r["t1"]))
        if not mudou:
            fora = []                        # legenda original igual: já está na imagem
        if not dentro and not fora:
            continue
        b = L["blocos"][r["bloco"]]
        cx = (b.get("estilo") or {}).get("caixa")
        solida = bool(cx and cx.get("tipo") == "solida" and cx.get("ret"))
        e = estilo_do_bloco(L, r)
        png = capdir / f"L{k:04d}_{int(r['t0'] * 100)}.png"
        if dentro:
            render_legenda(r.get("linhas") or r["texto"], e, W, H, png)
            pngs += [{"file": str(png), "t0": a0 / fps_, "t1": a1 / fps_} for a0, a1 in dentro]
        if fora:
            png_f = png
            if solida or not dentro:         # a caixa original continua na imagem: só o texto
                png_f = capdir / f"L{k:04d}_{int(r['t0'] * 100)}_s.png"
                render_legenda(r.get("linhas") or r["texto"], dict(e, caixa_pronta=True), W, H, png_f)
            pngs += [{"file": str(png_f), "t0": a0 / fps_, "t1": a1 / fps_} for a0, a1 in fora]
            x0, y0, x1, y1 = b.get("cap_box") or b["box"]
            if not solida and b.get("apagar_box"):
                x0, y0, x1, y1 = b["apagar_box"]
            m = cont_ + max(3, tam_ // 14) + 8
            if solida:
                rx0, ry0, rx1, ry1 = cx["ret"]
                cbox = [max(rx0 + 3, x0 - m), max(ry0 + 3, y0 - m), min(rx1 - 3, x1 + m), min(ry1 - 3, y1 + m)]
            else:
                cbox = [max(0, x0 - m), max(0, y0 - m), min(W, x1 + m), min(H, y1 + m)]
            capas += [{"t0": a0 / fps_, "t1": a1 / fps_, "f0": a0, "f1": a1, "box": [int(v) for v in cbox],
                       "caixa": cx if solida else None} for a0, a1 in fora]
    # legenda antiga FORA das cenas de pote: placa limpa (clipe do vídeo original
    # com a legenda apagada) — também vai para o XML do Premiere
    placas, capas_caixa = [], []
    for i, c in enumerate(capas):
        cx = c.get("caixa")
        f0_, f1_ = c["f0"], c["f1"]
        if f1_ <= f0_:
            continue
        prog(0.02 + 0.02 * i / max(1, len(capas)), "apagando a legenda antiga")
        bx = c["box"]
        dst = proj / "placas" / f"placa3_{f0_}_{f1_}_{bx[0]}_{bx[1]}_{bx[2]}_{bx[3]}.mp4"
        try:
            if dst.exists() or compor_placa(video, fps_, f0_, f1_, bx, W, H, cont_, dst,
                                            cor=cx["cor"] if cx else None, tam=tam_):
                placas.append({"file": str(dst), "t0": f0_ / fps_, "t1": f1_ / fps_, "ss": 0.0,
                               "nome": "legenda", "rotulo": "LEGENDA LIMPA"})
            else:
                capas_caixa.append(c)
        except Exception as e:
            print(f"  placa de legenda em {c['t0']:.1f}s falhou ({str(e)[:100]}): usando a capa antiga", flush=True)
            capas_caixa.append(c)
    n_brolls = len(brolls)
    brolls = sorted(brolls + placas, key=lambda b: b["t0"])
    capas = capas_caixa
    tmp = str(Path(a.saida).with_name("_montando_" + Path(a.saida).name))
    # ---- filtro (mesma receita do compose.py usado nas entregas) ----
    # Caminhos RELATIVOS à pasta do projeto (o ffmpeg roda de dentro dela). Com
    # caminho completo em cada uma das 150+ legendas o comando passava do
    # limite do Windows (32 mil caracteres) em pasta de nome comprido e a
    # montagem morria com "o nome do arquivo ou a extensão é muito grande".
    def curto(c):
        try:
            r = os.path.relpath(c, proj)
            return r if not r.startswith("..") else c
        except ValueError:
            return c
    args = ["ffmpeg", "-v", "error", "-stats", "-y", "-i", video, "-i", a.audio]
    f, n = ["[0:v]setsar=1,format=yuv420p[b0]"], 2
    last = "b0"
    # Tudo em QUADROS, não em milésimos. Antes o b-roll ligava por tempo
    # arredondado ("between(t,3.367,...)" para o quadro 101, que está em
    # 3.36667 s) e começava com o carimbo de tempo igual ao do vídeo-base: em
    # várias cenas o primeiro quadro saía sem o b-roll — 1 quadro do pote
    # antigo aparecendo. Agora liga pelo número do quadro, e os quadros do
    # b-roll ficam meio quadro ANTES dos do vídeo-base (sempre há um pronto).
    FPS = float(P["fps"])
    fps_f = "30000/1001" if abs(FPS - 29.97) < 0.01 else ("24000/1001" if abs(FPS - 23.976) < 0.01
                                                             else f"{FPS:g}")
    qd = lambda t: int(round(t * FPS))
    for k, b in enumerate(brolls):
        f0, f1 = qd(b["t0"]), qd(b["t1"])
        nq = max(1, f1 - f0); d = nq / FPS
        ss = b.get("ss", 0.0); cd = _dur(b["file"]) - 0.05 - ss
        # Quadro j do trecho no quadro f0+j do vídeo, 4 ms adiantado e em base de
        # tempo de microssegundos. "Meio quadro antes" (versão anterior) era
        # arredondado pela base de 1/30 s e o trecho inteiro andava 1 quadro
        # adiantado: invisível num b-roll, mas a placa de legenda mostrava o
        # quadro seguinte (medido) e furava o corte de cena.
        ini = f"settb=AVTB,setpts=(N+{f0})/({fps_f})/TB-0.004/TB"
        if d <= cd:
            args += ["-ss", f"{ss:.3f}", "-t", f"{d + 0.5:.3f}", "-i", curto(b["file"])]
            f.append(f"[{n}:v]fps={fps_f},trim=end_frame={nq + 1},{ini},"
                     f"scale={W}:{H}:flags=lanczos,setsar=1[v{k}]")
        else:
            fac = (d + 2 / FPS) / cd
            args += ["-ss", f"{ss:.3f}", "-i", curto(b["file"])]
            f.append(f"[{n}:v]setpts=(PTS-STARTPTS)*{fac:.5f},fps={fps_f},trim=end_frame={nq + 1},"
                     f"{ini},scale={W}:{H}:flags=lanczos,setsar=1[v{k}]")
            print(f"  {b['nome']}: trecho de {d:.1f}s maior que o vídeo, desacelerado para {1 / fac:.2f}x", flush=True)
        f.append(f"[{last}][v{k}]overlay=0:0:eof_action=pass:enable='between(n,{f0},{f1 - 1})'[o{k}]")
        last = f"o{k}"; n += 1
    for k, c in enumerate(capas):
        x0, y0, x1, y1 = c["box"]
        en = f"enable='between(n,{qd(c['t0'])},{qd(c['t1']) - 1})'"
        cx = c.get("caixa")
        if cx and cx["tipo"] == "solida":
            f.append(f"[{last}]drawbox=x={x0}:y={y0}:w={x1 - x0}:h={y1 - y0}:color=0x{cx['cor'][0]:02x}{cx['cor'][1]:02x}{cx['cor'][2]:02x}:t=fill:{en}[d{k}]")
        elif y1 >= H - 4:   # colada na borda de baixo: espelha o trecho de cima
            hh = y1 - y0
            f.append(f"[{last}]split[ms{k}][mb{k}]")
            f.append(f"[mb{k}]crop={x1 - x0}:{hh}:{x0}:{max(0, y0 - hh)},vflip,boxblur=6:2[mp{k}]")
            f.append(f"[ms{k}][mp{k}]overlay={x0}:{y0}:{en}[d{k}]")
        else:
            # o delogo deixava um retângulo em fundo escuro/degradê: desfoque forte do
            # próprio trecho (com a letra velha apagada antes) some melhor; a legenda nova vai por cima
            ww, hh = x1 - x0, y1 - y0
            f.append(f"[{last}]split[ms{k}][mb{k}]")
            rr = max(2, min(ww, hh) // 4)
            f.append(f"[mb{k}]crop={ww}:{hh}:{x0}:{y0},delogo=x=3:y=3:w={ww - 7}:h={hh - 7},"
                     f"boxblur=lr={rr}:lp=3:cr={max(1, rr // 2)}:cp=3[mp{k}]")
            f.append(f"[ms{k}][mp{k}]overlay={x0}:{y0}:{en}[d{k}]")
        last = f"d{k}"
    for k, p in enumerate(pngs):
        args += ["-i", curto(p["file"])]
        f.append(f"[{n}:v]format=rgba[i{k}]")
        f.append(f"[{last}][i{k}]overlay=0:0:eof_action=repeat:enable='between(n,{qd(p['t0'])},{qd(p['t1']) - 1})'[p{k}]")
        last = f"p{k}"; n += 1
    fs = proj / "_filtro.txt"
    fs.write_text(";\n".join(f), encoding="utf-8")
    enc = codificador(W, H, fps_f)
    print(f"  codificador: {enc[0]}", flush=True)
    args += [*_opcao_filtro_em_arquivo(), fs.name, "-map", f"[{last}]", "-map", "1:a", "-c:v", *enc,
             "-pix_fmt", "yuv420p", "-r", fps_f, "-c:a", "aac", "-b:a", "320k",
             "-shortest", "-movflags", "+faststart", tmp]
    prog(0.05, f"montando: {n_brolls} trechos de pote, {len(pngs)} legendas, "
               f"{len(placas)} legendas antigas apagadas, {len(capas)} capas")
    print(f"  comando de montagem: {sum(len(x) + 1 for x in args)} caracteres, {n} entradas", flush=True)
    p = subprocess.Popen(args, stderr=subprocess.PIPE, text=True, creationflags=NOWIN, cwd=str(proj))
    buf = ""
    while True:
        ch = p.stderr.read(1)
        if not ch:
            break
        if ch in "\r\n":
            import re
            m = re.search(r"time=(\d+):(\d+):([\d.]+)", buf)
            if m:
                t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
                prog(0.05 + 0.9 * t / P["dur"], f"montando o vídeo {t / 60:.1f}/{P['dur'] / 60:.1f} min")
            elif buf.strip():
                print(buf.strip(), flush=True)
            buf = ""
        else:
            buf += ch
    if p.wait() != 0 or not os.path.exists(tmp):
        raise SystemExit("o ffmpeg falhou na montagem")
    os.replace(tmp, a.saida)
    # ---- XML ----
    if a.xml:
        escrever_xml(P, brolls, pngs, a.work, a.audio, a.xml, Path(a.saida).stem, proj)
    prog(0.97, "conferindo o primeiro e o último quadro de cada trecho")
    bordas = conferir_bordas(video, a.saida, [b for b in brolls if b.get("nome") != "legenda"], FPS)
    for nome, t, oque in bordas:
        print(f"  BORDA {nome} em {int(t // 60)}:{t % 60:05.2f}: {oque}", flush=True)
    save_json(proj / "montagem.json", {"saida": a.saida, "xml": a.xml, "brolls": brolls, "legendas": len(pngs),
                                       "capas": capas, "sem_video": [[p["t0"], p["t1"]] for p in faltam],
                                       "bordas": [[n_, round(t_, 3), o_] for n_, t_, o_ in bordas]})
    print(f"OK montado brolls={n_brolls} legendas={len(pngs)} placas={len(placas)} capas={len(capas)} sem_video={len(faltam)} "
          f"bordas_ruins={len(bordas)}", flush=True)


def _midia_xml(proj, arq):
    """Arquivo que o XML aponta para este vídeo de pote, com nome ÚNICO.
    Todo grupo guarda o vídeo como grupos/<G>/vid_1.mp4. O Premiere liga a
    mídia do XML pelo NOME do arquivo: com 50 "vid_1.mp4" em pastas diferentes
    a timeline mostrava o mesmo vídeo em todos os trechos. Aqui cada um ganha
    um atalho (hardlink, sem ocupar espaço) em <projeto>/premiere/G13_vid_1.mp4."""
    src = Path(arq)
    if not proj or src.parent.parent.name != "grupos":
        return str(arq)                              # placa e lettering já têm nome único
    try:
        d = Path(proj) / "premiere"
        d.mkdir(parents=True, exist_ok=True)
        dst = d / f"{src.parent.name}_{src.name}"
        if dst.exists():
            if os.path.samefile(src, dst):
                return str(dst)
            try:
                dst.unlink()
            except OSError:                          # aberto no Premiere: outro nome
                dst = d / f"{src.parent.name}_{src.stem}_{int(src.stat().st_mtime)}{src.suffix}"
                if dst.exists():
                    return str(dst)
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
        return str(dst)
    except Exception as e:
        print(f"  não consegui dar nome próprio a {src.parent.name}/{src.name} ({str(e)[:80]})", flush=True)
        return str(arq)


def _audio_mono(proj, audio):
    """Áudio que o XML põe na trilha mono: (arquivo, canais, amostras/s).
    O áudio novo é estéreo de verdade (música diferente em cada lado). Uma
    trilha mono apontando para ele tocaria só o canal esquerdo; aqui os dois
    canais são somados num arquivo à parte, <projeto>/premiere/<nome>_mono.wav."""
    sr, ch = 44100, 2
    try:
        r = run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                 "stream=channels,sample_rate", "-of", "json", audio], capture_output=True, text=True)
        st = json.loads(r.stdout)["streams"][0]
        sr, ch = int(st["sample_rate"]), int(st["channels"])
        if ch == 1 or not proj:
            return audio, ch, sr
        d = Path(proj) / "premiere"
        d.mkdir(parents=True, exist_ok=True)
        dst = d / f"{Path(audio).stem}_mono.wav"
        if not (dst.exists() and dst.stat().st_mtime >= os.path.getmtime(audio)):
            tmp = dst.with_name("_" + dst.name)
            if run(["ffmpeg", "-v", "error", "-y", "-i", audio, "-vn", "-ac", "1", "-c:a", "pcm_s24le",
                    str(tmp)]).returncode != 0:
                raise RuntimeError("o ffmpeg não gravou o arquivo mono")
            os.replace(tmp, dst)
        return str(dst), 1, sr
    except Exception as e:
        print(f"  áudio mono para o XML não saiu ({str(e)[:80]}): a trilha usa o canal 1 do áudio original",
              flush=True)
        return audio, ch, sr


def escrever_xml(P, brolls, pngs, work, audio, out_xml, nome, proj=None):
    """Premiere (xmeml v4): V1 original cortado nas trocas de fala, V2 vídeos de pote,
    V3 placas de legenda limpa (legenda antiga apagada), V4 legendas novas,
    A1 áudio novo numa trilha só, mono (pedido do usuário: antes eram duas
    trilhas, A1 e A2, uma para cada canal); trocas de fala em rosa com marcadores."""
    import urllib.parse
    from xml.sax.saxutils import escape
    FPS = int(round(P["fps"])); VW, VH = P["w"], P["h"]; video = P["video"]
    TOTAL = int(round(P["dur"] * FPS))
    stats = load_json(Path(work) / "splice_stats.json", []) if work else []
    units = load_json(Path(work) / "units.json", []) if work else []
    txt = {(u["a"], u["b"]): u["text"] for u in units}
    wins = []
    for s in sorted(stats, key=lambda x: x["i0"]):
        f0 = max(0, int(math.floor(s["i0"] * FPS))); f1 = min(TOTAL, int(math.ceil(s["i1"] * FPS)))
        if wins and f0 <= wins[-1][1]:
            wins[-1][1] = max(wins[-1][1], f1); wins[-1][2] += " / " + txt.get((s["a"], s["b"]), "")
        else:
            wins.append([f0, f1, txt.get((s["a"], s["b"]), "")])
    pieces, t = [], 0
    for f0, f1, tx in wins:
        if f0 > t:
            pieces.append((t, f0, None))
        pieces.append((f0, f1, tx)); t = f1
    if t < TOTAL:
        pieces.append((t, TOTAL, None))

    def url(p):
        return "file://localhost/" + urllib.parse.quote(os.path.abspath(p).replace("\\", "/"), safe="/:")
    audio, canais, sr_a = _audio_mono(proj, audio)
    rate = f"<rate><timebase>{FPS}</timebase><ntsc>FALSE</ntsc></rate>"
    vchar = (f"<samplecharacteristics>{rate}<width>{VW}</width><height>{VH}</height><anamorphic>FALSE</anamorphic>"
             "<pixelaspectratio>square</pixelaspectratio><fielddominance>none</fielddominance></samplecharacteristics>")
    nomes, k = [], 0
    for a_, b_, tx in pieces:
        if tx is not None:
            k += 1; nomes.append((f"TROCA {k:02d}", "Rose"))
        else:
            nomes.append(("original", "Caribbean"))

    def clip(kind, idx, a_, b_, nm, lb, ch=None):
        cid = f"{kind}{ch or ''}-{idx}"
        links = "".join(
            f"<link><linkclipref>{kk}{c or ''}-{idx}</linkclipref><mediatype>{'video' if kk == 'v' else 'audio'}</mediatype>"
            f"<trackindex>{ti}</trackindex><clipindex>{idx + 1}</clipindex>" + ("<groupindex>1</groupindex>" if kk == "a" else "") + "</link>"
            for kk, c, ti in (("v", None, 1), ("a", 1, 1)))
        body = (f'<clipitem id="{cid}"><name>{escape(nm)}</name><enabled>TRUE</enabled><duration>{TOTAL}</duration>{rate}'
                f"<start>{a_}</start><end>{b_}</end><in>{a_}</in><out>{b_}</out>")
        if kind == "v":
            body += ('<file id="file-v"/>' if idx else
                     f'<file id="file-v"><name>{escape(os.path.basename(video))}</name><pathurl>{url(video)}</pathurl>{rate}'
                     f"<duration>{TOTAL}</duration><media><video>{vchar}</video></media></file>")
        else:
            body += ('<file id="file-a"/>' if (idx or ch != 1) else
                     f'<file id="file-a"><name>{escape(os.path.basename(audio))}</name><pathurl>{url(audio)}</pathurl>{rate}'
                     f"<duration>{TOTAL}</duration><media><audio><samplecharacteristics><depth>24</depth><samplerate>{sr_a}</samplerate>"
                     f"</samplecharacteristics><channelcount>{canais}</channelcount></audio></media></file>")
            body += f"<sourcetrack><mediatype>audio</mediatype><trackindex>{ch}</trackindex></sourcetrack>"
        return body + links + f"<labels><label2>{lb}</label2></labels></clipitem>"
    v1 = "".join(clip("v", i, a_, b_, nm, lb) for i, ((a_, b_, _), (nm, lb)) in enumerate(zip(pieces, nomes)))
    a1 = "".join(clip("a", i, a_, b_, nm, lb, 1) for i, ((a_, b_, _), (nm, lb)) in enumerate(zip(pieces, nomes)))
    # Cada trilha recebe os clipes já sem sobreposição: dois clipes na mesma
    # trilha, um em cima do outro, não existem no Premiere (ele importa um
    # deles cortado ou empilha errado). Vídeos de pote na V2, placas de legenda
    # limpa na V3, legendas novas na V4.
    def trilha(itens):
        """[(f0, f1, dados)] em ordem, sem sobreposição: o que começa depois corta o anterior."""
        out = []
        for f0, f1, d in sorted(itens, key=lambda x: (x[0], x[1])):
            f0, f1 = max(0, f0), min(TOTAL, f1)
            if f1 <= f0:
                continue
            if out and f0 < out[-1][1]:
                print(f"  XML: dois clipes se sobrepunham em {f0 / FPS:.2f}s na mesma trilha: "
                      "o primeiro foi cortado", flush=True)
                out[-1][1] = f0
                if out[-1][1] <= out[-1][0]:
                    out.pop()
            out.append([f0, f1, d])
        return out
    seen, emit = {}, set()

    def clipes_video(lista, prefixo):
        nonlocal seen, emit
        itens = []
        for br in lista:
            f0, f1 = int(round(br["t0"] * FPS)), int(round(br["t1"] * FPS))
            fd = int(math.floor(_dur(br["file"]) * FPS)); s0 = int(round(br.get("ss", 0) * FPS))
            f1 = min(f1, f0 + fd - s0)
            itens.append((f0, f1, (br, fd, s0)))
        x = ""
        for i, (f0, f1, (br, fd, s0)) in enumerate(trilha(itens)):
            arq = _midia_xml(proj, br["file"])
            fid = seen.setdefault(arq, f"file-b{len(seen)}")
            if fid in emit:
                fx = f'<file id="{fid}"/>'
            else:
                emit.add(fid)
                fx = (f'<file id="{fid}"><name>{escape(os.path.basename(arq))}</name><pathurl>{url(arq)}</pathurl>{rate}'
                      f"<duration>{fd}</duration><media><video>{vchar}</video></media></file>")
            ini = s0 + (f0 - int(round(br["t0"] * FPS)))
            x += (f'<clipitem id="{prefixo}-{i}"><name>{escape(br.get("rotulo") or ("POTE " + br["nome"]))}</name><enabled>TRUE</enabled><duration>{fd}</duration>{rate}'
                  f"<start>{f0}</start><end>{f1}</end><in>{ini}</in><out>{ini + f1 - f0}</out>{fx}"
                  f"<labels><label2>{'Mango' if prefixo == 'b' else 'Forest'}</label2></labels></clipitem>")
        return x
    v2 = clipes_video([br for br in brolls if br.get("nome") != "legenda"], "b")
    vp = clipes_video([br for br in brolls if br.get("nome") == "legenda"], "l")
    v3 = ""
    caps = trilha([(int(round(pg["t0"] * FPS)), int(round(pg["t1"] * FPS)), pg) for pg in pngs])
    for i, (f0, f1, pg) in enumerate(caps):
        fx = (f'<file id="file-p{i}"><name>{escape(os.path.basename(pg["file"]))}</name><pathurl>{url(pg["file"])}</pathurl>{rate}'
              f"<duration>{f1 - f0}</duration><media><video>{vchar}</video></media></file>")
        v3 += (f'<clipitem id="c-{i}"><name>{escape(os.path.basename(pg["file"]))}</name><enabled>TRUE</enabled><duration>{f1 - f0}</duration>{rate}'
               f"<start>{f0}</start><end>{f1}</end><in>0</in><out>{f1 - f0}</out>{fx}<labels><label2>Lavender</label2></labels></clipitem>")
    markers, k = "", 0
    for a_, b_, tx in pieces:
        if tx is None:
            continue
        k += 1
        markers += f"<marker><name>TROCA {k:02d}</name><comment>{escape(tx)}</comment><in>{a_}</in><out>{b_}</out></marker>"
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4">'
           f'<sequence id="seq-1"><name>{escape(nome)}</name><duration>{TOTAL}</duration>{rate}'
           f"<timecode>{rate}<string>00:00:00:00</string><frame>0</frame>"
           f"<displayformat>NDF</displayformat></timecode>{markers}<media><video><format>{vchar}</format>"
           f"<track>{v1}</track><track>{v2}</track><track>{vp}</track><track>{v3}</track></video>"
           "<audio><numOutputChannels>1</numOutputChannels><format><samplecharacteristics><depth>24</depth>"
           f"<samplerate>{sr_a}</samplerate></samplecharacteristics></format>"
           f"<track>{a1}<outputchannelindex>1</outputchannelindex></track></audio></media></sequence></xmeml>\n")
    Path(out_xml).write_text(xml, encoding="utf-8")


def medir_movimento(video, t0, t1, W, H):
    """Como a câmera se mexe no trecho ORIGINAL (para o vídeo novo repetir o
    mesmo movimento em vez de um movimento inventado). Compara o começo e o
    fim da cena: quanto a imagem cresceu (zoom), para onde andou e quanto da
    cena se mexe por conta própria. Devolve None quando não dá para medir."""
    import cv2
    dur = float(t1) - float(t0)
    if dur < 0.8:
        return None
    folga = min(0.2, dur * 0.12)
    a_, b_ = t0 + folga, t1 - folga
    lw = 360; lh = int(round(lw * H / W / 2)) * 2
    n = 7
    qs = [cv2.cvtColor(f, cv2.COLOR_RGB2GRAY) for f in
          frames(video, n / max(0.2, b_ - a_), lw, lh, ss=a_, t=b_ - a_)]
    if len(qs) < 3:
        return None
    masc = np.full((lh, lw), 255, np.uint8)
    masc[int(lh * 0.60):int(lh * 0.95)] = 0             # faixa da legenda: muda sozinha
    orb = cv2.ORB_create(nfeatures=900)
    bf = cv2.BFMatcher(cv2.NORM_HAMMING)

    def transf(x, y):
        ka, da = orb.detectAndCompute(x, masc); kb, db = orb.detectAndCompute(y, masc)
        if da is None or db is None or len(ka) < 25 or len(kb) < 25:
            return None
        bons = [m[0] for m in bf.knnMatch(da, db, k=2)
                if len(m) == 2 and m[0].distance < 0.75 * m[1].distance]
        if len(bons) < 20:
            return None
        pa = np.float32([ka[m.queryIdx].pt for m in bons]); pb = np.float32([kb[m.trainIdx].pt for m in bons])
        M, inl = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC, ransacReprojThreshold=2.0)
        if M is None or inl is None or int(inl.sum()) < 16 or inl.mean() < 0.45:
            return None
        return M

    def ler(M):
        esc = math.hypot(M[0, 0], M[1, 0])
        rot = math.degrees(math.atan2(M[1, 0], M[0, 0]))
        c = np.array([lw / 2, lh / 2])
        c2 = M[:, :2] @ c + M[:, 2]
        return esc, rot, float((c2[0] - c[0]) / lw), float((c2[1] - c[1]) / lh)

    M = transf(qs[0], qs[-1])
    k = dur / max(0.2, b_ - a_)                         # do trecho medido para a cena inteira
    res = {"ok": False, "dur": round(dur, 2)}
    if M is not None:
        esc, rot, dx, dy = ler(M)
        if abs(rot) < 2.5 and 0.6 < esc < 1.6:
            res.update(ok=True, zoom=round((esc - 1) * 100 * k, 1), dx=round(dx * 100 * k, 1),
                       dy=round(dy * 100 * k, 1))
            # o movimento é contínuo? (metade do caminho na metade do tempo)
            Mm = transf(qs[0], qs[len(qs) // 2])
            if Mm is not None:
                res["zoom_meio"] = round((ler(Mm)[0] - 1) * 100 * k, 1)
    # quanto a cena se mexe além da câmera (gente falando, mão, esteira)
    try:
        base = qs[0] if M is None or not res["ok"] else cv2.warpAffine(qs[0], M, (lw, lh), borderValue=0)
        val = (masc > 0) & (base > 0)
        d = cv2.absdiff(cv2.GaussianBlur(base, (0, 0), 1.5), cv2.GaussianBlur(qs[-1], (0, 0), 1.5))
        res["mexe"] = round(float((d[val] > 20).mean()), 3) if val.sum() > 500 else None
    except Exception:
        res["mexe"] = None
    return res


def cmd_quadros(a):
    """Um quadro em resolução cheia por grupo marcado (meio do plano mais longo)."""
    proj = Path(a.proj)
    P = garantir_cortes_exatos(proj)
    grupos = {}
    for p in P["planos"]:
        if not p.get("pote"):
            continue
        g = p.get("grupo") or f"P{p['id']}"
        p["grupo"] = g
        if g not in grupos or (p["t1"] - p["t0"]) > (grupos[g]["t1"] - grupos[g]["t0"]):
            grupos[g] = p
    save_json(proj / "planos.json", P)
    out = {}
    for i, (g, p) in enumerate(sorted(grupos.items())):
        d = proj / "grupos" / g
        d.mkdir(parents=True, exist_ok=True)
        t = p["t0"] + (p["t1"] - p["t0"]) * 0.5
        run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", P["video"], "-frames:v", "1", str(d / "orig.png")])
        # trechos seguidos do mesmo grupo viram um só na montagem: o vídeo precisa cobrir o maior
        seq, corr = [], None
        for q in sorted(P["planos"], key=lambda q: q["t0"]):
            if q.get("pote") and q.get("grupo") == g:
                if corr and q["t0"] - corr[1] < 0.05:
                    corr[1] = q["t1"]
                else:
                    corr = [q["t0"], q["t1"]]; seq.append(corr)
            else:
                corr = None
        durs = [b - a for a, b in seq]
        out[g] = {"quadro": str(d / "orig.png"), "t": round(t, 3), "planos": len(durs),
                  "maior": round(max(durs), 2), "total": round(sum(durs), 2)}
        try:
            mov = medir_movimento(P["video"], p["t0"], p["t1"], P["w"], P["h"])
            if mov:
                out[g]["mov"] = mov
        except Exception as e:
            print(f"  {g}: não deu para medir o movimento da cena ({str(e)[:80]})", flush=True)
        prog((i + 1) / len(grupos), f"quadro {g}")
    save_json(proj / "quadros.json", out)
    print(f"OK grupos={len(out)}", flush=True)


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("detectar")
    d.add_argument("--video", required=True)
    d.add_argument("--refs", nargs="+", required=True)
    d.add_argument("--proj", required=True)
    d.add_argument("--reuso", default="parecida", choices=["parecida", "igual", "nao"],
                   help="cenas repetidas: reaproveitar as parecidas (padrão), só as idênticas, ou não agrupar")
    q = sub.add_parser("quadros")
    q.add_argument("--proj", required=True)
    l = sub.add_parser("legendas")
    l.add_argument("--proj", required=True)
    l.add_argument("--work", required=True)
    l.add_argument("--audio", required=True)
    v = sub.add_parser("previa")
    v.add_argument("--proj", required=True)
    v.add_argument("--work", required=True)
    m = sub.add_parser("montar")
    m.add_argument("--proj", required=True)
    m.add_argument("--work", default="")
    m.add_argument("--audio", required=True)
    m.add_argument("--saida", required=True)
    m.add_argument("--xml", default="")
    sub.add_parser("fontes")
    a = ap.parse_args()
    if a.cmd == "fontes":
        print(json.dumps(list(fontes_disponiveis()), ensure_ascii=False)); return
    {"detectar": cmd_detectar, "quadros": cmd_quadros, "legendas": cmd_legendas,
     "previa": cmd_previa, "montar": cmd_montar}[a.cmd](a)


if __name__ == "__main__":
    main()
