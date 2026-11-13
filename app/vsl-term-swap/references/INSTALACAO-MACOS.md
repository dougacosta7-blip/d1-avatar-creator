# Instalação no macOS — vsl-term-swap

Guia para quem nunca instalou nada disso. A skill troca palavras faladas num
áudio já gravado (nome de produto, marca) clonando a voz do próprio locutor e
regravando **só as frases alteradas** — o resto do áudio, incluindo música e
efeitos, fica byte a byte igual, com a mesma duração exata. Roda 100% no seu
Mac, sem crédito de API.

## Requisitos

- **Mac com Apple Silicon** (M1, M2, M3, M4...). Mac Intel não é suportado.
- macOS 13 ou mais novo, ~8 GB livres em disco.
- **Claude Code** instalado e funcionando.

Os modelos de IA (voz ~1,2 GB, transcrição ~1,6 GB, separação ~300 MB) baixam
sozinhos na primeira execução. Depois disso, tudo funciona offline.

---

## Caminho rápido (recomendado): o instalador automático

1. Descompacte o zip que você recebeu (clique duplo). Vai aparecer uma pasta
   com o arquivo **`INSTALAR-MAC.command`** e a pasta `vsl-term-swap`.

2. Clique duplo em **`INSTALAR-MAC.command`**.

   > **Se o macOS bloquear** ("não pode ser aberto porque é de um
   > desenvolvedor não identificado"): clique com o **botão direito** no
   > arquivo → **Abrir** → **Abrir** de novo na janela que aparece. Isso só é
   > preciso na primeira vez.
   >
   > Se nem assim abrir, rode no Terminal (Cmd+Espaço, "Terminal"):
   > ```bash
   > xattr -dr com.apple.quarantine ~/Downloads/"VSL Term Swap - Audio"
   > ```
   > (ajuste o caminho se descompactou em outro lugar) e tente de novo.

3. O instalador faz tudo sozinho, nesta ordem:
   - instala o **Homebrew** se faltar — nessa etapa ele **pede a senha do
     Mac** (a senha não aparece enquanto digita; é normal);
   - copia a skill para `~/.claude/skills/`;
   - instala `ffmpeg`, `whisper-cpp` e `rubberband`;
   - monta um Python isolado (não toca no Python do sistema), instala as
     bibliotecas e baixa o modelo de transcrição.

   Leva de 5 a 20 minutos na primeira vez. Ao final aparece **"Tudo pronto"**.
   Se algo falhar, **rode o instalador de novo** — ele retoma de onde parou.

4. Teste: abra o Claude Code em qualquer pasta e diga:

   > "Preciso trocar um termo num áudio usando a skill vsl-term-swap"

   O Claude conduz o resto: pede o arquivo, os termos, mostra o roteiro para
   você conferir e entrega o áudio final com legendas.

---

## Caminho manual (se preferir ver cada passo)

```bash
# 1. Homebrew (pede a senha do Mac)
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

# 2. Ferramentas de áudio
brew install ffmpeg whisper-cpp rubberband

# 3. Copiar a skill (ajuste o caminho de onde você descompactou)
mkdir -p ~/.claude/skills
cp -r ~/Downloads/"VSL Term Swap - Audio"/vsl-term-swap ~/.claude/skills/

# 4. Setup da skill (ambiente Python + modelos)
bash ~/.claude/skills/vsl-term-swap/scripts/setup.sh
```

---

## Problemas comuns no Mac

| Sintoma | Causa e solução |
|---|---|
| ".command não pode ser aberto" | Gatekeeper. Botão direito → Abrir → Abrir. Ou o comando `xattr` mostrado acima. |
| "Homebrew não instalou" | A senha digitada estava errada, ou sem internet. Rode o instalador de novo. |
| `whisper-cli` não encontrado | `brew install whisper-cpp` e rode o setup de novo. |
| Setup falha no meio | Rode de novo — é idempotente, retoma de onde parou. |
| "Esta skill só roda em macOS/arm64" | Mac Intel não é suportado (o motor de voz usa a GPU dos chips Apple). |
| Primeira geração de voz demora | O modelo de voz (~1,2 GB) baixa nessa hora. Só na primeira vez. |

## O que esperar no uso

Uma VSL de 35 minutos com ~100 frases alteradas leva em torno de 1h30 no
total (transcrição, geração com conferência automática frase a frase, emenda
e verificação final). Você recebe: o `.wav` com a mesma duração exata do
original, legendas `.srt` e o roteiro final revisado.
