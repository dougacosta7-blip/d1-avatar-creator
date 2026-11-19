"""Leitura de imagem por um modelo local (Qwen3-VL), para a troca de potes rodar
sem a pessoa instruir cada passo. Não gasta crédito: roda na placa de vídeo.

Subcomandos (o app chama um por vez; cada um carrega o modelo, responde e sai,
para a memória da placa ficar livre para as outras etapas):
  rotulo    --imagem pote.png [--saida r.json]
            descreve o rótulo do produto NOVO para o prompt de edição de imagem
  cenas     --proj P --antigo "Nome Antigo" [--novo "Nome Novo"]
            lê o quadro de cada grupo (P/grupos/<g>/orig.png): tipo de cena,
            textos na tela que citam o produto antigo, lettering gráfico
            -> P/visao.json
  conferir  --proj P --antigo "Nome Antigo" --novo "Nome Novo" [--grupos G01,G02]
            confere cada imagem gerada (P/grupos.json): pote novo presente,
            nome antigo sumiu de TODO o quadro, legenda removida
            -> P/conferencia.json

Progresso: linhas "PROG <0..1> <texto>"; no fim, "OK ...".
"""
import argparse, json, os, re, sys
from pathlib import Path

REPO = os.environ.get("VSL_VLM", "Qwen/Qwen3-VL-4B-Instruct")

TIPOS = {
    "pessoa_falando": "a person facing the camera and talking while holding or showing the product",
    "mao_segurando": "a close-up of a hand (or hands) holding the product, no talking face as the main subject",
    "produto_parado": "product shot: the product standing still on a surface, shelf, box or table, nobody holding it",
    "celular_tela": "a phone, tablet or computer screen is the main subject (chat, website, app, checkout)",
    "pessoas_geral": "people in a wider scene (store, home, pharmacy, group) with the product somewhere in it",
    "esteira_fabrica": "factory, laboratory or production line with products on a conveyor belt or machines",
}


def prog(f, txt):
    print(f"PROG {max(0.0, min(1.0, f)):.3f} {txt}", flush=True)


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


class Olho:
    """Qwen3-VL carregado uma vez por processo."""

    def __init__(self):
        import torch
        from transformers import AutoModelForImageTextToText, AutoProcessor
        self.torch = torch
        dev = "cuda" if torch.cuda.is_available() else "cpu"
        if dev == "cuda" and getattr(torch.version, "hip", None):
            # AMD (ROCm): os kernels fundidos de atenção quebram com
            # hipErrorInvalidValue (mesmo defeito do motor de voz)
            torch.backends.cuda.enable_flash_sdp(False)
            torch.backends.cuda.enable_mem_efficient_sdp(False)
        self.dev = dev
        repo = REPO
        if dev == "cpu" and "VSL_VLM" not in os.environ:
            repo = "Qwen/Qwen3-VL-2B-Instruct"         # sem placa: o modelo menor
        try:
            from huggingface_hub import try_to_load_from_cache
            if not isinstance(try_to_load_from_cache(repo, "config.json"), str):
                prog(0.04, "baixando o modelo de leitura de imagem (só na primeira vez, alguns GB)")
        except Exception:
            pass
        globals()["REPO"] = repo
        self.proc = AutoProcessor.from_pretrained(REPO)
        kw = {"dtype": torch.float16 if dev == "cuda" else torch.float32}
        try:
            self.model = AutoModelForImageTextToText.from_pretrained(
                REPO, attn_implementation="eager", **kw).to(dev).eval()
        except TypeError:
            self.model = AutoModelForImageTextToText.from_pretrained(REPO, **kw).to(dev).eval()

    def _img(self, p, lado=1344):
        from PIL import Image
        im = Image.open(p).convert("RGB") if not hasattr(p, "size") else p.convert("RGB")
        if max(im.size) > lado:
            k = lado / max(im.size)
            im = im.resize((max(28, int(im.width * k)), max(28, int(im.height * k))))
        return im

    def ver(self, imagens, pergunta, max_tokens=700, lado=1344):
        if not isinstance(imagens, (list, tuple)):
            imagens = [imagens]
        lados = lado if isinstance(lado, (list, tuple)) else [lado] * len(imagens)
        cont = [{"type": "image", "image": self._img(p, l)} for p, l in zip(imagens, lados)]
        cont.append({"type": "text", "text": pergunta})
        ent = self.proc.apply_chat_template(
            [{"role": "user", "content": cont}], tokenize=True, add_generation_prompt=True,
            return_dict=True, return_tensors="pt").to(self.dev)
        with self.torch.inference_mode():
            out = self.model.generate(**ent, max_new_tokens=max_tokens, do_sample=False)
        return self.proc.batch_decode(out[:, ent["input_ids"].shape[1]:],
                                      skip_special_tokens=True)[0].strip()

    def ver_json(self, imagens, pergunta, padrao=None, **kw):
        txt = self.ver(imagens, pergunta + "\nAnswer with ONE valid JSON object and nothing else.", **kw)
        return _json(txt, padrao)


