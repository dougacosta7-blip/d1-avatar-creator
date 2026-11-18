# Instalador para Windows. Rode no PowerShell:
#   powershell -ExecutionPolicy Bypass -File setup.ps1
# Idempotente: pode rodar de novo sem medo.

$ErrorActionPreference = "Continue"
$SkillDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Venv     = Join-Path $SkillDir ".venv"
$VenvPy   = Join-Path $Venv "Scripts\python.exe"

function Say($m) { Write-Host "`n==> $m" -ForegroundColor White -BackgroundColor DarkBlue }
function OK($m)  { Write-Host "    ok $m" -ForegroundColor Green }
function Bad($m) { Write-Host "    FALHOU $m" -ForegroundColor Red }

$fail = 0

$winget = Get-Command winget -ErrorAction SilentlyContinue

function Try-Winget($id, $extra, $nome) {
  # winget vem de fabrica no Windows 10/11. Instalar por aqui evita mandar a
  # pessoa cacar instalador no navegador e marcar "Add to PATH" na mao.
  if (-not $winget) { return $false }
  Write-Host "    instalando $nome via winget (pode pedir confirmacao)..."
  # $args e variavel reservada do PowerShell; usar outro nome evita surpresa
  $wargs = @("install","--id",$id,"-e","--accept-package-agreements","--accept-source-agreements")
  if ($extra) { $wargs += $extra }
  & winget @wargs | Out-Null
  # o PATH da sessao atual nao atualiza sozinho depois do winget
  $env:Path = [Environment]::GetEnvironmentVariable("Path","Machine") + ";" +
              [Environment]::GetEnvironmentVariable("Path","User")
  return $true
}

Say "1/6  Python"
$py = Get-Command py -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command python -ErrorAction SilentlyContinue }
if (-not $py) {
  Bad "Python nao encontrado."
  if (Try-Winget "Python.Python.3.12" $null "Python 3.12") {
    $py = Get-Command py -ErrorAction SilentlyContinue
    if (-not $py) { $py = Get-Command python -ErrorAction SilentlyContinue }
  }
}
if (-not $py) {
  Bad "Nao consegui instalar o Python automaticamente."
  Write-Host "    Baixe o Python 3.12 em https://www.python.org/downloads/"
  Write-Host "    Marque 'Add Python to PATH', feche o PowerShell, abra de novo"
  Write-Host "    e rode este script outra vez."
  exit 1
}
OK "$($py.Source)"

Say "2/6  FFmpeg (privado da skill)"
# Nao dependemos do FFmpeg da maquina: cada PC tem uma versao, e a 8+ quebra o
# torchcodec (motor de voz) com um erro que nao explica o motivo. A skill usa
# um FFmpeg 7.1 PROPRIO em <skill>\ffmpeg-win, que o codigo poe na frente do
# PATH em tempo de execucao. Fonte: ffmpeg-win.zip ao lado do instalador
# (vem no pacote) ou, na falta dele, download do build fixado (BtbN 7.1.5).
$FfDir = Join-Path $SkillDir "ffmpeg-win"
$FfExe = Join-Path $FfDir "bin\ffmpeg.exe"
if (-not (Test-Path $FfExe)) {
  $zip = $null
  if ($env:VTS_PKG_DIR) {
    $cand = Join-Path $env:VTS_PKG_DIR "ffmpeg-win.zip"
    if (Test-Path $cand) { $zip = $cand; Write-Host "    usando ffmpeg-win.zip do pacote" }
  }
  if (-not $zip) {
    $zip = Join-Path $env:TEMP "vts_ffmpeg_win.zip"
    Write-Host "    baixando FFmpeg 7.1 (72 MB)..."
    # Os autobuilds do BtbN sao apagados com o tempo; o release do Gyan
    # (mesma serie 7.1, build "shared") fica de reserva.
    $urls = @(
      "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-07-31-14-10/ffmpeg-n7.1.5-12-g1fdbca85aa-win64-gpl-shared-7.1.zip",
      "https://github.com/GyanD/codexffmpeg/releases/download/7.1.1/ffmpeg-7.1.1-full_build-shared.zip"
    )
    $baixou = $false
    foreach ($url in $urls) {
      try { Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing; $baixou = $true; break }
      catch { Write-Host "    endereco indisponivel, tentando o proximo..." }
    }
    if (-not $baixou) { Bad "download do FFmpeg falhou"; $fail = 1; $zip = $null }
  }
  if ($zip -and (Test-Path $zip)) {
    $tmpx = Join-Path $env:TEMP "vts_ffmpeg_x"
    if (Test-Path $tmpx) { Remove-Item -Recurse -Force $tmpx }
    Expand-Archive -LiteralPath $zip -DestinationPath $tmpx -Force
    $exe = Get-ChildItem -Path $tmpx -Recurse -Filter ffmpeg.exe | Select-Object -First 1
    if ($exe) {
      $root = Split-Path -Parent (Split-Path -Parent $exe.FullName)
      if (Test-Path $FfDir) { Remove-Item -Recurse -Force $FfDir }
      Move-Item -Path $root -Destination $FfDir
    }
    Remove-Item -Recurse -Force $tmpx -ErrorAction SilentlyContinue
  }
}
if (Test-Path $FfExe) {
  $ver = (& $FfExe -version 2>&1 | Select-Object -First 1)
  if ($ver -match "version\s+n?(\d+)") { OK "FFmpeg $($Matches[1]) privado em $FfDir" } else { OK "FFmpeg privado em $FfDir" }
  # o setup em si tambem precisa dele (ffmpeg nas etapas seguintes)
  $env:Path = (Join-Path $FfDir "bin") + ";" + $env:Path
} else {
  Bad "FFmpeg privado nao ficou disponivel."
  Write-Host "    Coloque o ffmpeg-win.zip ao lado do instalador (vem no pacote) e rode de novo."
  exit 1
}

