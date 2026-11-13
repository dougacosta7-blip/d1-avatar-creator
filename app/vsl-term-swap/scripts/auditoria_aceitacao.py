#!/usr/bin/env python3
"""Teste de aceitação POR UNIDADE do splice.

Para cada janela: transcreve a MESMA vizinhança na saída e no original e
verifica três condições:
  A. todas as palavras NOVAS da unidade estão presentes;
  B. nenhum termo ANTIGO (patch/boxes/adhesive/...) sobrevive na vizinhança;
  C. as palavras MANTIDAS da vizinhança (contexto do original fora da janela)
     continuam presentes na saída.
Sai com a lista de unidades reprovadas e o motivo — para iterar só nelas.
"""
import soundfile as sf, numpy as np, json, sys, difflib, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsl

if len(sys.argv) < 2:
    sys.exit(f"uso: python {sys.argv[0]} <diretorio_work>")
W = sys.argv[1]
os.chdir(W)
SR = sf.info('saida.wav').samplerate if os.path.exists('saida.wav') else 48000
PAD = 2.2
OLD_TERMS = {'patch', 'patches', 'box', 'boxes', 'adhesive', 'transdermal', 'sticker'}

units = json.load(open('units.json'))
st = {(x['a'], x['b']): x for x in json.load(open('splice_stats.json'))}
segs = {n: t for n, _, _, t in vsl.read_srt('transcript.srt')}

def asr(path, a, b, cache):
    if os.path.exists(cache):
        return json.load(open(cache))
    y, _ = sf.read(path, start=int(a*SR), stop=int(b*SR))
    if y.ndim > 1: y = y.mean(1)
    sf.write('/tmp/acc.wav', y, SR, subtype='PCM_16')
    toks = [vsl._AW(t) for t, _, _ in vsl._asr_words('/tmp/acc.wav', 'en')]
    json.dump(toks, open(cache, 'w'))
    return toks

os.makedirs('acc_cache', exist_ok=True)
falhas = []
for u in units:
    x = st.get((u['a'], u['b']))
    if not x: falhas.append((u['a'], 'SEM SPLICE', '')); continue
    a, b = x['i0'] - PAD, x['i1'] + PAD
    out_t = asr('saida.wav', a, b, f"acc_cache/out_{u['a']}_{u['b']}.json")
    org_t = asr('voice.wav', a, b, f"acc_cache/org_{u['a']}_{u['b']}.json")

    novos = vsl._numwords([vsl._AW(w) for w in vsl._TOK(u['text'])])
    miss_new = []
    ot = vsl._numwords(out_t)
    sm = difflib.SequenceMatcher(None, novos, ot, autojunk=False)
    matched = sum(bl.size for bl in sm.get_matching_blocks())
    if matched < len(novos) - max(1, len(novos)//8):
        # tolera 1 palavra a cada 8 (variação do transcritor), acusa acima
        mm = vsl._missing(u['text'], ' '.join(out_t))
        miss_new = mm
    velhos = [w for w in ot if w in OLD_TERMS]

    # mantidas: tokens do original da vizinhança que NÃO fazem parte do texto
    # antigo da unidade — precisam sobreviver na saída
    old_toks = set(vsl._numwords([vsl._AW(w) for w in vsl._TOK(
        ' '.join(segs.get(k, '') for k in range(u['a'], u['b']+1)))]))
    orgn = vsl._numwords(org_t)
    kept = [w for w in orgn if w not in old_toks and len(w) >= 4]
    out_set = {}
    for w in ot: out_set[w] = out_set.get(w, 0) + 1
    lost = []
    for w in set(kept):
        need = kept.count(w)
        if out_set.get(w, 0) < need:
            lost.append(w)
    prob = []
    if miss_new: prob.append(f"novas ausentes: {miss_new}")
    if velhos: prob.append(f"TERMO ANTIGO sobrevivente: {velhos}")
    if len(lost) > 1: prob.append(f"mantidas sumidas: {sorted(lost)[:6]}")
    if prob:
        falhas.append((u['a'], '; '.join(prob), u['text'][:50]))

print(f"unidades aprovadas: {len(units)-len(falhas)}/{len(units)}")
for a, p, t in falhas:
    print(f"  u_{a}: {p}  | {t}")
json.dump([f[0] for f in falhas], open('acc_falhas.json', 'w'))