def _json(txt, padrao=None):
    """O primeiro objeto JSON do texto (o modelo às vezes cerca com ```json)."""
    t = re.sub(r"^```(?:json)?|```$", "", txt.strip(), flags=re.M).strip()
    a = t.find("{")
    if a < 0:
        return padrao
    nivel, dentro, esc = 0, False, False
    for i in range(a, len(t)):
        c = t[i]
        if dentro:
            if esc: esc = False
            elif c == "\\": esc = True
            elif c == '"': dentro = False
        elif c == '"': dentro = True
        elif c == "{": nivel += 1
        elif c == "}":
            nivel -= 1
            if nivel == 0:
                try:
                    return json.loads(t[a:i + 1])
                except ValueError:
                    break
    try:
        return json.loads(t[a:] + "}")
    except ValueError:
        return padrao


# --------------------------------------------------------------------------
# texto: OCR determinístico para achar o nome antigo (o VLM confirma o resto)
# --------------------------------------------------------------------------
_OCR = None


def ocr_linhas(caminho):
    """[(texto, confiança, caixa)] do quadro inteiro (RapidOCR)."""
    global _OCR
    try:
        if _OCR is None:
            from rapidocr_onnxruntime import RapidOCR
            _OCR = RapidOCR()
        import numpy as np
        from PIL import Image
        im = np.asarray(Image.open(caminho).convert("RGB"))[:, :, ::-1]
        res, _ = _OCR(im)
        out = []
        for box, txt, conf in (res or []):
            xs = [p[0] for p in box]; ys = [p[1] for p in box]
            out.append((txt, float(conf), [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))]))
        return out
    except Exception:
        return []


