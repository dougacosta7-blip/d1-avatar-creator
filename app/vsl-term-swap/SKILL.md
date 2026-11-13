---
name: vsl-term-swap
description: Troca termos falados numa locução longa (VSL, VO, podcast, audiobook) preservando o timing original amostra por amostra, para o áudio voltar na timeline de edição sem quebrar o lipsync. Clona a voz do próprio locutor e regrava só as frases alteradas, mantendo o resto dos bytes intactos — funciona direto no arquivo mixado com música e efeitos. Use sempre que alguém quiser trocar o nome de um produto, marca ou termo dentro de um áudio já gravado — "trocar GL Patch por Glyco Reset na VSL", "rebrand do áudio", "mudar o nome do produto na locução", "regravar só umas frases sem refazer a narração" — e também quando reclamarem que o HeyGen, ElevenLabs ou outro dublador regravou tudo e desincronizou o vídeo. Roda 100% local, sem consumir crédito de API.
---

# Troca de termos em locução longa

Você vai trocar palavras faladas dentro de um áudio já gravado sem regravar o
resto. O resultado precisa ter **exatamente a mesma duração e o mesmo timing**
do original, porque quase sempre ele volta para uma timeline de edição onde o
vídeo já está cortado em cima da locução antiga.

A ideia central: isso é um localizar-e-substituir, só que em áudio. Ferramentas
de dublagem regravam a locução inteira e nada mais cai no mesmo lugar. Aqui você
sobrescreve só as janelas trocadas **dentro** do arquivo original. Numa troca de
marca típica, 80% ou mais dos bytes nunca são tocados.

## Antes de qualquer coisa

Verifique se o ambiente está instalado:

```bash
# macOS (Apple Silicon)
bash ~/.claude/skills/vsl-term-swap/scripts/setup.sh

# Windows (PowerShell)
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

Idempotente — rodar de novo só confirma o que já existe. Se o usuário nunca usou
a skill, rode isso antes de mais nada. O guia de instalação para usuário final
está em `references/INSTALACAO.md`.

**Plataformas.** O pipeline é o mesmo nos dois sistemas; só os motores mudam, e
`scripts/backends.py` isola essa escolha. Não espalhe condicionais de plataforma
pelo resto do código.

| | macOS (Apple Silicon) | Windows |
|---|---|---|
| voz | f5-tts-mlx (GPU Apple) | f5-tts PyTorch (CUDA) |
| transcrição | whisper-cli | faster-whisper |
| esticamento | pedalboard | pedalboard |
| separação | demucs (htdemucs) | demucs (htdemucs) |

São o mesmo modelo F5-TTS com os mesmos parâmetros — comparados no mesmo texto e
mesma referência, produzem transcrição idêntica e perfil espectral equivalente.

**A armadilha do Windows é a versão do FFmpeg.** O `torchcodec`, que vem junto
com o motor de voz, só carrega com FFmpeg 4 a 7. Com FFmpeg 8+ ele falha
reclamando de `libavutil` ausente, e a mensagem não diz o motivo. O instalador
checa isso antes de mais nada.

**Sem GPU NVIDIA, o Windows fica inviável para VSL longa** — o motor roda em CPU
10 a 25x mais lento, e 80 unidades passariam de 8 horas. O `transcribe` avisa
quando detecta esse caso.

## O pipeline

Oito etapas, cada uma um subcomando. Elas são separadas de propósito: **entre
elas é onde um humano confere**. Rodar tudo de enfiada é como o trabalho sai
errado, porque os dois erros mais caros (transcrição errada e texto que não
cabe) só aparecem se alguém olhar.

```bash
V=~/.claude/skills/vsl-term-swap/scripts/vsl.py
PY=~/.claude/skills/vsl-term-swap/.venv/bin/python
S=~/.claude/skills/vsl-term-swap/scripts/srt_word_by_word.py

