# Instalação no Windows — vsl-term-swap

A skill troca palavras faladas num áudio já gravado (nome de produto, marca)
clonando a voz do próprio locutor e regravando **só as frases alteradas** —
o resto do áudio, incluindo música e efeitos, fica byte a byte igual, com a
mesma duração exata. Roda **100% no seu PC**, sem crédito de API nenhuma.

## O que você precisa

- **Windows 10 ou 11** com **placa NVIDIA** (6 GB+ de VRAM). Sem GPU NVIDIA a
  geração de voz roda no processador, 10 a 25x mais lenta. Não recomendado.
- ~10 GB livres em disco.
- **Driver NVIDIA atualizado**: <https://www.nvidia.com/drivers>. Você **não**
  precisa instalar CUDA, Visual Studio nem FFmpeg — o instalador cuida de tudo.
- **Claude Code** instalado e funcionando.

Os modelos de IA (~4 GB no total) baixam sozinhos durante a instalação e na
primeira geração. Depois, tudo funciona offline.

---

## Instalação: extraia o zip e dê dois cliques

O zip traz **tudo**:

| Arquivo | O que é |
|---|---|
| **`INSTALAR-VSL-WINDOWS.bat`** | O instalador. É o único arquivo que você precisa **rodar** (texto aberto: dá para ler no Bloco de Notas o que ele faz) |
| `ffmpeg-win.zip` | FFmpeg 7.1 privado da skill (72 MB) — o instalador usa; você não mexe |
| `vsl-term-swap/` | A skill aberta (código e manuais), para quem quiser ver |
| `INSTALACAO-WINDOWS.md` | Este guia |

1. Botão direito no zip → **Extrair Tudo**. **Não rode de dentro do zip.**

2. **Clique duplo em `INSTALAR-VSL-WINDOWS.bat`.**

   > **Se o SmartScreen bloquear** ("O Windows protegeu o computador"):
   > **Mais informações** → **Executar assim mesmo**. Só na primeira vez.

3. Ele faz tudo sozinho, em 3 passos + 6 etapas:
   - **1/3** confere se a pasta `vsl-term-swap` está ao lado dele;
   - **2/3** copia a skill para `C:\Users\SEU_USUARIO\.claude\skills\`;
   - **3/3** monta o ambiente: **Python 3.12** (instala pelo winget se
     faltar), **FFmpeg 7.1 privado** (do `ffmpeg-win.zip` — ignora qualquer
     FFmpeg que já exista no seu PC), **PyTorch com CUDA** conforme a GPU,
     e as bibliotecas de áudio **uma a uma** (se alguma falhar, a tela diz
     exatamente qual).

   Leva de 10 a 30 minutos na primeira vez. Pode aparecer confirmação do
   winget — aceite.

4. **Se terminar com erro**, feche a janela e **dê dois cliques de novo** —
   ele retoma de onde parou, sem refazer o que já deu certo. A causa mais
   comum é o PATH do Python recém-instalado, que só vale em janela nova.

5. Teste: abra o Claude Code em qualquer pasta e diga:

   > "Preciso trocar um termo num áudio usando a skill vsl-term-swap"

---

## Já instalou antes e recebeu uma versão nova?

Extraia o zip novo e dê dois cliques no `.bat` de novo. Ele sobrescreve a
skill e só *confere* o ambiente já montado — leva 1 a 2 minutos.

---

## Problemas comuns

| Sintoma | Causa e solução |
|---|---|
| SmartScreen bloqueia o .bat | "Mais informações" → "Executar assim mesmo". |
| "FFmpeg privado nao ficou disponivel" | O `ffmpeg-win.zip` não estava na mesma pasta do `.bat` e o download falhou (sem internet/bloqueio). Extraia o zip **inteiro** e rode de novo. |
| "Python não encontrado" após instalar | PATH só vale em janela nova. Feche e rode o `.bat` de novo. |
| Uma biblioteca marcada FALHOU no 5/6 | Rode de novo (retoma só o que falta). Persistindo, mande o print para quem te enviou. |
| Geração de voz lentíssima | Caiu para CPU: driver NVIDIA ausente/velho. Atualize e rode o `.bat` de novo. |
| winget não existe | Windows muito antigo. Instale o "Instalador de Aplicativo" pela Microsoft Store e rode de novo. |
| Antivírus bloqueia downloads | Libere a pasta `.claude\skills\vsl-term-swap` e rode de novo. |

> Você **não** precisa instalar nem remover o FFmpeg do seu PC. Versões antigas
> deste instalador pediam isso; esta usa um FFmpeg próprio e ignora o do sistema.

## O que esperar no uso

Uma VSL de 35 minutos com ~100 frases alteradas leva de 1h a 2h com uma GPU
tipo RTX 3060+. Você recebe: o `.wav` com a **mesma duração exata** do
original — pronto para a timeline —, legendas `.srt` sem gaps e o roteiro final
revisado. O áudio nunca sai do seu computador.