def _letras(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _parecido(a, b):
    import difflib
    return difflib.SequenceMatcher(None, a, b).ratio()


def letra_chapada(caminho, texto, ocr):
    """O texto `texto` no quadro é lettering gráfico? Procura as caixas do OCR
    que batem com ele e mede a cor das letras: grande, de cor viva (ou branco
    puro) e CHAPADA (quase sem variação) = posto pelo editor de vídeo."""
    import difflib
    try:
        import numpy as np
        from PIL import Image
        im = np.asarray(Image.open(caminho).convert("RGB")).astype(np.float32)
    except Exception:
        return False
    H, W = im.shape[:2]
    alvo = re.sub(r"[^a-z0-9$%]", "", texto.lower())
    if not alvo:
        return False
    for t, conf, (x0, y0, x1, y1) in ocr:
        tt = re.sub(r"[^a-z0-9$%]", "", t.lower())
        if not tt or not (tt in alvo or alvo in tt or difflib.SequenceMatcher(None, tt, alvo).ratio() >= 0.7):
            continue
        if (y1 - y0) < H * 0.035:                      # pequeno demais para ser chamada gráfica
            continue
        rec = im[max(0, y0):y1, max(0, x0):x1].reshape(-1, 3)
        if len(rec) < 200:
            continue
        mx, mn = rec.max(1), rec.min(1)
        sat = np.where(mx > 1, (mx - mn) / np.maximum(mx, 1), 0)
        vivos = (sat > 0.55) & (mx > 140)
        brancos = (sat < 0.18) & (mx > 220)
        for sel in (vivos, brancos):
            if sel.mean() < 0.08:
                continue
            px = rec[sel]
            # cor dominante: fica com o que está perto da mediana
            med = np.median(px, axis=0)
            perto = np.sqrt(((px - med) ** 2).sum(1)) < 60
            if perto.mean() >= 0.6 and float(px[perto].std(0).mean()) < 16:
                return True
    return False


def texto_junto(ocr, conf_min=0.5, fora=None):
    """As linhas lidas pelo OCR numa frase só, de cima para baixo: o nome do
    produto costuma vir quebrado em linhas ("HONEY" / "PEAK" / "GELATIN") e,
    linha por linha, nenhuma delas é o nome antigo. `fora` = (y0, y1) a pular."""
    linhas = []
    for t, c, b in ocr:
        cy = (b[1] + b[3]) / 2
        if c < conf_min or (fora and fora[0] <= cy <= fora[1]):
            continue
        linhas.append((round(cy / 12), b[0], t))
    return " ".join(t for _, _, t in sorted(linhas))


def cita_antigo(texto, antigo, novo=""):
    """O texto cita o produto ANTIGO? Tolera erro de leitura/grafia do gerador
    ("Horse Peak Gelatin", "Honeypeak"). Palavras que o nome novo também tem
    ("Honey") não contam sozinhas."""
    t = _letras(texto)
    if not t:
        return False
    alvo = _letras(antigo)
    if alvo and alvo in t:
        return True
    pal_ant = [w for w in re.findall(r"[a-z0-9]+", antigo.lower()) if len(w) >= 3]
    pal_nov = set(re.findall(r"[a-z0-9]+", (novo or "").lower()))
    proprias = [w for w in pal_ant if w not in pal_nov]          # ex.: peak, gelatin
    toks = re.findall(r"[a-z0-9]+", texto.lower())
    achou = 0
    for w in proprias:
        if any(_parecido(w, x) >= 0.8 for x in toks) or w in t:
            achou += 1
    if proprias and achou >= max(1, min(2, len(proprias))):
        return True
    # forma curta do nome: DUAS palavras seguidas do nome antigo, sendo ao menos
    # uma que o nome novo não tem ("HONEY PEAK", "Honeypeak"). Era o que mais
    # escapava: o rótulo antigo traz "HONEY PEAK" grande e "GELATIN" pequeno.
    todas = re.findall(r"[a-z0-9]+", antigo.lower())
    for i in range(len(todas) - 1):
        w1, w2 = todas[i], todas[i + 1]
        if (w1 in pal_nov and w2 in pal_nov) or len(w1) + len(w2) < 6:
            continue
        if (w1 + w2) in t:
            return True
        for j in range(len(toks) - 1):
            if _parecido(w1, toks[j]) >= 0.8 and _parecido(w2, toks[j + 1]) >= 0.8:
                return True
    # nome inteiro com uma palavra trocada pelo gerador ("Horse Peak Gelatin")
    if len(alvo) >= 8:
        n = len(alvo)
        for i in range(0, max(1, len(t) - n + 1)):
            if _parecido(alvo, t[i:i + n]) >= 0.82:
                return True
    return False


def trocar_nome(texto, antigo, novo):
    """Troca o nome antigo pelo novo dentro de um texto da tela, mantendo o resto
    e o jeito de escrever (TUDO MAIÚSCULO continua maiúsculo)."""
    letras = [c for c in texto if c.isalpha()]
    if letras and all(c.isupper() for c in letras):
        novo = novo.upper()
    elif letras and all(c.islower() for c in letras):
        novo = novo.lower()
    pad = r"\s*".join(re.escape(w) for w in antigo.split())
    r, n = re.subn(pad, novo, texto, flags=re.I)
    if n:
        return r
    # grafia torta: troca o trecho mais parecido com o nome antigo
    toks = texto.split()
    k = len(antigo.split())
    melhor = (0.0, None)
    for m in (k, k - 1, k + 1):
        if m < 1:
            continue
        for i in range(0, len(toks) - m + 1):
            s = _parecido(_letras(" ".join(toks[i:i + m])), _letras(antigo))
            if s > melhor[0]:
                melhor = (s, (i, m))
    if melhor[1] and melhor[0] >= 0.7:
        i, m = melhor[1]
        return " ".join(toks[:i] + [novo] + toks[i + m:])
    return texto


# --------------------------------------------------------------------------
def cmd_rotulo(a):
    prog(0.05, "abrindo o modelo de leitura de imagem")
    olho = Olho()
    prog(0.4, "lendo o rótulo do produto novo")
    r = olho.ver_json(a.imagem, (
        "This is the packaging of a product. Describe it so that an image-editing model can "
        "reproduce it exactly inside another photo. Return JSON with these keys:\n"
        '"nome": the product name exactly as printed on the label,\n'
        '"recipiente": container type, shape, material and color (e.g. amber glass dropper bottle),\n'
        '"tampa": cap or lid type and color,\n'
        '"rotulo": label background colors and layout in one sentence,\n'
        '"textos": list of every text printed on the label, exactly as written, top to bottom,\n'
        '"arte": illustrations or icons on the label in one sentence,\n'
        '"conteudo": what is visible inside the container, if anything (e.g. orange gummies), else "".'),
        padrao={}, max_tokens=600) or {}
    nome = str(r.get("nome") or "").strip()
    partes = []
    if r.get("recipiente"): partes.append(str(r["recipiente"]).strip().rstrip("."))
    if r.get("tampa"): partes.append("with " + str(r["tampa"]).strip().rstrip("."))
    if r.get("conteudo"): partes.append("containing " + str(r["conteudo"]).strip().rstrip("."))
    if r.get("rotulo"): partes.append("label: " + str(r["rotulo"]).strip().rstrip("."))
    textos = [str(t).strip() for t in (r.get("textos") or []) if str(t).strip()][:14]
    if textos:
        partes.append("label text, exactly: " + " / ".join(f"'{t}'" for t in textos))
    if r.get("arte"): partes.append("artwork: " + str(r["arte"]).strip().rstrip("."))
    desc = "; ".join(partes)
    out = {"nome": nome, "descricao": desc, "bruto": r}
    if a.saida:
        save_json(a.saida, out)
    print("JSON " + json.dumps(out, ensure_ascii=False), flush=True)
    print(f"OK rotulo nome={nome!r} chars={len(desc)}", flush=True)


def _pergunta_cena(antigo):
    tipos = "\n".join(f'- "{k}": {v}' for k, v in TIPOS.items())
    return (
        "This is one frame of a vertical sales video. The product being advertised in this "
        f"frame is named \"{antigo}\".\nReturn JSON with these keys:\n"
        f'"tipo": the ONE best match from this list:\n{tipos}\n- "outro": none of the above,\n'
        '"movimento": one English sentence describing the subtle natural motion this shot would '
        "have as a 5-second video clip (camera and people), without anyone opening, shaking or "
        "moving the product,\n"
        '"pessoas": number of people visible (0, 1, 2...),\n'
        '"legenda": the subtitle/caption text burned at the bottom or middle of the frame, or "",\n'
        '"lettering": big graphic text laid OVER the video as an editing effect (price, number, '
        'headline; NOT the subtitle and NOT text that physically exists in the scene), exactly as '
        'written, or "",\n'
        '"textos_cena": list of texts that physically exist in the scene OUTSIDE the product label '
        "(phone or computer screen, sign, box, paper, shirt), each exactly as written, longest first, "
        "max 12 items.")


def _produto_visivel(olho, ref, quadro, antigo):
    """O produto do print (imagem 1) aparece no quadro (imagem 2)? Só responde
    False quando o modelo diz claramente que não e conta zero; qualquer dúvida
    ou resposta torta vale True (a cena continua sendo trocada)."""
    perg = (f'Image 1 is a product (a package named "{antigo}"). Image 2 is one frame of a sales video. '
            "Is the product from image 1 (the same bottle/label, or its box) visible anywhere in image 2, "
            "even small, blurred or partly hidden? Return JSON: "
            '{"produto_visivel": true or false, "quantos": number, "onde": "short description"}')
    r = olho.ver_json([ref, quadro], perg, padrao={}, max_tokens=90, lado=[448, 1120]) or {}
    try:
        n = float(r.get("quantos") or 0)
    except (TypeError, ValueError):
        n = 1
    return not (r.get("produto_visivel") is False and n == 0)


def _sem_produto(olho, proj, P, g, quadro, tq, a, ocr, citam):
    """True só quando há certeza de que a cena NÃO mostra o produto antigo.

    O detector marca cena parecida (tela de celular, caixa de outra marca) e,
    no automático, ela era refeita por IA à toa: gasto, e risco de estragar
    uma cena que estava boa. Para deixar uma cena de fora TUDO tem de concordar:
    detector com nota fraca, nenhum texto com o nome antigo, e o modelo dizendo
    "não aparece" em DOIS quadros diferentes da cena."""
    import subprocess
    if not (a.ref and os.path.exists(a.ref)):
        return False
    planos = [p for p in P.get("planos", []) if p.get("grupo") == g and p.get("pote")]
    if not planos or max(float(p.get("nota") or 1) for p in planos) >= 0.5:
        return False
    if citam or cita_antigo(texto_junto(ocr), a.antigo, a.novo):
        return False
    if _produto_visivel(olho, a.ref, quadro, a.antigo):
        return False
    # segunda leitura: outro trecho do grupo, ou outro instante do mesmo trecho
    outro = next((p for p in planos if tq is None or not (p["t0"] <= float(tq) < p["t1"])), None)
    if outro is not None:
        t2 = (outro["t0"] + outro["t1"]) / 2
    else:
        p = planos[0]
        m = (p["t0"] + p["t1"]) / 2
        t2 = p["t0"] + (p["t1"] - p["t0"]) * (0.2 if tq is None or float(tq) >= m else 0.8)
    q2 = proj / "_cenas" / f"{g}_2.jpg"
    q2.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t2:.2f}", "-i", P["video"], "-frames:v", "1",
                    "-q:v", "2", str(q2)], capture_output=True)
    if not q2.exists():
        return False
    try:
        if cita_antigo(texto_junto(ocr_linhas(str(q2))), a.antigo, a.novo):
            return False
        return not _produto_visivel(olho, a.ref, str(q2), a.antigo)
    finally:
        try:
            q2.unlink()
        except OSError:
            pass


