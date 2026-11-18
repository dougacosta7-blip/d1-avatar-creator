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
FFMPEG_DIR = HERE.parent / "ffmpeg-win" / "bin"
if FFMPEG_DIR.exists():
    os.environ["PATH"] = str(FFMPEG_DIR) + os.pathsep + os.environ.get("PATH", "")
NOWIN = 0x08000000 if os.name == "nt" else 0       # sem janela de console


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
    prev = None; dif = []; frac = []; minis = []; notas = []
    lote_img, lote_idx = [], []

    def flush():
        if not lote_img:
            return
        for idx, fp in zip(lote_idx, dino.patches(lote_img)):
            s = []
            for r in refs:
                sim = r @ fp.T                          # (n_ref, n_quadro)
                s.append(float(np.mean(np.max(sim, axis=1))))
            notas.append((idx, max(s)))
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
    cortes = [0]
    for i in range(1, n):
        if frac[i] > 0.40 and dif[i] > 18 and i - cortes[-1] >= 2:
            cortes.append(i)
    cortes.append(n)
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
    save_json(proj / "planos.json", {"video": a.video, "w": W, "h": H, "fps": info["fps"],
                                     "dur": DUR, "limiar": round(lim, 4), "planos": planos})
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


def _medida_linha(nome, tam):
    """Altura em px da faixa de tinta de 'Ag' numa linha, no tamanho dado."""
    from PIL import Image, ImageDraw
    f = fonte(nome, tam)
    im = Image.new("L", (tam * 4, tam * 3)); d = ImageDraw.Draw(im)
    d.text((10, tam), "Hxdg", font=f, fill=255)
    ys = np.where(np.asarray(im).max(1) > 0)[0]
    return int(ys.max() - ys.min() + 1) if len(ys) else tam


