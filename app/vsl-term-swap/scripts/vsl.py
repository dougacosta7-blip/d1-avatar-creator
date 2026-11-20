#!/usr/bin/env python3
"""
vsl.py — troca de termos em locução longa preservando o timing original.

Cada etapa é um subcomando separado de propósito: o ponto de parada entre elas
é onde um humano confere antes de gastar tempo de máquina. Rodar tudo de enfiada
é como o trabalho sai errado.

  transcribe  áudio  -> transcript.srt / transcript.txt
  preflight          -> preflight.json  (formato, locutores, música, referências de voz)
  plan               -> script_final.txt, units.json, plan_report.md
  generate           -> gen/*.wav
  splice             -> saida.wav (mesma duração e taxa do original)
  verify             -> verify_report.md
  srt                -> legendas.srt com o timing do arquivo final

Estado fica todo em WORKDIR. Pode reexecutar qualquer etapa sem refazer as anteriores.
"""
import argparse, json, os, re, subprocess, sys, shutil
# PyTorch traz o OpenMP da Intel (libiomp5md.dll) e o CTranslate2 do
# faster-whisper traz o do LLVM (libomp140); juntos no mesmo processo o
# Windows aborta com "OMP: Error #15". Esta variavel deixa os dois conviverem.
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
import numpy as np
import soundfile as sf
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backends

# VSL_SKILL_HOME: o app roda estes scripts da pasta DELE; o ambiente e o
# FFmpeg privado continuam na pasta da skill
SKILL = os.environ.get("VSL_SKILL_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENV_PY = os.path.join(SKILL, ".venv", "bin", "python")
MODEL = os.path.expanduser("~/.cache/whisper-models/ggml-large-v3-turbo.bin")

# ---------------------------------------------------------------- utilidades

def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)

def s2f(t):
    h, m, r = t.split(":"); s, ms = r.split(",")
    return int(h)*3600 + int(m)*60 + int(s) + int(ms)/1000

def f2s(x):
    x = max(0.0, x)
    h = int(x//3600); m = int(x % 3600//60); s = int(x % 60)
    ms = int(round((x - int(x))*1000))
    if ms == 1000: ms = 0; s += 1
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def read_srt(p):
    out = []
    for blk in open(p, encoding="utf-8").read().strip().split("\n\n"):
        L = blk.split("\n")
        if len(L) >= 3:
            a, b = L[1].split(" --> ")
            out.append([int(L[0]), s2f(a), s2f(b), " ".join(L[2:]).strip()])
    return out

def write_srt(p, rows):
    with open(p, "w", encoding="utf-8") as f:
        for i, (st, en, tx) in enumerate(rows, 1):
            f.write(f"{i}\n{f2s(st)} --> {f2s(en)}\n{tx}\n\n")

def db(x):
    x = x[np.abs(x) > 0]
    return 20*np.log10(np.sqrt((x**2).mean()) + 1e-12) if len(x) else -99.0

def speech_db(a, floor=-45):
    b = a[np.abs(a) > 10**(floor/20)]
    return 20*np.log10(np.sqrt((b**2).mean()) + 1e-12) if len(b) > 200 else None

def wd(work, *parts):
    return os.path.join(work, *parts)

def load(work, name):
    return json.load(open(wd(work, name), encoding="utf-8"))

def save(work, name, obj):
    json.dump(obj, open(wd(work, name), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# ---------------------------------------------------------------- transcribe

def cmd_transcribe(a):
    os.makedirs(a.work, exist_ok=True)
    env = backends.describe()
    faltando = [k for k, v in env.items() if v == "AUSENTE"]
    if faltando:
        sys.exit(f"Faltam componentes: {', '.join(faltando)}. Rode o instalador da skill.")
    print(f"  plataforma  : {env['plataforma']}")
    print(f"  transcrição : {env['transcricao']}")
    print(f"  voz         : {env['voz']}")
    print(f"  esticamento : {env['esticamento']}")
    if "CPU, LENTO" in env["voz"]:
        print("  AVISO: sem GPU o motor de voz fica 10-25x mais lento. "
              "Uma VSL longa levaria muitas horas.")

    probe = run(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                 "-of", "json", a.audio])
    info = json.loads(probe.stdout or "{}")
    streams = info.get("streams", [])
    aud = next((s for s in streams if s.get("codec_type") == "audio"), None)
    vid = next((s for s in streams if s.get("codec_type") == "video"), None)
    if aud is None:
        sys.exit("Nenhuma faixa de áudio encontrada nesse arquivo.")
    meta = {
        "source": os.path.abspath(a.audio),
        "sample_rate": int(aud["sample_rate"]),
        "channels": int(aud["channels"]),
        "duration": float(info["format"]["duration"]),
        "has_video": vid is not None,
        "music": None,
    }

    # cópia de trabalho na taxa/canais originais: tudo o que não for trocado
    # precisa sair idêntico, então nunca reamostramos o material intacto.
    ref = wd(a.work, "original.wav")
    run(["ffmpeg", "-v", "error", "-y", "-i", a.audio, "-ar", str(meta["sample_rate"]),
         "-ac", str(meta["channels"]), "-c:a", "pcm_s16le", ref])
    if getattr(a, "music", None):
        mus = wd(a.work, "music.wav")
        run(["ffmpeg", "-v", "error", "-y", "-i", a.music, "-ar", str(meta["sample_rate"]),
             "-ac", str(meta["channels"]), "-c:a", "pcm_s16le", mus])
        vv, _ = sf.read(ref); mm, _ = sf.read(mus)
        if abs(len(mm) - len(vv)) > int(0.05*meta["sample_rate"]):
            sys.exit(f"Os stems têm comprimentos diferentes: voz {len(vv)} amostras, "
                     f"música {len(mm)}. Reexporte os dois do mesmo projeto — sem isso "
                     "a música entra deslocada em relação à voz.")
        if len(mm) != len(vv):   # diferença sub-50ms: apara sem drama
            mm = mm[:len(vv)] if len(mm) > len(vv) else np.concatenate(
                [mm, np.zeros((len(vv)-len(mm),) + mm.shape[1:], dtype=mm.dtype)])
            sf.write(mus, mm, meta["sample_rate"], subtype="PCM_16")
        meta["music"] = os.path.abspath(a.music)
    save(a.work, "source.json", meta)

    mono16 = wd(a.work, "_asr.wav")
    run(["ffmpeg", "-v", "error", "-y", "-i", a.audio, "-ar", "16000", "-ac", "1", mono16])

    print(f"transcrevendo {meta['duration']/60:.1f} min...")
    try:
        backends.transcribe(mono16, a.lang, wd(a.work, "transcript"))
    except Exception as e:
        sys.exit(str(e))

    segs = read_srt(wd(a.work, "transcript.srt"))
    print(f"  {len(segs)} segmentos, {sum(len(s[3].split()) for s in segs)} palavras")
    print(f"  formato: {meta['sample_rate']} Hz, {meta['channels']} canal(is), "
          f"{'com vídeo' if meta['has_video'] else 'SÓ ÁUDIO'}")
    if meta["music"]:
        print("  stem de música registrado — será remixado no fim, no mesmo timing")
    print("\nRevise transcript.txt contra o áudio antes de seguir — erros de transcrição")
    print("viram erros de locução. Depois rode: preflight")

# ---------------------------------------------------------------- refine

def _tempos_antigos(work):
    """True quando o words_all veio só do transcritor e o alinhador existe."""
    if not fa_disponivel(): return False
    try:
        return int(load(work, "tempos.json").get("fa", 0)) != FA_VERSAO
    except Exception:
        return True


def cmd_refine(a):
    """Reajusta o início/fim de cada segmento pelos tempos de PALAVRA.

    Os limites de segmento do whisper saem numa grade grosseira — numa VSL real
    apareceram 1975.90, 1979.90, 1980.90, e uma frase de dois segundos recebeu
    uma janela de 1.00 s. Como a janela é o que define a duração pedida ao
    modelo e o pedaço que será sobrescrito, um erro desses faz o modelo falar no
    dobro da velocidade e ainda troca o trecho errado do arquivo. Os tempos por
    palavra (com DTW) não têm esse arredondamento.
    """
    segs = read_srt(wd(a.work, "transcript.srt"))
    src = wd(a.work, "voice.wav")
    if not os.path.exists(src): src = wd(a.work, "original.wav")
    if getattr(a, "realinhar", False) and os.path.exists(wd(a.work, "words_all.json")):
        # análise antiga: as palavras já existem, só os tempos são refeitos
        # pelo alinhador de precisão (segundos, não a passada inteira)
        print(f"acertando os tempos por palavra com o alinhador de precisão...")
        x, sr0 = sf.read(src, dtype="float32")
        words = _alinhar(x, sr0, [tuple(w) for w in load(a.work, "words_all.json")])
    else:
        print(f"tempos por palavra em {os.path.basename(src)} (uma passada, demora)...")
        words = _asr_words(src, a.lang)
    if not words:
        sys.exit("Não consegui tempos por palavra. transcript.srt fica como está.")
    save(a.work, "words_all.json", words)   # o splice usa para as bordas
    save(a.work, "tempos.json", {"fa": FA_VERSAO if fa_disponivel() else 0})
    print(f"  {len(words)} palavras")

    import difflib
    # MESMA tokenização dos dois lados. O transcript passa por _TOK (que separa
    # "5.5." em "5","5") e as palavras do arquivo passavam só por _AW ("55"):
    # a última palavra da frase nunca casava, o fim do segmento ficava ANTES
    # do número, e o número original sobrevivia fora da janela — o "5.5, 5.5"
    # dobrado visto em três arquivos diferentes.
    W = []; WIDX = []                         # subtoken -> índice em words
    for k, (w, _, _) in enumerate(words):
        for sub in _TOK(w):
            W.append(_AW(sub)); WIDX.append(k)
    S = []                                   # palavra -> índice do segmento
    flat = []
    for i, (_, _, _, t) in enumerate(segs):
        for w in _TOK(t):
            flat.append(_AW(w)); S.append(i)

    # As duas listas vêm do mesmo áudio e do mesmo modelo, então casam quase
    # inteiras; o que não casar simplesmente não move o segmento.
    hit = {}
    # Troca 1:1 também é a MESMA palavra (as duas passadas do transcritor
    # escrevem diferente: "site." / "side."). Só com os blocos iguais, a última
    # palavra da frase ficava sem par, o segmento terminava antes dela e a
    # janela de corte deixava o "side." original de fora — no resultado saía
    # "...back to the site. side." (regravada + original).
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, flat, W, autojunk=False).get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                hit.setdefault(S[i1+k], []).append(words[WIDX[j1+k]])

    moved = 0; big = 0; rej = 0
    out = []
    for i, (n, st, en, t) in enumerate(segs):
        ws = hit.get(i)
        if ws:
            ns, ne = ws[0][1], max(w[2] for w in ws)
            # A VSL repete frases inteiras ("That's when you...") e o alinhador
            # casa o segmento com a OUTRA ocorrência, a minutos de distância —
            # dois segmentos chegaram a sair com duração negativa. O ajuste aqui
            # é de refinamento: o que se afasta muito do tempo original é
            # casamento errado, não medição melhor.
            dur, odur = ne - ns, max(en - st, 1e-6)
            if (dur >= 0.2 and abs(ns-st) <= 1.5 and abs(ne-en) <= 1.5
                    and 0.5 <= dur/odur <= 2.0):
                if abs(dur - odur) > 0.5: big += 1
                st, en = ns, ne; moved += 1
            else:
                rej += 1
        out.append((st, en, t))

    # os segmentos não podem se sobrepor depois do ajuste
    for i in range(len(out)-1):
        if out[i][1] > out[i+1][0]:
            mid = (out[i][1] + out[i+1][0])/2
            out[i] = (out[i][0], mid, out[i][2])
            out[i+1] = (mid, out[i+1][1], out[i+1][2])

    # (na passada "realinhar" os locutores já foram contados pelos números
    # dos segmentos: renumerar ali trocaria a voz das frases)
    n_ref = 0
    if not getattr(a, "realinhar", False):
        out, n_ref = _repartir_emendados(out, words)
    if n_ref:
        print(f"  {n_ref} trecho(s) que o transcritor emendou numa frase só "
              "foram repartidos em frases pelas palavras faladas")
        try:
            with open(wd(a.work, "transcript.txt"), "w", encoding="utf-8") as f:
                for _, _, t in out: f.write(t + "\n")
        except OSError:
            pass
    write_srt(wd(a.work, "transcript.srt"), out)
    print(f"  {moved} de {len(segs)} segmentos reajustados ({big} com mudança > 0.5s)")
    if rej: print(f"  {rej} ajuste(s) recusados por serem grandes demais (casamento errado)")
    print("\nRode plan de novo — as janelas mudaram.")


def _repartir_emendados(segs, words, max_dur=11.0, limite=14.0):
    """segs = [(início, fim, texto)], words = [(palavra, t0, t1)].

    O transcritor às vezes emenda minutos de fala num segmento só, sem
    pontuação e com palavra inventada no meio (numa VSL real: 93 s, 62 s e
    228 s; 13 menções do produto estavam ali dentro). Frase desse tamanho não
    dá para regravar — era "pulada" e ficava com o nome antigo no áudio.

    Aqui todo segmento mais longo que `limite` é refeito com as palavras da
    transcrição palavra por palavra (que tem pontuação e tempo certo) e
    repartido em frases de até `max_dur` segundos: no ponto final quando
    existe, senão na maior pausa. Devolve (segmentos, quantos foram refeitos)."""
    out, n = [], 0
    fim_frase = lambda w: w.rstrip('"”’\')').endswith((".", "?", "!"))
    for st, en, t in segs:
        if en - st <= limite:
            out.append((st, en, t)); continue
        ws = [w for w in words if st - 0.05 <= (w[1] + w[2]) / 2 <= en + 0.05]
        if len(ws) < 4:
            out.append((st, en, t)); continue
        # 1) frases pela pontuação
        frases, cur = [], []
        for w in ws:
            cur.append(w)
            if fim_frase(str(w[0])) and cur[-1][2] - cur[0][1] >= 0.8:
                frases.append(cur); cur = []
        if cur:
            frases.append(cur)
        # 2) frase ainda longa: corta na maior pausa (ou no meio), até caber
        pend, curtas = list(frases), []
        while pend:
            f = pend.pop(0)
            if f[-1][2] - f[0][1] <= max_dur or len(f) < 4:
                curtas.append(f); continue
            a_, b_ = len(f) // 4, len(f) - len(f) // 4
            k = max(range(max(1, a_), max(2, b_)), key=lambda i: (
                f[i][1] - f[i - 1][2] + (0.25 if str(f[i - 1][0]).endswith((",", ";", ":")) else 0.0)))
            pend[:0] = [f[:k], f[k:]]
        novos = [(float(f[0][1]), float(f[-1][2]), " ".join(str(w[0]) for w in f)) for f in curtas if f]
        if len(novos) < 2:
            out.append((st, en, t)); continue
        out += novos; n += 1
    return out, n


def cmd_retempo(a):
    """Corrige o tempo de frases que o transcritor marcou errado.

    Às vezes a frase sai com 0.3 s para 25 sílabas: linha repetida/inventada
    pelo transcritor, ou tempos colapsados numa região. O refine não move um
    segmento mais de 1.5 s (casamento errado costuma ser isso), então o tempo
    ruim fica. Aqui: transcreve de novo SÓ a vizinhança (±8 s), casa as frases
    daquela região com as palavras novas e:
      - frase achada: novo início/fim (e as palavras da região no words_all);
      - frase não achada: não é falada ali — grava em retempo.json como
        "nao_falada", para manter o áudio original nela.
    """
    import difflib
    alvo = [x.strip() for x in (a.units or "").split(",") if x.strip()]
    segs = read_srt(wd(a.work, "transcript.srt"))
    idx = {n: i for i, (n, _, _, _) in enumerate(segs)}
    alvos = set()
    for u in alvo:
        m = re.match(r"u_(\d+)_(\d+)$", u)
        if m:
            for n in range(int(m.group(1)), int(m.group(2)) + 1):
                if n in idx: alvos.add(idx[n])
    if not alvos:
        sys.exit("Nenhuma frase para corrigir.")
    src = wd(a.work, "voice.wav")
    if not os.path.exists(src): src = wd(a.work, "original.wav")
    info = sf.info(src)
    total = info.frames / info.samplerate
    wall_p = wd(a.work, "words_all.json")
    wall = [list(w) for w in load(a.work, "words_all.json")] if os.path.exists(wall_p) else []

    # regiões: alvos próximos viram uma só
    ordem = sorted(alvos)
    grupos = [[ordem[0]]]
    for i in ordem[1:]:
        if segs[i][1] - segs[grupos[-1][-1]][2] < 10: grupos[-1].append(i)
        else: grupos.append([i])

    res = {}
    for g in grupos:
        lo = max(0.0, min(segs[i][1] for i in g) - 8.0)
        hi = min(total, max(segs[i][2] for i in g) + 8.0)
        print(f"  região {lo:.1f}s–{hi:.1f}s: transcrevendo de novo...", flush=True)
        tmp = wd(a.work, "_retempo.wav")
        x, sr = sf.read(src, start=int(lo*info.samplerate), stop=int(hi*info.samplerate))
        sf.write(tmp, x, sr)
        try:
            loc = [(w, s + lo, e + lo) for w, s, e in _asr_words(tmp, a.lang)]
        finally:
            if os.path.exists(tmp): os.remove(tmp)
        # frases da região: as que caem dentro da janela (os alvos sempre)
        reg = sorted(set(g) | {i for i, (_, s, e, _) in enumerate(segs)
                               if s >= lo + 0.5 and e <= hi - 0.5})
        W = []; WIDX = []
        for k, (w, _, _) in enumerate(loc):
            for sub in _TOK(w):
                W.append(_AW(sub)); WIDX.append(k)
        flat = []; S = []
        for i in reg:
            for w in _TOK(segs[i][3]):
                flat.append(_AW(w)); S.append(i)
        hit = {}
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, flat, W, autojunk=False).get_opcodes():
            if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
                for k in range(i2 - i1):
                    hit.setdefault(S[i1+k], []).append(loc[WIDX[j1+k]])
        for i in reg:
            n_tok = max(1, len(_TOK(segs[i][3])))
            ws = hit.get(i, [])
            ok = len(ws) >= max(2, 0.6 * n_tok)
            if ok:
                ns, ne = ws[0][1], max(w[2] for w in ws)
                ok = ne - ns >= 0.08 * n_tok      # tempo plausível para a frase
            if ok and i in alvos:
                # só as frases pedidas mudam: as vizinhas já têm áudio gerado
                # para o tempo que tinham
                n, st, en, t = segs[i]
                segs[i] = [n, ns, ne, t]
                res[f"seg_{n}"] = "corrigida"
                print(f"    frase {n}: {st:.2f}–{en:.2f}s -> {ns:.2f}–{ne:.2f}s", flush=True)
            elif i in alvos:
                res[f"seg_{segs[i][0]}"] = "nao_falada"
                res.setdefault("_textos", []).append(segs[i][3])
                print(f"    frase {segs[i][0]}: não é falada aqui (manter o áudio original)",
                      flush=True)
        # palavras da região (miolo, longe das bordas cortadas) no words_all
        if wall:
            c0, c1 = lo + 1.0, hi - 1.0
            meio = lambda w: (w[1] + w[2]) / 2
            fora = [w for w in wall if not (c0 <= meio(w) <= c1)]
            dentro = [list(w) for w in loc if c0 <= meio(w) <= c1]
            wall = sorted(fora + dentro, key=lambda w: w[1])
    # ordem e sobreposição: frase não pode começar antes da anterior acabar
    for i in range(1, len(segs)):
        if segs[i][1] < segs[i-1][2]:
            if i in alvos or (i-1) in alvos:
                mid = (segs[i-1][2] + segs[i][1]) / 2
                segs[i-1][2] = max(segs[i-1][1] + 0.05, mid)
                segs[i][1] = min(segs[i][2] - 0.05, mid)
    write_srt(wd(a.work, "transcript.srt"), [(s, e, t) for _, s, e, t in segs])
    if wall:
        save(a.work, "words_all.json", wall)
    save(a.work, "retempo.json", res)
    nf = sum(1 for v in res.values() if v == "nao_falada")
    nc = sum(1 for v in res.values() if v == "corrigida")
    print(f"OK {nc} corrigida(s), {nf} não falada(s)")


# ---------------------------------------------------------------- preflight

def _mono(work):
    """Mono para energia, diarização e referência de voz do clone.

    No fluxo do arquivo mixado isso PRECISA sair da voz isolada. Uma referência
    com música faz o modelo clonar a música junto com a voz, e medir energia no
    mix escolheria bordas em pontos onde só a trilha está tocando.
    """
    p = wd(work, "voice.wav")
    if not os.path.exists(p): p = wd(work, "original.wav")
    x, sr = sf.read(p)
    x = x.astype(np.float32)
    return (x.mean(1) if x.ndim > 1 else x), sr