def cmd_cenas(a):
    proj = Path(a.proj)
    G = load_json(proj / "grupos.json", {}) or {}
    Q = load_json(proj / "quadros.json", {}) or {}
    alvo = sorted(set(G) | set(Q))
    if a.grupos:
        alvo = [g for g in alvo if g in set(a.grupos.split(","))]
    V = load_json(proj / "visao.json", {}) or {}
    falta = [g for g in alvo if a.refazer or g not in V]
    if not falta:
        print(f"OK cenas lidas=0 total={len(V)}", flush=True); return
    prog(0.03, "abrindo o modelo de leitura de imagem")
    olho = Olho()
    perg = _pergunta_cena(a.antigo)
    P_ = load_json(proj / "planos.json", {}) or {}
    for i, g in enumerate(falta):
        quadro = (G.get(g) or Q.get(g) or {}).get("quadro") or str(proj / "grupos" / g / "orig.png")
        if not os.path.exists(quadro):
            continue
        prog(0.1 + 0.9 * i / len(falta), f"lendo a cena {g} ({i + 1}/{len(falta)})")
        r = olho.ver_json(quadro, perg, padrao={}, max_tokens=420, lado=1120) or {}
        tipo = str(r.get("tipo") or "outro").strip().lower()
        if tipo not in TIPOS:
            tipo = "outro"
        # texto na tela: o que o modelo leu + OCR do quadro (não depende do modelo)
        textos = [str(t).strip() for t in (r.get("textos_cena") or []) if str(t).strip()]
        vistos = {_letras(t) for t in textos}
        ocr = ocr_linhas(quadro)
        for t, conf, _box in ocr:
            if conf >= 0.6 and _letras(t) not in vistos and len(_letras(t)) >= 4:
                textos.append(t); vistos.add(_letras(t))
        legenda = str(r.get("legenda") or "").strip()
        lettering = str(r.get("lettering") or "").strip()
        # só vale lettering GRÁFICO (cor chapada posta pelo editor). Placa de
        # loja, camiseta ou papel na cena têm textura e luz: se fossem tratados
        # como lettering, o app mandaria apagar texto que é da própria cena.
        if lettering and not letra_chapada(quadro, lettering, ocr):
            lettering = ""
        # Lettering com o NOME ANTIGO: ele é copiado do vídeo original por cima
        # do vídeo novo, então traria o nome antigo de volta. Nesse caso deixa
        # de ser "lettering a copiar" e vira um texto da cena a trocar — a
        # imagem nova já sai com o nome novo escrito no lugar.
        if lettering and cita_antigo(lettering, a.antigo, a.novo):
            if _letras(lettering) not in {_letras(t) for t in textos}:
                textos.insert(0, lettering)
            lettering = ""
        citam = []
        for t in textos:
            if _letras(t) in (_letras(legenda), _letras(lettering)):
                continue
            if cita_antigo(t, a.antigo, a.novo):
                citam.append(t)
        trocas = []
        if a.novo:
            for t in citam[:8]:
                n_ = trocar_nome(t, a.antigo, a.novo)
                if n_ != t:
                    trocas.append([t, n_])
        leg_y = None                                     # onde fica a legenda neste quadro
        if legenda:
            ys = [b for t, c, b in ocr if len(_letras(t)) >= 3 and _letras(t) in _letras(legenda)]
            if ys:
                leg_y = [min(b[1] for b in ys), max(b[3] for b in ys)]
        V[g] = {"tipo": tipo, "movimento": str(r.get("movimento") or "").strip(),
                "pessoas": r.get("pessoas"), "legenda": legenda, "lettering": lettering,
                "textos": textos[:24], "citam_antigo": citam[:8], "trocas": trocas, "legenda_y": leg_y}
        try:
            tq = (G.get(g) or Q.get(g) or {}).get("t")
            if _sem_produto(olho, proj, P_, g, quadro, tq, a, ocr, citam):
                V[g]["produto"] = False
                print(f"  {g}: o produto antigo não aparece nesta cena", flush=True)
        except Exception as e:
            print(f"  {g}: não deu para conferir se o produto aparece ({str(e)[:80]})", flush=True)
        save_json(proj / "visao.json", V)
    try:
        _lettering_por_trecho(proj, G, Q, V, set(falta), olho, perg, a)
    except Exception as e:
        print(f"  leitura de lettering por trecho falhou ({str(e)[:120]}): segue sem", flush=True)
    print(f"OK cenas lidas={len(falta)} total={len(V)}", flush=True)