def render_legenda(texto, estilo, W, H, out):
    """PNG RGBA do tamanho do vídeo com a legenda no lugar e estilo dados."""
    from PIL import Image, ImageDraw, ImageFilter
    nome, tam = estilo["fonte"], int(estilo["tamanho"])
    f = fonte(nome, tam)
    d0 = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    maxw = estilo["largura_max"]
    linhas = []
    # lista = quebra de linha da legenda original (só quebra de novo se não couber)
    for parte in (texto if isinstance(texto, list) else [texto]):
        cur = ""
        for w in parte.split():
            t = (cur + " " + w).strip()
            if d0.textlength(t, font=f) <= maxw or not cur:
                cur = t
            else:
                linhas.append(cur); cur = w
        if cur:
            linhas.append(cur)
    passo = estilo["passo"]
    cx, cy = estilo["cx"], estilo["cy"]
    top = cy - passo * len(linhas) / 2
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cx_ = estilo.get("caixa")
    if cx_:
        larg = max(d0.textlength(l, font=f) for l in linhas)
        px, py = estilo.get("pad_x", int(tam * 0.45)), estilo.get("pad_y", int(tam * 0.25))
        a = int(255 * (cx_.get("alfa", 1.0) if cx_["tipo"] == "translucida" else 1.0))
        cx_d = ImageDraw.Draw(im)
        cx_d.rounded_rectangle([cx - larg / 2 - px, top - py, cx + larg / 2 + px, top + passo * len(linhas) + py],
                               radius=estilo.get("raio", int(tam * 0.3)), fill=tuple(cx_["cor"]) + (a,))
    txt = Image.new("RGBA", (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(txt)
    cont = int(estilo.get("contorno", 0))
    for i, l in enumerate(linhas):
        d.text((cx, top + i * passo + passo / 2), l, font=f, fill=tuple(estilo.get("cor", [255, 255, 255])) + (255,),
               anchor="mm", stroke_width=cont, stroke_fill=(0, 0, 0, 255))
    if estilo.get("sombra"):
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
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


def _recortes_dos_blocos(video, W, H, faixa, blocos, idxs):
    """Uma passada no vídeo: recorte da faixa da legenda (resolução cheia) no meio de cada bloco pedido."""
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
                    out[i] = fr[max(0, by0 - y0 - m):max(0, by1 - y0 + m),
                                max(0, bx0 - m):min(W, bx1 + m)].copy()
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


def _escolher_fonte(amostras):
    """amostras = [(texto de 1 linha, máscara da letra)]. Para cada fonte, o tamanho
    sai da largura medida; a nota compara altura prevista e forma (IoU)."""
    from PIL import Image, ImageDraw
    disp = fontes_disponiveis()
    if not amostras:
        n = "Montserrat ExtraBold" if "Montserrat ExtraBold" in disp else next(iter(disp))
        return n, {}, 60
    notas, tams = {}, {}
    for nome in disp:
        f = fonte(nome, 100)
        res, ts = [], []
        for texto, m in amostras:
            ys, xs = np.where(m)
            mm = m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
            h, w = mm.shape
            d0 = ImageDraw.Draw(Image.new("L", (1, 1)))
            bb = d0.textbbox((0, 0), texto, font=f)
            im = Image.new("L", (bb[2] - bb[0] + 8, bb[3] - bb[1] + 8))
            ImageDraw.Draw(im).text((4 - bb[0], 4 - bb[1]), texto, font=f, fill=255)
            r = np.asarray(im)
            ry, rx = np.where(r > 127)
            if not len(ry):
                continue
            r = r[ry.min():ry.max() + 1, rx.min():rx.max() + 1]
            ts.append(100 * w / r.shape[1])
            alt_prev = r.shape[0] * w / r.shape[1]
            rr = np.asarray(Image.fromarray(r).resize((w, h))) > 127
            iou = (rr & mm).sum() / max(1, (rr | mm).sum())
            res.append(iou - 1.5 * abs(np.log(alt_prev / h)))
        if res:
            notas[nome] = round(float(np.mean(res)), 4)
            tams[nome] = float(np.median(ts))
    melhor = max(notas, key=notas.get)
    return melhor, notas, int(round(tams[melhor]))


def cmd_legendas(a):
    proj = Path(a.proj)
    P = load_json(proj / "planos.json")
    video, W, H, dur = P["video"], P["w"], P["h"], P["dur"]
    chave = f"{video}|{os.path.getsize(video)}|{os.path.getmtime(video)}"
    cache = load_json(proj / "_blocos.json", {}) or {}
    if cache.get("chave") == chave:
        blocos, faixa = cache["blocos"], cache["faixa"]
    else:
        blocos, faixa = detectar_blocos(video, W, H, dur, 0.0, 0.5)
        save_json(proj / "_blocos.json", {"chave": chave, "blocos": blocos, "faixa": faixa})
    blocos = json.loads(json.dumps(blocos))
    prog(0.52, f"{len(blocos)} blocos de legenda")
    jan = []
    for p in sorted((p for p in P["planos"] if p.get("pote")), key=lambda p: p["t0"]):
        if jan and p["t0"] - jan[-1][1] < 0.15:
            jan[-1][1] = max(jan[-1][1], p["t1"])
        else:
            jan.append([p["t0"], p["t1"]])
    occ = _ocorrencias_antigas(a.work)

    def toca(b):
        return [j for j in jan if b["t1"] > j[0] + 0.05 and b["t0"] < j[1] - 0.05]

    def perto(b):
        return any(o[0] - 3 < b["t1"] and o[1] + 3 > b["t0"] for o in occ)
    quero = {i for i, b in enumerate(blocos) if toca(b) or perto(b)}
    quero |= {i + d for i in list(quero) for d in (-1, 1) if 0 <= i + d < len(blocos)}
    um = [i for i, b in enumerate(blocos) if len(b["linhas"]) == 1 and not b["estilo"]["caixa"]
          and b["t1"] - b["t0"] > 0.6]
    amostra_ids = set(um[:: max(1, len(um) // 12)][:12])
    prog(0.55, f"lendo {len(quero | amostra_ids)} legendas")
    crops = _recortes_dos_blocos(video, W, H, faixa, blocos, sorted(quero | amostra_ids))
    from rapidocr_onnxruntime import RapidOCR
    ocr = RapidOCR()
    words = load_json(Path(a.work) / "words_all.json", [])
    lidos = {}
    for n_, i in enumerate(sorted(crops)):
        letra = _so_letra(crops[i])
        img = np.where(letra, 0, 255).astype(np.uint8)
        res, _ = ocr(np.stack([img] * 3, -1))
        linhas = [l.split() for l in _ocr_linhas(res) if l.split()]
        b = blocos[i]
        asr = [w for w in words if w[2] > b["t0"] - 0.8 and w[1] < b["t1"] + 0.8]
        lidos[i] = (_corrigir_ocr(linhas, asr), letra, crops[i])
        if n_ % 10 == 0:
            prog(0.55 + 0.35 * n_ / max(1, len(crops)), f"lendo legendas {n_}/{len(crops)}")
    for i, (ls, _, _) in lidos.items():
        blocos[i]["linhas_txt"] = [" ".join(l) for l in ls]
        blocos[i]["texto"] = " ".join(blocos[i]["linhas_txt"])
    ordem = sorted(i for i in lidos if i in quero)
    seq, dono = [], []
    for i in ordem:
        for l in blocos[i]["linhas_txt"]:
            seq.append(l); dono.append(i)
    novas = _trocar_nomes(seq, a.work)
    for i in ordem:
        blocos[i]["linhas_novas"] = [t for t, d in zip(novas, dono) if d == i and t]
        blocos[i]["texto_novo"] = " ".join(blocos[i]["linhas_novas"])
    prog(0.92, "comparando fontes com a legenda original")
    amostras = [(" ".join(lidos[i][0][0]), lidos[i][1]) for i in amostra_ids
                if i in lidos and len(lidos[i][0]) == 1 and lidos[i][1].sum() > 80]
    nome_fonte, notas, tam = _escolher_fonte(amostras)
    conts = [_contorno_px(lidos[i][2], lidos[i][1]) for i in amostra_ids if i in lidos and lidos[i][1].sum() > 80]
    cont = int(np.median(conts)) if conts else max(2, round(tam * 0.06))
    passos = [b["linhas"][1][0] - b["linhas"][0][0] for b in blocos if len(b["linhas"]) >= 2]
    alt = [l[1] - l[0] for b in blocos for l in b["linhas"]]
    larg = [b["box"][2] - b["box"][0] for b in blocos]
    base = {"fonte": nome_fonte, "tamanho": tam,
            "passo": float(np.median(passos)) if passos else round(float(np.median(alt)) * 1.15) if alt else tam,
            "largura_max": float(np.percentile(larg, 90)) if larg else W * 0.8,
            "cor": [255, 255, 255], "contorno": cont, "sombra": True}
    render = []
    for i in ordem:
        b = blocos[i]
        tx, novo = b.get("texto", ""), b.get("texto_novo", "")
        mudou = novo != tx
        js = toca(b)
        dentro = any(b["t0"] >= j[0] - 0.05 and b["t1"] <= j[1] + 0.05 for j in js)
        item = {"texto": novo, "linhas": b.get("linhas_novas") or [novo], "original": tx, "bloco": i}
        if js and not (mudou and not dentro):
            for j0, j1 in js:
                t0, t1 = max(b["t0"], j0), min(b["t1"], j1)
                if t1 - t0 > 0.1 and novo:
                    render.append(dict(item, t0=round(t0, 3), t1=round(t1, 3), cobrir=False, motivo="cena de pote"))
        elif mudou:
            render.append(dict(item, t0=b["t0"], t1=b["t1"], cobrir=True, motivo="nome antigo na legenda"))
    render.sort(key=lambda r: r["t0"])
    save_json(proj / "legendas.json", {"faixa": faixa, "blocos": blocos, "estilo": base,
                                       "notas_fontes": notas, "fontes": list(fontes_disponiveis()),
                                       "janelas": jan, "ocorrencias": occ, "render": render})
    cob = sum(r["cobrir"] for r in render)
    print(f"OK blocos={len(blocos)} lidos={len(lidos)} desenhar={len(render)} cobrir={cob} "
          f"fonte={nome_fonte} tam={tam} contorno={cont}", flush=True)


def estilo_do_bloco(L, r):
    """Estilo final de um trecho: o geral (ajustável no app) + posição e caixa do bloco original."""
    e = dict(L["estilo"])
    b = L["blocos"][r["bloco"]]
    x0, y0, x1, y1 = b["box"]
    e["cx"] = (x0 + x1) / 2
    e["cy"] = (y0 + y1) / 2 + float(e.get("cy_ajuste", 0))
    if b["estilo"]["caixa"] and not e.get("sem_caixa"):
        e["caixa"] = b["estilo"]["caixa"]
        e["contorno"] = 0 if b["estilo"]["caixa"]["tipo"] == "solida" else e.get("contorno", 0)
        e["sombra"] = False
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
def _dur(p):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p],
            capture_output=True, text=True)
    return float(r.stdout.strip())


def _plano_montagem(proj):
    """b-rolls finais: cada plano marcado usa o vídeo aprovado do seu grupo."""
    P = load_json(proj / "planos.json"); G = load_json(proj / "grupos.json", {}) or {}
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
    proj = Path(a.proj)
    P, brolls, faltam = _plano_montagem(proj)
    W, H, video = P["w"], P["h"], P["video"]
    L = load_json(proj / "legendas.json", {}) or {}
    capdir = proj / "legendas_png"
    if capdir.exists():
        shutil.rmtree(capdir, ignore_errors=True)
    capdir.mkdir(parents=True, exist_ok=True)
    pngs, capas = [], []
    for k, r in enumerate(L.get("render", [])):
        if r.get("desligado") or not r.get("texto"):
            continue
        e = estilo_do_bloco(L, r)
        png = capdir / f"L{k:04d}_{int(r['t0'] * 100)}.png"
        render_legenda(r.get("linhas") or r["texto"], e, W, H, png)
        pngs.append({"file": str(png), "t0": r["t0"], "t1": r["t1"]})
        if r.get("cobrir"):
            b = L["blocos"][r["bloco"]]
            x0, y0, x1, y1 = b["box"]
            m = int(H * 0.01)
            capas.append({"t0": r["t0"], "t1": r["t1"], "box": [max(0, x0 - m), max(0, y0 - m), min(W, x1 + m), min(H, y1 + m)],
                          "caixa": b["estilo"]["caixa"]})
    tmp = str(Path(a.saida).with_name("_montando_" + Path(a.saida).name))
    # ---- filtro (mesma receita do compose.py usado nas entregas) ----
    args = ["ffmpeg", "-v", "error", "-stats", "-y", "-i", video, "-i", a.audio]
    f, n = ["[0:v]setsar=1,format=yuv420p[b0]"], 2
    last = "b0"
    for k, b in enumerate(brolls):
        d = b["t1"] - b["t0"]; ss = b.get("ss", 0.0); cd = _dur(b["file"]) - 0.05 - ss
        if d <= cd:
            args += ["-ss", f"{ss:.3f}", "-t", f"{d + 0.2:.3f}", "-i", b["file"]]
            f.append(f"[{n}:v]trim=0:{d:.3f},setpts=PTS-STARTPTS+{b['t0']:.3f}/TB,scale={W}:{H},setsar=1[v{k}]")
        else:
            fac = d / cd
            args += ["-ss", f"{ss:.3f}", "-i", b["file"]]
            f.append(f"[{n}:v]setpts=(PTS-STARTPTS)*{fac:.5f},fps=30,trim=0:{d:.3f},setpts=PTS-STARTPTS+{b['t0']:.3f}/TB,"
                     f"scale={W}:{H},setsar=1[v{k}]")
            print(f"  {b['nome']}: trecho de {d:.1f}s maior que o vídeo, desacelerado para {1 / fac:.2f}x", flush=True)
        f.append(f"[{last}][v{k}]overlay=0:0:eof_action=pass:enable='between(t,{b['t0']:.3f},{b['t1'] - 0.001:.3f})'[o{k}]")
        last = f"o{k}"; n += 1
    for k, c in enumerate(capas):
        x0, y0, x1, y1 = c["box"]
        en = f"enable='between(t,{c['t0']:.3f},{c['t1'] - 0.001:.3f})'"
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
        args += ["-i", p["file"]]
        f.append(f"[{n}:v]format=rgba[i{k}]")
        f.append(f"[{last}][i{k}]overlay=0:0:eof_action=repeat:enable='between(t,{p['t0']:.3f},{p['t1'] - 0.001:.3f})'[p{k}]")
        last = f"p{k}"; n += 1
    fs = proj / "_filtro.txt"
    fs.write_text(";\n".join(f), encoding="utf-8")
    args += ["-/filter_complex", str(fs), "-map", f"[{last}]", "-map", "1:a", "-c:v", "libx264", "-crf", "18",
             "-preset", "medium", "-pix_fmt", "yuv420p", "-r", f"{round(P['fps'])}", "-c:a", "aac", "-b:a", "320k",
             "-shortest", "-movflags", "+faststart", tmp]
    prog(0.05, f"montando: {len(brolls)} trechos de pote, {len(pngs)} legendas, {len(capas)} capas")
    p = subprocess.Popen(args, stderr=subprocess.PIPE, text=True, creationflags=NOWIN)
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
        escrever_xml(P, brolls, pngs, a.work, a.audio, a.xml, Path(a.saida).stem)
    save_json(proj / "montagem.json", {"saida": a.saida, "xml": a.xml, "brolls": brolls, "legendas": len(pngs),
                                       "capas": capas, "sem_video": [[p["t0"], p["t1"]] for p in faltam]})
    print(f"OK montado brolls={len(brolls)} legendas={len(pngs)} capas={len(capas)} sem_video={len(faltam)}", flush=True)


def escrever_xml(P, brolls, pngs, work, audio, out_xml, nome):
    """Premiere (xmeml v4): V1 original cortado nas trocas de fala, V2 b-rolls, V3 legendas novas,
    A1/A2 áudio novo; trocas de fala em rosa com marcadores."""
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
            for kk, c, ti in (("v", None, 1), ("a", 1, 1), ("a", 2, 2)))
        body = (f'<clipitem id="{cid}"><name>{escape(nm)}</name><enabled>TRUE</enabled><duration>{TOTAL}</duration>{rate}'
                f"<start>{a_}</start><end>{b_}</end><in>{a_}</in><out>{b_}</out>")
        if kind == "v":
            body += ('<file id="file-v"/>' if idx else
                     f'<file id="file-v"><name>{escape(os.path.basename(video))}</name><pathurl>{url(video)}</pathurl>{rate}'
                     f"<duration>{TOTAL}</duration><media><video>{vchar}</video></media></file>")
        else:
            body += ('<file id="file-a"/>' if (idx or ch != 1) else
                     f'<file id="file-a"><name>{escape(os.path.basename(audio))}</name><pathurl>{url(audio)}</pathurl>{rate}'
                     f"<duration>{TOTAL}</duration><media><audio><samplecharacteristics><depth>24</depth><samplerate>44100</samplerate>"
                     "</samplecharacteristics><channelcount>2</channelcount></audio></media></file>")
            body += f"<sourcetrack><mediatype>audio</mediatype><trackindex>{ch}</trackindex></sourcetrack>"
        return body + links + f"<labels><label2>{lb}</label2></labels></clipitem>"
    v1 = "".join(clip("v", i, a_, b_, nm, lb) for i, ((a_, b_, _), (nm, lb)) in enumerate(zip(pieces, nomes)))
    a1 = "".join(clip("a", i, a_, b_, nm, lb, 1) for i, ((a_, b_, _), (nm, lb)) in enumerate(zip(pieces, nomes)))
    a2 = "".join(clip("a", i, a_, b_, nm, lb, 2) for i, ((a_, b_, _), (nm, lb)) in enumerate(zip(pieces, nomes)))
    v2, seen, emit = "", {}, set()
    for i, br in enumerate(brolls):
        f0, f1 = int(round(br["t0"] * FPS)), int(round(br["t1"] * FPS))
        fd = int(math.floor(_dur(br["file"]) * FPS)); s0 = int(round(br.get("ss", 0) * FPS))
        f1 = min(f1, f0 + fd - s0)
        fid = seen.setdefault(br["file"], f"file-b{len(seen)}")
        if fid in emit:
            fx = f'<file id="{fid}"/>'
        else:
            emit.add(fid)
            fx = (f'<file id="{fid}"><name>{escape(os.path.basename(br["file"]))}</name><pathurl>{url(br["file"])}</pathurl>{rate}'
                  f"<duration>{fd}</duration><media><video>{vchar}</video></media></file>")
        v2 += (f'<clipitem id="b-{i}"><name>{escape("POTE " + br["nome"])}</name><enabled>TRUE</enabled><duration>{fd}</duration>{rate}'
               f"<start>{f0}</start><end>{f1}</end><in>{s0}</in><out>{s0 + f1 - f0}</out>{fx}"
               f"<labels><label2>Mango</label2></labels></clipitem>")
    v3 = ""
    for i, pg in enumerate(pngs):
        f0, f1 = int(round(pg["t0"] * FPS)), int(round(pg["t1"] * FPS))
        if f1 <= f0:
            continue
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
           f"<track>{v1}</track><track>{v2}</track><track>{v3}</track></video>"
           "<audio><numOutputChannels>2</numOutputChannels><format><samplecharacteristics><depth>24</depth>"
           "<samplerate>44100</samplerate></samplecharacteristics></format>"
           f"<track>{a1}<outputchannelindex>1</outputchannelindex></track>"
           f"<track>{a2}<outputchannelindex>2</outputchannelindex></track></audio></media></sequence></xmeml>\n")
    Path(out_xml).write_text(xml, encoding="utf-8")


def cmd_quadros(a):
    """Um quadro em resolução cheia por grupo marcado (meio do plano mais longo)."""
    proj = Path(a.proj)
    P = load_json(proj / "planos.json")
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
