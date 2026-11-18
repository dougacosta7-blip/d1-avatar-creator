#!/usr/bin/env bash
# Instala tudo que o pipeline precisa. Idempotente: pode rodar de novo sem medo.
set -uo pipefail

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$SKILL_DIR/.venv"
MODEL_DIR="$HOME/.cache/whisper-models"
MODEL="$MODEL_DIR/ggml-large-v3-turbo.bin"

say() { printf "\n\033[1m==> %s\033[0m\n" "$1"; }
ok()  { printf "    \033[32mok\033[0m %s\n" "$1"; }
bad() { printf "    \033[31mFALHOU\033[0m %s\n" "$1"; }

say "0/5  Plataforma"
# O motor de voz (MLX) roda na GPU da Apple e só existe em Apple Silicon.
# Melhor falhar aqui, com explicação, do que 200 linhas adiante sem contexto.
if [ "$(uname -s)" != "Darwin" ]; then
  bad "Esta skill só roda em macOS."
  echo "    Windows e Linux não têm o motor de voz usado aqui (Apple MLX)."
  exit 1
fi
if [ "$(uname -m)" != "arm64" ]; then
  bad "Este instalador é para Mac com Apple Silicon (M1 ou superior)."
  echo "    Detectado: $(uname -m) — provavelmente um Mac Intel."
  echo "    Em Mac Intel, Windows ou Linux use o caminho PyTorch:"
  echo "      Windows: scripts/setup.ps1"
  echo "      Linux/Intel: pip install f5-tts faster-whisper pedalboard resemblyzer \\"
  echo "                       scikit-learn scipy soundfile num2words 'setuptools<82'"
  exit 1
fi
ok "macOS em $(uname -m)"

say "1/5  Ferramentas de linha de comando (Homebrew)"
if ! command -v brew >/dev/null 2>&1; then
  bad "Homebrew não encontrado."
  echo ""
  echo "    Instale com este comando e depois rode este script de novo:"
  echo ""
  echo '      /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
  echo ""
  echo "    Ele pede a senha do Mac e leva alguns minutos."
  exit 1
fi
for pkg in ffmpeg whisper-cpp rubberband; do
  if brew list "$pkg" >/dev/null 2>&1; then ok "$pkg (já instalado)"
  else
    echo "    instalando $pkg..."
    brew install "$pkg" >/dev/null 2>&1 && ok "$pkg" || bad "$pkg"
  fi
done

say "2/5  Python isolado (uv + Python 3.12)"
# 3.13+ ainda quebra várias libs de ML; 3.12 é a versão segura.
if ! command -v uv >/dev/null 2>&1; then
  echo "    instalando uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null 2>&1
  export PATH="$HOME/.local/bin:$PATH"
fi
command -v uv >/dev/null 2>&1 || { bad "uv não instalou"; exit 1; }
[ -d "$VENV" ] || uv venv --python 3.12 "$VENV" >/dev/null 2>&1
ok "ambiente em $VENV"

say "3/5  Bibliotecas Python"
uv pip install --python "$VENV/bin/python" -q \
  f5-tts-mlx resemblyzer scikit-learn scipy soundfile num2words pedalboard \
  demucs torchaudio audio-separator audioread \
  transformers rapidocr-onnxruntime \
  "setuptools<82" \
  && ok "instaladas" || { bad "falha ao instalar"; exit 1; }

say "4/5  Correções de compatibilidade"
# f5-tts-mlx foi escrito para uma versão antiga do MLX: mx.random.normal exige
# ints, e a tupla com numpy-int quebra. Uma linha, sem efeito colateral.
CFM=$(find "$VENV/lib" -name cfm.py -path "*f5_tts_mlx*" 2>/dev/null | head -1)
if [ -n "$CFM" ]; then
  if grep -q "normal((self.num_channels, dur))" "$CFM"; then
    sed -i '' 's/mx\.random\.normal((self\.num_channels, dur))/mx.random.normal((int(self.num_channels), int(dur)))/' "$CFM"
    ok "patch aplicado no f5-tts-mlx"
  else ok "f5-tts-mlx já corrigido"; fi
else bad "cfm.py do f5-tts-mlx não encontrado"; fi
# resemblyzer importa pkg_resources, removido no setuptools 82+.
"$VENV/bin/python" -c "import pkg_resources" >/dev/null 2>&1 \
  && ok "pkg_resources disponível" || bad "pkg_resources ausente (rode: uv pip install --python $VENV/bin/python 'setuptools<82')"

say "5/5  Modelo de transcrição (1.6 GB, só na primeira vez)"
mkdir -p "$MODEL_DIR"
if [ -s "$MODEL" ]; then ok "modelo já baixado"
else
  echo "    baixando..."
  curl -L --progress-bar -o "$MODEL" \
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo.bin" \
    && ok "modelo baixado" || bad "download falhou"
fi

say "Verificação final"
FAIL=0
for c in ffmpeg ffprobe whisper-cli rubberband; do
  command -v "$c" >/dev/null 2>&1 && ok "$c" || { bad "$c"; FAIL=1; }
done
"$VENV/bin/python" -c "
import importlib,sys
for m in ('f5_tts_mlx','resemblyzer','scipy','soundfile','num2words','sklearn','pedalboard'):
    try: importlib.import_module(m)
    except Exception as e: print('    FALHOU',m,e); sys.exit(1)
" && ok "bibliotecas Python" || FAIL=1
[ -s "$MODEL" ] && ok "modelo de transcrição" || { bad "modelo"; FAIL=1; }

if [ "$FAIL" = 0 ]; then
  "$VENV/bin/python" -c "
import sys; sys.path.insert(0,'$SKILL_DIR/scripts')
import backends
for k,v in backends.describe().items(): print(f'    {k}: {v}')
" 2>/dev/null
  printf "\n\033[32mTudo pronto.\033[0m O modelo de voz (~1.2 GB) baixa sozinho na primeira geração.\n\n"
else
  printf "\n\033[31mAlgo falhou acima.\033[0m Resolva o item marcado e rode este script de novo.\n\n"
  exit 1
fi