def _lettering_por_trecho(proj, G, Q, V, grupos, olho, perg, a):
    """O quadro lido de cada grupo vem de UM trecho. Quando a mesma filmagem
    aparece em vários trechos e o lettering ("$33 PER BOTTLE") entra só num
    deles, ele passava despercebido e o trecho saía sem o lettering. Aqui os
    outros trechos são lidos pelo OCR (rápido); o modelo só é chamado onde
    aparece um texto grande que não estava no quadro do grupo."""
    import subprocess
    P = load_json(proj / "planos.json", {}) or {}
    video, Hq = P.get("video"), float(P.get("h") or 0)
    if not video or not Hq:
        return
    ys = [v["legenda_y"] for v in V.values() if v.get("legenda_y")]
    faixa = None
    if ys:
        import statistics
        faixa = (statistics.median(y[0] for y in ys) - 0.04 * Hq, statistics.median(y[1] for y in ys) + 0.04 * Hq)
    cand = []
    for p in P.get("planos", []):
        g = p.get("grupo")
        if not p.get("pote") or g not in grupos or g not in V or p["t1"] - p["t0"] < 0.6:
            continue
        tq = (G.get(g) or Q.get(g) or {}).get("t")
        if tq is not None and p["t0"] <= float(tq) < p["t1"]:
            continue                                         # o quadro do grupo já é deste trecho
        cand.append((g, p))
    tmp = proj / "_cenas"
    tmp.mkdir(parents=True, exist_ok=True)
    for j, (g, p) in enumerate(cand):
        if j % 4 == 0:
            prog(0.9 + 0.1 * j / max(1, len(cand)), f"conferindo lettering nos outros trechos ({j + 1}/{len(cand)})")
        t = p["t0"] + (p["t1"] - p["t0"]) * 0.6
        q = tmp / f"{g}_{p['id']}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1",
                        "-q:v", "2", str(q)], capture_output=True)
        if not q.exists():
            continue
        ocr = ocr_linhas(str(q))
        sabidos = {_letras(x) for x in V[g].get("textos", [])} | {_letras(V[g].get("legenda") or "")}
        grandes = []
        for txt, conf, box in ocr:
            if conf < 0.7 or len(_letras(txt)) < 2 or (box[3] - box[1]) < 0.045 * Hq:
                continue
            cy = (box[1] + box[3]) / 2
            if faixa and faixa[0] <= cy <= faixa[1]:
                continue                                     # é a legenda
            if _letras(txt) in sabidos or any(_letras(txt) in x for x in sabidos if len(x) >= 4):
                continue                                     # já estava no quadro do grupo (rótulo, placa)
            grandes.append(txt)
        if grandes:
            r = olho.ver_json(str(q), perg, padrao={}, max_tokens=420, lado=1120) or {}
            let = str(r.get("lettering") or "").strip()
            if let and letra_chapada(str(q), let, ocr) and not cita_antigo(let, a.antigo, a.novo):
                V[g].setdefault("lettering_planos", []).append(
                    {"t0": p["t0"], "t1": p["t1"], "texto": let})
                save_json(proj / "visao.json", V)
                print(f"  lettering “{let}” só no trecho de {p['t0']:.1f}s do grupo {g}", flush=True)
        try:
            q.unlink()
        except OSError:
            pass


