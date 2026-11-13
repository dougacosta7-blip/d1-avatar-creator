#!/usr/bin/env python3
"""Varre todas as janelas atrás de FRASES DOBRADAS na emenda.

O defeito: a fala nova termina dizendo as últimas palavras, e a cauda ORIGINAL
das mesmas palavras sobrevive logo depois da janela — "is 5.5%. is 5.5%.".
Checagens de palavras sumidas não pegam (dobrar ADICIONA palavras). Aqui:
bigrama que aparece mais vezes na saída do que no original, na mesma
vizinhança, com pelo menos 2 ocorrências na saída.
"""
import soundfile as sf, json, sys, os
from collections import Counter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsl

if len(sys.argv) < 2:
    sys.exit(f"uso: python {sys.argv[0]} <diretorio_work>")
W = sys.argv[1]
os.chdir(W)
SR = 48000

units = json.load(open('units.json'))
st = {(x['a'], x['b']): x for x in json.load(open('splice_stats.json'))}
os.makedirs('dup_cache', exist_ok=True)

def toks(path, a, b, cache):
    if os.path.exists(cache): return json.load(open(cache))
    y, _ = sf.read(path, start=int(a*SR), stop=int(b*SR))
    if y.ndim > 1: y = y.mean(1)
    sf.write('/tmp/dup.wav', y, SR, subtype='PCM_16')
    t = vsl._numwords([vsl._AW(w) for w, _, _ in vsl._asr_words('/tmp/dup.wav', 'en')])
    json.dump(t, open(cache, 'w'))
    return t

achados = []
for u in units:
    x = st.get((u['a'], u['b']))
    if not x: continue
    a, b = x['i0'] - 0.5, x['i1'] + 1.8
    ot = toks('saida.wav', a, b, f"dup_cache/o_{u['a']}.json")
    gt = toks('voice.wav', a, b, f"dup_cache/g_{u['a']}.json")
    big_o = Counter(zip(ot, ot[1:]))
    big_g = Counter(zip(gt, gt[1:]))
    sus = [bg for bg, n in big_o.items()
           if n >= 2 and n > big_g.get(bg, 0)
           and not all(w in ('the','a','and','of','to','in','is','it','you','your') for w in bg)]
    if sus:
        achados.append((u['a'], sus, u['text'][:46]))

print(f"janelas com possível frase dobrada: {len(achados)} de {len(units)}")
for a, s, t in achados:
    print(f"  u_{a}: {[' '.join(bg) for bg in s][:4]} | {t}")
