# Como usar — tutorial

## O que essa skill faz

Troca palavras faladas dentro de um áudio já gravado **sem regravar o resto**.

O caso típico: você tem uma VSL de 28 minutos narrada, o produto mudou de nome, e
você precisa do mesmo áudio dizendo o nome novo. Sem regravar com o locutor, sem
que o vídeo desincronize.

## Por que não usar HeyGen, ElevenLabs ou similar

Essas ferramentas **regravam a locução inteira**. Mesmo pedindo inglês para
inglês, cada palavra é falada de novo, com durações novas. Nada cai no mesmo
lugar, e o vídeo que estava cortado em cima da locução antiga desanda a partir do
primeiro segundo.

Pense no áudio como uma página de texto. O dublador redigita a página inteira
numa fonte nova — o conteúdo é o mesmo, mas nenhuma linha fica onde estava. Essa
skill faz localizar-e-substituir: troca as palavras marcadas e não encosta no
resto da página.

Na prática, numa troca de marca só uns 15–20% do áudio muda. Os outros 80% saem
**byte por byte iguais ao seu arquivo** — não são reprocessados, nem
reamostrados, nem re-sintetizados. E como nada é inserido nem removido, o arquivo
final tem exatamente o mesmo número de amostras. Pode trocar na timeline sem
mexer em mais nada.

Roda tudo no seu Mac. Não consome crédito de API nenhuma.

## Instalação numa máquina nova

Funciona em **Mac com Apple Silicon** (M1 ou mais novo) e em **Windows com placa
NVIDIA**. São dois passos.

Sobre o Windows, duas coisas que precisam estar certas ou nada funciona:

- **Placa NVIDIA.** Sem ela o motor de voz roda no processador, 10 a 25x mais
  lento — uma VSL de 28 minutos passaria de 8 horas em vez de 45 minutos.
- **FFmpeg versão 7, não a 8.** O motor de voz usa uma biblioteca que só aceita
  até a 7. Instale com `winget install Gyan.FFmpeg --version 7.1`. O instalador
  verifica e avisa se estiver errado.

**1. Colocar a pasta da skill no lugar.** Descompacte `vsl-term-swap.zip` dentro
da pasta de skills. São só 32 KB — sete arquivos de texto.

No Mac:

```bash
mkdir -p ~/.claude/skills && unzip -o ~/Downloads/vsl-term-swap.zip -d ~/.claude/skills/
```

No Windows (PowerShell), supondo o zip em Downloads:

```powershell
Expand-Archive "$env:USERPROFILE\Downloads\vsl-term-swap.zip" "$env:USERPROFILE\.claude\skills" -Force
```

**2. Rodar o instalador.**

No Mac:

```bash
bash ~/.claude/skills/vsl-term-swap/scripts/setup.sh
```

No Windows:

```powershell
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\.claude\skills\vsl-term-swap\scripts\setup.ps1"
```

O instalador do Windows resolve os pré-requisitos sozinho: se faltar Python ou
FFmpeg, ele instala pelo winget (que já vem no Windows 10 e 11). Só pode pedir
confirmação na tela. Se o winget não existir, ele mostra o comando exato.

Ele monta o resto sozinho: ffmpeg, whisper-cpp e rubberband via Homebrew, um
Python 3.12 isolado, as bibliotecas, dois ajustes de compatibilidade, e o modelo
de transcrição (1,6 GB). No fim confere item por item e diz se algo faltou.
Leva alguns minutos na primeira vez e pode ser rodado de novo quando quiser.

Se o Homebrew não estiver instalado, ele para e mostra o comando exato para
instalar — esse é o único passo que pede a senha do Mac.

O modelo de voz (~1,2 GB) baixa sozinho na primeira vez que você gerar áudio.

### Por que não copiar a pasta inteira da outra máquina

A pasta instalada tem 1,1 GB, mas quase tudo é o ambiente Python, que é compilado
para aquela máquina específica e não funciona copiado. Leve só o zip e deixe o
instalador reconstruir.

## Uso

Peça em português mesmo, para o Claude:

> Troque "GL Patch" por "Glyco Reset" nessa VSL, "boxes" por "bottles" e "patch"
> sozinho por "drops". O arquivo está no Desktop.

O Claude conduz as oito etapas e para nos pontos onde você precisa decidir.

## As oito etapas, e onde você entra

**1. Transcrever** — o áudio vira texto com marcação de tempo.

→ **Você confere a transcrição.** O transcritor erra nome de produto, número e
termo técnico. Um erro aqui vira erro de locução no produto final. Vale reouvir
os trechos suspeitos.

**2. Refinar tempos** — ajusta o relógio de cada frase pelos tempos de palavra.
Automático; existe porque o transcritor erra os limites em até meio segundo, e
meio segundo de erro aqui viraria frase acelerada e palavra engolida na geração.

**3. Checagens** — formato do arquivo, quantos locutores existem, se há música.

→ **Você confere a lista de locutores.** VSL quase sempre tem depoimento de
cliente com voz diferente. Se a skill classificar errado, você corrige antes de
gerar. Se acusar música de fundo, pare: o método precisa de outra abordagem.

**4. Planejar** — aplica as trocas e mostra tudo linha a linha.

→ **Você lê o relatório de trocas.** Barato corrigir agora, caro depois. Se
aparecer aviso de "ritmo inviável", ajuste antes de gerar — senão o modelo vai
engolir palavras.

**5. Gerar** — clona a voz do locutor e regrava só as frases alteradas, já
conferindo cada uma por transcrição automática e regravando sozinho as que
saírem com palavra faltando. ~35-60 segundos por frase. Pode ir tomar um café.

**6. Costurar** — encaixa cada frase nova no lugar exato da antiga, palavra por
palavra: o que não mudou volta para o instante em que estava no original.

**7. Verificar** — transcreve o resultado inteiro e compara com o roteiro.

**8. Legendas** — SRT com os tempos do áudio final, pronto para a edição.

## O que você recebe

- `saida.wav` — mesma duração, mesma taxa, mesmos canais do original
- `legendas.srt` — para colocar no programa de edição
- `script_final.txt` — o roteiro revisado
- `plan_report.md` e `verify_report.md` — o que mudou e a conferência

## Três coisas que dão errado

**Trocar o nome quebra o sentido da frase.** Se o produto era adesivo e virou
gotas, frases como "cole no braço" e "absorve pela pele" ficam absurdas. Não é
defeito da skill — é decisão de copy. A skill levanta essas linhas e pergunta.

**Números não cabem no tempo.** Se `$381` for escrito como "three hundred and
eighty one dollars" onde o locutor disse "three eighty one", não cabe na duração
e o modelo corta palavras. A skill avisa no passo 3; ajuste o campo `spoken`.

**Música de fundo.** Pode mandar o arquivo misturado — voz, música e efeitos
juntos. A skill separa internamente só para uso próprio e trabalha DENTRO do
arquivo original: fora das frases trocadas, o áudio (com música e efeitos) fica
byte a byte intacto. **Não separe stems você mesmo** — somar voz separada com
instrumental separado degrada o arquivo inteiro, e efeitos sonoros nunca
sobrevivem 100% à separação. Foi testado dos dois jeitos; o mixado ganha.

## Limites

- Os trechos regravados ficam levemente menos brilhantes nos "s" — o modelo de
  voz gera até 12 kHz. Quase sempre imperceptível.
- Só compensa para trocas pontuais. Se mudou mais da metade do roteiro, regravar
  tudo é mais simples.
- Precisa de Mac com Apple Silicon ou Windows com placa NVIDIA.

## Rodando na mão

Se preferir sem o Claude:

```bash
V=~/.claude/skills/vsl-term-swap/scripts/vsl.py
PY=~/.claude/skills/vsl-term-swap/.venv/bin/python

$PY $V transcribe work minha-vsl.mp4 --lang en
# revise work/transcript.txt
$PY $V refine work
$PY $V preflight work
# copie assets/swaps.exemplo.json e edite
$PY $V plan work --swaps swaps.json
# leia work/plan_report.md
$PY $V generate work --tries 4
$PY $V splice work
$PY $V verify work
$PY $V srt work
```