def _checar(olho, img, pote, antigo, novo, ver_legenda=True):
    """Motivos de reprovação de um quadro editado ([] = aprovado) e a resposta crua."""
    motivos = []
    # 1) nome antigo em qualquer texto do quadro (OCR: não depende do modelo)
    ocr = ocr_linhas(img)
    for t, conf, _box in ocr:
        if conf >= 0.5 and cita_antigo(t, antigo, novo):
            motivos.append(f"nome antigo ainda aparece: “{t[:60]}”")
            break
    if not motivos and cita_antigo(texto_junto(ocr), antigo, novo):
        motivos.append("nome antigo ainda aparece (escrito em mais de uma linha)")
    # 2) leitura NEUTRA pelo modelo: só o quadro, sem dizer os nomes nem mostrar
    # o pote novo. Com o pote de referência ao lado e os nomes na pergunta, ele
    # "lia" o nome novo até em quadro com o pote antigo (medido) — aqui ele só
    # relata o que está escrito, e a comparação com o nome antigo é do código.
    perg = (
        "This image is one frame of a sales video. Return JSON with these keys:\n"
        '"nomes_nos_produtos": list of every brand or product name you can actually read on product '
        "packages in the frame (bottles, jars, pouches, boxes), exactly as printed ([] if none is readable),\n"
        '"outros_textos": list of other texts that exist in the scene (phone or computer screen, sign, '
        "paper, shirt), exactly as written, max 10,\n"
        '"legenda": subtitle/caption text burned over the frame by the video editor, or "" if there is none,\n'
        '"defeito": one short sentence if a product is deformed, duplicated, has garbled label '
        'text or a person has a distorted face/hand, else "".')
    r = olho.ver_json(img, perg, padrao={}, max_tokens=260, lado=1120) or {}
    lidos = [str(x).strip() for x in (r.get("nomes_nos_produtos") or []) if str(x).strip()]
    outros = [str(x).strip() for x in (r.get("outros_textos") or []) if str(x).strip()]
    for t in lidos + outros:
        if cita_antigo(t, antigo, novo) and not any("nome antigo" in m for m in motivos):
            motivos.append(f"nome antigo ainda aparece: “{t[:60]}”")
    if ver_legenda and str(r.get("legenda") or "").strip():
        motivos.append("sobrou legenda gravada na imagem")
    if str(r.get("defeito") or "").strip().lower() not in ("", "none", "no", "n/a", "none."):
        motivos.append("defeito: " + str(r["defeito"]).strip()[:90])
    return motivos, r