def _check_music(mono, sr):
    """Música tem picos tonais estáveis; cauda de voz tem harmônicos que mudam
    com a palavra anterior. Confundir os dois faz a gente destruir a trilha."""
    W = int(0.05*sr); n = len(mono)//W
    r = 20*np.log10(np.sqrt((mono[:n*W].reshape(n, W)**2).mean(1)) + 1e-12)
    thr = np.percentile(r, 8)
    gaps = []; i = 0
    RUN = 6                      # 300ms de pausa ja basta p/ ler o fundo
    while i < n - RUN:
        if (r[i:i+RUN] < thr).all(): gaps.append(i*W); i += RUN
        else: i += 1
    N = 1 << 14
    peaks = []; flats = []
    for p in gaps[:40]:
        seg = mono[p:p+N]
        if len(seg) < N: continue
        S = np.abs(np.fft.rfft(seg*np.hanning(N)))
        f = np.fft.rfftfreq(N, 1/sr)
        m = (f > 60) & (f < 6000); S2 = S[m]**2 + 1e-20; f2 = f[m]
        flats.append(float(np.exp(np.log(S2).mean())/S2.mean()))
        med = np.median(S2)
        peaks.append(sorted(int(f2[k]) for k in np.argsort(-S2)[:5] if S2[k] > med*60))
    if len(flats) < 4:
        return {"verdict": "poucas pausas para avaliar", "gaps": len(gaps),
                "flatness": None, "picos_estaveis": None}
    allp = [x for pk in peaks for x in pk]
    stable = 0
    if allp:
        u, c = np.unique(allp, return_counts=True)
        stable = int((c >= max(3, len(peaks)//2)).sum())
    tonal = float(np.mean(flats)) < 0.15
    verdict = "MUSICA PROVAVEL" if (tonal and stable >= 3) else "sem musica"
    return {"verdict": verdict, "gaps": len(gaps), "flatness": round(float(np.mean(flats)), 3),
            "picos_estaveis": stable}

def _check_bleed(work, voz, sr):
    """Com stems separados, o risco deixa de ser música sumindo e passa a ser
    resíduo da voz ORIGINAL dentro do stem de música: nos trechos trocados isso
    vira um fantasma do nome antigo por baixo do novo. Mede correlação entre o
    envelope dos dois stems durante a fala — se a música 'acompanha' a voz, há
    vazamento."""
    mus, _ = sf.read(wd(work, "music.wav"))
    mus = mus.astype(np.float32)
    mus = mus.mean(1) if mus.ndim > 1 else mus
    n = min(len(mus), len(voz)); mus = mus[:n]; v = voz[:n]
    W = int(0.05*sr); k = n//W
    ev = np.sqrt((v[:k*W].reshape(k, W)**2).mean(1)) + 1e-12
    em = np.sqrt((mus[:k*W].reshape(k, W)**2).mean(1)) + 1e-12
    speech = ev > np.percentile(ev, 60)
    if speech.sum() < 20:
        return {"verdict": "stems separados", "vazamento_db": None, "correlacao": None}
    c = float(np.corrcoef(20*np.log10(ev[speech]), 20*np.log10(em[speech]))[0, 1])
    # nível da música durante a fala, relativo ao nível da fala
    rel = float(20*np.log10(em[speech].mean()) - 20*np.log10(ev[speech].mean()))
    if c > 0.55 and rel > -30: verdict = "VAZAMENTO DE VOZ NA MUSICA"
    elif c > 0.4: verdict = "vazamento leve"
    else: verdict = "stems limpos"
    return {"verdict": verdict, "correlacao": round(c, 3), "musica_vs_fala_db": round(rel, 1)}


def _speakers(work, mono, sr, segs):
    """Diarização em janelas próprias sobre o áudio, NÃO sobre os segmentos do
    transcritor. O transcritor às vezes junta várias frases num bloco só, e aí um
    bloco atravessa a troca de voz — nenhum fica puro e o depoimento passa
    despercebido. Janela fixa de 1.5s com passo de 0.75s resolve isso."""
    from resemblyzer import VoiceEncoder, preprocess_wav
    enc = VoiceEncoder("cpu")
    WIN, HOP = 1.5, 0.75
    starts, embs = [], []
    t = 0.0
    while t + WIN <= len(mono)/sr:
        seg = mono[int(t*sr):int((t+WIN)*sr)]
        if speech_db(seg) is not None:
            try:
                w = preprocess_wav(seg, source_sr=sr)
                if len(w) >= 8000:
                    starts.append(t); embs.append(enc.embed_utterance(w))
            except Exception:
                pass
        t += HOP
    single = [{"id": "principal", "segments": [s[0] for s in segs]}]
    if len(embs) < 12:
        return single, None
    X = np.array(embs); X /= np.linalg.norm(X, axis=1, keepdims=True)
    from sklearn.cluster import AgglomerativeClustering
    # QUANTAS vozes existem é medido, não fixado em duas. Com n_clusters=2, todo
    # VSL de narrador + vários depoentes jogava todo mundo num balde
    # "secundario" só — e aí a referência de clonagem desse balde podia cair em
    # cima de duas pessoas diferentes. Numa VSL real a janela escolhida tinha 4s
    # de um médico e 6s de outro, e as falas dos outros dois depoentes saíram com
    # a voz de um terceiro.
    # 0.26 de distância = 0.74 de similaridade, o mesmo limiar do _voice_router:
    # mesma voz mede 0.74-0.85+, vozes diferentes 0.57-0.71 (dados reais).
    lab = AgglomerativeClustering(n_clusters=None, distance_threshold=0.26,
                                  metric="cosine", linkage="average").fit_predict(X)
    cent = {}
    for c in set(lab):
        v = X[lab == c].mean(0); cent[c] = v/np.linalg.norm(v)
    # Janela solta (transição, respiração, voz sob música) forma cluster minúsculo
    # que não é locutor nenhum: reatribui ao centroide real mais próximo em vez de
    # inventar uma voz.
    MIN_WIN = 4                       # ~3 s de fala
    reais = [c for c in cent if int((lab == c).sum()) >= MIN_WIN] \
            or [max(cent, key=lambda c: (lab == c).sum())]
    reais.sort(key=lambda c: -int((lab == c).sum()))
    # Um mesmo locutor pode se partir em dois clusters (ritmo/entonação). Funde os
    # que medem como a mesma pessoa. Limiar alto de propósito: partir o narrador
    # em dois só gera unidades mais curtas, enquanto fundir dois depoentes
    # diferentes volta a produzir referência com duas vozes.
    canon = {}
    for c in reais:
        for k in dict.fromkeys(canon.values()):
            if float(cent[c] @ cent[k]) >= 0.82: canon[c] = k; break
        else: canon[c] = c
    alvos = sorted(set(canon.values()), key=lambda c: -int((lab == c).sum()))
    M = np.stack([cent[c] for c in alvos])
    win_grp = [alvos[int(np.argmax(M @ X[i]))] for i in range(len(X))]

    big = alvos[0]
    sim = X @ cent[big]
    if len(alvos) == 1:
        return single, sim

    # Cada segmento fica com a voz que domina as janelas que o cobrem.
    seg_grp = {}
    for n, s, e, _ in segs:
        m = [i for i, t0 in enumerate(starts) if t0 < e and t0 + WIN > s]
        if not m: seg_grp[n] = big; continue
        cnt = {}
        for i in m: cnt[win_grp[i]] = cnt.get(win_grp[i], 0) + 1
        seg_grp[n] = max(cnt, key=cnt.get)
    grupos = {}
    for s in segs: grupos.setdefault(seg_grp[s[0]], []).append(s[0])
    # "Voz" com um segmento só é quase sempre ruído de fronteira.
    for c in [c for c in list(grupos) if c != big and len(grupos[c]) < 2]:
        grupos[big].extend(grupos.pop(c))
    if len(grupos) == 1:
        return single, sim
    ordem = sorted(grupos, key=lambda c: -len(grupos[c]))
    nomes = ["principal", "secundario"] + [f"voz{i}" for i in range(3, len(ordem)+1)]
    groups = [{"id": nomes[i], "segments": sorted(grupos[c])}
              for i, c in enumerate(ordem)]
    return groups, sim

def _interior(segs, want):
    """Descarta o primeiro e o último segmento de cada bloco contíguo do locutor.
    São justamente esses que costumam atravessar a troca de voz, e uma referência
    com duas vozes misturadas estraga a clonagem."""
    order = [s[0] for s in segs]
    runs = []; cur = []
    for n in order:
        if n in want: cur.append(n)
        elif cur: runs.append(cur); cur = []
    if cur: runs.append(cur)
    keep = set()
    for r in runs:
        keep |= set(r[1:-1] if len(r) >= 3 else r)
    return keep or set(want)

def _voz_unica(mono, sr, enc, st, en, thr=0.82):
    """A janela tem UMA voz só? Parte as janelinhas em dois grupos e mede a
    distância entre as metades.

    Medido em VSL real: trecho de um locutor só dá 0.87-1.00; trecho que
    atravessa a troca de locutor dá 0.60-0.77. O limiar 0.82 separa os dois com
    folga dos dois lados. A métrica ingênua (mínimo contra a média) NÃO separa:
    lá o pior caso bom (0.803) fica abaixo do melhor caso ruim (0.829).
    """
    from resemblyzer import preprocess_wav
    from sklearn.cluster import AgglomerativeClustering
    WIN, HOP = 1.5, 0.75
    es = []; t = st
    while t + WIN <= en + 1e-6:
        try:
            w = preprocess_wav(mono[int(t*sr):int((t+WIN)*sr)], source_sr=sr)
            if len(w) >= 8000: es.append(enc.embed_utterance(w))
        except Exception:
            pass
        t += HOP
    if len(es) < 4: return True
    E = np.stack(es); E /= np.linalg.norm(E, axis=1, keepdims=True)
    lab = AgglomerativeClustering(n_clusters=2, metric="cosine",
                                  linkage="average").fit_predict(E)
    if min(int((lab == 0).sum()), int((lab == 1).sum())) < 2:
        return True          # uma janelinha isolada é outlier, não troca de voz
    c0 = E[lab == 0].mean(0); c0 /= np.linalg.norm(c0)
    c1 = E[lab == 1].mean(0); c1 /= np.linalg.norm(c1)
    return float(c0 @ c1) >= thr


def _pick_reference(mono, sr, segs, want, target=9.0, enc=None):
    """Referência de voz para clonagem: trecho contínuo do próprio locutor, o mais
    perto possível de ~9s. Pontua candidatos em vez de filtrar, porque filtrar
    duro (sem números, mínimo de caracteres) deixa locutor com pouca fala sem
    nenhuma opção e o fallback acaba pegando um caco de 0.3s."""
    inner = _interior(segs, set(want))

    def _cands(ids, extra=0.0):
        pool = [s for s in segs if s[0] in ids]
        runs = []; cur = []
        for sg in pool:
            # Pausa dentro do bloco do mesmo locutor não quebra a referência — e
            # cortar em 0.35s picotava um depoimento de 8 segmentos em pedaços de
            # 2, sobrando só cacos de 3s para clonar. Quem barra trecho com duas
            # vozes agora é o _voz_unica, não este limiar.
            if cur and (sg[1] - cur[-1][2]) > 0.90:
                runs.append(cur); cur = []
            cur.append(sg)
        if cur: runs.append(cur)
        out = []
        for run in runs:
            for i in range(len(run)):
                for j in range(i, len(run)):
                    st, en = run[i][1], run[j][2]
                    dur = en - st
                    if dur < 3.0: continue
                    if dur > target + 4: break
                    txt = " ".join(x[3] for x in run[i:j+1])
                    cost = abs(dur - target) + extra
                    if any(c.isdigit() for c in txt): cost += 4.0  # numeros: leitura imprevisivel
                    if len(txt) < 60: cost += 2.0
                    if dur < 5.0: cost += 3.0
                    out.append((cost, st, en, txt))
        return out

    # O _interior descarta as pontas de cada bloco (é lá que mora a troca de
    # voz), mas num locutor de 3 segmentos isso deixa 1 só e a referência cai
    # para 2s. Então: prefere o interior, e cai para o bloco inteiro quando o
    # interior não dá material — a checagem de voz única cobre o risco.
    cands = _cands(inner) + _cands(set(want), extra=1.5)
    cands.sort(key=lambda c: c[0])
    # Do melhor para o pior, devolve o primeiro que tem UMA voz só. Sem esta
    # checagem, uma janela que atravessa a troca de locutor vira a referência de
    # clonagem do grupo inteiro — e é ela que decide a voz de todas as unidades
    # daquele grupo. Vale mesmo quando a diarização erra o número de vozes, que é
    # justamente o caso em que o estrago acontece.
    if enc is not None:
        for cost, st, en, txt in cands[:40]:
            if _voz_unica(mono, sr, enc, st, en):
                return {"start": st, "end": en, "text": txt}
    if cands:
        _, st, en, txt = cands[0]
        return {"start": st, "end": en, "text": txt}
    # Último recurso: o locutor não tem nenhum trecho contínuo de 3s. Pega o
    # segmento mais longo dele. ('pool' vivia só dentro de _cands — usá-lo aqui
    # estourava NameError e derrubava o preflight inteiro.)
    pool = [s for s in segs if s[0] in want]
    if not pool:
        return {"start": segs[0][1], "end": segs[0][2], "text": segs[0][3]}
    sg = max(pool, key=lambda x: x[2]-x[1])
    return {"start": sg[1], "end": sg[2], "text": sg[3]}

def cmd_preflight(a):
    segs = read_srt(wd(a.work, "transcript.srt"))
    mono, sr = _mono(a.work)
    meta = load(a.work, "source.json")

    meta_m = meta.get("music")
    if meta_m:
        print("medindo vazamento de voz no stem de música...")
        music = _check_bleed(a.work, mono, sr)
    else:
        print("checando música de fundo...")
        music = _check_music(mono, sr)
    print("identificando locutores...")
    groups, _ = _speakers(a.work, mono, sr, segs)
    from resemblyzer import VoiceEncoder
    enc = VoiceEncoder("cpu")
    for g in groups:
        g["reference"] = _pick_reference(mono, sr, segs, set(g["segments"]), enc=enc)

    rep = {"formato": meta, "musica": music, "locutores": groups}
    save(a.work, "preflight.json", rep)

    print(f"\n  formato : {meta['sample_rate']} Hz, {meta['channels']} canal(is)"
          f"{', SÓ ÁUDIO (sem vídeo)' if not meta['has_video'] else ''}")
    if meta.get("music"):
        print(f"  música  : {music['verdict']}  (correlação {music.get('correlacao')}, "
              f"música {music.get('musica_vs_fala_db')} dB vs fala)")
    else:
        print(f"  música  : {music['verdict']}  (flatness {music.get('flatness')}, "
              f"{music.get('picos_estaveis')} picos estáveis)")
    print(f"  locutores: {len(groups)}")
    for g in groups:
        r = g["reference"]
        print(f"    - {g['id']}: {len(g['segments'])} segmentos | "
              f"referência {r['start']:.1f}-{r['end']:.1f}s")
        print(f"        \"{r['text'][:72]}...\"")
    if music["verdict"].startswith("VAZAMENTO"):
        print("\n  ATENÇÃO: o stem de música carrega resíduo audível da voz original.")
        print("  Nos trechos trocados isso soa como o nome antigo por baixo do novo.")
        print("  Reexporte os stems com um modelo melhor (MDX23C / Inst HQ) antes de gerar.")
    if music["verdict"].startswith("MUSICA"):
        print("\n  ATENÇÃO: há indício de música sob a locução. Este método substitui")
        print("  o trecho inteiro, então a música sumiria nos pedaços trocados.")
        print("  Separe os stems (Demucs) antes, troque só o de voz, e remixe.")
    if len(groups) > 1:
        print(f"\n  {len(groups)} vozes. Cada uma tem referência PRÓPRIA, conferida como")
        print("  voz única (uma referência com duas pessoas dentro clona a errada).")
        print("  Se algum segmento caiu no grupo errado, edite preflight.json antes de gerar.")
    print("\nDepois rode: plan --swaps swaps.json")

# ---------------------------------------------------------------- plan

def _fold(s):
    """Minúsculas sem acento. Os tokenizadores eram [a-z] puro: em espanhol
    "lotería" virava "loter a" e não casava com o "loteria" do transcritor."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s.lower())
                   if unicodedata.category(c) != "Mn")

def _apply_swaps(text, cfg):
    # O nome inteiro primeiro, tolerando o jeito que o transcritor escreve
    # ("Sentinel Honeypeak", "sentinel honey peek", "Sentinel Honey. Keep"):
    # com o regex sozinho, "Sentinel Honey" era trocado e sobrava o "peek" —
    # a frase regravada saía "Honey Jell Power peek" — ou a menção nem era
    # vista e ficava com o nome antigo no áudio.
    try:
        import legtexto
        text = legtexto.trocar_nomes([text], cfg.get("terms", []))[0][0]
    except Exception:
        pass
    for r in cfg.get("terms", []) + cfg.get("grammar", []):
        text = re.sub(r["find"], r["replace"], text,
                      flags=re.I if r.get("ignorecase") else 0)
    return text


def _sobras_do_nome(texto, cfg):
    """Menções do nome antigo que continuam num texto: [trecho]."""
    try:
        import legtexto
        return legtexto.sobras_do_nome(texto, cfg.get("terms", []))
    except Exception:
        out = []
        for r in cfg.get("terms", []):
            for m in re.finditer(r["find"], texto, re.I if r.get("ignorecase") else 0):
                out.append(texto[max(0, m.start()-30):m.end()+30].replace("\n", " "))
        return out

def _syllables(t):
    n = 0
    for w in t.split():
        w = re.sub(r"[^a-z]", "", _fold(w))
        if not w: continue
        g = len(re.findall(r"[aeiouy]+", w))
        if w.endswith("e") and g > 1 and not w.endswith(("le", "ee", "ye")): g -= 1
        n += max(1, g)
    return n

def _spoken(text, cfg):
    """Números por extenso para o TTS. A forma longa ('one hundred and twenty
    seven dollars') costuma não caber no tempo do original e faz o modelo
    engolir palavras — por isso 'spoken' permite fixar a forma curta."""
    from num2words import num2words
    for k, v in cfg.get("spoken", {}).items():
        text = text.replace(k, v)
    # sigla em maiúsculas vira letras separadas: "fda" escrito minúsculo a voz lia
    # "efta", "trt" virava "chart". O app (pontuar.py) põe a sigla em maiúsculas
    # a partir do áudio original; aqui "FDA" -> "F.D.A.".
    text = re.sub(r"\b(?!(?:OK|I)\b)([A-Z]{2,5})\b", lambda m: ".".join(m.group(1)) + ".", text)
    if os.environ.get("VSL_TTS_LANG", "en") == "es":
        return _spoken_es(text)
    w = lambda n: num2words(n).replace("-", " ").replace(",", "")
    text = re.sub(r"\b24-7\b", "twenty four seven", text)
    def money(m):
        v = m.group(1).replace(",", "")
        if "." in v:
            d, c = v.split(".")
            return f"{w(int(d))} dollar{'s' if int(d)!=1 else ''} and {w(int(c))} cents"
        return f"{w(int(v))} dollars"
    text = re.sub(r"\$([\d,]+(?:\.\d+)?)", money, text)
    def pct(m):
        v = m.group(1)
        if "." in v:
            x, y = v.split(".")
            return f"{w(int(x))} point {' '.join(w(int(d)) for d in y)} percent"
        return f"{w(int(v))} percent"
    text = re.sub(r"([\d.]+)%", pct, text)
    text = re.sub(r"\b(\d+)-(day|hour|month|week|year)\b",
                  lambda m: f"{w(int(m.group(1)))} {m.group(2)}", text)
    # decimal "nu" (sem $ nem %): "A1C of 5.5" virava "five. five." sem o
    # point — e o modelo dizia literalmente isso
    text = re.sub(r"\b(\d+)\.(\d+)\b",
                  lambda m: f"{w(int(m.group(1)))} point {' '.join(w(int(d)) for d in m.group(2))}", text)
    text = re.sub(r"\b(\d[\d,]*)\b", lambda m: w(int(m.group(1).replace(",", ""))), text)
    return re.sub(r"\s+", " ", text).strip()

def _spoken_es(text):
    """Mesma ideia do _spoken, em espanhol. O transcritor escreve milhar com
    ponto ("$1.000", "5.000") e o texto já costuma trazer "dólares" por extenso,
    então "$97 dólares" não pode virar "noventa y siete dólares dólares"."""
    from num2words import num2words
    w = lambda n: num2words(n, lang="es")
    def money(m):
        v = int(m.group(1).replace(".", "").replace(",", ""))
        return w(v) + ("" if m.group(2) else (" dólar" if v == 1 else " dólares"))
    text = re.sub(r"(?:US)?\$\s?(\d{1,3}(?:[.,]\d{3})+|\d+)(?=(\s+d[óo]lar)?)", money, text)
    text = re.sub(r"\b(\d{1,3}(?:[.,]\d{3})+)\b",
                  lambda m: w(int(re.sub(r"[.,]", "", m.group(1)))), text)
    text = re.sub(r"\b1 mil\b", "mil", text)      # transcritor: "1 mil dólares"
    text = re.sub(r"(\d+)(?:[.,](\d+))?\s?%",
                  lambda m: w(int(m.group(1))) + (f" punto {' '.join(w(int(d)) for d in m.group(2))}"
                                                  if m.group(2) else "") + " por ciento", text)
    text = re.sub(r"\b(\d+),(\d+)\b",
                  lambda m: f"{w(int(m.group(1)))} coma {' '.join(w(int(d)) for d in m.group(2))}", text)
    text = re.sub(r"\b(\d+)\.(\d+)\b",
                  lambda m: f"{w(int(m.group(1)))} punto {' '.join(w(int(d)) for d in m.group(2))}", text)
    text = re.sub(r"\b(\d+)\b", lambda m: w(int(m.group(1))), text)
    return re.sub(r"\s+", " ", text).strip()

def cmd_plan(a):
    # Trava: sem o refine, as janelas vêm da grade grosseira do transcritor e
    # o resultado corta fala no meio ("comeu partes", em máquina de usuário
    # real). Não é opcional.
    if not os.path.exists(wd(a.work, "words_all.json")):
        sys.exit("Rode 'refine' antes do plan — as janelas sem ele cortam "
                 "palavras no meio. (gera words_all.json)")
    cfg = json.load(open(a.swaps, encoding="utf-8"))
    os.environ["VSL_TTS_LANG"] = getattr(a, "lang", "en")   # forma falada (_spoken)
    # Análise feita antes do alinhador de precisão: os tempos por palavra estão
    # adiantados (ver _alinhar). Acerta agora, uma vez, antes de planejar.
    if _tempos_antigos(a.work):
        import argparse as _ap
        cmd_refine(_ap.Namespace(work=a.work, lang=getattr(a, "lang", "en"), realinhar=True))
    segs = read_srt(wd(a.work, "transcript.srt"))
    pre = load(a.work, "preflight.json")

    over = cfg.get("line_overrides", {})
    new = []
    for n, s, e, t in segs:
        nt = over[t] if t in over else _apply_swaps(t, cfg)
        new.append([n, s, e, nt])
    changed = {i for i, (o, p) in enumerate(zip(segs, new)) if o[3] != p[3]}
    if not changed:
        sys.exit("Nenhuma troca aplicada. Confira os padrões em swaps.json.")

    # Unidade de regeração = frase completa. Fragmento solto sai com entonação
    # de ponto final e denuncia a emenda.
    # Voz REAL de cada segmento. Antes isto olhava só locutores[1], então numa VSL
    # com três depoentes o terceiro contava como narrador e a unidade podia
    # crescer por cima da troca de locutor — regravando duas pessoas numa voz só.
    seg2voz = {}
    for g in pre["locutores"]:
        for n in g["segments"]: seg2voz[n] = g["id"]
    who = lambda i: seg2voz.get(new[i][0], "principal")
    ends = lambda i: new[i][3].rstrip().endswith((".", "?", "!", '"'))
    MAXDUR = 15.0   # teto de segurança: se a pontuação falhar, não engole o arquivo

    units = []; used = set()
    for i in sorted(changed):
        if i in used: continue
        # Expande até fechar a frase, mas para na troca de locutor (regravar dois
        # locutores numa voz só é o pior erro possível aqui) e no teto de duração.
        s0 = i
        while s0 > 0 and (s0-1) not in used and not ends(s0-1) and who(s0-1) == who(i) \
                and (new[i][2]-new[s0-1][1]) <= MAXDUR: s0 -= 1
        e0 = i
        while e0 < len(new)-1 and (e0+1) not in used and not ends(e0) \
                and who(e0+1) == who(i) \
                and (new[e0+1][2]-new[s0][1]) <= MAXDUR: e0 += 1
        for k in range(s0, e0+1): used.add(k)
        units.append((s0, e0))
    merged = []
    for u in sorted(units):
        if merged and u[0] <= merged[-1][1]+1 \
           and (u[0] <= merged[-1][1] or not ends(merged[-1][1])) \
           and who(u[0]) == who(merged[-1][1]) \
           and (new[max(u[1], merged[-1][1])][2] - new[merged[-1][0]][1]) <= MAXDUR:
            merged[-1] = (merged[-1][0], max(merged[-1][1], u[1]))
        else: merged.append(u)

    for x, y in zip(merged, merged[1:]):
        if y[0] <= x[1]:
            sys.exit(f"ERRO INTERNO: unidades sobrepostas {x} e {y}. "
                     "Sobrescrever o mesmo trecho duas vezes corrompe o áudio.")

    base_syl = sum(_syllables(t) for _, s, e, t in segs if not re.search(r"[\d$%]", t))
    base_dur = sum(e-s for _, s, e, t in segs if not re.search(r"[\d$%]", t))
    rate = base_syl/max(base_dur, 1e-9)

    # Palavra do transcript que NÃO está no áudio daquele ponto. O transcritor
    # às vezes repete/inventa nas bordas de segmento: "...your erections go
    # quickly." | "erections come back..." onde a voz diz "erections" uma vez
    # só. A janela da frase cobre apenas as palavras que casaram com o áudio
    # (a partir de "come"); regravar o texto com o "erections" da frente
    # deixava a palavra DUAS vezes no resultado (original + regravada). A
    # conferência por ASR não acusa: o transcritor engole a repetição ao ouvir.
    # Aqui: palavras das pontas de cada frase sem par no words_all saem do
    # texto a regravar (e do original, para a conta de sílabas).
    import difflib as _dl
    _wall = load(a.work, "words_all.json")
    _Wt = [_AW(sub) for w, _, _ in _wall for sub in _TOK(w)]
    _flat = []; _dono = []
    for i, (_, _, _, t) in enumerate(segs):
        for j, pal in enumerate(t.split()):
            for sub in _TOK(pal):
                _flat.append(_AW(sub)); _dono.append((i, j))
    # Só conta como "não está no áudio" o que o alinhamento marca como SOBRA
    # pura do transcript (delete). Troca 1:1 é grafia diferente da mesma
    # palavra entre as duas passadas ("site." / "side.") e fica.
    _fant = set()
    for tag, i1, i2, j1, j2 in _dl.SequenceMatcher(None, _flat, _Wt,
                                                   autojunk=False).get_opcodes():
        if tag == "delete":
            for k in range(i1, i2): _fant.add(_dono[k])
    def _sobras(i):
        ws = segs[i][3].split()
        lead = 0
        while lead < len(ws) and _TOK(ws[lead]) and (i, lead) in _fant: lead += 1
        trail = 0
        while trail < len(ws) - lead and _TOK(ws[len(ws)-1-trail]) \
                and (i, len(ws)-1-trail) in _fant: trail += 1
        return lead, trail
    aparadas = []

    out = []; warn = []
    for s0, e0 in merged:
        partes = [new[k][3] for k in range(s0, e0+1)]
        origs = [segs[k][3] for k in range(s0, e0+1)]
        l0 = _sobras(s0)[0]; t1 = _sobras(e0)[1]
        if 0 < l0 <= 3:
            ow, nw = origs[0].split(), partes[0].split()
            if nw[:l0] == ow[:l0] and len(nw) - l0 >= 2:
                aparadas.append((new[s0][0], "começo", " ".join(nw[:l0])))
                partes[0] = " ".join(nw[l0:]); origs[0] = " ".join(ow[l0:])
        if 0 < t1 <= 3:
            ow, nw = origs[-1].split(), partes[-1].split()
            if nw[-t1:] == ow[-t1:] and len(nw) - t1 >= 2:
                aparadas.append((new[e0][0], "fim", " ".join(nw[-t1:])))
                partes[-1] = " ".join(nw[:-t1]); origs[-1] = " ".join(ow[:-t1])
        txt = " ".join(partes)
        st, en = new[s0][1], new[e0][2]
        spoken = _spoken(txt, cfg)
        r = _syllables(spoken)/max(en-st, 1e-9)
        # A unidade nunca atravessa troca de locutor (o laço acima trava nisso),
        # então a voz do primeiro segmento vale para a unidade toda.
        voz = seg2voz.get(new[s0][0], "principal")

        # O risco é o texto NOVO não caber no tempo que o locutor gastou ali —
        # e isso se mede contra o original da mesma janela, não contra o ritmo
        # médio. Comparar com a média acusa toda frase curta dita devagar
        # ("Will the drops be available tomorrow?" cresceu zero sílaba e
        # aparecia como 226%), e o aviso vira ruído que a gente aprende a
        # ignorar — que é justamente quando ele deixa de servir.
        osyl = _syllables(_spoken(" ".join(origs), cfg))
        nsyl = _syllables(spoken)
        u = {"a": new[s0][0], "b": new[e0][0], "start": st, "end": en,
             "text": txt, "spoken": spoken, "speaker": voz,
             "orig": " ".join(origs),
             # rate = 0 quando o contador de sílabas não reconhece o alfabeto
             # (cirílico, por exemplo): sem referência, assume ritmo normal
             "rate": round(r/rate*100) if rate > 0 else 100,
             "syl_orig": osyl, "syl_novo": nsyl,
             "growth": round(nsyl/max(osyl, 1)*100),
             # Duração a PEDIR ao modelo. Exigir a duração exata do original
             # quando o texto cresceu ("GL Patch" -> "Sugar Reset" custa duas
             # sílabas em toda menção) faz o modelo comprimir e engolir
             # palavra. Dar a folga aqui e deixar o encaixe para o splice, que
             # amplia a janela pelo silêncio vizinho e ancora por palavra,
             # troca um defeito irrecuperável por um esticamento inaudível.
             "dur_tts": round((en-st)*min(1.18, max(1.0, nsyl/max(osyl, 1))), 3)}
        out.append(u)
        if nsyl - osyl >= 2 and u["growth"] > 112: warn.append(u)

    for n_, onde, pal in aparadas:
        print(f"  frase {n_}: “{pal}” saiu do {onde} do texto a regravar "
              "(o transcritor escreveu, mas não está no áudio daquele ponto)")
    save(a.work, "units.json", out)
    with open(wd(a.work, "script_final.txt"), "w", encoding="utf-8") as f:
        for _, _, _, t in new: f.write(t+"\n")
    # NENHUMA menção do nome antigo pode ficar para trás sem aviso. Sobra
    # quando a frase foi "pulada" (line_overrides igual ao original) — o app
    # mostra esta lista em vermelho e o relatório final repete.
    sobras = []
    for n_, st_, en_, t_ in new:
        for tr in _sobras_do_nome(t_, cfg):
            sobras.append({"seg": n_, "t": round(st_, 2), "trecho": tr})
    save(a.work, "sobras_nome.json", sobras)
    if sobras:
        print(f"\n  ATENÇÃO: {len(sobras)} menção(ões) do nome antigo CONTINUAM no roteiro "
              "(frases mantidas com o áudio original):")
        for sb in sobras[:12]:
            print(f"    {int(sb['t']//60)}:{sb['t']%60:04.1f}  …{sb['trecho']}…")
    write_srt(wd(a.work, "script_final.srt"), [(s, e, t) for _, s, e, t in new])

    lines = [f"# Plano de troca\n",
             f"- segmentos alterados: **{len(changed)}** de {len(segs)}",
             f"- unidades a regerar: **{len(out)}**",
             f"- áudio a regerar: **{sum(u['end']-u['start'] for u in out)/60:.1f} min** "
             f"de {segs[-1][2]/60:.1f} min",
             f"- ritmo do locutor: {rate:.2f} sílabas/s\n"]
    if warn:
        lines.append("## Não cabe no tempo — o modelo vai engolir palavras\n")
        lines.append("O texto novo tem mais sílabas do que o locutor disse nessa janela.")
        lines.append("Encurte a linha em `line_overrides` ou fixe a forma falada em `spoken`:\n")
        for u in warn:
            lines.append(f"- `u_{u['a']}_{u['b']}` — **{u['syl_orig']} → {u['syl_novo']} sílabas** "
                         f"(+{u['syl_novo']-u['syl_orig']}, {u['growth']}%) em "
                         f"{u['end']-u['start']:.1f}s  \n"
                         f"  `{u['spoken'][:110]}`")
        lines.append("")
    lines.append("## Trocas\n")
    for i in sorted(changed):
        lines.append(f"- `{segs[i][3]}`  \n  → `{new[i][3]}`")
    open(wd(a.work, "plan_report.md"), "w", encoding="utf-8").write("\n".join(lines))

    print(f"  {len(changed)} segmentos alterados -> {len(out)} unidades")
    print(f"  {sum(u['end']-u['start'] for u in out)/60:.1f} min de áudio a regerar")
    if warn:
        print(f"\n  {len(warn)} unidade(s) com texto maior que o original — risco de o")
        print("  modelo engolir palavra. Encurte em line_overrides/spoken e rode plan de novo:")
        for u in sorted(warn, key=lambda x: -x["growth"])[:8]:
            print(f"    +{u['syl_novo']-u['syl_orig']:2d} síl ({u['growth']:3d}%)  "
                  f"u_{u['a']}_{u['b']}: {u['spoken'][:60]}")
    print("\nLeia plan_report.md. Depois rode: generate")

# ---------------------------------------------------------------- generate

# ------------------------------------------------- conferência por unidade

_VENC = None
def _emb_audio(x, sr):
    """Embedding de voz de um array. Encoder criado uma vez por processo."""
    global _VENC
    from resemblyzer import VoiceEncoder, preprocess_wav
    import scipy.signal as ss
    if _VENC is None: _VENC = VoiceEncoder("cpu")
    x = np.asarray(x, dtype=np.float32)
    if x.ndim > 1: x = x.mean(1)
    if sr != 16000: x = ss.resample_poly(x, 16000, sr)
    w = preprocess_wav(x, source_sr=16000)
    if len(w) < 8000: return None
    return _VENC.embed_utterance(w)

def _cos(a, b):
    if a is None or b is None: return None
    return float(a @ b / (np.linalg.norm(a)*np.linalg.norm(b) + 1e-9))


def _trim_extras(tmp, gw, texto, lang="en"):
    """Corta palavras EXTRAS nas pontas do áudio gerado.

    Palavra inserida passa pela checagem de omissões (que só vê o que sumiu).
    Com referência própria montada da vizinhança, o F5 às vezes "continua" a
    referência com uma palavra antes do texto pedido ("Then I thought..." num
    roteiro que começa em "I thought"). Corta pelo tempo da primeira/última
    palavra esperada; devolve gw ajustado.
    """
    exp = _numwords(_TOK(texto))
    if not exp or not gw: return gw
    # números normalizados NOS DOIS lados: o ASR escreve "5." e o roteiro vira
    # "five" — comparar cru cortava o 5.5 verdadeiro como "extra"
    def casa(tok, alvo):
        # mesma tokenização do roteiro (_TOK separa "5.5" em "5","5"); com
        # _AW o token virava "55" -> "fifty five" e o 5.5 REAL era cortado
        # como extra no fim da frase
        ts = _numwords(_TOK(tok))
        if set(ts) & set(alvo): return True
        # Igualdade exata cortava palavra VERDADEIRA: o ASR escreve a marca
        # colada e com grafia de ouvido ("LotoMax" para "Lotto Max") e o
        # "puede" de "puedo" — numa VSL em espanhol 30 de 75 unidades perderam
        # o nome no fim ou "¿Puedo usar" no começo, corroídas 2 palavras por
        # volta. Aproximado, contra a palavra e contra pares colados.
        alvos = list(alvo) + [a + b for a, b in zip(alvo, alvo[1:])]
        return any(_parecido(t, a) for t in ts for a in alvos)
    # Iterativo: a fronteira de palavra do ASR em fala rápida sai adiantada, e
    # um corte único deixou 130 ms do "Then" — que o re-ASR ainda ouvia. Corta,
    # re-transcreve, confere; converge em 1-2 voltas.
    for _ in range(3):
        ga = [t for t, _, _ in gw]
        if not ga: return gw
        k = 0
        while k < len(ga) and k <= 2 and not casa(ga[k], exp[:4]): k += 1
        j = len(ga)
        while j > 0 and len(ga) - j <= 2 and not casa(ga[j-1], exp[-4:]): j -= 1
        if (k == 0 and j == len(ga)) or k >= j:
            return gw
        x, sr = sf.read(tmp)
        x = np.asarray(x, dtype=np.float32)
        a = max(0.0, gw[k][1] - 0.02) if k else 0.0
        b = min(len(x)/sr, gw[j-1][2] + 0.10) if j < len(ga) else len(x)/sr
        sf.write(tmp, x[int(a*sr):int(b*sr)], sr)
        print(f"      extras cortadas: {[t for t,_,_ in gw[:k]] + [t for t,_,_ in gw[j:]]}")
        gw = _asr_words(tmp, lang)
    return gw


def _voice_router(mono, sr, units, pre, work):
    """Decide a VOZ de cada unidade medindo o áudio original daquele ponto.

    A diarização do preflight agrupa em no máximo duas vozes com limiares
    globais. Num VSL com narrador + vários depoentes, uma fala curta de
    depoente cai no cluster "principal" e sai clonada com a voz errada — numa
    máquina de usuário real, a "Oprah" falou com voz de homem exatamente na
    frase do nome do produto. Confiar em revisão humana/do modelo não segura:
    a lista tem centenas de segmentos.

    Aqui cada unidade é resolvida por medição: o embedding da voz ORIGINAL na
    janela da unidade é comparado com as referências conhecidas. Casou com
    outra referência? A unidade é reatribuída. Não casou com nenhuma (uma
    terceira voz sem cluster)? Uma referência PRÓPRIA é montada com as janelas
    vizinhas mais parecidas com essa voz. Devolve {(a,b): speaker_id} e
    registra referências novas em pre["locutores"] (memória) + arquivos
    ref_custom_*.wav no work.
    """
    from resemblyzer import VoiceEncoder, preprocess_wav
    enc = VoiceEncoder("cpu")

    def emb_of(x):
        w = preprocess_wav(x, source_sr=sr)
        if len(w) < 8000: return None
        return enc.embed_utterance(w)

    cos = lambda a, b: float(a @ b / (np.linalg.norm(a)*np.linalg.norm(b) + 1e-9))

    ref_embs = {}
    for g in pre["locutores"]:
        r = g["reference"]
        e = emb_of(mono[int(r["start"]*sr):int(r["end"]*sr)])
        if e is not None: ref_embs[g["id"]] = e

    rota = {}; eus = {}; reatrib = 0; custom = 0
    for u in units:
        eu = emb_of(mono[int(u["start"]*sr):int(u["end"]*sr)])
        eus[(u["a"], u["b"])] = eu
        # Janela curta demais para medir voz: "¿LottoMax es legal?" (0.84 s)
        # deu 0.67-0.74 para TODAS as vozes e caiu na referência da
        # vizinhança, saindo com identidade ambígua; com 3 s de contexto a
        # mesma fala media 0.93 com o locutor certo. Fica a voz do preflight.
        if eu is None or (u["end"] - u["start"]) < 1.5:
            rota[(u["a"], u["b"])] = u["speaker"]; continue
        sims = {k: cos(eu, v) for k, v in ref_embs.items()}
        best = max(sims, key=sims.get) if sims else u["speaker"]
        # 0.74: mesma voz no mesmo arquivo mede 0.74-0.85+; vozes diferentes
        # medem 0.57-0.71 (dados reais — o "Charles" deu 0.709 com o narrador
        # e era outra pessoa). Abaixo do limiar, referência própria.
        if sims and sims[best] >= 0.74:
            if best != u["speaker"]:
                reatrib += 1
                print(f"    voz de u_{u['a']}_{u['b']} reatribuída: "
                      f"{u['speaker']} -> {best} (sim {sims[best]:.2f})")
            rota[(u["a"], u["b"])] = best
            continue
        # terceira voz: monta referência própria da vizinhança
        cid = f"custom_{u['a']}"
        lo = max(0.0, u["start"] - 10.0)
        hi = min(len(mono)/sr, u["end"] + 10.0)
        # Referência = o trecho CONTÍNUO mais longo da mesma voz na vizinhança.
        # Colar janelas sobrepostas cortadas no meio de palavras produziu uma
        # referência com jump-cuts e texto ASR ilegível — e o F5 condicionado
        # nisso engoliu o começo da fala gerada.
        marcas = []; t = lo
        while t + 1.5 <= hi:
            es = emb_of(mono[int(t*sr):int((t+1.5)*sr)])
            marcas.append((t, es is not None and cos(eu, es) > 0.78))
            t += 0.75
        runs = []; cur = None
        for t, okv in marcas:
            if okv: cur = (cur[0], t + 1.5) if cur else (t, t + 1.5)
            else:
                if cur: runs.append(cur); cur = None
        if cur: runs.append(cur)
        if runs:
            r0, r1 = max(runs, key=lambda r: r[1]-r[0])
            r1 = min(r1, r0 + 10.0)
        else:
            r0, r1 = u["start"], u["end"]
        if r1 - r0 < 3.0:
            r0, r1 = u["start"], u["end"]
        ref = np.concatenate([mono[int(r0*sr):int(r1*sr)],
                              np.zeros(int(0.4*sr), np.float32)])
        rp = wd(work, f"ref_{cid}.wav")
        sf.write(rp, ref, sr, subtype="PCM_16")
        rtxt = " ".join(t0 for t0, _, _ in _asr_words(rp, "en"))
        pre["locutores"].append({"id": cid, "segments": [u["a"]],
            "reference": {"start": -1, "end": -1, "text": rtxt,
                          "_custom_dur": len(ref)/sr}})
        e = emb_of(ref)
        if e is not None: ref_embs[cid] = e
        rota[(u["a"], u["b"])] = cid
        custom += 1
        print(f"    u_{u['a']}_{u['b']}: voz sem referência conhecida "
              f"(melhor sim {max(sims.values()) if sims else 0:.2f}) — "
              f"referência própria montada da vizinhança")
    print(f"  vozes conferidas por unidade: {len(units)-reatrib-custom} confirmadas, "
          f"{reatrib} reatribuídas, {custom} com referência própria")
    return rota, eus



def _parse_word_srt(text):
    """SRT de uma palavra por bloco.

    read_srt() não serve aqui: com --max-len 1 o whisper emite blocos de texto
    VAZIO, e aí o split por linha em branco desalinha as linhas e o índice do
    bloco seguinte cai onde deveria estar o timestamp. Este parser se orienta
    pela linha de timestamp e ignora o resto.
    """
    out = []; cur = None; buf = []; seen = False
    def flush():
        if cur and buf:
            w = " ".join(buf).strip()
            if w: out.append((w, cur[0], cur[1]))
    for line in text.split("\n"):
        t = line.strip()
        if not t:
            seen = False; continue
        if " --> " in line:
            flush(); cur = None; buf = []
            try:
                a, b = line.split(" --> ")
                cur = (s2f(a.strip()), s2f(b.strip())); seen = True
            except Exception:
                seen = False
            continue
        if seen: buf.append(t)
    flush()
    return out


def _strip_lead(x, sr):
    """Remove o murmúrio que o F5 emite ANTES da primeira palavra.

    Todo arquivo gerado auditado começava com ~200 ms de voz murmurada
    (resíduo do fim do áudio de referência), um vão de silêncio, e só então a
    fala pedida. O ASR dobra esse blob para dentro da primeira palavra, então
    ele sobrevive ao corte por palavras e aterrissa na emenda como uma sílaba
    fantasma. Aqui: se o primeiro trecho vozeado é curto (≤300 ms), termina
    cedo (≤450 ms) e é seguido de vão real (≥50 ms), corta até o vão.

    Retorna (áudio, amostras_cortadas). Quem chama DEVE conferir por ASR que
    nenhuma palavra sumiu — uma primeira palavra curta com pausa depois tem o
    mesmo formato; a checagem reverte esses casos.
    """
    h = int(0.01*sr)
    n = len(x)//h*h
    if n < h*20: return x, 0
    e = 20*np.log10(np.abs(x[:n].reshape(-1, h)).max(1) + 1e-9)
    # O vale entre o blob e a primeira palavra fica só ~25 dB abaixo do pico
    # (o piso do vocoder é alto); um limiar absoluto de -46 dB não o enxerga.
    thr = max(e.max() - 22, -46.0)
    v = e > thr
    # higiene morfológica: um único frame vozeado perdido no meio do vão (visto
    # na prática) quebrava a detecção do vão inteiro. Fecha micro-vãos (<30 ms)
    # e depois remove micro-segmentos (<30 ms).
    for _ in range(2):
        i = 0
        while i < len(v):
            if not v[i]:
                j = i
                while j < len(v) and not v[j]: j += 1
                if j - i < 3 and i > 0 and j < len(v): v[i:j] = True
                i = j
            else:
                i += 1
        i = 0
        while i < len(v):
            if v[i]:
                j = i
                while j < len(v) and v[j]: j += 1
                if j - i < 3: v[i:j] = False
                i = j
            else:
                i += 1
    segs = []; i = 0
    while i < len(v):
        if v[i]:
            j = i
            while j < len(v) and v[j]: j += 1
            segs.append((i, j)); i = j
        else:
            i += 1
    if len(segs) >= 2:
        s0, e0 = segs[0]; s1 = segs[1][0]
        if e0*h/sr <= 0.45 and (e0-s0)*h/sr <= 0.30 and (s1-e0)*h/sr >= 0.05:
            cut = max(0, int(s1*h - 0.03*sr))
            return x[cut:], cut
    return x, 0


_FA = None          # (modelo, dicionário, taxa, dispositivo) ou False se indisponível
FA_VERSAO = 2       # muda quando a base de tempo muda (invalida tempos antigos)

def _fa_modelo():
    """Alinhador forçado (wav2vec2 CTC, MMS_FA do torchaudio), uma vez por processo."""
    global _FA
    if _FA is None:
        if os.environ.get("VSL_FA", "1") == "0":
            _FA = False; return _FA
        try:
            import torch, torchaudio
            b = torchaudio.pipelines.MMS_FA
            dev = backends._gpu_torch()
            if dev == "mps": dev = "cpu"       # CTC/conv no MPS dá diferenças
            # Placa já cheia (o motor de voz reserva ~11 GB no mesmo processo):
            # mais 1.2 GB do alinhador estouravam os 16 GB, a placa passava a
            # usar memória compartilhada e cada frase levava 71 s em vez de 4.
            # Com pouca memória livre o alinhador vai para a CPU (trechos de
            # poucos segundos: ~1 s de CPU por segundo de áudio).
            if os.environ.get("VSL_FA_DEV"):
                dev = os.environ["VSL_FA_DEV"]
            elif dev == "cuda":
                try:
                    livre, _tot = torch.cuda.mem_get_info()
                    if livre < 4 * 1024**3: dev = "cpu"
                except Exception:
                    pass
            # AMD (ROCm): os kernels fundidos de atenção quebram com
            # hipErrorInvalidValue (mesmo defeito do F5 — ver backends). Sem
            # isso o alinhador caía para a CPU: 17 s por 20 s de áudio, contra
            # 0.11 s na placa.
            if dev == "cuda" and getattr(torch.version, "hip", None):
                torch.backends.cuda.enable_flash_sdp(False)
                torch.backends.cuda.enable_mem_efficient_sdp(False)
            m = b.get_model(with_star=True).to(dev).eval()
            _FA = (m, b.get_dict(star="*"), b.sample_rate, dev)
        except Exception as e:
            print(f"  (alinhador de precisão indisponível: {str(e)[:120]} — "
                  "ficam os tempos do transcritor)")
            _FA = False
    return _FA

def fa_disponivel():
    return bool(_fa_modelo())

def _alinhar(x, sr, words, info=None):
    """Refina [(palavra, t0, t1)] por alinhamento forçado contra o áudio.

    Os tempos por palavra do transcritor saem ADIANTADOS: medido numa VSL real,
    150–500 ms antes da fala ("That's" marcado em 82.30 s, a voz começa em
    82.72 s; a frase "termina" em 86.14 s com a voz ainda soando até 86.36 s).
    A janela de corte e as âncoras herdavam esse erro — palavra original
    sobrando na borda, frase nova entrando fora do lugar. O alinhamento
    forçado (CTC) acerta as bordas com ~20 ms.

    Palavra sem letra alinhável (número, "$32") vira curinga; palavra com
    confiança baixa fica com o tempo do transcritor deslocado pelo desvio dos
    vizinhos bons. Se o trecho inteiro alinha mal (texto não bate com o
    áudio), nada muda nele.
    """
    fa = _fa_modelo()
    if not fa or not words: return [tuple(w) for w in words]
    import torch, torchaudio
    model, dic, fsr, dev = fa
    x = np.asarray(x, dtype=np.float32)
    if x.ndim > 1: x = x.mean(1)
    total = len(x) / sr
    letras = lambda w: [dic[c] for c in re.sub(r"[^a-z']", "", _fold(w)) if c in dic]
    out = [list(w) for w in words]
    # blocos de até ~22 s, cortados nas maiores pausas
    blocos = []; ini = 0
    for i in range(1, len(words) + 1):
        fim = i == len(words)
        if fim or (words[i][1] - words[ini][1] > 14 and words[i][1] - words[i-1][2] > 0.25) \
                or words[i][1] - words[ini][1] > 22:
            blocos.append((ini, i)); ini = i
    fila = list(blocos)
    while fila:
        a, b = fila.pop(0)
        ws = words[a:b]
        t0 = max(0.0, ws[0][1] - 0.6)
        t1 = min(total, ws[-1][2] + 1.2)
        seg = torch.tensor(x[int(t0*sr):int(t1*sr)])[None]
        if seg.shape[1] < sr * 0.2: continue
        if sr != fsr:
            seg = torchaudio.functional.resample(seg, sr, fsr)
        toks = [letras(w[0]) or [dic["*"]] for w in ws]
        alvo = [dic["*"]] + [t for tk in toks for t in tk] + [dic["*"]]
        try:
            with torch.inference_mode():
                em, _ = model(seg.to(dev))
                em = em.float().cpu()
                if em.shape[1] < len(alvo) + 2: continue
                al, sc = torchaudio.functional.forced_align(
                    em, torch.tensor([alvo], dtype=torch.int32), blank=0)
        except Exception as e:
            print(f"  (alinhador falhou num trecho: {str(e)[:100]})")
            continue
        spans = torchaudio.functional.merge_tokens(al[0], sc[0].exp())
        fr = seg.shape[1] / em.shape[1] / fsr
        pos = 1; res = []
        for w, tk in zip(ws, toks):
            sp = spans[pos:pos+len(tk)]; pos += len(tk)
            if not sp: res.append(None); continue
            conf = float(np.mean([s.score for s in sp]))
            res.append((sp[0].start*fr + t0, sp[-1].end*fr + t0, conf,
                        tk == [dic["*"]]))
        firmes = [k for k, r in enumerate(res)
                  if r and not r[3] and r[2] >= 0.35 and 0.02 <= r[1]-r[0] <= 2.5]
        if info is not None:
            info.setdefault("blocos", []).append(
                (round(ws[0][1], 1), len(ws), len(firmes),
                 [(ws[k][0], round(res[k][2], 2) if res[k] else None)
                  for k in range(len(ws)) if k not in set(firmes)][:8]))
        if len(firmes) < max(1, 0.6 * len(ws)):
            # texto não bate com o áudio em algum ponto (linha repetida pelo
            # transcritor, por exemplo). Divide na maior pausa e tenta cada
            # metade: o defeito fica contido num pedaço pequeno, que não muda.
            if len(ws) >= 16:
                meio = range(a + len(ws)//4, b - len(ws)//4)
                c = max(meio, key=lambda i: words[i][1] - words[i-1][2])
                fila[0:0] = [(a, c), (c, b)]
            continue
        # com o trecho alinhando bem, palavra de confiança média também vale
        # (palavra curta e solta depois de pausa — "Gone." — mede 0.2–0.35 e
        # está no lugar certo; o tempo do transcritor ali é o pior de todos)
        fset = set(firmes)
        cercada = lambda k: (k == 0 or k-1 in fset) and (k == len(ws)-1 or k+1 in fset)
        bons = [k for k, r in enumerate(res)
                if r and not r[3] and 0.02 <= r[1]-r[0] <= 2.5
                and (r[2] >= 0.12 or (cercada(k) and 0.05 <= r[1]-r[0] <= 1.5))]
        bset = set(bons)
        for k, w in enumerate(ws):
            if k in bset:
                out[a+k][1], out[a+k][2] = res[k][0], res[k][1]
            else:
                viz = sorted(bons, key=lambda j: abs(j-k))[:4]
                ds = float(np.median([res[j][0] - ws[j][1] for j in viz]))
                de = float(np.median([res[j][1] - ws[j][2] for j in viz]))
                out[a+k][1], out[a+k][2] = w[1] + ds, w[2] + de
    # ordem e limites
    prev = 0.0
    for w in out:
        w[1] = min(max(w[1], prev, 0.0), total)
        w[2] = min(max(w[2], w[1] + 0.02), total + 0.02)
        prev = w[2] if w[2] <= total else w[1]
    return [(w[0], float(w[1]), float(w[2])) for w in out]

def _asr_words(wav, lang="en"):
    """Transcreve um trecho e devolve [(palavra, t0, t1)] em segundos, com os
    tempos refinados pelo alinhador forçado quando ele existe (ver _alinhar)."""
    ws = _asr_words_bruto(wav, lang)
    if not ws or not _fa_modelo(): return ws
    try:
        x, sr = sf.read(wav, dtype="float32")
        return _alinhar(x, sr, ws)
    except Exception as e:
        print(f"  (alinhador falhou: {str(e)[:100]} — tempos do transcritor)")
        return ws

def _asr_words_bruto(wav, lang="en"):
    """Transcreve um trecho e devolve [(palavra, t0, t1)] em segundos.

    Serve para dois fins ao mesmo tempo: conferir se o modelo engoliu alguma
    palavra, e dar as âncoras de tempo que prendem o áudio gerado ao original.
    O DTW é o que torna os tempos por palavra utilizáveis — sem ele saem
    grosseiros demais para ancorar.
    """
    t16 = wav + ".16k.wav"
    pref = wav + ".w"
    run(["ffmpeg", "-v", "error", "-y", "-i", wav, "-ar", "16000", "-ac", "1", t16])
    try:
        if shutil.which("whisper-cli") and os.path.exists(MODEL):
            run(["whisper-cli", "-m", MODEL, "-f", t16, "-l", lang, "-osrt",
                 "-of", pref, "-ml", "1", "-sow", "--dtw", "large.v3.turbo"])
            if os.path.exists(pref + ".srt"):
                return _parse_word_srt(open(pref + ".srt", encoding="utf-8").read())
            return []
        m = backends.whisper_model()
        segs, _ = m.transcribe(t16, language=lang, beam_size=5, vad_filter=False,
                               word_timestamps=True)
        return [(w.word.strip(), w.start, w.end) for sg in segs for w in (sg.words or [])]
    finally:
        for f in (t16, pref + ".srt"):
            if os.path.exists(f): os.remove(f)


def _asr_quick(wav, lang="en"):
    return " ".join(w for w, _, _ in _asr_words(wav, lang))


_TOK = lambda s: re.sub(r"[^a-z0-9' ]", " ", _fold(s)).split()

def _numwords(ws):
    """Dígitos viram extenso, para o roteiro e a transcrição ficarem
    comparáveis. O transcritor escreve '10' onde o roteiro diz 'ten' e '5,500'
    onde diz '5 500' — sem unificar isso, número certo acusa erro e número
    errado passa batido."""
    from num2words import num2words
    out = []
    for w in ws:
        d = "".join(c for c in w if c.isdigit())
        if d and d == w.replace(",", "").replace(".", ""):
            try:
                lg = os.environ.get("VSL_TTS_LANG", "en")
                out += _fold(num2words(int(d), lang=lg)).replace("-", " ").replace(",", "").split()
                continue
            except Exception:
                pass
        out.append(w)
    return out

def _parecido(a, b, lim=0.75):
    """Mesma palavra com grafia de ouvido ("lotomax"/"lottomax", "puede"/"puedo")."""
    import difflib
    if len(a) < 3 or len(b) < 3: return a == b
    # mesmo SOM com letras diferentes: a marca nova é palavra inventada e o
    # transcritor escreve pelo som ("Jell" -> "gel", "Phlex" -> "flex"). Por
    # letra, "jell"/"gel" dá 0.57 e toda frase com a marca era reprovada e
    # refeita 4 vezes — horas de geração por um áudio que estava certo.
    if _som(a) == _som(b): return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= lim

def _som(w):
    """Chave fonética simples (inglês): letras que soam igual viram a mesma."""
    w = re.sub(r"[^a-z]", "", w.lower())
    for x, y in (("ph", "f"), ("ck", "k"), ("qu", "kw"), ("x", "ks"), ("wr", "r"),
                 ("kn", "n")):
        w = w.replace(x, y)
    w = re.sub(r"c(?=[eiy])", "s", w)
    w = re.sub(r"g(?=[eiy])", "j", w)
    w = w.replace("c", "k").replace("z", "s")
    return re.sub(r"(.)\1+", r"\1", w)

def _fim_cortado(path):
    """Gen que termina com a palavra AINDA SOANDO no fim do arquivo: o F5 recebeu
    duração justa e cortou a cauda ("soo-", "fast-"), ouvido como corte seco no
    fim da frase mesmo com fade. Os últimos 30 ms ainda a menos de 28 dB do pico
    = defeito; o generate tenta de novo com mais folga de duração."""
    x, sr = sf.read(path, dtype="float32")
    if x.ndim > 1: x = x.mean(1)
    H = int(0.01*sr); n = len(x)//H
    if n < 10: return False
    e = 20*np.log10(np.sqrt((x[:n*H].reshape(n, H)**2).mean(1)) + 1e-9)
    return float(e[-3:].max()) > float(e.max()) - 28

def _inicio_fraco(path, lim_ms=380):
    """Gen que abre MURMURANDO: a 1ª palavra sai na altura do fundo e o ASR de
    conferência a "completa" pelo contexto — "Entonces," e "Pero" sumiram da
    saída com a checagem por palavras dizendo OK. Mede quanto tempo, depois do
    início da fala, ela leva para chegar perto do nível normal (mediana - 6 dB):
    frase natural chega em 200-300 ms; as murmuradas levaram 390-810."""
    x, sr = sf.read(path, dtype="float32")
    if x.ndim > 1: x = x.mean(1)
    H = int(0.01*sr); n = len(x)//H
    if n < 30: return False
    e = 20*np.log10(np.sqrt((x[:n*H].reshape(n, H)**2).mean(1)) + 1e-9)
    sp = e > e.max() - 35
    if not sp.any(): return False
    on = int(np.argmax(sp)); med = float(np.median(e[sp]))
    return int(np.argmax(e[on:] > med - 6))*10 >= lim_ms

def _junta_milhar(t):
    # o ASR escreve "$7 ,000" e "1.000": sem juntar, vira "siete" + "cero" e o
    # "mil" do roteiro aparece como sumido
    return re.sub(r"(\d)\s*[,.]\s*(\d{3})\b", r"\1\2", t)

def _missing(target, heard):
    """Palavras do alvo que SUMIRAM no áudio gerado.

    Só conta o que desapareceu — substituição (homófono, número escrito de
    outra forma) não entra, senão o ruído normal do transcritor afogaria as
    falhas reais. É esse teste que pega o modelo engolindo palavra.
    """
    import difflib
    A, B = _numwords(_TOK(_junta_milhar(target))), _numwords(_TOK(_junta_milhar(heard)))
    # o transcritor escreve "$32" e "94%": o "dollars"/"percent" do texto
    # falado não some de verdade, só vira símbolo (que _TOK apaga)
    simbolo = {"dollars", "dollar", "cents"} if "$" in heard else set()
    simbolo |= {"percent"} if "%" in heard else set()
    simbolo |= {"dolares", "dolar"} if "$" in heard else set()
    simbolo |= {"por", "ciento"} if "%" in heard else set()
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, A, B, autojunk=False).get_opcodes():
        if tag == "delete":
            # 1 caractere conta: 'I' engolido passou invisível por um filtro
            # de tamanho e chegou ao arquivo final
            out += [w for w in A[i1:i2] if w and w not in simbolo]
        elif tag == "replace" and (i2-i1) > (j2-j1):
            # Tokenização, não omissão: o ASR junta nome composto ("Honey
            # Peak" -> "honeypeak"). Medido numa VSL real: 5 tentativas
            # descartadas por isso, e a 6ª, com 30% de folga, saiu comprimida
            # a 0.80x na emenda (fala apressada). Se o texto sem espaços é o
            # mesmo, as palavras estão lá.
            if "".join(A[i1:i2]) == "".join(B[j1:j2]):
                continue
            # idem com grafia de ouvido: "lotto max" -> "lotomax", "a lotto
            # max" -> "al otomax"
            if _parecido("".join(A[i1:i2]), "".join(B[j1:j2]), 0.8):
                continue
            # replace desigual também é omissão: o difflib rotulou "three
            # bottles ninety days of" -> "daser" como replace, e um gen
            # estropiado passou pela checagem inteira sem acusar nada
            out += [w for w in A[i1:i2] if w][:(i2-i1)-(j2-j1)]
        elif tag == "replace":
            # Troca 1:1 também pode ser palavra perdida: numa VSL em espanhol
            # "precisión de Lotto Max" saiu "precisión de la aplicación" e
            # passou como OK (2 palavras por 2) — a marca sumiu de 3 unidades.
            # Primeiro o bloco colado ("lotto max" -> "el otomax" é o ASR
            # fundindo artigo, não perda); depois palavra a palavra, só 4+
            # letras, para o "y"/"o" curto não virar retentativa à toa.
            if _parecido("".join(A[i1:i2]), "".join(B[j1:j2]), 0.75):
                continue
            for x, y in zip(A[i1:i2], B[j1:j2]):
                if len(x) >= 4 and not x.isdigit() and x not in simbolo \
                        and not _parecido(x, y, 0.7):
                    out.append(x)
    return out



# ------------------------------------------------- bordas guiadas por palavra

def _edges_local(u, old_text, mono, SR, work, lang="en", floor_db=-38):
    """Bordas pela transcrição LOCAL da vizinhança, não pelo words_all global.

    O words_all vem de uma única passada DTW no arquivo inteiro, e em regiões
    de fala rápida ele escorrega: numa VSL real, a frase do segmento 640 estava
    1 s adiante de onde o words_all dizia — a janela decapitou a palavra
    vizinha ("rebuild" virou "read") e deixou a cauda da frase antiga dobrando
    a nova ("have gaps, have gaps"). Uma transcrição de ±1,2 s em volta da
    janela não tem para onde escorregar.

    O texto ANTIGO da unidade (do transcript) é casado contra as palavras
    locais para achar exatamente o trecho a substituir; os vizinhos imediatos
    dão os limites duros. Devolve também as palavras locais, que servem de
    âncoras. Sem casamento confiável, devolve None e o chamador cai no
    caminho words_all."""
    import difflib
    cache = wd(work, "orig_words"); os.makedirs(cache, exist_ok=True)
    cp = os.path.join(cache, f"loc_{u['a']}_{u['b']}.json")
    t_lo = max(0.0, u["start"] - 1.2)
    t_hi = min(len(mono)/SR, u["end"] + 1.2)
    if os.path.exists(cp):
        lw = [tuple(x) for x in json.load(open(cp))]
    else:
        tmp = cp + ".wav"
        sf.write(tmp, mono[int(t_lo*SR):int(t_hi*SR)], SR, subtype="PCM_16")
        try:
            lw = [(t, t_lo + a, t_lo + b) for t, a, b in _asr_words(tmp, lang)]
        finally:
            if os.path.exists(tmp): os.remove(tmp)
        json.dump(lw, open(cp, "w"))
    if len(lw) < 2: return None

    A = [_AW(w) for w in _TOK(old_text)]
    B = [_AW(t) for t, _, _ in lw]
    blocks = [b for b in difflib.SequenceMatcher(None, A, B, autojunk=False)
              .get_matching_blocks() if b.size > 0]
    if not blocks: return None
    # O trecho substituído é o encadeamento CONTÍGUO de blocos em volta do
    # maior — nunca o min/max de todos os matches: um "the" solto casando na
    # frase vizinha esticava a janela sobre texto MANTIDO, e o head/tail
    # silenciava frases inteiras que deviam ficar ("It releases the formula"
    # sumiu assim numa rodada).
    main = max(range(len(blocks)), key=lambda i: blocks[i].size)
    lo = hi = main
    while lo > 0 and blocks[lo].a - (blocks[lo-1].a + blocks[lo-1].size) <= 2             and blocks[lo].b - (blocks[lo-1].b + blocks[lo-1].size) <= 3:
        lo -= 1
    while hi + 1 < len(blocks)             and blocks[hi+1].a - (blocks[hi].a + blocks[hi].size) <= 2             and blocks[hi+1].b - (blocks[hi].b + blocks[hi].size) <= 3:
        hi += 1
    matched = sum(blocks[i].size for i in range(lo, hi+1))
    if matched < max(2, int(len(A)*0.4)):     # casamento fraco = não confiar
        return None
    fi = blocks[lo].b
    li = blocks[hi].b + blocks[hi].size - 1
    ws0, wsl = lw[fi], lw[li]
    # Sem vizinho VISÍVEL não se presume silêncio: o whisper descarta a frase
    # parcial cortada na borda do recorte, e o fallback de ±400 ms estendia a
    # janela sobre fala que ninguém tinha transcrito — "that sent me this
    # video" foi silenciada assim. Vizinho invisível = margem curta.
    prev_end = lw[fi-1][2] if fi > 0 else ws0[1] - 0.12
    next_sta = lw[li+1][1] if li+1 < len(lw) else wsl[2] + 0.12

    H = int(0.02*SR)
    def quietest(a_t, b_t, snap):
        a, b = int(a_t*SR), int(b_t*SR)
        if b - a <= H: return snap, True
        seg = np.abs(mono[a:b]); n = (len(seg)//H)*H
        e = seg[:n].reshape(-1, H).max(1)
        k = int(np.argmin(e))
        return (a + k*H + H//2)/SR, bool(20*np.log10(e[k] + 1e-9) > floor_db)

    XFR = 0.035
    lo0 = max(prev_end, ws0[1] - 0.4) + 0.01
    hi0 = ws0[1] - XFR
    tight0 = hi0 - lo0 < 0.02
    t0, cont0 = (ws0[1], True) if tight0 else quietest(lo0, max(hi0, lo0), ws0[1])
    lo1 = wsl[2] + XFR
    hi1 = min(next_sta - 0.01, wsl[2] + 0.4)
    tight1 = hi1 - lo1 < 0.02
    t1, cont1 = (wsl[2], True) if tight1 else quietest(min(lo1, hi1), hi1, wsl[2])
    if t1 <= t0 + 0.25: return None
    i0, i1 = int(t0*SR), int(t1*SR)
    head = max(0, int((ws0[1] - t0)*SR))
    tail = max(0, int((t1 - wsl[2])*SR))
    ow = [(t, a, b) for t, a, b in lw if a >= t0 - 0.05 and b <= t1 + 0.05]
    return i0, i1, head, tail, cont0, cont1, tight0, tight1, ow



def _edges_by_words(u, words_all, mono, SR, floor_db=-38):
    """Escolhe as bordas da janela cobrindo INTEIRAS as palavras substituídas.

    A borda antiga era escolhida só por energia mínima perto de u.start/u.end,
    e nada garantia que a última palavra original coubesse dentro — numa
    auditoria, 41 de 97 janelas terminavam com a palavra original cortada no
    meio, deixando uma cauda dela audível depois da emenda ("resquício": o fim
    de "skin" sobrevivendo depois de a fala nova dizer "tongue"). Aqui:

    - as palavras originais dentro da janela são identificadas pelos tempos de
      palavra do arquivo inteiro (words_all, salvo pelo refine);
    - a borda sai no ponto de MENOR energia entre a última palavra substituída
      e a primeira palavra vizinha que fica — nunca antes do fim da palavra
      substituída, nunca depois do começo da vizinha;
    - devolve também onde a fala original começava/terminava (head/tail) e se
      a borda caiu em fala contínua (sem vão), para o crossfade alargar.

    Sem words_all (diretório antigo), devolve None e o chamador usa o caminho
    antigo.
    """
    if not words_all: return None
    ws = [w for w in words_all
          if (min(w[2], u["end"]) - max(w[1], u["start"])) > 0.5*(w[2]-w[1])]
    if not ws: return None
    i = words_all.index(ws[0]); j = words_all.index(ws[-1])
    prev_end = words_all[i-1][2] if i > 0 else max(0.0, ws[0][1] - 0.4)
    next_sta = words_all[j+1][1] if j+1 < len(words_all) else ws[-1][2] + 0.4

    H = int(0.02*SR)
    def quietest(t_lo, t_hi, snap):
        # sem vão nenhum entre as palavras, a borda é o próprio limite da
        # palavra substituída (`snap`) — o meio do intervalo invadia 5 ms do
        # fonema vizinho em toda emenda de fala contínua
        a, b = int(t_lo*SR), int(t_hi*SR)
        # Clampar no buffer ANTES da guarda. A última unidade de um arquivo que
        # termina junto com a fala pede 0.4 s adiante da última palavra (e o ASR
        # ainda marca o fim dela alguns ms depois do fim do áudio): a janela
        # pedida cabia na guarda mas mono[a:b] vinha vazio, e o argmin estourava.
        a = max(0, min(a, len(mono)))
        b = max(0, min(b, len(mono)))
        if b - a <= H: return snap, True
        seg = np.abs(mono[a:b])
        n = (len(seg)//H)*H
        e = seg[:n].reshape(-1, H).max(1)
        k = int(np.argmin(e))
        cont = 20*np.log10(e[k] + 1e-9) > floor_db
        return (a + k*H + H//2)/SR, bool(cont)

    # O crossfade da borda acontece DENTRO da janela, a partir de i0 (e até
    # i1). Se a borda encosta na palavra original, o fade mistura o ataque (ou
    # a cauda) da palavra VELHA com a fala nova — um pré-fonema fantasma que o
    # ouvido pega ("and" antes de "It"). Reservar o espaço do fade fora da
    # palavra elimina isso; sem espaço (fala contínua), o fade encolhe.
    XFR = 0.035
    lo0 = max(prev_end, ws[0][1] - 0.4) + 0.01
    hi0 = ws[0][1] - XFR
    tight0 = hi0 - lo0 < 0.02
    t0, cont0 = quietest(lo0, max(hi0, lo0), ws[0][1]) if not tight0         else (ws[0][1], True)
    lo1 = ws[-1][2] + XFR
    hi1 = min(next_sta - 0.01, ws[-1][2] + 0.4)
    tight1 = hi1 - lo1 < 0.02
    t1, cont1 = quietest(min(lo1, hi1), hi1, ws[-1][2]) if not tight1         else (ws[-1][2], True)
    # Os tempos de palavra do ASR erram para DENTRO nas consoantes finais
    # ("rebuild." dado como terminado 100 ms antes do d soar) e nos ataques.
    # Se a borda cai com a palavra vizinha ainda soando, a cauda dela entra na
    # janela (vira palavra dobrada) ou o head-silêncio a decapita. Validar
    # contra a energia REAL da voz e empurrar a borda até aquietar.
    if t1 <= t0 + 0.25: return None
    i0, i1 = int(t0*SR), int(t1*SR)
    head = max(0, int((ws[0][1] - t0)*SR))
    tail = max(0, int((t1 - ws[-1][2])*SR))
    return i0, i1, head, tail, cont0, cont1, tight0, tight1

# ------------------------------------------------- ancoragem por palavra

_AW = lambda w: re.sub(r"[^a-z0-9']", "", _fold(w))

def _anchors(orig_words, gen_words, min_gap=0.25):
    """Pares (tempo_no_gerado, tempo_no_original) das palavras que NÃO mudaram.

    Encaixar a unidade inteira com um único fator de esticamento mantém as
    bordas no lugar mas deixa o miolo escorregar — numa unidade de 12 s uma
    palavra do meio sai centenas de ms fora de onde estava. Como a maior parte
    das palavras da unidade é idêntica ao original (só o termo trocado muda),
    dá para prender cada uma delas no instante em que já estava.

    Devolve só âncoras espaçadas: âncoras muito juntas amplificam o erro do
    alinhador e produzem oscilação de andamento.
    """
    import difflib
    A = [_AW(w) for w, _, _ in orig_words]
    B = [_AW(w) for w, _, _ in gen_words]
    out = []
    for blk in difflib.SequenceMatcher(None, B, A, autojunk=False).get_matching_blocks():
        for k in range(blk.size):
            gi, oi = blk.a + k, blk.b + k
            if not A[oi]: continue
            out.append((gen_words[gi][1], orig_words[oi][1]))
    out.sort()
    keep = []
    for g, o in out:
        if keep and (g - keep[-1][0] < min_gap and o - keep[-1][1] < min_gap): continue
        keep.append((g, o))
    return keep


def _fitlen(x, n):
    """O esticador erra o alvo por algumas amostras; aqui o tamanho é contrato."""
    if len(x) > n: return x[:n]
    if len(x) < n: return np.concatenate([x, np.zeros(n-len(x), np.float32)])
    return x


def _repor_agudos(g, sr, ref, corte):
    """Repõe a faixa acima de `corte` Hz que o motor de voz não gera.

    O motor local sai em 24 kHz: nada acima de 12 kHz. A voz original tem
    "ar" ali (medido numa VSL: a fala regravada ficava 16 dB abaixo do
    original de 12 a 20 kHz, com o mesmo volume no resto) — a frase trocada
    soa mais fechada/apagada que as vizinhas, que o ouvido lê como "mais
    baixa". Aqui a faixa logo abaixo do corte (6–12 kHz, onde estão as
    sibilantes e o sopro) é copiada para cima, na medida exata para a relação
    agudos/médio-agudos da frase ficar igual à do ORIGINAL daquele trecho.
    Se o original também não tem agudos, não faz nada.
    """
    try:
        from scipy.signal import stft, istft
        if len(g) < 8192 or len(ref) < 8192 or corte >= sr/2 - 1500: return g
        N = 2048
        f, _, R = stft(ref.astype(np.float32), sr, nperseg=N)
        f, _, G = stft(g.astype(np.float32), sr, nperseg=N)
        en = lambda X, m: float((np.abs(X[m])**2).sum()) + 1e-20
        md = (f >= corte*0.67) & (f < corte*0.97)      # 8–11.6 kHz
        ag = f >= corte
        alvo = en(R, ag)/en(R, md)
        if 10*np.log10(alvo) < -32: return g           # o original não tem "ar"
        if en(G, ag)/en(G, md) >= alvo*0.7: return g   # já tem (áudio de 44.1 kHz)
        d0 = int(np.searchsorted(f, corte))
        s0 = int(np.searchsorted(f, corte*0.5))
        n = min(len(f) - d0, d0 - s0)
        if n <= 4: return g
        fonte = G[s0:s0+n]
        # queda suave para o topo, como a voz real (-9 dB até o fim da faixa)
        rampa = (10**(-np.linspace(0, 9, n)/20))[:, None]
        fonte = fonte*rampa
        falta_e = max(0.0, alvo*en(G, md) - en(G, ag))
        ganho = min(1.0, float(np.sqrt(falta_e/(float((np.abs(fonte)**2).sum()) + 1e-20))))
        Y = G.copy()
        Y[d0:d0+n] = G[d0:d0+n] + fonte*ganho
        _, y = istft(Y, sr, nperseg=N)
        y = y[:len(g)]
        if len(y) < len(g): y = np.concatenate([y, np.zeros(len(g) - len(y))])
        return y.astype(np.float32)
    except Exception:
        return g


_WARP_ULT = []

def _warp(g, sr, anchors, L, stretch, head=0, tail=0, lo=0.78, hi=1.28,
          gwords=None):
    """Estica `g` para caber em L amostras prendendo as âncoras — sem clicks.

    A primeira versão cortava os pedaços exatamente nas âncoras, que são
    INÍCIOS de palavra — fala contínua — e emendava com 4 ms de crossfade,
    esticando cada pedaço isolado. Auditado o resultado, os clicks detectados
    caíam um a um sobre essas junções. Três mudanças eliminam isso:

    - o corte é movido para o VÃO entre palavras do áudio gerado (mínimo 40 ms
      de silêncio); âncora sem vão por perto não vira corte — o mapeamento dela
      continua valendo, só a emenda deixa de existir ali;
    - cada pedaço é esticado COM 60 ms de contexto dos vizinhos e o miolo é
      recortado depois — o rubberband borra as pontas do que estica, e sem
      contexto essa borra ficava audível em cada junção;
    - as emendas usam crossfade equal-power de até 15 ms dentro do vão.
    """
    global _WARP_ULT
    _WARP_ULT = []          # (velocidade aplicada, amostras do áudio gerado) por trecho
    span = max(L - head - tail, int(0.15*sr))
    head = max(0, min(head, L - span))
    # Teto de esticamento da fala: 1.10x. Quando a janela é bem maior que o
    # gen (marca antiga longa apagada, "G-L-Patch" -> "Sugar Reset"), esticar a
    # fala para preencher produz voz em câmera lenta (1.85x medido, "muito
    # lento" no ouvido) e o resíduo diluído no último terço abre buraco DENTRO
    # da última palavra ("per...cent", ouvido como repetição na transição).
    # Fala em ritmo natural terminando antes + pausa maior é o comportamento
    # de locutor real; câmera lenta não é.
    if len(g):
        if span > int(len(g)*1.18):
            # Frase nova bem mais curta que a original (rebrand comprido
            # apagado): âncoras amarrariam as palavras não-mudadas às posições
            # da frase VELHA e arrastariam a nova por dentro ("breakthrough
            # ......... Sugar"). Fala em ritmo natural, terminando antes, com
            # o resto virando pausa — como um locutor de verdade faria.
            anchors = []
        span = min(span, int(len(g)*1.10))

    def render_uniform():
        out = np.zeros(L, np.float32)
        if len(g):
            piece = _fitlen(stretch(g, span/len(g)), span)
            _WARP_ULT.append((span/len(g), len(g)))
            f = max(1, int(0.008*sr)); fe = max(1, int(0.030*sr))
            piece[:f] *= np.linspace(0, 1, f, dtype=np.float32)
            piece[-fe:] *= np.linspace(1, 0, fe, dtype=np.float32)
            out[head:head+span] = piece
        return out

    # Ritmo NATURAL (padrão). Prender CADA palavra no instante original obriga
    # a fala a acelerar e frear trecho por trecho: medido numa VSL, 56% do
    # tempo de fala esticado/comprimido mais de 10% e 21% mais de 20% (o
    # resíduo ia inteiro para o último terço, sem teto) — é o "robotizado
    # quando mexe na velocidade". Aqui a fala só é amarrada onde o locutor
    # RESPIRA (palavra depois de pausa de 100 ms+), cada trecho entre pausas
    # anda num ritmo só, limitado a 0.92–1.10x, e o que sobrar vira pausa um
    # pouco maior no fim — nunca câmera lenta. VSL_WARP=palavra volta ao
    # modo antigo (palavra a palavra).
    natural = os.environ.get("VSL_WARP", "natural") != "palavra"
    fim_fala = head + span
    if natural:
        lo, hi = 0.92, 1.10
        if gwords and anchors:
            pos_pausa = [a2 for (w1, a1, b1), (w2, a2, b2) in zip(gwords, gwords[1:])
                         if a2 - b1 >= 0.10]
            anchors = [(tg, to) for tg, to in anchors
                       if any(abs(tg - p) <= 0.03 for p in pos_pausa)]

    if not anchors or len(g) < sr//4:
        return render_uniform()

    # ---- mapa alvo: âncoras -> clamp -> resíduo ----
    pts = [(0, head)]
    for tg, to in anchors:
        pg, po = int(tg*sr), int(to*sr)
        if pg <= pts[-1][0] or pg >= len(g): continue
        dg = pg - pts[-1][0]
        r = min(hi, max(lo, (po - pts[-1][1])/dg if dg else 1.0))
        pts.append((pg, pts[-1][1] + int(dg*r)))
    pts.append((len(g), pts[-1][1] + max(1, len(g) - pts[-1][0])))
    if natural:
        # resíduo repartido por TODOS os trechos, cada um dentro de 0.92–1.10x;
        # faltou preencher -> a fala termina antes (pausa); passou -> comprime
        # tudo por igual (único caso em que o teto cede: não pode invadir a
        # fala original depois da janela)
        dgs = [pts[i][0] - pts[i-1][0] for i in range(1, len(pts))]
        rs = [(pts[i][1] - pts[i-1][1])/max(dgs[i-1], 1) for i in range(1, len(pts))]
        tot = sum(d*r for d, r in zip(dgs, rs))
        if tot > 0:
            R = span/tot
            rs = [min(1.10, max(0.92, r*R)) for r in rs]
            tot = sum(d*r for d, r in zip(dgs, rs))
            if tot > span:
                rs = [r*span/tot for r in rs]; tot = span
        q = head; novo = [pts[0]]
        for i, (d, r) in enumerate(zip(dgs, rs), 1):
            q += d*r
            novo.append((pts[i][0], int(q)))
        fim_fala = min(head + span, novo[-1][1])
        pts = [p for p in novo[:-1] if p[0] < len(g) and p[1] < fim_fala]
        pts.append((len(g), fim_fala))
    else:
        res = (head + span) - pts[-1][1]
        k0 = max(1, int(len(pts)*0.66))
        room = sum(pts[i][0]-pts[i-1][0] for i in range(k0, len(pts)))
        if room > 0 and res:
            acc = 0.0; adj = [pts[0]]
            for i in range(1, len(pts)):
                if i >= k0: acc += (pts[i][0]-pts[i-1][0])/room*res
                adj.append((pts[i][0], int(pts[i][1] + acc)))
            pts = adj
        pts = [p for p in pts[:-1] if p[0] < len(g) and p[1] < head + span]
        pts.append((len(g), head + span))
    if len(pts) < 2:
        return render_uniform()
    Pm = np.array([p for p, _ in pts], dtype=np.float64)
    Qm = np.array([q for _, q in pts], dtype=np.float64)
    tmap = lambda x: float(np.interp(x, Pm, Qm))

    # ---- cortes: só onde o áudio gerado tem vão real entre palavras ----
    gaps = []
    if gwords:
        for (w1, a1, b1), (w2, a2, b2) in zip(gwords, gwords[1:]):
            gs, ge = int(b1*sr), int(a2*sr)
            if ge - gs >= int(0.04*sr):
                gaps.append(((gs+ge)//2, ge-gs))
    cuts = [0]
    for pg, _ in pts[1:-1]:
        if not gaps: break
        c, wgap = min(gaps, key=lambda gw: abs(gw[0]-pg))
        if abs(c - pg) <= int(0.15*sr) and c > cuts[-1] + int(0.10*sr)                 and c < len(g) - int(0.10*sr):
            cuts.append(c)
    cuts.append(len(g))
    cuts = sorted(set(cuts))

    # ---- render: esticar com contexto, emendar com equal-power no vão ----
    XF = int(0.015*sr)
    CTX = int(0.06*sr)
    out = np.zeros(L, np.float32)
    win = np.sin(np.linspace(0, np.pi/2, XF, dtype=np.float32))**2
    prev_tail = None    # (posição out, XF amostras do pedaço anterior)
    for a, b in zip(cuts, cuts[1:]):
        q0, q1 = int(round(tmap(a))), int(round(tmap(b)))
        want = q1 - q0
        if want <= 0: continue
        ratio = want/max(b-a, 1)
        _WARP_ULT.append((ratio, b-a))
        cl = min(CTX, a); cr = min(CTX, len(g)-b)
        st = stretch(g[a-cl:b+cr], ratio)
        ofs = int(round(cl*ratio))
        piece = _fitlen(st[ofs:], want + XF)   # sobra XF para a emenda seguinte
        if prev_tail is None:
            f = max(1, int(0.005*sr))
            piece[:f] = piece[:f]*np.linspace(0, 1, f, dtype=np.float32)
            out[q0:q0+want] = piece[:want]
        else:
            pq, ptl = prev_tail
            n = min(XF, len(ptl), want, L-q0)
            out[q0:q0+n] = ptl[:n]*(1-win[:n]) + piece[:n]*win[:n]
            if want > n: out[q0+n:q0+want] = piece[n:want]
        prev_tail = (q1, piece[want:want+XF].copy())
    # fim da fala: fade para o silêncio em vez de corte seco (8 ms ainda soava seco).
    # Se o TTS terminou o arquivo com a palavra ainda soando (cauda cortada pelo
    # próprio gerador), o fade vira um decaimento natural de 90 ms.
    e = min(fim_fala, L)
    h20 = max(1, int(0.020*sr))
    pk = float(np.abs(out[:e]).max()) + 1e-9 if e > 0 else 1.0
    tail_db = 20*np.log10(np.sqrt((out[max(0, e-h20):e]**2).mean()) / pk + 1e-12) if e > h20 else -99
    f = max(1, int((0.090 if tail_db > -30 else 0.030)*sr))
    if e > f:
        out[e-f:e] *= np.linspace(1, 0, f, dtype=np.float32)**1.5
    return out


def cmd_generate(a):
    # escolhe o checkpoint de voz do idioma (backends._F5_LANG)
    # Placa AMD (ROCm): com o transcritor da conferência carregado na placa no
    # MESMO processo do motor de voz, cada síntese passa de 3.4 s para 50-100 s
    # (medido; não é falta de memória: 3.7 GB alocados de 16). Era isso que
    # fazia uma VSL de 22 frases levar 40 min ou mais. Neste processo a placa
    # fica só com a voz; a conferência (trechos de poucos segundos) roda na
    # CPU: a volta inteira cai de ~100 s para ~13 s.
    try:
        import torch as _t
        if getattr(_t.version, "hip", None):
            os.environ.setdefault("VSL_ASR", "cpu")
            os.environ.setdefault("VSL_FA_DEV", "cpu")
    except Exception:
        pass
    os.environ["VSL_TTS_LANG"] = getattr(a, "lang", "en")
    units = load(a.work, "units.json")
    pre = load(a.work, "preflight.json")
    mono, sr = _mono(a.work)
    os.makedirs(wd(a.work, "gen"), exist_ok=True)

    refs = {}
    PAD = 0.4   # silêncio no fim da referência — ver abaixo
    for g in pre["locutores"]:
        r = g["reference"]
        p = wd(a.work, f"ref_{g['id']}.wav")
        seg = mono[int(r["start"]*sr):int(r["end"]*sr)]
        # O F5 continua a referência: se ela termina em fala, ele abre a
        # geração com ~200 ms de murmúrio (resíduo da voz da referência) antes
        # da primeira palavra pedida — e esse murmúrio aterrissa na emenda como
        # sílaba fantasma. Com a referência terminando em silêncio real, o
        # "próximo passo natural" é silêncio: medido, o início da geração cai
        # de -10 dB de voz espúria para -90 dB.
        seg = np.concatenate([seg, np.zeros(int(PAD*sr), dtype=np.float32)])
        sf.write(p, seg, sr, subtype="PCM_16")
        # o modelo trabalha em 24 kHz; a referência precisa estar nessa taxa
        p24 = wd(a.work, f"ref_{g['id']}_24k.wav")
        run(["ffmpeg", "-v", "error", "-y", "-i", p, "-ar", "24000", "-ac", "1", p24])
        refs[g["id"]] = (p24, _spoken(r["text"], {}), r["end"]-r["start"]+PAD)

    print("conferindo a voz de cada unidade contra o áudio original...")
    rota, eus = _voice_router(mono, sr, units, pre, a.work)
    for g in pre["locutores"]:
        if g["id"].startswith("custom_") and g["id"] not in refs:
            r = g["reference"]
            p24 = wd(a.work, f"ref_{g['id']}_24k.wav")
            run(["ffmpeg", "-v", "error", "-y", "-i", wd(a.work, f"ref_{g['id']}.wav"),
                 "-ar", "24000", "-ac", "1", p24])
            refs[g["id"]] = (p24, _spoken(r["text"], {}), r["_custom_dur"])
    for u in units:
        u["speaker"] = rota.get((u["a"], u["b"]), u["speaker"])

    def _fresco(u):
        """Já existe E foi gerado com o MESMO texto.

        O retomar olhava só o nome do arquivo. Quem corrigisse um
        line_override/spoken e rodasse generate de novo recebia "0 a gerar" e
        seguia para o splice com o áudio ANTIGO — a correção nunca entrava, em
        silêncio. Agora o texto falado fica gravado ao lado do .wav e a
        unidade é regerada quando ele muda.
        """
        p = wd(a.work, f"gen/u_{u['a']}_{u['b']}.wav")
        # Trecho longo demais gravado por uma versão anterior (sem a trava de
        # 40 s): o áudio existe, mas é um pedido que o motor não aguenta e sai
        # com som estranho. Contava como pronto e ia para a emenda. Agora o
        # arquivo é posto de lado e a frase volta para a fila, onde a trava a
        # acusa sem gravar.
        if (u["end"] - u["start"]) > float(os.environ.get("VSL_MAX_FRASE", "40") or 40):
            if os.path.exists(p):
                try:
                    os.replace(p, p + ".longa")
                except OSError:
                    pass
            return False
        if not os.path.exists(p): return False
        t = p + ".txt"
        if not os.path.exists(t): return True   # gerado antes deste controle
        if open(t, encoding="utf-8").read() != u["spoken"]:
            return False
        # as âncoras casam palavra gerada com palavra original: as duas têm de
        # estar na MESMA base de tempo. Áudio gerado antes do alinhador é
        # medido de novo (não regravado).
        # Gerada antes do motor novo (voz de referência distante e tempos
        # adiantados): regrava, para a frase ganhar a voz do próprio trecho.
        if fa_disponivel() and not os.path.exists(p + ".fa"):
            return False
        # a janela da frase mudou de tamanho desde a gravação (tempo corrigido,
        # plano refeito): o áudio foi feito para outra duração
        try:
            d0 = float(open(p + ".dur").read())
            if abs((u["end"] - u["start"]) - d0) > 0.06*max(d0, 0.5):
                return False
        except Exception:
            pass
        # Ficou com palavra faltando na rodada anterior: antes isso contava
        # como pronta e a rodada seguinte apagava o generate_problemas.json,
        # liberando o splice com a fala comida em silêncio.
        fp = p + ".faltou.json"
        if os.path.exists(fp):
            # confere de novo com a regra ATUAL (o que o transcritor ouviu fica
            # salvo ao lado): uma correção na conferência aproveita o áudio já
            # gerado em vez de regravar tudo
            try:
                antes = json.load(open(fp))
                marcas = [w for w in antes if str(w).startswith("(")]
                gw = json.load(open(p + ".words.json"))
                miss = _missing(u.get("spoken") or u["text"], " ".join(w[0] for w in gw))
                resto = [w for w in marcas + miss if str(w).lower() not in ignorar]
            except Exception:
                return False
            if not resto:
                os.remove(fp)
            return not resto
        return True

    # Palavras que o usuário OUVIU no áudio e o transcritor de conferência
    # escreve diferente (marca nova: "Jell" sai "gel"/"jail"). Não contam
    # como faltando.
    ignorar = {w.strip().lower() for w in (getattr(a, "ignorar", "") or "").split(",")
               if w.strip()}
    todo = [u for u in units if not _fresco(u)]
    if os.path.exists(wd(a.work, "generate_parada.json")):
        os.remove(wd(a.work, "generate_parada.json"))
    eng = backends.tts_backend()
    print(f"motor de voz: {eng}")
    print(f"gerando {len(todo)} de {len(units)} unidades "
          f"(~{len(todo)*35/60:.0f} min)...")
    falhas = 0; imperfeitas = []
    tries = max(1, getattr(a, "tries", 3))
    # rodada > 0 = o usuário pediu para refazer frases ruins: sementes novas,
    # senão o modelo devolveria exatamente o mesmo áudio
    rodada = int(getattr(a, "rodada", 0) or 0)

    # Referência LOCAL: o próprio trecho original da frase (mais as frases
    # vizinhas do mesmo locutor até dar 6–11 s). A referência global é um único
    # trecho de 9 s do arquivo: mesma pessoa, mas outro momento, outro tom,
    # outra distância do microfone — a frase regravada destoava do entorno
    # ("voz robotizada, dá para perceber a troca"). Medido: semelhança com a
    # voz original daquele ponto 0.88 (global) -> 0.95 (local), sem palavra
    # engolida. Passos 32 -> 64 quase não muda (0.88 -> 0.89).
    _segs = read_srt(wd(a.work, "transcript.srt"))
    _ix = {n: k for k, (n, _, _, _) in enumerate(_segs)}
    _voz = {}
    for g in pre["locutores"]:
        for n in g.get("segments", []): _voz[n] = g["id"]
    _loc_cache = {}
    def _ref_local(u):
        key = (u["a"], u["b"])
        if key in _loc_cache: return _loc_cache[key]
        r = None
        try:
            if os.environ.get("VSL_REF_LOCAL", "1") != "0" and u["a"] in _ix and u["b"] in _ix:
                i0, i1 = _ix[u["a"]], _ix[u["b"]]
                voz = _voz.get(u["a"], "principal")
                mesma = lambda k: _voz.get(_segs[k][0], "principal") == voz
                dur = lambda: _segs[i1][2] - _segs[i0][1]
                colado = lambda k1, k2: _segs[k2][1] - _segs[k1][2] < 1.5
                while dur() < 6.0 and i0 > 0 and mesma(i0-1) and colado(i0-1, i0) \
                        and _segs[i1][2] - _segs[i0-1][1] <= 11.0: i0 -= 1
                while dur() < 6.0 and i1 < len(_segs)-1 and mesma(i1+1) and colado(i1, i1+1) \
                        and _segs[i1+1][2] - _segs[i0][1] <= 11.0: i1 += 1
                if 3.5 <= dur() <= 12.0:
                    t0 = max(0.0, _segs[i0][1] - 0.05)
                    t1 = min(len(mono)/sr, _segs[i1][2] + 0.08)
                    p = wd(a.work, f"gen/ref_u_{u['a']}_{u['b']}.wav")
                    seg = np.concatenate([mono[int(t0*sr):int(t1*sr)],
                                          np.zeros(int(PAD*sr), dtype=np.float32)])
                    sf.write(p, seg, sr, subtype="PCM_16")
                    p24 = p[:-4] + "_24k.wav"
                    run(["ffmpeg", "-v", "error", "-y", "-i", p, "-ar", "24000", "-ac", "1", p24])
                    os.remove(p)
                    txt = " ".join(_segs[k][3] for k in range(i0, i1+1))
                    r = (p24, _spoken(txt, {}), t1 - t0 + PAD)
        except Exception as e:
            print(f"    (sem referência local para u_{u['a']}_{u['b']}: {str(e)[:80]})")
        _loc_cache[key] = r
        return r

    for i, u in enumerate(todo, 1):
        ref_g = refs.get(u["speaker"], refs["principal"])
        ref_l = _ref_local(u)
        out = wd(a.work, f"gen/u_{u['a']}_{u['b']}.wav")
        tmp = out + ".try.wav"
        # frase que já saiu ruim antes: sementes novas a cada rodada, mesmo com
        # o app reaberto (rodada volta a 0) — com as mesmas sementes o modelo
        # devolveria exatamente o mesmo áudio ruim
        voltas = 0
        try:
            voltas = int(open(out + ".rodada").read())
        except Exception:
            pass
        if os.path.exists(out + ".faltou.json"):
            voltas += 1
            open(out + ".rodada", "w").write(str(voltas))
        rodada_u = rodada + voltas
        # O modelo às vezes engole uma palavra — quase sempre a primeira da
        # unidade, ou um número. Conferir aqui, e não só no verify do fim,
        # evita descobrir isso depois de horas de geração e splice.
        # A seed PRECISA mudar entre tentativas: com seed fixa o modelo repete
        # exatamente o mesmo áudio e a retentativa não serve para nada.
        # Best-of-N: o primeiro candidato que passa na checagem de palavras
        # não é necessariamente o MELHOR — seeds diferentes variam em
        # identidade de voz e ritmo. Com --best N (padrão 2), os N primeiros
        # candidatos LIMPOS disputam por nota objetiva: 70% identidade de voz
        # contra o locutor original DAQUELE ponto + 30% encaixe de duração.
        # Custa N vezes o tempo de geração; não muda nada quando --best 1.
        # Tempo impossível: o transcritor às vezes dá 0.3 s para uma frase de
        # 25 sílabas (linha repetida/alucinada ou tempos colapsados). Nenhuma
        # voz cabe; gerar só produz um pedacinho de 0.6 s e gasta 4 tentativas.
        # Acusa logo, sem gerar, para o usuário pular a frase.
        _dur = u["end"] - u["start"]
        _syl = int(u.get("syl_novo") or 0)
        if _dur > 0 and _syl / _dur > 12:
            imperfeitas.append({"u": f"u_{u['a']}_{u['b']}", "texto": u["text"],
                                "faltou": [f"(tempo errado na transcrição: {_dur:.1f}s "
                                           f"para {_syl} sílabas)"],
                                "tempo_errado": True})
            print(f"  [{i}/{len(todo)}] u_{u['a']}_{u['b']} {u['speaker'][:4]} "
                  f"TEMPO ERRADO ({_dur:.1f}s para {_syl} sílabas) — não gerada", flush=True)
            continue
        # Trecho longo demais: quando a transcrição vem sem ponto final, uma
        # "frase" pode ter 1 a 4 minutos. O motor de voz grava a frase inteira
        # de uma vez e a memória da placa cresce com o QUADRADO da duração: um
        # pedido desses não cabe, derruba o motor (FALHOU) e pode travar a
        # placa de vídeo com o resto do computador junto (tela preta). Não
        # manda para a placa: acusa, e o usuário pula (fica o áudio original).
        _max = float(os.environ.get("VSL_MAX_FRASE", "40") or 40)
        if _dur > _max:
            imperfeitas.append({"u": f"u_{u['a']}_{u['b']}", "texto": u["text"],
                                "faltou": [f"(trecho longo demais: {_dur:.0f} s seguidos sem "
                                           "fim de frase na transcrição)"],
                                "longa": True})
            print(f"  [{i}/{len(todo)}] u_{u['a']}_{u['b']} {u['speaker'][:4]} "
                  f"LONGA DEMAIS ({_dur:.0f}s numa frase só) — não gerada", flush=True)
            continue
        best = None
        clean = []          # candidatos sem palavra faltando: (score, t, path, gw)
        ajuste = None       # duração a pedir na próxima tentativa (ver abaixo)
        alvo_emb = eus.get((u["a"], u["b"]))
        for t in range(tries):
            # Folga de duração só a partir da 3ª tentativa. Dar tempo extra de
            # saída faz o modelo redistribuir a fala e as palavras deixam de
            # cair onde caíam no original — medido: 60-100 ms de desvio sem
            # folga contra 885 ms com 18%. Como a folga serve só para o modelo
            # não engolir palavra, ela fica reservada ao caso em que ele
            # realmente engoliu.
            base = u["end"] - u["start"]
            # A escada continua subindo nas tentativas tardias: uma frase que o
            # locutor disparou (5.8 síl/s) precisou de 23% de folga para o
            # modelo parar de engolir o início — e o corte por palavras +
            # âncoras absorvem o excesso na emenda sem custo de timing.
            slack = (1.0, 1.0, 1.08, 1.15, 1.22, 1.30, 1.40, 1.50)[min(t, 7)]
            want = max(base, min(max(u.get("dur_tts", base), base*slack),
                                 base*slack)) if t else base
            # Duração corrigida pela medida da tentativa anterior: se a fala
            # saiu 8% mais curta (ou longa) que a janela, a próxima pede a
            # diferença. Fala que já nasce do tamanho certo não precisa ser
            # esticada na emenda — esticar é o que deixa a voz artificial.
            if ajuste is not None:
                want = ajuste
            # local nas duas primeiras tentativas; se o modelo tropeçar com ela
            # (engolir palavra), as seguintes voltam para a referência global
            ref, rtext, rdur = ref_l if (ref_l and t < 2) else ref_g
            try:
                backends.synth(u["spoken"], ref, rtext, rdur + want,
                               tmp, seed=1 + t*17 + 7919*rodada_u, steps=32, venv_py=VENV_PY)
            except Exception as e:
                stat = "FALHOU"; falhas += 1; print(f"     {e}"); best = None; break
            # Com a referência acolchoada o F5 abre em silêncio digital — não
            # há mais murmúrio para cortar, e o _strip_lead só teria palavra
            # real para comer ("If" curto + pausa tem o mesmo formato de um
            # blob, e o ASR de conferência ALUCINA a palavra de volta, então a
            # checagem não protege). Ele fica no código apenas como referência
            # histórica; não roda no caminho padrão.
            gw = _asr_words(tmp, getattr(a, "lang", "en"))
            # confere contra o que a voz foi MANDADA falar (spoken), não o texto
            # escrito: "SodaPeak" é dito "Soda Peak", e comparar com o escrito
            # tomava o nome por palavra sobrando e o CORTAVA do áudio
            falado = u.get("spoken") or u["text"]
            gw = _trim_extras(tmp, gw, falado, getattr(a, "lang", "en"))
            miss = [w for w in _missing(falado, " ".join(w for w, _, _ in gw))
                    if str(w).lower() not in ignorar]
            if gw and _inicio_fraco(tmp):
                miss = miss + ["(início murmurado)"]
            if gw and _fim_cortado(tmp):
                miss = miss + ["(fim cortado)"]
            if best is None or len(miss) < len(best[1]):
                shutil.copyfile(tmp, out); best = (t, miss)
                json.dump(gw, open(out + ".words.json", "w"))
            if not miss:
                xg, srg = sf.read(tmp)
                sim = _cos(_emb_audio(xg, srg), alvo_emb)
                spdur = (gw[-1][2] - gw[0][1]) if gw else 0.0
                desvio = abs(spdur/max(base, 0.1) - 1.0)
                # encaixe pesa mais: voz varia 0.01-0.03 entre candidatos, e
                # 10% de desvio de duração já é esticamento audível
                fit = 1.0 - min(1.0, 3.0*desvio)
                score = 0.6*(sim if sim is not None else 0.5) + 0.4*fit
                cpath = out + f".c{t}.wav"
                shutil.copyfile(tmp, cpath)
                clean.append((score, t, cpath, gw, sim, desvio))
                if spdur > 0.3 and desvio > 0.04:
                    ajuste = min(1.30*base, max(0.85*base, want*base/spdur))
                else:
                    ajuste = None
                nbest = max(1, int(getattr(a, "best", 2)))
                melhor = min(c[5] for c in clean)
                # para com N candidatos limpos; um a mais (no máximo) quando
                # nenhum encaixa dentro de 6%
                if len(clean) >= nbest and (melhor <= 0.06 or len(clean) >= nbest + 1):
                    break
        if clean:
            clean.sort(key=lambda c: -c[0])
            sc, tv, cpath, gwv, simv, desv = clean[0]
            shutil.copyfile(cpath, out)
            json.dump(gwv, open(out + ".words.json", "w"))
            best = (tv, [])
            if len(clean) > 1:
                print(f"      {len(clean)} candidatos — escolhido seed {tv+1}ª "
                      f"(voz {simv if simv is not None else 0:.2f}, duração a {desv*100:.0f}% "
                      f"da janela, nota {sc:.2f})")
        for c in clean:
            if os.path.exists(c[2]): os.remove(c[2])
        if os.path.exists(tmp): os.remove(tmp)
        # texto ao lado do áudio, para o retomar saber que este .wav é DESTE
        # texto (ver _fresco). Só quando o arquivo foi realmente escrito.
        if os.path.exists(out):
            open(out + ".txt", "w", encoding="utf-8").write(u["spoken"])
            if fa_disponivel():
                open(out + ".fa", "w").write(str(FA_VERSAO))
            # voz REAL usada (o roteador pode ter reatribuído) e áudio novo =
            # acabamento de voz anterior não vale mais
            open(out + ".spk", "w", encoding="utf-8").write(u["speaker"])
            open(out + ".dur", "w").write(f"{u['end'] - u['start']:.3f}")
            for ext in (".hg", ".local.wav", ".local.words.json"):
                if os.path.exists(out + ext): os.remove(out + ext)
            fp = out + ".faltou.json"
            if best is not None and best[1]:
                json.dump(best[1], open(fp, "w"))
            elif os.path.exists(fp):
                os.remove(fp)
        if best is None: stat = "FALHOU"
        elif not best[1]: stat = "ok" if best[0] == 0 else f"ok (seed {best[0]+1}ª)"
        else:
            stat = f"IMPERFEITA faltou {best[1]}"
            imperfeitas.append({"u": f"u_{u['a']}_{u['b']}", "faltou": best[1],
                                "texto": u["text"]})
        print(f"  [{i}/{len(todo)}] u_{u['a']}_{u['b']} {u['speaker'][:4]} {stat}", flush=True)
        # Parar cedo: cada frase imperfeita gasta TODAS as tentativas, então
        # um problema que se repete (quase sempre a palavra nova que o
        # transcritor escreve diferente) custava horas e só aparecia no fim.
        # Se as primeiras frases falham pela mesma palavra, para e pergunta.
        pc = int(getattr(a, "parar_cedo", 0) or 0)
        if pc and i >= pc and i < len(todo) and len(imperfeitas) >= 0.8 * i:
            cont = {}
            for im in imperfeitas:
                for w in {str(x).lower() for x in im["faltou"] if not str(x).startswith("(")}:
                    cont[w] = cont.get(w, 0) + 1
            if cont:
                w, n = max(cont.items(), key=lambda x: x[1])
                if n >= 0.8 * len(imperfeitas):
                    save(a.work, "generate_parada.json",
                         {"palavra": w, "feitas": i, "total": len(todo)})
                    print(f"  PARADA CEDO: “{w}” faltou em {n} das {i} primeiras "
                          "frases. Ouça e diga se a palavra está lá.")
                    break

    gp = wd(a.work, "generate_problemas.json")
    if not imperfeitas and os.path.exists(gp):
        os.remove(gp)   # rodada limpa apaga o registro antigo, senão a trava
                        # do splice bloqueia para sempre com problema já resolvido
    if imperfeitas:
        save(a.work, "generate_problemas.json", imperfeitas)
        print(f"\n  {len(imperfeitas)} unidade(s) seguem com palavra faltando depois de "
              f"{tries} tentativas — veja generate_problemas.json.")
        print("  Quase sempre é texto que não cabe na duração: encurte a linha em")
        print("  line_overrides, ou fixe a forma falada em 'spoken', e rode plan+generate.")
    if falhas:
        # Sair com erro: antes a etapa terminava "ok" com tudo FALHOU e o
        # splice quebrava depois, sem áudio novo nenhum para emendar.
        sys.exit(f"\n  {falhas} unidade(s) falharam. Rode 'generate' de novo — "
                 "ele só refaz o que falta.")
    print("\nDepois rode: splice")

# ---------------------------------------------------- acabamento de voz (S2S)
#
# Opcional: as frases já regravadas pelo motor local passam por um serviço de
# troca de voz (speech to speech) com um clone do locutor. O S2S mantém as
# palavras e o TEMPO da gravação que entra, então o encaixe medido aqui vale
# igual; o que muda é o timbre e a banda (o motor local corta acima de 12 kHz).
# O vsl.py só prepara e adota os arquivos — quem fala com o serviço é o app.

def _spk_da_unidade(work, u):
    try:
        return open(wd(work, f"gen/u_{u['a']}_{u['b']}.wav.spk"),
                    encoding="utf-8").read().strip() or u["speaker"]
    except Exception:
        return u["speaker"]


def cmd_voz_prep(a):
    """Monta, por locutor, a gravação-fonte do clone (hg/fonte_<voz>.wav) e os
    lotes a converter (hg/lote_<voz>_<k>.wav = frases geradas, em fila, com
    0.7 s de silêncio entre elas; até 270 s por lote). Grava hg/plano.json."""
    units = load(a.work, "units.json"); pre = load(a.work, "preflight.json")
    segs = read_srt(wd(a.work, "transcript.srt"))
    mono, sr = _mono(a.work)
    d = wd(a.work, "hg"); os.makedirs(d, exist_ok=True)
    for f in os.listdir(d):
        if f.startswith("lote_"): os.remove(os.path.join(d, f))
    por_voz = {}
    for u in units:
        p = wd(a.work, f"gen/u_{u['a']}_{u['b']}.wav")
        if not os.path.exists(p) or os.path.exists(p + ".hg"): continue
        por_voz.setdefault(_spk_da_unidade(a.work, u), []).append(u)
    usados = {n for u in units for n in range(u["a"], u["b"] + 1)}
    segvoz = {}
    for g in pre["locutores"]:
        for n in g.get("segments", []): segvoz[n] = g["id"]
    res = {"vozes": [], "lotes": []}
    GAP = 0.7
    for spk, us in por_voz.items():
        cand = [(n, s, e) for n, s, e, t in segs
                if segvoz.get(n, "principal") == spk and e - s >= 1.2]
        fora = [c for c in cand if c[0] not in usados] or cand
        fora.sort(key=lambda c: -(c[2] - c[1]))
        esc = []; tot = 0.0
        for c in fora:
            esc.append(c); tot += c[2] - c[1]
            if tot >= 80: break
        esc.sort(key=lambda c: c[1])
        fonte = None
        if tot >= 12:
            y = np.concatenate([np.concatenate(
                [mono[int(max(0, s - 0.05)*sr):int((e + 0.12)*sr)],
                 np.zeros(int(0.15*sr), np.float32)]) for _, s, e in esc])
            fonte = os.path.join(d, f"fonte_{spk}.wav")
            sf.write(fonte, y, sr, subtype="PCM_16")
        res["vozes"].append({"spk": spk, "fonte": fonte, "segundos": round(tot, 1),
                             "frases": len(us)})
        if not fonte:
            print(f"  voz {spk}: só {tot:.0f} s de fala limpa — pouca para clonar; "
                  f"{len(us)} frase(s) ficam com a voz local")
            continue
        k = 0; itens = []; buf = []; pos = 0; gsr = None
        def fecha():
            nonlocal k, itens, buf, pos
            if not itens: return
            arq = os.path.join(d, f"lote_{spk}_{k}.wav")
            sf.write(arq, np.concatenate(buf), gsr, subtype="PCM_16")
            res["lotes"].append({"spk": spk, "arquivo": arq, "sr": gsr,
                                 "amostras": pos, "itens": itens})
            k += 1; itens = []; buf = []; pos = 0
        for u in us:
            x, s = sf.read(wd(a.work, f"gen/u_{u['a']}_{u['b']}.wav"), dtype="float32")
            if x.ndim > 1: x = x.mean(1)
            if gsr is None: gsr = s
            if s != gsr:
                from math import gcd as _gcd
                from scipy.signal import resample_poly as _rp
                _k = _gcd(int(gsr), int(s))
                x = _rp(x, int(gsr)//_k, int(s)//_k).astype(np.float32)
            if itens and (pos + len(x))/gsr > 270: fecha()
            itens.append({"u": f"u_{u['a']}_{u['b']}", "ini": pos, "n": len(x)})
            buf += [x, np.zeros(int(GAP*gsr), np.float32)]
            pos += len(x) + int(GAP*gsr)
        fecha()
    save(a.work, "hg/plano.json", res)
    total = sum(l["amostras"]/l["sr"] for l in res["lotes"])
    print(f"OK {len(res['lotes'])} lote(s), {total:.0f} s, {len(res['vozes'])} voz(es)")


def cmd_voz_adotar(a):
    """Recorta cada lote convertido (hg/lote_*.conv.wav) de volta nas frases e
    adota a versão convertida no lugar da local — só quando ela passa nas
    mesmas conferências: duração do lote igual, nenhuma palavra faltando e voz
    não menos parecida com o original que a local. O resto fica com a local."""
    plano = load(a.work, "hg/plano.json")
    units = {f"u_{u['a']}_{u['b']}": u for u in load(a.work, "units.json")}
    mono, sr = _mono(a.work)
    lang = getattr(a, "lang", "en")
    ok = 0; mant = []
    for l in plano["lotes"]:
        conv = l["arquivo"][:-4] + ".conv.wav"
        if not os.path.exists(conv):
            mant += [(it["u"], "lote não convertido") for it in l["itens"]]; continue
        y, ysr = sf.read(conv, dtype="float32")
        if y.ndim > 1: y = y.mean(1)
        esperado = l["amostras"]/l["sr"]
        if abs(len(y)/ysr - esperado) > max(0.25, 0.01*esperado):
            mant += [(it["u"], f"lote voltou com {len(y)/ysr:.1f} s (era {esperado:.1f} s)")
                     for it in l["itens"]]
            continue
        f = (len(y)/ysr)/esperado
        for it in l["itens"]:
            u = units.get(it["u"])
            p = wd(a.work, f"gen/{it['u']}.wav")
            if u is None or not os.path.exists(p):
                mant.append((it["u"], "frase não existe mais")); continue
            i0 = int(round(it["ini"]/l["sr"]*f*ysr))
            i1 = int(round((it["ini"] + it["n"])/l["sr"]*f*ysr))
            seg = y[i0:i1].copy()
            xl, sl = sf.read(p, dtype="float32")
            if xl.ndim > 1: xl = xl.mean(1)
            # mesmo volume da versão local (a emenda foi medida com ele)
            rl = float(np.sqrt((xl**2).mean()) + 1e-9); rs = float(np.sqrt((seg**2).mean()) + 1e-9)
            seg = np.clip(seg*(rl/rs), -1.0, 1.0).astype(np.float32)
            tmp = p + ".hg.try.wav"
            sf.write(tmp, seg, ysr, subtype="PCM_16")
            gw = _asr_words(tmp, lang)
            falado = u.get("spoken") or u["text"]
            miss = _missing(falado, " ".join(w for w, _, _ in gw))
            eo = _emb_audio(mono[int(u["start"]*sr):int(u["end"]*sr)], sr)
            s_loc = _cos(_emb_audio(xl, sl), eo); s_hg = _cos(_emb_audio(seg, ysr), eo)
            motivo = ""
            if miss: motivo = f"faltou {miss}"
            elif s_loc is not None and s_hg is not None and s_hg < s_loc - 0.10:
                motivo = f"voz menos parecida ({s_hg:.2f} contra {s_loc:.2f} da local)"
            if motivo:
                os.remove(tmp); mant.append((it["u"], motivo)); continue
            if not os.path.exists(p + ".local.wav"):
                shutil.copyfile(p, p + ".local.wav")
                if os.path.exists(p + ".words.json"):
                    shutil.copyfile(p + ".words.json", p + ".local.words.json")
            os.replace(tmp, p)
            json.dump(gw, open(p + ".words.json", "w"))
            open(p + ".hg", "w").write("1")
            ok += 1
            print(f"  {it['u']} convertida (voz {s_hg if s_hg is not None else 0:.2f}, "
                  f"local {s_loc if s_loc is not None else 0:.2f})", flush=True)
    for nome, motivo in mant:
        print(f"  {nome} fica com a voz local: {motivo}")
    save(a.work, "hg/resultado.json", {"convertidas": ok, "mantidas": mant})
    print(f"OK {ok} convertida(s), {len(mant)} mantida(s)")


def cmd_voz_desfazer(a):
    """Volta todas as frases para a versão do motor local."""
    n = 0
    d = wd(a.work, "gen")
    for f in os.listdir(d) if os.path.isdir(d) else []:
        if not f.endswith(".wav.hg"): continue
        p = os.path.join(d, f[:-3])
        if os.path.exists(p + ".local.wav"):
            os.replace(p + ".local.wav", p)
            if os.path.exists(p + ".local.words.json"):
                os.replace(p + ".local.words.json", p + ".words.json")
            n += 1
        os.remove(p + ".hg")
    print(f"OK {n} frase(s) de volta à voz local")


# ---------------------------------------------------------------- splice

def cmd_splice(a):
    # Trava: generate_problemas.json lista unidades que ficaram com palavra
    # faltando mesmo após as retentativas. Emendar assim entrega áudio com
    # fala comida. Corrija (line_overrides/spoken + plan + generate) — ou
    # apague o arquivo para aceitar conscientemente.
    gp = wd(a.work, "generate_problemas.json")
    if os.path.exists(gp):
        probs = json.load(open(gp))
        print(f"BLOQUEADO: {len(probs)} unidade(s) com palavra faltando (veja "
              "generate_problemas.json).")
        for p in probs[:6]:
            print(f"  {p['u']}: faltou {p['faltou']} | {p['texto'][:60]}")
        sys.exit("Encurte a linha em line_overrides ou fixe a forma falada em "
                 "'spoken', rode plan+generate de novo. Para aceitar assim "
                 "mesmo, apague generate_problemas.json.")
    if not os.path.exists(wd(a.work, "words_all.json")):
        sys.exit("Rode 'refine' antes do splice (gera words_all.json).")
    from numpy.lib.stride_tricks import sliding_window_view
    from scipy.signal import resample_poly

    units = load(a.work, "units.json")
    if units and not any(os.path.exists(wd(a.work, f"gen/u_{u['a']}_{u['b']}.wav"))
                         for u in units):
        sys.exit("Nenhuma frase regravada em gen/ — rode 'generate' de novo antes "
                 "do splice.")
    A, SR = sf.read(wd(a.work, "original.wav")); A = A.astype(np.float32)
    stereo = A.ndim > 1
    out = A.copy()

    # Fluxo do arquivo MIXADO. O master é a fonte da verdade e continua intacto
    # fora das janelas trocadas — música, efeitos e detalhe, sem passar por
    # separação nenhuma. Somar stems separados de volta degradaria o arquivo
    # inteiro, inclusive os trechos que nunca precisaram ser tocados.
    #
    # Os stems servem a dois usos pontuais: preencher o fundo DENTRO das
    # janelas, e decidir onde há silêncio de VOZ — no mix a música nunca
    # silencia, então medir energia nele escolheria bordas erradas.
    MIX = os.path.exists(wd(a.work, "bg.wav")) and os.path.exists(wd(a.work, "voice.wav"))
    if MIX:
        BG, _ = sf.read(wd(a.work, "bg.wav")); BG = BG.astype(np.float32)
        VOICE, _ = sf.read(wd(a.work, "voice.wav")); VOICE = VOICE.astype(np.float32)
        n = min(len(BG), len(VOICE), len(A))
        BG, VOICE = BG[:n], VOICE[:n]
        mono = VOICE.mean(1) if VOICE.ndim > 1 else VOICE
        print("  fluxo: arquivo mixado — master preservado fora das janelas")
    else:
        BG = VOICE = None
        mono = A.mean(1) if stereo else A

    # room tone sintetizado do espectro real do próprio arquivo: o TTS sai limpo
    # demais e sem isso cada emenda abre um buraco de silêncio audível.
    N = 2048; nf = (len(mono)-N)//N
    fr = np.lib.stride_tricks.as_strided(mono, (nf, N),
                                         (mono.strides[0]*N, mono.strides[0])).copy()
    lv = 20*np.log10(np.sqrt((fr**2).mean(1)) + 1e-12)
    sel = fr[(lv > -70) & (lv < np.percentile(lv[lv > -70], 2))]
    mag = np.abs(np.fft.rfft(sel*np.hanning(N), axis=1)).mean(0)
    floor = float(np.median(lv[(lv > -70) & (lv < np.percentile(lv[lv > -70], 5))]))
    rng = np.random.default_rng(7)
    def make_tone(n):
        o = np.zeros(n+N); win = np.hanning(N)
        for i in range(0, n, N//2):
            ph = rng.uniform(0, 2*np.pi, len(mag)); ph[0] = 0
            o[i:i+N] += np.fft.irfft(mag*np.exp(1j*ph), N)*win
        o = o[:n]
        return (o/(np.sqrt((o**2).mean())+1e-12)*10**(floor/20)).astype(np.float32)
    TONE = make_tone(int(20*SR))
    bed = lambda n: np.tile(TONE, int(np.ceil(n/len(TONE))))[:n].copy()

    def limiter(x, ceil_db=-1.4, look=0.005, rel=0.06):
        """O modelo normaliza a saída para pico ~0 dB. Casar o volume com o
        original exige ganho, e sem limiter isso satura na maioria dos trechos."""
        ceil = 10**(ceil_db/20); n = len(x)
        if n < 64: return np.clip(x, -ceil, ceil)
        L = max(1, int(look*SR)); R = max(1, int(rel*SR))
        rmax = sliding_window_view(np.pad(np.abs(x), (L, L), mode="edge"), 2*L+1).max(1)[:n]
        need = np.minimum(1.0, ceil/np.maximum(rmax, 1e-12))
        rmin = sliding_window_view(np.pad(need, (R, 0), mode="edge"), R+1).min(1)[:n]
        k = np.hanning(min(R, n) | 1); k /= k.sum()
        return x*np.minimum(np.convolve(rmin, k, mode="same"), need)

    def hf_shelf(g, max_db=6.0, lo=6000.0, hi=11000.0, end=11800.0):
        """O modelo só gera até 12 kHz, então os trechos novos saem mais escuros
        nos sibilantes. Realce limitado: acima de ~11.8 kHz não há o que realçar,
        e um boost grande só amplificaria ruído do vocoder."""
        n = len(g)
        if n < 1024: return g
        F = np.fft.rfft(g); f = np.fft.rfftfreq(n, 1/SR)
        gain = np.zeros_like(f)
        m = (f >= lo) & (f < hi); gain[m] = max_db*(f[m]-lo)/(hi-lo)
        m2 = (f >= hi) & (f < end); gain[m2] = max_db*(1-(f[m2]-hi)/(end-hi))
        return np.fft.irfft(F*10**(gain/20), n).astype(np.float32)

    H = int(0.012*SR)
    def energy_db(p):
        p = max(0, min(p, len(mono)-H))
        return 20*np.log10(np.sqrt((mono[p:p+H]**2).mean()) + 1e-12)

    def choose_edges(s, e, Lg, spk, win=0.22, step=0.003):
        """Esticar até ~3% é inaudível; sobrepor palavras no crossfade não é.
        Então o esticamento vira a RESTRIÇÃO e o silêncio na borda vira o
        OBJETIVO. O contrário disso produz eco no fim das frases."""
        c0, c1 = int(s*SR), int(e*SR); w = int(win*SR); st = int(step*SR)
        # As bordas têm de cair dentro do arquivo. Uma unidade que começa em
        # 0.0s (VSL que abre falando) geraria índice negativo, e A[i0:i1] com
        # i0 negativo é fatia VAZIA, não fatia do começo.
        NN = len(mono)
        offs = list(range(-w, w+1, st))
        offs0 = [o for o in offs if 0 <= c0+o < NN] or [0]
        offs1 = [o for o in offs if 0 < c1+o <= NN] or [0]
        e0 = {o: energy_db(c0+o)-spk for o in offs0}
        e1 = {o: energy_db(c1+o)-spk for o in offs1}
        for cap in (0.03, 0.045, 0.06, 0.09, 0.15):
            best = None
            for o0 in offs0:
                for o1 in offs1:
                    L = (c1+o1)-(c0+o0)
                    if L < int(0.25*SR) or abs(L/Lg-1.0) > cap: continue
                    score = (max(e0[o0], e1[o1]), e0[o0]+e1[o1], abs(L/Lg-1.0))
                    if best is None or score < best[0]: best = (score, c0+o0, c1+o1)
            if best: return best[1], best[2]
        return max(0, c0), min(NN, c1)

    def silence_run(p, spk, maxms=40):
        lim = spk-22; k = 0; st = int(0.002*SR)
        while k < int(maxms/1000*SR):
            if energy_db(p+k) > lim or energy_db(p-k) > lim: break
            k += st
        return k

    def trim(g, thr=-50, pad_s=0.015):
        m = np.abs(g) > 10**(thr/20)
        if not m.any(): return g
        i = np.argmax(m); j = len(m)-np.argmax(m[::-1]); pad = int(pad_s*SR)
        return g[max(0, i-pad):min(len(g), j+pad)]

    def fit(g, L):
        if len(g) == 0: return np.zeros(L, dtype=np.float32), 1.0
        ratio = L/len(g)
        if abs(ratio-1) > 0.002:
            g = backends.time_stretch(g, ratio, SR, tmpdir=a.work)
        if len(g) > L: g = g[:L]
        elif len(g) < L: g = np.concatenate([g, np.zeros(L-len(g), dtype=np.float32)])
        return g, ratio

    WORDS_ALL = None
    if os.path.exists(wd(a.work, "words_all.json")):
        WORDS_ALL = [tuple(x) for x in load(a.work, "words_all.json")]
    SEGS_OLD = {n: t for n, _, _, t in read_srt(wd(a.work, "transcript.srt"))}

    def orig_words(u, i0, i1):
        """Palavras do ORIGINAL na janela, com tempo. Base das âncoras."""
        cache = wd(a.work, "orig_words"); os.makedirs(cache, exist_ok=True)
        cp = os.path.join(cache, f"u_{u['a']}_{u['b']}.json")
        if os.path.exists(cp):
            return [tuple(x) for x in json.load(open(cp))]
        src = VOICE if MIX else A            # a voz isolada alinha melhor
        seg = src[i0:i1]
        tmp = cp + ".wav"
        sf.write(tmp, seg, SR, subtype="PCM_16")
        try:
            w = [(t, s0, s1) for t, s0, s1 in _asr_words(tmp, getattr(a, "lang", "en"))]
        finally:
            if os.path.exists(tmp): os.remove(tmp)
        json.dump(w, open(cp, "w"))
        return w

    stats = []
    for u in units:
        p = wd(a.work, f"gen/u_{u['a']}_{u['b']}.wav")
        if not os.path.exists(p):
            print(f"  falta gen/u_{u['a']}_{u['b']}.wav — pulando"); continue
        g24, gsr = sf.read(p)
        if g24.ndim > 1: g24 = g24.mean(1)
        if gsr == SR:
            g = g24.astype(np.float32)
        else:
            from math import gcd as _gcd
            _k = _gcd(int(SR), int(gsr))
            g = resample_poly(g24.astype(np.float32), int(SR)//_k, int(gsr)//_k).astype(np.float32)
            if gsr < SR and os.environ.get("VSL_AGUDOS", "1") != "0":
                g = _repor_agudos(g, SR, mono[int(u["start"]*SR):int(u["end"]*SR)], gsr/2)
        # O F5 preenche duração sobrando com BALBUCIO — ruído vocal acima do
        # limiar do trim(). Auditado: um jato de 135 ms a -7 dB depois da
        # última palavra, ouvido como sílaba fantasma ("and") ou como trecho
        # "bugado". O corte certo é nos limites das palavras transcritas do
        # próprio gen, com folga curta para o ataque e o decaimento.
        gwords = None
        wp0 = p + ".words.json"
        if os.path.exists(wp0):
            try:
                graw = [tuple(x) for x in json.load(open(wp0))]
                if graw:
                    off = max(0.0, graw[0][1] - 0.08)
                    end = min(len(g)/SR, graw[-1][2] + 0.12)
                    # O ASR marca o fim da última palavra cedo (decaimento,
                    # "-er", "-s" final): cortar ali deixava a voz a -5..-14 dB
                    # do pico e soava como corte seco no fim da frase. Estende
                    # até a voz cair 40 dB abaixo do pico, + 60 ms de folga.
                    H10e = int(0.01*SR); nfe = len(g)//H10e
                    if nfe > 10:
                        efe = 20*np.log10(np.abs(g[:nfe*H10e]).reshape(nfe, H10e).max(1) + 1e-9)
                        act = np.where(efe > efe.max() - 40)[0]
                        if len(act):
                            end = min(len(g)/SR, max(end, (act[-1]+1)*0.01 + 0.06))
                    if end - off >= 0.15:
                        g = g[int(off*SR):int(end*SR)]
                        gwords = [(w, a-off, b-off) for w, a, b in graw]
            except Exception:
                gwords = None
        if gwords is None:
            g = trim(g)
        else:
            # O ASR dá a 1ª palavra começando em 0.00 mesmo quando o gen abre
            # com 300+ ms de silêncio (o F5 acolchoado começa calado): o corte
            # acima não tirava nada, a fala nova entrava 0.3-0.4 s atrasada e
            # espremida no resto da janela — 30 de 76 unidades com o começo
            # 8-29 dB abaixo do original no mesmo ponto. Corta pelo onset real.
            H10 = int(0.01*SR)
            nfr = len(g)//H10
            if nfr > 10:
                ef = 20*np.log10(np.abs(g[:nfr*H10]).reshape(nfr, H10).max(1) + 1e-9)
                on = int(np.argmax(ef > ef.max() - 35))
                cut = max(0, on*H10 - int(0.03*SR))
                if cut > int(0.05*SR):
                    g = g[cut:]
                    gwords = [(w, max(0.0, a - cut/SR), max(0.0, b - cut/SR))
                              for w, a, b in gwords]
        g = hf_shelf(g)
        # Gen que acaba com a última sílaba ainda sustentada (o F5 manteve o "n"
        # de "soon" até o fim do arquivo mesmo com 50% de folga): decaimento
        # natural de 120 ms na própria fala, em vez de corte.
        if len(g) > int(0.4*SR):
            H10t = int(0.01*SR); nt = len(g)//H10t
            et = 20*np.log10(np.sqrt((g[:nt*H10t].reshape(nt, H10t)**2).mean(1)) + 1e-9)
            if float(et[-3:].max()) > float(et.max()) - 28:
                ft = int(0.12*SR)
                g = g.copy(); g[-ft:] *= np.linspace(1, 0, ft, dtype=np.float32)**1.6
        om = mono[int(u["start"]*SR):int(u["end"]*SR)]
        spk = speech_db(om) or -20.0
        old_text = " ".join(SEGS_OLD.get(k, "") for k in range(u["a"], u["b"]+1))
        # words_all é o caminho primário. As bordas por transcrição local
        # (_edges_local) foram testadas como primárias e AUMENTARAM o dano:
        # variantes de marca ("GL Patch" ouvido como "G. Elpach") quebram o
        # casamento e a janela encolhe deixando a marca antiga audível, e a
        # frase parcial descartada pelo whisper na borda do recorte cria
        # vizinhos invisíveis. Ficam como instrumento de diagnóstico manual.
        loc = None
        ow_local = None; eb = None; fonte = "local"
        if loc:
            i0, i1, w_head, w_tail, cont0, cont1, tight0, tight1, ow_local = loc
        else:
            eb = _edges_by_words(u, WORDS_ALL, mono, SR)
            fonte = "words_all" if eb else "energia"
            if eb:
                i0, i1, w_head, w_tail, cont0, cont1, tight0, tight1 = eb
            else:
                i0, i1 = choose_edges(u["start"], u["end"], len(g), spk)
                w_head = w_tail = None
                cont0 = cont1 = tight0 = tight1 = False
        # A janela não pode passar do fim do arquivo. Na última unidade de um
        # áudio que acaba junto com a fala, a borda pedia até 0.4 s adiante da
        # última palavra e as fatias de master/voz/fundo voltavam mais curtas
        # que a fala gerada — o crossfade estourava por shapes diferentes.
        # Clampar aqui cobre as três fontes de borda de uma vez.
        i0 = max(0, min(i0, len(A)))
        i1 = max(i0, min(i1, len(A)))
        # Borda inicial caindo com a voz ORIGINAL ainda soando (cauda da palavra
        # anterior, "could…"/"man…", ou o ataque da 1ª palavra, "Be-cause"): o
        # ASR erra os tempos e a janela decepava a voz a -5..-20 dB — corte seco
        # ouvido no começo da troca. Move i0 para o ponto quieto mais próximo
        # (até 0.3 s antes ou 0.45 s depois) e ajusta o head junto.
        H10q = int(0.01*SR)
        lvq = lambda p: 20*np.log10(np.sqrt((mono[p:p+H10q]**2).mean()) + 1e-12)
        limq = spk - 34
        # O ponto novo tem de ficar no VÃO entre a última palavra original que
        # fica e a primeira substituída: andar para trás comia a palavra
        # anterior ("desired AND remained" -> "desired, remained"; "A GREAT
        # option" -> "option") e andar para frente deixava o ataque da palavra
        # velha tocar antes da nova ("gift gift", "erect- erections").
        lo_q, hi_q = 0, len(mono)
        if WORDS_ALL:
            _ws = [w for w in WORDS_ALL if (min(w[2], u["end"]) - max(w[1], u["start"])) > 0.5*(w[2]-w[1])]
            if _ws:
                _j = WORDS_ALL.index(_ws[0])
                hi_q = int((_ws[0][1] + 0.04)*SR)
                if _j > 0: lo_q = int((WORDS_ALL[_j-1][2] - 0.03)*SR)
        if 0 <= i0 < len(mono) - H10q and lvq(i0) > limq:
            novo = None; best = (lvq(i0), i0)
            for d in range(H10q, int(0.45*SR), H10q//2):
                for p in ((i0 - d) if d <= 0.3*SR else -1, i0 + d):
                    if not (lo_q <= p <= hi_q): continue
                    if 0 <= p < min(i1 - int(0.3*SR), len(mono) - H10q):
                        v = lvq(p)
                        if v < best[0]: best = (v, p)
                        if v <= limq:
                            novo = p; break
                if novo is not None: break
            # sem ponto abaixo do limite: o mais quieto do intervalo, se ganhar
            # pelo menos 12 dB sobre a borda original
            if novo is None and best[0] <= lvq(i0) - 12:
                novo = best[1]
            if novo is not None:
                if w_head is not None:
                    w_head = max(0, w_head + (i0 - novo))
                i0 = novo
        L = i1-i0

        # Encaixe com âncoras: as palavras que não mudaram voltam para o
        # instante em que estavam. Sem isso o miolo da unidade escorrega.
        anch = []
        if gwords:
            try:
                # orig_words() transcreve o RECORTE da janela: os tempos já
                # são relativos a i0. Subtrair i0 de novo mandava toda âncora
                # para ~-35s e o mapa inteiro caía no clamp — o começo da
                # unidade saía comprimido a 0.78x (ouvido como sílaba fantasma)
                # e o fim esticado para compensar.
                ow = ([(t, a - i0/SR, b - i0/SR) for t, a, b in ow_local]
                      if ow_local else orig_words(u, i0, i1))
                anch = _anchors(ow, gwords)
            except Exception:
                anch = []
        stretch = lambda x, r: (x if abs(r-1) <= 0.002 else
                                backends.time_stretch(x, r, SR, tmpdir=a.work))
        ratio = L/max(len(g), 1)
        # silêncio nas pontas da janela original, medido na VOZ
        if w_head is not None:
            head, tail = min(w_head, L//3), min(w_tail, L//3)
        else:
            lim = spk - 20
            H12 = int(0.012*SR)
            eg = lambda p: 20*np.log10(np.sqrt((mono[max(0, p):max(0, p)+H12]**2).mean()) + 1e-12)
            head = 0
            while head < L//3 and eg(i0+head) < lim: head += H12
            tail = 0
            while tail < L//3 and eg(i1-tail-H12) < lim: tail += H12
        g = _warp(g, SR, anch, L, stretch, head=head, tail=tail, gwords=gwords)

        # nível: casar com a VOZ, nunca com o mix (que traz a música junto)
        lvlsrc = mono
        d, dg = speech_db(lvlsrc[i0:i1]), speech_db(g)
        if d is not None and dg is not None: g = g*(10**((d-dg)/20))
        if not MIX:
            g = g + bed(L)*0.9               # sem stems, o fundo é sintetizado

        xf0 = int(np.clip(silence_run(i0, spk)*0.6, int(0.003*SR), int(0.015*SR)))
        xf1 = int(np.clip(silence_run(i1, spk)*0.6, int(0.003*SR), int(0.015*SR)))
        if MIX:
            # o fundo real é contínuo e está em fase com o master (mesmo
            # timing), então a borda aguenta um crossfade maior sem flanging.
            # Borda que caiu em fala contínua (sem vão entre as palavras)
            # precisa de mais: 30 ms espalham a transição pelos formantes.
            xf0 = max(xf0, int(0.030*SR) if cont0 else int(0.020*SR))
            xf1 = max(xf1, int(0.030*SR) if cont1 else int(0.020*SR))
            # borda colada na palavra original: fade mínimo, para o ataque ou
            # a cauda da palavra velha não vazarem para dentro da mistura
            if tight0: xf0 = int(0.008*SR)
            if tight1: xf1 = int(0.008*SR)
        # Borda caindo com a voz ORIGINAL ainda audível (cauda/ataque de palavra
        # vizinha): fade de 3-15 ms soava como corte seco. 40 ms dissolvem a
        # cauda sem engolir sílaba (a fala nova começa/termina em silêncio).
        H10b = int(0.01*SR)
        lvb = lambda p: 20*np.log10(np.sqrt((mono[max(0, p):max(0, p)+H10b]**2).mean()) + 1e-12)
        if lvb(i0) > spk - 35: xf0 = max(xf0, int(0.040*SR))
        if lvb(i1 - H10b) > spk - 35: xf1 = max(xf1, int(0.040*SR))
        for ch in (range(A.shape[1]) if stereo else [None]):
            oc = A[i0:i1, ch] if ch is not None else A[i0:i1]
            if MIX:
                vc = VOICE[i0:i1, ch] if ch is not None else VOICE[i0:i1]
                bc = BG[i0:i1, ch] if ch is not None else BG[i0:i1]
                dc, gd = speech_db(vc), speech_db(g)
                gc = g*(10**((dc-gd)/20)) if (dc is not None and gd is not None) else g.copy()
                gc = gc + bc                 # fundo original daquela janela
            else:
                gc = g.copy()
                dc, gd = speech_db(oc), speech_db(g)
                if dc is not None and gd is not None: gc = g*(10**((dc-gd)/20))
            gc = limiter(gc, ceil_db=20*np.log10(max(float(np.abs(oc).max()), 0.5)))
            if L > 2*(xf0+xf1):
                w0 = np.linspace(0, 1, xf0, dtype=np.float32)
                w1 = np.linspace(0, 1, xf1, dtype=np.float32)
                gc[:xf0] = oc[:xf0]*(1-w0) + gc[:xf0]*w0
                gc[-xf1:] = gc[-xf1:]*(1-w1) + oc[-xf1:]*w1
            if ch is not None: out[i0:i1, ch] = gc
            else: out[i0:i1] = gc
        _vt = sum(n for _, n in _WARP_ULT) or 1
        stats.append({"a": u["a"], "b": u["b"], "ratio": float(ratio),
                      "vel_min": round(min([r for r, _ in _WARP_ULT] or [1.0]), 3),
                      "vel_max": round(max([r for r, _ in _WARP_ULT] or [1.0]), 3),
                      "fora10": round(sum(n for r, n in _WARP_ULT if abs(r-1) > 0.10)/_vt, 3),
                      "ancoras": len(anch), "i0": i0/SR, "i1": i1/SR,
                      "bordas": fonte,
                      "xf0_ms": xf0/SR*1000, "xf1_ms": xf1/SR*1000})

    out = np.clip(out, -1, 1)
    save(a.work, "splice_stats.json", stats)

    meta = load(a.work, "source.json")
    if MIX:
        # nada a remixar: as janelas já saíram com o fundo delas e o resto do
        # arquivo é o master original, amostra por amostra
        dest = wd(a.work, "saida.wav")
        sf.write(dest, out, SR, subtype="PCM_16")
        same = int((np.abs(out - A) < 1e-6).all(axis=1).sum() if stereo
                   else (np.abs(out - A) < 1e-6).sum())
        print(f"  duração : {len(out)/SR:.4f}s  (original {len(A)/SR:.4f}s)")
        print(f"  amostras: {'IDENTICO' if len(out) == len(A) else 'DIFERENTE'}")
        print(f"  master preservado bit a bit: {same/len(A)*100:.2f}%")
        print(f"  pico: {20*np.log10(max(float(np.abs(out).max()),1e-9)):+.2f} dB "
              f"(original {20*np.log10(max(float(np.abs(A).max()),1e-9)):+.2f} dB)")
        save(a.work, "splice_stats.json", stats)
        anc = [x["ancoras"] for x in stats]
        if anc:
            print(f"  âncoras por unidade: mediana {int(np.median(anc))}, "
                  f"mínimo {min(anc)}")
        print(f"\n  -> work/saida.wav")
        print("Depois rode: verify")
        return

    voz_only = wd(a.work, "saida_voz.wav")
    sf.write(voz_only, out, SR, subtype="PCM_16")
    dest = wd(a.work, "saida.wav")
    remix = None
    if meta.get("music") and os.path.exists(wd(a.work, "music.wav")):
        mus, _ = sf.read(wd(a.work, "music.wav")); mus = mus.astype(np.float32)
        if mus.ndim != out.ndim:
            mus = mus.mean(1) if mus.ndim > out.ndim else np.column_stack([mus]*out.shape[1])
        n = min(len(mus), len(out))
        mix = out[:n] + mus[:n]
        # Se a soma estourar, reduzir tudo por igual preserva a mixagem e o
        # timing; comprimir só os picos mudaria a dinâmica já aprovada.
        pk = float(np.abs(mix).max()); gain = 1.0
        if pk > 0.999:
            gain = 0.999/pk; mix = mix*gain
        sf.write(dest, mix, SR, subtype="PCM_16")
        remix = (os.path.basename(meta["music"]), pk, gain, mix)
    else:
        shutil.copyfile(voz_only, dest)

    r = np.array([abs(s["ratio"]-1) for s in stats])*100
    same = (out == A).all(axis=1).sum() if stereo else (out == A).sum()
    print(f"  duração : {len(out)/SR:.4f}s  (original {len(A)/SR:.4f}s)")
    print(f"  amostras: {'IDENTICO' if len(out)==len(A) else 'DIFERE'}")
    print(f"  intacto bit a bit: {same/len(A)*100:.2f}%")
    if len(r):
        print(f"  esticamento: média {r.mean():.2f}%  máx {r.max():.2f}%")
    print(f"  pico da voz: {20*np.log10(np.abs(out).max()):.2f} dB "
          f"(stem original {20*np.log10(np.abs(A).max()):.2f} dB)")
    if remix:
        name, pk, gain, mix = remix
        print(f"\n  música remixada: {name}")
        if gain < 1.0:
            print(f"  a soma estourava em {20*np.log10(pk):+.2f} dB — apliquei "
                  f"{20*np.log10(gain):.2f} dB no conjunto para caber")
        print(f"  pico final: {20*np.log10(np.abs(mix).max()):.2f} dB")
        print(f"\n  -> {dest}          (voz + música, para a edição)")
        print(f"  -> {voz_only}      (só a voz, se quiser mixar você mesmo)")
    else:
        print(f"\n  -> {dest}")
    print("Depois rode: verify")

# ---------------------------------------------------------------- verify

def cmd_verify(a):
    import difflib
    # Com música remixada, transcrever a mistura gera falsos erros. A conferência
    # do texto é sobre a locução, então ela roda no stem de voz.
    vo = wd(a.work, "saida_voz.wav")
    src = vo if os.path.exists(vo) else wd(a.work, "saida.wav")
    m16 = wd(a.work, "_verify.wav")
    run(["ffmpeg", "-v", "error", "-y", "-i", src, "-ar", "16000", "-ac", "1", m16])
    print("transcrevendo o resultado para conferir...")
    try:
        backends.transcribe(m16, a.lang, wd(a.work, "verify"))
    except Exception as e:
        sys.exit(str(e))

    norm = lambda p: re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ",
                    _fold(open(p, encoding="utf-8").read()))).split()
    want = norm(wd(a.work, "script_final.txt")); got = norm(wd(a.work, "verify.txt"))
    sm = difflib.SequenceMatcher(None, want, got, autojunk=False)

    A, SR = sf.read(wd(a.work, "original.wav")); A = A.astype(np.float32)
    Y, _ = sf.read(vo if os.path.exists(vo) else wd(a.work, "saida.wav"))
    Y = Y.astype(np.float32)
    Am = A.mean(1) if A.ndim > 1 else A
    Ym = Y.mean(1) if Y.ndim > 1 else Y

    miss = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "delete" or (tag == "replace" and (i2-i1)-(j2-j1) >= 2):
            miss.append((" ".join(want[i1:i2]), " ".join(got[j1:j2])))

    # --- auditorias embutidas (sem ASR extra: reúsam verify.srt e words_all) ---
    duplas = []; vozes = []
    conf_n = 0; conf_ruins = []
    st_path = wd(a.work, "splice_stats.json")
    wa_path = wd(a.work, "words_all.json")
    if os.path.exists(st_path) and os.path.exists(wa_path):
        from collections import Counter
        stats = load(a.work, "splice_stats.json")
        wall = [tuple(x) for x in load(a.work, "words_all.json")]
        vsrt = read_srt(wd(a.work, "verify.srt"))
        vtok = []
        for _, s0, e0, t0 in vsrt:
            ws = _TOK(t0)
            for k, w0 in enumerate(ws):
                vtok.append((w0, s0 + (e0-s0)*k/max(len(ws), 1)))
        PAR = ("the","a","and","of","to","in","is","it","you","your")
        import difflib as _dl2
        try:
            _un = {(u["a"], u["b"]): u for u in load(a.work, "units.json")}
        except Exception:
            _un = {}
        _novos = set()
        try:
            _sw = load(a.work, "swaps.json")
            for _t in [t.get("replace", "") for t in _sw.get("terms", [])] \
                    + list((_sw.get("spoken") or {}).values()):
                _novos |= {_som(w) for w in _TOK(_t)}
        except Exception:
            pass
        for x in stats:
            u = _un.get((x.get("a"), x.get("b")))
            sus = []
            # (1) Conta exata, sem ASR: o que a emenda substituiu é o áudio
            # ORIGINAL entre i0 e i1. Se o texto original da frase tem palavra
            # que NÃO está nesse trecho (está antes/depois, fora da janela), a
            # regravação a diz de novo e ela fica DUAS vezes; se o trecho tem
            # palavra que o texto não tem, ela some. Pega o caso real
            # ("erections" antes da janela + "erections" regravado), que a
            # conferência por ASR não acusa porque o transcritor engole a
            # repetição ao ouvir.
            if u and u.get("orig"):
                dentro = [t for w, a0, b0 in wall
                          if x["i0"] - 0.03 <= (a0 + b0)/2 <= x["i1"] + 0.03 for t in _TOK(w)]
                texto = _TOK(u["orig"])
                for tag, i1_, i2_, j1_, j2_ in _dl2.SequenceMatcher(
                        None, texto, dentro, autojunk=False).get_opcodes():
                    if tag == "delete" and (i1_ == 0 or i2_ == len(texto)):
                        sus.append("fora da janela: " + " ".join(texto[i1_:i2_]))
            # (2) Repetição DENTRO do que foi regravado (o motor de voz
            # gaguejou): bigrama 2+ vezes na saída e mais vezes do que no texto
            # esperado ali. O esperado leva 2.5 s de vizinhança original de
            # cada lado, porque os tempos do verify.srt são interpolados por
            # segmento e uma palavra vizinha "escorrega" para dentro da janela
            # — comparar com a janela seca dava 3-4 alarmes falsos por VSL.
            lo, hi = x["i0"] - 0.3, x["i1"] + 0.3
            ot = _numwords([w for w, t0 in vtok if lo <= t0 <= hi])
            antes = [t for w, a0, b0 in wall if x["i0"] - 2.5 <= a0 < x["i0"] for t in _TOK(w)]
            depois = [t for w, a0, b0 in wall if x["i1"] < a0 <= x["i1"] + 2.5 for t in _TOK(w)]
            meio = (_TOK(u.get("spoken") or u["text"]) + _TOK(u["text"])) if u else \
                   [t for w, a0, b0 in wall if x["i0"] <= a0 <= x["i1"] for t in _TOK(w)]
            gt = _numwords(antes + meio + depois)
            bo, bg = Counter(zip(ot, ot[1:])), Counter(zip(gt, gt[1:]))
            # o nome NOVO aparece em frases vizinhas (que não estão no esperado,
            # feito do original) e o transcritor o escreve pelo som ("gel"):
            # bigrama só de palavras do termo novo não é repetição
            # Só com VSL_AUDIT_BIGRAMA=1: o verify.srt vem de uma leitura do
            # arquivo INTEIRO, que muda a cada passada e às vezes repete uma
            # linha sozinha — alarme falso de repetição. A conferência frase a
            # frase (abaixo) cobre o mesmo caso com uma leitura só do trecho.
            if os.environ.get("VSL_AUDIT_BIGRAMA") == "1":
                sus += [" ".join(bgm) for bgm, n in bo.items() if n >= 2 and n > bg.get(bgm, 0)
                        and not all(w in PAR for w in bgm)
                        and not all(_som(w) in _novos for w in bgm)]
            if sus:
                duplas.append((x["i0"], sus[:3]))
        # Conferência FRASE A FRASE do áudio final: recorta cada janela trocada
        # (com 1 s de vizinhança), transcreve só aquele trecho e compara com o
        # texto que devia estar ali. A "similaridade" do arquivo inteiro varia
        # de uma leitura para outra (96.7% e 87.1% no MESMO tipo de saída,
        # com "omissões" em trechos que nem foram tocados) — esta não.
        for x in stats:
            u = _un.get((x.get("a"), x.get("b")))
            if not u: continue
            c0 = max(0, int((x["i0"] - 1.0)*SR)); c1 = min(len(Ym), int((x["i1"] + 1.0)*SR))
            tmpc = wd(a.work, "_conf.wav")
            try:
                sf.write(tmpc, Ym[c0:c1], SR)
                gwc = _asr_words(tmpc, getattr(a, "lang", "en"))
            except Exception:
                continue
            finally:
                if os.path.exists(tmpc): os.remove(tmpc)
            t_ini = x["i0"] - c0/SR - 0.12; t_fim = x["i1"] - c0/SR + 0.12
            dentro = [w for w, s0, e0 in gwc if t_ini <= (s0 + e0)/2 <= t_fim]
            falado = u.get("spoken") or u["text"]
            tudo = " ".join(w for w, _, _ in gwc)
            # falta: palavra do texto que não está nem na janela nem na vizinhança
            falta = [w for w in _missing(falado, " ".join(dentro))
                     if w in _missing(falado, tudo)]
            # sobra: palavra no MIOLO da janela que o texto não tem (as duas
            # das pontas podem ser a vizinha original, cortada pela margem)
            sobra = _missing(" ".join(dentro[1:-1]), falado) if len(dentro) > 4 else []
            conf_n += 1
            if falta or sobra:
                conf_ruins.append((x["i0"], falta, sobra))
        # identidade de voz janela a janela: saída vs voz ORIGINAL no mesmo ponto
        vsrc = wd(a.work, "voice.wav")
        Vm = Ym
        if os.path.exists(vsrc):
            V0, _ = sf.read(vsrc); Vm = (V0.mean(1) if V0.ndim > 1 else V0).astype(np.float32)
        for x in stats:
            i0s, i1s = int(x["i0"]*SR), int(x["i1"]*SR)
            sim = _cos(_emb_audio(Ym[i0s:i1s], SR), _emb_audio(Vm[i0s:i1s], SR))
            # medindo na SAÍDA mixada (música junto), voz certa dá >=0.73 e
            # errada 0.57-0.61 — limiar 0.70 evita alarme falso por ruído
            if sim is not None and sim < 0.70:
                vozes.append((x["i0"], x["i1"], round(sim, 2)))

    if duplas:
        print(f"  POSSÍVEL FRASE DOBRADA em {len(duplas)} janela(s) — confira ouvindo:")
        for t0, bs in duplas[:8]:
            print(f"    {t0:8.1f}s  {bs}")
    if vozes:
        print(f"  VOZ SUSPEITA em {len(vozes)} janela(s) (identidade < 0.70 vs original):")
        for t0, t1, sim in vozes[:8]:
            print(f"    {t0:8.1f}-{t1:.1f}s  sim {sim}")
    if not duplas and not vozes and os.path.exists(st_path):
        print("  auditorias embutidas: sem frase dobrada, vozes ok em todas as janelas")
    if conf_n:
        print(f"  frases conferidas uma a uma: {conf_n - len(conf_ruins)} de {conf_n}")
        for t0, falta, sobra in conf_ruins[:10]:
            print(f"    {t0:8.1f}s  falta {falta}  sobra {sobra}")

    lines = ["# Verificação\n",
             f"- similaridade com o roteiro: **{sm.ratio()*100:.2f}%**",
             f"- duração: {'idêntica' if len(Y)==len(A) else 'DIFERE'}",
             f"- amostras intactas: {((Ym==Am).sum()/len(Am)*100):.2f}%\n"]
    if conf_n:
        lines.insert(1, f"- frases trocadas conferidas uma a uma: "
                        f"**{conf_n - len(conf_ruins)} de {conf_n}**")
        for t0, falta, sobra in conf_ruins:
            lines.insert(2, f"  - {t0:.1f}s: falta {falta}, sobra {sobra}")
    if miss:
        lines.append("## Divergências\n")
        lines.append("Se a região é bit a bit idêntica ao original, é variação do")
        lines.append("transcritor e não defeito — a coluna abaixo diz qual é o caso.\n")
        for w_, g_ in miss:
            lines.append(f"- falta `{w_[:80]}` — áudio diz `{g_[:50]}`")
    else:
        lines.append("Nenhuma omissão. ")
    open(wd(a.work, "verify_report.md"), "w", encoding="utf-8").write("\n".join(lines))

    print(f"  similaridade: {sm.ratio()*100:.2f}%")
    print(f"  duração: {'idêntica' if len(Y)==len(A) else 'DIFERE'}")
    print(f"  omissões: {len(miss) if miss else 'nenhuma'}")
    for w_, g_ in miss[:8]:
        print(f"    falta '{w_[:60]}' -> '{g_[:40]}'")
    print("\nLeia verify_report.md. Depois rode: srt")

# ---------------------------------------------------------------- srt

def cmd_srt(a):
    """SRT com os tempos do áudio FINAL e o texto do roteiro revisado.
    Os tempos vêm da transcrição do resultado (pegam o deslocamento interno
    dos trechos regravados); o texto vem do roteiro, que é a fonte da verdade."""
    import difflib
    vp = wd(a.work, "verify.srt")
    if not os.path.exists(vp):
        sys.exit("Rode 'verify' antes — ele produz a transcrição do áudio final.")
    vs = read_srt(vp)
    want = open(wd(a.work, "script_final.txt"), encoding="utf-8").read().split()
    clean = lambda w: re.sub(r"[^a-z0-9']", "", _fold(w))
    gw = []
    for i, (_, s, e, t) in enumerate(vs):
        for w in t.split(): gw.append((i, w))
    sm = difflib.SequenceMatcher(None, [clean(w) for w in want],
                                 [clean(w) for _, w in gw], autojunk=False)
    buckets = [[] for _ in vs]
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if j1 == j2:
            seg = gw[min(j1, len(gw)-1)][0] if gw else 0
            buckets[seg].extend(want[i1:i2]); continue
        for k, j in enumerate(range(j1, j2)):
            seg = gw[j][0]
            lo = i1 + (i2-i1)*k//max(1, j2-j1)
            hi = i1 + (i2-i1)*(k+1)//max(1, j2-j1)
            buckets[seg].extend(want[lo:hi])
    rows = []
    for (_, s, e, _t), b in zip(vs, buckets):
        if b: rows.append((s, e, " ".join(b)))
    prev = 0.0; fixed = []
    for s, e, t in rows:
        s = max(s, prev); e = max(e, s+0.08); prev = e
        fixed.append((s, e, t))
    # SEM gap entre legendas (pedido de edição: sempre há legenda na tela):
    # cada bloco estende até o início do próximo; o último, até o fim do áudio.
    dur_total = load(a.work, "source.json").get("duration", fixed[-1][1] if fixed else 0)
    semgap = []
    for k, (st0, en0, tx0) in enumerate(fixed):
        en2 = fixed[k+1][0] if k+1 < len(fixed) else max(en0, dur_total)
        semgap.append((st0, max(en2, st0 + 0.08), tx0))
    fixed = semgap

    dest = wd(a.work, "legendas.srt")
    write_srt(dest, fixed)
    words = sum(len(t.split()) for _, _, t in fixed)
    gaps = sum(1 for k in range(len(fixed)-1) if fixed[k+1][0] - fixed[k][1] > 0.001)
    print(f"  {len(fixed)} blocos, {words} palavras (roteiro tem {len(want)}), "
          f"{gaps} gaps entre legendas")
    print(f"  -> {dest}")

# ---------------------------------------------------------------- main

def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    def add(name, fn, **kw):
        q = sub.add_parser(name, **kw); q.set_defaults(fn=fn)
        q.add_argument("work", help="diretório de trabalho")
        return q
    q = add("transcribe", cmd_transcribe); q.add_argument("audio")
    q.add_argument("--lang", default="en")
    q.add_argument("--music", help="stem de música separado (UVR/Demucs). "
                   "Quando fornecido, o pipeline trabalha só na voz e remixa no fim.")
    add("preflight", cmd_preflight)
    q = add("refine", cmd_refine); q.add_argument("--lang", default="en")
    q.add_argument("--realinhar", action="store_true",
                   help="só refaz os tempos do words_all existente pelo alinhador")
    q = add("plan", cmd_plan); q.add_argument("--swaps", required=True)
    q.add_argument("--lang", default="en")
    q = add("generate", cmd_generate)
    q.add_argument("--tries", type=int, default=4,
                   help="tentativas por unidade quando o modelo engole palavra")
    q.add_argument("--best", type=int, default=2,
                   help="candidatos limpos que disputam por nota de voz/ritmo")
    q.add_argument("--lang", default="en")
    q.add_argument("--ignorar", default="",
                   help="palavras (vírgula) que a conferência não deve dar como "
                        "faltando: o usuário ouviu e elas estão no áudio")
    q.add_argument("--rodada", type=int, default=0,
                   help="muda as sementes ao refazer frases reprovadas")
    q.add_argument("--parar-cedo", type=int, default=0,
                   help="depois de N frases, para se quase todas falharam pela "
                        "mesma palavra (0 = nunca)")
    q = add("splice", cmd_splice); q.add_argument("--lang", default="en")
    q = add("verify", cmd_verify); q.add_argument("--lang", default="en")
    add("srt", cmd_srt)
    add("voz_prep", cmd_voz_prep)
    q = add("voz_adotar", cmd_voz_adotar); q.add_argument("--lang", default="en")
    add("voz_desfazer", cmd_voz_desfazer)
    q = add("retempo", cmd_retempo); q.add_argument("--units", required=True)
    q.add_argument("--lang", default="en")
    a = p.parse_args()
    a.fn(a)

if __name__ == "__main__":
    main()
