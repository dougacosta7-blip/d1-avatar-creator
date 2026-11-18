#!/bin/bash
# ============================================================================
#  D1 Avatar Creator - instalador para macOS
#  Mac com Apple Silicon (M1 ou mais novo): tudo funciona, e a parte Local usa
#  a GPU da Apple. Mac Intel: as abas HEYGEN funcionam; a parte Local não.
#  Pode rodar de novo a qualquer momento: atualiza o app e mantém suas
#  configurações (elas ficam em ~/.d1_avatar_creator).
#
#  Como abrir: clique com o botão direito neste arquivo > Abrir > Abrir.
#  Se o macOS disser que não tem permissão, abra o Terminal e rode:
#      bash "/caminho/para/Instalar no Mac.command"
#
#  Variáveis opcionais: D1_DEST=pasta · D1_LOCAL=S|N · D1_AUTO=1
# ============================================================================
set -u
cd "$(dirname "$0")" || exit 1
PACOTE="$PWD"
ORIG="$PACOTE/app"
DEST="${D1_DEST:-$HOME/Library/Application Support/D1AvatarCreator}"
VPY="$DEST/venv/bin/python"
PKG_URL="https://www.python.org/ftp/python/3.12.10/python-3.12.10-macos11.pkg"

titulo() { printf "\n\033[1m[%s] %s\033[0m\n" "$1" "$2"; }
ok()     { printf "      \033[32mok\033[0m %s\n" "$1"; }
erro()   { printf "\n\033[31mA instalação NÃO terminou:\033[0m %s\n\n" "$1"
           [ -z "${D1_AUTO:-}" ] && read -r -p "Pressione Enter para fechar." _
           exit 1; }

printf "\n==========================================================\n"
printf " D1 Avatar Creator - instalador para macOS\n"
printf "==========================================================\n"
printf " Destino: %s\n" "$DEST"

[ -f "$ORIG/app.py" ] || erro "não achei a pasta \"app\" ao lado deste instalador. Extraia o ZIP inteiro e rode de novo."

# ------------------------------------------------------------------ 1. Python
titulo "1/5" "Python 3.12"
# Precisa de um Python com Tk funcionando (a interface usa Tk). O da Apple
# (/usr/bin/python3) traz um Tk antigo e fica de fora.
serve() {
  [ -x "$1" ] || return 1
  "$1" -c "
import sys, tkinter
assert sys.version_info[:2] in ((3, 12), (3, 13), (3, 11))
assert tuple(int(x) for x in tkinter.Tcl().eval('info patchlevel').split('.')[:2]) >= (8, 6)
" >/dev/null 2>&1
}
achar_python() {
  PY=""
  for c in /Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12 \
           /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12 \
           "$(command -v python3.12 2>/dev/null)" \
           /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13 \
           /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.11; do
    if [ -n "$c" ] && serve "$c"; then PY="$c"; return 0; fi
  done
  return 1
}
if ! achar_python; then
  if command -v brew >/dev/null 2>&1; then
    echo "      instalando pelo Homebrew (python@3.12 e python-tk@3.12)..."
    brew install python@3.12 python-tk@3.12 >/dev/null 2>&1
    achar_python
  fi
fi
if [ -z "$PY" ]; then
  echo "      baixando o instalador oficial do Python 3.12 (45 MB)..."
  PKG="${TMPDIR:-/tmp}/python-3.12.10-macos11.pkg"
  if curl -L --fail --progress-bar -o "$PKG" "$PKG_URL"; then
    echo "      O instalador do Python vai abrir. Clique em Continuar até o fim;"
    echo "      esta janela segue sozinha quando ele fechar."
    open -W "$PKG"
    achar_python
  fi
fi
[ -n "$PY" ] || erro "não consegui instalar o Python 3.12. Baixe em https://www.python.org/downloads/release/python-31210/ (macOS 64-bit universal2 installer), instale e rode este instalador de novo."
ok "$PY"

# ---------------------------------------------------------------- 2. Arquivos
titulo "2/5" "Copiando o app"
mkdir -p "$DEST" || erro "não consegui criar $DEST"
# rsync mantém o venv e o ambiente Local que já existirem no destino
rsync -a --exclude venv --exclude .venv --exclude __pycache__ --exclude ffmpeg-win \
      "$ORIG/" "$DEST/" || erro "não consegui copiar os arquivos para $DEST"
# arquivos vindos de um ZIP baixado chegam marcados como "da internet"
xattr -dr com.apple.quarantine "$DEST" 2>/dev/null
ok "copiado"

# ------------------------------------------------- 3. Ambiente e bibliotecas
titulo "3/5" "Ambiente Python e bibliotecas (1 a 3 minutos na primeira vez)"
if [ ! -x "$VPY" ]; then
  "$PY" -m venv "$DEST/venv" || erro "não consegui criar o ambiente Python em $DEST/venv"
