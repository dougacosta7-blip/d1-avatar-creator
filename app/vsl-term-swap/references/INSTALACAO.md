# Instalação do vsl-term-swap

Guia para quem nunca instalou nada disso. Siga na ordem — cada etapa depende da
anterior. Ao final, a skill roda 100% no seu computador, sem consumir crédito
de nenhuma API.

## O que essa skill faz

Troca palavras faladas dentro de um áudio já gravado (nome de produto, marca,
termo) clonando a voz do próprio locutor e regravando **só as frases
alteradas**. O resto do áudio — incluindo música e efeitos — permanece byte a
byte igual ao original, com a mesma duração exata, para o arquivo voltar à sua
timeline de edição sem quebrar o sincronismo.

## O que você precisa

| | Mínimo |
|---|---|
| **Mac** | Apple Silicon (M1 ou superior), macOS 13+, ~8 GB livres em disco |
| **Windows** | GPU NVIDIA com 6 GB+ de VRAM, Windows 10/11, ~10 GB livres |
| **Ambos** | Claude Code instalado e funcionando |

> **Windows sem GPU NVIDIA:** funciona, mas a geração de voz fica 10 a 25x
> mais lenta — uma VSL longa levaria horas. Não recomendado.
>
> **Mac Intel:** não suportado pelo instalador automático (o motor de voz usa
> a GPU dos chips Apple Silicon).

Os modelos de IA (voz ~1,2 GB, transcrição ~1,6 GB, separação ~300 MB) baixam
sozinhos na primeira execução. Depois disso, tudo roda offline.

---

## Instalação no Mac (Apple Silicon)

### 1. Instale o Homebrew (se ainda não tiver)

Abra o **Terminal** (Cmd+Espaço, digite "Terminal") e cole:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

Digite sua senha quando pedir (ela não aparece na tela — é normal). Ao
terminar, o instalador mostra 2-3 linhas começando com `echo` para adicionar o
Homebrew ao PATH — copie e rode essas linhas também.

### 2. Instale as ferramentas de áudio

```bash
brew install ffmpeg whisper-cpp rubberband
```

### 3. Instale a skill

Copie a pasta `vsl-term-swap` para a pasta de skills do Claude Code:

```bash
mkdir -p ~/.claude/skills
cp -r vsl-term-swap ~/.claude/skills/
```

(Se você recebeu um `.zip`, descompacte antes: clique duplo no arquivo.)

### 4. Rode o instalador da skill

```bash
bash ~/.claude/skills/vsl-term-swap/scripts/setup.sh
```

Ele cria um ambiente Python isolado (não toca no Python do sistema), instala
as bibliotecas, aplica correções de compatibilidade e baixa o modelo de
transcrição. Leva de 5 a 15 minutos na primeira vez. Ao final deve aparecer
**"Tudo pronto."** — se aparecer erro, rode de novo: ele retoma de onde parou.

### 5. Teste

Abra o Claude Code em qualquer pasta e diga:

> "Preciso trocar um termo num áudio usando a skill vsl-term-swap"

O Claude assume a partir daí — ele pede o arquivo, os termos, e conduz o
processo inteiro conferindo cada etapa com você.

---

## Instalação no Windows

### 1. Instale as ferramentas base

Abra o **PowerShell como Administrador** (botão direito no menu Iniciar →
"Terminal (Admin)") e rode:

```powershell
winget install Python.Python.3.12
winget install Gyan.FFmpeg.Shared.6
```

> **Atenção à versão do FFmpeg:** precisa ser a **6** (ou 4/5/7), e da
> variante **Shared**. O FFmpeg 8 não funciona — o motor de voz falha com uma
> mensagem confusa sobre `libavutil`. Se você já tem FFmpeg 8 instalado,
> desinstale antes (`winget uninstall Gyan.FFmpeg`) ou instale o 6 por cima.

Feche e reabra o PowerShell depois de instalar (para o PATH atualizar).

### 2. Instale o driver NVIDIA atualizado

Baixe em <https://www.nvidia.com/drivers> o driver mais recente para sua
placa. O instalador da skill detecta a GPU e instala o PyTorch com CUDA
sozinho — você não precisa instalar CUDA separadamente.

### 3. Instale a skill

Copie a pasta `vsl-term-swap` para `C:\Users\SEU_USUARIO\.claude\skills\`:

```powershell
mkdir "$env:USERPROFILE\.claude\skills" -Force
Copy-Item -Recurse vsl-term-swap "$env:USERPROFILE\.claude\skills\"
```

### 4. Rode o instalador da skill

```powershell
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\.claude\skills\vsl-term-swap\scripts\setup.ps1"
```

Leva de 10 a 25 minutos na primeira vez (o PyTorch com CUDA é grande). Ao
final deve aparecer a verificação com tudo **OK**. Se falhar, leia a linha
vermelha — as causas comuns são FFmpeg 8 (troque pela versão 6) e antivírus
bloqueando o download dos modelos (libere e rode de novo).

### 5. Teste

Igual ao Mac: abra o Claude Code e peça a troca de termo. O download do modelo
de voz (~1,2 GB) acontece na primeira geração.

---

## Como usar (o fluxo em 2 minutos)

Você não precisa decorar comandos — o Claude conduz. Mas é útil saber o que
ele vai fazer e o que ele vai te perguntar:

1. **Você entrega**: o áudio (pode ser o master mixado, com música e efeitos —
   não precisa separar nada) e as trocas ("GL Patch → Sugar Reset",
   "boxes → bottles").
2. **Ele transcreve e te mostra o roteiro** para você conferir nomes e números.
3. **Ele levanta as frases onde a troca quebra o sentido** (ex.: trocar
   "adesivo" por "gotas" numa frase que diz "cole no braço") e propõe
   reescritas. Você aprova.
4. **Ele gera, confere cada frase por transcrição automática, emenda e
   verifica** — e te entrega o `.wav` com a mesma duração exata do original,
   mais legendas `.srt` e o roteiro final.

Tempo típico: uma VSL de 35 min com ~100 frases alteradas leva em torno de
1h30 no Mac (geração + verificações).

## Problemas comuns

| Sintoma | Causa e solução |
|---|---|
| `libavutil` ausente (Windows) | FFmpeg 8 instalado. Troque pela versão 6 Shared (passo 1). |
| Geração lentíssima (Windows) | Sem GPU NVIDIA — o motor caiu para CPU. Confira o driver. |
| `whisper-cli` não encontrado (Mac) | Rode `brew install whisper-cpp` e depois o setup de novo. |
| Instalador falha no meio | Rode de novo — ele é idempotente e retoma de onde parou. |
| Voz clonada com música de fundo | Você entregou um stem com vazamento. Entregue o master mixado e deixe a skill separar internamente. |
| Antivírus bloqueia downloads | Libere a pasta `.claude\skills\vsl-term-swap` e rode o setup de novo. |
