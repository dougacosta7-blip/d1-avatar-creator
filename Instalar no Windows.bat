@echo off
rem ============================================================================
rem  D1 Avatar Creator - instalador para Windows 10/11
rem  Funciona em PC com placa NVIDIA, AMD ou sem placa de video dedicada.
rem  Pode rodar de novo a qualquer momento: atualiza o app e mantem suas
rem  configuracoes (elas ficam em %USERPROFILE%\.d1_avatar_creator).
rem
rem  Variaveis opcionais (para teste ou instalacao automatica):
rem    D1_DEST=pasta        instala em outra pasta
rem    D1_LOCAL=S ou N      responde a pergunta da parte Local
rem    D1_AUTO=1            nao cria atalho, nao abre o app e nao espera tecla
rem ============================================================================
setlocal EnableExtensions
title D1 Avatar Creator - instalador
cd /d "%~dp0"

set "ORIG=%~dp0app"
if not defined D1_DEST set "D1_DEST=%LOCALAPPDATA%\D1AvatarCreator"
set "DEST=%D1_DEST%"
set "VPY=%DEST%\venv\Scripts\python.exe"

echo.
echo  ==========================================================
echo   D1 Avatar Creator - instalador para Windows
echo  ==========================================================
echo   Destino: %DEST%
echo.

if not exist "%ORIG%\app.py" (
  echo  ERRO: nao achei a pasta "app" ao lado deste instalador.
  echo  Extraia o ZIP inteiro numa pasta e rode de novo a partir dela.
  goto :erro
)

rem ---------------------------------------------------------------- 1. Python
echo  [1/5] Python 3.12
call :achar_python
if defined PY goto :python_ok
echo        nao encontrado. Instalando pelo winget ^(pode pedir confirmacao^)...
where winget >nul 2>&1
if errorlevel 1 goto :python_manual
winget install --id Python.Python.3.12 -e --scope user --accept-package-agreements --accept-source-agreements
call :achar_python
if defined PY goto :python_ok
:python_manual
echo.
echo  Nao consegui instalar o Python sozinho.
echo  1. Baixe o Python 3.12 em https://www.python.org/downloads/release/python-31210/
echo     ^(Windows installer 64-bit^)
echo  2. Na primeira tela do instalador, marque "Add python.exe to PATH".
echo  3. Rode este instalador de novo.
start "" "https://www.python.org/downloads/release/python-31210/"
goto :erro
:python_ok
echo        ok: %PY%

rem ----------------------------------------------------------- 2. Arquivos
echo  [2/5] Copiando o app
if not exist "%DEST%" mkdir "%DEST%"
robocopy "%ORIG%" "%DEST%" /E /XD venv .venv __pycache__ ffmpeg-win /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 (
  echo  ERRO: nao consegui copiar os arquivos para %DEST%.
  echo  Feche o D1 Avatar Creator, se estiver aberto, e rode de novo.
  goto :erro
)
echo        ok

rem ------------------------------------------------- 3. Ambiente e bibliotecas
echo  [3/5] Ambiente Python e bibliotecas ^(1 a 3 minutos na primeira vez^)
if exist "%VPY%" goto :venv_ok
%PY% -m venv "%DEST%\venv"
if not exist "%VPY%" (
  echo  ERRO: nao consegui criar o ambiente Python em %DEST%\venv.
  goto :erro
)
:venv_ok
"%VPY%" -m pip install --upgrade pip -q --disable-pip-version-check
"%VPY%" -m pip install -q --disable-pip-version-check -r "%DEST%\requirements.txt"
if errorlevel 1 (
  echo  ERRO: a instalacao das bibliotecas falhou. Confira a internet e rode de novo.
  goto :erro
)
"%VPY%" -c "import customtkinter, PIL, tkinterdnd2, imageio_ffmpeg, just_playback, tinytag, truststore, tkinter; print('       ok: bibliotecas instaladas')"
if errorlevel 1 (
  echo  ERRO: alguma biblioteca nao carregou. Apague a pasta %DEST%\venv e rode de novo.
  goto :erro
)
"%VPY%" -m py_compile "%DEST%\app.py"
if errorlevel 1 (
  echo  ERRO: o arquivo do app esta corrompido. Baixe o pacote de novo.
  goto :erro
)

