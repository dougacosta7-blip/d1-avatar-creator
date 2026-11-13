#!/usr/bin/env python
"""Legenda palavra a palavra do audio FINAL.

Tempos vem do audio (ASR com DTW, uma palavra por cue). O TEXTO vem do
roteiro final revisado, alinhado por difflib -- o roteiro e a fonte da
verdade (o transcritor escreve "612" onde o roteiro diz "6, 12,").
Sem gap: cada palavra estende ate o inicio da seguinte.
"""
import sys, os, json, re, difflib
sys.path.insert(0, os.path.expanduser("~/.claude/skills/vsl-term-swap/scripts"))
import vsl, soundfile as sf

work = sys.argv[1]
lang = sys.argv[2] if len(sys.argv) > 2 else "en"
saida = os.path.join(work, "saida.wav")

cache = os.path.join(work, "words_saida.json")
if os.path.exists(cache):
    words = [tuple(x) for x in json.load(open(cache))]
else:
    print("tempos por palavra na saida (uma passada, demora)...")
    words = vsl._asr_words(saida, lang)
    json.dump(words, open(cache, "w"))
print(f"  {len(words)} palavras no audio")

# roteiro final = texto autoritativo, na ordem
script_path = os.path.join(work, "script_final.txt")
roteiro = open(script_path, encoding="utf-8").read() if os.path.exists(script_path) else ""
alvo = roteiro.split()
if not alvo:
    alvo = [w for w, _, _ in words]

norm = lambda s: re.sub(r"[^a-z0-9']", "", s.lower())
a = [norm(w) for w, _, _ in words]
b = [norm(w) for w in alvo]

# casa palavra-do-audio -> palavra-do-roteiro; o tempo e sempre do audio
saidas = []
sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
for tag, i1, i2, j1, j2 in sm.get_opcodes():
    if tag == "equal":
        for k in range(i2 - i1):
            saidas.append((alvo[j1 + k], words[i1 + k][1], words[i1 + k][2]))
    elif tag in ("replace", "delete"):
        # repartir as palavras do roteiro dentro da janela de tempo do audio
        if i2 <= i1:
            continue
        t0, t1 = words[i1][1], words[i2 - 1][2]
        alvos = alvo[j1:j2] or [words[i]  [0] for i in range(i1, i2)]
        n = len(alvos)
        dur = (t1 - t0) / max(n, 1)
        for k, w in enumerate(alvos):
            saidas.append((w, t0 + k * dur, t0 + (k + 1) * dur))
    # insert (palavra do roteiro sem audio) e ignorado: nao ha tempo real

info = sf.info(saida)
fim_audio = info.frames / info.samplerate

def ts(t):
    t = max(0.0, t)
    h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")

# linha do tempo estritamente continua: cada cue termina onde a proxima comeca,
# sem gap e sem sobreposicao. Palavras curtas demais empurram a seguinte para a
# frente (o ASR devolve pares com t0==t1 em fala rapida).
MIN = 0.04
ini = []
t = max(0.0, saidas[0][1])
for w, t0, t1 in saidas:
    t = max(t, t0)
    ini.append(t)
    t += MIN
# nao deixa o empurrao passar do fim do audio
if ini[-1] + MIN > fim_audio:
    sobra = ini[-1] + MIN - fim_audio
    ini = [max(0.0, x - sobra) for x in ini]

linhas = []
for n, (w, _, _) in enumerate(saidas, 1):
    t0 = ini[n-1]
    fim = ini[n] if n < len(ini) else fim_audio   # sem gap, sem sobreposicao
    linhas.append(f"{n}\n{ts(t0)} --> {ts(fim)}\n{w}\n")

out = os.path.join(work, "legendas_word_by_word.srt")
open(out, "w", encoding="utf-8").write("\n".join(linhas))
print(f"ok  {out}  ({len(saidas)} cues)")