$PY $V transcribe  work audio.mp3 --lang en
$PY $V refine      work
$PY $V preflight   work
$PY $V plan        work --swaps swaps.json
$PY $V generate    work --tries 4
$PY $V splice      work
$PY $V verify      work
$PY $V srt         work
$PY $S            work en      # opcional: legenda palavra a palavra
```

Saídas em `work/`: `saida.wav` (o áudio), `legendas.srt`, `script_final.txt`,
mais os relatórios `plan_report.md` e `verify_report.md`.

## Fluxo do arquivo mixado (o recomendado)

**Trabalhe direto no master mixado — voz + música + efeitos num arquivo só.**
Esse é o caminho padrão. Não peça stems ao usuário: somar voz-separada com
instrumental-separado degrada o arquivo INTEIRO, inclusive os 80% que nunca
precisavam ser tocados, e efeitos sonoros nunca sobrevivem 100% à separação.

O pipeline separa os stems internamente (Demucs) e os usa só para três coisas
pontuais: referência de voz limpa para o clone, decidir onde há silêncio de voz
(no mix a música nunca silencia), e preencher o fundo DENTRO das janelas
regravadas. Fora das janelas, o master permanece bit a bit intacto.

```bash
# 1. converter o master para WAV de trabalho
ffmpeg -i "VSL master.mp3" -c:a pcm_f32le work/master.wav
# 2. separar (uma vez; demora alguns minutos)
$PY -c "import sys; sys.path.insert(0,'$HOME/.claude/skills/vsl-term-swap/scripts'); \
        import backends; backends.separate('work/master.wav','work/bg.wav','work/voice.wav')"
