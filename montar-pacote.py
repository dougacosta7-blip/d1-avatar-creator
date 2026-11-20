# Monta o pacote de instalação a partir do app instalado NESTE computador.
# Rode de novo sempre que o app mudar:
#     py "montar-pacote.py"
# Resultado: a pasta "app" atualizada e o arquivo D1-Avatar-Creator-<versão>.zip
# ao lado deste script, pronto para mandar para outro computador.
#
# Não entram no pacote: login, configurações, histórico de consumo (ficam em
# ~/.d1_avatar_creator), ambientes Python (venv, .venv) nem backups do app.
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
APP = Path(os.environ.get("LOCALAPPDATA", "")) / "D1AvatarCreator"
if not (APP / "app.py").exists():          # macOS
    APP = Path.home() / "Library" / "Application Support" / "D1AvatarCreator"
if not (APP / "app.py").exists():
    sys.exit("Não achei o app instalado neste computador.")

# a parte Local: a que está na pasta do app instalado (desde a 6.9 é ela que o
# app usa e é nela que entram as correções); só na falta, a da pasta de skills
SKILLS = [APP / "vsl-term-swap", Path.home() / ".claude" / "skills" / "vsl-term-swap"]
SKILL = next((d for d in SKILLS if (d / "scripts" / "vsl.py").exists()), None)

REQUISITOS = """\
# Bibliotecas do D1 Avatar Creator (a parte Local tem instalação própria).
customtkinter>=6.0,<7
pillow>=11
tkinterdnd2>=0.6
imageio-ffmpeg>=0.6
just_playback>=1.0
tinytag>=2.3
truststore>=0.10
certifi
"""
FORA = {"venv", ".venv", "__pycache__", "ffmpeg-win", ".git", "work", "saida"}


def copiar_arvore(origem: Path, destino: Path) -> int:
    n = 0
    for raiz, pastas, arquivos in os.walk(origem):
        pastas[:] = [p for p in pastas if p not in FORA]
        for a in arquivos:
            if a.endswith((".pyc", ".log")):
                continue
            # cópias de segurança dos scripts e o modelo de rosto do inversor
            # (3,7 MB; o app baixa sozinho no primeiro uso) ficam de fora
            if ".backup." in a or a.endswith((".task", ".baixando")):
                continue
            src = Path(raiz) / a
            dst = destino / src.relative_to(origem)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            n += 1
    return n


versao = re.search(r'^APP_VERSION = "([^"]+)"', (APP / "app.py").read_text("utf-8"),
                   re.M).group(1)
saida = AQUI / "app"
if saida.exists():
    shutil.rmtree(saida)
saida.mkdir()
shutil.copy2(APP / "app.py", saida / "app.py")
shutil.copy2(APP / "icon.ico", saida / "icon.ico")
n = 2 + copiar_arvore(APP / "fonts", saida / "fonts")
(saida / "requirements.txt").write_text(REQUISITOS, "utf-8")
if SKILL:
    n += copiar_arvore(SKILL, saida / "vsl-term-swap")
    print(f"parte Local: {SKILL}")
else:
    print("AVISO: a pasta vsl-term-swap não foi encontrada; o pacote sai sem a parte Local.")
print(f"app {versao}: {n} arquivos em {saida}")

# o .bat precisa de fim de linha do Windows; os scripts de Mac, do Unix
for nome, fim in (("Instalar no Windows.bat", b"\r\n"), ("Instalar no Mac.command", b"\n")):
    p = AQUI / nome
    dados = p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", fim)
    p.write_bytes(dados)
for sh in saida.rglob("*.sh"):
    sh.write_bytes(sh.read_bytes().replace(b"\r\n", b"\n"))

# o instalador novo grava a versão certa no arquivo instalado.txt
for nome in ("Instalar no Windows.bat", "Instalar no Mac.command"):
    p = AQUI / nome
    t = p.read_bytes()
    t2 = re.sub(rb"echo (\"?)v[\d.]+(\"?)", lambda m: b"echo " + m.group(1) + b"v"
                + versao.encode() + m.group(2), t)
    if t2 != t:
        p.write_bytes(t2)

zip_path = AQUI / f"D1-Avatar-Creator-{versao}.zip"
if zip_path.exists():
    zip_path.unlink()
raiz_zip = f"D1-Avatar-Creator-{versao}"
EXEC = (".command", ".sh")
with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    itens = [AQUI / "Instalar no Windows.bat", AQUI / "Instalar no Mac.command",
             AQUI / "LEIA-ME.txt"] + sorted(p for p in saida.rglob("*") if p.is_file())
    for p in itens:
        info = zipfile.ZipInfo(f"{raiz_zip}/{p.relative_to(AQUI).as_posix()}")
        info.compress_type = zipfile.ZIP_DEFLATED
        info.create_system = 3              # Unix: o Mac respeita a permissão
        modo = 0o755 if p.suffix in EXEC else 0o644
        info.external_attr = (0o100000 | modo) << 16
        info.date_time = __import__("time").localtime(p.stat().st_mtime)[:6]
        z.writestr(info, p.read_bytes())
print(f"pacote: {zip_path} ({zip_path.stat().st_size / 1e6:.1f} MB, {len(itens)} arquivos)")