def cmd_conferir(a):
    import subprocess
    proj = Path(a.proj)
    G = load_json(proj / "grupos.json", {}) or {}
    E = load_json(proj / "estado.json", {}) or {}
    chave = "video" if a.videos else "img"
    alvo = [g for g, d in sorted(G.items()) if d.get(chave) and os.path.exists(d[chave])]
    if a.grupos:
        alvo = [g for g in alvo if g in set(a.grupos.split(","))]
    arq = proj / ("conferencia_videos.json" if a.videos else "conferencia.json")
    C = load_json(arq, {}) or {}
    pote = E.get("pote_novo") if E.get("pote_novo") and os.path.exists(E["pote_novo"]) else None
    if not alvo:
        print("OK conferidas=0 reprovadas=0", flush=True)
        return
    prog(0.03, "abrindo o modelo de leitura de imagem")
    olho = Olho()
    ruins = 0
    for i, g in enumerate(alvo):
        d = G[g]
        prog(0.1 + 0.9 * i / len(alvo), f"conferindo {'o vídeo' if a.videos else 'a imagem'} de {g} "
                                        f"({i + 1}/{len(alvo)})")
        if a.videos:
            # o fim do clipe é onde o pote costuma deformar ou o rótulo borrar
            motivos, bruto = [], {}
            for k, fr in enumerate((0.9,)):
                q = proj / "grupos" / g / f"_conf_{k}.jpg"
                try:
                    dur = float(subprocess.run(
                        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                         d["video"]], capture_output=True, text=True).stdout.strip() or 0)
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{dur * fr:.2f}", "-i", d["video"],
                                    "-frames:v", "1", "-q:v", "3", str(q)], capture_output=True)
                except Exception:
                    continue
                if not q.exists():
                    continue
                m, bruto = _checar(olho, str(q), pote, a.antigo, a.novo, ver_legenda=False)
                motivos += [x for x in m if x not in motivos]
                try:
                    q.unlink()
                except OSError:
                    pass
        else:
            motivos, bruto = _checar(olho, d["img"], pote, a.antigo, a.novo)
        C[g] = {"arquivo": d[chave], "ok": not motivos, "motivos": motivos, "bruto": bruto}
        ruins += bool(motivos)
        save_json(arq, C)
    print(f"OK conferidas={len(alvo)} reprovadas={ruins}", flush=True)


def cmd_achar_antigo(a):
    """Sem print do pote antigo: procura no vídeo quadros em que o produto com
    o nome antigo aparece grande e nítido, recorta e salva até 3 referências."""
    import shutil, subprocess
    from PIL import Image
    proj = Path(a.proj)
    tmp = proj / "_achar"
    tmp.mkdir(parents=True, exist_ok=True)
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                "csv=p=0", a.video], capture_output=True, text=True).stdout.strip())
    N = 40
    prog(0.03, "abrindo o modelo de leitura de imagem")
    olho = Olho()
    achados = []
    for i in range(N):
        t = dur * (0.03 + 0.94 * i / (N - 1))
        q = tmp / f"q{i:02d}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", a.video, "-frames:v", "1",
                        "-q:v", "3", str(q)], capture_output=True)
        if not q.exists():
            continue
        prog(0.08 + 0.85 * i / N, f"procurando o pote antigo no vídeo ({i + 1}/{N})")
        r = olho.ver_json(str(q), (
            f"Is a product package (bottle, jar, pouch or box) labeled \"{a.antigo}\" clearly visible in "
            "this frame? Return JSON: {\"visivel\": true or false, \"bbox_2d\": [x1, y1, x2, y2] of the "
            "single largest, sharpest one}"), padrao={}, max_tokens=80, lado=1000) or {}
        bb = r.get("bbox_2d")
        if not r.get("visivel") or not isinstance(bb, list) or len(bb) != 4:
            continue
        im = Image.open(q).convert("RGB")
        W, H = im.size
        try:
            x0, y0, x1, y1 = [float(v) for v in bb]
        except (TypeError, ValueError):
            continue
        # o Qwen3-VL devolve coordenadas de 0 a 1000, relativas ao quadro
        x0, x1 = sorted((x0 / 1000 * W, x1 / 1000 * W))
        y0, y1 = sorted((y0 / 1000 * H, y1 / 1000 * H))
        if (x1 - x0) < W * 0.08 or (y1 - y0) < H * 0.06:
            continue
        mx, my = (x1 - x0) * 0.04, (y1 - y0) * 0.04
        crop = im.crop((int(max(0, x0 - mx)), int(max(0, y0 - my)), int(min(W, x1 + mx)), int(min(H, y1 + my))))
        c = tmp / f"c{i:02d}.png"
        crop.save(c)
        # só vale se o recorte realmente mostra o nome antigo (OCR)
        lido = " ".join(t_ for t_, cf, _b in ocr_linhas(str(c)) if cf >= 0.5)
        if not cita_antigo(lido, a.antigo, ""):
            continue
        achados.append(((x1 - x0) * (y1 - y0), t, str(c)))
    achados.sort(reverse=True)
    out = []
    for k, (_ar, t, c) in enumerate(achados[:3], 1):
        dst = proj / f"pote_antigo_{k}.png"
        Image.open(c).save(dst)
        out.append(str(dst))
    shutil.rmtree(tmp, ignore_errors=True)
    print("JSON " + json.dumps(out, ensure_ascii=False), flush=True)
    print(f"OK achados={len(out)} candidatos={len(achados)}", flush=True)