Say "3/6  Ambiente Python isolado"
# Forca 3.12: em 3.13+ varios pacotes de audio ainda nao publicam wheel e o
# pip tenta COMPILAR - o que exige Visual C++ e falha na maquina do usuario.
$py312 = $null
& py -3.12 --version *> $null
if ($LASTEXITCODE -eq 0) { $py312 = "py" }
if (-not $py312) {
  Try-Winget "Python.Python.3.12" $null "Python 3.12" | Out-Null
  & py -3.12 --version *> $null
  if ($LASTEXITCODE -eq 0) { $py312 = "py" }
}
# Venv de versao errada (criado numa rodada anterior com o Python default,
# ex. 3.13) e RECRIADO: os pacotes de audio nao teriam wheel e o pip cairia
# em compilacao. So recria se o 3.12 estiver disponivel.
if ((Test-Path $VenvPy) -and $py312) {
  $vver = (& $VenvPy -c "import sys; print(sys.version_info.minor)" 2>$null)
  if ($vver -ne "12") {
    Write-Host "    venv existente usa Python 3.$vver - recriando com 3.12..."
    Remove-Item -Recurse -Force $Venv
  }
}
if (-not (Test-Path $VenvPy)) {
  if ($py312) { & py -3.12 -m venv $Venv } else { & $py.Source -m venv $Venv }
}
if (-not (Test-Path $VenvPy)) { Bad "nao consegui criar o ambiente"; exit 1 }
& $VenvPy -m pip install --upgrade pip -q
OK "$Venv"

Say "4/6  PyTorch"
$cuda = $false
$nv = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if ($nv) { & nvidia-smi | Out-Null; if ($LASTEXITCODE -eq 0) { $cuda = $true } }