rem ------------------------------------------------------------- 4. Atalhos
echo  [4/5] Atalhos
if defined D1_AUTO (
  echo        pulado ^(D1_AUTO^)
  goto :atalho_fim
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=$env:DEST; $q=[char]34; $w=New-Object -ComObject WScript.Shell; foreach($p in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) { $s=$w.CreateShortcut((Join-Path $p 'D1 Avatar Creator.lnk')); $s.TargetPath=(Join-Path $d 'venv\Scripts\pythonw.exe'); $s.Arguments=$q+(Join-Path $d 'app.py')+$q; $s.WorkingDirectory=$d; $s.IconLocation=(Join-Path $d 'icon.ico'); $s.Description='D1 Avatar Creator'; $s.Save() }"
if errorlevel 1 (
  echo        nao consegui criar o atalho. Para abrir o app, use:
  echo        "%DEST%\venv\Scripts\pythonw.exe" "%DEST%\app.py"
) else (
  echo        ok: Area de Trabalho e Menu Iniciar
)
:atalho_fim
> "%DEST%\instalado.txt" echo v6.8.1

rem ------------------------------------------------------- 5. Parte Local
echo  [5/5] Parte Local ^(abas VSL, Legenda e Demucs^)
echo.
echo        As abas HEYGEN ^(Estudio, Voz, Traduzir, Limpar fala^) ja funcionam:
echo        elas rodam na HeyGen e nao usam a sua placa de video.
echo.
echo        As abas LOCAL rodam neste computador e usam a placa de video:
powershell -NoProfile -Command "Get-CimInstance Win32_VideoController | ForEach-Object { '          - ' + $_.Name }" 2>nul
echo          NVIDIA: usa a placa ^(CUDA^).
echo          AMD Radeon RX 7000 e RX 9000: usa a placa ^(ROCm; driver Adrenalin atual^).
echo          Outras placas ou sem placa: funciona no processador, bem mais lento.
echo.

set "SKILL=%USERPROFILE%\.claude\skills\vsl-term-swap"
if not exist "%SKILL%\scripts\vsl.py" set "SKILL=%DEST%\vsl-term-swap"
if exist "%SKILL%\.venv\Scripts\python.exe" (
  echo        A parte Local ja esta instalada neste computador.
  goto :fim
)
if /i "%D1_LOCAL%"=="S" goto :local_sim
if /i "%D1_LOCAL%"=="N" goto :local_nao
if defined D1_AUTO goto :local_nao
choice /C SN /M "       Instalar a parte Local agora (6 a 10 GB, 10 a 40 minutos)"
if errorlevel 2 goto :local_nao
:local_sim
echo.
echo        Instalando a parte Local. Deixe esta janela aberta ate terminar.
set "VTS_PKG_DIR=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%SKILL%\scripts\setup.ps1"
if errorlevel 1 (
  echo.
  echo        A parte Local nao terminou. O app funciona sem ela ^(abas HEYGEN^).
  echo        Para tentar de novo: abra o app, aba VSL, botao "Instalar ambiente".
) else (
  echo        ok: parte Local instalada.
)
goto :fim
:local_nao
echo        Tudo bem. Quando quiser: abra o app, aba VSL, botao "Instalar ambiente".

:fim
echo.
echo  ==========================================================
echo   Pronto. Abra pelo atalho "D1 Avatar Creator".
echo   Na primeira vez, clique em Conectar e entre na conta HeyGen.
echo  ==========================================================
echo.
if defined D1_AUTO exit /b 0
choice /C SN /M "  Abrir o app agora"
if errorlevel 2 exit /b 0
start "" "%DEST%\venv\Scripts\pythonw.exe" "%DEST%\app.py"
exit /b 0

:erro
echo.
echo  A instalacao NAO terminou. Leia a mensagem acima.
echo.
if not defined D1_AUTO pause
exit /b 1

rem ---------------------------------------------------------------------------
rem  Procura um Python 3.12 com Tk (a interface precisa dele). Devolve em PY.
rem ---------------------------------------------------------------------------
:achar_python
set "PY="
py -3.12 -c "import tkinter" >nul 2>&1
if not errorlevel 1 (
  set "PY=py -3.12"
  goto :eof
)
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%ProgramFiles%\Python312\python.exe" "%SystemDrive%\Python312\python.exe") do call :testar_python %%P
goto :eof

:testar_python
if defined PY goto :eof
if not exist %1 goto :eof
%1 -c "import tkinter" >nul 2>&1
if not errorlevel 1 set PY=%1
goto :eof
