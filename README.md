# D1 Avatar Creator

App de desktop para gerar vídeos de avatar na HeyGen (foto + áudio → vídeo), gerar e trocar vozes, traduzir vídeos e, na parte Local, trocar termos numa locução, legendar e separar voz de fundo sem gastar crédito.

## Instalar

Baixe o ZIP da [última versão](../../releases/latest) e extraia tudo numa pasta.

**Windows 10/11** (placa NVIDIA, AMD ou nenhuma): dois cliques em `Instalar no Windows.bat`. Se aparecer "O Windows protegeu o computador", clique em "Mais informações" e em "Executar assim mesmo".

**Mac**: botão direito em `Instalar no Mac.command` > Abrir > Abrir. Se o macOS recusar, abra o Terminal, digite `bash` e um espaço, arraste o arquivo para a janela e aperte Enter.

O instalador instala o Python 3.12 se faltar, copia o app, instala as bibliotecas e cria o atalho. Rodar de novo com um pacote mais novo atualiza o app e mantém login, configurações e histórico (ficam na pasta `.d1_avatar_creator` do usuário, fora deste repositório).

## O que precisa de placa de vídeo

| Abas | Onde roda | Placa de vídeo |
| --- | --- | --- |
| **HEYGEN**: Estúdio, Voz, Traduzir, Limpar fala, Fila, Consumo | Na HeyGen, com os créditos do seu plano | Não usa |
| **LOCAL**: VSL, Legenda, Demucs | No seu computador, sem crédito | Usa |

A parte Local tem de 6 a 10 GB e pode ser instalada depois, pelo botão "Instalar ambiente" da aba VSL.

- NVIDIA: usa a placa (CUDA).
- AMD Radeon RX 7000 e RX 9000: usa a placa (ROCm; driver Adrenalin atualizado). A transcrição da aba Legenda roda no processador.
- Outras placas ou sem placa: roda no processador, mais lento.
- Mac com Apple Silicon: usa a GPU da Apple; precisa do [Homebrew](https://brew.sh).
- Mac Intel: só as abas HEYGEN.

## O que tem aqui

| Caminho | O que é |
| --- | --- |
| `app/app.py` | O app inteiro, num arquivo só |
| `app/fonts/`, `app/icon.ico` | Fontes da interface (licença OFL) e ícone |
| `app/requirements.txt` | Bibliotecas do app |
| `app/vsl-term-swap/` | A parte Local e os instaladores dela (`scripts/setup.ps1`, `scripts/setup.sh`) |
| `Instalar no Windows.bat`, `Instalar no Mac.command` | Instaladores |
| `montar-pacote.py` | Recopia o app instalado neste computador para `app/` e gera o ZIP da versão |

## Publicar uma versão nova

1. Rode `py montar-pacote.py` (atualiza `app/` e gera `D1-Avatar-Creator-<versão>.zip`).
2. Faça o commit e envie para o GitHub.
3. Crie a release com o ZIP: `gh release create v<versão> D1-Avatar-Creator-<versão>.zip`.

O instalador de Mac ainda não foi testado num Mac de verdade.