# Placa AMD Radeon: PyTorch com ROCm para Windows, publicado pela AMD com um
# pacote por familia de GPU (gfx). Conferido em 23/10/2026: torch 2.12.0 +
# ROCm 7.14.1 para Python 3.12 no indice whl-multi-arch, com pacotes de
# gfx1200/1201 (RX 9000) e gfx1100/1101/1102 (RX 7000). Exige driver
# Adrenalin recente. O torch ROCm usa o mesmo nome de dispositivo "cuda".
$amdGfx = $null; $amdNome = $null
if (-not $cuda) {
  $placas = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | ForEach-Object { $_.Name })
  foreach ($n in $placas) {
    if     ($n -match "RX\s*90[78]0")   { $amdGfx = "gfx1201" }
    elseif ($n -match "RX\s*90[56]0")   { $amdGfx = "gfx1200" }
    elseif ($n -match "RX\s*7900")      { $amdGfx = "gfx1100" }
    elseif ($n -match "RX\s*7[78]00")   { $amdGfx = "gfx1101" }
    elseif ($n -match "RX\s*7600")      { $amdGfx = "gfx1102" }
    if ($amdGfx) { $amdNome = $n; break }
  }
}
$RocmIdx = "https://repo.amd.com/rocm/whl-multi-arch/"
$RocmVer = "7.14.1"
$TorchVer = "2.12.0+rocm$RocmVer"
$AudioVer = "2.11.0+rocm$RocmVer"
$script:pipExtra = @()
$rocmOk = $false
if ($amdGfx) {
  Write-Host "    GPU AMD detectada ($amdNome, $amdGfx) - instalando PyTorch ROCm $RocmVer (~4 GB)..."
  & $VenvPy -m pip install -q --index-url $RocmIdx --extra-index-url "https://pypi.org/simple" `
      "rocm[libraries,device-$amdGfx]==$RocmVer" "torch[device-$amdGfx]==$TorchVer" "torchaudio==$AudioVer"
  if ($LASTEXITCODE -eq 0) {
    # Ryzen com video integrado: o torch pode escolher o iGPU (device 0) e
    # falhar com "invalid device image". Descobre o indice da placa dedicada e
    # grava um sitecustomize no ambiente, que fixa HIP_VISIBLE_DEVICES antes
    # de o torch carregar - vale para todo programa que usa este Python.
    $sondagem = @'
import torch, sys
if not (torch.cuda.is_available() and torch.version.hip):
    print("SEM_GPU"); sys.exit(0)
melhor, mem = 0, -1
for i in range(torch.cuda.device_count()):
    p = torch.cuda.get_device_properties(i)
    integrado = "graphics" in p.name.lower() and "rx" not in p.name.lower()
    if not integrado and p.total_memory > mem:
        melhor, mem = i, p.total_memory
print(f"{torch.cuda.device_count()}|{melhor}|{torch.cuda.get_device_name(melhor)}")
'@
    $tmpS = Join-Path $env:TEMP "vts_gpu.py"
    Set-Content -Path $tmpS -Value $sondagem -Encoding UTF8
    $resp = (& $VenvPy $tmpS 2>$null | Select-Object -Last 1)
    Remove-Item $tmpS -ErrorAction SilentlyContinue
    if ($resp -and $resp -ne "SEM_GPU") {
      $partes = $resp.Split("|")
      $sp = (& $VenvPy -c "import site; print(site.getsitepackages()[-1])")
      if ([int]$partes[0] -gt 1) {
        Set-Content -Path (Join-Path $sp "sitecustomize.py") -Encoding UTF8 -Value @"
# Gravado pelo instalador da parte Local: usa a placa dedicada, nao o video integrado.
import os
os.environ.setdefault("HIP_VISIBLE_DEVICES", "$($partes[1])")
"@
        Write-Host "    mais de uma GPU: fixada a placa $($partes[2]) (indice $($partes[1]))"
      }
      # teste real: um calculo na placa
      & $VenvPy -c "import torch; x = torch.randn(256, 256, device='cuda'); print('    teste na GPU:', float((x @ x).sum()) == float((x @ x).sum()))"
      if ($LASTEXITCODE -eq 0) { $rocmOk = $true; OK "PyTorch ROCm na $($partes[2])" }
    }
  }
  if ($rocmOk) {
    # Daqui em diante nenhum pacote pode trocar o torch da AMD pelo do PyPI.
    # torchcodec 0.16 e a ultima com compatibilidade declarada para torch >=2.11.
    $Constr = Join-Path $Venv "constraints-rocm.txt"
    Set-Content -Path $Constr -Encoding ASCII -Value "torch==$TorchVer`ntorchaudio==$AudioVer`ntorchcodec<=0.16"
    $script:pipExtra = @("-c", $Constr, "--extra-index-url", $RocmIdx)
  } else {
    Write-Host "    PyTorch ROCm nao funcionou nesta maquina; voltando para CPU." -ForegroundColor Yellow
    Write-Host "    Confira se o driver AMD Adrenalin esta atualizado e rode de novo." -ForegroundColor Yellow
  }
}
if ($rocmOk) {
  # ja instalado acima
} elseif ($cuda) {
  # RTX 50xx (Blackwell) so roda com o PyTorch cu128; as demais ficam no cu124.
  $gpu = (& nvidia-smi --query-gpu=name --format=csv,noheader 2>$null | Select-Object -First 1)
  $cu = "cu124"
  if ($gpu -match "RTX\s*50\d\d") { $cu = "cu128" }
  Write-Host "    GPU NVIDIA detectada ($gpu) - instalando PyTorch $cu (~3 GB)..."
  & $VenvPy -m pip install -q torch torchaudio --index-url "https://download.pytorch.org/whl/$cu"
  if ($LASTEXITCODE -eq 0) { OK "PyTorch com CUDA" } else { Bad "PyTorch CUDA"; $fail = 1 }
} else {
  Write-Host "    Nenhuma GPU NVIDIA ou AMD compativel - instalando PyTorch em CPU."
  Write-Host "    AVISO: em CPU a geracao de voz fica 10-25x mais lenta." -ForegroundColor Yellow
  # --force-reinstall: se a tentativa ROCm deixou um torch quebrado, troca
  & $VenvPy -m pip install -q --force-reinstall torch torchaudio
  if ($LASTEXITCODE -eq 0) { OK "PyTorch (CPU)" } else { Bad "PyTorch"; $fail = 1 }
}

Say "5/6  Bibliotecas"
# Em ETAPAS INDEPENDENTES: num unico "pip install", a falha de um pacote
# derruba todos (aconteceu em maquina real - o webrtcvad sem wheel matou a
# instalacao inteira e ate o numpy ficou faltando).
#
# webrtcvad (dependencia do resemblyzer) nao publica wheel para Windows e
# exigiria o Visual C++ Build Tools para compilar. O fork webrtcvad-wheels
# entrega o MESMO modulo ja compilado; por isso o resemblyzer entra com
# --no-deps e as dependencias reais dele entram explicitas.
function PipStep($nome, $args2) {
  Write-Host "    instalando $nome..."
  $extra = @($script:pipExtra)
  & $VenvPy -m pip install -q @args2 @extra
  if ($LASTEXITCODE -eq 0) { OK $nome } else { Bad $nome; $script:fail = 1 }
}
PipStep "base numerica"        @("numpy","scipy","soundfile","num2words","scikit-learn","setuptools<82")
PipStep "pedalboard"           @("pedalboard")
PipStep "webrtcvad (wheel)"    @("webrtcvad-wheels")
PipStep "librosa"              @("librosa","typing-extensions")
PipStep "resemblyzer"          @("resemblyzer","--no-deps")
# av<19: o PyAV 19 tirou o metadata_errors que o faster-whisper 1.2.1 ainda passa
PipStep "faster-whisper"       @("faster-whisper","av<19")
# faster-whisper (CTranslate2) usa placa NVIDIA; em AMD a transcricao roda no
# processador, e so a regravacao de voz e a separacao usam a placa.
PipStep "demucs"               @("demucs")
PipStep "audio-separator"      @("audio-separator","audioread")
PipStep "f5-tts"               @("f5-tts")
# troca de potes no video (potes.py): modelo de imagem DINOv2 e leitura das legendas (OCR)
PipStep "troca de potes"       @("transformers","rapidocr-onnxruntime")

if ($rocmOk) {
  # alguma biblioteca pode ter trocado o torch da AMD pelo comum do PyPI
  & $VenvPy -c "import torch, sys; sys.exit(0 if torch.version.hip and torch.cuda.is_available() else 1)"
  if ($LASTEXITCODE -eq 0) { OK "torch da AMD preservado" }
  else { Bad "o torch da AMD foi substituido; apague a pasta .venv e rode de novo"; $fail = 1 }
}

Say "6/6  Verificacao"
$check = @'
import importlib, sys
falta = []
for m in ("f5_tts", "faster_whisper", "pedalboard", "resemblyzer",
          "scipy", "soundfile", "num2words", "sklearn", "torch"):
    try: importlib.import_module(m)
    except Exception as e: falta.append(f"{m}: {e}")
if falta:
    print("FALTANDO:"); [print("   ", x) for x in falta]; sys.exit(1)
import torch
gpu = "nenhuma"
if torch.cuda.is_available():
    gpu = ("ROCm " if torch.version.hip else "CUDA ") + torch.cuda.get_device_name(0)
print("   torch", torch.__version__, "| GPU:", gpu)
sys.path.insert(0, r"@SCRIPTS@")
import backends
for k, v in backends.describe().items(): print(f"   {k}: {v}")
'@
$scripts = Join-Path $SkillDir "scripts"
$check = $check -replace "@SCRIPTS@", $scripts.Replace("\", "\\")
$tmp = Join-Path $env:TEMP "vsl_check.py"
Set-Content -Path $tmp -Value $check -Encoding UTF8
& $VenvPy $tmp
if ($LASTEXITCODE -ne 0) { $fail = 1 }
Remove-Item $tmp -ErrorAction SilentlyContinue

if ($fail -eq 0) {
  Write-Host "`nTudo pronto." -ForegroundColor Green
  Write-Host "Os modelos (voz ~1.2 GB, transcricao ~1.5 GB) baixam sozinhos no primeiro uso.`n"
} else {
  Write-Host "`nAlgo falhou acima. Resolva o item marcado e rode de novo.`n" -ForegroundColor Red
  exit 1
}