def cmd_nomes_soltos(a):
    """Cenas SEM pote em que o nome antigo continua ESCRITO na tela, fora da
    legenda (um lettering, um logotipo, a tela de um site). Só avisa: quem
    decide marcar a cena é a pessoa. Lê 1 ou 2 quadros por cena com o OCR (CPU)."""
    import subprocess
    proj = Path(a.proj)
    P = load_json(proj / "planos.json", {}) or {}
    video, H = P.get("video"), float(P.get("h") or 0)
    faixa = (load_json(proj / "_blocos.json", {}) or {}).get("faixa")
    tmp = proj / "_nomes"
    tmp.mkdir(parents=True, exist_ok=True)
    planos = [p for p in P.get("planos", []) if not p.get("pote") and p["t1"] - p["t0"] >= 0.5]
    achados = []
    from concurrent.futures import ThreadPoolExecutor
    LARG = 720
    esc = float(P.get("w") or LARG) / LARG                 # do quadro pequeno para o tamanho do vídeo

    def tirar(p):
        t = p["t0"] + (p["t1"] - p["t0"]) * 0.6
        q = tmp / f"q{p['id']}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1",
                        "-vf", f"scale={LARG}:-2", "-q:v", "3", str(q)], capture_output=True,
                       creationflags=0x00004000 if os.name == "nt" else 0)
        return p, t, q

    with ThreadPoolExecutor(max_workers=3) as ex:
        for i, (p, t, q) in enumerate(ex.map(tirar, planos)):
            if i % 5 == 0:
                prog(0.02 + 0.96 * i / max(1, len(planos)),
                     f"procurando o nome antigo escrito nas outras cenas ({i + 1}/{len(planos)})")
            if not q.exists():
                continue
            visto = set()
            ocr = ocr_linhas(str(q))
            leg = ((faixa[0] - 0.02 * H) / esc, (faixa[1] + 0.02 * H) / esc) if faixa else None
            for texto, conf, box in ocr:
                if conf < 0.6 or len(_letras(texto)) < 4 or _letras(texto) in visto:
                    continue
                cy = (box[1] + box[3]) / 2
                if leg and leg[0] <= cy <= leg[1]:
                    continue                                 # é a legenda: essa o app já refaz
                if cita_antigo(texto, a.antigo, a.novo):
                    visto.add(_letras(texto))
                    achados.append({"plano": p["id"], "t0": round(p["t0"], 2), "t1": round(p["t1"], 2),
                                    "t": round(t, 2), "texto": texto})
            if not visto:                                    # nome quebrado em mais de uma linha
                junto = texto_junto(ocr, 0.6, leg)
                if cita_antigo(junto, a.antigo, a.novo):
                    achados.append({"plano": p["id"], "t0": round(p["t0"], 2), "t1": round(p["t1"], 2),
                                    "t": round(t, 2), "texto": junto[:60]})
            try:
                q.unlink()
            except OSError:
                pass
    save_json(proj / "nomes_soltos.json", achados)
    print("JSON " + json.dumps(achados, ensure_ascii=False), flush=True)
    print(f"OK nomes_soltos={len(achados)} cenas_lidas={len(planos)}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rotulo"); r.add_argument("--imagem", required=True); r.add_argument("--saida", default="")
    c = sub.add_parser("cenas"); c.add_argument("--proj", required=True); c.add_argument("--antigo", required=True)
    c.add_argument("--novo", default=""); c.add_argument("--grupos", default=""); c.add_argument("--refazer", action="store_true")
    c.add_argument("--ref", default="")
    f = sub.add_parser("conferir"); f.add_argument("--proj", required=True); f.add_argument("--antigo", required=True)
    f.add_argument("--novo", required=True); f.add_argument("--grupos", default="")
    f.add_argument("--videos", action="store_true")
    x = sub.add_parser("achar_antigo"); x.add_argument("--video", required=True)
    x.add_argument("--antigo", required=True); x.add_argument("--proj", required=True)
    n = sub.add_parser("nomes_soltos"); n.add_argument("--proj", required=True)
    n.add_argument("--antigo", required=True); n.add_argument("--novo", default="")
    a = ap.parse_args()
    {"rotulo": cmd_rotulo, "cenas": cmd_cenas, "conferir": cmd_conferir,
     "achar_antigo": cmd_achar_antigo, "nomes_soltos": cmd_nomes_soltos}[a.cmd](a)


if __name__ == "__main__":
    main()