fi
"$VPY" -m pip install --upgrade pip -q --disable-pip-version-check
"$VPY" -m pip install -q --disable-pip-version-check -r "$DEST/requirements.txt" \
  || erro "a instalação das bibliotecas falhou. Confira a internet e rode de novo."
"$VPY" -c "import customtkinter, PIL, tkinterdnd2, imageio_ffmpeg, just_playback, tinytag, truststore, tkinter" \
  || erro "alguma biblioteca não carregou. Apague a pasta $DEST/venv e rode de novo."
"$VPY" -m py_compile "$DEST/app.py" || erro "o arquivo do app está corrompido. Baixe o pacote de novo."
ok "bibliotecas instaladas"

# ---------------------------------------------------------------- 4. Atalhos
titulo "4/5" "Atalhos"
if [ -n "${D1_AUTO:-}" ]; then
  ok "pulado (D1_AUTO)"
else
  LANCADOR="$DEST/abrir.sh"
  cat > "$LANCADOR" <<EOF
#!/bin/bash
cd "$DEST" && exec "$VPY" "$DEST/app.py"
EOF
  chmod +x "$LANCADOR"
  # atalho simples, que sempre funciona: um .command na Mesa
  ATALHO="$HOME/Desktop/D1 Avatar Creator.command"
  cat > "$ATALHO" <<EOF
#!/bin/bash
nohup "$LANCADOR" >/dev/null 2>&1 &
sleep 1
osascript -e 'tell application "Terminal" to close (every window whose name contains "D1 Avatar Creator")' >/dev/null 2>&1 &
EOF
  chmod +x "$ATALHO"
  ok "Mesa: D1 Avatar Creator.command"
  # app de verdade em ~/Applications (aparece no Launchpad e no Spotlight)
  mkdir -p "$HOME/Applications"
  APPB="$HOME/Applications/D1 Avatar Creator.app"
  rm -rf "$APPB"
  if osacompile -o "$APPB" -e "do shell script \"nohup '$LANCADOR' >/dev/null 2>&1 &\"" >/dev/null 2>&1; then
    ok "Aplicativos do usuário: D1 Avatar Creator.app"
  fi
fi
echo "v6.6.2" > "$DEST/instalado.txt"

# ------------------------------------------------------------ 5. Parte Local
titulo "5/5" "Parte Local (abas VSL, Legenda e Demucs)"
echo "      As abas HEYGEN (Estúdio, Voz, Traduzir, Limpar fala) já funcionam:"
echo "      elas rodam na HeyGen e não dependem do seu computador."
SKILL="$HOME/.claude/skills/vsl-term-swap"
[ -f "$SKILL/scripts/vsl.py" ] || SKILL="$DEST/vsl-term-swap"
RESP="${D1_LOCAL:-}"
if [ -x "$SKILL/.venv/bin/python" ]; then
  ok "a parte Local já está instalada neste Mac"
elif [ "$(uname -m)" != "arm64" ]; then
  echo "      Este Mac é Intel: a parte Local precisa de Apple Silicon (M1 ou mais"
  echo "      novo). As abas HEYGEN funcionam normalmente."
else
  echo "      As abas LOCAL rodam neste Mac, na GPU da Apple. Precisam do Homebrew"
  echo "      e de uns 6 GB de download (10 a 30 minutos)."
  if [ -z "$RESP" ] && [ -z "${D1_AUTO:-}" ]; then
    read -r -p "      Instalar a parte Local agora? [s/N] " RESP
  fi
  case "$RESP" in
    s|S|sim|Sim|SIM)
      if bash "$SKILL/scripts/setup.sh"; then ok "parte Local instalada"
      else
        echo "      A parte Local não terminou. O app funciona sem ela (abas HEYGEN)."
        echo "      Para tentar de novo: abra o app, aba VSL, botão \"Instalar ambiente\"."
      fi ;;
    *) echo "      Tudo bem. Quando quiser: abra o app, aba VSL, botão \"Instalar ambiente\"." ;;
  esac
fi

printf "\n==========================================================\n"
printf " Pronto. Abra pelo atalho \"D1 Avatar Creator\" na Mesa.\n"
printf " Na primeira vez, clique em Conectar e entre na conta HeyGen.\n"
printf "==========================================================\n\n"
if [ -z "${D1_AUTO:-}" ]; then
  read -r -p "Abrir o app agora? [S/n] " ABRIR
  case "$ABRIR" in n|N|nao|não) ;; *) nohup "$DEST/abrir.sh" >/dev/null 2>&1 & ;; esac
fi
exit 0