# 3. transcrever o MASTER (a pontuação sai melhor que no stem)
$PY $V transcribe work work/master.wav --lang en
```

Quando `work/bg.wav` e `work/voice.wav` existem, o `splice` entra sozinho no
modo mixado e o `saida.wav` já é o master editado — nada a remixar.

**Transcreva o master, não o stem.** O Whisper degrada em material separado:
devolve o texto inteiro sem pontuação, e sem pontuação o `plan` não fecha
unidade em fim de frase — o TTS recebe texto corrido e lê sem as pausas
("Sugar Reset" colado na frase seguinte). Essa foi a causa raiz de uma entrega
com entonação ruim.

O fluxo antigo com stems exportados pelo usuário (UVR) continua funcionando via
`transcribe work voz.wav --music musica.wav`, mas só faz sentido quando o
usuário já tem stems de qualidade do projeto original.

### 1. transcribe

Transcreve e guarda uma cópia do original na taxa e canais nativos.

**Pare aqui e revise `transcript.txt` contra o áudio.** Transcritor erra nome de
produto, número e termo técnico, e um erro aqui vira um erro de locução no
produto final. Vale reouvir os trechos suspeitos — extrair o pedaço com `ffmpeg`
e transcrever isolado costuma revelar o que o modelo errou por contexto.

### 2. refine

Reajusta o início/fim de cada segmento pelos tempos **por palavra** (DTW).

Os limites de segmento do Whisper saem numa grade grosseira — numa VSL real
apareceram `1975.90, 1979.90, 1980.90`, e uma frase de 2 s recebeu janela de
1,0 s. Como a janela define a duração pedida ao modelo E o pedaço sobrescrito,
esse erro faz o modelo falar no dobro da velocidade (engolindo palavras — foi
assim que uma pergunta virou afirmação) e ainda troca o trecho errado. Numa VSL
de 35 min, 731 de 769 segmentos precisaram de ajuste.

O `refine` também salva `words_all.json`, que o `splice` usa para posicionar as
bordas das janelas. **Não pule esta etapa.** Ajustes grandes demais (frase
repetida casada com a ocorrência errada) são recusados automaticamente.

### 3. preflight

**Formato** — o arquivo é o que parece? Um "VSL.mp4" pode ser só áudio.

**Locutores** — VSL quase sempre tem depoimento com voz diferente no meio da
narração. Clonar o narrador e aplicar num depoimento é o erro mais audível que
existe nesse fluxo. O comando **mede quantas vozes existem** (não assume duas) e
dá a cada uma referência própria: `principal`, `secundario`, `voz3`, `voz4`…
Numa VSL real de 22 min ele separa narrador + 1 paciente + 3 médicos sem ajuda.
Confira a lista e edite `preflight.json` se errou. O inverso também acontece —
depoimento em primeira pessoa lido pelo próprio narrador. Aí não se cria voz nova.

**A referência de cada voz é conferida como voz ÚNICA.** É a checagem mais
importante do comando: a referência escolhida decide a voz de TODAS as unidades
daquele grupo, então uma janela que atravessa a troca de locutor contamina o
grupo inteiro. Numa VSL real a janela escolhida tinha 4s de um médico e 6s de
outro, e as falas dos outros dois depoentes saíam com a voz de um terceiro — o
relatório dizia "locutores: 2" e estava tudo aparentemente bem. A janela é
partida em duas e mede-se a distância entre as metades: locutor só dá 0,87-1,00,
janela que cruza troca de voz dá 0,60-0,77; o corte fica em 0,82. (A métrica
ingênua — mínimo contra a média — NÃO separa: o pior caso bom, 0,803, fica
abaixo do melhor caso ruim, 0,829.)

**Música** — no fluxo mixado a separação já resolveu; no fluxo com stems do
usuário, o comando mede vazamento de voz no instrumental (correlação > 0,55 =
reexportar com modelo melhor — não dá para consertar depois).

### 4. plan

Aplica as trocas do `swaps.json`, monta as unidades e checa se o texto cabe.

**Unidade = frase completa.** Fragmento isolado sai com entonação de ponto
final e denuncia a emenda.

**Checagem de crescimento silábico.** Compara as sílabas do texto novo com as
do que o locutor disse NAQUELA janela (não com o ritmo médio — isso acusava
falso positivo em toda frase curta falada devagar). Texto que cresceu ≥2
sílabas e >112% é marcado. A causa comum é número por extenso — corrija no
bloco `spoken`. Crescimento inevitável (nome novo mais longo) é absorvido em
duas frentes: o `generate` dá folga de duração ao modelo nas retentativas, e o
`splice` estica dentro do inaudível.

**Leia `plan_report.md` antes de gerar.** É barato corrigir agora.

### 5. generate

Clona a voz de cada locutor e regrava as unidades. ~35 s por unidade.
Retomável: rodar de novo só gera o que falta.

**A voz de cada unidade é decidida por MEDIÇÃO, não pela diarização.** Mesmo com
o preflight achando o número certo de vozes, uma fala curta pode cair no cluster
errado e sair clonada com outra voz (numa máquina real, a "Oprah" falou com voz
de homem na frase do nome do produto). Esta é a segunda linha de defesa, depois
da conferência de voz única da referência.
O generate compara o embedding da voz ORIGINAL na janela de
cada unidade com as referências: casou com outra, reatribui; não casou com
nenhuma (≥0,74 — mesma voz mede 0,74-0,85+, vozes diferentes 0,57-0,71),
monta uma referência PRÓPRIA do trecho contínuo mais parecido da vizinhança.
Palavras EXTRAS que o modelo emenda nas pontas (continuação da referência,
"Then" antes do texto pedido) são cortadas por tempo de palavra, iterando
corte→re-ASR até a primeira/última palavra baterem.

Cada unidade é **conferida por ASR logo após ser gerada**: o áudio é
transcrito, comparado com o texto pedido, e regerado com outra seed se faltar
palavra (`--tries`, padrão 3; use 4-5 em material crítico). A seed PRECISA
variar — com seed fixa o modelo repete exatamente o mesmo áudio e a retentativa
não serve para nada. Numa rodada real, 4 de 97 unidades foram salvas por isso
(uma delas: o modelo tinha transformado a pergunta "Will the drops be available
tomorrow?" na afirmação "The drops will be available tomorrow").

Dois defeitos do F5 são tratados aqui automaticamente:

- **Murmúrio de abertura** — o F5 "continua" a referência: se ela termina em
  fala, a geração abre com ~200 ms de voz espúria que aterrissa na emenda como
  sílaba fantasma ("and" antes de "It"). A correção principal é na origem: a
  referência é acolchoada com 400 ms de silêncio, e o início da geração cai de
  -10 dB de murmúrio para -90 dB (medido). Um removedor auto-verificado fica
  de guarda para o que restar — mas ele NÃO é confiável sozinho: quando o blob
  gruda numa primeira palavra curta ("Just", "I"), o ASR de conferência
  alucina a palavra de volta e o corte errado passa. Não confie no strip como
  correção primária.
- **Balbucio de fechamento** — com folga de duração, o modelo preenche o resto
  com ruído vocal depois da última palavra. O `splice` corta pelos tempos de
  palavra do próprio gen.

### 6. splice

Sobrescreve as janelas dentro do master. O que faz a emenda ser inaudível:

- **Nunca concatene.** Crossfade entre pedaços consome milissegundos por borda
  e a deriva acumula — numa VSL de 28 min deu 7,8 s.
- **Bordas guiadas por palavra.** A janela cobre INTEIRAS as palavras
  originais substituídas (via `words_all.json`), com a borda no ponto de menor
  energia entre a última palavra trocada e a primeira vizinha mantida — e
  reservando o espaço do crossfade FORA da palavra. Sem isso, a cauda da
  palavra antiga sobrevive à emenda ("skin" ressoando depois de "tongue") ou o
  ataque dela vaza no fade. Numa auditoria, 41 de 97 janelas cortavam palavra
  no meio.
- **Âncoras por palavra — com limite de uso.** Dentro da janela, cada palavra
  que NÃO mudou é presa no instante em que estava no original; o esticamento
  se concentra nos vãos onde o texto mudou. O resíduo vai diluído no último
  terço (reescalar tudo desfaz as âncoras; jogar só no fim estica 98x).
  MAS: quando a frase nova é bem mais curta que a original (rebrand longo
  apagado, janela > 1,18x o gen), as âncoras são IGNORADAS — amarrariam as
  palavras não-mudadas às posições da frase velha e arrastariam a nova por
  dentro ("breakthrough ......... Sugar").
- **Teto de esticamento: 1,10x.** Esticar a fala para preencher janela grande
  produz voz em câmera lenta (1,85x medido, "muito lento" no ouvido do
  cliente) e o resíduo concentrado abre buraco DENTRO da última palavra
  ("per...cent", ouvido como repetição na transição). Acima do teto, a fala
  sai em ritmo natural terminando antes e o resto vira pausa com o fundo —
  como um locutor real faria. Compressão continua permitida (o texto precisa
  caber); só a lentidão tem teto.
- **Cortes só em vão de palavra.** Os pedaços do warp são cortados nos vãos
  entre palavras do gen (≥40 ms), esticados COM 60 ms de contexto (o
  rubberband borra as pontas do que estica) e emendados com crossfade
  equal-power de 15 ms. Cortar na âncora — início de palavra, fala contínua —
  gerava um click por junção.
- **Limiter, não clipping.** O modelo normaliza para pico ~0 dB; casar volume
  com o original satura sem limiter com lookahead.
- **Fundo real nas janelas.** No fluxo mixado, o fundo da própria janela
  (stem) preenche a emenda; no fluxo de voz pura, room tone sintetizado do
  espectro do arquivo.

Confira na saída: duração idêntica, master preservado alto, pico igual ao
original.

**Best-of-N (padrão 2).** O primeiro candidato que passa na checagem de
palavras não é necessariamente o melhor: os N primeiros candidatos LIMPOS
disputam por nota objetiva — 70% identidade de voz contra o locutor original
daquele ponto, 30% encaixe de duração. `--best 1` desliga (metade do tempo),
`--best 3` para material crítico.

### 7. verify

Transcreve o resultado e compara com o roteiro pretendido. **Não pule.**
Traz embutidas (sem custo de ASR extra) a varredura de FRASE DOBRADA por
janela e a de IDENTIDADE DE VOZ (saída vs voz original no mesmo ponto;
< 0,70 na mistura = suspeita real). Suspeitos são para conferir de ouvido —
termos antigos distintos virando o mesmo termo novo geram falso positivo
legítimo de dobra.

**O ASR do arquivo inteiro mente nos dois sentidos** — trate o verify como
triagem, nunca como veredito:

- *Falso defeito*: tokenização ("U.S."/"us", "chatbot"/"chat bot", "312"/
  "three twelve") e frases que ele resegmenta perto de emendas. Antes de
  "corrigir" qualquer divergência, transcreva SÓ a vizinhança (±3 s) — numa
  rodada real, 8 de 8 omissões apontadas pelo verify global estavam perfeitas
  na sondagem local.
- *Defeito invisível*: FRASE DOBRADA (a fala nova diz "...is 5.5%" e a cauda
  original das mesmas palavras toca de novo logo após a janela) ADICIONA
  palavras — checagem de omissão não vê. Rode
  `scripts/auditoria_duplas.py <work>` (bigrama repetido na saída que não
  repete no original). E gen estropiado pode passar: o difflib rotula
  "three bottles ninety days of"→"daser" como REPLACE, não delete.

O árbitro final é o sample-diff: se a região é bit a bit idêntica ao original,
o "defeito" é releitura do transcritor. `scripts/auditoria_aceitacao.py <work>`
roda a bateria por unidade (novas presentes, termo antigo ausente, vizinhança
mantida) — palavras do vocabulário ANTIGO de unidades vizinhas aparecendo como
"sumidas" são falso alarme (sumir é o esperado).

### 8. srt

Legendas SEM gap: cada bloco estende até o início do seguinte e o último até o
fim do áudio — na timeline sempre há legenda na tela (pedido de edição).
Tempos do áudio final, texto do roteiro revisado — o
roteiro é a fonte da verdade, já que o transcritor escreve `612` onde o
roteiro diz `6, 12,`.

### 9. srt palavra a palavra (opcional)

`scripts/srt_word_by_word.py <work> <lang>` — uma palavra por bloco, para
legenda animada. Os tempos vêm do áudio FINAL (uma passada de ASR com DTW,
guardada em `words_saida.json`; rodar de novo reaproveita). O texto vem do
`script_final.txt`, alinhado por difflib: o roteiro é a fonte da verdade, e é
por isso que o nome novo sai escrito certo em vez da grafia que o transcritor
ouviu — num rebrand real o ASR escreveu o mesmo nome como "Memohoni",
"Memohani" e "Memo Honey" dentro da mesma VSL.

A linha do tempo é estritamente contínua: cada bloco termina onde o seguinte
começa, sem gap e sem sobreposição. Palavras que o ASR devolve com t0 == t1
(fala rápida) empurram a seguinte para frente por um mínimo de 40 ms, e o
empurrão acumulado é reabsorvido no fim para não passar da duração do áudio.

## Formato do swaps.json

Veja `assets/swaps.exemplo.json` para um exemplo completo e comentado.

```json
{
  "terms": [
    {"find": "\\bG(?:L|eo)\\s*-?\\s*Patch(?:es)?\\b", "replace": "Sugar Reset", "ignorecase": true},
    {"find": "\\bboxes\\b", "replace": "bottles"},
    {"find": "\\bpatch\\b", "replace": "drops"}
  ],
  "grammar": [
    {"find": "\\bthe drops works\\b", "replace": "the drops work"},
    {"find": "\\bthis drops\\b", "replace": "these drops"}
  ],
  "line_overrides": {
    "Just one invisible patch on your arm.": "Just a few invisible drops under your tongue."
  },
  "spoken": {
    "$127": "one twenty seven dollars",
    "5 500": "fifty five hundred"
  }
}
```

- `terms` — trocas principais, regex, aplicadas em ordem. **A marca primeiro**,
  senão `GL Patch` vira `GL Drops` antes de você chegar nela.
- `grammar` — concordância depois da troca (`the patch works` → `the drops
  work`). Cuidado com regra ampla demais: `that drops` como concordância
  destruiu `"coupon code that drops the price"` numa rodada real.
- `line_overrides` — reescrita de linha inteira quando a troca mecânica quebra
  o sentido. Casada pelo texto exato da transcrição.
- `spoken` — forma falada só para o TTS; não afeta a legenda. Use para números
  e para o que o modelo pronunciar mal (`"5 500"` ele lia como "500").
  Decimais nus ("A1C of 5.5") já viram "five point five" automaticamente.

## Quando a troca quebra o sentido

Trocar `patch` por `drops` deixa incoerente toda frase de mecanismo físico:
"stick it on your arm", "through your skin", "adhesive matrix". Isso não é erro
do pipeline — é decisão de copy.

Levante essas linhas e **mostre ao usuário antes de gerar**, com sugestão de
reescrita, e deixe ele decidir. Escolha o mecanismo análogo que preserva os
argumentos do roteiro (adesivo→sublingual mantém "pula o estômago", "sem
engolir pílula"). Ampliar o escopo sozinho é errado; entregar um áudio
incoerente também. Perguntar custa uma mensagem.

## Etapas obrigatórias são TRAVADAS no código

`plan` e `splice` recusam rodar sem o `refine` (words_all.json), e o `splice`
recusa emendar se `generate_problemas.json` existir (unidades que ficaram com
palavra faltando). Não contorne as travas apagando arquivos sem corrigir a
causa — elas existem porque, numa rodada dirigida por outro modelo, etapas
"recomendadas" foram puladas e o resultado saiu com fala cortada e voz errada.

## Quando o usuário reporta um erro (clipe de áudio)

O fluxo que converge rápido: peça o RECORTE do trecho com problema e trabalhe
de medição em medição — nunca de ouvido nem de palpite.

1. **Localize** o clipe no arquivo por correlação de envelopes (hop de 10 ms
   sobre o |x| máximo por janela; a razão para o segundo melhor pico diz a
   confiança). Cruze com `splice_stats.json` para achar a(s) unidade(s).
2. **Transcreva por palavra** a vizinhança na SAÍDA e no ORIGINAL, e o gen
   cru da unidade. A comparação dos três separa: defeito no gen, defeito na
   emenda, ou resíduo original.
3. **Trace de energia/espectro** (RMS por 20 ms + fração de energia vozeada
   80-1200 Hz) mostra a anatomia: sílaba fantasma, buraco dentro de palavra,
   cauda sobrevivente, blip que é só a música do fundo (compare pico/RMS com
   o bg do mesmo trecho — idênticos = inocente).
4. **Sample-diff decide**: região idêntica ao master = artefato de leitura.

Assinaturas já vistas e suas causas:

| Sintoma no clipe | Causa | Correção |
|---|---|---|
| Sílaba fantasma ("and") em toda emenda | Murmúrio de abertura do F5 | Referência acolchoada (já é padrão) |
| Frase dobrada na transição ("5.5%... 5.5%") | Janela termina antes do fim REAL da palavra original — o words_all encurta consoante final de fala LENTA em até 0,5 s | Medir o fim real por energia e corrigir words_all + transcript.srt naquele ponto; replan + splice |
| Voz em câmera lenta | Janela muito maior que o gen | Teto 1,10x (já é padrão) |
| "Repetição"/gagueira dentro da última palavra | Resíduo de esticamento concentrado no fim | Idem — teto resolve |
| Click seco em junção | Corte de warp em fala contínua | Cortes só em vão de palavra (já é padrão) |
| Marca antiga audível | Segmento do transcript não cobre a marca soletrada ("G-L-Patch") | Estender o fim do segmento até o fim real da marca; replan + splice |
| Depoente falando com a voz de OUTRO depoente | Referência do grupo pegou duas pessoas (janela em cima da troca de locutor) — o `_voz_unica` barra isso, mas confira se `preflight.json` foi editado à mão | Dar referência própria a cada voz e refazer generate só das unidades afetadas |

O words_all (DTW do arquivo inteiro) escorrega até 1 s em regiões localizadas
— fala rápida, marcas soletradas, depoimento lento. Não o trate como verdade:
valide toda borda suspeita por energia e ASR local da vizinhança. Cada
correção dessas é de DADOS (transcript.srt/words_all), não de código — e o
gen existente continua válido; só replan + splice são refeitos.

## Limites conhecidos

1. O modelo de voz gera até 12 kHz. Os trechos novos ficam alguns dB mais
   escuros nos sibilantes mesmo com o realce; a textura do vocoder também é
   mais áspera que uma gravação de estúdio. Inaudível na maioria dos casos.
2. Frases curtíssimas onde quase tudo muda ("GL Patch is different") sobram
   com 0-2 âncoras — o timing interno fica ±200 ms. Nas demais, mediana ~100 ms.
3. O texto novo precisa aproximadamente caber na duração do antigo. Nome novo
   2-3 sílabas maior funciona; o dobro do texto não.
4. Só faz sentido para trocas pontuais. Se mais da metade do roteiro mudou,
   regravar tudo é mais simples.
5. A separação interna (Demucs) preserva música/efeitos DENTRO das janelas com
   qualidade de stem, não de master — mas as janelas têm voz nova por cima e
   crossfade nas bordas, o que mascara bem. Fora das janelas é master intacto.

## Mudanças de 25/09/2026 (versão enviada ao Murilo)

Base: esta versão (Mac, Douglas). Da versão do Murilo (PC) entraram só três coisas,
e uma ficou de fora de propósito:

- **Conferência contra o texto FALADO** (`spoken`), não o escrito, no `generate`:
  "SodaPeak" é dito "Soda Peak", e comparar com o escrito cortava o nome do áudio.
- **`_missing` do Murilo**: "$"/"%" escritos pelo transcritor não contam como palavra
  sumida, e nome composto colado pelo ASR ("honeypeak") não conta como omissão.
- **Instalador do Windows do Murilo** (`setup.ps1`): RTX 50xx precisa do PyTorch cu128.
- **Fora: `spectral_match`** (equalização + agudos sintéticos acima de 11,5 kHz no
  gen). Suspeita principal dos "errinhos" nas transições; aqui continua o `hf_shelf`.

Novo nesta versão:

- **Siglas em maiúsculas viram letras** no `_spoken`: "FDA" → "F.D.A.". Escrita em
  minúsculas a voz lia "fda" como "efta" e "trt" como "chart". (O app coloca a sigla
  em maiúsculas a partir do áudio original — `core/pontuar.py`.)

Lições da VSL Erexafil → Soda Honey Boost que ficam no APP (Aplicativo 1.0):
pontuação recolocada antes do plan (sem ela a voz lê corrido e sem pausa),
"%" perdido pelo transcritor ("100 safe"), conferência final que acha o nome
antigo vazando mesmo com grafia de ouvido ("orexafil").
