#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
D1 Avatar Creator v6 — foto + fala -> vídeo falante (HeyGen API v3)
Código original, escrito do zero.

v6.9 (nov/2026):
  · aba Inverter: foto em negativo (olhos e boca normais) para a HeyGen e vídeo
    de volta às cores normais; botão Desinverter na Fila
  · troca de potes: legenda escrita a partir do ÁUDIO (o OCR só diz onde cada
    palavra fica), no estilo medido da original e sem passar do número de
    linhas dela; cenas parecidas reaproveitam a mesma imagem e o mesmo vídeo;
    XML sem clipes sobrepostos; marcar/aprovar tudo de uma vez; prompt de
    vídeo com a câmera medida na cena original
  · VSL: nome antigo pego também quando o transcritor escreve diferente;
    frases emendadas repartidas; voz da HeyGen não perde tudo por um lote

v6.3 (nov/2026):
  · aba Voz: motor HeyGen Voice (normal, Turbo e Turbo grátis) com os ajustes
    dele (expressividade, normalização, pronúncia, tom e variação em voz
    profissional). A ferramenta de fala do MCP virou só HeyGen Voice; os
    motores antigos (ElevenLabs, Orca, Starfish) saem pela rota REST com o
    mesmo login
  · Voice Changer (speech to speech, o Voice Mirroring do site): troca a voz
    de um áudio pronto; acima de 5 min o app divide nos silêncios e emenda
  · Criar voz por descrição (Voice Design); a clonagem voltou a funcionar com
    o formato novo da HeyGen (`name`, áudio em lista, status ACTIVE)
  · previsão de duração da fala pelo ritmo MEDIDO de cada voz (caracteres por
    segundo), com velocidade e pausas na conta
  · Avatar 6: estimativa inicial de 48 créditos/min (taxa do Avatar V), trocada
    pela taxa medida no primeiro render
  · abas com etiqueta HEYGEN (gasta crédito) e LOCAL (roda no computador)

v6.2 (nov/2026): visual do Editor de Overlay (paleta Nord, barra de abas em
  cima, Bebas Neue + Instrument Serif, painéis de cantos retos)

v6.1 (nov/2026):
  · Avatar 6 (Turbo e Pro) como motor, para avatar da conta. A HeyGen ainda não
    publicou o preço dele em créditos: o app mede o débito no saldo e passa a
    estimar pela taxa medida
  · Avatar 6 também com foto nova: o app cria um photo avatar com a foto (uma
    vez por foto, guardado em cfg["avatares_foto"]) e renderiza nele
  · Motion no Avatar IV: os 40 créditos/min somam à taxa normal (56 com foto)
  · o MCP passou a recusar o cabeçalho Origin (403): a conexão não manda mais

v6:
  · aba VSL: troca de termos numa locução já gravada, 100% local (skill
    vsl-term-swap: F5-TTS + whisper.cpp + Demucs). Você lista as palavras
    antigas e novas, o app regrava só as frases que mudaram e devolve o áudio
    com a mesma duração, amostra por amostra
  · só Avatar IV — o III saiu (foto direta, sem criar avatar, sem custo extra)
  · Voz virou aba própria, com todos os motores da HeyGen e descrição ao
    passar o mouse (ElevenLabs primeiro)
  · layout mais limpo: menos caixas dentro de caixas, avisos em linha
  · conexão pelo MCP oficial da HeyGen (OAuth + PKCE), sem API key

Créditos de terceiros: geometria dos ícones do projeto Lucide
(https://lucide.dev), distribuída sob a licença ISC.
"""

from __future__ import annotations

import array
import base64
import calendar
from collections import OrderedDict
import hashlib
import datetime
import io
import http.client
import http.server
import json
import math
import glob
import os
import platform
import queue
import random
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import filedialog, messagebox

import warnings

import customtkinter as ctk

warnings.filterwarnings("ignore", message=".*not CTkImage.*")

# ----------------------------------------------------------------------------
# Constantes
# ----------------------------------------------------------------------------

APP_NAME = "D1 Avatar Creator"
APP_VERSION = "6.9.0"
APP_TAGLINE = "Transforme foto + áudio em vídeo"

API_BASE = "https://api.heygen.com"
CFG_DIR = Path.home() / ".d1_avatar_creator"
CFG_FILE = CFG_DIR / "config.json"

IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")
AUD_EXT = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg")
VSL_EXT = AUD_EXT + (".mp4", ".mov", ".m4v")
VID_EXT = (".mp4", ".mov")          # o que a HeyGen aceita para traduzir/limpar
# idiomas mais usados pelo time aparecem primeiro na aba Traduzir
TRAD_FAVORITOS = ["Portuguese (Brazil)", "Spanish (Latin America)", "Spanish (Spain)",
                  "Spanish (Mexico)", "English (United States)", "English (UK)",
                  "French (France)", "German (Germany)", "Italian (Italy)"]

# Custo por minuto de vídeo no Avatar IV, pela tabela da HeyGen ("How to Use
# Credits on HeyGen", conferida em 13/11/2026):
#   · look de foto (foto nova ou photo avatar da conta) ...... 16 créditos/min
#   · look de vídeo (digital twin / studio avatar) ........... 31 créditos/min
#   · Motion preenchido ("custom expressive motion") ........ +40 créditos/min,
#     SOMADOS à taxa do Avatar IV ("in addition to the Avatar IV generation
#     cost"): foto com motion sai a 56. Só o look de foto segue o motion.
# A expressividade (Baixa/Média/Alta) não muda o preço segundo a HeyGen; o
# padrão do app é Baixa, que é o padrão da própria API. A foto nova é sempre
# Avatar IV: anima a foto direto (`type: "image"`), sem criar avatar.
ENGINE = "avatar_iv"
CREDITS_FOTO = 16.0
CREDITS_VIDEO = 31.0
CREDITS_MOTION = 40.0
# Avatar V (set/2026): 48 créditos/min com foto ou look de vídeo. Só vale para
# avatar da conta (a foto nova vai como `type: image`, que é sempre Avatar IV),
# e a expressividade não existe nele.
CREDITS_V = 48.0
# Avatar 6 (nov/2026): `heygen-avatar-6-turbo` (o padrão do MCP) e
# `heygen-avatar-6` (Pro: "higher quality, more credits"). Só com avatar da
# conta (`type: avatar`), sem lote, sempre em 1080p. A HeyGen NÃO publicou o
# preço em créditos do plano — nem na tabela de créditos, nem na da API —, então
# não há número fixo aqui: o app mede o débito no saldo a cada render e estima
# os próximos pela taxa medida (ver `taxa_aprendida`).
AVATAR_6 = ("heygen-avatar-6-turbo", "heygen-avatar-6")
MOTORES = ["Avatar IV", "Avatar V", "Avatar 6 Turbo", "Avatar 6 Pro"]
MOTOR_API = {"Avatar IV": "avatar_iv", "Avatar V": "avatar_v",
             "Avatar 6 Turbo": "heygen-avatar-6-turbo",
             "Avatar 6 Pro": "heygen-avatar-6"}
# No Avatar 6 a expressão tem dois níveis (`engine.motion_expressiveness`):
# Baixa = "less"; Média e Alta = "default", o movimento normal do modelo.
EXPR_AVATAR_6 = {"low": "less", "medium": "default", "high": "default"}
# Tradução de vídeo (créditos/min, por idioma) e Looks (1 crédito por look)
TRAD_MODOS = {"Rápido": ("speed", False, 6.0), "Preciso": ("precision", False, 10.0),
              "Só o áudio": ("speed", True, 4.0)}
CREDITS_LOOK = 1.0
# Remoção de vícios de fala: a HeyGen publica só o preço da API (US$ 0,30 por
# minuto do vídeo, mínimo de 1 min). O app mede o que sai do saldo.
LIMPEZA_USD_MIN = 0.30

# rótulos dos motores só para o histórico de consumo (registros antigos podem
# ter Avatar III)
ENGINE_LABEL = {
    "troca": "Voice Changer","avatar_iv": "Avatar IV", "avatar_iii": "Avatar III",
                "avatar_v": "Avatar V", "heygen-avatar-6-turbo": "Avatar 6 Turbo",
                "heygen-avatar-6": "Avatar 6 Pro", "traducao": "Tradução", "voz": "Voz",
                "limpeza": "Limpar fala", "looks": "Looks",
                "avatar_foto": "Criar avatar"}

EXPR_LABEL = {"low": "Baixa", "medium": "Média", "high": "Alta"}
EXPR_VALUE = {v: k for k, v in EXPR_LABEL.items()}

DEFAULTS = {
    "motor": "Avatar IV",
    "cut_silence": False,
    "threshold_db": -42,
    "min_silence_ms": 300,
    "padding_ms": 150,
    "speed": 1.0,
    "aspect": "9:16",
    "resolution": "1080p",
    "expressiveness": "low",
    "motion": "",
    "fit": "Automático",
    "legenda": "Sem legenda",
    "tts_engine": "ElevenLabs V3",
    "vs_speed": 1.0,
    "my_voices": [],
    "vsl_lang": "en",
    "vsl_voz": "local",
    "vsl_music": True,
    "vsl_swaps": [],
}

# --- paleta Nord, a mesma do Editor de Overlay (app/static/ui.css) -------------
# Visual de ferramenta de edição: superfícies Polar Night, texto Snow Storm,
# destaque Frost, estados Aurora; painéis de cantos retos separados por linhas
# finas. O app é sempre escuro; o par (claro, escuro) segue existindo porque o
# CustomTkinter espera esse formato, e `cor()` resolve para UMA cor onde o Tk
# puro ou o Pillow precisam.
def _par(c: str) -> tuple:
    return (c, c)

BG = _par("#242933")            # fundo da janela (um passo abaixo do Polar Night)
GLASS = _par("#2E3440")         # painel
GLASS_2 = _par("#3B4252")       # controles, faixas internas
GLASS_3 = _par("#434C5E")       # hover / trilha / botão secundário
BORDER = _par("#3A4150")        # linhas finas
LINE_STRONG = _par("#4C566A")   # contorno de controle
ACCENT = _par("#88C0D0")        # Frost
ACCENT_HOVER = _par("#A3D2DF")
ACCENT_SOFT = _par("#3A4653")   # destaque a 13% sobre o painel
LOCAL_SOFT = _par("#333F3B")    # verde a 13% sobre o fundo (etiqueta LOCAL)
INK = "#1F242D"                 # texto sobre o destaque
CYAN = _par("#88C0D0")          # destaque de texto
GREEN = _par("#A3BE8C")
GREEN_HOVER = _par("#B7CEA3")
AMBER = _par("#EBCB8B")
RED = _par("#BF616A")
RED_HOVER = _par("#CC7A82")
TXT = _par("#ECEFF4")
TXT_DIM = _par("#A9B3C4")
FAINT = _par("#7D8799")
CHIP_ON = ACCENT_SOFT           # chip selecionado: contorno e texto no destaque
CHIP_ON_TXT = ACCENT
WAVE_BAR = _par("#88C0D0")
WAVE_MID = _par("#4C566A")
WAVE_CUT = _par("#4A343C")
WAVE_TXT = _par("#7D8799")
R_CTRL = 4                      # raio dos controles
R_PNL = 6                       # raio dos painéis
BANNER_H = 190

def cor(c):
    """Resolve o par (claro, escuro) para a cor do modo atual."""
    if isinstance(c, (tuple, list)):
        return c[1] if ctk.get_appearance_mode().lower() == "dark" else c[0]
    return c

# ---------------------------------------------------------------------------
# HTTPS confiável. O Python do python.org no macOS não traz os certificados
# raiz instalados, o que fazia toda conexão falhar com CERTIFICATE_VERIFY_FAILED.
# Ordem: keychain do sistema (truststore) -> pacote certifi -> padrão do Python.
# ---------------------------------------------------------------------------

# No macOS, a checagem de fork do Objective-C reclama quando um processo filho
# (ffmpeg) é criado a partir de uma thread do app. Como só usamos fork+exec,
# desligar essa checagem é seguro e limpa o terminal.
os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")
# PyTorch traz o OpenMP da Intel (libiomp5md.dll) e o CTranslate2 do
# faster-whisper traz o do LLVM (libomp140); juntos no mesmo processo o
# Windows aborta com "OMP: Error #15". Esta variavel deixa os dois conviverem.
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

WINDOWS = platform.system() == "Windows"
MACOS = platform.system() == "Darwin"
# a mesma fonte do sistema que o Instagram usa em cada plataforma
FONTE = "Segoe UI" if WINDOWS else ("SF Pro Text" if MACOS else "Helvetica")

# --- tipografia do Editor de Overlay -----------------------------------------
# Títulos em Bebas Neue (caixa alta), destaque em Instrument Serif itálico e
# rótulos em fonte mono, como timecode. As duas primeiras vêm na pasta `fonts`
# do app (licença OFL); se não carregarem, cai na fonte do sistema.
F_COND = "Bebas Neue"
F_SERIF = "Instrument Serif"
F_MONO = "Consolas" if WINDOWS else ("Menlo" if MACOS else "DejaVu Sans Mono")
_FONTES = {"cond": False, "serif": False}


APP_ID = "DirectDayOne.D1AvatarCreator"     # identidade na barra de tarefas


def identidade_windows() -> None:
    """Dá ao app uma identidade própria na barra de tarefas do Windows.

    Sem isso o Windows identifica a janela pelo programa que a abriu
    (pythonw.exe) e mostra o ícone de QUALQUER atalho que aponte para ele:
    era por isso que o app aparecia com o ícone de outro atalho do Python.
    Precisa rodar antes de a primeira janela existir.
    """
    if not WINDOWS:
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def relancar_pela_barra(janela) -> bool:
    """Ensina o Windows a reabrir o app pelo botão da barra de tarefas (para
    "Fixar na barra de tarefas" abrir o app, e não um Python vazio), com o
    nome e o ícone certos. Grava as propriedades System.AppUserModel.* na
    própria janela."""
    if not WINDOWS:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD),
                        ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]

        class PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

        class PROPVARIANT(ctypes.Structure):
            _fields_ = [("vt", wintypes.USHORT), ("r1", wintypes.USHORT),
                        ("r2", wintypes.USHORT), ("r3", wintypes.USHORT),
                        ("texto", ctypes.c_wchar_p), ("folga", ctypes.c_void_p)]

        def guid(a, b, c, resto):
            return GUID(a, b, c, (ctypes.c_ubyte * 8)(*resto))

        # {9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}: System.AppUserModel.*
        fmt = guid(0x9F4C2855, 0x9F79, 0x4B39,
                   (0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3))
        # {886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}: IPropertyStore
        iid = guid(0x886D8EEB, 0x8CF2, 0x4446,
                   (0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99))

        hwnd = ctypes.windll.user32.GetParent(janela.winfo_id()) or janela.winfo_id()
        loja = ctypes.c_void_p()
        shell32 = ctypes.windll.shell32
        shell32.SHGetPropertyStoreForWindow.argtypes = [
            wintypes.HWND, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
        shell32.SHGetPropertyStoreForWindow.restype = ctypes.c_long
        if shell32.SHGetPropertyStoreForWindow(hwnd, ctypes.byref(iid),
                                               ctypes.byref(loja)) != 0 or not loja:
            return False
        vtbl = ctypes.cast(ctypes.cast(loja, ctypes.POINTER(ctypes.c_void_p))[0],
                           ctypes.POINTER(ctypes.c_void_p))
        proto = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p,
                                   ctypes.POINTER(PROPERTYKEY),
                                   ctypes.POINTER(PROPVARIANT))
        set_value = proto(vtbl[6])
        commit = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vtbl[7])
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])

        pasta = Path(__file__).resolve().parent
        exe = Path(sys.executable)
        sem_console = exe.with_name("pythonw.exe")
        if sem_console.exists():
            exe = sem_console
        valores = (                      # a ordem importa: o ID vem primeiro
            (5, APP_ID),
            (2, f'"{exe}" "{pasta / "app.py"}"'),          # RelaunchCommand
            (4, APP_NAME),                                 # RelaunchDisplayName
            (3, str(pasta / "icon.ico")),                  # RelaunchIconResource
        )
        certo = True
        for pid, texto in valores:
            chave = PROPERTYKEY(fmt, pid)
            valor = PROPVARIANT(31, 0, 0, 0, texto, None)   # 31 = VT_LPWSTR
            certo &= set_value(loja, ctypes.byref(chave), ctypes.byref(valor)) == 0
        commit(loja)
        release(loja)
        return bool(certo)
    except Exception:
        return False


def carregar_fontes() -> None:
    """Registra as fontes do app só para este processo (nada é instalado)."""
    pasta = Path(__file__).resolve().parent / "fonts"
    for chave, arq in (("cond", "BebasNeue-Regular.otf"),
                       ("serif", "InstrumentSerif-Italic.ttf")):
        try:
            caminho = pasta / arq
            if not caminho.exists():
                _FONTES[chave] = False
            elif MACOS:
                _FONTES[chave] = _registrar_fonte_mac(str(caminho))
            else:
                _FONTES[chave] = bool(ctk.FontManager.load_font(str(caminho)))
        except Exception:
            _FONTES[chave] = False


def _registrar_fonte_mac(caminho: str) -> bool:
    """macOS: registra a fonte no CoreText só para este processo (o
    CustomTkinter não faz isso no Mac). Depois disso o Tk acha pelo nome."""
    from ctypes import c_bool, c_char_p, c_long, c_uint32, c_void_p, cdll
    cf = cdll.LoadLibrary(
        "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ct = cdll.LoadLibrary("/System/Library/Frameworks/CoreText.framework/CoreText")
    cf.CFURLCreateFromFileSystemRepresentation.restype = c_void_p
    cf.CFURLCreateFromFileSystemRepresentation.argtypes = [c_void_p, c_char_p,
                                                           c_long, c_bool]
    ct.CTFontManagerRegisterFontsForURL.restype = c_bool
    ct.CTFontManagerRegisterFontsForURL.argtypes = [c_void_p, c_uint32, c_void_p]
    bruto = caminho.encode("utf-8")
    url = cf.CFURLCreateFromFileSystemRepresentation(None, bruto, len(bruto), False)
    if not url:
        return False
    return bool(ct.CTFontManagerRegisterFontsForURL(url, 1, None))   # 1 = processo


def f_cond(size: int):
    """Título condensado em caixa alta (o texto já deve vir em maiúsculas)."""
    if _FONTES["cond"]:
        return ctk.CTkFont(family=F_COND, size=size)
    return ctk.CTkFont(size=max(11, int(size * 0.74)), weight="bold")


def f_serif(size: int):
    """Destaque em serifa itálica."""
    if _FONTES["serif"]:
        return ctk.CTkFont(family=F_SERIF, size=size, slant="italic")
    return ctk.CTkFont(size=max(11, int(size * 0.8)), slant="italic")


def f_mono(size: int = 11, bold: bool = True):
    """Rótulo mono em caixa alta (número de passo, abas, etiquetas)."""
    return ctk.CTkFont(family=F_MONO, size=size,
                       weight="bold" if bold else "normal")


def aplicar_tema() -> None:
    """Padrões do CustomTkinter na paleta Nord: vale para todo controle que
    não declara as próprias cores (chaves, sliders, campos, barras)."""
    t = ctk.ThemeManager.theme
    p = list
    try:
        t["CTkFont"]["family"] = FONTE
        t["CTkFrame"].update(corner_radius=R_PNL, fg_color=p(GLASS),
                             top_fg_color=p(GLASS_2), border_color=p(BORDER))
        t["CTkButton"].update(corner_radius=R_CTRL, fg_color=p(ACCENT),
                              hover_color=p(ACCENT_HOVER), text_color=[INK, INK],
                              border_color=p(LINE_STRONG),
                              # lê como apagado tanto no destaque quanto no cinza
                              text_color_disabled=["#66798A", "#66798A"])
        t["CTkLabel"].update(text_color=p(TXT))
        t["CTkEntry"].update(corner_radius=R_CTRL, border_width=1, fg_color=p(BG),
                             border_color=p(LINE_STRONG), text_color=p(TXT),
                             placeholder_text_color=p(FAINT))
        t["CTkTextbox"].update(corner_radius=R_CTRL, fg_color=p(BG),
                               border_color=p(BORDER), text_color=p(TXT),
                               scrollbar_button_color=p(GLASS_3),
                               scrollbar_button_hover_color=p(LINE_STRONG))
        t["CTkSwitch"].update(fg_color=p(GLASS_3), progress_color=p(ACCENT),
                              button_color=["#D8DEE9", "#D8DEE9"],
                              button_hover_color=p(TXT), text_color=p(TXT),
                              text_color_disabled=p(FAINT))
        t["CTkSlider"].update(fg_color=p(GLASS_3), progress_color=p(ACCENT),
                              button_color=p(ACCENT),
                              button_hover_color=p(ACCENT_HOVER))
        t["CTkProgressBar"].update(corner_radius=2, fg_color=p(GLASS_3),
                                   progress_color=p(ACCENT))
        t["CTkCheckBox"].update(corner_radius=3, border_width=2, fg_color=p(ACCENT),
                                hover_color=p(ACCENT_HOVER),
                                border_color=p(LINE_STRONG),
                                checkmark_color=[INK, INK], text_color=p(TXT))
        t["CTkOptionMenu"].update(corner_radius=R_CTRL, fg_color=p(GLASS_2),
                                  button_color=p(GLASS_3),
                                  button_hover_color=p(LINE_STRONG),
                                  text_color=p(TXT))
        t["CTkComboBox"].update(corner_radius=R_CTRL, border_width=1,
                                fg_color=p(BG), border_color=p(LINE_STRONG),
                                button_color=p(GLASS_3),
                                button_hover_color=p(LINE_STRONG),
                                text_color=p(TXT))
        t["CTkScrollbar"].update(button_color=p(GLASS_3),
                                 button_hover_color=p(LINE_STRONG))
        t["CTkScrollableFrame"].update(label_fg_color=p(GLASS_2))
        t["DropdownMenu"].update(fg_color=p(GLASS_2), hover_color=p(GLASS_3),
                                 text_color=p(TXT))
    except Exception:
        pass


def opcoes_processo() -> dict:
    """Como abrir processos filhos em cada sistema (sem piscar console no
    Windows, em sessão própria no macOS/Linux)."""
    if WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {"close_fds": True, "start_new_session": True}


def _ssl_candidates() -> list:
    """Contextos de HTTPS em ordem de preferência.

    O Python do python.org no macOS não usa o Keychain nem traz CAs, e é isso
    que derrubava a conexão com CERTIFICATE_VERIFY_FAILED. Tentamos, na ordem:
    o Keychain do sistema (truststore), o padrão do Python e o pacote certifi.
    O primeiro que conseguir abrir uma conexão fica valendo.
    """
    out = []
    try:
        import truststore
        out.append(truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    except Exception:
        pass
    try:
        out.append(ssl.create_default_context())
    except Exception:
        pass
    try:
        import certifi
        out.append(ssl.create_default_context(cafile=certifi.where()))
    except Exception:
        pass
    return out or [None]


_SSL_LIST: list = []
_SSL_AT = 0

# O Cloudflare na frente da HeyGen bloqueia a assinatura padrão do Python
# ("Python-urllib/3.x") com erro 1010. Estes cabeçalhos fazem a requisição
# parecer o que ela é: um cliente desktop normal.
BROWSER_HEADERS = {
    "user-agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 "
                   "Safari/537.36"),
    "accept-language": "pt-BR,pt;q=0.9,en;q=0.8",
    "accept-encoding": "identity",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "cross-site",
    "origin": "https://app.heygen.com",
}


def with_browser_headers(headers: dict) -> dict:
    """Aplica os cabeçalhos de cliente comum sem sobrescrever os específicos."""
    out = dict(BROWSER_HEADERS)
    out.update({k.lower(): v for k, v in (headers or {}).items()})
    return out


def urlopen(req, timeout=60):
    """urlopen que resolve sozinho o problema de certificado do macOS."""
    global _SSL_LIST, _SSL_AT
    if not _SSL_LIST:
        _SSL_LIST = _ssl_candidates()
    last = None
    for i in range(_SSL_AT, len(_SSL_LIST)):
        ctx = _SSL_LIST[i]
        try:
            r = (urllib.request.urlopen(req, timeout=timeout, context=ctx)
                 if ctx is not None
                 else urllib.request.urlopen(req, timeout=timeout))
            _SSL_AT = i          # esse contexto funciona: usa ele daqui pra frente
            return r
        except urllib.error.URLError as e:
            if isinstance(getattr(e, "reason", None), ssl.SSLError):
                last = e
                continue         # certificado recusado: tenta o próximo contexto
            raise
    raise last if last else urllib.error.URLError("falha de conexão")


# ----------------------------------------------------------------------------
# Config / util
# ----------------------------------------------------------------------------

def load_cfg() -> dict:
    try:
        return json.loads(CFG_FILE.read_text("utf-8"))
    except Exception:
        return {}


def save_cfg(cfg: dict) -> None:
    try:
        CFG_DIR.mkdir(parents=True, exist_ok=True)
        CFG_FILE.write_text(json.dumps(cfg, indent=2), "utf-8")
        os.chmod(CFG_FILE, 0o600)
    except Exception:
        pass


def caminho_curto(caminho: str, limite: int = 30) -> str:
    """Caminho em uma linha só, cortado pelo começo: o fim é o que identifica
    a pasta ("…/Desktop/Microlead")."""
    c = str(caminho or "")
    lar = str(Path.home())
    if c.startswith(lar):
        c = "~" + c[len(lar):]
    return c if len(c) <= limite else "…" + c[-(limite - 1):]


def default_outdir() -> str:
    lar = Path.home()
    if (lar / "Movies").exists():          # macOS
        base = lar / "Movies"
    elif (lar / "Videos").exists():        # Windows/Linux
        base = lar / "Videos"
    else:
        base = lar
    return str(base / APP_NAME)


def pasta_valida(caminho: str) -> str:
    """Devolve uma pasta onde dá para gravar de verdade.

    Sem isso, uma pasta vazia no config virava a raiz do disco ("/"), que é
    somente leitura: o vídeo era gerado (e cobrado) e a gravação falhava.
    """
    candidatos = [caminho, default_outdir(), str(Path.home() / "Downloads"),
                  str(Path.home())]
    for c in candidatos:
        c = (c or "").strip()
        if not c or c == "/" or not os.path.isabs(c):
            continue
        try:
            Path(c).mkdir(parents=True, exist_ok=True)
            teste = Path(c) / ".d1_escrita_ok"
            teste.write_text("ok")
            teste.unlink()
            return c
        except Exception:
            continue
    raise RuntimeError("nenhuma pasta de saída utilizável — escolha uma em "
                       "“Pasta de saída”")


def open_in_finder(path: str) -> None:
    if not path:
        return
    try:
        if platform.system() == "Darwin":
            subprocess.Popen(["open", path])
        elif platform.system() == "Windows":
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


def fmt_dur(sec: float) -> str:
    """Duração por extenso: 45 s · 3 min 20 s · 1 h 05 min."""
    sec = max(0, int(round(sec)))
    if sec < 60:
        return f"{sec} s"
    if sec < 3600:
        return f"{sec // 60} min {sec % 60:02d} s"
    return f"{sec // 3600} h {sec % 3600 // 60:02d} min"


def fmt_time(sec: float) -> str:
    sec = max(0, int(round(sec)))
    return f"{sec // 60}:{sec % 60:02d}"


def parse_dnd(data: str) -> list[str]:
    """tkinterdnd2 entrega caminhos entre chaves quando há espaço no nome."""
    out, buf, brace = [], "", False
    for ch in data:
        if ch == "{":
            brace = True
        elif ch == "}":
            brace = False
            out.append(buf)
            buf = ""
        elif ch == " " and not brace:
            if buf:
                out.append(buf)
            buf = ""
        else:
            buf += ch
    if buf:
        out.append(buf)
    return [p for p in out if p]


# ----------------------------------------------------------------------------
# ffmpeg
# ----------------------------------------------------------------------------

class FF:
    _exe: str | None = None
    motivo: str = ""

    # O ffmpeg é um processo novo a cada pergunta — e a detecção de silêncio
    # decodifica o arquivo INTEIRO. Como duração, silêncios e onda de um mesmo
    # arquivo não mudam, o resultado fica guardado por (caminho, mtime, tamanho):
    # o primeiro cálculo paga o preço, os seguintes saem de graça.
    _cache: OrderedDict = None
    _cache_lock = threading.Lock()
    _CACHE_MAX = 96

    @classmethod
    def _memo(cls, chave, calcular):
        try:
            st = os.stat(chave[1])
            chave = chave + (st.st_mtime_ns, st.st_size)
        except OSError:
            return calcular()          # arquivo sumiu: não cacheia
        with cls._cache_lock:
            if cls._cache is None:
                cls._cache = OrderedDict()
            if chave in cls._cache:
                cls._cache.move_to_end(chave)
                return cls._cache[chave]
        valor = calcular()
        with cls._cache_lock:
            cls._cache[chave] = valor
            cls._cache.move_to_end(chave)
            while len(cls._cache) > cls._CACHE_MAX:
                cls._cache.popitem(last=False)
        return valor

    @classmethod
    def disponivel(cls) -> bool:
        """O app funciona sem ffmpeg; só perde o preparo local do áudio."""
        try:
            cls.exe()
            return True
        except Exception:
            return False

    # o app aberto pelo Finder não herda o PATH do terminal, então o ffmpeg do
    # Homebrew (/opt/homebrew/bin) ficava invisível: procuramos nos caminhos
    # conhecidos e, por último, no ffmpeg embarcado do imageio-ffmpeg
    CAMINHOS = (("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg",
                 "/opt/local/bin/ffmpeg", "/usr/bin/ffmpeg",
                 str(Path.home() / "bin/ffmpeg"))
                if not WINDOWS else
                (r"C:\ffmpeg\bin\ffmpeg.exe",
                 r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
                 str(Path.home() / "ffmpeg/bin/ffmpeg.exe"),
                 str(Path(os.environ.get("LOCALAPPDATA", "")) /
                     "Microsoft/WinGet/Links/ffmpeg.exe")))

    @classmethod
    def exe(cls) -> str:
        if cls._exe:
            return cls._exe
        tentativas = []

        cand = shutil.which("ffmpeg")
        tentativas.append(f"PATH ({cand or 'nada'})")
        if not cand:
            for caminho in cls.CAMINHOS:
                tentativas.append(caminho)
                if os.path.exists(caminho) and os.access(caminho, os.X_OK):
                    cand = caminho
                    break
        if not cand:
            try:
                import imageio_ffmpeg
                embutido = imageio_ffmpeg.get_ffmpeg_exe()
                tentativas.append(f"imageio-ffmpeg ({embutido})")
                if embutido and os.path.exists(embutido):
                    if not os.access(embutido, os.X_OK):
                        os.chmod(embutido, 0o755)
                    # confirma que o binário realmente roda nesta máquina
                    teste = subprocess.run([embutido, "-version"],
                                           stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL,
                                           stdin=subprocess.DEVNULL, timeout=20)
                    if teste.returncode == 0:
                        cand = embutido
                    else:
                        tentativas.append("o ffmpeg embarcado não executou")
            except Exception as exc:
                tentativas.append(f"imageio-ffmpeg falhou: {exc}")
        if not cand:
            cls.motivo = " · ".join(tentativas)
            raise RuntimeError("ffmpeg indisponível (" + cls.motivo[:200] + ")")
        # deixa o PATH completo para os subprocessos
        os.environ["PATH"] = os.path.dirname(cand) + os.pathsep + \
            os.environ.get("PATH", "")
        cls._exe = cand
        return cand

    @classmethod
    def run(cls, args: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run([cls.exe()] + args, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                              **opcoes_processo())

    @classmethod
    def duration(cls, path: str) -> float:
        return cls._memo(("dur", path), lambda: cls._duration_raw(path))

    @classmethod
    def _duration_raw(cls, path: str) -> float:
        if not cls.disponivel():
            return duracao_sem_ffmpeg(path)
        p = cls.run(["-hide_banner", "-i", path])
        m = re.search(r"Duration:\s*(\d+):(\d\d):(\d\d\.\d+)",
                      p.stderr.decode("utf-8", "ignore"))
        if not m:
            return 0.0
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))

    @classmethod
    def silences(cls, path: str, threshold_db: int, min_ms: int) -> list[tuple[float, float]]:
        return cls._memo(("sil", path, threshold_db, min_ms),
                         lambda: cls._silences_raw(path, threshold_db, min_ms))

    @classmethod
    def _silences_raw(cls, path: str, threshold_db: int, min_ms: int) -> list[tuple[float, float]]:
        if not cls.disponivel():
            return []
        p = cls.run(["-hide_banner", "-nostats", "-i", path, "-af",
                     f"silencedetect=noise={threshold_db}dB:d={max(min_ms, 1) / 1000:.3f}",
                     "-f", "null", "-"])
        log = p.stderr.decode("utf-8", "ignore")
        out: list[tuple[float, float]] = []
        start: float | None = None
        for m in re.finditer(r"silence_(start|end):\s*(-?[\d.]+)", log):
            if m.group(1) == "start":
                start = max(0.0, float(m.group(2)))
            elif start is not None:
                out.append((start, float(m.group(2))))
                start = None
        if start is not None:
            out.append((start, cls.duration(path)))
        return out

    @classmethod
    def peaks(cls, path: str, buckets: int = 2400) -> list[float]:
        return cls._memo(("pk", path, buckets),
                         lambda: cls._peaks_raw(path, buckets))

    @classmethod
    def _peaks_raw(cls, path: str, buckets: int = 2400) -> list[float]:
        if not cls.disponivel():
            return []
        p = subprocess.run([cls.exe(), "-v", "quiet", "-i", path, "-ac", "1",
                            "-ar", "8000", "-f", "s16le", "-"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           stdin=subprocess.DEVNULL, **opcoes_processo())
        raw = p.stdout
        if len(raw) < 4:
            return []
        s = array.array("h")
        s.frombytes(raw[: len(raw) - (len(raw) % 2)])
        if not len(s):
            return []
        step = max(1, len(s) // buckets)
        env = []
        for i in range(0, len(s), step):
            chunk = s[i:i + step]
            if not chunk:
                break
            env.append(max(abs(min(chunk)), abs(max(chunk))) / 32768.0)
        return env


def duracao_sem_ffmpeg(path: str) -> float:
    """Duração aproximada sem ffmpeg: cabeçalho do WAV ou bitrate do MP3."""
    try:
        if path.lower().endswith(".wav"):
            import wave
            with wave.open(path, "rb") as w:
                return w.getnframes() / float(w.getframerate() or 1)
        if path.lower().endswith(".mp3"):
            taxas = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256,
                     320, 0]
            dados = Path(path).read_bytes()
            i = 0
            if dados[:3] == b"ID3":                    # pula a tag ID3v2
                i = 10 + ((dados[6] & 0x7F) << 21 | (dados[7] & 0x7F) << 14
                          | (dados[8] & 0x7F) << 7 | (dados[9] & 0x7F))
            while i < len(dados) - 4:
                if dados[i] == 0xFF and (dados[i + 1] & 0xE0) == 0xE0:
                    kbps = taxas[(dados[i + 2] >> 4) & 0x0F]
                    if kbps:
                        return (len(dados) - i) * 8 / (kbps * 1000.0)
                    break
                i += 1
        # último recurso: estimativa por tamanho, supondo 128 kbps
        return Path(path).stat().st_size * 8 / 128000.0
    except Exception:
        return 0.0


class Tocador:
    """Reprodução com pausa e posição, sem depender de biblioteca externa.

    Ordem: just_playback (se instalado) -> afplay no macOS -> winsound no
    Windows (convertendo para WAV com o ffmpeg). O tempo é contado pelo
    relógio, o que basta para mover o cursor na onda.
    """

    def __init__(self):
        self.motor = ""
        self.playback = None
        self.proc = None
        self.arquivo = ""
        self.total = 0.0
        self.inicio = 0.0
        self.offset = 0.0
        self.tocando = False
        self.temp_wav = ""
        try:
            from just_playback import Playback
            self.playback = Playback()
            self.motor = "just_playback"
        except Exception:
            self.motor = "afplay" if MACOS else ("winsound" if WINDOWS else "")

    # -- estado ------------------------------------------------------------
    @property
    def duracao(self) -> float:
        return self.total

    @property
    def posicao(self) -> float:
        if self.motor == "just_playback" and self.playback is not None:
            try:
                return float(self.playback.curr_pos)
            except Exception:
                return 0.0
        if self.tocando:
            corrido = self.offset + (time.time() - self.inicio)
            # trava no fim só quando a duração é conhecida; com ela zerada o
            # cursor pararia no começo e o áudio pareceria travado
            return min(self.total, corrido) if self.total > 0 else corrido
        return self.offset

    @property
    def ativo(self) -> bool:
        if self.motor == "just_playback" and self.playback is not None:
            try:
                return bool(self.playback.playing)
            except Exception:
                return False
        # com afplay quem manda é o processo, não o relógio: ele começa a soar
        # uns décimos depois do Popen, e matar no tempo estimado cortava o fim
        # da frase. Enquanto o processo viver, o áudio ainda está tocando.
        if self.proc is not None:
            if self.proc.poll() is None:
                return True
            self.proc = None
            self.offset = 0.0
            self.tocando = False
            return False
        # winsound não dá processo para acompanhar: espera o tempo estimado com
        # uma folga, senão o fim some quando a duração vem um pouco curta
        if self.tocando:
            corrido = self.offset + (time.time() - self.inicio)
            limite = (self.total + 0.6) if self.total > 0 else 3600.0
            if corrido >= limite:
                self.parar()
        return self.tocando

    # -- controle ----------------------------------------------------------
    def carregar(self, caminho: str):
        if caminho == self.arquivo:
            return
        self.parar()
        self.arquivo = caminho
        self.total = FF.duration(caminho) or 0.0
        self.offset = 0.0
        self.temp_wav = ""
        if self.motor == "just_playback" and self.playback is not None:
            try:
                self.playback.load_file(caminho)
            except Exception:
                self.motor = "afplay" if MACOS else ("winsound" if WINDOWS else "")

    def tocar(self, de: float | None = None):
        if de is not None:
            self.offset = max(0.0, min(de, max(0.0, self.total - 0.05)))
        if self.motor == "just_playback" and self.playback is not None:
            try:
                if not self.playback.playing:
                    self.playback.play()
                self.playback.seek(self.offset)
                self.tocando = True
                return
            except Exception:
                pass
        self._matar()
        try:
            # afplay e winsound não sabem começar do meio: quando é preciso
            # retomar, o ffmpeg corta um trecho a partir do ponto pedido
            fonte = self.arquivo
            if self.offset > 0.05 and FF.disponivel():
                corte = str(Path(tempfile.gettempdir()) /
                            f"d1_seek_{abs(hash(self.arquivo))}.wav")
                FF.run(["-y", "-loglevel", "error", "-ss", f"{self.offset:.2f}",
                        "-i", self.arquivo, "-ac", "2", "-ar", "44100", corte])
                if os.path.exists(corte):
                    fonte = corte
            if MACOS:
                self.proc = subprocess.Popen(
                    ["afplay", fonte], stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, **opcoes_processo())
            elif WINDOWS:
                import winsound
                if fonte == self.arquivo:
                    if not self.temp_wav:
                        destino = str(Path(tempfile.gettempdir()) /
                                      f"d1_play_{abs(hash(self.arquivo))}.wav")
                        FF.run(["-y", "-loglevel", "error", "-i", self.arquivo,
                                "-ac", "2", "-ar", "44100", destino])
                        self.temp_wav = destino
                    fonte = self.temp_wav
                winsound.PlaySound(fonte,
                                   winsound.SND_FILENAME | winsound.SND_ASYNC)
            else:
                return
            self.inicio = time.time()
            self.tocando = True
        except Exception:
            self.tocando = False

    def pausar(self):
        pos = self.posicao
        if self.motor == "just_playback" and self.playback is not None:
            try:
                self.playback.pause()
                self.tocando = False
                return
            except Exception:
                pass
        self._matar()
        self.offset = pos
        self.tocando = False

    def parar(self):
        self._matar()
        if self.motor == "just_playback" and self.playback is not None:
            try:
                self.playback.stop()
            except Exception:
                pass
        self.offset = 0.0
        self.tocando = False

    def procurar(self, segundos: float):
        estava = self.ativo
        self.offset = max(0.0, min(segundos, max(0.0, self.total - 0.05)))
        if estava:
            self.tocar(self.offset)
        else:
            self._matar()

    def _matar(self):
        if self.proc is not None:
            try:
                self.proc.terminate()
            except Exception:
                pass
            self.proc = None
        if WINDOWS:
            try:
                import winsound
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass


def keep_ranges(total: float, silences: list[tuple[float, float]],
                padding_ms: int) -> list[tuple[float, float]]:
    pad = max(0, padding_ms) / 1000.0
    cuts = [(max(0.0, s + pad), min(total, e - pad)) for s, e in silences
            if (e - pad) - (s + pad) > 0.02]
    keep, cursor = [], 0.0
    for s, e in cuts:
        if s > cursor + 0.02:
            keep.append((cursor, s))
        cursor = max(cursor, e)
    if total - cursor > 0.02:
        keep.append((cursor, total))
    return keep or [(0.0, total)]


def atempo_chain(speed: float) -> list[str]:
    if abs(speed - 1.0) < 0.001:
        return []
    parts, rem = [], speed
    while rem > 2.0:
        parts.append("atempo=2.0")
        rem /= 2.0
    while rem < 0.5:
        parts.append("atempo=0.5")
        rem /= 0.5
    parts.append(f"atempo={rem:.6f}")
    return parts


def erro_amigavel(msg: str) -> str:
    """Traduz os erros crus da HeyGen para algo que dá para agir em cima."""
    m = msg.lower()
    if "content_policy" in m or "nsfw" in m:
        return ("a HeyGen recusou o conteúdo (filtro automático de imagem). "
                "Nada foi cobrado. Isso quase sempre é a FOTO: use um "
                "enquadramento dos ombros para cima, com roupa, sem marca "
                "d'água e sem rosto de famoso. Se a foto for claramente "
                "inocente, é falso positivo do filtro — tente outra foto da "
                "mesma pessoa ou gere pelo site para ver o detalhe")
    if "insufficient" in m and "credit" in m:
        return "créditos insuficientes na conta HeyGen para este vídeo"
    if "rate limit" in m or "429" in m:
        return "a HeyGen limitou o ritmo; espere um minuto e tente de novo"
    if "engine" in m and any(x in m for x in ("not support", "unsupported",
                                               "not eligible", "ineligible",
                                               "not available", "not allowed")):
        return ("este avatar não aceita o motor escolhido (looks antigos não "
                "entram no Avatar 6 nem no V). Troque o motor "
                "para Avatar IV ou escolha outro avatar. Detalhe: " + msg[:160])
    return msg


def process_audio(src: str, out_wav: str, cut: bool, threshold_db: int,
                  min_ms: int, padding_ms: int, speed: float) -> tuple[str, float]:
    if not FF.disponivel():
        # sem ffmpeg o áudio vai como está; o vídeo é gerado do mesmo jeito
        return src, duracao_sem_ffmpeg(src)
    total = FF.duration(src)
    segs = keep_ranges(total, FF.silences(src, threshold_db, min_ms), padding_ms) \
        if cut else [(0.0, total)]

    chain, labels = [], []
    for i, (s, e) in enumerate(segs):
        chain.append(f"[0:a]atrim=start={s:.3f}:end={e:.3f},asetpts=N/SR/TB[s{i}]")
        labels.append(f"[s{i}]")
    if len(segs) > 1:
        chain.append("".join(labels) + f"concat=n={len(segs)}:v=0:a=1[cat]")
    else:
        chain.append("[s0]anull[cat]")
    last = "[cat]"
    tempo = atempo_chain(speed)
    if tempo:
        chain.append(last + ",".join(tempo) + "[out]")
        last = "[out]"

    p = FF.run(["-y", "-hide_banner", "-loglevel", "error", "-i", src,
                "-filter_complex", ";".join(chain), "-map", last,
                "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le", out_wav])
    if p.returncode != 0 or not os.path.exists(out_wav):
        raise RuntimeError("falha ao processar o áudio: "
                           + p.stderr.decode("utf-8", "ignore")[-250:])
    return out_wav, FF.duration(out_wav)


def estimate_duration(src: str, cut: bool, thr: int, min_ms: int,
                      pad: int, speed: float) -> float:
    total = FF.duration(src)
    kept = sum(e - s for s, e in keep_ranges(total, FF.silences(src, thr, min_ms), pad)) \
        if cut else total
    return kept / max(0.1, speed)


# Taxa medida: para o motor sem preço publicado (Avatar 6), o app soma o que
# saiu do saldo e os segundos renderizados em cfg["taxas_medidas"] e divide.
# Abaixo de TAXA_MIN_S acumulados o arredondamento do saldo (créditos
# inteiros) domina a conta, então a taxa ainda não é usada.
TAXA_MIN_S = 20.0


def chave_taxa(motor: str, look_video: bool, has_motion: bool) -> str:
    return "|".join((motor, "video" if look_video else "foto",
                     "motion" if has_motion else "normal"))


def aprender_taxa(medidas: dict, motor: str, look_video: bool, has_motion: bool,
                  creditos: float, segundos: float) -> None:
    """Soma um render medido (débito real no saldo + duração) à taxa do motor."""
    if creditos <= 0 or segundos <= 0:
        return
    chave = chave_taxa(motor, look_video, has_motion)
    try:
        c, s = (float(x) for x in medidas.get(chave, (0.0, 0.0)))
    except (TypeError, ValueError):
        c, s = 0.0, 0.0
    medidas[chave] = [round(c + creditos, 2), round(s + segundos, 2)]


def taxa_aprendida(medidas: dict | None, motor: str, look_video: bool,
                   has_motion: bool) -> float:
    """Créditos por minuto medidos nos renders deste app; 0.0 se ainda não há
    medição suficiente."""
    try:
        c, s = (float(x) for x in (medidas or {}).get(
            chave_taxa(motor, look_video, has_motion), (0.0, 0.0)))
    except (TypeError, ValueError):
        return 0.0
    return c / s * 60.0 if (s >= TAXA_MIN_S and c > 0) else 0.0


CREDITS_6_INICIAL = 48.0      # mesma taxa do Avatar V; trocada pela medida


def taxa_motor(has_motion: bool, look_video: bool, motor: str,
               medidas: dict | None = None) -> float:
    """Créditos por minuto. 0.0 = a HeyGen não publica o preço deste motor e o
    app ainda não mediu (Avatar 6 antes do primeiro render)."""
    if motor in AVATAR_6:
        # A HeyGen não publicou a taxa do Avatar 6 (conferido em 13/11/2026 no
        # help center e na documentação da API). Até o primeiro render medido,
        # vale a estimativa inicial; depois, a taxa real do saldo.
        return taxa_aprendida(medidas, motor, look_video, has_motion)             or CREDITS_6_INICIAL
    if motor == "avatar_v":
        return CREDITS_V               # mesma taxa com ou sem motion
    if look_video:
        return CREDITS_VIDEO           # o Avatar IV só segue o motion em foto
    return CREDITS_FOTO + (CREDITS_MOTION if has_motion else 0.0)


def credits_for(seconds: float, has_motion: bool, look_video: bool = False,
                motor: str = "avatar_iv", medidas: dict | None = None) -> int:
    """Estimativa em créditos; 0 quando a taxa do motor ainda não é conhecida."""
    per_min = taxa_motor(has_motion, look_video, motor, medidas)
    if per_min <= 0:
        return 0
    return max(1, math.ceil(seconds / 60.0 * per_min))


# ----------------------------------------------------------------------------
# Cliente HeyGen
# ----------------------------------------------------------------------------

# ----------------------------------------------------------------------------
# Erros da API
# ----------------------------------------------------------------------------

def _epoch(valor) -> float:
    """Converte data de criação em segundos.

    A HeyGen manda ora epoch (s, ms ou µs), ora texto ISO 8601. Sem isso não dá
    para ordenar as vozes da mais nova para a mais velha.
    """
    if valor in (None, "", 0):
        return 0.0
    if isinstance(valor, bool):
        return 0.0
    if isinstance(valor, (int, float)):
        n = float(valor)
        while n > 4e10:               # ms, µs ou ns viram segundos
            n /= 1000.0
        return n if n > 0 else 0.0
    s = str(valor).strip()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return _epoch(float(s))
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def parse_voice(v: dict, tipo: str = "public") -> dict:
    """Normaliza uma voz do catálogo da HeyGen."""
    vid = str(_dig(v, "voice_id", "id", default=""))
    return {
        "id": vid,
        "name": str(_dig(v, "name", "display_name", default=vid)),
        "lang": str(_dig(v, "language", "locale", default="")),
        "gender": str(_dig(v, "gender", default="")),
        "preview": str(_dig(v, "preview_audio_url", "preview_url", default="")),
        "engine": "",
        "starfish": False,
        # o que a própria HeyGen diz que esta voz aceita
        "engines": [str(x).lower() for x in (v.get("available_engines") or [])],
        "padrao": str(v.get("default_engine") or "").lower(),
        "pausa": bool(v.get("support_pause")),
        "tem_locale": bool(v.get("support_locale")),
        # catálogo novo (HeyGen Voice): instant ou professional
        "modo": str(v.get("mode") or "").lower(),
        "mine": tipo == "private",
        "criado": _epoch(_dig(v, "create_time", "created_at", "created_ts",
                              "createTime", "created_time", "create_at",
                              "created", "updated_at", default=0)),
    }


def ordenar_recentes(lista: list[dict], sem_data_invertido: bool = False) -> list[dict]:
    """Mais recente primeiro, como nas páginas da HeyGen.

    Quem tem data de criação vai na frente, da mais nova para a mais antiga.
    Quem não tem (a API nem sempre manda) fica depois: na ordem em que veio ou
    na ordem inversa, conforme o endpoint costuma devolver.
    """
    com = [v for v in lista if float(v.get("criado", 0) or 0) > 0]
    sem = [v for v in lista if float(v.get("criado", 0) or 0) <= 0]
    com.sort(key=lambda v: float(v.get("criado", 0)), reverse=True)
    sem.sort(key=lambda v: v.get("ordem", 0), reverse=sem_data_invertido)
    return com + sem


def parse_look(v: dict) -> dict:
    """Normaliza um avatar do catálogo da conta."""
    return {
        "id": str(_dig(v, "id", "look_id", default="")),
        "nome": str(_dig(v, "name", default="avatar")),
        "tipo": str(v.get("avatar_type") or "").lower(),   # photo_avatar / digital_twin / studio_avatar
        "engines": [str(x).lower()
                    for x in (v.get("supported_api_engines") or [])],
        "previa": str(_dig(v, "preview_image_url", default="")),
        "status": str(_dig(v, "status", default="")).lower(),
        "criado": _epoch(_dig(v, "create_time", "created_at", "created_ts",
                              "createTime", "created_time", "create_at",
                              "created", "updated_at", default=0)),
    }


MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
        "webp": "image/webp", "mp3": "audio/mpeg", "wav": "audio/wav",
        "m4a": "audio/mp4", "aac": "audio/aac", "flac": "audio/flac",
        "ogg": "audio/ogg", "mp4": "video/mp4", "mov": "video/quicktime",
        "m4v": "video/x-m4v"}


def mime_de(path: str) -> str:
    return MIME.get(Path(path).suffix.lower().lstrip("."),
                    "application/octet-stream")


# A HeyGen só aceita alguns formatos de áudio no envio: um M4A é recusado com
# "Content type not supported audio/x-m4a", mesmo declarando audio/mp4. MP3 e
# WAV passam sempre, então qualquer outro formato é convertido antes de subir.
AUDIO_UPLOAD_OK = (".mp3", ".wav")


def audio_para_upload(caminho: str, pasta: Path) -> str:
    """Devolve um áudio que a HeyGen aceita, convertendo para MP3 se preciso."""
    p = Path(caminho)
    if p.suffix.lower() in AUDIO_UPLOAD_OK:
        return caminho
    if not FF.disponivel():
        raise RuntimeError(
            f"a HeyGen não aceita arquivos {p.suffix.upper().lstrip('.')} e o "
            "ffmpeg não está disponível para converter. Exporte o áudio em MP3 "
            "ou WAV e tente de novo.")
    pasta.mkdir(parents=True, exist_ok=True)
    saida = pasta / f"{p.stem[:40]}_envio.mp3"
    # -vn descarta a capa embutida, comum em M4A, que atrapalha a conversão
    r = FF.run(["-y", "-hide_banner", "-loglevel", "error", "-i", str(p),
                "-vn", "-ar", "44100", "-b:a", "192k", str(saida)])
    if r.returncode != 0 or not saida.exists() or saida.stat().st_size == 0:
        raise RuntimeError("não deu para converter o áudio para MP3: "
                           + r.stderr.decode("utf-8", "ignore")[-200:])
    return str(saida)


def status_video(r: dict) -> dict:
    """Normaliza a resposta de status de um vídeo (REST e MCP são iguais)."""
    return {"status": str(_dig(r, "status", default="processing")).lower(),
            "url": _dig(r, "video_url", "url", default=""),
            "srt": _dig(r, "subtitle_url", "caption_url", default=""),
            "progress": _dig(r, "progress", "percent", "percentage", default=0),
            "page": _dig(r, "video_page_url", default=""),
            # versão com a legenda queimada, quando a HeyGen gera à parte
            "legendado": _dig(r, "captioned_video_url", default="") or "",
            "error": _dig(r, "failure_message", "error", "message", default=""),
            # a resposta inteira, para erros_crus.log (failure_code etc.)
            "bruto": r}


# Ajuste fino de voz. O POST /v3/voices/speech recusa estabilidade, semelhança,
# estilo, speaker boost, volume e tom, e não existe rota para gravar esses
# valores na voz (PATCH/PUT em /v3/voices/{id} dão 405). O único caminho em que
# a HeyGen aceita tudo é o texto falado DENTRO de um vídeo. Então a prévia fina
# pede um vídeo de imagem parada narrada (cena `image` do tipo studio), que
# rende em ~20 s e custou 1 crédito num teste de 5 s (05/10/2026), e o app
# extrai o áudio com o ffmpeg. Faixas conferidas na API: speed 0,5–1,5; pitch
# até ±50; volume 0–1; estabilidade/semelhança/estilo 0–1; motores elevenlabs,
# fish e starfish (orca não entra aqui).
# CUIDADO: esta rota NÃO valida a voz no pedido: voz inexistente é aceita, cria
# o vídeo e ele falha depois. Não dá para sondar com pedidos "inválidos".
MODELOS_3_PASSOS = ("eleven_v3", "eleven_v4")    # estabilidade só em 0, 0,5 ou 1
ESTAB_NOME = {0.0: "Criativa", 0.5: "Natural", 1.0: "Robusta"}


def montar_fala_fina(voice_id: str, texto: str, ajustes: dict, imagem_asset: str,
                     titulo: str = "Prévia de voz D1") -> dict:
    vs: dict = {"speed": round(max(0.5, min(1.5, float(ajustes.get("speed", 1.0)))), 2),
                "pitch": int(max(-50, min(50, float(ajustes.get("pitch", 0))))),
                "volume": round(max(0.0, min(1.0, float(ajustes.get("volume", 1.0)))), 2)}
    if ajustes.get("locale"):
        vs["locale"] = ajustes["locale"]
    engine, model = ajustes.get("engine", ""), ajustes.get("model", "")
    if engine == "elevenlabs":
        estab = max(0.0, min(1.0, float(ajustes.get("stability", 0.5))))
        if model in MODELOS_3_PASSOS:
            estab = round(estab * 2) / 2
        es = {"engine_type": "elevenlabs", "stability": round(estab, 2),
              "similarity_boost": round(max(0.0, min(1.0, float(
                  ajustes.get("similarity", 0.75)))), 2),
              "style": round(max(0.0, min(1.0, float(ajustes.get("style", 0.0)))), 2),
              "use_speaker_boost": bool(ajustes.get("boost", True))}
        if model:
            es["model"] = model
        vs["engine_settings"] = es
    elif engine == "starfish":
        vs["engine_settings"] = {"engine_type": "starfish"}
    return {"type": "studio", "title": titulo[:80], "resolution": "720p",
            "aspect_ratio": "1:1",
            "scenes": [{"type": "image",
                        "source": {"type": "asset_id", "asset_id": imagem_asset},
                        "script": texto, "voice_id": voice_id,
                        "voice_settings": vs}]}


# fidelidade do clone à gravação (campo `similarity` da HeyGen)
CLONE_NIVEIS = {"Média": "medium", "Alta": "high", "Muito alta": "extra_high",
                "Máxima": "max"}
CLONE_COMPARAR = ("Alta", "Muito alta", "Máxima")
MOTOR_APOS_CLONAR = "ElevenLabs V4"     # motor em que a voz clonada fica
HV_MODELOS = ("heygen-voice-1", "heygen-voice-1-turbo", "heygen-voice-1-turbo-free")
STS_MAX_S = 300.0        # limite da HeyGen por gravação na troca de voz
VOZ_PRONTA = ("active", "complete", "completed", "ready", "success")
VOZ_FALHOU = ("failed", "error")


def idioma_iso(locale: str) -> str:
    """O HeyGen Voice não tem sotaque regional: "pt-BR" vira "pt"."""
    return (locale or "").split("-")[0].strip().lower()


def args_heygen_voice(voice_id: str, text: str, model: str, opcoes: dict,
                      camel: bool) -> dict:
    """Pedido de fala do HeyGen Voice (POST /v3/models/audio/tts e a ferramenta
    create_speech do MCP). `camel` troca os nomes para o formato do MCP.

    Voz instantânea: só `expressiveness_boost` e as marcações no texto valem.
    Voz profissional: `speed`, `pitch_shift`, `pitch_variance` e `seed`.
    """
    o = opcoes or {}
    profissional = o.get("modo") == "professional"
    a: dict = {"voice_id": voice_id, "text": text}
    if model in HV_MODELOS:
        a["model"] = model
    if idioma_iso(o.get("locale", "")):
        a["language"] = idioma_iso(o["locale"])
    if o.get("normalizar") in ("on", "off"):
        a["apply_text_normalization"] = o["normalizar"]
    dic = o.get("pronuncia") or {}
    if dic and model != "heygen-voice-1-turbo-free":
        a["pronunciation_dictionary"] = dict(dic)
    if profissional:
        vel = float(o.get("speed", 1.0) or 1.0)
        if abs(vel - 1.0) > 0.01:
            a["speed"] = round(max(0.5, min(2.0, vel)), 2)
        if abs(float(o.get("pitch_shift", 0) or 0)) > 0.01:
            a["pitch_shift"] = round(float(o["pitch_shift"]), 1)
        if abs(float(o.get("pitch_variance", 1.0) or 1.0) - 1.0) > 0.01:
            a["pitch_variance"] = round(float(o["pitch_variance"]), 2)
        if o.get("seed"):
            a["seed"] = int(o["seed"])
    elif o.get("boost") is not None:
        a["expressiveness_boost"] = round(max(0.0, min(1.0, float(o["boost"]))), 2)
    if camel:
        a = {_camel(k): v for k, v in a.items()}
    return a


def ler_pronuncias(texto: str) -> dict:
    """Linhas "Termo = /ipa/" viram o dicionário de pronúncia. Linha sem as
    barras do IPA é ignorada (a HeyGen recusaria o pedido inteiro)."""
    out: dict = {}
    for linha in (texto or "").splitlines():
        if "=" not in linha:
            continue
        termo, ipa = (x.strip() for x in linha.split("=", 1))
        if termo and len(ipa) > 2 and ipa.startswith("/") and ipa.endswith("/"):
            out[termo] = ipa
    return out


def texto_falado(texto: str) -> str:
    """O que a voz realmente diz: sem pausas, marcações e pronúncias inline."""
    t = re.sub(r"<break[^>]*>|\[[^\[\]\n]{1,60}\]", " ", texto or "")
    t = re.sub(r"<pron[^>]*>(.*?)</pron>", r"\1", t)
    return re.sub(r"\s+", " ", t).strip()


def pausas_do_texto(texto: str) -> float:
    """Segundos de pausa pedidos no texto (<break time="1s"/> e [pause])."""
    total = 0.0
    for m in re.finditer(r'<break[^>]*time="([\d.]+)(ms|s)"', texto or ""):
        v = float(m.group(1) or 0)
        total += v / 1000.0 if m.group(2) == "ms" else v
    return total + 0.6 * len(re.findall(r"\[pause\]", texto or "", flags=re.I))


RITMO_PADRAO = 14.5       # caracteres falados por segundo, antes de medir
RITMO_MIN_CHARS = 120     # a partir daqui o ritmo medido passa a valer


def aprender_ritmo(medidas: dict, chave: str, chars: int, segundos: float) -> None:
    """Acumula [caracteres, segundos a 1,0x] por voz. É o que deixa a previsão
    de duração da aba Voz no ritmo real de cada voz."""
    if chars < 20 or segundos <= 0.5:
        return
    for k in (chave, "*"):
        a = medidas.get(k) or [0, 0.0]
        medidas[k] = [int(a[0]) + int(chars), round(float(a[1]) + segundos, 2)]


def ritmo_da_voz(medidas: dict, chave: str) -> tuple:
    """(caracteres por segundo, origem): "voz", "geral" ou "padrao"."""
    for k, origem in ((chave, "voz"), ("*", "geral")):
        a = (medidas or {}).get(k)
        if a and a[0] >= RITMO_MIN_CHARS and a[1] > 0:
            return max(6.0, min(30.0, a[0] / a[1])), origem
    return RITMO_PADRAO, "padrao"


def prever_fala(texto: str, velocidade: float, medidas: dict, chave: str) -> tuple:
    """(segundos previstos, origem do ritmo) para o texto da aba Voz."""
    falado = texto_falado(texto)
    if not falado:
        return 0.0, "padrao"
    cps, origem = ritmo_da_voz(medidas, chave)
    vel = max(0.5, min(2.0, float(velocidade or 1.0)))
    return len(falado) / cps / vel + pausas_do_texto(texto), origem


def eh_mp3(caminho: str) -> bool:
    try:
        with open(caminho, "rb") as f:
            cab = f.read(4)
    except OSError:
        return False
    return cab[:3] == b"ID3" or (len(cab) > 1 and cab[0] == 0xFF and cab[1] & 0xE0 == 0xE0)


def finalizar_mp3(origem: str, destino: str, velocidade: float = 1.0) -> str:
    """Garante um MP3 de verdade em `destino` (o HeyGen Voice devolve WAV) e,
    se pedido, acelera ou desacelera sem mudar o tom (`atempo`)."""
    vel = max(0.5, min(2.0, float(velocidade or 1.0)))
    if eh_mp3(origem) and abs(vel - 1.0) < 0.01:
        if os.path.abspath(origem) != os.path.abspath(destino):
            shutil.copyfile(origem, destino)
        return destino
    if not FF.disponivel():
        if os.path.abspath(origem) != os.path.abspath(destino):
            shutil.copyfile(origem, destino)
        return destino
    args = ["-y", "-hide_banner", "-loglevel", "error", "-i", origem, "-vn"]
    if abs(vel - 1.0) >= 0.01:
        args += ["-filter:a", f"atempo={vel:.3f}"]
    tmp = destino + ".tmp.mp3"
    r = FF.run(args + ["-ar", "44100", "-b:a", "192k", tmp])
    if r.returncode != 0 or not os.path.exists(tmp):
        raise RuntimeError("não deu para converter o áudio para MP3: "
                           + r.stderr.decode("utf-8", "ignore")[-200:])
    os.replace(tmp, destino)
    return destino


def partes_para_sts(caminho: str, pasta: Path, limite: float = STS_MAX_S) -> list:
    """Divide um áudio longo em trechos que a troca de voz aceita (até 300 s),
    cortando no silêncio mais próximo. Devolve [(arquivo, segundos)].

    Áudio curto num formato que a HeyGen aceita vai como está.
    """
    dur = FF.duration(caminho) if FF.disponivel() else 0.0
    p = Path(caminho)
    if dur and dur <= limite - 2:
        return [(audio_para_upload(caminho, pasta), dur)]
    if not dur:
        return [(audio_para_upload(caminho, pasta), 0.0)]
    alvo, minimo = limite - 20.0, limite * 0.55
    try:
        sil = [((a + b) / 2.0) for a, b in FF.silences(caminho, -35, 250)]
    except Exception:
        sil = []
    cortes, ini = [], 0.0
    while dur - ini > limite - 2:
        cand = [t for t in sil if ini + minimo <= t <= ini + alvo]
        fim = max(cand) if cand else ini + alvo
        cortes.append((ini, fim))
        ini = fim
    cortes.append((ini, dur))
    pasta.mkdir(parents=True, exist_ok=True)
    out = []
    for i, (a, b) in enumerate(cortes, 1):
        parte = pasta / f"{p.stem[:30]}_parte{i:02d}.wav"
        r = FF.run(["-y", "-hide_banner", "-loglevel", "error", "-ss", f"{a:.3f}",
                    "-t", f"{b - a:.3f}", "-i", caminho, "-vn", "-ar", "44100",
                    "-ac", "1", "-c:a", "pcm_s16le", str(parte)])
        if r.returncode != 0 or not parte.exists():
            raise RuntimeError("não deu para dividir o áudio: "
                               + r.stderr.decode("utf-8", "ignore")[-200:])
        out.append((str(parte), b - a))
    return out


def juntar_audios(partes: list, destino: str) -> str:
    """Emenda os trechos convertidos, na ordem, num WAV só."""
    if len(partes) == 1:
        shutil.copyfile(partes[0], destino)
        return destino
    args = ["-y", "-hide_banner", "-loglevel", "error"]
    for p in partes:
        args += ["-i", p]
    filtro = "".join(f"[{i}:a]" for i in range(len(partes))) + \
        f"concat=n={len(partes)}:v=0:a=1[a]"
    r = FF.run(args + ["-filter_complex", filtro, "-map", "[a]", "-ar", "44100",
                       "-c:a", "pcm_s16le", destino])
    if r.returncode != 0 or not os.path.exists(destino):
        raise RuntimeError("não deu para juntar os trechos: "
                           + r.stderr.decode("utf-8", "ignore")[-200:])
    return destino


def id_de_voz(r: dict) -> str:
    vid = _dig(r, "voice_id", "voice_clone_id", "id")
    if not vid:
        raise ApiError(f"a HeyGen não devolveu o id da voz: {str(r)[:200]}")
    return str(vid)


def resposta_fala(r: dict) -> dict:
    url = _dig(r, "audio_url", "url")
    if not url:
        raise ApiError(f"a HeyGen não devolveu o áudio: {str(r)[:200]}")
    palavras = _dig(r, "word_timestamps", default=[])
    return {"url": str(url),
            "duration": float(_dig(r, "duration", default=0) or 0),
            "engine": _texto(_dig(r, "engine", default="")).lower(),
            "palavras": palavras if isinstance(palavras, list) else []}


def _camel(k: str) -> str:
    p = k.split("_")
    return p[0] + "".join(x[:1].upper() + x[1:] for x in p[1:])


def _erro_de_formato(msg: str) -> bool:
    """Recusa pelo formato dos argumentos (nada foi criado): vale tentar a
    outra forma. Qualquer outro erro sobe direto."""
    m = msg.lower()
    return any(x in m for x in ("400", "422", "invalid", "required", "unknown",
                                "missing", "extra", "validation", "field"))


def _achar_url(obj, marca: str) -> str:
    """Primeira URL da resposta cujo caminho contém `marca` (".srt", ".vtt")."""
    pilha = [obj]
    while pilha:
        cur = pilha.pop(0)
        if isinstance(cur, dict):
            pilha.extend(cur.values())
        elif isinstance(cur, list):
            pilha.extend(cur)
        elif isinstance(cur, str) and cur.startswith("http") and \
                marca in cur.split("?")[0].lower():
            return cur
    return ""


def _texto(v) -> str:
    return "" if v is None else str(v)


def status_traducao(r: dict) -> dict:
    return {"status": _texto(_dig(r, "status", default="pending")).lower(),
            "url": _texto(_dig(r, "video_url", "output_video_url", "url",
                               default="")),
            "srt": _texto(_dig(r, "srt_url", "caption_srt_url", "caption_url",
                               "subtitle_url", default="")) or _achar_url(r, ".srt"),
            "idioma": _texto(_dig(r, "output_language", default="")),
            "error": _texto(_dig(r, "failure_message", "error_message",
                                 default=""))}


def ids_traducao(r: dict, idiomas: list) -> list:
    """[(id, idioma)] de um pedido de tradução: a HeyGen cria um por idioma."""
    def idi(i):
        return idiomas[i] if i < len(idiomas) else ""
    lista = _dig(r, "video_translation_ids", default=None)
    if isinstance(lista, list) and lista:
        return [(str(x), idi(i)) for i, x in enumerate(lista) if x]
    itens = _dig(r, "video_translations", "translations", "items", default=None)
    if isinstance(itens, list) and itens:
        out = []
        for i, it in enumerate(itens):
            if isinstance(it, dict):
                tid = _dig(it, "video_translation_id", "id", default="")
                if tid:
                    out.append((str(tid), _texto(it.get("output_language")) or idi(i)))
            elif isinstance(it, str) and it:
                out.append((it, idi(i)))
        if out:
            return out
    um = _dig(r, "video_translation_id", "id", default="")
    return [(str(um), idi(0))] if um else []


def status_limpeza(r: dict) -> dict:
    url = _dig(r, "output_url", "cleaned_video_url", "output_video_url",
               "result_url", "download_url", "video_url", default="")
    if not url:
        saida = _dig(r, "output", "result", default={})
        url = _dig(saida, "url", "video_url", default="") if isinstance(saida, dict) \
            else ""
    return {"status": _texto(_dig(r, "status", default="pending")).lower(),
            "progress": _dig(r, "progress", default=0) or 0,
            "url": _texto(url),
            "cortes": _dig(r, "num_cuts", default=None),
            "reducao": _dig(r, "reduction_pct", default=None),
            "error": _texto(_dig(r, "failure_message", "error_message", default=""))}


def ids_looks(r: dict) -> list:
    lista = _dig(r, "look_ids", default=None)
    if isinstance(lista, list) and lista:
        return [str(x) for x in lista if x]
    itens = _dig(r, "looks", "items", default=None)
    if isinstance(itens, list):
        out = [str(_dig(i, "look_id", "id", default="")) for i in itens
               if isinstance(i, dict)]
        out += [i for i in itens if isinstance(i, str)]
        return [x for x in out if x]
    return []


def status_look(r: dict) -> dict:
    return {"status": _texto(_dig(r, "status", default="processing")).lower(),
            "previa": _texto(_dig(r, "preview_image_url", default="")),
            "nome": _texto(_dig(r, "name", default="")),
            "error": _texto(_dig(r, "failure_message", "error_message", default=""))}


def ids_avatar_criado(r: dict) -> dict:
    """Resposta de POST /v3/avatars (ou create_photo_avatar): o look criado vem
    em `avatar_item` e a identidade em `avatar_group`. O id do look é o que
    vai como `avatar_id` no vídeo."""
    d = r.get("data") if isinstance(r.get("data"), dict) else r
    item = d.get("avatar_item") if isinstance(d.get("avatar_item"), dict) else {}
    grupo = d.get("avatar_group") if isinstance(d.get("avatar_group"), dict) else {}
    look = item.get("id") or d.get("look_id") or d.get("avatar_id") or ""
    return {"look_id": str(look),
            "group_id": str(grupo.get("id") or item.get("group_id")
                            or d.get("avatar_group_id") or d.get("group_id") or "")}


def status_avatar_foto(r: dict) -> dict:
    """Treino de um look: processing, completed ou failed (com error.code de
    training_failed ou moderation_failed e o motivo em error.message)."""
    d = r.get("data") if isinstance(r.get("data"), dict) else r
    err = d.get("error")
    if isinstance(err, dict):
        motivo = " · ".join(str(x) for x in (err.get("code"), err.get("message"))
                            if x)
    else:
        motivo = str(err or "")
    return {"status": str(d.get("status") or "processing").lower(),
            "error": motivo,
            "engines": [str(x).lower()
                        for x in (d.get("supported_api_engines") or [])],
            "bruto": r}


def hash_arquivo(caminho: str) -> str:
    """Identidade de uma foto pelo conteúdo: a mesma imagem, mesmo renomeada ou
    em outra pasta, reaproveita o avatar que já foi criado com ela."""
    h = hashlib.sha1()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def chave_render(audio: str, foto: str, opts: dict) -> str:
    """Impressão digital de um pedido: o mesmo áudio (pelo conteúdo, mesmo
    renomeado), a mesma foto (pelo conteúdo) ou o mesmo avatar, e as mesmas
    opções = o mesmo vídeo pago."""
    h = hashlib.sha1()
    h.update(hash_arquivo(audio).encode())
    h.update(b"|" + str(foto).encode())
    h.update(b"|" + json.dumps(opts, sort_keys=True, default=str).encode())
    return h.hexdigest()


def parse_templates(r: dict) -> tuple:
    """(lista, próximo token) dos modelos de look."""
    itens = _dig(r, "items", "data", default=[])
    out = []
    for t in itens if isinstance(itens, list) else []:
        if isinstance(t, dict) and t.get("id"):
            out.append({"id": str(t["id"]), "tipo": _texto(t.get("type")) or "look_pack",
                        "nome": _texto(t.get("name")) or "Modelo",
                        "genero": _texto(t.get("gender")),
                        "previa": _texto(t.get("preview_image_url")),
                        "n": int(t.get("looks_count") or (2 if t.get("type") == "template"
                                                          else 1))})
    return out, _texto(_dig(r, "next_token", default=""))


def coletar_looks(consulta) -> list[dict]:
    """Avatares da conta, tentando várias combinações de filtro.

    `consulta(filtro, token)` faz UMA página e devolve a resposta crua. Avatares
    feitos no Studio nem sempre aparecem com o mesmo tipo/propriedade da API,
    então tentamos do filtro mais específico ao mais amplo.
    """
    combinacoes = [
        {"avatar_type": "photo_avatar", "ownership": "private"},
        {"ownership": "private"},
        {"avatar_type": "photo_avatar"},
        {},
    ]
    erros = []
    for base in combinacoes:
        out, token, falhou = [], "", False
        for _pagina in range(8):
            try:
                r = consulta(base, token)
            except ApiError as e:
                erros.append(str(e)[:300])
                falhou = True
                break
            itens = _dig(r, "data", "looks", "items", default=[])
            if not isinstance(itens, list):
                break
            for v in itens:
                if isinstance(v, dict):
                    look = parse_look(v)
                    look["ordem"] = len(out)   # desempate sem data
                    out.append(look)
            token = str(_dig(r, "next_token", default="") or "")
            if not token:
                break
        achados = [v for v in out if v.get("id")]
        if achados:
            # com data de criação ordena de verdade; sem ela, o endpoint devolve
            # do mais antigo para o mais novo, então inverte
            return ordenar_recentes(achados, sem_data_invertido=True)
        if not falhou:
            erros.append(f"{base or 'sem filtro'}: 0 avatares")
    if erros and all("0 avatares" not in e for e in erros):
        raise ApiError(" | ".join(erros[:2]))
    return []


def coletar_vozes(consulta, engine: str, limit: int, types: tuple) -> list[dict]:
    """Vozes da conta/catálogo. `consulta(tipo, engine, limit, token)` faz uma
    página. Poucas páginas de propósito: cada ida ao servidor custa segundos."""
    out: list[dict] = []
    vistos: set[str] = set()
    for tipo in types:
        token = ""
        for _pagina in range(3):
            try:
                r = consulta(tipo, engine, limit, token)
            except ApiError:
                break
            items = _dig(r, "data", "voices", "list", "items", default=[])
            if not isinstance(items, list):
                break
            for v in items:
                if not isinstance(v, dict):
                    continue
                vid = _dig(v, "voice_id", "id")
                if not vid or str(vid) in vistos:
                    continue
                vistos.add(str(vid))
                voz = parse_voice(v, tipo)
                voz["ordem"] = len(out)
                out.append(voz)
            token = str(_dig(r, "next_token", default="") or "")
            if not token:
                break
    return out


def read_account(r: dict) -> dict:
    """Extrai e-mail, plano e créditos da resposta da conta.

    A HeyGen devolve os créditos aninhados (assinatura com premium/add-on,
    carteira ou uso avulso), então somamos tudo que está como "remaining".
    """
    email = _dig(r, "email", "username", "account_email", default="conta HeyGen")

    plano = _dig(r, "plan", "plan_name", "tier", default="")
    if isinstance(plano, dict):
        plano = _dig(plano, "plan", "name", "tier", default="")
    plano = str(plano or "—").strip().lower()

    total = 0.0
    achou = False
    bloco = _dig(r, "credits", default=None)
    if isinstance(bloco, dict):
        for v in bloco.values():
            if isinstance(v, dict) and isinstance(v.get("remaining"), (int, float)):
                total += float(v["remaining"])
                achou = True
            elif isinstance(v, (int, float)):
                total += float(v)
                achou = True
    if not achou:
        for chave in ("remaining_credits", "included_credits", "remaining_balance",
                      "remaining_quota", "balance"):
            v = _dig(r, chave, default=None)
            if isinstance(v, (int, float)):
                total = float(v)
                achou = True
                break
    renova = _dig(r, "resets_at", default="")      # créditos do plano
    return {"email": str(email), "plan": plano, "credits": total if achou else 0.0,
            "renova": str(renova or "")}


class ApiError(RuntimeError):
    """Erro vindo da HeyGen. `status` é o código HTTP (0 quando a recusa veio
    no corpo de uma ferramenta MCP), `codigo` o error.code da HeyGen e
    `retry_after` o cabeçalho Retry-After, em segundos."""

    def __init__(self, msg: str = "", status: int = 0, codigo: str = "",
                 retry_after: float = 0.0, corpo: str = ""):
        super().__init__(msg)
        self.status = int(status or 0)
        self.codigo = str(codigo or "")
        self.retry_after = float(retry_after or 0.0)
        # resposta crua INTEIRA da HeyGen (a mensagem acima é cortada); vai
        # para erros_crus.log quando um render falha
        self.corpo = str(corpo or "")


class ErroDeRede(ApiError):
    """Sem resposta: timeout, conexão caída."""


class SessaoMcpExpirada(ApiError):
    """O servidor MCP esqueceu a sessão (HTTP 404 com mcp-session-id). Pela
    especificação o pedido não foi processado: reabrir e repetir é seguro."""


class SemAcompanhamento(RuntimeError):
    """O vídeo já foi pedido, mas a HeyGen parou de responder às consultas.
    Não é falha: o video_id fica guardado para retomar depois."""


class DownloadFalhou(RuntimeError):
    """O vídeo renderizou (e foi cobrado), mas o arquivo não chegou ao disco.
    Não é falha do render: o registro fica em "baixar" e o app baixa de novo
    ao reabrir, sem render novo."""


DOWNLOAD_TENTATIVAS = 3


class PrazoEsgotado(SemAcompanhamento):
    """A HeyGen não terminou dentro do prazo de acompanhamento. Não é falha: o
    vídeo segue pago e rendendo lá, e o app confere de novo mais tarde."""


# Prazo de acompanhamento de um render. Ao estourar, o job fica parado (não
# "Falhou") e o app volta a conferir sozinho, com uma janela curta para não
# segurar a fila (o worker é um só) por mais 90 minutos.
PRAZO_RENDER_S = 5400            # 1ª vez: 90 min
PRAZO_RECONFERIR_S = 600         # cada reconferência: 10 min
RECONFERIR_APOS_S = 900          # espera entre o fim de uma e a próxima
RECONFERIR_MAX = 8               # depois disso, fica para a retomada ao reabrir


# Consultas seguidas sem resposta antes de parar de acompanhar um vídeo já
# pedido. Cada consulta já repete 3 vezes; com a espera crescente entre elas
# (5, 10, ... até 60 s), 12 consultas dão uns 8 minutos de rede fora.
SEM_RESPOSTA_MAX = 12


def _ler_erro_heygen(corpo: str) -> tuple:
    """(code, message) do formato {"error": {"code", "message"}} da HeyGen."""
    try:
        j = json.loads(corpo)
    except (ValueError, TypeError):
        return "", ""
    err = j.get("error") if isinstance(j, dict) else None
    if isinstance(err, dict):
        return str(err.get("code") or ""), str(err.get("message") or "")
    return "", ""


def _retry_after(headers) -> float:
    try:
        v = headers.get("Retry-After") if headers is not None else None
        return max(0.0, float(v)) if v else 0.0
    except (TypeError, ValueError):
        return 0.0          # formato de data HTTP: fica com a espera própria


# Recusas que não melhoram repetindo: conteúdo, crédito, foto, permissão.
ERRO_DEFINITIVO_TXT = ("content_policy", "content policy", "nsfw", "moderation",
                       "insufficient", "credit", "quota", "no detectable face",
                       "no face", "face not", "avatar_not_usable", "not eligible",
                       "unsupported", "not support", "unauthorized", "forbidden",
                       "not_found", "not found")
ERRO_TRANSITORIO_TXT = ("rate limit", "rate_limit", "too many requests", "429",
                        "timed out", "timeout", "temporarily", "try again",
                        "service unavailable", "bad gateway", "gateway timeout",
                        "resource_not_ready", "request_in_progress")
# 409 na HeyGen = resource_not_ready ou request_in_progress: os dois passam
ERRO_TRANSITORIO_HTTP = (408, 409, 425, 429, 500, 502, 503, 504)


def tipo_de_erro(exc: BaseException) -> str:
    """'transitorio' (repetir pode dar certo), 'sessao' (reabrir o MCP) ou
    'definitivo'. Decide pelo código HTTP quando existe; o texto só conta
    quando a recusa veio no corpo de uma ferramenta MCP. Sem pista nenhuma,
    'definitivo': na dúvida, não repetir."""
    if isinstance(exc, SessaoMcpExpirada):
        return "sessao"
    if isinstance(exc, (ErroDeRede, TimeoutError, ConnectionError,
                        http.client.HTTPException, urllib.error.URLError)):
        return "transitorio"
    if isinstance(exc, AuthError):
        return "definitivo"
    st = getattr(exc, "status", 0)
    if st:
        return "transitorio" if st in ERRO_TRANSITORIO_HTTP else "definitivo"
    m = str(exc).lower()
    if any(x in m for x in ERRO_DEFINITIVO_TXT):
        return "definitivo"
    if any(x in m for x in ERRO_TRANSITORIO_TXT):
        return "transitorio"
    return "definitivo"


def erro_curto(exc: BaseException, n: int = 70) -> str:
    return (str(exc) or type(exc).__name__)[:n]


def repetir(fn, *, tentativas: int = 3, base: float = 2.0, teto: float = 60.0,
            prazo: float = 0.0, pode=None, dormir=time.sleep):
    """Chama fn() de novo em erro transitório, com espera exponencial (2, 4 s,
    com variação) e respeitando o Retry-After. `prazo` (time.time() absoluto,
    0 = sem prazo) é conferido antes de cada nova tentativa: se a espera passa
    dele, desiste com o último erro. Use só onde repetir não tem efeito
    colateral (consulta de status, saldo)."""
    pode = pode or (lambda e: tipo_de_erro(e) == "transitorio")
    for n in range(1, tentativas + 1):
        try:
            return fn()
        except Exception as e:
            if n == tentativas or not pode(e):
                raise
            espera = max(getattr(e, "retry_after", 0.0) or 0.0,
                         min(teto, base * (2 ** (n - 1))) * random.uniform(0.8, 1.2))
            if prazo and time.time() + espera >= prazo:
                raise
            dormir(espera)


# Registro em disco dos vídeos já pedidos: o que foi cobrado sobrevive ao app
# fechar, travar ou perder a rede. Um registro por job (chave = Job.uid):
#   enviado            pedido aceito, rendendo (é o que o app retoma)
#   baixar             pronto na HeyGen e consumo anotado; falta o arquivo
#   pronto             MP4 no disco (campo "saida")
#   falhou / cancelado fim; não retoma
RENDERS_FILE = CFG_DIR / "renders.json"
RENDERS_MAX = 400                 # os mais antigos saem primeiro
RETOMAR_MAX_S = 7 * 86400         # pedido com mais de 7 dias não é retomado
# RLock: gravar_render segura a trava e lê pelo mesmo caminho de ler_renders
_TRAVA_RENDERS = threading.RLock()


def _guardar_renders_corrompido() -> bool:
    """Tira o renders.json que não abre do caminho, sem apagar: vira
    renders.bad (ou renders-<data>.bad, se já houver um .bad guardado).
    Devolve False se não deu para mover; aí ninguém pode gravar por cima."""
    destino = RENDERS_FILE.with_suffix(".bad")
    if destino.exists():
        destino = CFG_DIR / f"renders-{time.strftime('%Y%m%d-%H%M%S')}.bad"
    try:
        os.replace(RENDERS_FILE, destino)
        return True
    except OSError:
        return False


def _carregar_renders(para_gravar: bool = False) -> dict | None:
    """O conteúdo de renders.json, ou None quando o arquivo existe mas não deu
    para lê-lo AGORA (bloqueado, sem permissão). None quer dizer: não grave,
    senão o histórico se perde.

    JSON corrompido: na leitura comum devolve {} e não mexe no arquivo. Só
    quem vai gravar (para_gravar=True) guarda o corrompido como .bad antes de
    recomeçar vazio; se não der para mover, devolve None e ninguém grava."""
    with _TRAVA_RENDERS:
        try:
            bruto = RENDERS_FILE.read_bytes()
        except FileNotFoundError:
            return {}
        except OSError:
            return None
        try:
            d = json.loads(bruto.decode("utf-8"))
            if isinstance(d, dict):
                return d
        except ValueError:            # inclui JSON e UTF-8 inválidos
            pass
        if not para_gravar:
            return {}
        return {} if _guardar_renders_corrompido() else None


def ler_renders() -> dict:
    """Só lê: nunca renomeia, move ou apaga o arquivo."""
    return _carregar_renders() or {}


# Só um processo do app retoma os vídeos de renders.json: com duas janelas
# abertas, as duas baixariam o mesmo vídeo e anotariam o consumo duas vezes.
# A trava é do sistema (msvcrt/fcntl) sobre renders.lock e fica presa ao
# arquivo aberto: some sozinha quando o processo termina, mesmo numa queda,
# então não sobra trava velha para limpar.
RENDERS_LOCK = CFG_DIR / "renders.lock"
_TRAVA_INSTANCIA: dict = {"arquivo": None}


def pegar_trava_retomada() -> bool:
    """True se este processo ficou (ou já estava) com a retomada."""
    if _TRAVA_INSTANCIA["arquivo"] is not None:
        return True
    f = None
    try:
        CFG_DIR.mkdir(parents=True, exist_ok=True)
        f = open(RENDERS_LOCK, "a+")
        if WINDOWS:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        if f is not None:
            try:
                f.close()
            except OSError:
                pass
        return False
    _TRAVA_INSTANCIA["arquivo"] = f      # aberto até soltar ou o processo sair
    return True


def soltar_trava_retomada() -> None:
    """Devolve a retomada (no logout): outra janela, ou este processo no
    próximo login, pode pegar. Sem trava na mão, não faz nada."""
    f = _TRAVA_INSTANCIA["arquivo"]
    if f is None:
        return
    _TRAVA_INSTANCIA["arquivo"] = None
    try:
        if WINDOWS:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass                              # fechar abaixo também solta
    try:
        f.close()
    except OSError:
        pass


ERROS_CRUS = CFG_DIR / "erros_crus.log"
ERROS_CRUS_MAX = 5 * 1024 * 1024        # acima disso, o atual vira .log.1
_TRAVA_ERROS_CRUS = threading.Lock()


def registrar_erro_cru(evento: dict) -> None:
    """Uma linha JSON por falha de render em erros_crus.log, com o que a HeyGen
    devolveu SEM tradução: status HTTP, código, corpo inteiro e, quando o render
    falha depois de aceito, a resposta inteira do status. A tela continua com
    o erro_amigavel; este arquivo guarda o original para conferir a causa."""
    try:
        linha = json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **evento},
                           ensure_ascii=False, default=str)
        with _TRAVA_ERROS_CRUS:
            CFG_DIR.mkdir(parents=True, exist_ok=True)
            if ERROS_CRUS.exists() and ERROS_CRUS.stat().st_size > ERROS_CRUS_MAX:
                os.replace(ERROS_CRUS, ERROS_CRUS.with_suffix(".log.1"))
            with open(ERROS_CRUS, "a", encoding="utf-8") as f:
                f.write(linha + "\n")
    except Exception:
        pass


def erro_cru_da_excecao(exc: BaseException) -> dict:
    """O que uma exceção da HeyGen traz de cru: tipo, status, código, corpo
    inteiro e a mensagem (cortada) que o app tinha."""
    return {"excecao": type(exc).__name__,
            "status_http": getattr(exc, "status", 0) or None,
            "codigo": getattr(exc, "codigo", "") or None,
            "corpo": getattr(exc, "corpo", "") or None,
            "mensagem": str(exc)}


_DIAG_RENDERS = {"avisado": False}


def _avisar_falha_renders(uid: str, motivo: str) -> None:
    """Uma linha no diagnostico.log quando renders.json não pôde ser gravado.
    No máximo uma vez por sessão: se o disco está com problema, cada job
    escreveria a mesma linha."""
    if _DIAG_RENDERS["avisado"]:
        return
    _DIAG_RENDERS["avisado"] = True
    try:
        CFG_DIR.mkdir(parents=True, exist_ok=True)
        with open(CFG_DIR / "diagnostico.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} renders.json não "
                    f"gravado (job {uid}): {motivo[:200]}\n")
    except Exception:
        pass


def gravar_render(uid: str, **campos) -> None:
    """Junta os campos ao registro do job e grava de forma atômica (arquivo
    temporário + os.replace): app fechando no meio não corrompe o registro."""
    if not uid:
        return
    with _TRAVA_RENDERS:
        d = _carregar_renders(para_gravar=True)
        if d is None:
            # ilegível agora: não sobrescreve
            _avisar_falha_renders(uid, "arquivo existente não pôde ser lido")
            return
        reg = dict(d.get(uid) or {})
        reg.update({k: v for k, v in campos.items() if v is not None})
        reg.setdefault("criado", time.time())
        reg["ts"] = time.time()
        d[uid] = reg
        if len(d) > RENDERS_MAX:
            velhos = sorted(d, key=lambda k: d[k].get("ts", 0))
            for k in velhos[:len(d) - RENDERS_MAX]:
                d.pop(k, None)
        try:
            CFG_DIR.mkdir(parents=True, exist_ok=True)
            tmp = RENDERS_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False,
                                      default=str), "utf-8")
            os.replace(tmp, RENDERS_FILE)
        except Exception as e:
            _avisar_falha_renders(uid, f"{type(e).__name__}: {e}")


class _LoteRecusado(RuntimeError):
    """O lote não foi aceito ANTES de gerar nada: volta ao caminho um-a-um."""
    pass


class ProblemasGeracao(RuntimeError):
    """A geração terminou (ou parou cedo) com frases que a conferência
    reprovou. Não é erro fatal: o usuário ouve e decide."""


class JobCancelado(RuntimeError):
    """Levantada quando o usuário cancela um job em andamento."""
    pass


def _dig(obj, *keys, default=None):
    stack = [obj]
    while stack:
        cur = stack.pop(0)
        if isinstance(cur, dict):
            for k in keys:
                if k in cur and cur[k] not in (None, ""):
                    return cur[k]
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return default


def recusa_do_avatar6_na_imagem(exc: BaseException) -> bool:
    """A HeyGen recusou o pedido do Avatar 6 direto da foto pelo FORMATO (motor
    ou campo que a rota de imagem não aceita): nada foi criado, e vale tentar
    o caminho antigo, criando o avatar da foto. Recusa de conteúdo, rosto ou
    crédito não conta (falharia igual), e erro de rede ou 5xx também não (o
    pedido pode ter sido aceito: tentar de novo cobraria duas vezes)."""
    if isinstance(exc, (ErroDeRede, SessaoMcpExpirada, AuthError, TimeoutError,
                        ConnectionError, http.client.HTTPException,
                        urllib.error.URLError)):
        return False
    st = getattr(exc, "status", 0)
    if st and st not in (400, 422):
        return False
    m = str(exc).lower()
    if any(x in m for x in ("face", "content_policy", "content policy", "nsfw",
                            "moderation", "credit", "insufficient", "quota")):
        return False
    return any(x in m for x in ("engine", "avatar-6", "avatar_6",
                                "motion_expressiveness", "motionexpressiveness",
                                "extra inputs", "not permitted",
                                "additional properties", "unexpected"))


def montar_video_payload(*, aspect: str, resolution: str, title: str,
                         avatar_id: str = "", image_asset_id: str = "",
                         audio_asset_id: str = "", expressiveness: str = "",
                         motion: str = "", fit: str = "",
                         legenda: str = "", motor: str = "avatar_iv") -> dict:
    """Corpo de um pedido de vídeo (serve para REST, MCP e lote).

    Foto nova vai como `type: image` — a HeyGen anima a foto direto, sem criar
    avatar, no Avatar IV ou no Avatar 6 (create_video_from_image aceita os
    dois; o Avatar V não aceita imagem e fica no IV). Avatar da conta vai como
    `type: avatar` com o motor explícito (sem ele o MCP escolheria o Avatar 6
    Turbo). Expressividade e motion valem para foto (nova ou photo avatar).
    Avatar 6: a expressão vai dentro de `engine` (`motion_expressiveness`), o
    campo antigo `expressiveness` é recusado e a resolução é sempre 1080p (720p
    e 4k são recusados pela API; 2k não existe no MCP).
    `legenda`: "" (nenhuma), "srt" (arquivo ao lado do MP4) ou "embutida"
    (arquivo + queimada no vídeo).
    """
    body: dict = {"aspect_ratio": ASPECT_API.get(aspect, aspect),
                  "resolution": resolution, "title": title[:80],
                  "audio_asset_id": audio_asset_id}
    if legenda:
        body["caption"] = {"file_format": "srt"}
        if legenda == "embutida":
            body["caption"]["style"] = "default"
    if fit:
        body["fit"] = fit
    if avatar_id:
        if motor not in MOTOR_API.values():
            motor = ENGINE
        body["type"] = "avatar"
        body["avatar_id"] = avatar_id
        body["engine"] = {"type": motor}
        if motor in AVATAR_6:
            body["resolution"] = "1080p"
            body["engine"]["motion_expressiveness"] = EXPR_AVATAR_6.get(
                expressiveness, "default")
    else:
        body["type"] = "image"
        body["image"] = {"type": "asset_id", "asset_id": image_asset_id}
        if motor in AVATAR_6:
            # Avatar 6 direto da foto. Esquema ao vivo do MCP (17/11/2026):
            # create_video_from_image aceita engine heygen-avatar-6(-turbo),
            # sem reference_look_id, e manda o movimento pelo campo de cima
            # (motionExpressiveness); o mesmo valor vai dentro do engine para
            # não depender de qual dos dois a HeyGen lê. motion_prompt segue
            # aceito ("Avatar 6 ... follows it"). Na REST a rota de imagem não
            # tem engine: a recusa leva ao fallback (_avatar_da_foto).
            expr = EXPR_AVATAR_6.get(expressiveness, "default")
            body["resolution"] = "1080p"
            body["engine"] = {"type": motor, "motion_expressiveness": expr}
            body["motion_expressiveness"] = expr
        else:
            # Avatar IV (o Avatar V não aceita imagem: cai aqui também). O
            # motor vai EXPLÍCITO: sem engine, create_video_from_image usa o
            # Avatar 6 Turbo (esquema ao vivo, 17/11/2026), com outro preço e
            # outra moderação.
            motor = ENGINE
            body["engine"] = {"type": ENGINE}
    # o Avatar V e o Avatar 6 recusam o campo antigo de expressividade
    if expressiveness and motor == ENGINE:
        body["expressiveness"] = expressiveness
    if motion.strip():
        body["motion_prompt"] = motion.strip()
    return body


class HeyGen:
    def __init__(self, api_key: str, kind: str = "api_key", cred: dict | None = None,
                 on_refresh=None):
        self.key = api_key.strip()
        self.kind = kind if kind in ("api_key", "oauth") else "api_key"
        # Com login pelo navegador, o token dura cerca de 1 hora. Sem guardar o
        # refresh_token aqui, o app aberto por mais de uma hora passava a
        # receber 401 em tudo (o vídeo nem chegava a ser criado).
        self.cred = dict(cred) if (cred and self.kind == "oauth") else None
        self.on_refresh = on_refresh or (lambda c: None)

    def _renovar(self, falhou: str = "") -> bool:
        """Renova o token OAuth. `falhou` é o token que tomou 401: se outra
        thread já trocou, só usa o novo, sem gastar o refresh_token de novo."""
        if self.kind != "oauth" or not self.cred or not self.cred.get("refresh_token"):
            return False
        with _TRAVA_TOKEN:
            if falhou and self.key != falhou:
                return True
            if not falhou and self.cred.get("expires_at", 0) > time.time() + 60:
                return True
            novo = refresh_login(self.cred)
            self.cred, self.key = novo, novo["access_token"]
        try:
            self.on_refresh(novo)
        except Exception:
            pass
        return True

    def _req(self, method: str, path: str, body=None, raw: bytes | None = None,
             ctype: str | None = None, timeout: int = 120,
             extras: dict | None = None) -> dict:
        url = path if path.startswith("http") else API_BASE + path
        if self.cred and self.cred.get("expires_at", 0) < time.time() + 60:
            try:
                self._renovar()
            except AuthError:
                pass                  # segue; se falhar, o 401 explica
        data = raw
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        txt = ""
        for tentativa in (1, 2):
            chave = self.key
            headers = {"accept": "application/json"}
            if self.kind == "oauth":
                headers["authorization"] = f"Bearer {chave}"
            else:
                headers["x-api-key"] = chave
            if body is not None:
                headers["content-type"] = "application/json"
            if ctype:
                headers["content-type"] = ctype
            if extras:
                headers.update(extras)
            req = urllib.request.Request(url, data=data,
                                         headers=with_browser_headers(headers),
                                         method=method)
            try:
                with urlopen(req, timeout=timeout) as r:
                    txt = r.read().decode("utf-8", "ignore")
                break
            except urllib.error.HTTPError as e:
                inteiro = e.read().decode("utf-8", "ignore")
                corpo = inteiro[:400]
                if e.code == 401 and self.kind == "oauth" and self.cred:
                    if tentativa == 1:
                        try:
                            if self._renovar(falhou=chave):
                                continue       # repete uma vez com o token novo
                        except AuthError:
                            pass
                    raise ApiError(SESSAO_EXPIROU, status=401,
                                   corpo=inteiro) from None
                codigo, _msg = _ler_erro_heygen(inteiro)
                raise ApiError(f"HTTP {e.code}: {corpo}", status=e.code,
                               codigo=codigo, retry_after=_retry_after(e.headers),
                               corpo=inteiro) from None
            except urllib.error.URLError as e:
                raise ErroDeRede(f"sem conexão: {e.reason}") from None
            except (TimeoutError, ConnectionError, http.client.HTTPException) as e:
                raise ErroDeRede(f"sem resposta: {erro_curto(e)}") from None
        try:
            return json.loads(txt) if txt else {}
        except json.JSONDecodeError:
            return {"raw": txt}

    # -- conta -------------------------------------------------------------
    def me(self) -> dict:
        r = self._req("GET", "/v3/users/me", timeout=30)
        return read_account(r)

    # -- assets ------------------------------------------------------------
    def upload(self, path: str) -> str:
        mime = mime_de(path)
        blob = Path(path).read_bytes()
        b = "----pvs" + uuid.uuid4().hex
        head = (f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; "
                f"filename=\"{Path(path).name}\"\r\nContent-Type: {mime}\r\n\r\n").encode()
        r = self._req("POST", "/v3/assets", raw=head + blob + f"\r\n--{b}--\r\n".encode(),
                      ctype=f"multipart/form-data; boundary={b}", timeout=900)
        aid = _dig(r, "asset_id", "id")
        if not aid:
            raise ApiError(f"upload sem asset_id: {str(r)[:200]}")
        return str(aid)

    # -- avatar ------------------------------------------------------------
    def avatar_looks(self, limite: int = 50) -> list[dict]:
        """Avatares que já existem na conta."""
        limite = max(1, min(50, limite))     # a API recusa acima de 50

        def pagina(filtro: dict, token: str) -> dict:
            args = dict(filtro, limit=limite)
            if token:
                args["token"] = token
            return self._req("GET", "/v3/avatars/looks?"
                             + urllib.parse.urlencode(args), timeout=60)

        return coletar_looks(pagina)

    # -- vídeo -------------------------------------------------------------
    def enviar_video(self, body: dict) -> str:
        r = self._req("POST", "/v3/videos", body=body, timeout=180)
        vid = _dig(r, "video_id", "id")
        if not vid:
            raise ApiError(f"vídeo sem id: {str(r)[:200]}")
        return str(vid)

    def delete_video(self, video_id: str) -> None:
        self._req("DELETE", f"/v3/videos/{video_id}", timeout=45)

    # -- lipsync ---------------------------------------------------------
    # O app cai nesta conexão direta quando o servidor MCP recusa o token
    # (403), o que vinha acontecendo; o Lipsync precisa funcionar aqui também.
    def lipsync(self, video_asset: str, audio_asset: str, mode: str = "speed",
                title: str = "") -> str:
        body = {"video": {"type": "asset_id", "asset_id": video_asset},
                "audio": {"type": "asset_id", "asset_id": audio_asset},
                "mode": mode if mode in ("speed", "precision") else "speed",
                "keep_the_same_format": True}
        if title:
            body["title"] = title[:80]
        r = self._req("POST", "/v3/lipsyncs", body=body, timeout=300)
        lid = _dig(r, "lipsync_id", "id")
        if not lid:
            raise ApiError(f"lipsync sem id: {str(r)[:200]}")
        return str(lid)

    def lipsync_status(self, lipsync_id: str) -> dict:
        r = self._req("GET", f"/v3/lipsyncs/{lipsync_id}", timeout=60)
        return {"status": str(_dig(r, "status", default="pending")).lower(),
                "url": _dig(r, "video_url", "url", default=""),
                "srt": _dig(r, "caption_url", "subtitle_url", default=""),
                "error": _dig(r, "failure_message", "error", "message", default="")}

    # -- tradução de vídeo ------------------------------------------------
    def traducao_idiomas(self) -> list:
        r = self._req("GET", "/v3/video-translations/languages", timeout=60)
        lista = _dig(r, "languages", default=[])
        return [str(x) for x in lista] if isinstance(lista, list) else []

    def traduzir(self, video_asset: str, idiomas: list, modo: str = "speed",
                 so_audio: bool = False, locutores: int = 0,
                 sem_musica: bool = False, realce: bool = False,
                 titulo: str = "") -> list:
        body = {"video": {"type": "asset_id", "asset_id": video_asset},
                "output_languages": list(idiomas), "mode": modo,
                "translate_audio_only": bool(so_audio),
                "disable_music_track": bool(sem_musica),
                "enable_speech_enhancement": bool(realce)}
        if locutores:
            body["speaker_num"] = int(locutores)
        if titulo:
            body["title"] = titulo[:80]
        r = self._req("POST", "/v3/video-translations", body=body, timeout=300)
        ids = ids_traducao(r, list(idiomas))
        if not ids:
            raise ApiError(f"tradução sem id: {str(r)[:200]}")
        return ids

    def traducao_status(self, tid: str) -> dict:
        return status_traducao(self._req("GET", f"/v3/video-translations/{tid}",
                                         timeout=60))

    # -- limpar vícios de fala ------------------------------------------------
    def limpar_fala(self, video_asset: str, titulo: str = "") -> str:
        body = {"video": {"type": "asset_id", "asset_id": video_asset}}
        if titulo:
            body["title"] = titulo[:80]
        r = self._req("POST", "/v3/filler-word-removals", body=body, timeout=300)
        fid = _dig(r, "filler_word_removal_id", "id")
        if not fid:
            raise ApiError(f"limpeza sem id: {str(r)[:200]}")
        return str(fid)

    def limpeza_status(self, fid: str) -> dict:
        return status_limpeza(self._req("GET", f"/v3/filler-word-removals/{fid}",
                                        timeout=60))

    # -- looks novos para um avatar da conta ---------------------------------
    def look_templates(self, genero: str = "") -> list:
        out, token = [], ""
        for _pagina in range(20):
            q = {"limit": 50}
            if genero:
                q["gender"] = genero
            if token:
                q["token"] = token
            r = self._req("GET", "/v3/avatars/look-templates?"
                          + urllib.parse.urlencode(q), timeout=60)
            itens, token = parse_templates(r)
            out += itens
            if not token:
                break
        return out

    def gerar_looks(self, ref_look: str, template_id: str, tipo: str,
                    aspect: str = "") -> list:
        body = {"type": tipo, "reference_look_id": ref_look,
                "template_id": template_id}
        if aspect and tipo == "look_pack":
            body["aspect_ratio"] = aspect
        r = self._req("POST", "/v3/avatars/looks", body=body, timeout=180,
                      extras={"Idempotency-Key": uuid.uuid4().hex})
        ids = ids_looks(r)
        if not ids:
            raise ApiError(f"looks sem id: {str(r)[:200]}")
        return ids

    def look_status(self, look_id: str) -> dict:
        return status_look(self._req("GET", f"/v3/avatars/looks/{look_id}",
                                     timeout=60))

    # -- photo avatar a partir de uma foto (para o Avatar 6) -----------------
    def criar_avatar_foto(self, nome: str, image_asset: str) -> dict:
        r = self._req("POST", "/v3/avatars", timeout=180, body={
            "type": "photo", "name": nome[:60],
            "file": {"type": "asset_id", "asset_id": image_asset}})
        ids = ids_avatar_criado(r)
        if not ids["look_id"]:
            raise ApiError(f"avatar sem id: {str(r)[:200]}")
        return ids

    def avatar_foto_status(self, look_id: str) -> dict:
        return status_avatar_foto(self._req(
            "GET", f"/v3/avatars/looks/{look_id}", timeout=60))

    def video_status(self, video_id: str, prazo: float = 0.0) -> dict:
        # consulta: repetir não tem efeito colateral
        return status_video(repetir(lambda: self._req(
            "GET", f"/v3/videos/{video_id}", timeout=45), prazo=prazo))

    # -- vozes -------------------------------------------------------------
    def voices(self, engine: str = "", limit: int = 100,
               types: tuple = ("private",)) -> list[dict]:
        def pagina(tipo, eng, lim, token):
            args = {"type": tipo, "limit": lim}
            if token:
                args["token"] = token
            if eng == "heygen_voice":
                # catálogo do HeyGen Voice (página pública de até 50 vozes)
                args["limit"] = min(lim, 50) if tipo == "public" else lim
                return self._req("GET", "/v3/models/audio/voices?"
                                 + urllib.parse.urlencode(args), timeout=45)
            if eng:
                args["engine"] = eng
            return self._req("GET", "/v3/voices?" + urllib.parse.urlencode(args),
                             timeout=45)

        return coletar_vozes(pagina, engine, limit, types)

    def get_voice(self, voice_id: str) -> dict:
        # catálogo novo primeiro (é onde a voz clonada ou criada nasce)
        try:
            r = self._req("GET", f"/v3/models/audio/voices/{voice_id}", timeout=45)
        except ApiError:
            r = self._req("GET", f"/v3/voices/{voice_id}", timeout=45)
        return {"status": str(_dig(r, "status", default="complete")).lower(),
                "name": str(_dig(r, "name", default=voice_id)),
                "motivo": str(_dig(r, "failure_reason", default="") or ""),
                "preview": str(_dig(r, "preview_audio_url", default="") or "")}

    def design_voice(self, name: str, language: str, description: str) -> str:
        """Cria uma voz nova a partir de uma descrição em texto."""
        r = self._req("POST", "/v3/models/audio/voices", timeout=300, body={
            "mode": "design", "name": name[:60], "language": language,
            "description": description})
        return id_de_voz(r)

    def convert_speech(self, voice_id: str, asset_id: str,
                       sem_ruido: bool = False) -> dict:
        """Troca a voz de uma gravação (mesmas palavras e mesmo tempo)."""
        body = {"voice_id": voice_id,
                "audio": {"type": "asset_id", "asset_id": asset_id}}
        if sem_ruido:
            body["remove_background_noise"] = True
        return resposta_fala(self._req(
            "POST", "/v3/models/audio/sts", body=body, timeout=240,
            extras={"Idempotency-Key": "d1-" + uuid.uuid4().hex}))

    def delete_voice(self, voice_id: str) -> None:
        try:
            self._req("DELETE", f"/v3/models/audio/voices/{voice_id}", timeout=60)
        except ApiError:
            self._req("DELETE", f"/v3/voices/{voice_id}", timeout=60)

    def clone_voice(self, asset_id: str, name: str, language: str = "",
                    similarity: str = "", sem_ruido: bool = True) -> str:
        body = {"audio": {"type": "asset_id", "asset_id": asset_id},
                "voice_name": name[:60], "remove_background_noise": bool(sem_ruido)}
        if language:
            body["language"] = language
        r = self._req("POST", "/v3/voices/clone", body=body, timeout=300)
        vid = _dig(r, "voice_clone_id", "voice_id", "id")
        if not vid:
            raise ApiError(f"clone sem id: {str(r)[:200]}")
        return str(vid)

    def speech(self, voice_id: str, text: str, speed: float = 1.0,
               engine: str = "", model: str = "", locale: str = "",
               opcoes: dict | None = None) -> dict:
        """Gera o áudio com o motor e o modelo pedidos. Devolve
        {url, duration, engine (o que a HeyGen usou de fato), palavras}."""
        if engine == "heygen_voice":
            r = resposta_fala(self._req(
                "POST", "/v3/models/audio/tts", timeout=600,
                body=args_heygen_voice(voice_id, text, model, opcoes, camel=False)))
            r["engine"] = r["engine"] or "heygen_voice"
            return r
        body: dict = {"voice_id": voice_id, "text": text,
                      "speed": round(max(0.5, min(2.0, speed)), 2)}
        if engine:
            body["engine"] = engine
        if model and engine == "elevenlabs":
            body["settings"] = {"model_id": model}
        if locale:
            body["locale"] = locale
        try:
            r = self._req("POST", "/v3/voices/speech", body=body, timeout=600)
        except ApiError as e:
            # sotaque que a voz não aceita não pode derrubar a geração
            if not (locale and "locale" in str(e).lower()):
                raise
            body.pop("locale")
            r = self._req("POST", "/v3/voices/speech", body=body, timeout=600)
        return resposta_fala(r)


def mp4_completo(caminho) -> bool:
    """Confere a estrutura do MP4 sem decodificar nada: as caixas de topo
    (ftyp, moov, mdat...) precisam cobrir o arquivo inteiro, sem sobra, e moov
    e mdat têm que existir. Um download cortado no meio quebra essa cadeia."""
    try:
        tam = os.path.getsize(caminho)
        vistos, pos = set(), 0
        with open(caminho, "rb") as f:
            while pos < tam:
                f.seek(pos)
                cab = f.read(8)
                if len(cab) < 8:
                    return False
                n, tipo = int.from_bytes(cab[:4], "big"), cab[4:8]
                if n == 1:                    # tamanho de 64 bits a seguir
                    ext = f.read(8)
                    if len(ext) < 8:
                        return False
                    n = int.from_bytes(ext, "big")
                elif n == 0:                  # caixa vai até o fim do arquivo
                    n = tam - pos
                if n < 8:
                    return False
                vistos.add(tipo)
                pos += n
        return pos == tam and b"moov" in vistos and b"mdat" in vistos
    except OSError:
        return False


def download(url: str, dest: str, timeout: int = 900) -> None:
    """Baixa para <dest>.part e só renomeia quando chegou tudo: um download
    interrompido não deixa um MP4 truncado com cara de pronto, e um arquivo
    bom que já estava em `dest` só é trocado por um completo.

    Confere o Content-Length quando o servidor manda. `timeout` é o limite do
    download inteiro (mínimo 10 min); cada leitura espera até 120 s."""
    parte = str(dest) + ".part"
    req = urllib.request.Request(url, headers=with_browser_headers({}))
    limite = time.monotonic() + max(float(timeout), 600.0)
    try:
        try:
            with urlopen(req, timeout=min(timeout, 120)) as r, \
                    open(parte, "wb") as f:
                try:
                    esperado = int(r.headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    esperado = 0
                recebido = 0
                while True:
                    bloco = r.read(1 << 19)
                    if not bloco:
                        break
                    f.write(bloco)
                    recebido += len(bloco)
                    if time.monotonic() > limite:
                        raise ErroDeRede("o download passou do tempo máximo")
        except urllib.error.HTTPError as e:
            raise ApiError(f"download: HTTP {e.code}", status=e.code) from None
        except urllib.error.URLError as e:
            raise ErroDeRede(f"download sem conexão: {e.reason}") from None
        except (TimeoutError, ConnectionError, http.client.HTTPException) as e:
            raise ErroDeRede(f"download cortado: {erro_curto(e)}") from None
        if esperado and recebido != esperado:
            raise ErroDeRede(f"download incompleto: {recebido} de {esperado} bytes")
        if recebido == 0:
            raise ErroDeRede("download vazio")
        # MP4: confere a estrutura antes de dar o nome final. Pega o corte que
        # o Content-Length não pega (servidor sem o cabeçalho, ou que anuncia
        # o tamanho errado). SRT e outros arquivos não passam por aqui.
        if str(dest).lower().endswith(".mp4") and not mp4_completo(parte):
            raise ErroDeRede(f"download cortado: o MP4 chegou incompleto "
                             f"({recebido} bytes)")
        os.replace(parte, dest)           # atômico no mesmo disco
    except BaseException:
        try:
            os.remove(parte)
        except OSError:
            pass
        raise


# ----------------------------------------------------------------------------
# Conexão via MCP (jeito oficial: OAuth no navegador, sem API key)
#
#   · descoberta:  /.well-known/oauth-protected-resource  ->  authorization server
#   · registro:    Dynamic Client Registration (RFC 7591) — o app se registra
#                  sozinho, então não existe client_id para o usuário configurar
#   · autorização: Authorization Code + PKCE (S256) com redirect em 127.0.0.1
#   · chamadas:    JSON-RPC 2.0 sobre Streamable HTTP em mcp.heygen.com/mcp/v1/
#
# O consumo sai dos créditos da assinatura HeyGen, igual aos conectores de
# agentes (Claude, Cursor etc.).
# ----------------------------------------------------------------------------

MCP_URL = "https://mcp.heygen.com/mcp/v1/"
# O metadata que vale é o do ENDPOINT, não o da raiz: ele devolve
# resource = "https://mcp.heygen.com/mcp/v1". Pedir o token com o recurso da
# raiz gera um acesso que o servidor recusa como "Invalid or expired token".
MCP_RESOURCE_META = ("https://mcp.heygen.com"
                     "/.well-known/oauth-protected-resource/mcp/v1")
OAUTH_SCOPE = "openid profile email"
# Higgsfield (troca de potes): mesmo tipo de login (OAuth com PKCE e registro
# dinâmico do app), créditos do plano Higgsfield da pessoa.
HF_MCP_URL = "https://mcp.higgsfield.ai/mcp"
HF_RESOURCE_META = "https://mcp.higgsfield.ai/.well-known/oauth-protected-resource"
CALLBACK_PORTS = (53682, 53683, 49721, 8723)


class AuthError(RuntimeError):
    def __init__(self, msg: str = "", status: int = 0):
        super().__init__(msg)
        self.status = int(status or 0)


def _http_json(url: str, body=None, headers=None, method=None, timeout=45):
    data = None
    hdrs = {"accept": "application/json"}
    if isinstance(body, dict):
        data = json.dumps(body).encode()
        hdrs["content-type"] = "application/json"
    elif isinstance(body, str):
        data = body.encode()
        hdrs["content-type"] = "application/x-www-form-urlencoded"
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data,
                                 headers=with_browser_headers(hdrs),
                                 method=method or ("POST" if data else "GET"))
    try:
        with urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "ignore") or "{}")
    except urllib.error.HTTPError as e:
        raise AuthError(f"HTTP {e.code}: "
                        f"{e.read().decode('utf-8', 'ignore')[:300]}") from None
    except urllib.error.URLError as e:
        raise AuthError(f"sem conexão: {e.reason}") from None


def discover_oauth(meta_url: str = MCP_RESOURCE_META) -> dict:
    """Acha o servidor de autorização e o identificador do recurso (audience)."""
    meta = _http_json(meta_url)
    servers = meta.get("authorization_servers") or []
    if not servers:
        raise AuthError("o servidor não informou onde autorizar")
    resource = str(meta.get("resource") or "https://mcp.heygen.com/mcp/v1")
    scopes = meta.get("scopes_supported") or ["openid", "profile", "email"]
    base = str(servers[0]).rstrip("/")
    for path in ("/.well-known/oauth-authorization-server",
                 "/.well-known/openid-configuration"):
        try:
            cfg = _http_json(base + path)
            if cfg.get("authorization_endpoint") and cfg.get("token_endpoint"):
                cfg["_resource"] = resource
                cfg["_scope"] = " ".join(scopes)
                return cfg
        except AuthError:
            continue
    raise AuthError("não foi possível preparar a autorização")


def register_client(cfg: dict, redirect_uri: str) -> str:
    """Registro dinâmico: o app cria o próprio client_id na hora."""
    ep = cfg.get("registration_endpoint")
    if not ep:
        raise AuthError("o servidor não aceita registro dinâmico de cliente")
    r = _http_json(ep, body={
        "client_name": APP_NAME,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "application_type": "native",
        "scope": cfg.get("_scope", OAUTH_SCOPE),
    })
    cid = r.get("client_id")
    if not cid:
        raise AuthError("registro sem client_id")
    return str(cid)


class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    """Recebe o redirect do navegador com o código de autorização."""

    code = ""
    state = ""
    error = ""

    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        _CallbackHandler.code = (q.get("code") or [""])[0]
        _CallbackHandler.state = (q.get("state") or [""])[0]
        _CallbackHandler.error = (q.get("error") or [""])[0]
        ok = bool(_CallbackHandler.code)
        page = f"""<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<title>{APP_NAME}</title>
<body style="margin:0;height:100vh;display:grid;place-items:center;
background:#080d1a;color:#e6ecf7;font-family:-apple-system,sans-serif">
<div style="text-align:center">
<div style="font-size:44px">{'&#10003;' if ok else '&#10007;'}</div>
<h2 style="margin:12px 0 4px">{'Conta conectada' if ok
    else 'Não foi possível conectar'}</h2>
<p style="color:#8ba0c4;margin:0">
{'Pode fechar esta aba e voltar para o aplicativo.'
 if ok else 'Volte ao aplicativo e tente de novo.'}</p>
</div></body></html>"""
        body = page.encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_a):
        pass


def abrir_no_navegador(url: str) -> None:
    """Abre no Brave quando ele está instalado (o navegador onde a pessoa já
    está logada); senão, no navegador padrão. Neste Windows o padrão nem
    sempre responde ao webbrowser.open, e o login esgotava o tempo."""
    if WINDOWS:
        for base in (os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", ""),
                     os.environ.get("ProgramFiles(x86)", "")):
            exe = Path(base) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe"
            if base and exe.exists():
                try:
                    subprocess.Popen([str(exe), url])
                    return
                except OSError:
                    break
    elif MACOS and Path("/Applications/Brave Browser.app").exists():
        try:
            subprocess.Popen(["open", "-a", "Brave Browser", url])
            return
        except OSError:
            pass
    webbrowser.open(url)


def browser_login(saved_client: dict | None = None,
                  on_step=lambda msg: None,
                  meta_url: str = MCP_RESOURCE_META) -> dict:
    """Faz o fluxo inteiro e devolve o pacote de credenciais."""
    on_step("preparando a conexão...")
    cfg = discover_oauth(meta_url)

    httpd = None
    redirect_uri = ""
    for port in CALLBACK_PORTS:
        try:
            _CallbackHandler.code = _CallbackHandler.error = ""
            httpd = http.server.HTTPServer(("127.0.0.1", port), _CallbackHandler)
            redirect_uri = f"http://127.0.0.1:{port}/callback"
            break
        except OSError:
            continue
    if httpd is None:
        raise AuthError("nenhuma porta local livre para o retorno do login")

    try:
        client_id = ""
        if saved_client and saved_client.get("redirect_uri") == redirect_uri:
            client_id = saved_client.get("client_id", "")
        if not client_id:
            on_step("registrando o app...")
            client_id = register_client(cfg, redirect_uri)

        resource = cfg.get("_resource", "https://mcp.heygen.com/mcp/v1")
        scope = cfg.get("_scope", OAUTH_SCOPE)
        verifier = base64.urlsafe_b64encode(os.urandom(40)).decode().rstrip("=")
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = base64.urlsafe_b64encode(os.urandom(16)).decode().rstrip("=")

        params = {
            "response_type": "code", "client_id": client_id,
            "redirect_uri": redirect_uri, "scope": scope,
            "state": state, "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": resource,
        }
        url = cfg["authorization_endpoint"] + "?" + urllib.parse.urlencode(params)
        on_step("abra o navegador e autorize o acesso...")
        abrir_no_navegador(url)

        httpd.timeout = 1
        deadline = time.time() + 300
        while time.time() < deadline:
            httpd.handle_request()
            if (_CallbackHandler.code or _CallbackHandler.error) \
                    and _CallbackHandler.state != state:
                # retorno de uma aba de login antiga (outro "state"): não é
                # deste pedido; descarta e continua esperando o certo
                _CallbackHandler.code = _CallbackHandler.error = ""
                continue
            if _CallbackHandler.code or _CallbackHandler.error:
                break
        if _CallbackHandler.error:
            raise AuthError(f"autorização recusada ({_CallbackHandler.error})")
        if not _CallbackHandler.code:
            raise AuthError("tempo esgotado à espera da autorização")

        on_step("finalizando...")
        tok = _http_json(cfg["token_endpoint"], body=urllib.parse.urlencode({
            "grant_type": "authorization_code",
            "code": _CallbackHandler.code,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
            "resource": resource,
        }))
        if not tok.get("access_token"):
            raise AuthError("o servidor não devolveu access_token")
        return {
            "access_token": tok["access_token"],
            "refresh_token": tok.get("refresh_token", ""),
            "expires_at": time.time() + float(tok.get("expires_in", 3600)) - 90,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "token_endpoint": cfg["token_endpoint"],
            "resource": resource,
        }
    finally:
        try:
            httpd.server_close()
        except Exception:
            pass


# Uma renovação de token por vez no app inteiro. A HeyGen troca o refresh_token
# a cada renovação e, se o mesmo for usado duas vezes (duas threads, ou o login
# renovando de novo o que o cliente MCP já renovou), revoga a sessão inteira:
# era o "refresh token revoked; re-authorize" do log de 21/09/2026.
_TRAVA_TOKEN = threading.Lock()
SESSAO_EXPIROU = ("sua sessão HeyGen expirou e não deu para renovar sozinha. "
                  "Clique em Sair e depois em Conectar para autorizar de novo")


def refresh_login(cred: dict) -> dict:
    """Renova o acesso com o refresh_token (sem abrir o navegador)."""
    if not cred.get("refresh_token") or not cred.get("token_endpoint"):
        raise AuthError("sem refresh_token guardado")
    tok = _http_json(cred["token_endpoint"], body=urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "refresh_token": cred["refresh_token"],
        "client_id": cred.get("client_id", ""),
        "resource": cred.get("resource", "https://mcp.heygen.com/mcp/v1"),
    }))
    if not tok.get("access_token"):
        raise AuthError("a renovação não devolveu access_token")
    out = dict(cred)
    out["access_token"] = tok["access_token"]
    out["refresh_token"] = tok.get("refresh_token", cred["refresh_token"])
    out["expires_at"] = time.time() + float(tok.get("expires_in", 3600)) - 90
    return out


class McpClient:
    """JSON-RPC 2.0 sobre Streamable HTTP, com sessão e leitura de SSE."""

    def __init__(self, cred: dict, on_refresh=lambda c: None, url: str = MCP_URL):
        self.url = url
        self.cred = cred
        self.on_refresh = on_refresh
        self.session = ""
        self.next_id = 0
        self.tools: dict[str, dict] = {}
        self.lock = threading.Lock()
        # uma reabertura de sessão por vez: quem chega depois vê a sessão nova
        self._trava_sessao = threading.Lock()
        # renovação em andamento (uma chamada de rede para todas as threads)
        self._renovando: threading.Event | None = None

    # -- transporte --------------------------------------------------------
    def _token(self) -> str:
        if self.cred.get("expires_at", 0) < time.time() + 60:
            with _TRAVA_TOKEN:
                # outra thread pode ter renovado enquanto esta esperava
                if self.cred.get("expires_at", 0) < time.time() + 60:
                    try:
                        self.cred = refresh_login(self.cred)
                        self.on_refresh(self.cred)
                    except AuthError:
                        pass
        return self.cred.get("access_token", "")

    def _post(self, payload: dict, timeout=300, token: str | None = None) -> dict:
        hdrs = {
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
            "authorization": f"Bearer {token if token is not None else self._token()}",
            "mcp-protocol-version": "2025-06-18",
        }
        if self.session:
            hdrs["mcp-session-id"] = self.session
        # Nov/2026: o servidor MCP passou a validar o cabeçalho Origin e
        # responde 403 "Invalid Origin header" para o de navegador. Um cliente
        # desktop não tem origem: vai sem ele (e sem os sec-fetch que o
        # acompanham). O user-agent continua, por causa do Cloudflare.
        cab = with_browser_headers(hdrs)
        for sobra in ("origin", "sec-fetch-mode", "sec-fetch-site"):
            cab.pop(sobra, None)
        req = urllib.request.Request(self.url, data=json.dumps(payload).encode(),
                                     headers=cab, method="POST")
        try:
            with urlopen(req, timeout=timeout) as r:
                sid = r.headers.get("mcp-session-id")
                if sid:
                    self.session = sid
                raw = r.read().decode("utf-8", "ignore")
                ctype = r.headers.get("content-type", "")
        except urllib.error.HTTPError as e:
            inteiro = e.read().decode("utf-8", "ignore")
            detail = inteiro[:300]
            if "1010" in detail or "browser's signature" in detail:
                raise ApiError("a HeyGen bloqueou a conexão do app "
                               "(proteção do site)", status=e.code,
                               corpo=inteiro) from None
            if e.code in (401, 403):
                raise AuthError(f"acesso recusado ({e.code})", status=e.code) from None
            if e.code == 404 and self.session:
                raise SessaoMcpExpirada("a sessão MCP expirou no servidor",
                                        status=404, corpo=inteiro) from None
            codigo, _msg = _ler_erro_heygen(inteiro)
            raise ApiError(f"MCP HTTP {e.code}: {detail}", status=e.code,
                           codigo=codigo, retry_after=_retry_after(e.headers),
                           corpo=inteiro) from None
        except urllib.error.URLError as e:
            raise ErroDeRede(f"sem conexão com o MCP: {e.reason}") from None
        except (TimeoutError, ConnectionError, http.client.HTTPException) as e:
            raise ErroDeRede(f"o MCP não respondeu: {erro_curto(e)}") from None

        if not raw.strip():
            return {}
        if "text/event-stream" in ctype:
            last = {}
            for line in raw.splitlines():
                if line.startswith("data:"):
                    chunk = line[5:].strip()
                    if chunk:
                        try:
                            last = json.loads(chunk)
                        except json.JSONDecodeError:
                            pass
            return last
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}

    def _rpc(self, method: str, params: dict | None = None, timeout=300) -> dict:
        with self.lock:
            self.next_id += 1
            msg = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            msg["params"] = params
        r: dict = {}
        for tentativa in (1, 2):
            token = self._token()
            sessao = self.session
            try:
                r = self._post(msg, timeout=timeout, token=token)
                break
            except SessaoMcpExpirada:
                # 404 de sessão: o pedido não foi processado, repetir é seguro
                if tentativa == 2 or method == "initialize":
                    raise
                self._reabrir(sessao)
            except AuthError as e:
                # 401: recusado antes de processar; renova uma vez e repete
                if tentativa == 2 or getattr(e, "status", 0) != 401 \
                        or not self._renovar_apos_401(token):
                    raise
        if isinstance(r, dict) and r.get("error"):
            err = r["error"]
            raise ApiError(str(err.get("message") or err)[:300],
                           corpo=json.dumps(r, ensure_ascii=False, default=str))
        return (r or {}).get("result", {})

    def _renovar_apos_401(self, token_usado: str) -> bool:
        """Token recusado antes do prazo: renova uma vez para todas as threads.

        A trava só protege a leitura e a troca de self.cred; a chamada de rede
        (refresh_login) roda sem ela. Quem chega com a renovação em andamento
        espera o resultado em vez de gastar o refresh_token de novo (duas
        renovações com o mesmo refresh_token derrubam a sessão)."""
        with _TRAVA_TOKEN:
            if self.cred.get("access_token") != token_usado:
                return True                  # outra thread já trocou
            espera = self._renovando
            if espera is None:
                self._renovando = threading.Event()
                cred = dict(self.cred)
        if espera is not None:
            espera.wait(timeout=60)
            with _TRAVA_TOKEN:
                return self.cred.get("access_token") != token_usado
        novo = None
        try:
            novo = refresh_login(cred)       # rede, fora da trava
        except AuthError:
            pass
        finally:
            with _TRAVA_TOKEN:
                if novo is not None:
                    self.cred = novo
                fim, self._renovando = self._renovando, None
            fim.set()
        if novo is None:
            return False
        try:
            self.on_refresh(novo)
        except Exception:
            pass
        return True

    def _inicializar(self) -> None:
        self._rpc("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": APP_NAME, "version": APP_VERSION},
        }, timeout=60)
        self._notify("notifications/initialized")

    def _reabrir(self, sessao_velha: str) -> None:
        """O servidor esqueceu a sessão: começa outra. Uma thread por vez; quem
        chega depois e já encontra uma sessão diferente da que falhou só usa a
        nova. A lista de ferramentas já carregada continua valendo."""
        with self._trava_sessao:
            if self.session and self.session != sessao_velha:
                return
            self.session = ""
            self._inicializar()

    def _notify(self, method: str, params: dict | None = None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        try:
            self._post(msg, timeout=30)
        except Exception:
            pass

    # -- handshake ---------------------------------------------------------
    def connect(self) -> None:
        self._inicializar()
        self.tools = {}
        cursor = None
        for _ in range(10):
            params = {"cursor": cursor} if cursor else {}
            res = self._rpc("tools/list", params, timeout=60)
            for t in res.get("tools", []):
                if t.get("name"):
                    self.tools[t["name"]] = t
            cursor = res.get("nextCursor")
            if not cursor:
                break
        if not self.tools:
            raise ApiError("o servidor MCP não listou ferramentas")

    def pick(self, *names: str) -> str:
        """Primeiro nome de ferramenta disponível (a lista pode mudar)."""
        for n in names:
            if n in self.tools:
                return n
        low = {k.lower(): k for k in self.tools}
        for n in names:
            if n.lower() in low:
                return low[n.lower()]
        raise ApiError(f"ferramenta indisponível no MCP: {names[0]}")

    def call(self, name: str, args: dict, timeout=300) -> dict:
        res = self._rpc("tools/call", {"name": name, "arguments": args},
                        timeout=timeout)
        if res.get("isError"):
            txt = " ".join(c.get("text", "") for c in res.get("content", [])
                           if isinstance(c, dict))
            raise ApiError(txt[:300] or "a ferramenta retornou erro",
                           corpo=json.dumps(res, ensure_ascii=False, default=str))
        if isinstance(res.get("structuredContent"), dict):
            return res["structuredContent"]
        out: dict = {}
        for c in res.get("content", []):
            if isinstance(c, dict) and c.get("type") == "text":
                try:
                    parsed = json.loads(c.get("text", ""))
                    if isinstance(parsed, dict):
                        out.update(parsed)
                    else:
                        out.setdefault("items", parsed)
                except json.JSONDecodeError:
                    out.setdefault("text", "")
                    out["text"] += c.get("text", "")
        return out


class HeyGenMcp:
    """Mesma interface do cliente REST, mas falando com o servidor MCP."""

    def __init__(self, cred: dict, on_refresh=lambda c: None):
        self.mcp = McpClient(cred, on_refresh=on_refresh)
        self.mcp.connect()
        self.kind = "mcp"

    # -- conta -------------------------------------------------------------
    def me(self) -> dict:
        r = self.mcp.call(self.mcp.pick("get_current_user"), {}, timeout=60)
        return read_account(r)

    # -- assets (presigned: os bytes não passam pelo MCP) ------------------
    def upload(self, path: str) -> str:
        p = Path(path)
        mime = mime_de(path)
        blob = p.read_bytes()
        # O schema da ferramenta usa camelCase (filename/contentType/sizeBytes);
        # servidores mais antigos aceitavam snake_case, que fica de reserva.
        try:
            r = self.mcp.call(self.mcp.pick("create_asset_upload"), {
                "filename": p.name, "contentType": mime, "sizeBytes": len(blob),
            }, timeout=120)
        except ApiError as e:
            if not any(x in str(e) for x in ("400", "422", "invalid", "required",
                                             "unknown", "filename")):
                raise
            r = self.mcp.call(self.mcp.pick("create_asset_upload"), {
                "file_name": p.name, "content_type": mime, "file_size": len(blob),
            }, timeout=120)
        asset_id = str(_dig(r, "asset_id", "id") or "")
        up = str(_dig(r, "upload_url", "url", "presigned_url") or "")
        if not asset_id or not up:
            raise ApiError(f"upload sem slot: {str(r)[:200]}")

        # A URL assinada da S3 exige EXATAMENTE os cabeçalhos que a HeyGen
        # assinou (hoje vêm em `upload_headers` e incluem
        # x-amz-server-side-encryption). Faltando um, a S3 responde 403.
        hdrs = {"content-type": mime}
        extra = _dig(r, "upload_headers", "headers", "required_headers",
                     default=None)
        if isinstance(extra, dict):
            hdrs.update({str(k).lower(): str(v) for k, v in extra.items()})
        limite = _dig(r, "max_bytes", default=0)
        try:
            limite = int(limite or 0)
        except (TypeError, ValueError):
            limite = 0
        if limite and len(blob) > limite:
            raise ApiError(f"o arquivo tem {len(blob) // (1024 * 1024)} MB e o "
                           f"limite da HeyGen é {limite // (1024 * 1024)} MB")
        req = urllib.request.Request(up, data=blob, headers=hdrs, method="PUT")
        try:
            with urlopen(req, timeout=900) as resp:
                if resp.status not in (200, 201, 204):
                    raise ApiError(f"PUT do arquivo devolveu {resp.status}")
        except urllib.error.HTTPError as e:
            raise ApiError(f"falha ao enviar o arquivo: HTTP {e.code}") from None

        try:
            self.mcp.call(self.mcp.pick("complete_asset_upload"),
                          {"assetId": asset_id}, timeout=180)
        except ApiError as e:
            if not any(x in str(e) for x in ("400", "422", "invalid", "required",
                                             "unknown", "assetId")):
                raise
            self.mcp.call(self.mcp.pick("complete_asset_upload"),
                          {"asset_id": asset_id}, timeout=180)
        return asset_id

    # -- avatar ------------------------------------------------------------
    def avatar_looks(self, limite: int = 50) -> list[dict]:
        """Avatares que já existem na conta."""
        ferramenta = self.mcp.pick("list_avatar_looks")
        limite = max(1, min(50, limite))

        def pagina(filtro: dict, token: str) -> dict:
            args = dict(filtro, limit=limite)
            if token:
                args["token"] = token
            camel = {_camel(k): v for k, v in args.items()}
            return self._tentar((ferramenta,), [camel, args])

        return coletar_looks(pagina)

    # -- vídeo -------------------------------------------------------------
    def _tentar(self, nomes: tuple, variantes: list, timeout: int = 90) -> dict:
        """Chama a primeira ferramenta disponível com a primeira forma de
        argumentos aceita. A HeyGen passou os nomes para camelCase (videoId,
        voiceId...); a forma antiga fica de reserva. Só troca de forma em erro
        de formato, que não cria nada."""
        ferramenta = self.mcp.pick(*nomes)
        ultimo: Exception | None = None
        for args in variantes:
            try:
                return self.mcp.call(ferramenta, args, timeout=timeout)
            except ApiError as e:
                if not _erro_de_formato(str(e)):
                    raise
                ultimo = e
        raise ultimo or ApiError("nenhuma forma de argumentos foi aceita")

    def enviar_video(self, body: dict) -> str:
        # Set/2026: o `create_video` único virou create_video_from_image e
        # create_video_from_avatar, com os campos de cima em camelCase (os de
        # dentro, como image.asset_id e caption.file_format, seguem iguais).
        try:
            nome = self.mcp.pick("create_video")
        except ApiError:
            nome = ""
        if nome:
            r = self.mcp.call(nome, body, timeout=300)
        else:
            alvo = {"avatar": "create_video_from_avatar",
                    "studio": "create_video_from_studio"}.get(
                        body.get("type"), "create_video_from_image")
            args = {_camel(k): v for k, v in body.items() if k != "type"}
            r = self.mcp.call(self.mcp.pick(alvo), args, timeout=300)
        vid = _dig(r, "video_id", "id")
        if not vid:
            raise ApiError(f"vídeo sem id: {str(r)[:200]}")
        return str(vid)

    # -- lote: vários vídeos numa chamada só --------------------------------
    def tem_lote(self) -> bool:
        try:
            self.mcp.pick("create_video_batch")
            self.mcp.pick("get_video_batch")
            return True
        except ApiError:
            return False

    def criar_lote(self, payloads: list) -> str:
        """Manda até 100 pedidos de vídeo de uma vez; devolve o id do lote.

        O nome do campo que carrega a lista não é documentado, então as formas
        prováveis são tentadas em ordem. Se nenhuma passar, quem chama volta
        para o caminho serial — nada é gerado em dobro porque só UMA chamada
        pode ter sido aceita (as recusadas devolvem 4xx sem criar nada).
        """
        nome = self.mcp.pick("create_video_batch")
        erros = []
        for campo in ("videos", "payloads", "items", "requests"):
            try:
                r = self.mcp.call(nome, {campo: payloads}, timeout=300)
            except ApiError as e:
                msg = str(e)
                erros.append(f"{campo}: {msg[:120]}")
                # erro que não é de formato = não adianta tentar outro campo
                if not any(x in msg for x in ("400", "422", "invalid",
                                              "required", "unknown")):
                    raise
                continue
            bid = _dig(r, "batch_id", "video_batch_id", "id", default="")
            if bid:
                return str(bid)
            erros.append(f"{campo}: sem id ({str(r)[:120]})")
        raise ApiError("lote recusado — " + " | ".join(erros)[:350])

    def lote_status(self, batch_id: str) -> list:
        """Itens do lote: [{'video_id', 'status', 'error'}] na ordem enviada."""
        nome = self.mcp.pick("get_video_batch")
        r = None
        ultimo = ""
        for campo in ("batchId", "batch_id", "video_batch_id", "id"):
            try:
                r = self.mcp.call(nome, {campo: batch_id}, timeout=90)
                break
            except ApiError as e:
                ultimo = str(e)
                if "400" not in ultimo and "invalid" not in ultimo:
                    raise
        if r is None:
            raise ApiError(ultimo or "lote sem resposta")
        itens = _dig(r, "data", "items", "videos", "list", default=[])
        out = []
        for v in (itens if isinstance(itens, list) else []):
            if not isinstance(v, dict):
                continue
            out.append({
                "video_id": str(_dig(v, "video_id", "id", default="")),
                "status": str(_dig(v, "status", default="processing")).lower(),
                "error": str(_dig(v, "failure_message", "error", "message",
                                  default="")),
                "bruto": v,                   # o item inteiro, para erros_crus.log
            })
        return out

    def delete_video(self, video_id: str) -> None:
        self._tentar(("delete_video",), [{"videoId": video_id},
                                         {"video_id": video_id}])

    def video_status(self, video_id: str, prazo: float = 0.0) -> dict:
        # consulta: repetir não tem efeito colateral
        return status_video(repetir(lambda: self._tentar(
            ("get_video",), [{"videoId": video_id}, {"video_id": video_id}]),
            prazo=prazo))

    # -- lipsync: troca o áudio de um vídeo pronto e refaz a boca -----------
    def lipsync(self, video_asset: str, audio_asset: str, mode: str = "speed",
                title: str = "") -> str:
        args = {"video": {"type": "asset_id", "asset_id": video_asset},
                "audio": {"type": "asset_id", "asset_id": audio_asset},
                "mode": mode if mode in ("speed", "precision") else "speed",
                "keepTheSameFormat": True}
        if title:
            args["title"] = title[:80]
        r = self.mcp.call(self.mcp.pick("create_lipsync"), args, timeout=300)
        lid = _dig(r, "lipsync_id", "id")
        if not lid:
            raise ApiError(f"lipsync sem id: {str(r)[:200]}")
        return str(lid)

    def lipsync_status(self, lipsync_id: str) -> dict:
        r = self.mcp.call(self.mcp.pick("get_lipsync"), {"lipsyncId": lipsync_id},
                          timeout=90)
        return {"status": str(_dig(r, "status", default="pending")).lower(),
                "url": _dig(r, "video_url", "url", default=""),
                "srt": _dig(r, "caption_url", "subtitle_url", default=""),
                "error": _dig(r, "failure_message", "error", "message", default="")}

    # -- tradução de vídeo ------------------------------------------------
    def traducao_idiomas(self) -> list:
        r = self.mcp.call(self.mcp.pick("list_video_translation_languages"), {},
                          timeout=60)
        lista = _dig(r, "languages", "items", default=[])
        return [str(x) for x in lista] if isinstance(lista, list) else []

    def traduzir(self, video_asset: str, idiomas: list, modo: str = "speed",
                 so_audio: bool = False, locutores: int = 0,
                 sem_musica: bool = False, realce: bool = False,
                 titulo: str = "") -> list:
        base = {"video": {"type": "asset_id", "asset_id": video_asset},
                "output_languages": list(idiomas), "mode": modo,
                "translate_audio_only": bool(so_audio),
                "disable_music_track": bool(sem_musica),
                "enable_speech_enhancement": bool(realce)}
        if locutores:
            base["speaker_num"] = int(locutores)
        if titulo:
            base["title"] = titulo[:80]
        camel = {_camel(k): v for k, v in base.items()}
        r = self._tentar(("create_video_translation",), [camel, base], timeout=300)
        ids = ids_traducao(r, list(idiomas))
        if not ids:
            raise ApiError(f"tradução sem id: {str(r)[:200]}")
        return ids

    def traducao_status(self, tid: str) -> dict:
        return status_traducao(self._tentar(
            ("get_video_translation",), [{"videoTranslationId": tid},
                                         {"video_translation_id": tid}]))

    # -- limpar vícios de fala ------------------------------------------------
    def limpar_fala(self, video_asset: str, titulo: str = "") -> str:
        args = {"video": {"type": "asset_id", "asset_id": video_asset}}
        if titulo:
            args["title"] = titulo[:80]
        r = self._tentar(("create_filler_word_removal",), [args], timeout=300)
        fid = _dig(r, "filler_word_removal_id", "id")
        if not fid:
            raise ApiError(f"limpeza sem id: {str(r)[:200]}")
        return str(fid)

    def limpeza_status(self, fid: str) -> dict:
        return status_limpeza(self._tentar(
            ("get_filler_word_removal",), [{"fillerWordRemovalId": fid},
                                           {"filler_word_removal_id": fid}]))

    # -- looks novos para um avatar da conta ---------------------------------
    def look_templates(self, genero: str = "") -> list:
        out, token = [], ""
        for _pagina in range(20):
            args: dict = {"limit": 50}
            if genero:
                args["gender"] = genero
            if token:
                args["token"] = token
            r = self.mcp.call(self.mcp.pick("list_look_templates"), args, timeout=60)
            itens, token = parse_templates(r)
            out += itens
            if not token:
                break
        return out

    def gerar_looks(self, ref_look: str, template_id: str, tipo: str,
                    aspect: str = "") -> list:
        args = {"referenceLookId": ref_look, "templateId": template_id}
        if tipo == "look_pack":
            if aspect:
                args["aspectRatio"] = aspect
            r = self.mcp.call(self.mcp.pick("create_look_pack_looks"), args,
                              timeout=180)
        else:
            r = self.mcp.call(self.mcp.pick("create_template_looks"), args,
                              timeout=180)
        ids = ids_looks(r)
        if not ids:
            raise ApiError(f"looks sem id: {str(r)[:200]}")
        return ids

    def look_status(self, look_id: str) -> dict:
        return status_look(self._tentar(("get_avatar_look",),
                                        [{"lookId": look_id}, {"look_id": look_id}]))

    # -- photo avatar a partir de uma foto (para o Avatar 6) -----------------
    def criar_avatar_foto(self, nome: str, image_asset: str) -> dict:
        # uma forma só de argumentos, de propósito: repetir a chamada depois de
        # um erro duvidoso poderia criar dois avatares
        r = self.mcp.call(self.mcp.pick("create_photo_avatar"), {
            "name": nome[:60],
            "file": {"type": "asset_id", "asset_id": image_asset}}, timeout=180)
        ids = ids_avatar_criado(r)
        if not ids["look_id"]:
            raise ApiError(f"avatar sem id: {str(r)[:200]}")
        return ids

    def avatar_foto_status(self, look_id: str) -> dict:
        return status_avatar_foto(self._tentar(
            ("get_avatar_look",), [{"lookId": look_id}, {"look_id": look_id}]))

    # -- vozes -------------------------------------------------------------
    def _rest(self) -> "HeyGen":
        """Cliente REST com o mesmo login do MCP. Serve para o que o MCP não
        expõe: os motores de voz antigos (ElevenLabs, Orca, Starfish) e o
        catálogo deles. O consumo sai dos mesmos créditos do plano."""
        return HeyGen(self.mcp._token(), kind="oauth")

    def voices(self, engine: str = "", limit: int = 100,
               types: tuple = ("private",)) -> list[dict]:
        # O MCP lista o catálogo do HeyGen Voice. As vozes da conta têm o mesmo
        # id nos dois catálogos; já o catálogo público dos motores antigos só
        # existe na rota REST.
        if engine and engine != "heygen_voice" and "public" in types:
            try:
                return self._rest().voices(engine=engine, limit=limit, types=types)
            except ApiError:
                pass
        tool = self.mcp.pick("list_voices")

        def pagina(tipo, eng, lim, token):
            args: dict = {"type": tipo,
                          "limit": min(lim, 50) if tipo == "public" else lim}
            if token:
                args["token"] = token
            return self.mcp.call(tool, args, timeout=45)

        return coletar_vozes(pagina, engine, limit, types)

    def get_voice(self, voice_id: str) -> dict:
        # mesmo padrão do resto do MCP: parâmetro em camelCase primeiro
        try:
            r = self.mcp.call(self.mcp.pick("get_voice"),
                              {"voiceId": voice_id}, timeout=90)
        except ApiError as e:
            msg = str(e)
            if not any(x in msg for x in ("400", "422", "invalid", "required",
                                          "unknown")):
                raise
            r = self.mcp.call(self.mcp.pick("get_voice"),
                              {"voice_id": voice_id}, timeout=90)
        return {"status": str(_dig(r, "status", default="complete")).lower(),
                "name": str(_dig(r, "name", default=voice_id)),
                "motivo": str(_dig(r, "failure_reason", default="") or ""),
                "preview": str(_dig(r, "preview_audio_url", default="") or "")}

    def delete_voice(self, voice_id: str) -> None:
        self._tentar(("delete_voice",), [{"voiceId": voice_id},
                                         {"voice_id": voice_id}], timeout=90)

    def clone_voice(self, asset_id: str, name: str, language: str = "",
                    similarity: str = "", sem_ruido: bool = True) -> str:
        # Nov/2026: a ferramenta passou a pedir `name` e `audio` como LISTA com
        # uma gravação, e ganhou `similarity` (quanto a voz segue a gravação).
        # As formas antigas (`voiceName`, `voice_name`, objeto solto) ficam de
        # reserva para servidor em versão anterior.
        som = {"type": "asset_id", "asset_id": asset_id}
        idioma = {"language": language} if language else {}
        nova = {"name": name[:60], "audio": [som],
                "removeBackgroundNoise": bool(sem_ruido), **idioma}
        if similarity in CLONE_NIVEIS.values():
            nova["similarity"] = similarity
        formas = [
            nova,
            {"voiceName": name[:60], "audio": som,
             "removeBackgroundNoise": bool(sem_ruido), **idioma},
            {"voice_name": name[:60], "audio": som,
             "remove_background_noise": bool(sem_ruido), **idioma},
        ]
        return id_de_voz(self._tentar(("clone_voice",), formas, timeout=600))

    def design_voice(self, name: str, language: str, description: str) -> str:
        """Cria uma voz nova a partir de uma descrição em texto."""
        return id_de_voz(self.mcp.call(self.mcp.pick("design_voice"), {
            "name": name[:60], "language": language,
            "description": description}, timeout=300))

    def convert_speech(self, voice_id: str, asset_id: str,
                       sem_ruido: bool = False) -> dict:
        """Troca a voz de uma gravação (mesmas palavras e mesmo tempo). Uma
        chamada só: em erro ou demora, quem decide repetir é o usuário."""
        args = {"voiceId": voice_id,
                "audio": {"type": "asset_id", "asset_id": asset_id}}
        if sem_ruido:
            args["removeBackgroundNoise"] = True
        return resposta_fala(self.mcp.call(self.mcp.pick("convert_speech"), args,
                                           timeout=240))

    def speech(self, voice_id: str, text: str, speed: float = 1.0,
               engine: str = "", model: str = "", locale: str = "",
               opcoes: dict | None = None) -> dict:
        # Nov/2026: a ferramenta create_speech do MCP virou só HeyGen Voice
        # (ignora `engine`, e `speed` só vale em voz profissional). Os motores
        # antigos (ElevenLabs, Orca, Starfish) seguem na rota REST
        # /v3/voices/speech, com o mesmo login e os mesmos ids de voz.
        if engine != "heygen_voice":
            return self._rest().speech(voice_id, text, speed=speed, engine=engine,
                                       model=model, locale=locale)
        tool = self.mcp.pick("create_speech_without_player", "create_speech")
        r = resposta_fala(self.mcp.call(
            tool, args_heygen_voice(voice_id, text, model, opcoes, camel=True),
            timeout=600))
        r["engine"] = r["engine"] or "heygen_voice"
        return r


# ----------------------------------------------------------------------------
# VSL — troca de termos numa locução já gravada (100% local)
#
# O trabalho pesado é da skill vsl-term-swap (F5-TTS em MLX, whisper.cpp,
# Demucs). O app só chama o `vsl.py` dela etapa por etapa, lê os relatórios
# e mostra tudo numa tela simples: áudio + lista de trocas -> analisar ->
# revisar -> gerar. Nada sai da máquina e nenhum crédito é gasto.
# ----------------------------------------------------------------------------

VSL_SKILL_DIRS = [
    Path.home() / ".claude" / "skills" / "vsl-term-swap",
    CFG_DIR / "vsl-term-swap",
    Path(__file__).resolve().parent / "vsl-term-swap",
]

_SCRIPTS_APP = Path(__file__).resolve().parent / "vsl-term-swap" / "scripts"
# só vale se a cópia do app estiver completa (um arquivo faltando = usa a da skill)
SCRIPTS_DO_APP: Path | None = _SCRIPTS_APP if all(
    (_SCRIPTS_APP / n).exists() for n in ("vsl.py", "backends.py", "potes.py", "visao.py",
                                          "legtexto.py")) else None


def registrar_scripts(env: "VslEnv") -> None:
    """Anota em <config>/scripts_local.json quais scripts o app roda e se a
    cópia que ficou na pasta da skill é igual ou diferente (só a comparação:
    nada é copiado nem alterado lá). Serve para diagnosticar "atualizei e
    continuou igual"."""
    def marca(p: Path):
        try:
            return {"sha": hashlib.sha256(p.read_bytes()).hexdigest()[:16],
                    "data": datetime.datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                    "bytes": p.stat().st_size}
        except OSError:
            return None
    usados = SCRIPTS_DO_APP or (env.skill / "scripts")
    info = {"versao_app": APP_VERSION, "skill": str(env.skill), "python": env.python,
            "scripts_usados": str(usados), "arquivos": {}}
    for n in ("vsl.py", "backends.py", "potes.py", "visao.py", "legtexto.py", "inverter.py"):
        a, b = marca(usados / n), marca(env.skill / "scripts" / n)
        info["arquivos"][n] = {"usado": a, "na_skill": b,
                               "igual": bool(a and b and a["sha"] == b["sha"])}
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    (CFG_DIR / "scripts_local.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), "utf-8")

# Sobe quando a transcrição/análise muda de um jeito que invalida as análises
# guardadas (2 = transcrição sem "bola de neve" + frases emendadas repartidas).
VSL_ANALISE_VERSAO = 2

VSL_VOZES = {"Local": "local", "Local + HeyGen": "heygen"}
VSL_VOZ_LABEL = {v: k for k, v in VSL_VOZES.items()}

VSL_ETAPAS = [
    ("preparar", "Preparar o áudio"),
    ("separar", "Separar voz e música"),
    ("transcrever", "Transcrever a locução"),
    ("refinar", "Acertar o tempo de cada palavra"),
    ("locutores", "Identificar locutores"),
    ("planejar", "Planejar as trocas"),
    ("gerar", "Regravar as frases alteradas"),
    ("voz", "Acabamento de voz (HeyGen)"),
    ("emendar", "Emendar no áudio original"),
    ("conferir", "Conferir o resultado"),
    ("legendas", "Legendas e arquivos finais"),
]


def vsl_path() -> str:
    """PATH para os subprocessos: o app aberto pelo Finder não enxerga o
    Homebrew, e a skill chama ffmpeg/whisper-cli pelo nome. No Windows a skill
    instala um FFmpeg próprio em <skill>/ffmpeg-win/bin, que entra aqui."""
    extras = [] if WINDOWS else ["/opt/homebrew/bin", "/usr/local/bin",
                                 str(Path.home() / ".local" / "bin"),
                                 "/usr/bin", "/bin"]
    for d in VSL_SKILL_DIRS:
        ff = d / "ffmpeg-win" / "bin"
        if ff.is_dir():
            extras.append(str(ff))
    try:
        extras.append(os.path.dirname(FF.exe()))     # ffmpeg embarcado, se houver
    except Exception:
        pass
    return os.pathsep.join(extras + [os.environ.get("PATH", "")])


class VslEnv:
    """Onde está a skill e o que falta para ela rodar."""

    def __init__(self):
        self.skill: Path | None = next(
            (d for d in VSL_SKILL_DIRS if (d / "scripts" / "vsl.py").exists()), None)
        self.python = ""
        if self.skill:
            cand = self.skill / ".venv" / (
                "Scripts/python.exe" if WINDOWS else "bin/python")
            if cand.exists():
                self.python = str(cand)
        self.faltando: list[str] = []
        if not self.skill:
            self.faltando.append("pasta da skill vsl-term-swap")
        elif not self.python:
            self.faltando.append("ambiente Python da skill")
        caminho = vsl_path()
        for c in ("ffmpeg", "ffprobe") + (() if WINDOWS else ("whisper-cli",)):
            if not shutil.which(c, path=caminho):
                self.faltando.append(c)
        if self.skill:
            # os scripts que rodam fora da pasta da skill acham por aqui o
            # FFmpeg privado e o ambiente dela
            os.environ["VSL_SKILL_HOME"] = str(self.skill)
            try:
                registrar_scripts(self)
            except Exception:
                pass

    @property
    def ok(self) -> bool:
        return not self.faltando

    @property
    def scripts(self) -> Path:
        """Pasta de onde os scripts da parte Local são rodados.

        O ambiente Python (bibliotecas, modelo de voz) fica na pasta da skill,
        que pode ser a do usuário em ~/.claude/skills. Os SCRIPTS são os que
        vêm com o app, ao lado do app.py: assim uma atualização do app vale na
        hora, em vez de continuar rodando uma cópia antiga que ficou na pasta
        da skill. Sem a cópia do app, vale a da skill (como era antes)."""
        if SCRIPTS_DO_APP is not None:
            return SCRIPTS_DO_APP
        return self.skill / "scripts"

    def setup_cmd(self) -> list[str]:
        raiz = self.skill or VSL_SKILL_DIRS[0]
        if WINDOWS:
            return ["powershell", "-ExecutionPolicy", "Bypass", "-File",
                    str(raiz / "scripts" / "setup.ps1")]
        return ["bash", str(raiz / "scripts" / "setup.sh")]


def _padrao_termo(texto: str) -> str:
    """Regex de palavra inteira, tolerante a espaço/hífen entre as partes
    ("GL Patch" casa "GL-Patch" e "GLPatch")."""
    partes = [re.escape(p) for p in texto.split()]
    return r"\b" + r"[\s\-]*".join(partes) + r"\b"


PALAVRAS_COMUNS = {
    "the", "a", "an", "of", "to", "and", "or", "in", "on", "at", "for", "with", "by",
    "is", "it", "this", "that", "you", "your", "i", "we", "my", "our", "be", "are",
    "was", "so", "but", "if", "as", "from", "not", "no", "do", "just", "all", "can",
    "o", "os", "as", "um", "uma", "de", "do", "da", "dos", "das", "e", "que", "com",
    "el", "la", "los", "las", "y", "en", "con", "por", "para",
}


def _so_letras(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _esqueleto(s: str) -> str:
    """Consoantes com fonética simples: "Honey Pick" e "Honey Peak" dão "hnpk"."""
    s = _so_letras(s)
    for a, b in (("ph", "f"), ("ck", "k"), ("gh", "g"), ("wh", "w"), ("q", "k"),
                 ("c", "k"), ("z", "s"), ("x", "ks")):
        s = s.replace(a, b)
    s = re.sub(r"[aeiouy]+", "", s)
    return re.sub(r"(.)\1+", r"\1", s)


def _limpa(t: str) -> str:
    return t.strip(".,!?;:\"'()[]“”‘’").strip()


def achar_grafias_parecidas(words: list, pares: list, regras: list) -> list:
    """O transcritor escreve o nome do produto de jeitos diferentes ("Honey Pick",
    "Honeypeak", "Honey Peek") e o nome às vezes tem uma palavra a mais que a
    pessoa não digitou ("Gelatin"). Procura na transcrição (words_all) o que
    ainda NÃO é pego pelas regras atuais e devolve sugestões para confirmar:
    [{tipo, texto, achar, novo, n, tempos, contexto, nota, marcado}]."""
    import difflib
    regs = []
    for f in regras:
        try:
            regs.append(re.compile(f, re.I))
        except re.error:
            pass
    txt = [w[0] for w in words]
    n_w = len(txt)
    # trechos já pegos pelas regras (para não sugerir de novo e para achar o sufixo)
    texto, pos = "", []
    for i, t in enumerate(txt):
        if texto:
            texto += " "
        pos.append((len(texto), len(texto) + len(t)))
        texto += t
    coberto = [False] * n_w
    ocorr = []                         # (i_primeira, i_última) de cada ocorrência pega
    for r in regs:
        for m in r.finditer(texto):
            ids = [i for i, (a, b) in enumerate(pos) if a < m.end() and b > m.start()]
            if ids:
                ocorr.append((ids[0], ids[-1]))
                for i in ids:
                    coberto[i] = True

    def contexto(i0, i1):
        a, b = max(0, i0 - 4), min(n_w, i1 + 5)
        return " ".join(txt[a:b])

    sug = []
    for antigo, novo in pares:
        alvo = _so_letras(antigo)
        if len(alvo) < 4:
            continue
        esq = _esqueleto(antigo)
        k = len(antigo.split())
        # 1) grafias parecidas que as regras não pegam
        cands = []
        for m in sorted({max(1, k - 1), k, k + 1}):
            for i in range(n_w - m + 1):
                if any(coberto[i:i + m]):
                    continue
                pedaco = [_limpa(t) for t in txt[i:i + m]]
                if not all(pedaco) or pedaco[0].lower() in PALAVRAS_COMUNS \
                        or pedaco[-1].lower() in PALAVRAS_COMUNS:
                    continue
                s = _so_letras(" ".join(pedaco))
                if abs(len(s) - len(alvo)) > max(2, int(0.35 * len(alvo))):
                    continue
                r1 = difflib.SequenceMatcher(None, s, alvo).ratio()
                r2 = difflib.SequenceMatcher(None, _esqueleto(s), esq).ratio() if esq else 0.0
                nota = max(r1, (r1 + r2) / 2 if r2 >= 0.8 else 0.0)
                if nota >= 0.72:
                    cands.append((nota, i, i + m - 1, " ".join(pedaco)))
        # um candidato por trecho (o de nota mais alta)
        cands.sort(key=lambda c: -c[0])
        usados, grupos = set(), {}
        for nota, i0, i1, t in cands:
            if any(j in usados for j in range(i0, i1 + 1)):
                continue
            usados.update(range(i0, i1 + 1))
            g = grupos.setdefault(t.lower(), {"tipo": "grafia", "texto": t, "achar": t, "de": antigo,
                                              "novo": novo, "n": 0, "tempos": [],
                                              "contexto": contexto(i0, i1), "nota": 0.0})
            g["n"] += 1
            g["tempos"].append(words[i0][1])
            g["nota"] = max(g["nota"], round(nota, 2))
        for g in grupos.values():
            g["marcado"] = g["nota"] >= 0.85
            sug.append(g)
        # 2) palavra que quase sempre vem colada depois do nome ("Gelatin")
        oc = [o for o in ocorr if _so_letras(" ".join(txt[o[0]:o[1] + 1])).startswith(alvo[:3])]
        if len(oc) >= 2:
            seg = {}
            for i0, i1 in oc:
                if i1 + 1 < n_w and not re.search(r"[.,!?;:]$", txt[i1]):
                    p = _limpa(txt[i1 + 1])
                    if p and p.lower() not in PALAVRAS_COMUNS and len(p) >= 3:
                        seg.setdefault(p.lower(), [p, []])[1].append(i1 + 1)
            for chave, (p, ids) in seg.items():
                if len(ids) >= 2 and len(ids) >= 0.6 * len(oc):
                    sug.append({"tipo": "nome completo", "texto": f"{antigo} {p}",
                                "achar": f"{antigo} {p}", "novo": novo, "n": len(ids),
                                "tempos": [words[i][1] for i in ids],
                                "contexto": f"vem depois do nome em {len(ids)} de {len(oc)} vezes",
                                "nota": round(len(ids) / len(oc), 2), "marcado": True})
                    # a mesma palavra sozinha, longe do nome, também é o produto?
                    depois_de_grafia = {i1 + 1 for _, _, i1, _ in cands if i1 + 1 < n_w}
                    soltas = [i for i in range(n_w) if _limpa(txt[i]).lower() == chave
                              and not coberto[i] and i not in ids and i not in depois_de_grafia]
                    if 0 < len(soltas) <= 15:
                        sug.append({"tipo": "sozinha", "texto": p, "achar": p, "novo": novo,
                                    "n": len(soltas), "tempos": [words[i][1] for i in soltas],
                                    "contexto": contexto(soltas[0], soltas[0]), "nota": 0.5,
                                    "marcado": False})
    ordem = {"nome completo": 0, "grafia": 1, "sozinha": 2}
    sug.sort(key=lambda s: (ordem[s["tipo"]], -s["n"]))
    return sug


def montar_swaps(pares: list, overrides: dict | None = None,
                 extras: list | None = None, falados: dict | None = None) -> dict:
    """Transforma a lista simples (antigo -> novo) no swaps.json da skill.

    Quando os dois lados estão em minúsculas, entra antes uma regra só para a
    forma capitalizada (início de frase), senão "Patch works" virava "drops
    works" com minúscula no começo da frase. `overrides` são frases inteiras
    reescritas (texto exato da transcrição -> texto novo), vindas do parecer.
    """
    grupos = []                 # (texto procurado, regras dele)
    # grafias confirmadas na revisão (o transcritor escreveu o nome de outro
    # jeito, ou o nome tem uma palavra a mais ou a menos)
    for achar, novo in extras or []:
        if achar.strip() and novo.strip():
            grupos.append((achar.strip(), [{"find": _padrao_termo(achar.strip()),
                                            "replace": novo.strip(), "ignorecase": True}]))
    for antigo, novo in pares:
        antigo, novo = antigo.strip(), novo.strip()
        if not antigo or not novo:
            continue
        regras = []
        if antigo == antigo.lower() and novo == novo.lower():
            cap = lambda s: s[:1].upper() + s[1:]
            regras.append({"find": _padrao_termo(cap(antigo)), "replace": cap(novo)})
        regras.append({"find": _padrao_termo(antigo), "replace": novo, "ignorecase": True})
        grupos.append((antigo, regras))
    # As regras rodam uma depois da outra: a MAIS LONGA tem de vir primeiro,
    # seja da lista ou das grafias marcadas. Com a grafia curta "Sentinel
    # Honey" na frente do nome inteiro "Sentinel Honey Peak", o nome virava
    # "Honey Jell Power Peak" (sobrava a última palavra do nome antigo).
    grupos.sort(key=lambda g: -len(re.sub(r"[\s\-]+", "", g[0])))
    terms = [r for _txt, regras in grupos for r in regras]
    return {"terms": terms, "grammar": [],
            "line_overrides": dict(overrides or {}), "spoken": dict(falados or {})}


def ler_srt(caminho: Path) -> list:
    """[(n, início, fim, texto)] — mesmo formato que a skill usa."""
    def seg(t):
        h, m, s = t.strip().replace(",", ".").split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    out = []
    for bloco in caminho.read_text("utf-8").strip().split("\n\n"):
        linhas = bloco.split("\n")
        if len(linhas) >= 3 and " --> " in linhas[1]:
            a, b = linhas[1].split(" --> ")
            out.append((int(linhas[0]), seg(a), seg(b), " ".join(linhas[2:]).strip()))
    return out


def gravar_srt(caminho: Path, linhas: list):
    def fmt(t):
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    with open(caminho, "w", encoding="utf-8") as f:
        for i, (st, en, tx) in enumerate(linhas, 1):
            f.write(f"{i}\n{fmt(st)} --> {fmt(en)}\n{tx}\n\n")


def mesclar_frases(caminho: Path, max_dur: float = 15.0) -> tuple[int, int]:
    """Junta segmentos da transcrição até fechar a frase.

    O transcritor corta onde quer: "using this horse" | "gelatin." — e a
    troca "Horse Gelatin" nunca enxergava essa menção, porque cada regra roda
    dentro de um segmento. Com uma frase por segmento, a troca casa, a lista
    de revisão mostra frases inteiras e as reescritas do parecer têm uma
    chave estável. Devolve (segmentos antes, frases depois).
    """
    segs = ler_srt(caminho)
    if not segs:
        return 0, 0
    fim_frase = (".", "?", "!", "\"", "”", "…")
    saida = []
    atual = None
    for _n, st, en, tx in segs:
        if atual is None:
            atual = [st, en, tx]
            continue
        aberta = not atual[2].rstrip().endswith(fim_frase)
        cabe = (en - atual[0]) <= max_dur
        if aberta and cabe:
            atual[1] = en
            atual[2] = (atual[2].rstrip() + " " + tx.strip()).strip()
        else:
            saida.append(tuple(atual))
            atual = [st, en, tx]
    if atual is not None:
        saida.append(tuple(atual))
    gravar_srt(caminho, saida)
    return len(segs), len(saida)


def refazer_frases(srt: Path, words_json: Path) -> tuple[int, int]:
    """Uma FRASE por segmento, com tempos vindos das palavras.

    Melhor que `mesclar_frases`: usa o words_all.json do refine (tempo de cada
    palavra) para cortar exatamente no fim de cada frase, em vez de juntar
    segmentos inteiros. Assim a troca enxerga a frase completa e regrava só
    ela — não um bloco de três frases. A tokenização do transcritor e a das
    palavras diferem um pouco ("62-year-old", "100%"), por isso o casamento é
    por alinhamento, não por posição.
    """
    import difflib
    segs = ler_srt(srt)
    words = json.loads(words_json.read_text("utf-8"))
    if not segs or not words:
        raise ValueError("sem transcrição ou sem tempos por palavra")
    tokens = []                          # [texto, início, fim, seg_início, seg_fim]
    for _n, st, en, tx in segs:
        for w in tx.split():
            tokens.append([w, None, None, st, en])
    norm = lambda s: re.sub(r"[^\w']", "", str(s).lower())
    a = [norm(t[0]) for t in tokens]
    b = [norm(w[0]) for w in words]
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    casados = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                tokens[i1 + k][1] = float(words[j1 + k][1])
                tokens[i1 + k][2] = float(words[j1 + k][2])
                casados += 1
    if casados < len(tokens) * 0.7:
        raise ValueError(f"só {casados} de {len(tokens)} palavras casaram")

    frases, atual = [], []
    for t in tokens:
        atual.append(t)
        if t[0].rstrip("\"”')").endswith((".", "?", "!", "…")):
            frases.append(atual)
            atual = []
    if atual:
        frases.append(atual)

    saida, fim_anterior = [], 0.0
    for fr in frases:
        inicios = [t[1] for t in fr if t[1] is not None]
        fins = [t[2] for t in fr if t[2] is not None]
        st = inicios[0] if inicios else max(fim_anterior, fr[0][3])
        en = fins[-1] if fins else fr[-1][4]
        st = max(st, fim_anterior)
        en = max(en, st + 0.3)
        saida.append((st, en, " ".join(t[0] for t in fr)))
        fim_anterior = en
    gravar_srt(srt, saida)
    return len(segs), len(saida)


def avisos_de_sobras(work: Path) -> list[str]:
    """Aviso (0 ou 1 linha) das menções do nome antigo que o plano deixou no
    áudio, com os tempos — lido do sobras_nome.json que o plan grava."""
    try:
        sobras = json.loads((Path(work) / "sobras_nome.json").read_text("utf-8"))
    except Exception:
        return []
    if not sobras:
        return []
    onde = ", ".join(fmt_time(float(x.get("t", 0))) for x in sobras[:10])
    return [f"ATENÇÃO: {len(sobras)} menção(ões) do nome ANTIGO continuam no áudio "
            f"(frase mantida com o áudio original): {onde}"
            + (" …" if len(sobras) > 10 else "")]


def _ler_relatorio_plano(work: Path) -> dict:
    """Resume o plan_report.md e os JSONs da etapa de plano."""
    out = {"segmentos": 0, "unidades": 0, "minutos": 0.0, "locutores": 1,
           "avisos": [], "trocas": [], "duracao": 0.0}
    try:
        units = json.loads((work / "units.json").read_text("utf-8"))
        out["unidades"] = len(units)
        out["minutos"] = sum(u["end"] - u["start"] for u in units) / 60.0
    except Exception:
        pass
    try:
        pre = json.loads((work / "preflight.json").read_text("utf-8"))
        out["locutores"] = len(pre.get("locutores", [])) or 1
        out["duracao"] = float(pre.get("formato", {}).get("duration", 0) or 0)
    except Exception:
        pass
    # menção do nome antigo que ficou para trás (frase mantida com o áudio
    # original): é o primeiro aviso, o usuário precisa ver antes de gerar
    for av in avisos_de_sobras(work):
        out["avisos"].append(av)
    try:
        texto = (work / "plan_report.md").read_text("utf-8")
    except Exception:
        return out
    m = re.search(r"segmentos alterados: \*\*(\d+)\*\*", texto)
    if m:
        out["segmentos"] = int(m.group(1))
    bloco = ""
    for linha in texto.splitlines():
        if linha.startswith("## "):
            bloco = linha[3:].strip().lower()
            continue
        if bloco.startswith("não cabe") and linha.startswith("- `u_"):
            m = re.search(r"\*\*(\d+) → (\d+) sílabas\*\*.*?em ([\d.]+)s", linha)
            if m:
                out["avisos"].append(
                    f"frase cresceu de {m.group(1)} para {m.group(2)} sílabas "
                    f"em {m.group(3)} s — pode sair apertada")
        elif bloco.startswith("trocas") and linha.startswith("- `"):
            out["trocas"].append([linha[3:].rstrip("` \\").rstrip("`"), ""])
        elif bloco.startswith("trocas") and linha.strip().startswith("→ `") \
                and out["trocas"]:
            out["trocas"][-1][1] = linha.strip()[3:].rstrip("`")
    return out


class VslRunner:
    """Roda as etapas da skill em subprocessos, numa thread própria.

    Callbacks (todos chamados fora da thread da interface; quem os recebe
    usa `after`): on_step(chave, estado, detalhe), on_log(linha),
    on_progress(fração ou None), on_done(resultado ou None, erro).
    """

    def __init__(self, env: VslEnv, work: Path, src: str, lang: str,
                 music: bool, swaps: dict, outdir: str, on_step, on_log,
                 on_progress, on_done):
        self.env, self.work, self.src = env, work, src
        self.lang, self.music, self.swaps, self.outdir = lang, music, swaps, outdir
        self.on_step, self.on_log = on_step, on_log
        self.on_progress, self.on_done = on_progress, on_done
        self.proc: subprocess.Popen | None = None
        self.cancelado = False
        self.resultado: dict = {}
        # palavras que o usuário ouviu no áudio e a conferência não reconhece
        self.ignorar: list[str] = []
        self.rodada = 0          # sobe a cada "Refazer só essas" (sementes novas)
        # acabamento de voz: troca a voz das frases regravadas no HeyGen
        self.voz_hg = False
        self.api = None
        self.nome = Path(src).stem
        self.aviso_voz = ""
        self.aviso_voz_sobra = ""
        self.retempo_units: list[str] = []   # frases para corrigir o tempo
        self.pular_textos: list[str] = []    # frases que não são faladas ali
        self.problemas: list = []
        self.parada: dict | None = None

    # -- controle ------------------------------------------------------------
    def start(self, fase: int):
        threading.Thread(target=self._run, args=(fase,), daemon=True).start()

    def cancelar(self):
        self.cancelado = True
        p = self.proc
        if p is not None:
            try:
                p.terminate()
            except Exception:
                pass

    # -- execução ------------------------------------------------------------
    def _vsl(self, *args) -> list[str]:
        return [self.env.python, str(self.env.scripts / "vsl.py"),
                *args]

    def _exec(self, cmd: list[str], chave: str, parse=None) -> str:
        if self.cancelado:
            raise JobCancelado()
        self.on_step(chave, "run", "")
        env = dict(os.environ, PATH=vsl_path(), PYTHONUNBUFFERED="1",
                   PYTHONWARNINGS="ignore", PYTHONIOENCODING="utf-8")
        # linha de comando resumida no log (o script inline do Demucs é longo)
        partes = [Path(c).name if os.sep in c else c for c in cmd]
        if "-c" in partes:
            partes = partes[:partes.index("-c") + 1] + ["(separar voz e fundo)"]
        self.on_log("$ " + " ".join(partes))
        self.proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", cwd=str(self.work), env=env,
            stdin=subprocess.DEVNULL, **opcoes_processo())
        saida: list[str] = []
        assert self.proc.stdout is not None
        for linha in self.proc.stdout:
            linha = linha.rstrip("\r\n")
            if not linha.strip():
                continue
            saida.append(linha)
            if len(saida) > 3000:
                del saida[:500]
            self.on_log(linha)
            if parse:
                try:
                    parse(linha)
                except Exception:
                    pass
        rc = self.proc.wait()
        self.proc = None
        if self.cancelado:
            raise JobCancelado()
        if rc != 0:
            self.on_step(chave, "fail", "")
            raise RuntimeError(self._resumo_erro(saida))
        self.on_step(chave, "ok", "")
        return "\n".join(saida)

    @staticmethod
    def _resumo_erro(saida: list[str]) -> str:
        uteis = [s.strip() for s in saida
                 if s.strip() and "Warning" not in s and "warn(" not in s
                 and not s.strip().startswith(("File \"", "Traceback", "^",
                                               "import ", "$ "))]
        return " · ".join(uteis[-3:])[:400] or "a etapa terminou com erro"

    def _run(self, fase: int):
        try:
            if fase == 1:
                self._analisar()
            elif fase == 3:
                self._replanejar()
            elif fase == 4:
                self._aceitar_e_terminar()
            elif fase == 5:
                self._corrigir_tempo()
                self._gerar()
            else:
                self._gerar()
            self.on_done(self.resultado, "")
        except JobCancelado:
            self.on_done(None, "cancelado")
        except ProblemasGeracao:
            self.on_done(None, "problemas")
        except Exception as exc:
            self.on_done(None, str(exc))

    # -- fase 1: analisar ---------------------------------------------------
    def _analisar(self):
        self.work.mkdir(parents=True, exist_ok=True)
        master = self.work / "master.wav"
        self._exec([FF.exe(), "-y", "-v", "error", "-i", self.src, "-vn",
                    "-c:a", "pcm_f32le", str(master)], "preparar")

        if self.music:
            script = ("import sys; sys.path.insert(0, %r); import backends; "
                      "backends.separate(%r, %r, %r)"
                      % (str(self.env.scripts), str(master),
                         str(self.work / "bg.wav"), str(self.work / "voice.wav")))
            self._exec([self.env.python, "-c", script], "separar")
        else:
            for nome in ("bg.wav", "voice.wav"):
                try:
                    (self.work / nome).unlink()
                except FileNotFoundError:
                    pass
            self.on_step("separar", "skip", "áudio só de voz")

        self._exec(self._vsl("transcribe", str(self.work), str(master),
                             "--lang", self.lang), "transcrever")
        self._exec(self._vsl("refine", str(self.work), "--lang", self.lang),
                   "refinar")
        try:
            antes, depois = refazer_frases(self.work / "transcript.srt",
                                           self.work / "words_all.json")
            self.on_log(f"  {antes} segmentos do transcritor -> {depois} frases "
                        "(cortadas pelos tempos por palavra)")
        except Exception as exc:
            self.on_log(f"  corte por palavra não deu ({exc}); juntando segmentos")
            antes, depois = mesclar_frases(self.work / "transcript.srt")
            self.on_log(f"  {antes} segmentos do transcritor -> {depois} frases inteiras")
        self._exec(self._vsl("preflight", str(self.work)), "locutores")
        self._planejar()

    def _planejar(self):
        (self.work / "swaps.json").write_text(
            json.dumps(self.swaps, indent=2, ensure_ascii=False), "utf-8")
        self._exec(self._vsl("plan", str(self.work), "--swaps",
                             str(self.work / "swaps.json")), "planejar")
        self.resultado = _ler_relatorio_plano(self.work)

    def _replanejar(self):
        """Só o plano de novo: a transcrição e os tempos já existem."""
        for chave, _nome in VSL_ETAPAS[:5]:
            self.on_step(chave, "ok", "")
        self._planejar()

    # -- fase 2: gerar --------------------------------------------------------
    def _gerar(self):
        total = [0]

        def progresso(linha: str):
            m = re.search(r"gerando (\d+) de (\d+) unidades", linha)
            if m:
                total[0] = int(m.group(1))
                self.on_progress(0.0)
            m = re.search(r"\[(\d+)/(\d+)\]", linha)
            if m:
                self.on_progress(int(m.group(1)) / max(1, int(m.group(2))))

        extra = ["--parar-cedo", "6"]
        if self.ignorar:
            extra += ["--ignorar", ",".join(self.ignorar)]
        if self.rodada:
            extra += ["--rodada", str(self.rodada)]
        try:
            self._exec(self._vsl("generate", str(self.work), "--tries", "4",
                                 "--lang", self.lang, *extra), "gerar", progresso)
        except RuntimeError as exc:
            m = re.search(r"(\d+) unidade\(s\) falharam", str(exc))
            if not m:
                raise
            n = int(m.group(1))
            raise RuntimeError(
                ("1 frase deu" if n == 1 else f"{n} frases deram") + " erro no motor de voz. "
                "As outras estão guardadas. Se já tentou de novo e repetiu, tentar outra vez "
                "não resolve: veja as linhas com FALHOU em Detalhes.") from None
        self.on_progress(None)
        self.problemas, self.parada = [], None
        try:
            self.parada = json.loads((self.work / "generate_parada.json").read_text("utf-8"))
        except Exception:
            self.parada = None
        problemas = self.work / "generate_problemas.json"
        if problemas.exists():
            try:
                self.problemas = json.loads(problemas.read_text("utf-8"))
            except Exception:
                self.problemas = []
        if self.parada or self.problemas:
            self.on_step("gerar", "fail", "")
            raise ProblemasGeracao()
        self._finalizar()

    def _corrigir_tempo(self):
        """Transcreve de novo só a vizinhança das frases com tempo impossível,
        acerta o início/fim delas e refaz o plano. Frase que não é falada ali
        (linha inventada pelo transcritor) fica com o áudio original."""
        for chave, _nome in VSL_ETAPAS[:3]:
            self.on_step(chave, "ok", "")
        self._exec(self._vsl("retempo", str(self.work), "--units",
                             ",".join(self.retempo_units), "--lang", self.lang), "refinar")
        try:
            res = json.loads((self.work / "retempo.json").read_text("utf-8"))
        except Exception:
            res = {}
        self.pular_textos = [str(t) for t in res.get("_textos") or []]
        for t in self.pular_textos:
            self.swaps.setdefault("line_overrides", {})[t] = t
        self.on_step("locutores", "ok", "")
        try:
            self._planejar()
        except RuntimeError as exc:
            if "Nenhuma troca aplicada" in str(exc):
                raise RuntimeError("depois de corrigir o tempo não sobrou nenhuma frase "
                                   "para trocar") from exc
            raise

    def _aceitar_e_terminar(self):
        """O usuário ouviu as frases reprovadas e aceitou como estão."""
        for chave, _nome in VSL_ETAPAS[:7]:
            self.on_step(chave, "ok", "")
        try:
            (self.work / "generate_problemas.json").unlink()
        except FileNotFoundError:
            pass
        self._finalizar()

    # -- acabamento de voz (opcional) -----------------------------------------
    def _acabamento_voz(self):
        gen = self.work / "gen"
        tem_hg = gen.exists() and any(gen.glob("*.wav.hg"))
        self.aviso_voz = ""
        self.aviso_voz_sobra = ""
        if not self.voz_hg:
            if tem_hg:      # o usuário voltou para "Local": desfaz a troca de voz
                self._exec(self._vsl("voz_desfazer", str(self.work)), "voz")
            else:
                self.on_step("voz", "skip", "voz local")
            return
        try:
            self._voz_heygen()
        except JobCancelado:
            raise
        except Exception as exc:
            # o áudio local já está pronto e conferido: falha aqui não derruba
            # a entrega, só fica sem o acabamento
            self.on_step("voz", "fail", "")
            motivo = erro_amigavel(str(exc))
            self.on_log(f"acabamento de voz não foi feito: {motivo}")
            self.aviso_voz = (f"O acabamento de voz no HeyGen não foi feito ({motivo}). "
                              "O áudio saiu com a voz do motor local.")

    def _voz_heygen(self):
        if self.api is None:
            raise RuntimeError("entre na sua conta HeyGen primeiro")
        self._exec(self._vsl("voz_prep", str(self.work)), "voz")
        self.on_step("voz", "run", "")
        pasta = self.work / "hg"
        plano = json.loads((pasta / "plano.json").read_text("utf-8"))
        lotes = plano.get("lotes") or []
        vp = pasta / "vozes.json"
        try:
            vozes = json.loads(vp.read_text("utf-8"))
        except Exception:
            vozes = {}
        # As vozes clonadas são só de trabalho: saem da conta HeyGen quando a
        # etapa termina — dando certo, dando erro ou cancelada. O vozes.json
        # existe para achar (e apagar) voz que sobrou de uma rodada interrompida.
        try:
            if lotes:
                self._voz_heygen_rodar(plano, lotes, vozes, vp)
            else:
                self.on_step("voz", "ok", "")
        finally:
            self._voz_heygen_apagar(vozes, vp)

    def _voz_heygen_apagar(self, vozes: dict, vp: Path):
        sobrou = {}
        for spk, vid in list(vozes.items()):
            try:
                self.api.delete_voice(vid)
                self.on_log(f"voz clonada “{spk}” apagada da conta HeyGen")
            except Exception as exc:
                msg = str(exc).lower()
                if "404" in msg or "not found" in msg:
                    continue            # já não existe
                sobrou[spk] = vid
                self.on_log(f"não consegui apagar a voz clonada “{spk}”: "
                            f"{erro_amigavel(str(exc))}")
        try:
            if sobrou:
                vp.write_text(json.dumps(sobrou), "utf-8")
            elif vp.exists():
                vp.unlink()
        except Exception:
            pass
        if sobrou:
            self.aviso_voz_sobra = (
                f"{len(sobrou)} voz(es) clonada(s) de trabalho não puderam ser apagadas da "
                "conta HeyGen (nome começa com “VSL ”). Apague na aba Voz ou no site.")

    def _voz_heygen_rodar(self, plano: dict, lotes: list, vozes: dict, vp: Path):
        """Clona cada locutor e troca a voz dos lotes de frases no HeyGen.

        Um locutor ou um lote que falha NÃO derruba os outros: antes, o erro
        no 4º lote jogava fora os 3 que já tinham voltado convertidos e o
        áudio inteiro saía com a voz local. Agora cada falha é tentada de
        novo, anotada, e o que deu certo é adotado; só as frases do que falhou
        ficam com a voz local."""
        falhas = []

        def anotar(oque: str, exc: Exception):
            motivo = erro_amigavel(str(exc))
            falhas.append(f"{oque}: {motivo}")
            self.on_log(f"HeyGen: {oque} falhou ({motivo}) — essas frases ficam com a voz local")
            try:
                registrar_erro_cru({"evento": "vsl: acabamento de voz no HeyGen", "oque": oque,
                                    "erro": str(exc)[:500]})
            except Exception:
                pass

        for v in plano.get("vozes") or []:
            spk = v["spk"]
            if not v.get("fonte"):
                continue
            try:
                vid = vozes.get(spk)
                if vid:
                    try:
                        if self.api.get_voice(vid)["status"] in ("failed", "deleted"):
                            vid = None
                    except Exception:
                        vid = None
                if not vid:
                    self.on_log(f"clonando a voz “{spk}” no HeyGen "
                                f"({v.get('segundos', 0):.0f} s de fala limpa)...")
                    asset = repetir(lambda: self.api.upload(v["fonte"]))
                    # uma chamada só: repetir um clone que "deu erro" pode criar duas vozes
                    vid = self.api.clone_voice(asset, f"VSL {self.nome[:34]} {spk}"[:60],
                                               self.lang, sem_ruido=False)
                    vozes[spk] = vid
                    vp.write_text(json.dumps(vozes), "utf-8")
                for _ in range(72):
                    if self.cancelado:
                        raise JobCancelado()
                    st = self.api.get_voice(vid)
                    if st["status"] in ("active", "complete", "completed", "ready"):
                        break
                    if st["status"] == "failed":
                        raise RuntimeError(f"o HeyGen recusou o clone da voz “{spk}”: "
                                           f"{st.get('motivo') or 'sem motivo informado'}")
                    time.sleep(5)
                else:
                    raise RuntimeError("o clone de voz demorou demais para ficar pronto")
            except JobCancelado:
                raise
            except Exception as exc:
                anotar(f"clone da voz “{spk}”", exc)
                ruim = vozes.pop(spk, None)
                if ruim:                     # não fica voz de trabalho quebrada na conta
                    try:
                        self.api.delete_voice(ruim)
                    except Exception:
                        pass
                try:
                    vp.write_text(json.dumps(vozes), "utf-8")
                except Exception:
                    pass
        feitos = 0
        for i, lote in enumerate(lotes, 1):
            if self.cancelado:
                raise JobCancelado()
            vid = vozes.get(lote["spk"])
            if not vid:
                continue
            dur = lote["amostras"] / lote["sr"]
            self.on_log(f"HeyGen trocando a voz do lote {i} de {len(lotes)} "
                        f"({dur:.0f} s de frases, voz “{lote['spk']}”)...")
            self.on_progress((i - 1) / len(lotes))
            destino = lote["arquivo"][:-4] + ".conv.wav"
            ok = False
            try:
                asset = repetir(lambda: self.api.upload(lote["arquivo"]))
                # a troca de voz é cobrada: uma chamada só por lote (um erro de
                # rede depois do pedido aceito repetido cobraria duas vezes)
                r = self.api.convert_speech(vid, asset, False)
                download(r["url"], destino)
                ok = True
            except JobCancelado:
                raise
            except Exception as exc:
                anotar(f"lote {i} (voz “{lote['spk']}”)", exc)
            feitos += ok
        self.on_progress(None)
        if not feitos and falhas:
            raise RuntimeError("nenhum lote voltou do HeyGen — " + "; ".join(falhas[:3]))
        self._exec(self._vsl("voz_adotar", str(self.work), "--lang", self.lang), "voz")
        if falhas:
            self.aviso_voz = (f"O HeyGen trocou a voz de {feitos} de {len(lotes)} lote(s). "
                              f"Ficaram com a voz local: {'; '.join(falhas[:4])}.")

    def _finalizar(self):
        self._acabamento_voz()
        splice = self._exec(self._vsl("splice", str(self.work), "--lang",
                                      self.lang), "emendar")
        m = re.search(r"(?:master preservado bit a bit|intacto bit a bit): "
                      r"([\d.]+)%", splice)
        self.resultado["preservado"] = float(m.group(1)) if m else 0.0

        verify = self._exec(self._vsl("verify", str(self.work), "--lang",
                                      self.lang), "conferir")
        m = re.search(r"similaridade: ([\d.]+)%", verify)
        self.resultado["similaridade"] = float(m.group(1)) if m else 0.0
        m = re.search(r"omissões: (\w+)", verify)
        self.resultado["omissoes"] = (0 if not m or m.group(1) == "nenhuma"
                                      else int(m.group(1)))
        alertas = []
        # conferência frase a frase: é a que vale (a nota do arquivo inteiro
        # muda de uma leitura para outra e aponta "omissão" onde nada mudou)
        m = re.search(r"frases conferidas uma a uma: (\d+) de (\d+)", verify)
        if m:
            self.resultado["conferidas"] = (int(m.group(1)), int(m.group(2)))
            if int(m.group(1)) < int(m.group(2)):
                alertas.append(f"{int(m.group(2)) - int(m.group(1))} frase(s) trocada(s) não "
                               "conferiram palavra por palavra — ouça os pontos do relatório")
        m = re.search(r"FRASE DOBRADA em (\d+)", verify)
        if m:
            alertas.append(f"{m.group(1)} trecho(s) podem ter frase repetida "
                           "na emenda — ouça esses pontos")
        m = re.search(r"VOZ SUSPEITA em (\d+)", verify)
        if m:
            alertas.append(f"{m.group(1)} trecho(s) com voz um pouco diferente "
                           "da original — ouça esses pontos")
        if self.aviso_voz_sobra:
            alertas.insert(0, self.aviso_voz_sobra)
        if self.aviso_voz:
            alertas.insert(0, self.aviso_voz)
        for av in avisos_de_sobras(self.work):
            alertas.insert(0, av)
        try:
            rv = json.loads((self.work / "hg" / "resultado.json").read_text("utf-8"))
            if self.voz_hg and not self.aviso_voz:
                self.resultado["voz_hg"] = (int(rv.get("convertidas", 0)),
                                            len(rv.get("mantidas") or []))
        except Exception:
            pass
        self.resultado["alertas"] = alertas

        self._exec(self._vsl("srt", str(self.work)), "legendas")

        # arquivos finais na pasta de saída, com o nome do original
        stem = Path(self.src).stem
        destino = Path(self.outdir)
        destino.mkdir(parents=True, exist_ok=True)
        pares = (("saida.wav", f"{stem}_novo.wav"),
                 ("legendas.srt", f"{stem}_novo.srt"),
                 ("script_final.txt", f"{stem}_roteiro.txt"),
                 ("verify_report.md", f"{stem}_relatorio.md"))
        finais = {}
        for origem, nome in pares:
            src = self.work / origem
            if src.exists():
                shutil.copyfile(src, destino / nome)
                finais[origem] = str(destino / nome)
        if "saida.wav" not in finais:
            raise RuntimeError("a emenda terminou sem gerar o saida.wav")
        self.resultado["arquivos"] = finais
        self.resultado["saida"] = finais["saida.wav"]


# Separadores de voz. O Demucs é o da skill (htdemucs). O Mel-Band Roformer
# (modelo de vocais do Kim, ~900 MB) separa bem mais limpo em fala com música e
# efeito por cima; roda pelo pacote audio-separator, instalado no mesmo
# ambiente Python da skill (setup.sh/setup.ps1 já o incluem; se faltar, o app
# instala na hora). A primeira separação baixa o modelo para a pasta de modelos.
SEP_MODELOS = ["Demucs", "Mel-Band Roformer"]
SEP_API = {"Demucs": "demucs", "Mel-Band Roformer": "roformer"}
SEP_DESC = {
    "Demucs": "Separador clássico (htdemucs). Rápido e sempre disponível; deixa "
              "um pouco de música e reverb na voz quando o fundo é alto.",
    "Mel-Band Roformer": "Modelo de vocais mais preciso, treinado por banda de "
                         "frequência: a voz sai bem mais isolada, com menos música "
                         "e efeito vazando. Modelo de 900 MB, baixado na primeira "
                         "vez; uns 40 s por 2 minutos de áudio.",
}
ROFORMER_CKPT = "vocals_mel_band_roformer.ckpt"


def roformer_model_dir() -> Path:
    """Pasta do modelo: a primeira que já tem o arquivo; senão a do app."""
    candidatos = [CFG_DIR / "modelos",
                  Path.home() / "Documents" / "ClaudeCode" / "VocalSep" / "models",
                  Path("/tmp/audio-separator-models")]
    for c in candidatos:
        arq = c / ROFORMER_CKPT
        try:
            # o .app aberto pelo Finder não tem acesso a Documentos (proteção
            # de privacidade do macOS): só vale a pasta que dá para LER
            if arq.exists():
                with open(arq, "rb") as f:
                    f.read(1)
                return c
        except OSError:
            continue
    return candidatos[0]


def exe_do_ambiente(python: str, nome: str) -> str:
    """Executável instalado ao lado do Python do ambiente (ou vazio)."""
    pasta = Path(python).parent
    for cand in (pasta / f"{nome}.exe", pasta / nome):
        if cand.exists():
            return str(cand)
    return ""


def cmd_instalar_pacote(python: str, *pacotes: str) -> list:
    """O ambiente da skill é criado pelo uv e pode não ter pip."""
    uv = shutil.which("uv")
    if uv:
        return [uv, "pip", "install", "-q", "--python", python, *pacotes]
    return [python, "-m", "pip", "install", "-q", *pacotes]


class DemucsRunner:
    """Separa voz e fundo (música + efeitos) de um ou mais arquivos, com o
    Demucs da skill ou com o Mel-Band Roformer. Roda numa thread; callbacks
    on_status(texto), on_log(linha), on_done(lista de saídas, erro)."""

    def __init__(self, env: VslEnv, arquivos: list, outdir: str, formato: str,
                 on_status, on_log, on_done, modelo: str = "demucs"):
        self.env, self.arquivos, self.outdir = env, list(arquivos), outdir
        self.formato = formato          # "wav" ou "mp3"
        self.modelo = modelo            # "demucs" ou "roformer"
        self.on_status, self.on_log, self.on_done = on_status, on_log, on_done
        self.proc: subprocess.Popen | None = None
        self.cancelado = False

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def cancelar(self):
        self.cancelado = True
        if self.proc is not None:
            try:
                self.proc.terminate()
            except Exception:
                pass

    def _exec(self, cmd: list[str]):
        """Roda e repassa a saída linha a linha — inclusive as barras de
        progresso do Demucs, que terminam em \\r e não em \\n."""
        if self.cancelado:
            raise JobCancelado()
        env = dict(os.environ, PATH=vsl_path(), PYTHONUNBUFFERED="1",
                   PYTHONWARNINGS="ignore", PYTHONIOENCODING="utf-8")
        self.proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, env=env, **opcoes_processo())
        assert self.proc.stdout is not None
        buf, ultimas = b"", []
        while True:
            ch = self.proc.stdout.read(1)
            if not ch:
                break
            if ch in (b"\r", b"\n"):
                linha = buf.decode("utf-8", "replace").strip()
                buf = b""
                if linha:
                    ultimas.append(linha)
                    del ultimas[:-40]
                    self.on_log(linha)
                continue
            buf += ch
        rc = self.proc.wait()
        self.proc = None
        if self.cancelado:
            raise JobCancelado()
        if rc != 0:
            raise RuntimeError(VslRunner._resumo_erro(ultimas))

    def _run(self):
        saidas = []
        try:
            for i, src in enumerate(self.arquivos, 1):
                nome = Path(src).stem
                rot = f"({i}/{len(self.arquivos)}) {Path(src).name}"
                tmp = Path(tempfile.mkdtemp(prefix="d1_demucs_"))
                master = tmp / "master.wav"
                self.on_status(f"{rot}: preparando o áudio...")
                self._exec([FF.exe(), "-y", "-v", "error", "-i", src, "-vn",
                            "-c:a", "pcm_f32le", str(master)])
                if self.modelo == "roformer":
                    self._roformer(rot, master, tmp)
                else:
                    self.on_status(f"{rot}: separando voz e fundo (Demucs)...")
                    script = ("import sys; sys.path.insert(0, %r); import backends; "
                              "backends.separate(%r, %r, %r, progress=True)"
                              % (str(self.env.scripts), str(master),
                                 str(tmp / "fundo.wav"), str(tmp / "voz.wav")))
                    self._exec([self.env.python, "-c", script])
                self.on_status(f"{rot}: gravando os arquivos...")
                destino = Path(self.outdir)
                destino.mkdir(parents=True, exist_ok=True)
                for stem, rotulo in (("voz", "voz"), ("fundo", "fundo")):
                    if self.formato == "mp3":
                        out = destino / f"{nome}_{rotulo}.mp3"
                        self._exec([FF.exe(), "-y", "-v", "error",
                                    "-i", str(tmp / f"{stem}.wav"),
                                    "-c:a", "libmp3lame", "-b:a", "320k", str(out)])
                    else:
                        out = destino / f"{nome}_{rotulo}.wav"
                        self._exec([FF.exe(), "-y", "-v", "error",
                                    "-i", str(tmp / f"{stem}.wav"),
                                    "-c:a", "pcm_s24le", str(out)])
                    saidas.append(str(out))
                shutil.rmtree(tmp, ignore_errors=True)
            self.on_done(saidas, "")
        except JobCancelado:
            self.on_done(saidas, "cancelado")
        except Exception as exc:
            self.on_done(saidas, str(exc))

    def _roformer(self, rot: str, master: Path, tmp: Path):
        """Mel-Band Roformer pelo audio-separator; deixa voz.wav e fundo.wav
        em `tmp`, como o Demucs."""
        tem = subprocess.run([self.env.python, "-c",
                              "import audioread, audio_separator.separator"],
                             capture_output=True, **opcoes_processo()).returncode == 0
        if not tem:
            self.on_status(f"{rot}: instalando o separador Roformer (só na "
                           "primeira vez)...")
            # audioread: o audio-separator importa, mas o resolvedor não puxava
            self._exec(cmd_instalar_pacote(self.env.python, "audio-separator",
                                           "audioread"))
            tem = subprocess.run([self.env.python, "-c",
                                  "import audioread, audio_separator.separator"],
                                 capture_output=True, **opcoes_processo()).returncode == 0
            if not tem:
                raise RuntimeError("o audio-separator não ficou disponível; abra a "
                                   "aba VSL e clique em Instalar ambiente")
        pasta_modelo = roformer_model_dir()
        pasta_modelo.mkdir(parents=True, exist_ok=True)
        if not (pasta_modelo / ROFORMER_CKPT).exists():
            self.on_status(f"{rot}: baixando o modelo Roformer (900 MB, só na "
                           "primeira vez)...")
        else:
            self.on_status(f"{rot}: separando voz e fundo (Mel-Band Roformer)...")
        # o modelo é estéreo a 44,1 kHz: entrega nesse formato para não
        # depender da conversão interna do pacote
        entrada = tmp / "entrada.wav"
        self._exec([FF.exe(), "-y", "-v", "error", "-i", str(master), "-ac", "2",
                    "-ar", "44100", "-c:a", "pcm_f32le", str(entrada)])
        sep = tmp / "sep"
        # Pela API Python, terminando com os._exit(0): o processo da linha de
        # comando separava tudo e ESTOURAVA ao fechar ("recursive_mutex lock
        # failed", torch + MPS no encerramento do interpretador), e o app
        # tratava como falha mesmo com os arquivos prontos.
        script = (
            "import os, logging\n"
            "from audio_separator.separator import Separator\n"
            "s = Separator(model_file_dir=%r, output_dir=%r, output_format='WAV',"
            " log_level=logging.WARNING)\n"
            "s.load_model(model_filename=%r)\n"
            "print(s.separate(%r, custom_output_names={'Vocals': 'voz',"
            " 'Other': 'fundo', 'Instrumental': 'fundo'}), flush=True)\n"
            "os._exit(0)\n"
            % (str(pasta_modelo), str(sep), ROFORMER_CKPT, str(entrada)))
        self._exec([self.env.python, "-c", script])
        wavs = sorted(sep.glob("*.wav"))
        voz = next((w for w in wavs if "voz" in w.name.lower()
                    or "vocals" in w.name.lower()), None)
        fundo = next((w for w in wavs if w != voz), None)
        if voz is None or fundo is None:
            raise RuntimeError("o Roformer não devolveu as duas faixas: "
                               + ", ".join(w.name for w in wavs))
        shutil.move(str(voz), str(tmp / "voz.wav"))
        shutil.move(str(fundo), str(tmp / "fundo.wav"))


# ----------------------------------------------------------------------------
# Legenda — transcrição por palavra e montagem de legendas (local)
# ----------------------------------------------------------------------------

# Script executado com o Python da skill: whisper.cpp (Mac) ou faster-whisper
# (Windows) com tempo por palavra. Fica aqui dentro para o app não depender de
# um arquivo a mais no pacote.
LEGENDA_ASR_PY = r'''
import json, os, re, shutil, subprocess, sys
wav16, lang, saida = sys.argv[1], sys.argv[2], sys.argv[3]
MODEL = os.path.expanduser("~/.cache/whisper-models/ggml-large-v3-turbo.bin")

def s2f(t):
    h, m, s = t.strip().replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)

def parse_word_srt(text):
    out, cur, buf, seen = [], None, [], False
    def flush():
        if cur and buf:
            w = " ".join(buf).strip()
            if w: out.append([w, cur[0], cur[1]])
    for line in text.split("\n"):
        t = line.strip()
        if not t:
            seen = False; continue
        if " --> " in line:
            flush(); cur = None; buf = []
            try:
                a, b = line.split(" --> "); cur = (s2f(a), s2f(b)); seen = True
            except Exception:
                seen = False
            continue
        if seen: buf.append(t)
    flush()
    return out

words = []
if shutil.which("whisper-cli") and os.path.exists(MODEL):
    pref = saida + ".w"
    cmd = ["whisper-cli", "-m", MODEL, "-f", wav16, "-l", lang, "-osrt", "-of", pref,
           "-ml", "1", "-sow", "--dtw", "large.v3.turbo", "-bs", "5", "-bo", "5"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if not os.path.exists(pref + ".srt"):
        sys.exit("whisper-cli falhou: " + (r.stderr or "")[-600:])
    words = parse_word_srt(open(pref + ".srt", encoding="utf-8").read())
    os.remove(pref + ".srt")
else:
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        sys.exit("Nenhum transcritor disponivel: instale o ambiente local (whisper-cli ou faster-whisper).")
    # CTranslate2 (motor do faster-whisper) só usa placa NVIDIA. Não perguntar
    # ao torch: com AMD (ROCm) ele diz que tem "cuda" e a transcrição quebrava.
    dev, ct = "cpu", "int8"
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0: dev, ct = "cuda", "float16"
    except Exception:
        pass
    print(f"faster-whisper large-v3 em {dev}", flush=True)
    m = WhisperModel("large-v3", device=dev, compute_type=ct)
    segs, _ = m.transcribe(wav16, language=None if lang == "auto" else lang,
                           beam_size=5, vad_filter=False, word_timestamps=True)
    for sg in segs:
        for w in (sg.words or []):
            if w.word.strip(): words.append([w.word.strip(), float(w.start), float(w.end)])
json.dump(words, open(saida, "w", encoding="utf-8"), ensure_ascii=False)
print(f"{len(words)} palavras", flush=True)
'''

LAYOUTS = ["Uma linha", "Duas linhas", "Uma palavra"]
_PONT = ".,;:!?¡¿…\"“”«»"


def _norm_tok(s: str) -> str:
    return re.sub(r"[^\w']", "", s.lower())


def alinhar_texto_a_palavras(texto: str, words: list) -> list:
    """Casa o texto (corrigido pelo usuário) com os tempos por palavra.

    Palavras iguais herdam o tempo exato. Trechos trocados ou inseridos
    recebem o tempo do trecho original correspondente dividido por igual;
    inserção sem par fica entre as vizinhas. Devolve [(palavra, t0, t1)].
    """
    import difflib
    novos = texto.split()
    if not novos:
        return []
    if not words:
        return [(w, 0.0, 0.0) for w in novos]
    a = [_norm_tok(w) for w in novos]
    b = [_norm_tok(w[0]) for w in words]
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    out: list = [None] * len(novos)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                out[i1 + k] = (novos[i1 + k], float(words[j1 + k][1]),
                               float(words[j1 + k][2]))
        elif tag == "replace" and j2 > j1:
            t0, t1 = float(words[j1][1]), float(words[j2 - 1][2])
            n = i2 - i1
            passo = (t1 - t0) / max(1, n)
            for k in range(n):
                out[i1 + k] = (novos[i1 + k], t0 + passo * k, t0 + passo * (k + 1))
        # "insert" (sem par no áudio) e "delete" ficam para o passo seguinte
    # inserções: reparte o intervalo entre a palavra anterior e a seguinte
    i = 0
    while i < len(out):
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < len(out) and out[j] is None:
            j += 1
        t0 = out[i - 1][2] if i > 0 else (out[j][1] if j < len(out) else 0.0)
        t1 = out[j][1] if j < len(out) else (t0 + 0.4 * (j - i))
        if t1 <= t0:
            t1 = t0 + 0.25 * (j - i)
        passo = (t1 - t0) / (j - i)
        for k in range(i, j):
            out[k] = (novos[k], t0 + passo * (k - i), t0 + passo * (k - i + 1))
        i = j
    return out


def sanear_tempos(palavras: list, piso: float = 0.06) -> list:
    """Conserta os tempos que o transcritor devolve grudados.

    O whisper-cli marca de vez em quando várias palavras seguidas no mesmo
    instante (início igual ao fim, por exemplo três palavras em 18,40 s).
    Numa legenda palavra por palavra isso virava blocos sobrepostos com o
    mesmo tempo, que o editor descarta ou empilha. Aqui cada trecho grudado
    é espalhado por igual até a próxima palavra com tempo próprio, e nenhuma
    palavra começa antes do fim da anterior. Os tempos bons não mudam.
    """
    out = [[w, float(a), float(b)] for w, a, b in palavras]
    n = len(out)
    fim_ant = None
    for x in out:
        if fim_ant is not None and x[1] < fim_ant:
            x[1] = fim_ant
        if x[2] < x[1]:
            x[2] = x[1]
        fim_ant = x[2]
    i = 0
    while i < n:
        if out[i][2] - out[i][1] >= piso:
            i += 1
            continue
        j = i
        while j < n and out[j][2] - out[j][1] < piso:
            j += 1
        ini = out[i][1]
        fim = out[j][1] if j < n else max(out[j - 1][2], ini)
        precisa = piso * (j - i)
        if fim - ini < precisa:
            # sem espaço até a próxima: empurra só o começo dela
            fim = ini + precisa
            if j < n:
                out[j][1] = fim
                out[j][2] = max(out[j][2], fim + piso)
        passo = (fim - ini) / (j - i)
        for k in range(i, j):
            out[k][1] = ini + passo * (k - i)
            out[k][2] = ini + passo * (k - i + 1)
        i = j
    # o empurrão numa palavra pode invadir a seguinte: propaga até assentar
    for _ in range(3):
        mexeu = False
        fim_ant = None
        for x in out:
            if fim_ant is not None and x[1] < fim_ant - 1e-9:
                x[1] = fim_ant
                mexeu = True
            if x[2] < x[1] + piso - 1e-9:
                x[2] = x[1] + piso
                mexeu = True
            fim_ant = x[2]
        if not mexeu:
            break
    return [(w, round(a, 3), round(b, 3)) for w, a, b in out]


def montar_legendas(palavras: list, layout: str, max_chars: int, min_dur: float,
                    gap: float, sem_pontuacao: bool,
                    duracao_total: float = 0.0) -> list:
    """Agrupa palavras com tempo em blocos de legenda, no espírito do painel
    de legendas do Premiere. Devolve [(início, fim, texto)].

    - Uma linha / Duas linhas: enche até `max_chars` por linha, quebra em fim
      de frase (. ? !) e em pausas maiores que 1 s.
    - Uma palavra: um bloco por palavra (limite de caracteres e duração
      mínima não se aplicam).
    - `min_dur`: bloco curto é esticado (ou fundido com o seguinte se cabe).
    - `gap` (segundos) = 0: cada bloco vai até o começo do próximo (sem buraco).
    """
    gap = max(0.0, float(gap))
    if not palavras:
        return []
    palavras = sanear_tempos(palavras)
    limpar = (lambda w: w.strip(_PONT)) if sem_pontuacao else (lambda w: w)
    max_linhas = 1 if layout == LAYOUTS[0] else 2
    blocos = []          # [t0, t1, [linhas]]
    if layout == LAYOUTS[2]:
        for w, t0, t1 in palavras:
            tx = limpar(w)
            if tx:
                blocos.append([t0, t1, [tx]])
    else:
        linhas, linha, t_ini, t_fim = [], [], None, None
        anterior_fim = None

        def fecha():
            nonlocal linhas, linha, t_ini, t_fim
            if linha:
                linhas.append(" ".join(linha))
                linha = []
            if linhas:
                blocos.append([t_ini, t_fim, linhas])
            linhas, t_ini, t_fim = [], None, None

        for w, t0, t1 in palavras:
            tx = limpar(w)
            if not tx:
                continue
            pausa = anterior_fim is not None and t0 - anterior_fim > 1.0
            if pausa and (linha or linhas):
                fecha()
            comp = len(" ".join(linha + [tx]))
            if linha and comp > max_chars:
                linhas.append(" ".join(linha))
                linha = []
                if len(linhas) >= max_linhas:
                    blocos.append([t_ini, t_fim, linhas])
                    linhas, t_ini, t_fim = [], None, None
            if t_ini is None:
                t_ini = t0
            linha.append(tx)
            t_fim = t1
            anterior_fim = t1
            if w.rstrip("\"”')").endswith((".", "?", "!", "…")):
                fecha()
        fecha()

    # duas linhas: equilibra o corte quando o bloco tem uma linha só e é longo
    if max_linhas == 2:
        for b in blocos:
            if len(b[2]) == 1 and len(b[2][0]) > max_chars * 0.6:
                ws = b[2][0].split()
                if len(ws) >= 4:
                    alvo = len(b[2][0]) / 2
                    melhor, dist = 1, 10 ** 9
                    for k in range(1, len(ws)):
                        d = abs(len(" ".join(ws[:k])) - alvo)
                        if d < dist:
                            melhor, dist = k, d
                    b[2] = [" ".join(ws[:melhor]), " ".join(ws[melhor:])]

    # duração mínima: funde com o seguinte quando cabe, senão estica
    if layout == LAYOUTS[2]:
        min_dur = 0.0
    i = 0
    while i < len(blocos):
        b = blocos[i]
        if b[1] - b[0] < min_dur and i + 1 < len(blocos):
            prox = blocos[i + 1]
            junto = b[2] + prox[2]
            cabe = (len(junto) <= max_linhas and layout != LAYOUTS[2]
                    and all(len(l) <= max_chars for l in junto))
            if cabe:
                blocos[i] = [b[0], prox[1], junto]
                del blocos[i + 1]
                continue
        i += 1

    # palavra por palavra pode durar bem menos que 0,2 s ("a", "de", "e")
    piso = 0.05 if layout == LAYOUTS[2] else 0.2
    saida = []
    fim_ant = None
    for k, (t0, t1, linhas) in enumerate(blocos):
        if fim_ant is not None and t0 < fim_ant:
            t0 = fim_ant            # nunca começa antes do fim do anterior
        fim = max(t1, t0 + min_dur)
        if k + 1 < len(blocos):
            # vai até o começo do próximo (menos o gap, se houver): nunca
            # sobra buraco nem sobreposição entre dois blocos
            prox0 = blocos[k + 1][0]
            if prox0 < t0 + piso:
                prox0 = t0 + piso
                blocos[k + 1][0] = prox0
            fim = min(max(t0 + piso, prox0 - gap), prox0)
        elif duracao_total > 0:
            fim = max(fim, min(duracao_total, t0 + min_dur))
        fim = max(fim, t0 + piso)
        saida.append((round(t0, 3), round(fim, 3), "\n".join(linhas)))
        fim_ant = fim
    return saida


def srt_de_blocos(blocos: list) -> str:
    def fmt(t):
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    return "".join(f"{i}\n{fmt(a)} --> {fmt(b)}\n{tx}\n\n"
                   for i, (a, b, tx) in enumerate(blocos, 1))


def blocos_de_srt(texto: str) -> list:
    """Lê o SRT editado na tela; tolera índice faltando e espaços a mais."""
    def seg(t):
        h, m, s = t.strip().replace(",", ".").split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    out = []
    for bloco in re.split(r"\n\s*\n", texto.strip()):
        linhas = [l.rstrip() for l in bloco.split("\n") if l.strip()]
        idx = next((i for i, l in enumerate(linhas) if " --> " in l), -1)
        if idx < 0 or idx + 1 > len(linhas):
            continue
        try:
            a, b = linhas[idx].split(" --> ")
            t0, t1 = seg(a), seg(b)
        except Exception:
            continue
        tx = "\n".join(linhas[idx + 1:]).strip()
        if tx:
            # 0,05 s é o piso da legenda palavra por palavra; forçar 0,2 s
            # aqui esticava blocos curtos por cima do seguinte ao salvar
            out.append((t0, max(t1, t0 + 0.05), tx))
    return out


def sem_sobreposicao(blocos: list) -> list:
    """Ordena e garante que nenhum bloco invade o seguinte (SRT editado à mão)."""
    blocos = sorted(blocos, key=lambda b: b[0])
    out = []
    for k, (t0, t1, tx) in enumerate(blocos):
        if k + 1 < len(blocos):
            prox0 = blocos[k + 1][0]
            if prox0 > t0:
                t1 = min(t1, prox0)
        out.append((t0, max(t1, t0 + 0.05), tx))
    return out


class LegendaRunner:
    """Transcreve um arquivo com tempo por palavra, numa thread.
    on_status(texto), on_log(linha), on_done(palavras, duração, erro)."""

    def __init__(self, env: VslEnv, src: str, lang: str, on_status, on_log, on_done):
        self.env, self.src, self.lang = env, src, lang
        self.on_status, self.on_log, self.on_done = on_status, on_log, on_done
        self.proc: subprocess.Popen | None = None
        self.cancelado = False

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def cancelar(self):
        self.cancelado = True
        if self.proc is not None:
            try:
                self.proc.terminate()
            except Exception:
                pass

    def _exec(self, cmd: list[str]) -> list[str]:
        if self.cancelado:
            raise JobCancelado()
        env = dict(os.environ, PATH=vsl_path(), PYTHONUNBUFFERED="1",
                   PYTHONWARNINGS="ignore", PYTHONIOENCODING="utf-8")
        self.proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, env=env,
            **opcoes_processo())
        saida = []
        assert self.proc.stdout is not None
        for linha in self.proc.stdout:
            linha = linha.rstrip("\r\n")
            if linha.strip():
                saida.append(linha)
                del saida[:-60]
                self.on_log(linha)
        rc = self.proc.wait()
        self.proc = None
        if self.cancelado:
            raise JobCancelado()
        if rc != 0:
            raise RuntimeError(VslRunner._resumo_erro(saida))
        return saida

    def _run(self):
        tmp = Path(tempfile.mkdtemp(prefix="d1_legenda_"))
        try:
            self.on_status("Preparando o áudio...")
            wav16 = tmp / "audio16.wav"
            self._exec([FF.exe(), "-y", "-v", "error", "-i", self.src, "-vn",
                        "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav16)])
            duracao = FF.duration(str(wav16))
            script = tmp / "asr.py"
            script.write_text(LEGENDA_ASR_PY, "utf-8")
            self.on_status("Transcrevendo com tempo por palavra (modelo large-v3)...")
            saida = tmp / "palavras.json"
            self._exec([self.env.python, str(script), str(wav16), self.lang, str(saida)])
            palavras = json.loads(saida.read_text("utf-8"))
            self.on_done([(str(w), float(a), float(b)) for w, a, b in palavras],
                         duracao, "")
        except JobCancelado:
            self.on_done([], 0.0, "cancelado")
        except Exception as exc:
            self.on_done([], 0.0, str(exc))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------------------------
# Job
# ----------------------------------------------------------------------------

# ----------------------------------------------------------------------------
# Troca de potes no vídeo da VSL (Higgsfield + parte local potes.py da skill)
# ----------------------------------------------------------------------------
# O pote antigo some em 3 passos pagos no Higgsfield, por grupo de planos
# iguais: (1) uma imagem do quadro com o pote novo e SEM a legenda gravada
# (GPT Image 2), (2) um vídeo a partir dessa imagem (Kling 3.0, Seedance ou
# Hailuo, conforme a cena), (3) a montagem local por cima do original, com as
# legendas refeitas no estilo da original. Nada é gerado sem o clique da
# pessoa, e cada etapa mostra o custo antes.

HF_IMG_MODELO = "gpt_image_2"
HF_IMG_MODELO_RESERVA = "gpt_image_2_6"
# preset "IN THE DARK" que o Higgsfield às vezes empurra no vídeo e trava o envio
HF_PRESET_RECUSADO = "24bae836-2c4a-48e0-89b6-49fcc0b21612"

PROMPT_TROCA_POTE = (
    "Edit the FIRST image (the scene). Replace every package of the old "
    "product (each container or box that carries the old {antigo}label) with "
    "the exact product from the SECOND image{desc}. Copy the label artwork, "
    "text, colors, cap and container proportions from the second image "
    "faithfully, with no misspellings. No trace of the old {antigo}label may "
    "remain. GEOMETRY IS LOCKED: each new product sits exactly where the old "
    "one is, with the same height and width on screen, same angle and same "
    "count. If the old product is small or far away, the new one is just as "
    "small: never enlarge it, move it or bring it forward to make the label "
    "readable. Objects that are not the product (honey jars, glasses, lids, "
    "papers, furniture) are not replaced: do not add, remove, move or resize "
    "them. Also remove the burned-in video subtitle (the large caption words "
    "laid over the picture by the editor) and fill that area with the natural "
    "continuation of the background. Text that physically exists in the scene "
    "is NOT a subtitle and stays: signatures, handwriting, documents, "
    "certificates, signs. Keep everything else identical to the first image: "
    "same composition, camera angle and framing, same background, props, "
    "people, hands, lighting, reflections and shadows. Any person's face, "
    "expression, clothes and hand pose stay exactly the same. "
    "Any on-screen graphic, phone or screen mockup keeps its layout, but the "
    "product artwork inside it changes and EVERY place where the old product "
    "name is written (phone or computer screen, chat, website, box, sign, "
    "paper) must show the new product name{novo} instead, in the same font, "
    "size, color and position, spelled exactly.{textos}{lettering}{nota} "
    "Photorealistic, vertical 9:16.")

SUFIXO_VIDEO = (" The bottle(s) stay completely rigid: no wobble, no "
                "deformation, no morphing; label artwork and text stay sharp and "
                "identical to the image. Nothing appears or disappears. No text "
                "overlays. Photorealistic, real-time speed (1x), vertical 9:16.")

# Kling 4.0 em 720p é o padrão (pedido do usuário): 11,25 créditos por 5 s,
# clipes de 3 a 30 s. 1080p custa 16,25 por 5 s.
HF_VID_MODELO = "kling4_0"
HF_VID_PARAMS = {"mode": "image-to-video", "resolution": "720p"}
# tipo de cena lido pelo modelo local (visao.py) -> predefinição de vídeo
TIPO_PARA_CENA = {
    "pessoa_falando": "Pessoa falando com o pote",
    "mao_segurando": "Mão segurando o pote",
    "produto_parado": "Produto parado",
    "celular_tela": "Celular / tela",
    "pessoas_geral": "Cena com pessoas (geral)",
    "esteira_fabrica": "Esteira de fábrica",
}

# (nome na tela, modelo, parâmetros, prompt) — o que funcionou nas VSLs de pote.
# O prompt diz o que as PESSOAS e o PRODUTO fazem; a frase da câmera entra
# depois (camera_do_original): é a câmera MEDIDA na cena original, e só na
# falta dela a frase padrão de CAMERA_CENA.
CENAS_VIDEO = {
    "Pessoa falando com o pote": (
        HF_VID_MODELO, dict(HF_VID_PARAMS),
        "The person keeps the same pose and position and talks naturally to the "
        "camera at normal real-time speed (1x, not slow motion): small head "
        "movements, blinking, natural lip movement, relaxed breathing. The hand "
        "holding the product stays steady at the same height, label facing the "
        "camera the whole time, fingers never slide over the label. The person "
        "never looks down at, lifts, turns, shakes, opens or puts down the "
        "product, and no other hand or object enters the frame."),
    "Mão segurando o pote": (
        HF_VID_MODELO, dict(HF_VID_PARAMS),
        "Very subtle motion only: the hand has a tiny natural breathing sway and "
        "keeps exactly the same grip from the first to the last frame. The "
        "product stays upright with its label facing the camera: it is never "
        "turned, tilted, shaken, opened or put down, and no second hand enters "
        "the frame. Everything in the background stays where it is."),
    "Produto parado": (
        HF_VID_MODELO, dict(HF_VID_PARAMS),
        "Product shot. Every product stands perfectly still exactly where it "
        "is: none of them slides, rotates, tilts, falls or changes count. Only "
        "light, reflections and soft background elements may shimmer very "
        "gently."),
    "Celular / tela": (
        HF_VID_MODELO, dict(HF_VID_PARAMS),
        "The phone or screen is held steady with a tiny natural hand sway. The "
        "screen content stays completely static and sharp: no scrolling, no "
        "animation, no floating icons, no emojis, no new text."),
    "Cena com pessoas (geral)": (
        HF_VID_MODELO, dict(HF_VID_PARAMS),
        "Natural subtle real-time motion of the people in the scene (breathing, "
        "blinking, small head and hand movements), same positions and poses. "
        "Nobody picks up, opens, turns or moves the products, nobody walks in "
        "or out of the frame."),
    "Esteira de fábrica": (
        "seedance_2_5", {"mode": "omni_reference", "resolution": "1080p",
                         "generate_audio": False},
        "Static camera on a tripod, no zoom. A factory conveyor belt carries the "
        "bottles at ONE constant slow linear speed in ONE direction for the "
        "entire clip. The bottles are fixed to the belt and move together with "
        "it as a rigid group, always upright, never tilting, wobbling, rotating "
        "or sliding on their own. Bottles leave the frame at the edge naturally "
        "and identical ones enter from the far end. No people or hands touch "
        "anything."),
    "Zoom lento (potes se mexem no Kling)": (
        "minimax_hailuo", {"variant": "minimax-2.3", "resolution": "1080"},
        "Everything stays perfectly still. Very slow gentle camera push-in of "
        "about 5%."),
}
# câmera quando a cena original não pôde ser medida (None = o prompt da cena
# já diz a câmera e ela não muda)
CAMERA_CENA = {
    "Pessoa falando com o pote": "Camera static.",
    "Mão segurando o pote": "Camera locked off.",
    "Produto parado": ("Slow cinematic camera push-in toward the products "
                       "(about 5%) with very subtle parallax."),
    "Celular / tela": "Camera static.",
    "Cena com pessoas (geral)": "Camera nearly static.",
    "Esteira de fábrica": None,
    "Zoom lento (potes se mexem no Kling)": None,
}


def camera_do_original(mov) -> str:
    """Frase da câmera a partir do movimento MEDIDO na cena original
    (potes.py quadros → "mov"). "" quando não há medida confiável.

    A VSL original quase sempre tem um zoom lento posto pelo editor; o vídeo
    novo com a câmera parada (ou com um zoom inventado) destoava das cenas
    vizinhas. O número é limitado: zoom forte deforma o rótulo no gerador."""
    if not isinstance(mov, dict) or not mov.get("ok"):
        return ""
    try:
        z = float(mov.get("zoom") or 0); dx = float(mov.get("dx") or 0); dy = float(mov.get("dy") or 0)
    except (TypeError, ValueError):
        return ""
    partes = []
    if z >= 1.5:
        partes.append(f"one slow, steady push-in of about {min(10, max(2, round(z)))}%")
    elif z <= -1.5:
        partes.append(f"one slow, steady pull-back (zoom out) of about {min(10, max(2, round(-z)))}%")
    # a imagem andou para a direita = a câmera foi para a esquerda
    if abs(dx) >= 1.5 and abs(dx) >= abs(dy):
        partes.append(f"a slow, steady drift to the {'left' if dx > 0 else 'right'} "
                      f"(about {min(8, max(2, round(abs(dx))))}% of the frame)")
    elif abs(dy) >= 1.5:
        partes.append(f"a slow, steady drift {'upward' if dy > 0 else 'downward'} "
                      f"(about {min(8, max(2, round(abs(dy))))}% of the frame)")
    if not partes:
        return ("Camera locked off on a tripod, completely static, exactly like the "
                "original shot: no zoom, no pan, no shake.")
    return ("Camera: " + " with ".join(partes) + " from the first to the last frame, exactly "
            "like the original shot; no other camera movement, no shake.")


CENA_PADRAO = "Mão segurando o pote"


class Higgsfield:
    """MCP do Higgsfield (mesmo cliente do da HeyGen, outro endereço)."""

    def __init__(self, cred: dict, on_refresh=lambda c: None):
        self.mcp = McpClient(cred, on_refresh=on_refresh, url=HF_MCP_URL)
        self.mcp.connect()

    def saldo(self) -> float:
        r = self.mcp.call("balance", {}, timeout=60)
        return float(r.get("credits") or 0)

    def subir(self, caminho: str) -> str:
        """Envia um arquivo local e devolve o media_id já confirmado."""
        nome = Path(caminho).name
        ext = Path(caminho).suffix.lower()
        tipo = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".webp": "image/webp", ".mp4": "video/mp4"}.get(ext, "image/png")
        r = self.mcp.call("media_upload", {"filename": nome, "content_type": tipo},
                          timeout=60)
        up = (r.get("uploads") or [r])[0]
        url, mid = up.get("upload_url"), up.get("media_id")
        if not (url and mid):
            raise ApiError("o Higgsfield não devolveu o endereço de envio")
        dados = Path(caminho).read_bytes()
        # o endereço assinado pede If-None-Match: * (não sobrescreve); alguns
        # endereços antigos não assinam esse cabeçalho: tenta com e sem
        for tentativa in range(4):
            # sem user-agent de navegador o Cloudflare do Higgsfield recusa (erro 1010)
            cab = {"content-type": tipo,
                   "user-agent": BROWSER_HEADERS.get("user-agent", "Mozilla/5.0")}
            if tentativa % 2 == 0:
                cab["if-none-match"] = "*"
            req = urllib.request.Request(url, data=dados, method="PUT", headers=cab)
            try:
                with urlopen(req, timeout=300) as resp:
                    if resp.status not in (200, 201, 204):
                        raise ApiError(f"envio recusado ({resp.status})")
                break
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if tentativa == 3:
                    raise ErroDeRede(f"não deu para enviar {nome}: {erro_curto(e)}")
                if not isinstance(e, urllib.error.HTTPError):
                    time.sleep(3)
        self.mcp.call("media_confirm", {"media_id": mid,
                                        "type": "video" if ext == ".mp4" else "image"},
                      timeout=60)
        return mid

    @staticmethod
    def _job(r: dict) -> str:
        for chave in ("jobs", "results", "items"):
            lst = r.get(chave)
            if isinstance(lst, list) and lst:
                j = lst[0]
                return str(j.get("job_id") or j.get("id") or "")
        return str(r.get("job_id") or r.get("id") or "")

    def custo(self, tipo: str, params: dict) -> float:
        ferr = "estimate_image_cost" if tipo == "imagem" else "estimate_video_cost"
        r = self.mcp.call(ferr, {"params": params}, timeout=60)
        c = r.get("cost") or r
        return float(c.get("credits_exact") or c.get("credits") or 0)

    def gerar_imagem(self, params: dict) -> str:
        r = self.mcp.call("generate_image", {
            "params": dict(params, use_unlim=False),
            "context": "Trocar o pote do produto num quadro de VSL."}, timeout=120)
        if r.get("unlim_choice"):
            raise ApiError("o Higgsfield pediu para escolher entre ilimitado e créditos")
        j = self._job(r)
        if not j:
            raise ApiError("o Higgsfield não devolveu o pedido da imagem")
        return j

    def gerar_video(self, params: dict) -> str:
        r = self.mcp.call("generate_video", {
            "params": dict(params, use_unlim=False,
                           declined_preset_id=HF_PRESET_RECUSADO),
            "context": "Animar o quadro com o pote novo para a VSL."}, timeout=120)
        if r.get("unlim_choice"):
            raise ApiError("o Higgsfield pediu para escolher entre ilimitado e créditos")
        j = self._job(r)
        if not j:
            raise ApiError("o Higgsfield não devolveu o pedido do vídeo")
        return j

    def esperar(self, jobs: list[str]) -> dict:
        """{job_id: (status, url, erro)} de até 12 pedidos, numa consulta longa."""
        r = self.mcp.call("jobs_wait", {
            "jobs": [{"index": i, "job_id": j} for i, j in enumerate(jobs[:12])],
            "timeout_seconds": 15}, timeout=90)
        out = {}
        for j in r.get("jobs", []):
            out[j.get("job_id")] = (str(j.get("status") or ""),
                                    str(j.get("result_url") or ""),
                                    str(j.get("error") or ""))
        return out


def baixar_arquivo(url: str, destino: Path) -> None:
    """Download atômico (arquivo .parte e renomeia no fim)."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(destino.suffix + ".parte")
    req = urllib.request.Request(url, headers=with_browser_headers({}))
    for tentativa in range(3):
        try:
            with urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
            os.replace(tmp, destino)
            return
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            if tentativa == 2:
                raise DownloadFalhou(f"não deu para baixar: {erro_curto(e)}")
            time.sleep(3)


class PotesLocal:
    """Roda o potes.py da skill (detectar, quadros, legendas, previa, montar)."""

    def __init__(self, env: "VslEnv"):
        self.env = env
        self.proc: subprocess.Popen | None = None
        self.cancelado = False
        self.json = None                # última linha "JSON ..." do script

    def rodar(self, args: list[str], on_prog=lambda f, t: None,
              on_log=lambda l: None, script: str = "potes.py") -> str:
        """Bloqueia até terminar; devolve a linha "OK ..." ou levanta erro.
        `script`: potes.py (vídeo/legendas/montagem) ou visao.py (leitura de
        imagem pelo modelo local)."""
        self.json = None
        cmd = [self.env.python, str(self.env.scripts / script), *args]
        env = dict(os.environ, PATH=vsl_path(), PYTHONUNBUFFERED="1",
                   PYTHONWARNINGS="ignore", PYTHONIOENCODING="utf-8")
        flags = 0x08000000 if WINDOWS else 0
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True,
                                     encoding="utf-8", errors="replace", env=env,
                                     creationflags=flags)
        ok, cauda = "", []
        for linha in self.proc.stdout:
            linha = linha.rstrip()
            if linha.startswith("PROG "):
                partes = linha.split(" ", 2)
                try:
                    on_prog(float(partes[1]), partes[2] if len(partes) > 2 else "")
                except ValueError:
                    pass
                continue
            if linha.startswith("JSON "):
                try:
                    self.json = json.loads(linha[5:])
                except ValueError:
                    pass
                continue
            if linha.startswith("OK"):
                ok = linha
            if "Loading weights" in linha or "it/s]" in linha:
                continue
            cauda = (cauda + [linha])[-25:]
            on_log(linha)
        rc = self.proc.wait()
        self.proc = None
        if self.cancelado:
            raise JobCancelado()
        if rc != 0 or not ok:
            erro = next((l for l in reversed(cauda) if l.strip()), "erro sem mensagem")
            raise RuntimeError(erro[:300])
        return ok

    def cancelar(self):
        self.cancelado = True
        p = self.proc
        if p is not None:
            try:
                p.terminate()
            except Exception:
                pass


class RecorteDialogo(ctk.CTkToplevel):
    """Arrastar um retângulo em volta do pote no print (o resto atrapalha a busca)."""

    def __init__(self, master, caminho: str, on_ok):
        super().__init__(master, fg_color=BG)
        from PIL import Image, ImageTk
        self.title("Recortar o pote antigo")
        self.transient(master)
        self.on_ok = on_ok
        self.src = Image.open(caminho).convert("RGB")
        w, h = self.src.size
        self.esc = min(560 / w, 620 / h, 1.0)
        vis = self.src.resize((max(1, int(w * self.esc)), max(1, int(h * self.esc))))
        self._tk = ImageTk.PhotoImage(vis)
        ctk.CTkLabel(self, text="Arraste um retângulo em volta do pote (só o pote).",
                     text_color=TXT, font=ctk.CTkFont(size=12)).pack(padx=14, pady=(12, 6))
        self.cv = tk.Canvas(self, width=vis.width, height=vis.height,
                            highlightthickness=0, bg="#000000", cursor="crosshair")
        self.cv.pack(padx=14)
        self.cv.create_image(0, 0, image=self._tk, anchor="nw")
        self.ret = None
        self.p0 = None
        self.cv.bind("<ButtonPress-1>", self._ini)
        self.cv.bind("<B1-Motion>", self._mov)
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=14, pady=12)
        ctk.CTkButton(bar, text="Usar recorte", fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      text_color=INK, width=140, command=self._ok).pack(side="left")
        ctk.CTkButton(bar, text="Usar a imagem inteira", fg_color=GLASS_3,
                      hover_color=BORDER, text_color=TXT, width=170,
                      command=lambda: self._fim(None)).pack(side="left", padx=8)
        self.after(80, lambda: (self.lift(), self.focus_force(), self.grab_set()))

    def _ini(self, e):
        self.p0 = (e.x, e.y)
        if self.ret:
            self.cv.delete(self.ret)
        self.ret = self.cv.create_rectangle(e.x, e.y, e.x, e.y, outline="#88C0D0", width=2)

    def _mov(self, e):
        if self.ret and self.p0:
            self.cv.coords(self.ret, self.p0[0], self.p0[1], e.x, e.y)

    def _ok(self):
        if not self.ret:
            return self._fim(None)
        x0, y0, x1, y1 = self.cv.coords(self.ret)
        x0, x1 = sorted((x0, x1)); y0, y1 = sorted((y0, y1))
        if x1 - x0 < 8 or y1 - y0 < 8:
            return self._fim(None)
        e = self.esc
        self._fim(self.src.crop((int(x0 / e), int(y0 / e), int(x1 / e), int(y1 / e))))

    def _fim(self, img):
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()
        self.on_ok(img)


class PotesJanela(ctk.CTkToplevel):
    """Troca o pote no vídeo da VSL: achar as cenas, trocar o pote nas imagens,
    gerar os vídeos no Higgsfield, refazer as legendas e montar MP4 + XML."""

    def __init__(self, app: "App", video: str, audio: str, work: Path, pares: list,
                 outdir: str):
        super().__init__(app, fg_color=BG)
        self.app = app
        self.video, self.audio, self.work = video, audio, Path(work)
        self.pares = pares
        self.outdir = Path(outdir)
        stem = Path(video).stem
        self.proj = self.outdir / f"{stem} - troca de potes"
        self.proj.mkdir(parents=True, exist_ok=True)
        self.estado = self._ler("estado.json", {}) or {}
        self.grupos = self._ler("grupos.json", {}) or {}
        self.local = PotesLocal(app.vsl_env)
        self.hf: Higgsfield | None = None
        self.ocupado = False
        self._imgs = []                 # referências das miniaturas (o Tk solta se não guardar)
        self._thumbs = {}               # (arquivo, data, tamanho, largura) -> imagem pronta
        self._cels = {}                 # grade -> {id: (cartão, assinatura)}
        self._avisos = {}
        self._vars_cena, self._vars_img, self._vars_vid = {}, {}, {}
        self._planos_tela, self._cenas_itens = {}, []
        self.title("Trocar o pote no vídeo")
        self.geometry("1060x860")
        self.minsize(900, 600)
        self.transient(app)
        self.protocol("WM_DELETE_WINDOW", self._fechar)
        self.corpo = ctk.CTkScrollableFrame(self, fg_color=BG)
        self.corpo.pack(fill="both", expand=True)
        self.status = ctk.CTkLabel(self, text="", text_color=TXT_DIM, anchor="w",
                                   font=ctk.CTkFont(size=11))
        self.status.pack(fill="x", padx=14, pady=(2, 0))
        self.barra = ctk.CTkProgressBar(self, height=6, fg_color=GLASS_3,
                                        progress_color=ACCENT)
        self.barra.set(0)
        self.barra.pack(fill="x", padx=14, pady=(2, 10))
        self._montar_tela()
        self.after(100, lambda: (self.lift(), self.focus_force()))
        self.after(300, self._checar_ambiente)

    # -- arquivos de estado ------------------------------------------------
    def _ler(self, nome, padrao=None):
        try:
            return json.loads((self.proj / nome).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return padrao

    def _gravar(self, nome, obj):
        tmp = self.proj / (nome + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.proj / nome)

    def _salvar(self):
        self._gravar("estado.json", self.estado)
        self._gravar("grupos.json", self.grupos)

    # -- tela --------------------------------------------------------------
    def _cartao(self, num, titulo, dica=""):
        c = ctk.CTkFrame(self.corpo, fg_color=GLASS, corner_radius=R_PNL,
                         border_width=1, border_color=BORDER)
        c.pack(fill="x", padx=12, pady=6)
        h = ctk.CTkFrame(c, fg_color="transparent")
        h.pack(fill="x", padx=14, pady=(10, 4))
        ctk.CTkLabel(h, text=f"{num}  {titulo}", text_color=TXT,
                     font=ctk.CTkFont(size=14, weight="bold")).pack(side="left")
        if dica:
            ctk.CTkLabel(h, text=dica, text_color=TXT_DIM,
                         font=ctk.CTkFont(size=11)).pack(side="left", padx=10)
        return c, h

    def _txt(self, pai, texto, cor=None, tam=11, larg=980):
        return ctk.CTkLabel(pai, text=texto, text_color=cor or TXT_DIM, justify="left",
                            anchor="w", wraplength=larg, font=ctk.CTkFont(size=tam))

    def _botao(self, pai, texto, cmd, cor=None, larg=200):
        principal = cor is None
        return ctk.CTkButton(pai, text=texto, command=cmd, width=larg, height=34,
                             corner_radius=R_CTRL,
                             fg_color=ACCENT if principal else cor,
                             hover_color=ACCENT_HOVER if principal else BORDER,
                             text_color=INK if principal else TXT,
                             font=ctk.CTkFont(size=12, weight="bold" if principal else "normal"))

    def _thumb(self, caminho, larg=120):
        """Miniatura pronta para a tela. Abrir o PNG 2K de cada imagem a cada
        clique era o que travava a janela: aqui cada arquivo vira UMA miniatura
        pequena em disco (pasta .mini do projeto) e o objeto de imagem fica
        guardado enquanto o arquivo não mudar."""
        from PIL import Image
        caminho = str(caminho)
        try:
            st = os.stat(caminho)
        except OSError:
            return None
        chave = (caminho, st.st_mtime_ns, st.st_size, larg)
        ci = self._thumbs.get(chave)
        if ci is not None:
            return ci
        try:
            pasta = self.proj / ".mini"
            pasta.mkdir(exist_ok=True)
            mini = pasta / (hashlib.md5(repr(chave).encode("utf-8")).hexdigest() + ".jpg")
            if not mini.exists():
                im = Image.open(caminho)
                im.thumbnail((larg * 2, larg * 5))
                im.convert("RGB").save(mini, "JPEG", quality=86)
            im = Image.open(mini)
            im.load()
        except Exception:
            return None
        h = max(1, int(im.height * larg / im.width))
        ci = ctk.CTkImage(light_image=im, dark_image=im, size=(larg, h))
        self._thumbs[chave] = ci
        return ci

    def _grade(self, pai, nome, itens, cols, construir, pad=4):
        """Desenha uma grade de cartões reaproveitando o que não mudou.

        itens = [(id, assinatura)] na ordem de exibição. Só é (re)construído o
        cartão cuja assinatura mudou; os outros apenas mudam de posição. Antes,
        qualquer clique destruía e recriava a grade inteira."""
        cache = self._cels.setdefault(nome, {})
        vivos = set()
        for i, (cid, assin) in enumerate(itens):
            vivos.add(cid)
            ent = cache.get(cid)
            if ent is None or ent[1] != assin:
                if ent is not None:
                    ent[0].destroy()
                cel = ctk.CTkFrame(pai, fg_color=GLASS_2, corner_radius=R_PNL)
                construir(cel, cid)
                ent = cache[cid] = (cel, assin)
            ent[0].grid(row=i // cols, column=i % cols, padx=pad, pady=pad, sticky="n")
        for cid in list(cache):
            if cid not in vivos:
                cache.pop(cid)[0].destroy()

    def _aviso_grade(self, pai, nome, texto):
        """Linha de aviso no lugar de uma grade vazia ('' = tira o aviso)."""
        lb = self._avisos.get(nome)
        if not texto:
            if lb is not None:
                lb.grid_remove()
            return
        if lb is None:
            lb = self._avisos[nome] = self._txt(pai, texto)
        lb.configure(text=texto)
        lb.grid(row=0, column=0, sticky="w")

    def _montar_tela(self):
        # 1. Higgsfield
        c, h = self._cartao("1", "Conta Higgsfield",
                            "imagens e vídeos novos usam os créditos do seu plano")
        lin = ctk.CTkFrame(c, fg_color="transparent")
        lin.pack(fill="x", padx=14, pady=(0, 12))
        self.hf_btn = self._botao(lin, "Conectar pelo navegador", self._conectar)
        self.hf_btn.pack(side="left")
        self.hf_txt = self._txt(lin, "Não conectado.", larg=700)
        self.hf_txt.pack(side="left", padx=12)

        # automático: os mesmos passos de baixo, sem parar para perguntar
        c, h = self._cartao("★", "Fazer tudo sozinho",
                            "lê o rótulo, acha as cenas, gera, confere, refaz as legendas e monta")
        lin = ctk.CTkFrame(c, fg_color="transparent")
        lin.pack(fill="x", padx=14, pady=(0, 6))
        self.auto_btn = self._botao(lin, "Fazer tudo automático", self._auto, GREEN, 230)
        self.auto_btn.configure(text_color=INK, hover_color=GREEN_HOVER,
                                font=ctk.CTkFont(size=12, weight="bold"))
        self.auto_btn.pack(side="left")
        self._txt(lin, "Só precisa da conta Higgsfield (passo 1) e da foto do pote novo (passo 2). "
                       "Pergunta uma vez o limite de créditos e segue até o vídeo final. Os passos "
                       "de baixo continuam valendo para fazer à mão ou corrigir depois.",
                  larg=720).pack(side="left", padx=12)
        self.auto_info = self._txt(c, "", larg=980)
        self.auto_info.pack(anchor="w", padx=14, pady=(0, 10))
        self._auto_passos, self._auto_vivo = [], False      # [texto, início, duração ou None]
        if self.estado.get("auto_relatorio"):
            self.auto_info.configure(text=self.estado["auto_relatorio"])

        # 2. potes
        c, h = self._cartao("2", "Potes", "o novo entra no lugar do antigo")
        lin = ctk.CTkFrame(c, fg_color="transparent")
        lin.pack(fill="x", padx=14, pady=(0, 6))
        col = ctk.CTkFrame(lin, fg_color="transparent")
        col.pack(side="left", anchor="n")
        self._txt(col, "Pote NOVO (foto ou arte do produto)", TXT, 12).pack(anchor="w")
        self.novo_lbl = ctk.CTkLabel(col, text="nenhum", text_color=TXT_DIM,
                                     width=130, height=130, fg_color=GLASS_2,
                                     corner_radius=R_PNL)
        self.novo_lbl.pack(anchor="w", pady=4)
        self._botao(col, "Escolher pote novo", self._escolher_novo, GLASS_3, 160).pack(anchor="w")
        col = ctk.CTkFrame(lin, fg_color="transparent")
        col.pack(side="left", anchor="n", padx=30)
        self._txt(col, "Pote ANTIGO (1 a 3 prints do vídeo, recortados no pote)", TXT, 12).pack(anchor="w")
        self.ant_box = ctk.CTkFrame(col, fg_color="transparent")
        self.ant_box.pack(anchor="w", pady=4)
        bl = ctk.CTkFrame(col, fg_color="transparent")
        bl.pack(anchor="w")
        self._botao(bl, "Adicionar print", self._adicionar_antigo, GLASS_3, 140).pack(side="left")
        self._botao(bl, "Limpar", self._limpar_antigos, GLASS_3, 80).pack(side="left", padx=6)
        lin = ctk.CTkFrame(c, fg_color="transparent")
        lin.pack(fill="x", padx=14, pady=(6, 4))
        self._txt(lin, "Descrição do rótulo novo (o app lê da foto sozinho; pode corrigir):",
                  TXT, 11).pack(anchor="w")
        self.desc = ctk.CTkEntry(lin, height=32, fg_color=GLASS_2, border_color=BORDER,
                                 text_color=TXT, placeholder_text=
                                 "ex.: clear jar, black cap, orange label with bold white 'HONEY JELL POWER'")
        self.desc.pack(fill="x", pady=4)
        if self.estado.get("descricao"):
            self.desc.insert(0, self.estado["descricao"])
        lin = ctk.CTkFrame(c, fg_color="transparent")
        lin.pack(fill="x", padx=14, pady=(4, 12))
        self.det_btn = self._botao(lin, "Achar as cenas com o pote", self._detectar, larg=230)
        self.det_btn.pack(side="left")
        self._txt(lin, "roda neste computador, sem gastar crédito (1 a 3 min por VSL)", larg=500).pack(
            side="left", padx=10)

        # 3. cenas
        c, h = self._cartao("3", "Cenas", "marque as que têm o pote antigo")
        self.cenas_card = c
        f = ctk.CTkFrame(c, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=(0, 4))
        self.so_marc = ctk.CTkSwitch(f, text="  Mostrar só as marcadas", progress_color=ACCENT,
                                     command=self._desenhar_cenas)
        self.so_marc.pack(side="left")
        self._botao(f, "Marcar todas", lambda: self._marcar_todas(True), GLASS_3, 110).pack(
            side="left", padx=(12, 4))
        self._botao(f, "Desmarcar todas", lambda: self._marcar_todas(False), GLASS_3, 130).pack(
            side="left", padx=(0, 4))
        self.cenas_info = self._txt(f, "", larg=420)
        self.cenas_info.pack(side="left", padx=12)
        self.cenas_grade = ctk.CTkFrame(c, fg_color="transparent", height=4)
        self.cenas_grade.pack(fill="x", padx=14, pady=4)
        f = ctk.CTkFrame(c, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=(4, 12))
        self.conf_btn = self._botao(f, "Confirmar cenas", self._confirmar_cenas)
        self.conf_btn.pack(side="left")
        self._txt(f, "planos com a mesma filmagem viram um grupo só: uma imagem e um vídeo por grupo",
                  larg=600).pack(side="left", padx=10)

        # 4. imagens
        c, h = self._cartao("4", "Imagens com o pote novo", "GPT Image 2 · também tira a legenda gravada")
        f = ctk.CTkFrame(c, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=(0, 4))
        self.img_btn = self._botao(f, "Gerar imagens", self._gerar_imagens, larg=230)
        self.img_btn.pack(side="left")
        self._botao(f, "Aprovar todas", lambda: self._aprovar_todas("img", True), GLASS_3, 120).pack(
            side="left", padx=(8, 4))
        self._botao(f, "Desmarcar todas", lambda: self._aprovar_todas("img", False), GLASS_3, 130).pack(
            side="left")
        self.img_info = self._txt(f, "", larg=430)
        self.img_info.pack(side="left", padx=10)
        self.img_grade = ctk.CTkFrame(c, fg_color="transparent", height=4)
        self.img_grade.pack(fill="x", padx=14, pady=(4, 12))

        # 5. vídeos
        c, h = self._cartao("5", "Vídeos", "Kling 4.0 · a partir das imagens aprovadas")
        f = ctk.CTkFrame(c, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=(0, 4))
        self.vid_btn = self._botao(f, "Gerar vídeos", self._gerar_videos, larg=230)
        self.vid_btn.pack(side="left")
        self.vid_res = ctk.CTkOptionMenu(f, values=["720p", "1080p"], width=90, height=28,
                                         fg_color=GLASS_3, button_color=GLASS_3, text_color=TXT,
                                         command=self._mudar_res)
        self.vid_res.set(self.estado.get("vid_res", "720p"))
        self.vid_res.pack(side="left", padx=8)
        self._botao(f, "Aprovar todos", lambda: self._aprovar_todas("vid", True), GLASS_3, 120).pack(
            side="left", padx=(0, 4))
        self._botao(f, "Desmarcar todos", lambda: self._aprovar_todas("vid", False), GLASS_3, 130).pack(
            side="left")
        self.vid_info = self._txt(f, "", larg=330)
        self.vid_info.pack(side="left", padx=10)
        f2 = ctk.CTkFrame(c, fg_color="transparent")
        f2.pack(fill="x", padx=14, pady=(0, 2))
        self._txt(f2, "Tipo de cena para todos os que ainda não foram gerados:", larg=360).pack(side="left")
        self.cena_todos = ctk.CTkOptionMenu(f2, values=list(CENAS_VIDEO), width=240, height=26,
                                            fg_color=GLASS_3, button_color=GLASS_3, text_color=TXT,
                                            font=ctk.CTkFont(size=11), command=self._cena_para_todos)
        self.cena_todos.set(CENA_PADRAO)
        self.cena_todos.pack(side="left", padx=8)
        self.vid_grade = ctk.CTkFrame(c, fg_color="transparent", height=4)
        self.vid_grade.pack(fill="x", padx=14, pady=(4, 12))

        # 6. legendas e montagem
        c, h = self._cartao("6", "Legendas e vídeo final", "legenda no estilo da original")
        f = ctk.CTkFrame(c, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=(0, 4))
        self.leg_btn = self._botao(f, "Analisar legendas", self._analisar_legendas, larg=200)
        self.leg_btn.pack(side="left")
        self.leg_info = self._txt(f, "", larg=700)
        self.leg_info.pack(side="left", padx=10)
        self.estilo_box = ctk.CTkFrame(c, fg_color="transparent", height=4)
        self.estilo_box.pack(fill="x", padx=14, pady=4)
        self.previa_lbl = ctk.CTkLabel(c, text="", fg_color="transparent")
        self.previa_lbl.pack(padx=14, pady=4, anchor="w")
        f = ctk.CTkFrame(c, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=(4, 14))
        self.mont_btn = self._botao(f, "Montar vídeo final + XML", self._montar, GREEN, 240)
        self.mont_btn.configure(text_color=INK, hover_color=GREEN_HOVER,
                                font=ctk.CTkFont(size=12, weight="bold"))
        self.mont_btn.pack(side="left")
        self._botao(f, "Abrir pasta", lambda: open_in_finder(str(self.outdir)), GLASS_3, 120).pack(
            side="left", padx=8)
        self.mont_info = self._txt(f, "", larg=600)
        self.mont_info.pack(side="left", padx=10)

        self._mostrar_potes()
        if (self.proj / "planos.json").exists():
            self._desenhar_cenas()
        self._desenhar_imagens()
        self._desenhar_videos()
        if (self.proj / "legendas.json").exists():
            self._desenhar_estilo()

    # -- utilidades de execução ---------------------------------------------
    def _msg(self, texto, cor=None):
        self.status.configure(text=texto, text_color=cor or TXT_DIM)

    def _pasta_ok(self):
        """A pasta do projeto ainda está onde o app a procura? Movida ou
        apagada com a janela aberta, os botões respondiam "Ache e confirme as
        cenas primeiro": as cenas existiam, só não nesse lugar."""
        if self.proj.is_dir():
            return True
        self._msg(f"Não achei a pasta do projeto “{self.proj.name}” em {self.proj.parent}. "
                  "Ela foi movida ou apagada: ponha de volta nesse lugar, com o mesmo nome.", RED)
        return False

    def _em_fundo(self, tarefa, fim=None, rotulo=""):
        """Roda `tarefa()` numa thread; `fim(resultado)` volta na interface."""
        if self.ocupado:
            self._msg("Espere a etapa atual terminar.", AMBER)
            return
        if not self._pasta_ok():
            return
        self.ocupado = True
        self._msg(rotulo)

        def corre():
            try:
                r = tarefa()
                erro = ""
            except JobCancelado:
                r, erro = None, "cancelado"
            except Exception as e:
                r, erro = None, erro_curto(e, 220)
                try:
                    registrar_erro_cru({"evento": "troca de potes", "erro": str(e)[:500]})
                except Exception:
                    pass
            self.after(0, lambda: self._fim_fundo(r, erro, fim))
        threading.Thread(target=corre, daemon=True).start()

    def _fim_fundo(self, r, erro, fim):
        self.ocupado = False
        if erro:
            self._msg(f"Não deu: {erro}", RED)
            return
        if fim:
            fim(r)

    def _prog(self, f, t):
        self.after(0, lambda: (self.barra.set(f), self._msg(t)))

    def _fechar(self):
        if self.ocupado and not messagebox.askyesno(
                "Trocar o pote", "Uma etapa ainda está rodando. Fechar mesmo assim?\n"
                "O que já foi gerado fica salvo na pasta do projeto.", parent=self):
            return
        self.local.cancelar()
        self._salvar()
        self.destroy()

    def _checar_ambiente(self):
        """A troca de potes usa 2 bibliotecas a mais na parte Local (modelo de
        imagem e leitor de legendas): instala na primeira vez, sozinho."""
        env = self.app.vsl_env
        if not env.ok or not env.python:
            self._msg("A parte Local (aba VSL) não está instalada: instale lá primeiro.", RED)
            return
        flags = 0x08000000 if WINDOWS else 0

        def t():
            # o leitor de imagem (Qwen3-VL) precisa de um transformers recente
            r = subprocess.run([env.python, "-c", "import rapidocr_onnxruntime, accelerate; "
                                "from transformers import Qwen3VLForConditionalGeneration"],
                               capture_output=True, creationflags=flags)
            if r.returncode == 0:
                return False
            self.after(0, lambda: self._msg("Instalando o leitor de legendas e de imagem "
                                            "(só na primeira vez, 1 a 3 min)...", AMBER))
            r = subprocess.run([env.python, "-m", "pip", "install", "-q", "-U", "transformers",
                                "rapidocr-onnxruntime", "accelerate"], capture_output=True,
                               text=True, creationflags=flags)
            if r.returncode != 0:
                raise RuntimeError("não deu para instalar: " + (r.stderr or r.stdout or "")[-200:])
            return True

        def fim(instalou):
            if instalou:
                self._msg("Ambiente pronto.", GREEN)
            self._conectar_salvo()
        self._em_fundo(t, fim, "Conferindo o ambiente...")

    # -- 1. Higgsfield -------------------------------------------------------
    def _salvar_cred(self, cred):
        self.app.cfg["hf_cred"] = cred
        save_cfg(self.app.cfg)

    def _conectar_salvo(self):
        cred = self.app.cfg.get("hf_cred")
        if not cred:
            return
        self.hf_txt.configure(text="Conectando...")

        def t():
            hf = Higgsfield(cred, on_refresh=lambda c: self.after(0, lambda: self._salvar_cred(c)))
            return hf, hf.saldo()
        self._em_fundo(t, self._conectado, "Conectando ao Higgsfield...")

    def _conectar(self):
        self.hf_btn.configure(state="disabled", text="Aguardando o navegador...")

        def t():
            cred = browser_login(self.app.cfg.get("hf_client"), meta_url=HF_RESOURCE_META,
                                 on_step=lambda m: self.after(0, lambda: self.hf_txt.configure(text=m)))
            self.app.cfg["hf_client"] = {"client_id": cred["client_id"],
                                         "redirect_uri": cred["redirect_uri"]}
            self.after(0, lambda: self._salvar_cred(cred))
            hf = Higgsfield(cred, on_refresh=lambda c: self.after(0, lambda: self._salvar_cred(c)))
            return hf, hf.saldo()

        def fim(r):
            self._conectado(r)

        self._em_fundo(t, fim, "Abra o navegador e autorize o app no Higgsfield...")
        self.after(1500, lambda: self.hf_btn.configure(state="normal", text="Conectar de novo"))

    def _conectado(self, r):
        self.hf, saldo = r
        self.hf_txt.configure(text=f"Conectado · saldo {saldo:,.0f} créditos".replace(",", "."),
                              text_color=GREEN)
        self.hf_btn.configure(text="Conectar outra conta", fg_color=GLASS_3, text_color=TXT)
        self._msg("Higgsfield conectado.", GREEN)

    def _precisa_hf(self) -> bool:
        if self.hf is None:
            self._msg("Conecte a conta Higgsfield primeiro (passo 1).", RED)
            return False
        return True

    # -- 2. potes ------------------------------------------------------------
    def _mostrar_potes(self):
        novo = self.estado.get("pote_novo")
        if novo and os.path.exists(novo):
            im = self._thumb(novo, 120)
            self.novo_lbl.configure(image=im, text="")
        for w in self.ant_box.winfo_children():
            w.destroy()
        ants = [p for p in self.estado.get("antigos", []) if os.path.exists(p)]
        if not ants:
            self._txt(self.ant_box, "nenhum print ainda", larg=300).pack(anchor="w")
        for p in ants:
            im = self._thumb(p, 90)
            ctk.CTkLabel(self.ant_box, text="", image=im).pack(side="left", padx=(0, 6))

    def _escolher_novo(self):
        p = filedialog.askopenfilename(parent=self, title="Imagem do pote NOVO",
                                       filetypes=[("Imagem", "*.png *.jpg *.jpeg *.webp")])
        if not p:
            return
        from PIL import Image
        dst = self.proj / "pote_novo.png"
        Image.open(p).convert("RGBA").save(dst)
        self.estado["pote_novo"] = str(dst)
        self.estado.pop("pote_novo_id", None)
        self._salvar()
        self._mostrar_potes()
        self._ler_rotulo()

    # -- leitura por modelo local (visao.py) ---------------------------------
    def _nomes(self):
        """(nome antigo, nome novo) da primeira troca preenchida na aba VSL."""
        for a, b in self.pares or []:
            if a and b:
                return a.strip(), b.strip()
        return "", (self.estado.get("nome_novo") or "").strip()

    def _rotulo_bloq(self):
        """Lê o rótulo do pote novo (bloqueia; chamar de dentro de uma thread)."""
        self.local.rodar(["rotulo", "--imagem", self.estado["pote_novo"]],
                         on_prog=self._prog, script="visao.py")
        r = self.local.json or {}
        if r.get("descricao"):
            self.estado["descricao"] = r["descricao"]
            self.estado["descricao_auto"] = r["descricao"]
        if r.get("nome"):
            self.estado["nome_novo"] = r["nome"]
        self._salvar()
        return r

    def _ler_rotulo(self):
        def fim(r):
            if r.get("descricao"):
                self.desc.delete(0, "end")
                self.desc.insert(0, r["descricao"])
                self._msg(f"Rótulo lido: {r.get('nome') or 'produto novo'}. Confira a descrição.", GREEN)
            else:
                self._msg("Não consegui ler o rótulo: escreva a descrição à mão, se quiser.", AMBER)
        self._em_fundo(self._rotulo_bloq, fim, "Lendo o rótulo do pote novo (modelo local)...")

    def _adotar_quadros(self):
        """Depois do `quadros`: grupos novos entram, os já feitos são mantidos."""
        Q = self._ler("quadros.json", {}) or {}
        novos = {}
        for g, q in Q.items():
            velho = self.grupos.get(g, {})
            if velho.get("quadro") == q["quadro"] and abs(velho.get("t", -1) - q["t"]) < 0.01:
                novos[g] = dict(velho, **q)            # mantém imagem/vídeo já feitos
            else:
                novos[g] = dict(q, cena=CENA_PADRAO)
        self.grupos = novos
        self._salvar()
        return novos

    def _cenas_bloq(self):
        """Lê cada cena com o modelo local: tipo (define o prompt do vídeo),
        textos da tela com o nome antigo e lettering gráfico. Bloqueia."""
        antigo, novo = self._nomes()
        if not antigo:
            return 0
        args = ["cenas", "--proj", str(self.proj), "--antigo", antigo, "--novo", novo]
        ref = next((x for x in self.estado.get("antigos", []) if os.path.exists(x)), "")
        if ref:
            args += ["--ref", ref]            # com o print do pote antigo o leitor diz se o produto aparece
        self.local.rodar(args, on_prog=self._prog, script="visao.py")
        return self._adotar_visao()

    def _adotar_visao(self):
        V = self._ler("visao.json", {}) or {}
        n = 0
        for g, d in self.grupos.items():
            v = V.get(g)
            if not v:
                continue
            cena = TIPO_PARA_CENA.get(v.get("tipo") or "")
            if not cena:
                cena = "Cena com pessoas (geral)" if (v.get("pessoas") or 0) else "Produto parado"
            d["cena_auto"] = cena
            if not d.get("cena_manual"):
                d["cena"] = cena
            d["trocas_texto"] = v.get("trocas") or []
            d["lettering"] = v.get("lettering") or ""
            d["sem_produto"] = v.get("produto") is False
            n += 1
        self._salvar()
        return n

    def _conferir_bloq(self, alvo, videos=False):
        """Confere imagens (ou vídeos) geradas com o modelo local e marca
        aprovado/reprovado com o motivo. Bloqueia. Devolve os reprovados."""
        antigo, novo = self._nomes()
        if not alvo:
            return []
        args = ["conferir", "--proj", str(self.proj), "--antigo", antigo or "-", "--novo", novo or "-",
                "--grupos", ",".join(alvo)]
        if videos:
            args.append("--videos")
        self._salvar()
        self.local.rodar(args, on_prog=self._prog, script="visao.py")
        C = self._ler("conferencia_videos.json" if videos else "conferencia.json", {}) or {}
        ruins = []
        for g in alvo:
            c, d = C.get(g), self.grupos.get(g)
            if not c or d is None:
                continue
            motivos = c.get("motivos") or []
            graves = [m for m in motivos if not m.startswith("defeito")]
            leves = [m for m in motivos if m.startswith("defeito")]
            ok = not graves
            if graves:
                nota = "reprovada pela conferência: " + "; ".join(graves)[:160]
            elif leves:
                nota = "aprovada, mas olhe: " + "; ".join(leves)[:160]
            else:
                nota = ""
            if videos:
                d["aprovado"], d["vid_nota"] = ok, nota
            else:
                d["img_ok"], d["img_nota"] = ok, nota
                if not ok:
                    d["aprovado"] = False
            if not ok:
                ruins.append(g)
        self._salvar()
        return ruins

    def _mudar_res(self, v):
        self.estado["vid_res"] = v
        self._salvar()
        self._desenhar_videos()

    # -- modo automático --------------------------------------------------------
    def _auto(self):
        """Todos os passos em sequência, sem parar para perguntar: o modelo local
        lê o rótulo e as cenas e confere o que o Higgsfield gera. Os passos
        manuais continuam na tela para corrigir o que ficar de fora."""
        if self.ocupado:
            self._msg("Espere a etapa atual terminar.", AMBER)
            return
        if not self._pasta_ok():
            return
        if not self._precisa_hf():
            return
        if not (self.estado.get("pote_novo") and os.path.exists(self.estado["pote_novo"])):
            self._msg("Escolha a foto do pote novo (passo 2).", RED)
            return
        antigo, novo = self._nomes()
        if not antigo or not novo:
            self._msg("Preencha na aba VSL a troca de nome (antigo → novo): o automático usa os "
                      "dois nomes para achar e conferir tudo.", RED)
            return
        from tkinter import simpledialog
        teto = simpledialog.askinteger(
            "Fazer tudo automático",
            "Limite de créditos do Higgsfield para esta VSL.\n\n"
            "Se a estimativa passar disso, o app para ANTES de gastar e avisa.\n"
            "Referência: imagem ≈ 6,5 créditos por cena; vídeo Kling 4.0 720p ≈ 11 a cada 5 s.",
            initialvalue=int(self.app.cfg.get("potes_teto", 1500)), minvalue=50, maxvalue=200000,
            parent=self)
        if not teto:
            return
        self.app.cfg["potes_teto"] = int(teto)
        save_cfg(self.app.cfg)
        self.estado["descricao"] = self.desc.get().strip()
        self._salvar()
        self.auto_btn.configure(state="disabled", text="Automático rodando...")
        self._auto_passos, self._auto_vivo = [], True
        self._em_fundo(lambda: self._auto_rodar(int(teto)), self._auto_fim,
                       "Modo automático: começando...")
        self.after(1000, self._auto_tique)

    def _auto_etapa(self, txt):
        """Começa uma etapa do automático. A anterior fecha com o tempo que
        levou e CONTINUA na tela até o fim, uma linha por etapa."""
        agora = time.time()
        ps = self._auto_passos
        if ps and ps[-1][2] is None:
            ps[-1][2] = agora - ps[-1][1]
        ps.append([txt, agora, None])
        self.after(0, self._auto_mostrar)
        self._prog(0.0, txt)

    def _auto_fechar_passos(self):
        ps = self._auto_passos
        if ps and ps[-1][2] is None:
            ps[-1][2] = time.time() - ps[-1][1]
        return [(t, float(d or 0.0)) for t, _t0, d in ps]

    @staticmethod
    def _auto_linhas_passos(passos, parou=False):
        """Uma linha por etapa: feita (com o tempo) ou em curso (tempo correndo)."""
        agora, out = time.time(), []
        for i, (txt, t0, d) in enumerate(passos):
            if d is None:
                out.append(f"•  {txt}…  {fmt_dur(agora - t0)}")
            elif parou and i == len(passos) - 1:
                out.append(f"✗  {txt}  ·  {fmt_dur(d)}  (parou aqui)")
            else:
                out.append(f"✓  {txt}  ·  {fmt_dur(d)}")
        return out

    def _auto_mostrar(self):
        ps = list(self._auto_passos)
        if not ps or not self._auto_vivo:
            return
        agora = time.time()
        total = sum((agora - t0) if d is None else d for _t, t0, d in ps)
        self.auto_info.configure(
            text="Automático rodando:\n" + "\n".join(self._auto_linhas_passos(ps))
                 + f"\nTempo até agora: {fmt_dur(total)}", text_color=TXT)

    def _auto_tique(self):
        """Uma vez por segundo, enquanto o automático roda: o tempo da etapa em
        curso anda na tela."""
        if not self._auto_vivo or not self.ocupado:
            return
        try:
            self._auto_mostrar()
            self.after(1000, self._auto_tique)
        except Exception:
            pass                                            # a janela foi fechada

    def _auto_rodar(self, teto):
        ini, rel, erro = time.time(), [], ""
        pular = set()
        hf = self.hf
        saldo0 = None
        try:
            antigo, novo = self._nomes()
            try:
                saldo0 = hf.saldo()
            except Exception:
                pass
            # 1. rótulo do pote novo
            if not (self.estado.get("descricao") or "").strip():
                self._auto_etapa("lendo o rótulo do pote novo")
                self._rotulo_bloq()
                self.after(0, lambda: (self.desc.delete(0, "end"),
                                       self.desc.insert(0, self.estado.get("descricao", ""))))
            # 2. referência do pote antigo (se não houver print, acha no vídeo)
            ants = [x for x in self.estado.get("antigos", []) if os.path.exists(x)]
            if not ants:
                self._auto_etapa("procurando o pote antigo no vídeo")
                self.local.rodar(["achar_antigo", "--video", self.video, "--antigo", antigo,
                                  "--proj", str(self.proj)], on_prog=self._prog, script="visao.py")
                ants = [x for x in (self.local.json or []) if os.path.exists(x)]
                if not ants:
                    raise RuntimeError("não achei o pote antigo no vídeo sozinho: adicione 1 print "
                                       "dele no passo 2 e clique em automático de novo")
                self.estado["antigos"] = ants
                self._salvar()
                self.after(0, self._mostrar_potes)
            # 3. cenas com o pote
            if not (self.proj / "planos.json").exists():
                self._auto_etapa("achando as cenas com o pote antigo")
                self.local.rodar(["detectar", "--video", self.video, "--refs", *ants,
                                  "--proj", str(self.proj)], on_prog=self._prog)
            self.after(0, self._desenhar_cenas)
            # 4. um quadro por grupo + leitura de cada cena
            self._auto_etapa("separando os quadros e lendo as cenas")
            self.local.rodar(["quadros", "--proj", str(self.proj)], on_prog=self._prog)
            self._adotar_quadros()
            if not self.grupos:
                raise RuntimeError("nenhuma cena com o pote antigo foi encontrada")
            self._cenas_bloq()
            self.after(0, lambda: (self._desenhar_cenas(), self._desenhar_imagens(),
                                   self._desenhar_videos()))
            # cena que o detector marcou mas NÃO mostra o produto: fica como está
            pular = {g for g, d in self.grupos.items() if d.get("sem_produto") and not d.get("img")}
            if pular and len(pular) == len(self.grupos):
                pular = set()                               # nunca deixa tudo de fora
            if pular:
                rel.append(f"{len(pular)} cena(s) marcada(s) pelo detector não mostram o produto e ficaram "
                           "como no original (se alguma mostrar, gere pelo passo 4): "
                           + ", ".join(f"{g} ({fmt_time(self.grupos[g].get('t', 0))})" for g in sorted(pular)))
            # 5. custo contra o limite
            self._auto_etapa("calculando o custo")
            if not self.estado.get("pote_novo_id"):
                self.estado["pote_novo_id"] = hf.subir(self.estado["pote_novo"])
                self._salvar()
            try:
                ci = hf.custo("imagem", dict(self._params_imagem({"quadro_id": "x"}), medias=[]))
            except Exception:
                ci = 6.5                                  # tabela conhecida, se a consulta falhar
            sem_img = [g for g, d in self.grupos.items() if not d.get("img_ok") and g not in pular]
            sem_vid = [g for g, d in self.grupos.items() if not d.get("aprovado") and g not in pular]
            tabela, cv = {}, 0.0
            for g in sem_vid:
                pv = dict(self._params_video(g), medias=[])
                k = (pv["model"], pv.get("duration"), pv.get("resolution"), pv.get("mode"))
                if k not in tabela:
                    try:
                        tabela[k] = hf.custo("video", pv)
                    except Exception:
                        tabela[k] = float(pv.get("duration") or 5) * (3.25 if pv.get("resolution") == "1080p"
                                                                     else 2.25)
                cv += tabela[k]
            est = ci * len(sem_img) * 1.25 + cv * 1.1        # folga para o que for refeito
            if est > teto:
                raise RuntimeError(
                    f"a estimativa é de {est:.0f} créditos ({len(sem_img)} imagens e {len(sem_vid)} "
                    f"vídeos) e passa do limite de {teto}. Nada foi gasto: aumente o limite ou "
                    "desmarque cenas no passo 3")
            rel.insert(0, f"{len(self.grupos) - len(pular)} grupos de cena · estimativa {est:.0f} créditos")
            # 6. imagens: gera, confere, refaz as reprovadas (até 3 tentativas)
            for rodada in range(3):
                alvo = [g for g, d in sorted(self.grupos.items()) if not d.get("img_ok") and g not in pular]
                if not alvo:
                    break
                self._auto_etapa(f"gerando {len(alvo)} imagem(ns)"
                                 + (f" (tentativa {rodada + 1})" if rodada else ""))
                falhas = self._rodar_imagens(alvo)
                if falhas and rodada == 2:
                    rel.append("imagens que o Higgsfield não entregou: " + "; ".join(falhas)[:200])
                feitas = [g for g in alvo if self.grupos[g].get("img")]
                if feitas:
                    self._auto_etapa(f"conferindo {len(feitas)} imagem(ns)")
                    self._conferir_bloq(feitas)
                self.after(0, lambda: (self._desenhar_imagens(), self._desenhar_videos()))
            # 7. vídeos: gera, confere, refaz os reprovados (até 2 tentativas)
            for rodada in range(2):
                alvo = [g for g, d in sorted(self.grupos.items())
                        if d.get("img_ok") and not d.get("aprovado")]
                if not alvo:
                    break
                self._auto_etapa(f"gerando {len(alvo)} vídeo(s)"
                                 + (f" (tentativa {rodada + 1})" if rodada else ""))
                falhas = self._rodar_videos(alvo)
                if falhas and rodada == 1:
                    rel.append("vídeos que o Higgsfield não entregou: " + "; ".join(falhas)[:200])
                feitos = [g for g in alvo if self.grupos[g].get("video")]
                if feitos:
                    self._auto_etapa(f"conferindo {len(feitos)} vídeo(s)")
                    self._conferir_bloq(feitos, videos=True)
                self.after(0, self._desenhar_videos)
            # 8. legendas e montagem
            self._auto_etapa("refazendo as legendas")
            self.local.rodar(["legendas", "--proj", str(self.proj), "--work", str(self.work),
                              "--audio", self.audio], on_prog=self._prog)
            self.local.rodar(["previa", "--proj", str(self.proj), "--work", str(self.work)],
                             on_prog=self._prog)
            self.after(0, self._desenhar_estilo)
            # nome antigo ainda ESCRITO em cena sem pote (lettering, logotipo, site): só avisa
            try:
                self._auto_etapa("procurando o nome antigo escrito nas outras cenas")
                self.local.rodar(["nomes_soltos", "--proj", str(self.proj), "--antigo", antigo,
                                  "--novo", novo], on_prog=self._prog, script="visao.py")
                soltos = self.local.json or []
                if soltos:
                    cenas = sorted({x["plano"] for x in soltos})
                    itens = []
                    for pid in cenas[:8]:
                        x = next(y for y in soltos if y["plano"] == pid)
                        itens.append(f"{fmt_time(x['t'])} “{str(x['texto'])[:28]}”")
                    rel.append(f"ATENÇÃO: o nome antigo ainda aparece escrito em {len(cenas)} cena(s) sem "
                               "pote (marque a cena no passo 3 para trocar): " + ", ".join(itens)
                               + (" ..." if len(cenas) > 8 else ""))
            except JobCancelado:
                raise
            except Exception:
                pass
            self._auto_etapa("montando o vídeo final e o XML")
            stem = Path(self.video).stem
            saida = self.outdir / f"{stem} - pote novo.mp4"
            xml = self.outdir / f"{stem} - pote novo.xml"
            self.local.rodar(["montar", "--proj", str(self.proj), "--work", str(self.work),
                              "--audio", self.audio, "--saida", str(saida), "--xml", str(xml)],
                             on_prog=self._prog)
            rel.append(f"vídeo: {saida.name} · XML: {xml.name}")
        except JobCancelado:
            raise
        except Exception as e:
            erro = erro_curto(e, 300)
            try:
                registrar_erro_cru({"evento": "troca de potes: automático", "erro": str(e)[:500]})
            except Exception:
                pass
        # o que ficou de fora, para a pessoa corrigir à mão nos passos de baixo
        G = self.grupos
        sem_i = sorted(g for g, d in G.items() if not d.get("img_ok") and g not in pular)
        sem_v = sorted(g for g, d in G.items() if d.get("img_ok") and not d.get("aprovado"))
        olhe = sorted(g for g, d in G.items()
                      if "olhe" in (d.get("img_nota") or "") or "olhe" in (d.get("vid_nota") or ""))
        if G:
            rel.append(f"{sum(1 for d in G.values() if d.get('aprovado'))} de {len(G) - len(pular)} grupos trocados")
        if sem_i:
            rel.append("imagem reprovada (ficou com o pote antigo): " + ", ".join(sem_i))
        if sem_v:
            rel.append("vídeo reprovado (ficou com o pote antigo): " + ", ".join(sem_v))
        if olhe:
            rel.append("aprovados com aviso para você olhar: " + ", ".join(olhe))
        M = self._ler("montagem.json", {}) or {}
        if M.get("bordas"):
            rel.append(f"{len(M['bordas'])} borda(s) de cena com quadro fora do lugar (ver Detalhes)")
        try:
            if saldo0 is not None:
                rel.append(f"créditos gastos: {saldo0 - hf.saldo():.0f}")
        except Exception:
            pass
        return {"erro": erro, "rel": rel, "passos": self._auto_fechar_passos(),
                "total": time.time() - ini}

    def _auto_fim(self, r):
        self.auto_btn.configure(state="normal", text="Fazer tudo automático")
        self.barra.set(1)
        self._desenhar_cenas()
        self._desenhar_imagens()
        self._desenhar_videos()
        self._auto_vivo = False
        linhas = list(r.get("rel") or [])
        if r.get("erro"):
            linhas.insert(0, "PAROU: " + r["erro"])
        # o tempo de cada etapa fica na tela até o fim; por último, o total
        passos = self._auto_linhas_passos([(t, 0.0, d) for t, d in (r.get("passos") or [])],
                                          parou=bool(r.get("erro")))
        tempos = (["Tempo de cada etapa:"] + passos) if passos else []
        tempos.append(f"Tempo total: {fmt_dur(r.get('total') or 0)}")
        texto = "Automático — " + " · ".join(linhas) + "\n\n" + "\n".join(tempos)
        self.estado["auto_relatorio"] = texto
        self._salvar()
        self.auto_info.configure(text=texto, text_color=RED if r.get("erro") else GREEN)
        try:
            (self.outdir / f"{Path(self.video).stem} - relatório do automático.txt").write_text(
                "\n".join(linhas + [""] + tempos) + "\n", encoding="utf-8")
        except Exception:
            pass
        if r.get("erro"):
            self._msg("O automático parou: " + r["erro"], RED)
        else:
            self._msg("Automático terminou. Veja o resumo no topo e a pasta de saída.", GREEN)
            M = self._ler("montagem.json", {}) or {}
            if M.get("saida"):
                self.mont_info.configure(text=f"Pronto: {Path(M['saida']).name}", text_color=GREEN)
            open_in_finder(str(self.outdir))

    def _adicionar_antigo(self):
        if len(self.estado.get("antigos", [])) >= 3:
            self._msg("Já tem 3 prints: limpe para trocar.", AMBER)
            return
        p = filedialog.askopenfilename(parent=self, title="Print do pote ANTIGO",
                                       filetypes=[("Imagem", "*.png *.jpg *.jpeg *.webp")])
        if not p:
            return

        def ok(img):
            from PIL import Image
            k = len(self.estado.get("antigos", [])) + 1
            dst = self.proj / f"pote_antigo_{k}.png"
            (img if img is not None else Image.open(p).convert("RGB")).save(dst)
            self.estado.setdefault("antigos", []).append(str(dst))
            self._salvar()
            self._mostrar_potes()
        RecorteDialogo(self, p, ok)

    def _limpar_antigos(self):
        self.estado["antigos"] = []
        self._salvar()
        self._mostrar_potes()

    # -- 3. cenas --------------------------------------------------------------
    def _detectar(self):
        ants = [p for p in self.estado.get("antigos", []) if os.path.exists(p)]
        if not ants:
            self._msg("Adicione pelo menos 1 print do pote antigo.", RED)
            return
        if (self.proj / "planos.json").exists() and not messagebox.askyesno(
                "Achar as cenas", "Já existe uma lista de cenas. Procurar de novo apaga as "
                "marcações feitas à mão. Continuar?", parent=self):
            return

        def t():
            return self.local.rodar(["detectar", "--video", self.video, "--refs", *ants,
                                     "--proj", str(self.proj)], on_prog=self._prog)

        def fim(r):
            self.barra.set(1)
            self._msg("Cenas encontradas. Confira a grade: marque ou desmarque.", GREEN)
            self._desenhar_cenas()
        self._em_fundo(t, fim, "Procurando o pote antigo no vídeo...")

    def _desenhar_cenas(self):
        P = self._ler("planos.json")
        if not P:
            return
        so = bool(self.so_marc.get())
        self._planos_tela = {p["id"]: p for p in P["planos"]}
        marc = [p for p in P["planos"] if p.get("pote")]
        self.cenas_info.configure(text=f"{len(marc)} de {len(P['planos'])} planos marcados · "
                                       f"{sum(p['t1'] - p['t0'] for p in marc):.0f} s com pote")
        # a marcação pode ter mudado fora da tela (detecção nova, modo automático)
        for pid, (cel, _a) in self._cels.get("cenas", {}).items():
            p, v = self._planos_tela.get(pid), self._vars_cena.get(pid)
            if p is not None and v is not None and bool(v.get()) != bool(p.get("pote")):
                v.set(bool(p.get("pote")))
                cel.configure(fg_color="#3d5a4a" if p.get("pote") else GLASS_2)
        self._cenas_itens = [(p["id"], (p["mini"], round(p["t0"], 3), round(p["t1"], 3),
                                        p.get("grupo") if p.get("pote") else None))
                             for p in P["planos"] if p.get("pote") or not so]
        self._cenas_vez = getattr(self, "_cenas_vez", 0) + 1
        self._cenas_passo(0, self._cenas_vez)

    def _cenas_passo(self, ini, vez):
        """Monta a grade de cenas em fatias: 260 cartões de uma vez congelavam
        a janela por segundos. Cartão que já existe só muda de posição."""
        if vez != getattr(self, "_cenas_vez", 0) or not self.winfo_exists():
            return
        itens = self._cenas_itens
        cache = self._cels.setdefault("cenas", {})
        novos, fim = 0, ini
        while fim < len(itens) and novos < 24:
            cid, assin = itens[fim]
            ent = cache.get(cid)
            if ent is None or ent[1] != assin:
                if ent is not None:
                    ent[0].destroy()
                cel = ctk.CTkFrame(self.cenas_grade, fg_color=GLASS_2, corner_radius=R_PNL)
                self._construir_cena(cel, cid)
                ent = cache[cid] = (cel, assin)
                novos += 1
            ent[0].grid(row=fim // 7, column=fim % 7, padx=3, pady=3, sticky="n")
            fim += 1
        if fim < len(itens):
            self.after(12, lambda: self._cenas_passo(fim, vez))
            return
        vis = {cid for cid, _a in itens}
        for cid, (cel, _a) in cache.items():
            if cid not in vis:
                cel.grid_remove()

    def _construir_cena(self, cel, pid):
        p = self._planos_tela[pid]
        cel.configure(fg_color="#3d5a4a" if p.get("pote") else GLASS_2)
        lb = ctk.CTkLabel(cel, text="", image=self._thumb(self.proj / p["mini"], 120))
        lb.pack(padx=4, pady=(4, 0))
        v = tk.BooleanVar(value=bool(p.get("pote")))
        self._vars_cena[pid] = v
        ctk.CTkCheckBox(cel, text=f"{fmt_time(p['t0'])} · {p['t1'] - p['t0']:.1f}s"
                        + (f" · {p['grupo']}" if p.get("grupo") and p.get("pote") else ""),
                        variable=v, width=20, checkbox_width=16, checkbox_height=16,
                        font=ctk.CTkFont(size=10), text_color=TXT,
                        command=lambda c=cel, var=v: self._marcar(pid, var, c)).pack(
            padx=4, pady=4, anchor="w")
        lb.bind("<Button-1>", lambda e, var=v, c=cel: (var.set(not var.get()),
                                                       self._marcar(pid, var, c)))

    def _marcar(self, pid, var, cel):
        if not self._pasta_ok():
            return
        P = self._ler("planos.json")
        for p in P["planos"]:
            if p["id"] == pid:
                p["pote"] = bool(var.get())
        self._gravar("planos.json", P)
        cel.configure(fg_color="#3d5a4a" if var.get() else GLASS_2)
        marc = [p for p in P["planos"] if p.get("pote")]
        self.cenas_info.configure(text=f"{len(marc)} de {len(P['planos'])} planos marcados · "
                                       f"{sum(p['t1'] - p['t0'] for p in marc):.0f} s com pote")

    def _marcar_todas(self, valor: bool):
        """Marca ou desmarca de uma vez as cenas que estão NA TELA (com "Mostrar
        só as marcadas" ligado, são as marcadas; desligado, são todas)."""
        if self.ocupado or not self._pasta_ok():
            return
        P = self._ler("planos.json")
        if not P:
            self._msg("Ache as cenas primeiro (passo 2).", RED)
            return
        na_tela = {cid for cid, _a in self._cenas_itens} or {p["id"] for p in P["planos"]}
        if valor and len(na_tela) > 60 and not bool(self.so_marc.get()):
            if not messagebox.askyesno(
                    "Marcar todas", f"Marcar as {len(na_tela)} cenas do vídeo como cena de pote?\n\n"
                    "Cada grupo marcado gera uma imagem e um vídeo no Higgsfield.", parent=self):
                return
        n = 0
        for p_ in P["planos"]:
            if p_["id"] in na_tela and bool(p_.get("pote")) != valor:
                p_["pote"] = valor
                n += 1
        self._gravar("planos.json", P)
        self._desenhar_cenas()
        self._msg(f"{n} cena(s) {'marcada(s)' if valor else 'desmarcada(s)'}.", GREEN)

    def _aprovar_todas(self, tipo: str, valor: bool):
        """Aprova (ou tira a aprovação de) todas as imagens ou todos os vídeos
        prontos, de uma vez — antes era um clique por cartão."""
        if self.ocupado:
            return
        n = 0
        for g, d in self.grupos.items():
            if tipo == "img":
                if d.get("img") and bool(d.get("img_ok")) != valor:
                    d["img_ok"] = valor
                    if not valor:
                        d["aprovado"] = False
                    n += 1
            elif d.get("img_ok") and d.get("video") and bool(d.get("aprovado")) != valor:
                d["aprovado"] = valor
                n += 1
        self._salvar()
        self._desenhar_imagens()
        self._desenhar_videos()
        oque = "imagem(ns)" if tipo == "img" else "vídeo(s)"
        self._msg(f"{n} {oque} {'aprovado(s)' if valor else 'sem aprovação'}.", GREEN)

    def _cena_para_todos(self, v: str):
        """O mesmo tipo de cena (modelo + movimento) em todos os vídeos que
        ainda não foram gerados."""
        if self.ocupado or v not in CENAS_VIDEO:
            return
        n = 0
        for g, d in self.grupos.items():
            if d.get("img_ok") and not d.get("video") and d.get("cena") != v:
                d["cena"] = v
                d["cena_manual"] = True
                n += 1
        self._salvar()
        self._desenhar_videos()
        self._msg(f"Tipo de cena trocado em {n} vídeo(s) ainda não gerado(s).", GREEN)

    def _confirmar_cenas(self):
        if not self._pasta_ok():
            return
        if not (self.proj / "planos.json").exists():
            self._msg("Ache as cenas primeiro (passo 2).", RED)
            return

        def t():
            self.local.rodar(["quadros", "--proj", str(self.proj)], on_prog=self._prog)
            novos = self._adotar_quadros()
            lidas = 0
            try:
                lidas = self._cenas_bloq()
            except JobCancelado:
                raise
            except Exception as e:            # sem a leitura o fluxo manual segue igual
                registrar_erro_cru({"evento": "troca de potes: ler cenas", "erro": str(e)[:300]})
            return len(novos), lidas

        def fim(r):
            n, lidas = r
            self._desenhar_cenas()
            self._desenhar_imagens()
            self._desenhar_videos()
            extra = f" O app já leu {lidas} cena(s) e escolheu o tipo de vídeo de cada uma." if lidas else ""
            self._msg(f"{n} grupos prontos para gerar as imagens.{extra}", GREEN)
        self._em_fundo(t, fim, "Separando um quadro por grupo e lendo as cenas...")

    # -- 4. imagens ------------------------------------------------------------
    def _params_imagem(self, g):
        antigo, novo = self._nomes()
        desc = (self.estado.get("descricao") or "").strip()
        trocas = [(x, y) for x, y in (g.get("trocas_texto") or []) if x and y and x != y][:6]
        textos = ""
        if trocas:
            textos = (" Replace these texts exactly: "
                      + "; ".join(f"“{x}” becomes “{y}”" for x, y in trocas) + ".")
        lettering = ""
        if g.get("lettering"):
            lettering = (f" Also remove the large graphic text “{g['lettering']}” laid over the "
                         "picture and rebuild what is behind it.")
        nota = ""
        if g.get("img_nota"):
            # tentativa anterior reprovada: diz ao gerador o que consertar
            nota = (" A previous attempt was rejected ("
                    + g["img_nota"].replace("reprovada pela conferência: ", "")[:200]
                    + "): fix exactly that.")
        prompt = PROMPT_TROCA_POTE.format(desc=(": " + desc) if desc else "",
                                          antigo=(antigo + " ") if antigo else "",
                                          novo=(f" “{novo}”") if novo else "",
                                          textos=textos, lettering=lettering, nota=nota)
        return {"model": HF_IMG_MODELO, "quality": "high", "resolution": "2k",
                "aspect_ratio": "9:16", "prompt": prompt,
                "medias": [{"value": g.get("quadro_id", ""), "role": "image"},
                           {"value": self.estado.get("pote_novo_id", ""), "role": "image"}]}

    def _desenhar_imagens(self):
        if not self.grupos:
            self._grade(self.img_grade, "img", [], 3, None)
            self._aviso_grade(self.img_grade, "img",
                              "Confirme as cenas (passo 3) para aparecerem aqui.")
            return
        self._aviso_grade(self.img_grade, "img", "")
        itens = [(g, (d.get("quadro"), d.get("img"), d.get("img_estado", ""), d.get("planos"),
                      d.get("maior"), d.get("img_nota", "")))
                 for g, d in sorted(self.grupos.items())]
        self._grade(self.img_grade, "img", itens, 3, self._construir_img)
        for g, d in self.grupos.items():            # caixas seguem o estado (modo automático)
            v = self._vars_img.get(g)
            if v is not None and bool(v.get()) != bool(d.get("img_ok")):
                v.set(bool(d.get("img_ok")))
        n = len(self.grupos)
        pend = sum(1 for d in self.grupos.values() if not d.get("img"))
        feitas = n - pend
        ok = sum(1 for d in self.grupos.values() if d.get("img_ok"))
        self.img_info.configure(text=f"{feitas}/{n} geradas · {ok} aprovadas · ~6,5 créditos por imagem")
        self.img_btn.configure(text=f"Gerar imagens ({pend})" if pend else "Gerar imagens")

    def _construir_img(self, cel, g):
        d = self.grupos[g]
        topo = ctk.CTkFrame(cel, fg_color="transparent")
        topo.pack(fill="x", padx=6, pady=(6, 0))
        ctk.CTkLabel(topo, text=f"{g} · {d.get('planos', 1)} plano(s) · até {d.get('maior', 0):.1f}s",
                     text_color=TXT, font=ctk.CTkFont(size=11, weight="bold")).pack(side="left")
        par = ctk.CTkFrame(cel, fg_color="transparent")
        par.pack(padx=6, pady=4)
        ctk.CTkLabel(par, text="", image=self._thumb(d["quadro"], 140)).pack(side="left")
        if d.get("img") and os.path.exists(d["img"]):
            lb = ctk.CTkLabel(par, text="", image=self._thumb(d["img"], 140), cursor="hand2")
            lb.pack(side="left", padx=(6, 0))
            lb.bind("<Button-1>", lambda e, p=d["img"]: abrir_arquivo(p))
        else:
            est = d.get("img_estado", "")
            ctk.CTkLabel(par, text=est or "sem imagem", width=140, height=120, fg_color=GLASS_3,
                         text_color=AMBER if est else TXT_DIM, wraplength=130,
                         corner_radius=R_PNL).pack(side="left", padx=(6, 0))
        if d.get("img_nota"):
            self._txt(cel, d["img_nota"], larg=290).pack(anchor="w", padx=6)
        base = ctk.CTkFrame(cel, fg_color="transparent")
        base.pack(fill="x", padx=6, pady=(0, 6))
        if d.get("img"):
            v = tk.BooleanVar(value=bool(d.get("img_ok")))
            self._vars_img[g] = v
            ctk.CTkCheckBox(base, text="Aprovada", variable=v, width=20, checkbox_width=16,
                            checkbox_height=16, font=ctk.CTkFont(size=11), text_color=TXT,
                            command=lambda var=v: self._aprovar_img(g, var)).pack(side="left")
            ctk.CTkButton(base, text="Refazer", width=70, height=24, fg_color=GLASS_3,
                          hover_color=BORDER, text_color=TXT, font=ctk.CTkFont(size=11),
                          command=lambda: self._gerar_imagens([g])).pack(side="right")

    def _aprovar_img(self, g, var):
        self.grupos[g]["img_ok"] = bool(var.get())
        if not var.get():
            self.grupos[g]["aprovado"] = False
        self._salvar()
        self._desenhar_imagens()
        self._desenhar_videos()

    def _gerar_imagens(self, so=None):
        if not self._precisa_hf():
            return
        if not self.estado.get("pote_novo"):
            self._msg("Escolha a imagem do pote novo (passo 2).", RED)
            return
        alvo = so or [g for g, d in sorted(self.grupos.items()) if not d.get("img")]
        if not alvo:
            self._msg("Todas as imagens já foram geradas. Use Refazer na que não ficou boa.", AMBER)
            return
        self.estado["descricao"] = self.desc.get().strip()
        self._salvar()
        hf = self.hf

        def t():
            if not self.estado.get("pote_novo_id"):
                self._prog(0.02, "enviando o pote novo")
                self.estado["pote_novo_id"] = hf.subir(self.estado["pote_novo"])
            custo = hf.custo("imagem", dict(self._params_imagem({"quadro_id": "x"}), medias=[]))
            return custo

        def confirma(custo):
            total = custo * len(alvo)
            if not messagebox.askyesno(
                    "Gerar imagens", f"Gerar {len(alvo)} imagem(ns) no Higgsfield?\n\n"
                    f"Custo estimado: {total:.0f} créditos ({custo:.1f} por imagem).", parent=self):
                return
            self._em_fundo(lambda: self._rodar_imagens(alvo), lambda r: self._fim_lote(r, "imagens"),
                           "Gerando as imagens...")
        self._em_fundo(t, confirma, "Calculando o custo...")

    LEVA = 12          # pedidos abertos ao mesmo tempo no Higgsfield

    def _pedir_imagem(self, g):
        d = self.grupos[g]
        if not d.get("quadro_id"):
            d["quadro_id"] = self.hf.subir(d["quadro"])
        params = self._params_imagem(d)
        try:
            job = self.hf.gerar_imagem(params)
        except ErroDeRede:
            raise
        except ApiError as e:
            if "model" in str(e).lower():
                job = self.hf.gerar_imagem(dict(params, model=HF_IMG_MODELO_RESERVA))
            else:
                raise
        d.update(img_job=job, img_estado="gerando...", img_ok=False, aprovado=False)
        d.pop("img", None)
        d.pop("video", None)          # vídeo feito da imagem antiga não vale mais
        return job

    def _pedir_video(self, g):
        d = self.grupos[g]
        job = self.hf.gerar_video(self._params_video(g))
        d.update(vid_job=job, vid_estado="gerando...", aprovado=False)
        d.pop("video", None)
        return job

    def _rodar_imagens(self, alvo):
        return self._rodar_lote(alvo, "img", ".png", self._pedir_imagem)

    def _rodar_videos(self, alvo):
        return self._rodar_lote(alvo, "vid", ".mp4", self._pedir_video)

    def _rodar_lote(self, alvo, chave, ext, pedir):
        """Pede e espera os resultados em levas; devolve a lista de falhas.

        Uma cena que o Higgsfield recusa, um envio que cai ou um download que
        falha NÃO derruba as outras: a cena é tentada de novo (até 3 vezes) e,
        se não der, fica marcada como falha e o resto segue. No máximo LEVA
        pedidos ficam abertos de cada vez (o Higgsfield recusa pedido demais ao
        mesmo tempo); conforme uns terminam, os próximos entram. O prazo só
        vence se nada andar por 30 minutos."""
        hf = self.hf
        campo = "img" if chave == "img" else "video"
        redesenhar = self._desenhar_imagens if chave == "img" else self._desenhar_videos
        fila, abertos, falhas = list(alvo), {}, []
        tent, tent_baixar = {}, {}
        total = max(1, len(alvo))
        prazo = time.time() + 40 * 60
        pedir_depois = 0.0
        leva = self.LEVA

        def falhou(g, motivo):
            self.grupos[g][f"{chave}_estado"] = ("falhou: " + motivo)[:120]
            falhas.append(f"{g}: {motivo}")

        while (fila or abertos) and time.time() < prazo:
            pediu = False
            while fila and len(abertos) < leva and time.time() >= pedir_depois:
                g = fila.pop(0)
                self._prog((total - len(fila) - len(abertos) - 1) / total * 0.9 + 0.05,
                           f"pedindo {g} ({'imagem' if chave == 'img' else 'vídeo'})")
                try:
                    job = pedir(g)
                except JobCancelado:
                    raise
                except Exception as e:
                    msg = str(e).lower()
                    if re.search(r"insufficient|not enough|out of credits|no credits|saldo", msg):
                        # acabou o crédito: não adianta insistir cena por cena
                        for x in [g] + fila:
                            falhou(x, "créditos insuficientes no Higgsfield")
                        fila = []
                    elif abertos and re.search(r"concurr|too many|queue|rate.?limit|429|simultan|"
                                               r"parallel|busy|capacity|in progress", msg):
                        # o Higgsfield disse que está cheio: este passa a ser o
                        # limite da leva e a cena volta quando um pedido terminar
                        leva = max(1, len(abertos))
                        fila.insert(0, g)
                        pedir_depois = time.time() + 20
                    else:
                        tent[g] = tent.get(g, 0) + 1
                        if tent[g] < 3:
                            fila.append(g)       # rede ou recusa passageira: tenta depois
                            pedir_depois = time.time() + (25 if abertos else 8)
                        else:
                            falhou(g, erro_curto(e, 100))
                    self._salvar()
                    break
                abertos[job] = g
                pediu = True
                self._salvar()
            if pediu:
                self.after(0, redesenhar)
            if not abertos:
                if fila:
                    time.sleep(max(1.0, min(10.0, pedir_depois - time.time())))
                continue
            try:
                st = hf.esperar(list(abertos)[:12])
            except JobCancelado:
                raise
            except Exception:
                time.sleep(10)
                continue
            andou = False
            for job, (status, url, erro) in st.items():
                g = abertos.get(job)
                if not g:
                    continue
                d = self.grupos[g]
                if status == "completed" and url:
                    pasta = self.proj / "grupos" / g
                    n = len(list(pasta.glob(f"{chave}_*{ext}"))) + 1
                    dst = pasta / f"{chave}_{n}{ext}"
                    try:
                        baixar_arquivo(url, dst)
                    except Exception as e:
                        tent_baixar[job] = tent_baixar.get(job, 0) + 1
                        if tent_baixar[job] < 3:
                            continue             # o resultado continua lá: baixa na próxima volta
                        falhou(g, "não deu para baixar o resultado (" + erro_curto(e, 60) + ")")
                        abertos.pop(job)
                        andou = True
                        continue
                    d[campo] = str(dst)
                    d[f"{chave}_estado"] = ""
                    abertos.pop(job)
                    andou = True
                elif status in ("failed", "nsfw", "ip_detected", "canceled", "cancelled"):
                    falhou(g, erro or status)
                    abertos.pop(job)
                    andou = True
            if andou:
                prazo = max(prazo, time.time() + 30 * 60)
            self._salvar()
            feitos = len(alvo) - len(abertos) - len(fila)
            self._prog(0.05 + 0.95 * feitos / total, f"{feitos}/{len(alvo)} prontos")
            self.after(0, redesenhar)
            if abertos and not andou:
                time.sleep(5)
        for job, g in abertos.items():
            self.grupos[g][f"{chave}_estado"] = "demorou demais: tente de novo"
            falhas.append(f"{g}: sem resposta")
        for g in fila:
            self.grupos[g][f"{chave}_estado"] = "não foi pedido a tempo: tente de novo"
            falhas.append(f"{g}: não foi pedido")
        self._salvar()
        self.after(0, redesenhar)
        return falhas

    def _fim_lote(self, falhas, oque):
        self.barra.set(1)
        self._desenhar_imagens()
        self._desenhar_videos()
        if falhas:
            self._msg(f"Algumas {oque} falharam: " + "; ".join(falhas)[:200], AMBER)
        else:
            self._msg(f"Pronto. Confira as {oque} e marque Aprovada/Aprovado.", GREEN)

    # -- 5. vídeos -------------------------------------------------------------
    def _duracao_video(self, g, modelo):
        maior = float(self.grupos[g].get("maior", 5))
        alvo = int(math.ceil(maior + 0.4))
        if modelo == "kling4_0":
            return max(3, min(30, alvo))
        if modelo == "kling3_0":
            return max(3, min(15, alvo))
        if modelo == "seedance_2_5":
            return max(4, min(30, alvo))
        return 6 if alvo <= 6 else 10

    def _params_video(self, g):
        d = self.grupos[g]
        cena = d.get("cena") if d.get("cena") in CENAS_VIDEO else CENA_PADRAO
        modelo, extra, prompt = CENAS_VIDEO[cena]
        cam = CAMERA_CENA.get(cena)
        if cam is not None:                 # None: a cena já tem a câmera dela
            prompt = prompt + " " + (camera_do_original(d.get("mov")) or cam)
        p = {"model": modelo, "aspect_ratio": "9:16", "duration": self._duracao_video(g, modelo),
             "prompt": prompt + SUFIXO_VIDEO,
             "medias": [{"value": d.get("img_job", ""), "role": "start_image"}]}
        p.update(extra)
        if modelo == "kling4_0":
            p["resolution"] = self.estado.get("vid_res", "720p")
        if modelo == "minimax_hailuo":
            p.pop("aspect_ratio", None)
        return p

    def _desenhar_videos(self):
        prontos = [(g, d) for g, d in sorted(self.grupos.items()) if d.get("img_ok")]
        if not prontos:
            self._grade(self.vid_grade, "vid", [], 3, None)
            self._aviso_grade(self.vid_grade, "vid",
                              "Aprove imagens no passo 4 para aparecerem aqui.")
            self.vid_info.configure(text="")
            return
        self._aviso_grade(self.vid_grade, "vid", "")
        itens = [(g, (d.get("img"), d.get("video"), d.get("vid_estado", ""), d.get("cena"),
                      d.get("maior"), d.get("vid_nota", ""), d.get("cena_auto", "")))
                 for g, d in prontos]
        self._grade(self.vid_grade, "vid", itens, 3, self._construir_vid)
        for g, d in prontos:
            v = self._vars_vid.get(g)
            if v is not None and bool(v.get()) != bool(d.get("aprovado")):
                v.set(bool(d.get("aprovado")))
        feitos = sum(1 for _, d in prontos if d.get("video"))
        ok = sum(1 for _, d in prontos if d.get("aprovado"))
        self.vid_info.configure(text=f"{feitos}/{len(prontos)} gerados · {ok} aprovados · "
                                     "clique no vídeo para assistir")

    def _construir_vid(self, cel, g):
        d = self.grupos[g]
        topo = ctk.CTkFrame(cel, fg_color="transparent")
        topo.pack(fill="x", padx=6, pady=(6, 2))
        ctk.CTkLabel(topo, text=g, text_color=TXT,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(side="left")
        om = ctk.CTkOptionMenu(topo, values=list(CENAS_VIDEO), width=210, height=24,
                               fg_color=GLASS_3, button_color=GLASS_3, text_color=TXT,
                               font=ctk.CTkFont(size=10),
                               command=lambda v: self._mudar_cena(g, v))
        om.set(d.get("cena") or CENA_PADRAO)
        om.pack(side="right")
        par = ctk.CTkFrame(cel, fg_color="transparent")
        par.pack(padx=6, pady=4)
        ctk.CTkLabel(par, text="", image=self._thumb(d["img"], 110)).pack(side="left")
        vid = d.get("video")
        if vid and os.path.exists(vid):
            cap = Path(vid).with_suffix(".jpg")
            if not cap.exists():
                try:
                    subprocess.run([FF.exe(), "-v", "error", "-y", "-ss", "1", "-i", vid, "-frames:v", "1",
                                    "-vf", "scale=220:-2", str(cap)], timeout=30,
                                   creationflags=0x08000000 if WINDOWS else 0)
                except Exception:
                    pass
            c = self._thumb(cap, 110) if cap.exists() else None
            lb = ctk.CTkLabel(par, text="" if c else "▶ assistir", image=c, cursor="hand2",
                              width=110, height=190, fg_color=GLASS_3)
            lb.pack(side="left", padx=(6, 0))
            lb.bind("<Button-1>", lambda e, p=vid: abrir_arquivo(p))
        else:
            est = d.get("vid_estado", "")
            ctk.CTkLabel(par, text=est or "sem vídeo", width=110, height=190, fg_color=GLASS_3,
                         text_color=AMBER if est else TXT_DIM, wraplength=100,
                         corner_radius=R_PNL).pack(side="left", padx=(6, 0))
        base = ctk.CTkFrame(cel, fg_color="transparent")
        base.pack(fill="x", padx=6, pady=(0, 6))
        if vid:
            v = tk.BooleanVar(value=bool(d.get("aprovado")))
            self._vars_vid[g] = v
            ctk.CTkCheckBox(base, text="Aprovado", variable=v, width=20, checkbox_width=16,
                            checkbox_height=16, font=ctk.CTkFont(size=11), text_color=TXT,
                            command=lambda var=v: self._aprovar_vid(g, var)).pack(side="left")
            ctk.CTkButton(base, text="Assistir", width=64, height=24, fg_color=GLASS_3,
                          hover_color=BORDER, text_color=TXT, font=ctk.CTkFont(size=11),
                          command=lambda p=vid: abrir_arquivo(p)).pack(side="left", padx=4)
            ctk.CTkButton(base, text="Refazer", width=64, height=24, fg_color=GLASS_3,
                          hover_color=BORDER, text_color=TXT, font=ctk.CTkFont(size=11),
                          command=lambda: self._gerar_videos([g])).pack(side="right")
        modelo = CENAS_VIDEO.get(d.get("cena") or CENA_PADRAO, CENAS_VIDEO[CENA_PADRAO])[0]
        nota = f"{modelo} · {self._duracao_video(g, modelo)} s"
        if d.get("cena_auto"):
            nota += f" · cena lida pela IA: {d['cena_auto']}"
        self._txt(cel, nota, larg=300).pack(anchor="w", padx=6, pady=(0, 2))
        if d.get("vid_nota"):
            self._txt(cel, d["vid_nota"], larg=300).pack(anchor="w", padx=6, pady=(0, 6))

    def _mudar_cena(self, g, v):
        self.grupos[g]["cena"] = v
        self.grupos[g]["cena_manual"] = True      # a leitura automática não mexe mais nesta
        self._salvar()
        self._desenhar_videos()

    def _aprovar_vid(self, g, var):
        self.grupos[g]["aprovado"] = bool(var.get())
        self._salvar()
        self._desenhar_videos()

    def _gerar_videos(self, so=None):
        if not self._precisa_hf():
            return
        alvo = so or [g for g, d in sorted(self.grupos.items()) if d.get("img_ok") and not d.get("video")]
        if not alvo:
            self._msg("Nenhum vídeo pendente. Aprove imagens ou use Refazer.", AMBER)
            return
        hf = self.hf

        def t():
            return sum(hf.custo("video", dict(self._params_video(g), medias=[])) for g in alvo)

        def confirma(total):
            if not messagebox.askyesno(
                    "Gerar vídeos", f"Gerar {len(alvo)} vídeo(s) no Higgsfield?\n\n"
                    f"Custo estimado: {total:.0f} créditos.", parent=self):
                return
            self._em_fundo(lambda: self._rodar_videos(alvo), lambda r: self._fim_lote(r, "vídeos"),
                           "Gerando os vídeos (alguns minutos)...")
        self._em_fundo(t, confirma, "Calculando o custo...")

    # -- 6. legendas e montagem -----------------------------------------------
    def _analisar_legendas(self):
        if not self._pasta_ok():
            return
        if not (self.proj / "planos.json").exists():
            self._msg("Ache e confirme as cenas primeiro.", RED)
            return

        def t():
            self.local.rodar(["legendas", "--proj", str(self.proj), "--work", str(self.work),
                              "--audio", self.audio], on_prog=self._prog)
            return self.local.rodar(["previa", "--proj", str(self.proj), "--work", str(self.work)],
                                    on_prog=self._prog)

        def fim(r):
            self.barra.set(1)
            self._desenhar_estilo()
            self._msg("Confira a prévia: original à esquerda, nova à direita.", GREEN)
        self._em_fundo(t, fim, "Lendo as legendas do vídeo...")

    def _desenhar_estilo(self):
        L = self._ler("legendas.json")
        for w in self.estilo_box.winfo_children():
            w.destroy()
        if not L:
            return
        e = L["estilo"]
        rs = L.get("render", [])
        cob = sum(1 for r in rs if r.get("cobrir"))
        self.leg_info.configure(text=f"{len(L['blocos'])} legendas no vídeo · {len(rs)} serão refeitas "
                                     f"({cob} com o nome antigo fora das cenas de pote)")
        # A legenda refeita copia a ORIGINAL: fonte, tamanho, contorno, sombra,
        # cor, caixa de fundo e número de linhas são medidos no vídeo. Não há o
        # que personalizar (pedido do usuário): os botões de fonte/tamanho/
        # contorno/altura/sombra saíram daqui.
        caixas = sum(1 for b_ in L.get("blocos", []) if (b_.get("estilo") or {}).get("caixa"))
        resumo = (f"Estilo copiado da legenda original: {e.get('fonte', '?')} · {int(e.get('tamanho', 0))} px · "
                  f"contorno {int(e.get('contorno', 0))} px · "
                  f"{'com sombra' if e.get('sombra') else 'sem sombra'} · "
                  f"até {int(e.get('max_linhas', 2))} linha(s)"
                  + (f" · {caixas} legenda(s) com caixa de fundo" if caixas else "")
                  + ". O texto vem do que é falado no áudio.")
        self._txt(self.estilo_box, resumo, TXT, 12, larg=980).pack(anchor="w")
        sobras = L.get("sobras_nome") or []
        if sobras:
            self._txt(self.estilo_box, f"ATENÇÃO: o nome antigo continua em {len(sobras)} legenda(s): "
                      + " | ".join(sobras[:4]), RED, 12, larg=980).pack(anchor="w", pady=(4, 0))
        muda = [r for r in rs if r.get("mudou", r.get("texto") != r.get("original"))]
        if muda:
            self._txt(self.estilo_box, f"Legendas com o nome trocado ({len(muda)}) — confira:",
                      TXT, 12).pack(anchor="w", pady=(10, 2))
            caixa = ctk.CTkTextbox(self.estilo_box, height=min(220, 22 * len(muda) + 12),
                                   fg_color=GLASS_2, text_color=TXT, border_width=0,
                                   font=ctk.CTkFont(size=11), wrap="word")
            caixa.pack(fill="x")
            for r in muda:
                onde = "cobre a antiga" if r.get("cobrir") else "cena de pote"
                caixa.insert("end", f"{fmt_time(r['t0'])}  ({onde})   {r.get('original', '')}   →   "
                                    f"{' / '.join(r.get('linhas') or [r['texto']])}\n")
            caixa.configure(state="disabled")
        prev = self.proj / "previa_legendas.jpg"
        if prev.exists():
            im = self._thumb(prev, 760)
            self.previa_lbl.configure(image=im)

    def _estilo(self, chave, valor, soma=False):
        L = self._ler("legendas.json")
        e = L["estilo"]
        if soma:
            e[chave] = max(0 if chave != "tamanho" else 12, e.get(chave, 0) + valor)
        else:
            e[chave] = valor
        self._gravar("legendas.json", L)

        def t():
            return self.local.rodar(["previa", "--proj", str(self.proj), "--work", str(self.work)])
        self._em_fundo(t, lambda r: (self._desenhar_estilo(), self._msg("Prévia atualizada.", GREEN)),
                       "Atualizando a prévia...")

    def _montar(self):
        if not self._pasta_ok():
            return
        P = self._ler("planos.json")
        if not P:
            self._msg("Ache e confirme as cenas primeiro.", RED)
            return
        if not (self.proj / "legendas.json").exists():
            self._msg("Analise as legendas antes de montar (passo 6).", RED)
            return
        marcados = [p for p in P["planos"] if p.get("pote")]
        sem = [p for p in marcados if not self.grupos.get(p.get("grupo") or "", {}).get("aprovado")]
        if sem and not messagebox.askyesno(
                "Montar", f"{len(sem)} plano(s) marcados ainda não têm vídeo aprovado e vão "
                "ficar com o pote ANTIGO. Montar mesmo assim?", parent=self):
            return
        stem = Path(self.video).stem
        saida = self.outdir / f"{stem} - pote novo.mp4"
        xml = self.outdir / f"{stem} - pote novo.xml"

        def t():
            return self.local.rodar(["montar", "--proj", str(self.proj), "--work", str(self.work),
                                     "--audio", self.audio, "--saida", str(saida), "--xml", str(xml)],
                                    on_prog=self._prog)

        def fim(r):
            self.barra.set(1)
            M = self._ler("montagem.json", {}) or {}
            sv = M.get("sem_video") or []
            extra = (f" · {len(sv)} trecho(s) ficaram com o pote antigo: "
                     + ", ".join(fmt_time(a) for a, _ in sv[:8])) if sv else ""
            self.mont_info.configure(text=f"Pronto: {saida.name} e {xml.name}{extra}",
                                     text_color=GREEN if not sv else AMBER)
            self._msg("Vídeo final pronto.", GREEN)
            open_in_finder(str(self.outdir))
        self._em_fundo(t, fim, "Montando o vídeo final (alguns minutos)...")


def abrir_arquivo(p: str) -> None:
    """Abre no programa padrão (vídeo no player, imagem no visualizador)."""
    try:
        if WINDOWS:
            os.startfile(p)          # noqa: S606
        elif MACOS:
            subprocess.Popen(["open", p])
        else:
            subprocess.Popen(["xdg-open", p])
    except Exception:
        pass


@dataclass
class Job:
    n: int
    photo: str                  # caminho da foto OU nome do avatar da conta
    audio: str
    opts: dict
    avatar_pronto: str = ""     # id do avatar da conta, quando for o caso
    label: str = ""
    status: str = "Na fila"
    done: bool = False
    failed: bool = False
    out_path: str = ""
    row: object = field(default=None, repr=False)
    thumb_img: object = field(default=None, repr=False)
    bar: object = field(default=None, repr=False)
    pct_lbl: object = field(default=None, repr=False)
    web_btn: object = field(default=None, repr=False)
    inv_btn: object = field(default=None, repr=False)   # "Desinverter" (foto invertida)
    bar_anim: bool = False
    cancelled: bool = False
    enviado: bool = False          # o vídeo já foi pedido (a HeyGen já cobra)
    video_id: str = ""
    cancel_btn: object = field(default=None, repr=False)
    progress: float | None = 0.0
    page_url: str = ""
    started: float = 0.0
    eta: float = 0.0
    custo_real: float = 0.0        # diferença de saldo medida depois do render
    # pedido e cobrado, mas a HeyGen parou de responder: nem pronto nem falho
    sem_acompanhamento: bool = False
    # renderizou e foi cobrado, mas o MP4 não chegou: nem pronto nem falho
    download_pendente: bool = False
    # identidade estável: chave do registro em renders.json
    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    dur: float = 0.0               # duração do áudio processado (s)
    retomado: bool = False         # veio de renders.json: só acompanha e baixa
    uso_registrado: bool = False   # o consumo deste vídeo já foi anotado
    chave: str = ""                # chave_render(): mesmo pedido = mesma chave
    interrompido: bool = False     # logout com o vídeo já pago: parar de acompanhar
    # o usuário confirmou "Cancelar mesmo assim" num vídeo já pago: é o único
    # cancelamento que vale depois do envio (o app apaga o vídeo na HeyGen)
    excluir_na_heygen: bool = False
    prazo_s: float = 0.0           # prazo deste acompanhamento (0 = PRAZO_RENDER_S)
    reconferencias: int = 0        # quantas vezes o app já voltou a conferir

    @property
    def parado(self) -> bool:
        """Pedido e cobrado, mas parado do lado de cá (sem resposta da HeyGen
        ou download que não chegou): aviso âmbar, não "Falhou"."""
        return self.sem_acompanhamento or self.download_pendente


# --- motores de voz ----------------------------------------------------------
# Conferido contra a API em 05/10/2026 (pedidos inválidos de propósito, que não
# geram nada): POST /v3/voices/speech aceita `engine` em {starfish, orca,
# elevenlabs, elevenlabs_v3} e, na ElevenLabs, `settings.model_id` em
# {eleven_multilingual_v2, eleven_flash_v2, eleven_flash_v2_5, eleven_turbo_v2_5,
# eleven_v3, eleven_v4}. Estabilidade, semelhança, estilo, speaker boost, pitch
# e volume são RECUSADOS nessa rota ("Extra inputs are not permitted"); só
# existem quando o texto é falado dentro de um vídeo. Fish, Cartesia, Panda e
# Mockingbird não geram áudio por aqui, então saíram da tela.
# Cada geração de voz GASTA crédito (1 crédito num teste de 3 s, em qualquer
# motor), ao contrário do que o app dizia.
# rótulo -> (engine, model_id)
TTS_MOTOR = {
    # HeyGen Voice: o modelo próprio da HeyGen (nov/2026). É o que o site usa
    # por padrão e o único que o MCP fala; os outros saem pela rota REST.
    "HeyGen Voice": ("heygen_voice", "heygen-voice-1"),
    "HeyGen Voice Turbo": ("heygen_voice", "heygen-voice-1-turbo"),
    "Turbo grátis": ("heygen_voice", "heygen-voice-1-turbo-free"),
    "ElevenLabs V4": ("elevenlabs", "eleven_v4"),
    "ElevenLabs V3": ("elevenlabs", "eleven_v3"),
    "Multilingual v2": ("elevenlabs", "eleven_multilingual_v2"),
    "Turbo v2.5": ("elevenlabs", "eleven_turbo_v2_5"),
    "Flash v2.5": ("elevenlabs", "eleven_flash_v2_5"),
    "Orca": ("orca", ""),
    "Starfish": ("starfish", ""),
    "Padrão da voz": ("", ""),
}
TTS_ENGINES = list(TTS_MOTOR)
ENGINE_API = {k: v[0] for k, v in TTS_MOTOR.items()}     # filtro do catálogo
MOTOR_NOME = {"elevenlabs": "ElevenLabs", "elevenlabs_v3": "ElevenLabs V3",
              "orca": "Orca", "starfish": "Starfish", "heygen_voice": "HeyGen Voice"}
TTS_HV = ("HeyGen Voice", "HeyGen Voice Turbo", "Turbo grátis")
# as marcações mais usadas do HeyGen Voice (a lista completa tem centenas:
# developers.heygen.com/docs/voices/heygen-voice-audio-tags)
TTS_TAGS_HV = ["[happy]", "[sad]", "[excited]", "[calm]", "[serious]", "[warm]",
               "[whispers]", "[laughs]", "[sighs]", "[slowly]", "[quickly]"]
HV_NORMALIZAR = {"Automática": "auto", "Ligada": "on", "Desligada": "off"}
VOZ_MODOS = ["Texto para voz", "Voice Changer"]
IDIOMAS_VOZ = {"Português": "pt", "Inglês": "en", "Espanhol": "es",
               "Francês": "fr", "Alemão": "de", "Italiano": "it"}
# os modelos que entendem marcações de emoção entre colchetes
TTS_COM_TAGS = ("ElevenLabs V4", "ElevenLabs V3")
TTS_TAGS = ["[laughs]", "[whispers]", "[sighs]", "[excited]", "[sad]", "[angry]",
            "[curious]"]
TTS_LOCALES = {"Automático": "", "PT-BR": "pt-BR", "EN-US": "en-US", "EN-GB": "en-GB",
               "ES-ES": "es-ES", "ES-MX": "es-MX"}

ENGINE_ICON_BY_LABEL = {"HeyGen Voice": "wave", "HeyGen Voice Turbo": "forward",
                        "Turbo grátis": "zap",
                        "ElevenLabs V4": "zap", "ElevenLabs V3": "spark",
                        "Multilingual v2": "lines", "Turbo v2.5": "forward",
                        "Flash v2.5": "gauge", "Orca": "wave", "Starfish": "star",
                        "Padrão da voz": "wand"}

ENGINE_DESC = {
    "HeyGen Voice": "HeyGen Voice (heygen-voice-1): o modelo de voz próprio da "
                    "HeyGen, o mesmo do site. Fala vozes instantâneas e "
                    "profissionais e entende marcações como [excited] e "
                    "[whispers].",
    "HeyGen Voice Turbo": "HeyGen Voice Turbo: o mesmo modelo, mais rápido. Só "
                          "vozes instantâneas e do catálogo.",
    "Turbo grátis": "HeyGen Voice Turbo Free: não gasta crédito até 30/11/2026. "
                    "Tem limite diário e fila compartilhada, então pode demorar "
                    "ou recusar. Bom para testar o texto.",
    "ElevenLabs V4": "Modelo mais novo da ElevenLabs (eleven_v4). A prévia e o "
                     "MP3 saem por ele. Entende marcações de emoção entre "
                     "colchetes, como [laughs] e [whispers].",
    "ElevenLabs V3": "ElevenLabs v3: o mais expressivo, com emoção, ênfase e "
                     "marcações entre colchetes. Bom para falas curtas e ads.",
    "Multilingual v2": "ElevenLabs Multilingual v2: voz estável, sempre no mesmo "
                       "tom. O padrão para narração longa e VSL.",
    "Turbo v2.5": "ElevenLabs Turbo v2.5: rápido e ainda natural. Bom para "
                  "testar o texto antes da versão final.",
    "Flash v2.5": "ElevenLabs Flash v2.5: o mais rápido, com qualidade um pouco "
                  "menor.",
    "Orca": "Motor próprio da HeyGen, o padrão das vozes do catálogo.",
    "Starfish": "Motor anterior da HeyGen. Era o único disponível para áudio "
                "até setembro de 2026.",
    "Padrão da voz": "Não escolhe motor: a HeyGen usa o que está salvo na "
                     "própria voz.",
}

VSL_LANGS = {"EN": "en", "PT": "pt", "ES": "es"}
VSL_LANG_LABEL = {v: k for k, v in VSL_LANGS.items()}

ASPECTS = ["9:16", "16:9", "4:5", "1:1", "Auto"]
ASPECT_RATIO = {"9:16": (9, 16), "16:9": (16, 9), "4:5": (4, 5), "1:1": (1, 1),
                "Auto": (3, 4)}
ASPECT_API = {"Auto": "auto"}          # os outros vão como estão
ASPECT_HINT = {"9:16": "Reels, Shorts e TikTok", "16:9": "YouTube e apresentações",
               "4:5": "feed do Instagram e Facebook", "1:1": "quadrado",
               "Auto": "mantém a proporção da foto"}
FIT_LABEL = {"Automático": "", "Cobrir": "cover", "Caber": "contain"}
LEGENDA_LABEL = ["Sem legenda", "Arquivo SRT", "Embutida no vídeo"]

SIDEBAR = BG                         # barras de cima e de baixo
OFF = _par("#5E6779")
OFF_FILL = _par("#2A303B")
OFF_BORDER = _par("#343B48")
HEADER_H = 74
BAR_H = 48


# ============================================================================
#  ÍCONES — geometria do conjunto Lucide (ISC License, lucide.dev), desenhada
#  aqui por um mini-renderizador de SVG. Nada de emoji do sistema.
# ============================================================================

LUCIDE_ICONS: dict[str, str] = {"photo": "<rect width=\"18\" height=\"18\" x=\"3\" y=\"3\" rx=\"2\" ry=\"2\" /> <circle cx=\"9\" cy=\"9\" r=\"2\" /> <path d=\"m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21\" />", "mic": "<path d=\"M12 19v3\" /> <path d=\"M19 10v2a7 7 0 0 1-14 0v-2\" /> <rect x=\"9\" y=\"2\" width=\"6\" height=\"13\" rx=\"3\" />", "speaker": "<path d=\"M11 4.702a.705.705 0 0 0-1.203-.498L6.413 7.587A1.4 1.4 0 0 1 5.416 8H3a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2.416a1.4 1.4 0 0 1 .997.413l3.383 3.384A.705.705 0 0 0 11 19.298z\" /> <path d=\"M16 9a5 5 0 0 1 0 6\" /> <path d=\"M19.364 18.364a9 9 0 0 0 0-12.728\" />", "wand": "<path d=\"m21.64 3.64-1.28-1.28a1.21 1.21 0 0 0-1.72 0L2.36 18.64a1.21 1.21 0 0 0 0 1.72l1.28 1.28a1.2 1.2 0 0 0 1.72 0L21.64 5.36a1.2 1.2 0 0 0 0-1.72\" /> <path d=\"m14 7 3 3\" /> <path d=\"M5 6v4\" /> <path d=\"M19 14v4\" /> <path d=\"M10 2v2\" /> <path d=\"M7 8H3\" /> <path d=\"M21 16h-4\" /> <path d=\"M11 3H9\" />", "scissors": "<circle cx=\"6\" cy=\"6\" r=\"3\" /> <path d=\"M8.12 8.12 12 12\" /> <path d=\"M20 4 8.12 15.88\" /> <circle cx=\"6\" cy=\"18\" r=\"3\" /> <path d=\"M14.8 14.8 20 20\" />", "gauge": "<path d=\"m12 14 4-4\" /> <path d=\"M3.34 19a10 10 0 1 1 17.32 0\" />", "clock": "<line x1=\"10\" x2=\"14\" y1=\"2\" y2=\"2\" /> <line x1=\"12\" x2=\"15\" y1=\"14\" y2=\"11\" /> <circle cx=\"12\" cy=\"14\" r=\"8\" />", "padding": "<path d=\"M16 12h6\" /> <path d=\"M8 12H2\" /> <path d=\"M12 2v2\" /> <path d=\"M12 8v2\" /> <path d=\"M12 14v2\" /> <path d=\"M12 20v2\" /> <path d=\"m19 15 3-3-3-3\" /> <path d=\"m5 9-3 3 3 3\" />", "forward": "<path d=\"M12 6a2 2 0 0 1 3.414-1.414l6 6a2 2 0 0 1 0 2.828l-6 6A2 2 0 0 1 12 18z\" /> <path d=\"M2 6a2 2 0 0 1 3.414-1.414l6 6a2 2 0 0 1 0 2.828l-6 6A2 2 0 0 1 2 18z\" />", "play": "<path d=\"M5 5a2 2 0 0 1 3.008-1.728l11.997 6.998a2 2 0 0 1 .003 3.458l-12 7A2 2 0 0 1 5 19z\" />", "pause": "<rect x=\"14\" y=\"3\" width=\"5\" height=\"18\" rx=\"1\" /> <rect x=\"5\" y=\"3\" width=\"5\" height=\"18\" rx=\"1\" />", "folder": "<path d=\"m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2\" />", "plus": "<path d=\"M5 12h14\" /> <path d=\"M12 5v14\" />", "arrow": "<path d=\"M5 12h14\" /> <path d=\"m12 5 7 7-7 7\" />", "refresh": "<path d=\"M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8\" /> <path d=\"M21 3v5h-5\" /> <path d=\"M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16\" /> <path d=\"M8 16H3v5\" />", "star": "<path d=\"M11.525 2.295a.53.53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53.53 0 0 1 .294.904l-3.736 3.638a2.123 2.123 0 0 0-.611 1.878l.882 5.14a.53.53 0 0 1-.771.56l-4.618-2.428a2.122 2.122 0 0 0-1.973 0L6.396 21.01a.53.53 0 0 1-.77-.56l.881-5.139a2.122 2.122 0 0 0-.611-1.879L2.16 9.795a.53.53 0 0 1 .294-.906l5.165-.755a2.122 2.122 0 0 0 1.597-1.16z\" />", "film": "<rect width=\"18\" height=\"18\" x=\"3\" y=\"3\" rx=\"2\" /> <path d=\"M7 3v18\" /> <path d=\"M3 7.5h4\" /> <path d=\"M3 12h18\" /> <path d=\"M3 16.5h4\" /> <path d=\"M17 3v18\" /> <path d=\"M17 7.5h4\" /> <path d=\"M17 16.5h4\" />", "check": "<circle cx=\"12\" cy=\"12\" r=\"10\" /> <path d=\"m9 12 2 2 4-4\" />", "warn": "<path d=\"m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3\" /> <path d=\"M12 9v4\" /> <path d=\"M12 17h.01\" />", "spark": "<path d=\"M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966l5.558-1.051a2 2 0 0 0 1.594-1.594z\" /> <path d=\"M20 2v4\" /> <path d=\"M22 4h-4\" /> <circle cx=\"4\" cy=\"20\" r=\"2\" />", "x": "<path d=\"M18 6 6 18\" /> <path d=\"m6 6 12 12\" />", "grid": "<rect width=\"7\" height=\"7\" x=\"3\" y=\"3\" rx=\"1\" /> <rect width=\"7\" height=\"7\" x=\"14\" y=\"3\" rx=\"1\" /> <rect width=\"7\" height=\"7\" x=\"14\" y=\"14\" rx=\"1\" /> <rect width=\"7\" height=\"7\" x=\"3\" y=\"14\" rx=\"1\" />", "fish": "<path d=\"M6.5 12c.94-3.46 4.94-6 8.5-6 3.56 0 6.06 2.54 7 6-.94 3.47-3.44 6-7 6s-7.56-2.53-8.5-6Z\" /> <path d=\"M18 12v.5\" /> <path d=\"M16 17.93a9.77 9.77 0 0 1 0-11.86\" /> <path d=\"M7 10.67C7 8 5.58 5.97 2.73 5.5c-1 1.5-1 5 .23 6.5-1.24 1.5-1.24 5-.23 6.5C5.58 18.03 7 16 7 13.33\" /> <path d=\"M10.46 7.26C10.2 5.88 9.17 4.24 8 3h5.8a2 2 0 0 1 1.98 1.67l.23 1.4\" /> <path d=\"m16.01 17.93-.23 1.4A2 2 0 0 1 13.8 21H9.5a5.96 5.96 0 0 0 1.49-3.98\" />", "music": "<path d=\"M9 18V5l12-2v13\" /> <circle cx=\"6\" cy=\"18\" r=\"3\" /> <circle cx=\"18\" cy=\"16\" r=\"3\" />", "compass": "<circle cx=\"12\" cy=\"12\" r=\"10\" /> <path d=\"m16.24 7.76-1.804 5.411a2 2 0 0 1-1.265 1.265L7.76 16.24l1.804-5.411a2 2 0 0 1 1.265-1.265z\" />", "lines": "<path d=\"M2 10v3\" /> <path d=\"M6 6v11\" /> <path d=\"M10 3v18\" /> <path d=\"M14 8v7\" /> <path d=\"M18 5v13\" /> <path d=\"M22 10v3\" />", "paw": "<circle cx=\"11\" cy=\"4\" r=\"2\" /> <circle cx=\"18\" cy=\"8\" r=\"2\" /> <circle cx=\"20\" cy=\"16\" r=\"2\" /> <path d=\"M9 10a5 5 0 0 1 5 5v3.5a3.5 3.5 0 0 1-6.84 1.045Q6.52 17.48 4.46 16.84A3.5 3.5 0 0 1 5.5 10Z\" />", "coins": "<path d=\"M13.744 17.736a6 6 0 1 1-7.48-7.48\" /> <path d=\"M15 6h1v4\" /> <path d=\"m6.134 14.768.866-.5 2 3.464\" /> <circle cx=\"16\" cy=\"8\" r=\"6\" />", "zap": "<path d=\"M15.914 4a1.5 1.5 0 00-2.474-1.561l-9 9A1.5 1.5 0 005.5 14h4.002a.5.5 0 01.471.666L8.086 20a1.5 1.5 0 002.475 1.56l9-9A1.5 1.5 0 0018.5 10h-3.997a.5.5 0 01-.472-.667z\" />", "key": "<path d=\"M2.586 17.414A2 2 0 0 0 2 18.828V21a1 1 0 0 0 1 1h3a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h1a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h.172a2 2 0 0 0 1.414-.586l.814-.814a6.5 6.5 0 1 0-4-4z\" /> <circle cx=\"16.5\" cy=\"7.5\" r=\".5\" fill=\"currentColor\" />", "logout": "<path d=\"m16 17 5-5-5-5\" /> <path d=\"M21 12H9\" /> <path d=\"M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4\" />", "globe": "<circle cx=\"12\" cy=\"12\" r=\"10\" /> <path d=\"M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20\" /> <path d=\"M2 12h20\" />", "trash": "<path d=\"M10 11v6\" /> <path d=\"M14 11v6\" /> <path d=\"M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6\" /> <path d=\"M3 6h18\" /> <path d=\"M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2\" />", "user": "<circle cx=\"12\" cy=\"8\" r=\"5\" /> <path d=\"M20 21a8 8 0 0 0-16 0\" />", "wave": "<path d=\"M2 13a2 2 0 0 0 2-2V7a2 2 0 0 1 4 0v13a2 2 0 0 0 4 0V4a2 2 0 0 1 4 0v13a2 2 0 0 0 4 0v-4a2 2 0 0 1 2-2\" />", "ratio": "<rect width=\"12\" height=\"20\" x=\"6\" y=\"2\" rx=\"2\" /> <rect width=\"20\" height=\"12\" x=\"2\" y=\"6\" rx=\"2\" />", "crop": "<path d=\"M6 2v14a2 2 0 0 0 2 2h14\" /> <path d=\"M18 22V8a2 2 0 0 0-2-2H2\" />", "loader": "<path d=\"M12 2v4\" /> <path d=\"m16.2 7.8 2.9-2.9\" /> <path d=\"M18 12h4\" /> <path d=\"m16.2 16.2 2.9 2.9\" /> <path d=\"M12 18v4\" /> <path d=\"m4.9 19.1 2.9-2.9\" /> <path d=\"M2 12h4\" /> <path d=\"m4.9 4.9 2.9 2.9\" />"}

ICON_ALIAS = {"bubbles": "padding", "iv": "spark"}

# ícones extras (mesma origem Lucide)
LUCIDE_ICONS["bird"] = ("<path d=\"M16 7h.01\" /> <path d=\"M3.4 18H12a8 8 0 0 0 "
                        "8-8V7a4 4 0 0 0-7.28-2.3L2 20\" /> <path d=\"m20 7 2 .5-2 "
                        ".5\" /> <path d=\"M10 18v3\" /> <path d=\"M14 17.75V21\" /> "
                        "<path d=\"M7 18a6 6 0 0 0 3.84-10.61\" />")
LUCIDE_ICONS["replace"] = ("<path d=\"M14 4a1 1 0 0 1 1-1h5a1 1 0 0 1 1 1v5a1 1 "
                           "0 0 1-1 1h-5a1 1 0 0 1-1-1z\" /> <path d=\"M3 14a1 1 0 "
                           "0 1 1-1h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1H4a1 1 0 0 "
                           "1-1-1z\" /> <path d=\"M14 14a2 2 0 0 0 2 2\" /> <path "
                           "d=\"M4 4a2 2 0 0 1 2-2\" /> <path d=\"m8 8-2 2 2 2\" /> "
                           "<path d=\"M6 10h8\" /> <path d=\"m16 20 2-2-2-2\" /> "
                           "<path d=\"M10 18h8\" />")
LUCIDE_ICONS["info"] = ("<circle cx=\"12\" cy=\"12\" r=\"10\" /> <path d=\"M12 "
                        "16v-4\" /> <path d=\"M12 8h.01\" />")
LUCIDE_ICONS["download"] = ("<path d=\"M12 15V3\" /> <path d=\"M21 15v4a2 2 0 0 "
                            "1-2 2H5a2 2 0 0 1-2-2v-4\" /> <path d=\"m7 10 5 5 "
                            "5-5\" />")
LUCIDE_ICONS["captions"] = ("<rect width=\"18\" height=\"14\" x=\"3\" y=\"5\" "
                            "rx=\"2\" ry=\"2\" /> <path d=\"M7 15h4M15 15h2M7 "
                            "11h2M13 11h4\" />")
LUCIDE_ICONS["search"] = ("<circle cx=\"11\" cy=\"11\" r=\"8\" /> <path d=\"m21 "
                          "21-4.3-4.3\" />")

_ICON_CACHE: dict = {}
ICON_ERRO = ""          # motivo, quando o desenho dos ícones falha
_PHOTO_REFS: list = []  # segura as imagens para o Tk não descartá-las


def photo_tk(img):
    """PhotoImage puro do Tk (é o que um tk.Canvas aceita)."""
    try:
        buf = io.BytesIO()
        img.save(buf, "PNG")
        foto = tk.PhotoImage(data=base64.b64encode(buf.getvalue()).decode())
        _PHOTO_REFS.append(foto)
        return foto
    except Exception:
        return None


def photo_from_pil(img, size=None, master=None):
    """Transforma uma imagem do Pillow em imagem do Tk.

    Preferimos o CTkImage. Quando o PIL.ImageTk não carrega (acontece quando o
    Pillow foi compilado contra outro Tcl/Tk — o erro de dlopen), caímos para o
    PhotoImage puro do Tk alimentado com PNG em base64, que o Tk 8.6 lê nativo.
    Assim os ícones aparecem mesmo com o Pillow "meio quebrado".
    """
    global ICON_ERRO
    if size:
        img = img.resize(size)
    try:
        return ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
    except Exception as exc:
        if not ICON_ERRO:
            ICON_ERRO = f"{type(exc).__name__}: {str(exc)[:120]}"
    try:
        buf = io.BytesIO()
        img.save(buf, "PNG")
        foto = tk.PhotoImage(master=master,
                             data=base64.b64encode(buf.getvalue()).decode())
        _PHOTO_REFS.append(foto)
        return foto
    except Exception as exc:
        if not ICON_ERRO:
            ICON_ERRO = f"{type(exc).__name__}: {str(exc)[:120]}"
        return None

# texto de reserva: se o Pillow não puder desenhar, ao menos aparece um símbolo
ICON_TEXTO = {
    "photo": "▣", "mic": "🎙", "speaker": "▶", "wand": "✦", "scissors": "✂",
    "gauge": "◔", "clock": "◷", "padding": "↔", "bubbles": "↔", "forward": "»",
    "play": "▶", "pause": "❚❚", "folder": "▤", "plus": "+", "arrow": "→",
    "refresh": "↻", "star": "★", "starfish": "★", "film": "▦", "check": "✓",
    "warn": "!", "spark": "✦", "x": "✕", "grid": "▦", "fish": "≈", "music": "♪",
    "compass": "◎", "lines": "|||", "paw": "❀", "coins": "◉", "zap": "⚡",
    "key": "⚿", "logout": "⇥", "globe": "◍", "trash": "🗑", "user": "☺",
    "wave": "∿", "ratio": "▭", "crop": "⌗", "loader": "◌", "iv": "IV",
    "bird": "❯", "replace": "⇄", "info": "i", "download": "↓", "captions": "▤",
    "search": "⌕",
}
_NUM_RE = re.compile(r"[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?")


def _nums(txt: str) -> list[float]:
    return [float(x) for x in _NUM_RE.findall(txt)]


def _arc_points(x0, y0, rx, ry, phi, large, sweep, x1, y1, steps=18):
    """Arco elíptico SVG -> lista de pontos (algoritmo do apêndice F.6.5)."""
    if rx == 0 or ry == 0 or (x0 == x1 and y0 == y1):
        return [(x1, y1)]
    phi = math.radians(phi)
    cos_p, sin_p = math.cos(phi), math.sin(phi)
    dx2, dy2 = (x0 - x1) / 2.0, (y0 - y1) / 2.0
    x1p = cos_p * dx2 + sin_p * dy2
    y1p = -sin_p * dx2 + cos_p * dy2
    rx, ry = abs(rx), abs(ry)
    lam = (x1p ** 2) / (rx ** 2) + (y1p ** 2) / (ry ** 2)
    if lam > 1:
        k = math.sqrt(lam)
        rx, ry = rx * k, ry * k
    num = max(0.0, rx ** 2 * ry ** 2 - rx ** 2 * y1p ** 2 - ry ** 2 * x1p ** 2)
    den = rx ** 2 * y1p ** 2 + ry ** 2 * x1p ** 2
    co = math.sqrt(num / den) if den else 0.0
    if large == sweep:
        co = -co
    cxp = co * rx * y1p / ry
    cyp = -co * ry * x1p / rx
    cx = cos_p * cxp - sin_p * cyp + (x0 + x1) / 2.0
    cy = sin_p * cxp + cos_p * cyp + (y0 + y1) / 2.0

    def ang(ux, uy, vx, vy):
        dot = ux * vx + uy * vy
        n = math.hypot(ux, uy) * math.hypot(vx, vy)
        a = math.acos(max(-1.0, min(1.0, dot / n))) if n else 0.0
        return -a if (ux * vy - uy * vx) < 0 else a

    th1 = ang(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dth = ang((x1p - cxp) / rx, (y1p - cyp) / ry,
              (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not sweep and dth > 0:
        dth -= 2 * math.pi
    elif sweep and dth < 0:
        dth += 2 * math.pi
    pts = []
    for i in range(1, steps + 1):
        t = th1 + dth * i / steps
        px = cx + rx * math.cos(t) * cos_p - ry * math.sin(t) * sin_p
        py = cy + rx * math.cos(t) * sin_p + ry * math.sin(t) * cos_p
        pts.append((px, py))
    return pts


def _bez(p0, p1, p2, p3, steps=14):
    out = []
    for i in range(1, steps + 1):
        t = i / steps
        u = 1 - t
        out.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0]
                    + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1]
                    + t ** 3 * p3[1]))
    return out


def _parse_path(d: str) -> list[list[tuple[float, float]]]:
    """Converte um atributo `d` em polilinhas (scanner por cursor: trata flags
    de arco colados, ex. "a1.5 1.5 0 00-2.4-1.5")."""
    i, n = 0, len(d)
    subs: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    x = y = sx = sy = 0.0
    prev_ctrl = None
    cmd = ""

    def skip():
        nonlocal i
        while i < n and d[i] in " ,\t\r\n":
            i += 1

    def num() -> float:
        nonlocal i
        skip()
        m = _NUM_RE.match(d, i)
        if not m:
            raise ValueError("número esperado")
        i = m.end()
        return float(m.group(0))

    def flag() -> int:
        nonlocal i
        skip()
        ch = d[i]
        i += 1
        return 1 if ch == "1" else 0

    while True:
        skip()
        if i >= n:
            break
        if d[i].isalpha():
            cmd = d[i]
            i += 1
            skip()
        if not cmd:
            break
        rel = cmd.islower()
        C = cmd.upper()
        try:
            if C == "M":
                vx, vy = num(), num()
                x, y = (x + vx, y + vy) if rel else (vx, vy)
                if len(cur) > 1:
                    subs.append(cur)
                cur = [(x, y)]
                sx, sy = x, y
                cmd = "l" if rel else "L"
                prev_ctrl = None
            elif C == "L":
                vx, vy = num(), num()
                x, y = (x + vx, y + vy) if rel else (vx, vy)
                cur.append((x, y))
                prev_ctrl = None
            elif C == "H":
                vx = num()
                x = x + vx if rel else vx
                cur.append((x, y))
                prev_ctrl = None
            elif C == "V":
                vy = num()
                y = y + vy if rel else vy
                cur.append((x, y))
                prev_ctrl = None
            elif C in ("C", "S"):
                if C == "C":
                    a, b = num(), num()
                    p1 = (x + a, y + b) if rel else (a, b)
                else:
                    p1 = (2 * x - prev_ctrl[0], 2 * y - prev_ctrl[1]) if prev_ctrl \
                        else (x, y)
                c2, d2 = num(), num()
                e, f = num(), num()
                p2 = (x + c2, y + d2) if rel else (c2, d2)
                p3 = (x + e, y + f) if rel else (e, f)
                cur.extend(_bez((x, y), p1, p2, p3))
                prev_ctrl = p2
                x, y = p3
            elif C in ("Q", "T"):
                if C == "Q":
                    a, b = num(), num()
                    q = (x + a, y + b) if rel else (a, b)
                else:
                    q = (2 * x - prev_ctrl[0], 2 * y - prev_ctrl[1]) if prev_ctrl \
                        else (x, y)
                e, f = num(), num()
                p3 = (x + e, y + f) if rel else (e, f)
                p1 = (x + 2 / 3 * (q[0] - x), y + 2 / 3 * (q[1] - y))
                p2 = (p3[0] + 2 / 3 * (q[0] - p3[0]), p3[1] + 2 / 3 * (q[1] - p3[1]))
                cur.extend(_bez((x, y), p1, p2, p3))
                prev_ctrl = q
                x, y = p3
            elif C == "A":
                rx, ry, rot = num(), num(), num()
                large, sweep = flag(), flag()
                ex, ey = num(), num()
                nx, ny = (x + ex, y + ey) if rel else (ex, ey)
                cur.extend(_arc_points(x, y, rx, ry, rot, large, sweep, nx, ny))
                x, y = nx, ny
                prev_ctrl = None
            elif C == "Z":
                cur.append((sx, sy))
                if len(cur) > 1:
                    subs.append(cur)
                cur = [(sx, sy)]
                x, y = sx, sy
                prev_ctrl = None
            else:
                break
        except (ValueError, IndexError):
            break
    if len(cur) > 1:
        subs.append(cur)
    return subs


def _shapes(body: str) -> list[list[tuple[float, float]]]:
    """Converte o corpo do SVG (rect/circle/line/path) em polilinhas."""
    polys: list[list[tuple[float, float]]] = []
    for tag in re.findall(r"<(\w+)([^>]*)/?>", body):
        name, attrs = tag
        get = lambda k, dv=0.0: float(re.search(rf'{k}="([-\d.]+)"', attrs).group(1)) \
            if re.search(rf'{k}="([-\d.]+)"', attrs) else dv
        if name == "circle":
            cx, cy, r = get("cx"), get("cy"), get("r")
            polys.append([(cx + r * math.cos(a * math.pi / 24),
                           cy + r * math.sin(a * math.pi / 24)) for a in range(49)])
        elif name == "line":
            polys.append([(get("x1"), get("y1")), (get("x2"), get("y2"))])
        elif name == "rect":
            x, y = get("x"), get("y")
            w, h = get("width"), get("height")
            rr = min(get("rx", 0.0) or 0.0, w / 2, h / 2)
            if rr <= 0:
                polys.append([(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)])
            else:
                pts = []
                corners = ((x + w - rr, y + rr, -90), (x + w - rr, y + h - rr, 0),
                           (x + rr, y + h - rr, 90), (x + rr, y + rr, 180))
                for cx, cy, a0 in corners:
                    for k in range(9):
                        a = math.radians(a0 + k * 90 / 8)
                        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
                pts.append(pts[0])
                polys.append(pts)
        elif name == "path":
            m = re.search(r'd="([^"]+)"', attrs)
            if m:
                polys.extend(_parse_path(m.group(1)))
    return polys


def icon(name: str, size: int = 18, color="#ffffff"):
    """Ícone Lucide desenhado como CTkImage (cacheado).

    `color` pode ser o par (claro, escuro): aí o ícone sai com as duas
    variantes dentro de um CTkImage, e a troca de tema muda o desenho sozinha.
    """
    key = (name, size, color)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    body = LUCIDE_ICONS.get(ICON_ALIAS.get(name, name)) or LUCIDE_ICONS.get(name)
    if body is None:
        return None
    try:
        from PIL import Image, ImageDraw

        def desenhar(c: str):
            SS = 4
            s = size * SS
            img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            k = s / 24.0
            lw = max(2, int(round(1.9 * k)))
            r = lw / 2.0
            for poly in _shapes(body):
                pts = [(px * k, py * k) for px, py in poly]
                if len(pts) >= 2:
                    d.line(pts, fill=c, width=lw, joint="curve")
                for px, py in (pts[0], pts[-1]):
                    d.ellipse([px - r, py - r, px + r, py + r], fill=c)
            return img.resize((size, size), Image.LANCZOS)

        img_out = None
        if isinstance(color, (tuple, list)):
            try:
                claro, escuro = desenhar(color[0]), desenhar(color[1])
                img_out = ctk.CTkImage(light_image=claro, dark_image=escuro,
                                       size=claro.size)
            except Exception:
                img_out = None
        if img_out is None:
            img_out = photo_from_pil(desenhar(cor(color)))
        _ICON_CACHE[key] = img_out
        return img_out
    except Exception:
        return None



# marca D1 (PNG embutido em base64, fundo transparente)
D1_MARK_B64 = (
    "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")


def d1_mark(size: int):
    """Devolve a marca D1 como CTkImage no tamanho pedido."""
    key = ("d1", size)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(base64.b64decode(D1_MARK_B64))).convert("RGBA")
        img = img.resize((size, size), Image.LANCZOS)
        out = photo_from_pil(img)
        _ICON_CACHE[key] = out
        return out
    except Exception as exc:
        global ICON_ERRO
        if not ICON_ERRO:
            ICON_ERRO = f"{type(exc).__name__}: {exc}"
        return None


# ============================================================================
#  Widgets
# ============================================================================

class Tooltip:
    """Balão de texto que aparece ao pousar o mouse sobre um widget.

    O CustomTkinter não tem tooltip; este usa um Toplevel sem moldura, que
    abre logo abaixo do widget depois de um pequeno atraso e some ao sair.
    """

    def __init__(self, widget, text: str, delay: int = 350, largura: int = 300):
        self.widget, self.text, self.delay, self.largura = widget, text, delay, largura
        self.win = None
        self._lbl = None                 # rótulo do balão aberto (set_text atualiza)
        self._job = None
        for seq, fn in (("<Enter>", self._enter), ("<Leave>", self._leave),
                        ("<ButtonPress>", self._leave)):
            try:
                widget.bind(seq, fn, add="+")
            except Exception:
                pass

    def set_text(self, text: str):
        """Troca o texto. Vazio esvazia de verdade: cancela o balão que ia abrir
        e fecha o que está aberto. Com o balão aberto, o texto novo aparece
        nele na hora (sem isso ficava o número velho até tirar o mouse)."""
        if text == self.text:
            return
        self.text = text
        if not text:
            self._cancel()
            self._hide()
        elif self.win is not None and self._lbl is not None:
            try:
                self._lbl.configure(text=text)
            except Exception:
                self._hide()

    def _enter(self, _e=None):
        self._cancel()
        self._job = self.widget.after(self.delay, self._show)

    def _leave(self, _e=None):
        self._cancel()
        self._hide()

    def _cancel(self):
        if self._job:
            try:
                self.widget.after_cancel(self._job)
            except Exception:
                pass
            self._job = None

    def _show(self):
        if self.win is not None or not self.text:
            return
        try:
            x = self.widget.winfo_rootx()
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
            win = tk.Toplevel(self.widget)
            win.overrideredirect(True)
            try:
                win.attributes("-topmost", True)
            except Exception:
                pass
            win.configure(bg=cor(BORDER))
            lbl = tk.Label(win, text=self.text, bg=cor(GLASS), fg=cor(TXT),
                           font=(FONTE, 11), wraplength=self.largura,
                           justify="left", padx=10, pady=7)
            lbl.pack(padx=1, pady=1)
            win.geometry(f"+{x}+{y}")
            self.win, self._lbl = win, lbl
        except Exception:
            self.win, self._lbl = None, None

    def _hide(self):
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
        self.win, self._lbl = None, None

def ic_lbl(master, name, size=18, color=TXT, pad=(0, 7)):
    """Rótulo só com ícone. A caixa fica maior que o ícone para não cortar."""
    im = icon(name, size, color)
    lb = ctk.CTkLabel(master, text="" if im is not None
                      else ICON_TEXTO.get(name, "•"), image=im,
                      text_color=color, width=size + 10, height=size + 10,
                      font=ctk.CTkFont(size=max(11, size - 3)))
    if pad is not None:
        lb.pack(side="left", padx=pad)
    return lb


class IconLabel(ctk.CTkFrame):
    """Ícone + texto lado a lado."""

    def __init__(self, master, ic, text, size=18, color=TXT, bold=True, fsize=13):
        super().__init__(master, fg_color="transparent")
        ic_lbl(self, ic, size, color)
        # título de bloco: rótulo mono em caixa alta, como nos painéis do
        # Editor de Overlay; texto corrido (bold=False) segue na fonte normal
        if bold:
            ctk.CTkLabel(self, text=text.upper(), text_color=color,
                         font=f_mono(max(11, fsize - 2))).pack(side="left")
        else:
            ctk.CTkLabel(self, text=text, text_color=color,
                         font=ctk.CTkFont(size=fsize)).pack(side="left")


class Chip(ctk.CTkButton):
    """Botão-pílula selecionável (substitui o segmented button)."""

    def __init__(self, master, text, on_click, ic="", width=0, height=28):
        self._on = on_click
        self._text = text
        super().__init__(master, text=text, height=height,
                         width=width or max(48, len(text) * 7 + 22),
                         corner_radius=R_CTRL, fg_color=GLASS_2,
                         hover_color=GLASS_3, text_color=TXT, border_width=1,
                         border_color=LINE_STRONG,
                         font=ctk.CTkFont(size=12),
                         image=icon(ic, 13, TXT) if ic else None,
                         compound="left", command=lambda: on_click(text))
        self._ic = ic

    def mark(self, active: bool):
        """Como o botão ligado do Editor de Overlay: o selecionado ganha
        contorno e texto no destaque sobre um fundo leve; os outros ficam na
        cor dos controles."""
        self._active = active
        self.configure(
            fg_color=CHIP_ON if active else GLASS_2,
            text_color=CHIP_ON_TXT if active else TXT,
            border_color=ACCENT if active else LINE_STRONG,
            hover_color=CHIP_ON if active else GLASS_3,
            image=icon(self._ic, 15, CHIP_ON_TXT if active else TXT)
            if self._ic else None)

    def dim(self, off: bool, active: bool = False):
        """Estado apagado (controle indisponível no motor escolhido)."""
        if not off:
            self.mark(active)
            return
        self.configure(fg_color=OFF_FILL if active else GLASS,
                       text_color=OFF, hover_color=OFF_FILL,
                       border_color=OFF if active else OFF_BORDER,
                       image=icon(self._ic, 15, OFF) if self._ic else None)


class ChipGroup(ctk.CTkFrame):
    """Grupo de chips exclusivo, com quebra de linha automática."""

    def __init__(self, master, values, value, on_change, icons=None, per_row=99):
        super().__init__(master, fg_color="transparent")
        self.on_change = on_change
        self.value = value
        self.enabled = True
        self.bloqueados: set = set()
        self.chips: dict[str, Chip] = {}
        icons = icons or {}
        row = None
        # per_row pode ser uma lista com o tamanho de cada linha (3, 5, 3)
        quebras = set()
        if isinstance(per_row, (tuple, list)):
            pos = 0
            for n in per_row:
                quebras.add(pos)
                pos += n
        for i, v in enumerate(values):
            if (i in quebras) if quebras else (i % per_row == 0):
                row = ctk.CTkFrame(self, fg_color="transparent")
                row.pack(anchor="w", pady=2)
            ch = Chip(row, v, self._pick, ic=icons.get(v, ""))
            ch.pack(side="left", padx=(0, 6))
            self.chips[v] = ch
        self._paint()

    def _pick(self, v):
        if not self.enabled or v in self.bloqueados:
            return
        self.value = v
        self._paint()
        self.on_change(v)

    def _paint(self):
        for v, ch in self.chips.items():
            if v in self.bloqueados:
                ch.dim(True)
            else:
                ch.mark(v == self.value)

    def set(self, v):
        if v in self.chips:
            self.value = v
            self._paint()

    def set_enabled(self, on: bool):
        """Desliga o grupo e deixa os chips apagados (Avatar III)."""
        self.enabled = on
        for v, ch in self.chips.items():
            ch.configure(state="normal" if on else "disabled")
            ch.dim(not on or v in self.bloqueados, active=(v == self.value))

    def bloquear(self, valores=()):
        """Apaga só alguns chips (opção que não vale no contexto atual); os
        outros seguem clicáveis."""
        self.bloqueados = set(valores)
        if self.enabled:
            self._paint()

    def get(self):
        return self.value


class AspectPreview(ctk.CTkFrame):
    """Miniatura da proporção escolhida (retângulo simples, sem texto)."""

    def __init__(self, master, size=34):
        super().__init__(master, fg_color="transparent", width=size + 8,
                         height=size + 6)
        self.size = size
        self.canvas = tk.Canvas(self, width=size + 8, height=size + 6,
                                bg=cor(GLASS), highlightthickness=0, bd=0)
        self.canvas.pack()
        self.aspect = "9:16"
        self.set("9:16")

    def set(self, aspect: str):
        self.aspect = aspect
        w_r, h_r = ASPECT_RATIO.get(aspect, (9, 16))
        s = self.size
        if w_r >= h_r:
            w, h = s, s * h_r / w_r
        else:
            h, w = s, s * w_r / h_r
        cx, cy = (s + 8) / 2, (s + 6) / 2
        c = self.canvas
        c.configure(bg=cor(GLASS))
        c.delete("all")
        c.create_rectangle(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2,
                           outline=cor(CYAN), width=2, fill=cor(GLASS_3))


class Calendario(ctk.CTkFrame):
    """Calendário simples para escolher um dia ou um intervalo de dias.

    Primeiro clique marca o início, segundo marca o fim; clicar de novo começa
    uma seleção nova.
    """

    MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
             "agosto", "setembro", "outubro", "novembro", "dezembro"]
    SEMANA = ["S", "T", "Q", "Q", "S", "S", "D"]

    def __init__(self, master, ao_mudar=lambda: None):
        super().__init__(master, fg_color=GLASS, corner_radius=R_PNL, border_width=1,
                         border_color=BORDER)
        self.ao_mudar = ao_mudar
        hoje = datetime.date.today()
        self.ano, self.mes = hoje.year, hoje.month
        self.ini: datetime.date | None = None
        self.fim: datetime.date | None = None

        topo = ctk.CTkFrame(self, fg_color="transparent")
        topo.pack(fill="x", padx=14, pady=(12, 4))
        ctk.CTkButton(topo, text="‹", width=28, height=26, fg_color=GLASS_2,
                      hover_color=GLASS_3, text_color=TXT,
                      command=lambda: self._muda_mes(-1)).pack(side="left")
        self.titulo = ctk.CTkLabel(topo, text="", text_color=TXT, width=150,
                                   font=ctk.CTkFont(size=12, weight="bold"))
        self.titulo.pack(side="left", padx=6)
        ctk.CTkButton(topo, text="›", width=28, height=26, fg_color=GLASS_2,
                      hover_color=GLASS_3, text_color=TXT,
                      command=lambda: self._muda_mes(1)).pack(side="left")
        self.resumo = ctk.CTkLabel(topo, text="Escolha o dia inicial",
                                   text_color=TXT_DIM,
                                   font=ctk.CTkFont(size=11))
        self.resumo.pack(side="left", padx=12)
        ctk.CTkButton(topo, text="Limpar", width=64, height=26, fg_color=GLASS_2,
                      hover_color=GLASS_3, text_color=TXT_DIM,
                      font=ctk.CTkFont(size=11),
                      command=self._limpar).pack(side="right")

        self.grade = ctk.CTkFrame(self, fg_color="transparent")
        self.grade.pack(fill="x", padx=14, pady=(0, 12))
        self._desenha()

    def _muda_mes(self, delta: int):
        m = self.mes + delta
        self.ano += (m - 1) // 12
        self.mes = (m - 1) % 12 + 1
        self._desenha()

    def _limpar(self):
        self.ini = self.fim = None
        self.resumo.configure(text="Escolha o dia inicial")
        self._desenha()
        self.ao_mudar()

    def _clique(self, dia: datetime.date):
        if self.ini is None or self.fim is not None:
            self.ini, self.fim = dia, None
        elif dia < self.ini:
            self.ini, self.fim = dia, self.ini
        else:
            self.fim = dia
        if self.fim:
            self.resumo.configure(text=f"{self.ini.strftime('%d/%m')} "
                                       f"até {self.fim.strftime('%d/%m')}")
        else:
            self.resumo.configure(text=f"De {self.ini.strftime('%d/%m')} · "
                                       "escolha o fim")
        self._desenha()
        self.ao_mudar()

    def _desenha(self):
        for w in self.grade.winfo_children():
            w.destroy()
        self.titulo.configure(text=f"{self.MESES[self.mes - 1]} {self.ano}")

        cab = ctk.CTkFrame(self.grade, fg_color="transparent")
        cab.pack(fill="x")
        for nome in self.SEMANA:
            ctk.CTkLabel(cab, text=nome, width=34, text_color=TXT_DIM,
                         font=ctk.CTkFont(size=10)).pack(side="left")

        hoje = datetime.date.today()
        for semana in calendar.Calendar(firstweekday=0).monthdatescalendar(
                self.ano, self.mes):
            linha = ctk.CTkFrame(self.grade, fg_color="transparent")
            linha.pack(fill="x", pady=1)
            for dia in semana:
                fora = dia.month != self.mes
                dentro = bool(self.ini and self.fim and self.ini <= dia <= self.fim)
                ponta = dia in (self.ini, self.fim) and dia is not None
                fundo = (ACCENT if ponta else GLASS_3 if dentro else "transparent")
                texto_cor = (INK if ponta else
                             OFF if fora else TXT if not dentro else CYAN)
                b = ctk.CTkButton(linha, text=str(dia.day), width=34, height=26,
                                  corner_radius=R_CTRL, fg_color=fundo,
                                  hover_color=GLASS_2, text_color=texto_cor,
                                  border_width=1 if dia == hoje else 0,
                                  border_color=CYAN,
                                  font=ctk.CTkFont(size=11),
                                  command=lambda d=dia: self._clique(d))
                b.pack(side="left")

    # -- leitura ----------------------------------------------------------
    def intervalo(self) -> tuple[float, float]:
        if not self.ini:
            return 0.0, 0.0
        fim = self.fim or self.ini
        i = datetime.datetime.combine(self.ini, datetime.time.min).timestamp()
        f = datetime.datetime.combine(fim, datetime.time.max).timestamp()
        return i, f

    def rotulo(self) -> str:
        if not self.ini:
            return "período personalizado"
        if not self.fim or self.fim == self.ini:
            return self.ini.strftime("%d/%m/%Y")
        return (f"{self.ini.strftime('%d/%m')} a "
                f"{self.fim.strftime('%d/%m/%Y')}")


class CreditBar(ctk.CTkFrame):
    """Barra de créditos no estilo do painel da HeyGen: quanto o app já gastou
    (separado por motor), quanto sobra e quanto o vídeo montado vai custar."""

    def __init__(self, master, height=14, width=170):
        super().__init__(master, fg_color="transparent", width=width,
                         height=height)
        self.h = height
        self.canvas = tk.Canvas(self, height=height, bg=cor(GLASS_2),
                                highlightthickness=0, bd=0)
        self.canvas.pack(fill="x")
        self.dados = (0.0, 0.0, 0.0, 0.0)      # iii, iv, previsto, restante
        self.canvas.bind("<Configure>", lambda e: self.redraw())

    def set_dados(self, iii: float, iv: float, previsto: float, restante: float):
        self.dados = (max(0.0, iii), max(0.0, iv), max(0.0, previsto),
                      max(0.0, restante))
        self.redraw()

    def redraw(self):
        c = self.canvas
        c.configure(bg=cor(GLASS_2))
        c.delete("all")
        w = max(1, c.winfo_width())
        h = self.h
        iii, iv, previsto, restante = self.dados
        total = iii + iv + previsto + restante
        if total <= 0:
            c.create_rectangle(0, 3, w, h - 3, fill=cor(GLASS_3), outline="")
            return
        x = 0.0
        for valor, tinta in ((iii, GREEN), (iv, ACCENT), (previsto, AMBER),
                             (restante, GLASS_3)):
            larg = valor / total * w
            if larg <= 0:
                continue
            c.create_rectangle(x, 3, x + max(1.5, larg), h - 3, fill=cor(tinta),
                               outline="")
            x += larg


class SliderRow(ctk.CTkFrame):
    def __init__(self, master, ic, label, hint, frm, to, steps, value, fmt,
                 on_change, color=ACCENT):
        super().__init__(master, fg_color="transparent")
        self.fmt, self.on_change = fmt, on_change
        self._cor = color
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x")
        il = IconLabel(top, ic, label, size=16, color=TXT, fsize=12)
        il.pack(side="left")
        # guarda o ícone e o título para poder acinzentar a linha desligada
        filhos = il.winfo_children()
        self._icone = filhos[0] if filhos else il
        self._titulo = filhos[1] if len(filhos) > 1 else il
        self.box = ctk.CTkLabel(top, text=fmt(value), width=66, height=21,
                                fg_color=GLASS_3, corner_radius=R_CTRL, text_color=TXT,
                                font=ctk.CTkFont(size=11))
        self.box.pack(side="right")
        self._dica = ctk.CTkLabel(top, text=hint, text_color=TXT_DIM,
                                  font=ctk.CTkFont(size=11))
        self._dica.pack(side="right", padx=8)
        # scroll_step=0: rolar a página com o mouse sobre um slider não muda
        # mais o valor dele
        self.slider = ctk.CTkSlider(self, from_=frm, to=to, number_of_steps=steps,
                                    button_color=color, progress_color=color,
                                    fg_color=GLASS_3, height=11,
                                    button_length=8, scroll_step=0,
                                    command=self._changed)
        self.slider.set(value)
        self.slider.pack(fill="x", pady=(3, 0))

    def _changed(self, v):
        self.box.configure(text=self.fmt(v))
        self.on_change(v)

    def set(self, v):
        self.slider.set(v)
        self.box.configure(text=self.fmt(v))

    def get(self):
        return self.slider.get()

    def habilitar(self, ligado: bool):
        """Liga/desliga a linha inteira: slider travado e tudo acinzentado."""
        cinza = OFF
        try:
            self.slider.configure(
                state="normal" if ligado else "disabled",
                button_color=self._cor if ligado else cinza,
                progress_color=self._cor if ligado else cinza,
                button_hover_color=self._cor if ligado else cinza)
            self.box.configure(text_color=TXT if ligado else cinza)
            self._icone.configure(text_color=TXT if ligado else cinza)
            self._titulo.configure(text_color=TXT if ligado else cinza)
            self._dica.configure(text_color=TXT_DIM if ligado else cinza)
        except Exception:
            pass


class Waveform(ctk.CTkFrame):
    """Prévia do áudio. A onda é desenhada UMA vez numa imagem em cache; o
    cursor de reprodução é só uma linha que se move. Sem isso o playhead
    engasgava, porque o canvas era redesenhado inteiro a cada quadro."""

    def __init__(self, master, on_seek=None):
        super().__init__(master, fg_color=GLASS_2, corner_radius=R_CTRL,
                         border_width=1, border_color=BORDER)
        self.on_seek = on_seek
        self.peaks: list[float] = []
        self.cuts: list[tuple[float, float]] = []
        self.total = 0.0
        self.pos = 0.0
        self.zoom = 1
        self.offset = 0.0
        self._img = None
        self._key = None
        self._img_id = None
        self._head_id = None

        self.canvas = tk.Canvas(self, height=66, bg=cor(GLASS_2),
                                highlightthickness=0, bd=0)
        self.canvas.pack(fill="x", padx=8, pady=(7, 1))
        self.canvas.bind("<Configure>", lambda e: self.redraw(force=True))
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<B1-Motion>", self._click)

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=8, pady=(0, 6))
        self.info = ctk.CTkLabel(foot, text="—", text_color=TXT_DIM,
                                 font=ctk.CTkFont(size=10))
        self.info.pack(side="left")
        self.resumo = ctk.CTkLabel(foot, text="", text_color=CYAN,
                                   font=ctk.CTkFont(size=10, weight="bold"))
        self.resumo.pack(side="left", padx=10)
        self.zoom_lbl = ctk.CTkLabel(foot, text="1x", text_color=TXT_DIM, width=22,
                                     font=ctk.CTkFont(size=10))
        self.zoom_lbl.pack(side="right")
        ctk.CTkButton(foot, text="+", width=24, height=20, fg_color=GLASS_3,
                      hover_color=BORDER, text_color=TXT,
                      font=ctk.CTkFont(size=11),
                      command=lambda: self._zoom(2)).pack(side="right", padx=2)
        ctk.CTkButton(foot, text="−", width=24, height=20, fg_color=GLASS_3,
                      hover_color=BORDER, text_color=TXT,
                      font=ctk.CTkFont(size=11),
                      command=lambda: self._zoom(0.5)).pack(side="right", padx=2)

    # -- estado ------------------------------------------------------------
    def load(self, peaks, total, cuts):
        # normaliza a altura pelo pico do próprio arquivo: gravação baixa
        # continua legível, sem virar um fiapo no meio da caixa
        topo = max(peaks) if peaks else 0.0
        if topo > 0.02:
            peaks = [min(1.0, v / topo) for v in peaks]
        self.peaks, self.total, self.cuts = peaks, total, cuts
        self.offset = min(self.offset, max(0.0, total - self._window()))
        cortado = sum(e - s for s, e in cuts)
        self.info.configure(text=f"{total:.1f}s · " + (
            f"{len(cuts)} pausas marcadas (−{cortado:.1f}s)" if cuts
            else "nenhuma pausa marcada"))
        self.redraw(force=True)

    def set_resumo(self, texto: str):
        self.resumo.configure(text=texto)

    def set_cuts(self, cuts):
        """Atualiza só as marcas de corte (usado ao mexer nos sliders)."""
        self.load(self.peaks, self.total, cuts)

    def _window(self) -> float:
        return self.total / max(1, self.zoom) if self.total else 1.0

    def _zoom(self, factor):
        novo = max(1, min(16, int(self.zoom * factor) if factor > 1
                          else max(1, self.zoom // 2)))
        if novo == self.zoom:
            return
        centro = self.offset + self._window() / 2
        self.zoom = novo
        self.offset = max(0.0, min(centro - self._window() / 2,
                                   max(0.0, self.total - self._window())))
        self.zoom_lbl.configure(text=f"{self.zoom}x")
        self.redraw(force=True)

    def _click(self, ev):
        w = max(1, self.canvas.winfo_width())
        if self.total and self.on_seek:
            self.on_seek(max(0.0, min(self.total,
                                      self.offset + ev.x / w * self._window())))

    # -- desenho -----------------------------------------------------------
    def set_pos(self, sec):
        """Só move a linha do cursor — nada é redesenhado."""
        self.pos = sec
        win = self._window()
        if self.zoom > 1 and not (self.offset <= sec <= self.offset + win):
            self.offset = max(0.0, min(sec - win / 2, self.total - win))
            self.redraw(force=True)
            return
        w = max(1, self.canvas.winfo_width())
        h = max(1, self.canvas.winfo_height())
        x = (sec - self.offset) / win * w if win else 0
        if self._head_id is None:
            self._head_id = self.canvas.create_line(x, 0, x, h, fill=cor(CYAN),
                                                    width=2)
        else:
            self.canvas.coords(self._head_id, x, 0, x, h)
            self.canvas.tag_raise(self._head_id)

    def redraw(self, force: bool = False):
        c = self.canvas
        c.configure(bg=cor(GLASS_2))
        w, h = max(1, c.winfo_width()), max(1, c.winfo_height())
        if not self.peaks or not self.total:
            c.delete("all")
            self._img_id = self._head_id = None
            c.create_text(w / 2, h / 2, text="Nenhum áudio carregado",
                          fill=cor(TXT_DIM), font=(FONTE, 10))
            return
        chave = (w, h, self.zoom, round(self.offset, 2), len(self.peaks),
                 tuple((round(a, 2), round(b, 2)) for a, b in self.cuts),
                 ctk.get_appearance_mode())
        if not force and chave == self._key and self._img_id is not None:
            return
        self._key = chave
        img = self._render_image(w, h)
        if img is None:
            return
        self._img = img
        c.delete("all")
        self._img_id = c.create_image(0, 0, anchor="nw", image=self._img)
        self._head_id = None
        self.set_pos(self.pos)

    def _render_image(self, w: int, h: int):
        """Desenha a onda como barras finas de ponta arredondada, em 3x, e
        reduz depois — é o que tira o aspecto quadriculado."""
        try:
            from PIL import Image, ImageDraw
        except Exception:
            return None
        SS = 3
        W, H = w * SS, h * SS
        win = self._window()
        t0 = self.offset
        img = Image.new("RGB", (W, H), cor(GLASS_2))
        d = ImageDraw.Draw(img)
        mid = H / 2

        for s, e in self.cuts:                     # trechos que serão cortados
            if e < t0 or s > t0 + win:
                continue
            x1 = (s - t0) / win * W
            x2 = (e - t0) / win * W
            topo_y, base_y = 2 * SS, max(4 * SS, H - 9 * SS)
            if base_y > topo_y:                 # caixa muito baixa: não desenha
                d.rounded_rectangle([max(0, x1), topo_y,
                                     min(W, max(x1 + 2, x2)), base_y],
                                    radius=2 * SS, fill=cor(WAVE_CUT))

        d.line([(0, mid), (W, mid)], fill=cor(WAVE_MID), width=SS)

        n = len(self.peaks)
        barra = 2 * SS                             # largura da barra
        vao = 1 * SS                               # espaço entre barras
        passo_px = barra + vao
        limite = mid - 6 * SS
        x = SS
        while x < W - SS:
            # pico do trecho que essa barra representa
            s0 = t0 + (x / W) * win
            s1 = t0 + ((x + passo_px) / W) * win
            i0 = min(int(s0 / self.total * n), n - 1)
            i1 = max(i0 + 1, min(int(s1 / self.total * n), n))
            amp = max(self.peaks[i0:i1] or [0.0]) * limite
            amp = max(amp, SS)                     # barra mínima visível
            if amp > 0:
                d.rounded_rectangle([x, mid - amp, x + barra, mid + amp],
                                    radius=barra / 2, fill=cor(WAVE_BAR))
            x += passo_px

        passo = max(1, int(win / 5))
        marca = int(t0 // passo * passo)
        while marca <= t0 + win:
            if marca >= t0:
                d.text(((marca - t0) / win * W + 2 * SS, H - 10 * SS),
                       fmt_time(marca), fill=cor(WAVE_TXT))
            marca += passo
        from PIL import Image as _I
        img = img.resize((w, h), _I.LANCZOS)
        return photo_tk(img)


# ============================================================================
#  App
# ============================================================================

class App(ctk.CTk):
    def __init__(self):
        # o tema (sempre escuro) e a fonte precisam existir antes do primeiro widget
        ctk.set_appearance_mode("dark")
        identidade_windows()        # antes da janela: é o que define o ícone
        carregar_fontes()
        aplicar_tema()
        super().__init__(fg_color=BG)
        self.title(APP_NAME)
        self.geometry("1120x740")
        self.minsize(980, 640)

        self.cfg = load_cfg()
        for k, v in DEFAULTS.items():
            self.cfg.setdefault(k, v)
        # limpa valores de versões antigas que não existem mais
        if self.cfg.get("aspect") not in ASPECTS:
            self.cfg["aspect"] = "9:16"
        if self.cfg.get("resolution") not in ("720p", "1080p"):
            self.cfg["resolution"] = "1080p"
        if self.cfg.get("tts_engine") not in TTS_ENGINES:
            self.cfg["tts_engine"] = "ElevenLabs V3"
        if self.cfg.get("expressiveness") not in EXPR_LABEL:
            self.cfg["expressiveness"] = "low"
        if not self.cfg.get("expr_baixa_v6"):
            # versões antigas salvavam Média; o padrão agora é Baixa (uma vez só)
            self.cfg["expressiveness"] = "low"
            self.cfg["expr_baixa_v6"] = True
        if self.cfg.get("vsl_lang") not in VSL_LANG_LABEL:
            self.cfg["vsl_lang"] = "en"
        for chave in ("engine", "vs_volume", "vs_stability", "vs_similarity",
                      "vs_style", "vs_boost", "avatares", "anthropic_key"):
            self.cfg.pop(chave, None)
        self.outdir = (self.cfg.get("outdir") or "").strip() or default_outdir()
        if not os.path.isabs(self.outdir) or self.outdir == "/":
            self.outdir = default_outdir()

        self.api: HeyGen | None = None
        self.auth_kind = ""
        self.account = {"email": "", "plan": "", "credits": 0.0}

        self.photo = ""
        self.avatares_conta: list[dict] = []
        self.avatar_erro = ""
        self._thumbs: dict = {}
        self.avatar_conta: dict | None = None
        self.avatar_offset = 0
        self.audios: list[str] = []
        self.sel_audio = 0
        self.voice: dict | None = None
        self.minhas_vozes: list[dict] = []
        self.catalogo: dict[str, list[dict]] = {}     # engine -> vozes públicas
        self.voices_loading = False
        self.voice_offset = 0
        self.cuts_cache: dict[str, list] = {}
        self.view = "estudio"

        self.jobs: list[Job] = []
        self.job_n = 0
        self.q: "queue.Queue" = queue.Queue()
        self.player = Tocador()
        self._play_icon = "play"
        self._prev_tocando = False
        self.sample_player = Tocador()
        self.sample_voice = ""          # id da voz cuja amostra está tocando
        self.voice_play_btns: dict = {}  # id da voz -> botão ▷/❚❚ da linha
        self.tmpdir = Path(tempfile.mkdtemp(prefix="pvs_"))
        self._thumb_sem = threading.Semaphore(4)
        self._retomada_feita = False     # renders.json lido uma vez por sessão
        # Avatar 6 com foto nova vai direto pela imagem; vira False (nesta
        # sessão) se a HeyGen recusar esse caminho, e aí o app cria o avatar
        self._a6_foto_direto = True
        # o que a fila está fazendo agora, para o logout só soltar a trava da
        # retomada quando nada mais estiver rodando
        self._trava_fila = threading.Lock()
        self._rodando = None             # item do worker em andamento
        self._baixando = 0               # downloads de lote em thread própria
        self._soltar_pendente = False    # logout pediu, falta a fila parar

        # aba VSL
        self.vsl_env = VslEnv()
        self.vsl_src = ""
        self.vsl_runner: VslRunner | None = None
        self.vsl_work: Path | None = None
        self.vsl_fase = 0            # 0 parado · 1 analisando · 2 revisar · 3 gerando · 4 pronto
        self.vsl_runner_fase = 0     # o que o runner está fazendo: 1 tudo · 2 gerar · 3 só o plano
        self.vsl_rows: list = []
        self.vsl_steps: dict = {}
        self.vsl_resultado: dict = {}
        self.vsl_overrides: dict = {}    # frase exata da transcrição -> reescrita
        self.vsl_variantes: list = []    # grafias do nome antigo confirmadas: (achar, novo)
        self._vsl_sug: list = []         # sugestões mostradas na revisão: (sugestão, BooleanVar)
        self.vsl_analise: tuple | None = None   # (áudio, idioma, música) já analisados

        self._wraps: list = []       # rótulos que quebram linha com a janela
        self._enable_dnd()
        self._aplicar_icone()
        self._build()
        self._registrar_wraps()
        self.bind("<Configure>", self._ajustar_wraps)
        self.after(300, self._aplicar_wraps)
        if os.environ.get("D1_GEOMETRY"):       # ex.: 1000x700, para testes
            self.geometry(os.environ["D1_GEOMETRY"])
        self._checar_ffmpeg()
        self._checar_desenho()
        self._paint_preview_note()
        self._sync_audio_ui()
        self._recalc()
        threading.Thread(target=self._worker, daemon=True).start()
        self.after(300, self._tick)
        self.after(300, self._poll_player)
        # D1_VIEW=vsl abre o app direto numa aba (útil para testar o layout)
        if os.environ.get("D1_VIEW") in self.nav_btns:
            self.after(200, lambda: self._show_view(os.environ["D1_VIEW"]))

        threading.Thread(target=self._auto_connect, daemon=True).start()

    def _aplicar_icone(self):
        """Ícone da janela e da barra de tarefas.

        No Windows o formato certo é .ico (vem junto do app); nos outros
        sistemas usamos a marca embutida como imagem.
        """
        try:
            ico = Path(__file__).resolve().parent / "icon.ico"
            if WINDOWS and ico.exists():
                # `default` vale para todas as janelas do app; o primeiro
                # argumento garante o ícone desta, que é a da barra de tarefas
                self.iconbitmap(str(ico), default=str(ico))
                # a janela só existe para o Windows depois de desenhada
                self.after(400, lambda: relancar_pela_barra(self))
                return
        except Exception:
            pass
        try:
            from PIL import Image
            marca = Image.open(io.BytesIO(base64.b64decode(D1_MARK_B64)))
            fundo = Image.new("RGBA", marca.size, (11, 18, 36, 255))
            fundo.alpha_composite(marca.convert("RGBA"))
            foto = photo_tk(fundo.resize((64, 64), Image.LANCZOS))
            if foto is not None:
                self._icone_janela = foto
                self.iconphoto(True, foto)
        except Exception:
            pass

    # -- drag&drop -----------------------------------------------------------
    def _enable_dnd(self):
        self.dnd_ok = False
        try:
            from tkinterdnd2 import TkinterDnD
            self.TkdndVersion = TkinterDnD._require(self)
            self.dnd_ok = True
        except Exception:
            pass

    def _bind_drop(self, widget, kind: str):
        if not self.dnd_ok:
            return
        try:
            widget.drop_target_register("DND_Files")
            widget.dnd_bind("<<Drop>>", lambda e, k=kind: self._on_drop(e.data, k))
        except Exception:
            pass

    def _on_drop(self, data: str, kind: str):
        paths = parse_dnd(data)
        imgs = [p for p in paths if Path(p).suffix.lower() in IMG_EXT]
        auds = [p for p in paths if Path(p).suffix.lower() in AUD_EXT]
        vsl = [p for p in paths if Path(p).suffix.lower() in VSL_EXT]
        if kind in ("inv_foto", "inv_video") or (kind == "any" and self.view == "inverter"):
            filmes = [p for p in paths if Path(p).suffix.lower() in (".mp4", ".mov", ".m4v", ".webm")]
            if hasattr(self, "inverter_view"):
                if imgs and kind != "inv_video":
                    self._inv_set_foto(imgs[0])
                elif filmes and kind != "inv_foto":
                    self._inv_set_video(filmes[0])
            return
        if kind == "vsl" and vsl:
            self._vsl_set_src(vsl[0])
            return
        if kind == "demucs" and vsl:
            self._dm_add(vsl)
            return
        vids = [p for p in paths if Path(p).suffix.lower() in VID_EXT]
        if vids and (kind == "traduzir" or (kind == "any" and self.view == "traduzir")):
            self._trad_set_src(vids[0])
            return
        if vids and (kind == "limpar" or (kind == "any" and self.view == "limpar")):
            self._limpa_set_src(vids[0])
            return
        if kind == "legenda" and vsl:
            self._leg_set_src(vsl[0])
            return
        if kind == "any" and self.view == "legenda" and vsl:
            self._leg_set_src(vsl[0])
            return
        if kind == "any" and self.view == "vsl" and vsl:
            self._vsl_set_src(vsl[0])
            return
        if kind == "any" and self.view == "demucs" and vsl:
            self._dm_add(vsl)
            return
        if auds and (kind == "vc" or (kind == "any" and self.view == "voz"
                                      and self._voice_changer_ativo())):
            self._vc_set_src(auds[0])
            return
        if imgs and kind in ("photo", "any"):
            self._set_photo(imgs[0])
        if auds and kind in ("audio", "any"):
            self._set_audios(self.audios + auds)

    # ======================================================================
    #  LAYOUT: barra lateral à esquerda + painel de trabalho à direita
    # ======================================================================
    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build_sidebar()

        right = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        right.grid(row=1, column=0, sticky="nsew")
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)

        # cabeçalho da tela: etiqueta mono + título condensado com o resumo em
        # serifa; à direita, a conta e a pasta de saída
        head = ctk.CTkFrame(right, fg_color="transparent", height=HEADER_H,
                            corner_radius=0)
        head.grid(row=0, column=0, sticky="ew")
        head.grid_propagate(False)
        head.pack_propagate(False)
        hin = ctk.CTkFrame(head, fg_color="transparent")
        hin.pack(side="left", padx=(24, 0), pady=(10, 0), anchor="n")
        self.head_kick = ctk.CTkLabel(hin, text="HEYGEN", text_color=FAINT,
                                      anchor="w", height=14, font=f_mono(10))
        self.head_kick.pack(anchor="w")
        tl = ctk.CTkFrame(hin, fg_color="transparent")
        tl.pack(anchor="w")
        self.head_title = ctk.CTkLabel(tl, text="ESTÚDIO", text_color=TXT,
                                       height=40, font=f_cond(38))
        self.head_title.pack(side="left")
        self.head_sub = ctk.CTkLabel(tl, text="foto + áudio", text_color=ACCENT,
                                     height=40, font=f_serif(21))
        self.head_sub.pack(side="left", padx=(10, 0), pady=(4, 0))

        hdir = ctk.CTkFrame(head, fg_color="transparent")
        hdir.pack(side="right", padx=(0, 24), pady=(12, 0), anchor="n")
        conta = ctk.CTkFrame(hdir, fg_color="transparent")
        conta.pack(anchor="e")
        self.plan_lbl = ctk.CTkLabel(conta, text="", text_color=ACCENT, anchor="e",
                                     height=16, font=f_mono(10))
        self.plan_lbl.pack(side="right", padx=(8, 0))
        self.acct_lbl = ctk.CTkLabel(conta, text="Desconectado", text_color=TXT_DIM,
                                     anchor="e", height=16,
                                     font=ctk.CTkFont(size=11))
        self.acct_lbl.pack(side="right")
        saida = ctk.CTkFrame(hdir, fg_color="transparent")
        saida.pack(anchor="e", pady=(6, 0))
        ctk.CTkButton(saida, text="Abrir", height=24, width=58,
                      corner_radius=R_CTRL, fg_color=GLASS_2, hover_color=GLASS_3,
                      text_color=TXT, border_width=1, border_color=LINE_STRONG,
                      font=ctk.CTkFont(size=11, weight="bold"),
                      command=lambda: open_in_finder(self.outdir)).pack(side="right")
        ctk.CTkButton(saida, text="Trocar", height=24, width=58,
                      corner_radius=R_CTRL, fg_color=GLASS_2, hover_color=GLASS_3,
                      text_color=TXT, border_width=1, border_color=LINE_STRONG,
                      font=ctk.CTkFont(size=11, weight="bold"),
                      command=self._pick_outdir).pack(side="right", padx=6)
        # uma linha só: o caminho é cortado no meio quando é comprido
        self.out_lbl = ctk.CTkLabel(saida, text=caminho_curto(self.outdir),
                                    text_color=TXT_DIM, anchor="e", height=24,
                                    font=f_mono(10, bold=False))
        self.out_lbl.pack(side="right", padx=(8, 4))
        ctk.CTkLabel(saida, text="  SAÍDA", text_color=FAINT, height=24,
                     image=icon("folder", 13, FAINT), compound="left",
                     font=f_mono(10)).pack(side="right")

        self.stage = ctk.CTkScrollableFrame(right, fg_color="transparent",
                                            corner_radius=0)
        self.stage.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 0))

        self._build_step_avatar()
        self._build_painel_avatar_conta(self.avatar_card)
        self._build_step_fala()
        self._build_step_render()
        self._build_voice_view()
        self._build_trad_view()
        self._build_limpa_view()
        self._build_vsl_view()
        self._build_legenda_view()
        self._build_demucs_view()
        self._build_queue_view()
        self._build_usage_view()
        self._build_actionbar(right)
        self._bind_drop(self, "any")
        self._ligar_rolagem()
        self._show_view("estudio")
        self.after(200, self._ajustar_altura_minima)

    def _build_sidebar(self):
        """Barra de cima, igual à do Editor de Overlay: marca, abas sublinhadas
        e, na ponta, créditos e o botão da conta. (O nome ficou da época em
        que a navegação era uma barra lateral.)"""
        bar = ctk.CTkFrame(self, fg_color=BG, corner_radius=0, height=BAR_H)
        bar.grid(row=0, column=0, sticky="ew")
        bar.grid_propagate(False)
        bar.pack_propagate(False)
        self.sidebar = bar
        ctk.CTkFrame(bar, fg_color=BORDER, height=1, corner_radius=0).place(
            x=0, rely=1.0, relwidth=1.0, anchor="sw")

        def divisoria(pai=bar, pad=0):
            ctk.CTkFrame(pai, fg_color=BORDER, width=1, corner_radius=0).pack(
                side="left", fill="y", padx=pad)

        brand = ctk.CTkFrame(bar, fg_color="transparent")
        brand.pack(side="left", padx=(16, 16), fill="y")
        ctk.CTkLabel(brand, text="D1", width=28, height=26, corner_radius=3,
                     fg_color=ACCENT, text_color=INK, font=f_cond(19)).pack(
            side="left", pady=(1, 0))
        ctk.CTkLabel(brand, text="AVATAR", text_color=TXT, font=f_cond(22)).pack(
            side="left", padx=(10, 0), pady=(3, 0))
        ctk.CTkLabel(brand, text="creator", text_color=ACCENT,
                     font=f_serif(18)).pack(side="left", padx=(5, 0), pady=(2, 0))
        divisoria()

        # ponta direita: créditos e conta
        fim = ctk.CTkFrame(bar, fg_color="transparent")
        fim.pack(side="right", padx=(0, 14), fill="y")
        self.auth_btn = ctk.CTkButton(fim, text="Conectar", height=30, width=84,
                                      corner_radius=R_CTRL, fg_color=ACCENT,
                                      hover_color=ACCENT_HOVER, text_color=INK,
                                      border_width=1, border_color=ACCENT,
                                      font=ctk.CTkFont(size=12, weight="bold"),
                                      command=self._show_login)
        self.auth_btn.pack(side="right")
        self.cred_refresh = ctk.CTkButton(
            fim, text="", image=icon("refresh", 13, TXT_DIM), width=26, height=26,
            corner_radius=R_CTRL, fg_color="transparent", hover_color=GLASS_2,
            command=lambda: threading.Thread(target=self._refresh_credits,
                                            daemon=True).start())
        self.cred_refresh.pack(side="right", padx=(2, 10))
        ctk.CTkLabel(fim, text="CR", text_color=FAINT, font=f_mono(10)).pack(
            side="right", pady=(3, 0))
        self.cred_lbl = ctk.CTkLabel(fim, text="—", text_color=TXT, anchor="e",
                                     font=f_mono(15))
        self.cred_lbl.pack(side="right", padx=(0, 5))
        self.dot = ctk.CTkLabel(fim, text="●", text_color=RED, width=12,
                                font=ctk.CTkFont(size=10))
        self.dot.pack(side="right", padx=(0, 7))
        Tooltip(self.cred_lbl, "Créditos do seu plano HeyGen.")

        # abas: o que passa pela HeyGen (e gasta crédito), o que roda só neste
        # computador e, por último, a Ajuda
        self.nav_btns = {}
        self.nav_lines = {}
        nav = ctk.CTkFrame(bar, fg_color="transparent")
        nav.pack(side="left", fill="y", padx=(6, 0))
        grupos = (
            (("estudio", "Estúdio", "spark"), ("inverter", "Inverter", "photo"),
             ("voz", "Voz", "wand"),
             ("traduzir", "Traduzir", "globe"), ("limpar", "Limpar fala", "scissors"),
             ("fila", "Fila", "film"), ("uso", "Consumo", "coins")),
            (("vsl", "VSL", "replace"), ("legenda", "Legenda", "captions"),
             ("demucs", "Demucs", "music")),
            (("ajuda", "Ajuda", "compass"),),
        )
        self.nav_cor = {}
        # etiqueta de cada grupo: de onde sai o processamento e se gasta crédito
        etiquetas = (("HEYGEN", ACCENT, ACCENT_SOFT,
                      "Passa pela HeyGen: usa a sua conta e gasta créditos do "
                      "plano."),
                     ("LOCAL", GREEN, LOCAL_SOFT,
                      "Roda só neste computador: não usa a HeyGen e não gasta "
                      "crédito."),
                     None)
        for g, itens in enumerate(grupos):
            if g:
                ctk.CTkFrame(nav, fg_color=BORDER, width=1, height=18,
                             corner_radius=0).pack(side="left", padx=6)
            cor_grupo = ACCENT
            if etiquetas[g]:
                rot, cor_grupo, fundo, dica = etiquetas[g]
                et = ctk.CTkLabel(nav, text=rot, text_color=cor_grupo,
                                  fg_color=fundo, corner_radius=3, height=18,
                                  width=len(rot) * 7 + 12, font=f_mono(9))
                et.pack(side="left", padx=(2, 2))
                Tooltip(et, dica)
            for key, label, ic in itens:
                self.nav_cor[key] = cor_grupo
                cel = ctk.CTkFrame(nav, fg_color="transparent", corner_radius=0)
                cel.pack(side="left", fill="y")
                b = ctk.CTkButton(cel, text=label.upper(), height=BAR_H - 14,
                                  width=10, corner_radius=R_CTRL,
                                  fg_color="transparent", hover_color=BG,
                                  text_color=TXT_DIM, font=f_mono(11),
                                  command=lambda k=key: self._show_view(k))
                b.pack(side="left", padx=3, pady=(7, 7))
                b.bind("<Enter>", lambda _e, k=key: self._aba_hover(k, True), add="+")
                b.bind("<Leave>", lambda _e, k=key: self._aba_hover(k, False), add="+")
                linha = ctk.CTkFrame(cel, fg_color=BG, height=2, corner_radius=0)
                linha.place(relx=0.5, rely=1.0, relwidth=0.8, anchor="s")
                self.nav_btns[key] = (b, ic)
                self.nav_lines[key] = linha
        # A aba Fila muda de texto ("FILA" -> "FILA (2 · 1!)"), mas a largura
        # mínima da janela é calculada no login, com "FILA" puro. Na janela
        # mínima a contagem empurrava as últimas abas para fora (a AJUDA
        # sumia). O botão já nasce com a largura do rótulo mais longo
        # previsto, então o mínimo calculado já conta com ele e nada se mexe
        # quando a contagem aparece.
        self._fila_fonte = f_mono(11)
        self._fila_largura = self._fila_fonte.measure("FILA (99 · 9!)") + 10
        self.nav_btns["fila"][0].configure(width=self._fila_largura)

    def _aba_hover(self, key: str, dentro: bool):
        b, _ic = self.nav_btns[key]
        ativo = key == self.view
        b.configure(text_color=TXT if (ativo or dentro) else TXT_DIM)

    def _ajustar_altura_minima(self):
        """A janela nunca fica mais estreita que a barra de cima: abaixo disso
        as abas empurrariam os créditos e o botão da conta para fora."""
        try:
            self.update_idletasks()
            escala = max(1.0, float(self._get_window_scaling()))
            precisa = int(sum(w.winfo_reqwidth() for w in
                              self.sidebar.pack_slaves()) / escala) + 70
            largo = max(980, precisa)
            self.minsize(largo, 640)
            if self.winfo_width() / escala < largo:
                self.geometry(f"{largo}x{int(self.winfo_height() / escala)}")
        except Exception:
            pass

    def _card(self, parent=None):
        """Painel base de toda tela: superfície com linha fina e cantos quase
        retos, como os painéis do Editor de Overlay."""
        return ctk.CTkFrame(parent or self.stage, fg_color=GLASS, corner_radius=R_PNL,
                            border_width=1, border_color=BORDER)

    def _hint(self, parent, texto: str, margem: int = 130, cor=None,
              tamanho: int = 11, **kw):
        """Texto explicativo que quebra linha conforme a largura da janela.

        Os rótulos do CustomTkinter só quebram com `wraplength` fixo; aqui a
        largura é recalculada a cada redimensionamento (`_ajustar_wraps`), então
        nada fica cortado quando a janela encolhe.
        """
        lbl = ctk.CTkLabel(parent, text=texto, text_color=cor or TXT_DIM,
                           justify="left", anchor="w",
                           font=ctk.CTkFont(size=tamanho), **kw)
        self._wraps.append((lbl, margem))
        return lbl

    def _ajustar_wraps(self, _e=None):
        if getattr(self, "_wrap_job", None):
            try:
                self.after_cancel(self._wrap_job)
            except Exception:
                pass
        self._wrap_job = self.after(80, self._aplicar_wraps)

    def _aplicar_wraps(self):
        self._wrap_job = None
        largura = max(300, self.stage.winfo_width())
        for lbl, margem in self._wraps:
            try:
                lbl.configure(wraplength=max(180, largura - margem))
            except Exception:
                pass

    def _registrar_wraps(self, raiz=None):
        """Registra também os rótulos criados com `wraplength` fixo largo
        (textos de explicação): passam a acompanhar a janela."""
        raiz = raiz or self.stage
        ja = {id(l) for l, _m in self._wraps}
        pilha = [raiz]
        while pilha:
            w = pilha.pop()
            try:
                filhos = w.winfo_children()
            except Exception:
                continue
            pilha.extend(filhos)
            if isinstance(w, ctk.CTkLabel) and id(w) not in ja:
                try:
                    if int(w.cget("wraplength") or 0) >= 400:
                        self._wraps.append((w, 130))
                except Exception:
                    pass

    def _step_card(self, num: str, ic: str, title: str, hint: str = "",
                   parent=None):
        """Painel com cabeçalho: número do passo no destaque, título mono em
        caixa alta e uma linha fina separando do conteúdo."""
        card = self._card(parent)
        card.pack(fill="x", pady=4)
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(9, 8))
        if num:
            ctk.CTkLabel(head, text=num.zfill(2), text_color=ACCENT,
                         font=f_mono(11)).pack(side="left", padx=(0, 9))
        else:
            ic_lbl(head, ic, 14, TXT_DIM, pad=(0, 5))
        ctk.CTkLabel(head, text=title.upper(), text_color=TXT,
                     font=f_mono(11)).pack(side="left")
        lbl = self._hint(head, hint, margem=330)
        lbl.pack(side="left", padx=12)
        card.hint_lbl = lbl
        ctk.CTkFrame(card, fg_color=BORDER, height=1, corner_radius=0).pack(
            fill="x", padx=1, pady=(0, 6))
        return card, head

    def _drop_row(self, parent, ic: str, titulo: str, meta: str, botao: str,
                  cmd, ic_btn: str = "plus"):
        """Faixa de arquivo: ícone, nome, linha de detalhe e um botão à direita.
        Devolve (faixa, rótulo do nome, rótulo do detalhe, rótulo da prévia)."""
        faixa = ctk.CTkFrame(parent, fg_color=GLASS_2, corner_radius=R_CTRL)
        faixa.pack(fill="x", padx=14, pady=(2, 10))
        previa = ctk.CTkLabel(faixa, text="", image=icon(ic, 22, TXT), width=52,
                              height=52, fg_color=GLASS_3, corner_radius=R_CTRL)
        previa.pack(side="left", padx=10, pady=8)
        box = ctk.CTkFrame(faixa, fg_color="transparent")
        box.pack(side="left", pady=10)
        nome = ctk.CTkLabel(box, text=titulo, text_color=TXT, anchor="w",
                            font=ctk.CTkFont(size=12, weight="bold"))
        nome.pack(anchor="w")
        det = self._hint(box, meta, margem=330)
        det.pack(anchor="w", pady=(2, 0))
        ctk.CTkButton(faixa, text="  " + botao, image=icon(ic_btn, 15, TXT),
                      compound="left", width=140, height=30, corner_radius=R_CTRL,
                      fg_color=GLASS, hover_color=GLASS_3, text_color=TXT,
                      border_width=1, border_color=BORDER,
                      font=ctk.CTkFont(size=12),
                      command=cmd).pack(side="right", padx=(6, 12))
        return faixa, nome, det, previa

    # ---------------------------------------------------------------------
    #  Estúdio · 1. Avatar
    # ---------------------------------------------------------------------
    def _build_step_avatar(self):
        card, head = self._step_card("1", "photo", "Avatar")
        self.avatar_card = card
        self.origem_group = ChipGroup(
            head, ["Foto nova", "Avatar da conta"], "Foto nova",
            self._trocar_origem_avatar,
            icons={"Foto nova": "photo", "Avatar da conta": "user"})
        self.origem_group.pack(side="right")
        self.foto_box = ctk.CTkFrame(card, fg_color="transparent")
        self.foto_box.pack(fill="x")
        drop, self.photo_name, self.photo_meta, self.preview = self._drop_row(
            self.foto_box, "photo", "Nenhuma foto escolhida",
            "Arraste a imagem aqui, ou escolha um arquivo PNG, JPG ou WEBP" if self.dnd_ok else "PNG, JPG ou WEBP",
            "Escolher foto", self._pick_photo, ic_btn="photo")
        self.photo_clear = ctk.CTkButton(
            drop, text="", image=icon("x", 13, TXT_DIM), width=30, height=30,
            fg_color=GLASS_3, hover_color=RED, command=self._clear_photo)
        self._bind_drop(drop, "photo")

    def _build_painel_avatar_conta(self, card):
        """Escolher um avatar que já existe na conta."""
        self.conta_box = ctk.CTkFrame(card, fg_color="transparent")
        linha, self.avatar_nome, self.avatar_meta, self.avatar_thumb = self._drop_row(
            self.conta_box, "user", "Nenhum avatar escolhido",
            "Usa um avatar que já existe na sua conta HeyGen",
            "Escolher avatar", self._abrir_gaveta_avatares, ic_btn="user")
        linha.pack_configure(pady=(2, 6))
        lrow = ctk.CTkFrame(self.conta_box, fg_color="transparent")
        lrow.pack(fill="x", pady=(0, 6))
        self.looks_btn = ctk.CTkButton(
            lrow, text="  Gerar looks novos", image=icon("spark", 13, TXT),
            compound="left", height=30, width=170, fg_color=GLASS_3,
            hover_color=BORDER, text_color=TXT, font=ctk.CTkFont(size=11),
            state="disabled", command=self._abrir_looks)
        self.looks_btn.pack(side="left")
        self._hint(lrow, "Roupas e cenários novos para o avatar escolhido, a 1 "
                         "crédito por look. Os looks entram na sua conta.",
                   margem=420).pack(side="left", padx=10, fill="x", expand=True)

        # gaveta com a lista
        self.avatar_drawer = ctk.CTkFrame(self.conta_box, fg_color=GLASS_2,
                                          corner_radius=R_CTRL, border_width=1,
                                          border_color=ACCENT)
        cab = ctk.CTkFrame(self.avatar_drawer, fg_color="transparent")
        cab.pack(fill="x", padx=10, pady=(9, 4))
        self.avatar_busca = ctk.CTkEntry(cab, height=30, fg_color=GLASS,
                                         border_color=BORDER, text_color=TXT,
                                         placeholder_text="Buscar avatar...")
        self.avatar_busca.pack(side="left", fill="x", expand=True)
        self.avatar_busca.bind("<KeyRelease>",
                               lambda e: self._render_avatares(reinicia=True))
        ctk.CTkButton(cab, text="", image=icon("refresh", 13, TXT), width=30,
                      height=30, fg_color=GLASS, hover_color=BORDER,
                      command=lambda: self._carregar_avatares(True)).pack(
            side="left", padx=4)
        ctk.CTkButton(cab, text="", image=icon("x", 13, TXT), width=30, height=30,
                      fg_color=GLASS, hover_color=RED,
                      command=self.avatar_drawer.pack_forget).pack(side="left")
        self.avatar_up = ctk.CTkButton(cab, text="▲", width=30, height=30,
                                       fg_color=GLASS, hover_color=BORDER,
                                       text_color=TXT, font=ctk.CTkFont(size=11),
                                       command=lambda: self._rolar_avatares(-3))
        self.avatar_up.pack(side="left", padx=(6, 2))
        self.avatar_down = ctk.CTkButton(cab, text="▼", width=30, height=30,
                                         fg_color=GLASS, hover_color=BORDER,
                                         text_color=TXT, font=ctk.CTkFont(size=11),
                                         command=lambda: self._rolar_avatares(3))
        self.avatar_down.pack(side="left")
        self.avatar_linhas = ctk.CTkFrame(self.avatar_drawer,
                                          fg_color="transparent")
        self.avatar_linhas.pack(fill="x", padx=8, pady=(0, 4))
        self.avatar_info = ctk.CTkLabel(self.avatar_drawer, text="",
                                        text_color=TXT_DIM, anchor="w",
                                        font=ctk.CTkFont(size=10))
        self.avatar_info.pack(fill="x", padx=12, pady=(0, 8))

    def _trocar_origem_avatar(self, valor: str):
        if valor == "Avatar da conta":
            self.foto_box.pack_forget()
            self.conta_box.pack(fill="x")
        else:
            self.conta_box.pack_forget()
            self.foto_box.pack(fill="x")
        self._recalc()

    def _abrir_gaveta_avatares(self):
        if not self.api:
            self._say("Entre na sua conta HeyGen primeiro.", err=True)
            return
        if self.avatar_drawer.winfo_ismapped():
            self.avatar_drawer.pack_forget()
            return
        self.avatar_offset = 0
        self.avatar_drawer.pack(fill="x", padx=14, pady=(0, 10))
        if self.avatares_conta:
            self._render_avatares()
        else:
            self._render_avatares(carregando=True)
            self.after(30, lambda: self._carregar_avatares(False))

    def _carregar_avatares(self, forcar: bool):
        if not self.api:
            return
        self._render_avatares(carregando=True)

        def work():
            try:
                lista = self.api.avatar_looks()
                self.avatar_erro = ""
            except Exception as exc:
                erro = str(exc)
                self.avatar_erro = erro
                self.after(0, lambda m=erro: self._say(
                    f"Não deu para listar os avatares: {m}", err=True))
                lista = []
            self.avatares_conta = lista
            self.after(0, self._render_avatares)

        threading.Thread(target=work, daemon=True).start()

    def _thumb_avatar(self, url: str, alvo, tamanho: int = 44):
        """Baixa e mostra a prévia do avatar (uma vez por URL)."""
        if not url:
            return
        cache = self._thumbs.get(url)
        if cache is not None:
            try:
                alvo.configure(image=cache, text="")
            except Exception:
                pass
            return

        def work():
            try:
                # no máximo 4 downloads de miniatura ao mesmo tempo: rolar a
                # gaveta rápido disparava dezenas de conexões de uma vez
                with self._thumb_sem:
                    if url in self._thumbs:
                        foto = self._thumbs[url]
                    else:
                        # cache em disco: as miniaturas não mudam. (sha1 e não
                        # hash(): este muda a cada execução pelo PYTHONHASHSEED)
                        pasta = CFG_DIR / "cache" / "thumbs"
                        pasta.mkdir(parents=True, exist_ok=True)
                        nome = hashlib.sha1(
                            url.encode("utf-8", "ignore")).hexdigest()[:20]
                        destino = pasta / f"{nome}.img"
                        if not destino.exists() or destino.stat().st_size == 0:
                            download(url, str(destino), timeout=60)
                        from PIL import Image
                        img = Image.open(destino).convert("RGB")
                        lado = min(img.size)
                        img = img.crop(
                            ((img.width - lado) // 2, (img.height - lado) // 2,
                             (img.width + lado) // 2, (img.height + lado) // 2))
                        img = img.resize((tamanho, tamanho), Image.LANCZOS)
                        foto = photo_from_pil(img)
                        if foto is None:
                            return
                        self._thumbs[url] = foto

                def aplicar():
                    try:
                        if alvo.winfo_exists():
                            alvo.configure(image=foto, text="")
                    except Exception:
                        pass

                self.after(0, aplicar)
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _rolar_avatares(self, passos: int):
        self.avatar_offset = max(0, self.avatar_offset + passos)
        self._render_avatares()

    def _render_avatares(self, carregando: bool = False, reinicia: bool = False):
        if reinicia:
            self.avatar_offset = 0
        for w in self.avatar_linhas.winfo_children():
            w.destroy()
        if carregando:
            ctk.CTkLabel(self.avatar_linhas, text="Carregando os avatares...",
                         text_color=TXT_DIM,
                         font=ctk.CTkFont(size=11)).pack(pady=12)
            self.avatar_info.configure(text="")
            return
        termo = self.avatar_busca.get().strip().lower()
        lista = [a for a in self.avatares_conta
                 if not termo or termo in a["nome"].lower()]
        LIMITE = 6
        maximo = max(0, len(lista) - LIMITE)
        self.avatar_offset = max(0, min(self.avatar_offset, maximo))
        inicio = self.avatar_offset
        for a in lista[inicio:inicio + LIMITE]:
            sel = bool(self.avatar_conta and self.avatar_conta["id"] == a["id"])
            row = ctk.CTkFrame(self.avatar_linhas, fg_color=GLASS_3 if sel else GLASS,
                               corner_radius=R_CTRL, border_width=1,
                               border_color=ACCENT if sel else BORDER)
            row.pack(fill="x", pady=2)
            mini = ctk.CTkLabel(row, text="", width=46, height=46,
                                fg_color=GLASS_2, corner_radius=R_CTRL)
            mini.pack(side="left", padx=(5, 8), pady=4)
            self._thumb_avatar(a.get("previa", ""), mini)
            col = ctk.CTkFrame(row, fg_color="transparent")
            col.pack(side="left", fill="x", expand=True)
            ctk.CTkButton(col, text=a["nome"], anchor="w", height=22,
                          fg_color="transparent", hover_color=GLASS_3,
                          text_color=CYAN if sel else TXT,
                          font=ctk.CTkFont(size=12, weight="bold"),
                          command=lambda x=a: self._escolher_avatar(x)).pack(
                fill="x", pady=(4, 0))
            ctk.CTkLabel(col, text=f"ID {a['id'][:10]}", text_color=TXT_DIM,
                         anchor="w",
                         font=ctk.CTkFont(size=10)).pack(fill="x")
            aceita_iv = ENGINE in a["engines"] or not a["engines"]
            foto = a.get("tipo") in ("", "photo_avatar")
            rotulo = ("sem Avatar IV" if not aceita_iv else
                      f"foto · {int(CREDITS_FOTO)}/min" if foto else
                      f"vídeo · {int(CREDITS_VIDEO)}/min")
            ctk.CTkLabel(row, text=rotulo, text_color=TXT_DIM if aceita_iv else AMBER,
                         font=ctk.CTkFont(size=10)).pack(side="right", padx=10)
        if not lista:
            if self.avatar_erro:
                texto, cor = f"A HeyGen recusou a consulta: {self.avatar_erro}", RED
            elif termo:
                texto, cor = "Nenhum avatar com esse nome.", TXT_DIM
            else:
                texto = ("Nenhum avatar apareceu nesta conta. Crie um no site da "
                         "HeyGen, espere ele ficar pronto e clique em ↻. Se mesmo "
                         "assim não vier, use “Foto nova”.")
                cor = TXT_DIM
            ctk.CTkLabel(self.avatar_linhas, text=texto, text_color=cor,
                         wraplength=520, justify="left",
                         font=ctk.CTkFont(size=11)).pack(pady=12, padx=8)
            self.avatar_info.configure(text="")
        else:
            mostrados = min(LIMITE, len(lista) - inicio)
            self.avatar_info.configure(
                text=f"{inicio + 1}–{inicio + mostrados} de {len(lista)} · "
                     "mais recentes primeiro")
        self.avatar_up.configure(state="normal" if inicio > 0 else "disabled")
        self.avatar_down.configure(
            state="normal" if inicio + LIMITE < len(lista) else "disabled")

    def _escolher_avatar(self, a: dict):
        self.avatar_conta = a
        self.avatar_nome.configure(text=a["nome"])
        self._thumb_avatar(a.get("previa", ""), self.avatar_thumb, 52)
        self.avatar_drawer.pack_forget()
        aceita = ENGINE in a.get("engines", []) or not a.get("engines")
        foto = a.get("tipo") in ("", "photo_avatar")
        self.avatar_meta.configure(
            text=("Já existe na conta · look de foto · "
                  f"{int(CREDITS_FOTO)} créditos/min no Avatar IV"
                  if aceita and foto else
                  "Já existe na conta · look de vídeo · "
                  f"{int(CREDITS_VIDEO)} créditos/min no Avatar IV" if aceita else
                  "Este avatar não aceita o Avatar IV; o render pode ser recusado"),
            text_color=GREEN if aceita else AMBER)
        self.looks_btn.configure(state="normal")
        self._recalc()

    # ---------------------------------------------------------------------
    #  Estúdio · 2. Fala (áudio próprio)
    # ---------------------------------------------------------------------
    def _build_step_fala(self):
        card, head = self._step_card("2", "mic", "Áudio",
                                     "Cada arquivo vira um vídeo, todos com a mesma foto")
        self.fala_card = card
        self.own_box = ctk.CTkFrame(card, fg_color="transparent")
        self.own_box.pack(fill="x")

        pick, _n, self.audio_meta, _p = self._drop_row(
            self.own_box, "speaker", "Arquivos de áudio",
            "MP3, WAV ou M4A: gravação própria, ElevenLabs ou a aba Voz",
            "Escolher áudio", self._pick_audio)
        pick.pack_configure(pady=(2, 6))
        self._bind_drop(pick, "audio")

        self.audio_list = ctk.CTkFrame(self.own_box, fg_color="transparent",
                                       height=0)
        self.wave = Waveform(self.own_box, on_seek=self._seek)
        self.player_bar = ctk.CTkFrame(self.own_box, fg_color="transparent",
                                       height=0)
        self.play_btn = ctk.CTkButton(self.player_bar, text="",
                                      image=icon("play", 14, INK),
                                      width=42, height=28, fg_color=ACCENT,
                                      hover_color=ACCENT_HOVER,
                                      command=self._toggle_play)
        self.play_btn.pack(side="left")
        self.time_lbl = ctk.CTkLabel(self.player_bar, text="0:00 / 0:00",
                                     text_color=TXT_DIM, font=ctk.CTkFont(size=11))
        self.time_lbl.pack(side="right")

        # ajustes do áudio: uma linha com a chavinha; os sliders só aparecem
        # quando o corte está ligado. A velocidade fica sempre visível.
        self.ajustes_box = ctk.CTkFrame(self.own_box, fg_color="transparent")
        self.ajustes_box.pack(fill="x", padx=14, pady=(0, 10))
        rhead = ctk.CTkFrame(self.ajustes_box, fg_color="transparent")
        rhead.pack(fill="x", pady=(2, 1))
        self.cut_sw = ctk.CTkSwitch(rhead, text="", width=44, progress_color=ACCENT,
                                    fg_color=GLASS_3, command=self._toggle_corte)
        self.cut_sw.pack(side="left")
        if self.cfg["cut_silence"]:
            self.cut_sw.select()
        IconLabel(rhead, "scissors", "Cortar silêncios", size=16, fsize=12).pack(
            side="left", padx=(4, 8))
        ctk.CTkButton(rhead, text="Padrão", width=70, height=24, fg_color=GLASS_2,
                      hover_color=GLASS_3, text_color=TXT_DIM,
                      font=ctk.CTkFont(size=11),
                      command=self._reset_sliders).pack(side="right")
        self._hint(self.ajustes_box, "Remove as pausas longas. A HeyGen cobra por "
                                     "minuto, então cada segundo cortado é "
                                     "economia.").pack(fill="x", pady=(0, 2))

        self.cut_wrap = ctk.CTkFrame(self.ajustes_box, fg_color="transparent")
        self.s_thr = SliderRow(self.cut_wrap, "gauge", "Sensibilidade",
                               "Mais para a esquerda corta menos", -60, -20, 40,
                               self.cfg["threshold_db"], lambda v: f"{int(v)} dB",
                               lambda v: self._recalc())
        self.s_thr.pack(fill="x", pady=2)
        self.s_min = SliderRow(self.cut_wrap, "clock", "Tempo mínimo",
                               "Só corta pausas maiores que isso", 100, 2000, 38,
                               self.cfg["min_silence_ms"], lambda v: f"{int(v)} ms",
                               lambda v: self._recalc())
        self.s_min.pack(fill="x", pady=2)
        self.s_pad = SliderRow(self.cut_wrap, "bubbles", "Margem",
                               "Respiro mantido em cada ponta do corte", 0, 500, 50,
                               self.cfg["padding_ms"], lambda v: f"{int(v)} ms",
                               lambda v: self._recalc(), color=GREEN)
        self.s_pad.pack(fill="x", pady=2)
        self.s_spd = SliderRow(self.ajustes_box, "forward", "Velocidade",
                               "Acelera a fala sem mudar o tom da voz", 0.8, 3.0, 44,
                               self.cfg["speed"], lambda v: f"{v:.1f}x",
                               lambda v: self._recalc(), color=CYAN)
        self.s_spd.pack(fill="x", pady=(6, 2))
        self._sync_corte()

    # ---------------------------------------------------------------------
    #  Estúdio · 3. Render
    # ---------------------------------------------------------------------
    def _build_step_render(self):
        card, head = self._step_card("3", "film", "Render",
                                     "Avatar IV (16 créditos/min com foto), "
                                     "Avatar V (48) ou Avatar 6 (≈48, medido no saldo)")
        self.render_card = card
        grid = ctk.CTkFrame(card, fg_color="transparent")
        grid.pack(fill="x", padx=14, pady=(0, 10))

        def rotulo(pai, texto):
            return ctk.CTkLabel(pai, text=texto, width=96, anchor="w",
                                text_color=TXT_DIM,
                                font=ctk.CTkFont(size=11, weight="bold"))

        r1 = ctk.CTkFrame(grid, fg_color="transparent")
        r1.pack(fill="x", pady=3)
        rotulo(r1, "Formato").pack(side="left")
        self.aspect_preview = AspectPreview(r1, size=32)
        self.aspect_preview.pack(side="left", padx=(0, 8))
        self.aspect_group = ChipGroup(r1, ASPECTS, self.cfg["aspect"],
                                      self._aspect_changed)
        self.aspect_group.pack(side="left")
        self.res_group = ChipGroup(r1, ["720p", "1080p"], self.cfg["resolution"],
                                   lambda v: self._recalc())
        self.res_group.pack(side="left", padx=12)
        self.fmt_hint = self._hint(grid, "", margem=230)
        self.fmt_hint.pack(fill="x", padx=(96, 0), pady=(0, 2))

        r0 = ctk.CTkFrame(grid, fg_color="transparent")
        r0.pack(fill="x", pady=3)
        rotulo(r0, "Motor").pack(side="left")
        self.motor_group = ChipGroup(
            r0, MOTORES, self.cfg.get("motor") if self.cfg.get("motor") in MOTORES
            else MOTORES[0], self._motor_changed)
        self.motor_group.pack(side="left")
        self.motor_hint = self._hint(grid, "", margem=230)
        self.motor_hint.pack(fill="x", padx=(96, 0), pady=(0, 2))
        self._motor_estado = None

        r2 = ctk.CTkFrame(grid, fg_color="transparent")
        r2.pack(fill="x", pady=3)
        rotulo(r2, "Expressão").pack(side="left")
        self.expr_group = ChipGroup(r2, ["Baixa", "Média", "Alta"],
                                    EXPR_LABEL[self.cfg["expressiveness"]],
                                    lambda v: self._recalc())
        self.expr_group.pack(side="left")
        self.expr_hint = self._hint(grid, "", margem=230)
        self.expr_hint.pack(fill="x", padx=(96, 0), pady=(0, 2))

        r3 = ctk.CTkFrame(grid, fg_color="transparent")
        r3.pack(fill="x", pady=(3, 0))
        rotulo(r3, "Motion").pack(side="left")
        self.motion = ctk.CTkEntry(
            r3, placeholder_text="Opcional. Ex.: lean in, look at camera, "
                                 "gesture while talking",
            height=32, fg_color=GLASS_2, border_color=BORDER, text_color=TXT)
        self.motion.pack(side="left", fill="x", expand=True)
        if self.cfg["motion"]:
            self.motion.insert(0, self.cfg["motion"])
        self.motion.bind("<KeyRelease>", lambda e: self._recalc())
        self.motion_hint = self._hint(grid, "", margem=230)
        self.motion_hint.pack(fill="x", padx=(96, 0), pady=(3, 2))

        r4 = ctk.CTkFrame(grid, fg_color="transparent")
        r4.pack(fill="x", pady=3)
        rotulo(r4, "Enquadro").pack(side="left")
        self.fit_group = ChipGroup(r4, list(FIT_LABEL),
                                   self.cfg.get("fit") if self.cfg.get("fit") in FIT_LABEL
                                   else "Automático", lambda v: self._recalc())
        self.fit_group.pack(side="left")
        self._hint(grid, "Cobrir preenche o quadro e pode cortar a borda; Caber "
                         "mostra a foto inteira.", margem=230).pack(
            fill="x", padx=(96, 0), pady=(0, 2))

        r5 = ctk.CTkFrame(grid, fg_color="transparent")
        r5.pack(fill="x", pady=3)
        rotulo(r5, "Legenda").pack(side="left")
        self.legenda_group = ChipGroup(
            r5, LEGENDA_LABEL,
            self.cfg.get("legenda") if self.cfg.get("legenda") in LEGENDA_LABEL
            else LEGENDA_LABEL[0], lambda v: self._recalc())
        self.legenda_group.pack(side="left")
        self._hint(grid, "O arquivo SRT é gerado pela HeyGen sem custo e salvo "
                         "ao lado do MP4.", margem=230).pack(
            fill="x", padx=(96, 0), pady=(0, 2))

    # ---------------------------------------------------------------------
    #  Voz (aba própria: só gera o áudio)
    # ---------------------------------------------------------------------
    def _build_voice_view(self):
        self.voice_view = ctk.CTkFrame(self.stage, fg_color="transparent")
        v = self.voice_view

        # modo da aba: escrever um texto, ou trocar a voz de um áudio pronto
        modo = ctk.CTkFrame(v, fg_color="transparent")
        modo.pack(fill="x", pady=(4, 2))
        self.voz_modo = ChipGroup(
            modo, VOZ_MODOS, self.cfg.get("voz_modo") if
            self.cfg.get("voz_modo") in VOZ_MODOS else VOZ_MODOS[0],
            self._voz_modo_changed,
            icons={VOZ_MODOS[0]: "film", VOZ_MODOS[1]: "replace"})
        self.voz_modo.pack(side="left", padx=2)
        Tooltip(self.voz_modo.chips[VOZ_MODOS[0]],
                "Escreve o texto e a voz escolhida fala.")
        Tooltip(self.voz_modo.chips[VOZ_MODOS[1]],
                "Troca a voz de um áudio já gravado por uma voz da sua conta, "
                "mantendo as palavras e o tempo (no site: Voice Mirroring).")
        self.voz_modo_hint = ctk.CTkLabel(modo, text="", text_color=TXT_DIM,
                                          font=ctk.CTkFont(size=11))
        self.voz_modo_hint.pack(side="left", padx=10)

        # motor
        eng = self._card(v)
        self.tts_card = eng
        eng.pack(fill="x", pady=4)
        ehead = ctk.CTkFrame(eng, fg_color="transparent")
        ehead.pack(fill="x", padx=14, pady=(10, 4))
        IconLabel(ehead, "spark", "Motor de voz", size=17, fsize=13).pack(side="left")
        ctk.CTkLabel(ehead, text="A prévia e o MP3 saem pelo motor escolhido aqui",
                     text_color=TXT_DIM, font=ctk.CTkFont(size=11)).pack(
            side="left", padx=10)
        self.tts_group = ChipGroup(eng, TTS_ENGINES, self.cfg["tts_engine"],
                                   self._tts_engine_changed,
                                   icons=ENGINE_ICON_BY_LABEL, per_row=(3, 5, 3))
        self.tts_group.pack(anchor="w", padx=14)
        for nome, chip in self.tts_group.chips.items():
            Tooltip(chip, ENGINE_DESC.get(nome, ""))
        self.tts_note = ctk.CTkLabel(eng, text="", text_color=TXT_DIM, justify="left",
                                     anchor="w", wraplength=640,
                                     font=ctk.CTkFont(size=11))
        self.tts_note.pack(anchor="w", padx=14, pady=(4, 2))
        self.tts_compat = self._hint(eng, "", margem=260)
        self.tts_compat.pack(anchor="w", fill="x", padx=14, pady=(0, 12))

        # voz
        vrow = self._card(v)
        self.voz_card = vrow
        vrow.pack(fill="x", pady=4)
        vhead = ctk.CTkFrame(vrow, fg_color="transparent")
        vhead.pack(fill="x", padx=14, pady=(10, 4))
        IconLabel(vhead, "wand", "Voz", size=17, fsize=13).pack(side="left")
        self.voice_fonte = ChipGroup(vhead, ["Minhas vozes", "Catálogo"],
                                     "Minhas vozes", self._fonte_voz_changed,
                                     icons={"Minhas vozes": "star",
                                            "Catálogo": "globe"})
        self.voice_fonte.pack(side="right")
        Tooltip(self.voice_fonte.chips["Minhas vozes"],
                "As vozes clonadas que existem hoje na sua conta HeyGen.")
        Tooltip(self.voice_fonte.chips["Catálogo"],
                "As vozes prontas da HeyGen, filtradas pelo motor escolhido acima.")
        vin = ctk.CTkFrame(vrow, fg_color="transparent")
        vin.pack(fill="x", padx=14, pady=(0, 10))
        self.voice_btn = ctk.CTkButton(vin, text="Escolher voz", height=32, width=260,
                                       fg_color=GLASS_3, hover_color=BORDER,
                                       text_color=TXT, anchor="w",
                                       command=self._toggle_voice_drawer)
        self.voice_btn.pack(side="left")
        Tooltip(self.voice_btn, "Abre a lista de vozes. A lista vem direto da "
                                "HeyGen: voz apagada lá some daqui.")
        self.sample_btn = ctk.CTkButton(vin, text="", image=icon("play", 13, TXT),
                                        width=32, height=30, fg_color=GLASS_3,
                                        hover_color=BORDER,
                                        command=self._play_voice_sample)
        self.sample_btn.pack(side="left", padx=5)
        Tooltip(self.sample_btn, "Toca a amostra curta da voz escolhida.")
        b_clone = ctk.CTkButton(vin, text="  Clonar voz", image=icon("mic", 13, TXT),
                                compound="left", height=30, width=130,
                                fg_color=GLASS_3, hover_color=BORDER, text_color=TXT,
                                font=ctk.CTkFont(size=11), command=self._clone_voice)
        b_clone.pack(side="left", padx=(4, 0))
        Tooltip(b_clone, "Cria uma voz nova a partir de uma gravação de 60 a 90 "
                         "segundos de fala limpa. Não gasta crédito.")
        b_criar = ctk.CTkButton(vin, text="  Criar voz", image=icon("spark", 13, TXT),
                                compound="left", height=30, width=118,
                                fg_color=GLASS_3, hover_color=BORDER, text_color=TXT,
                                font=ctk.CTkFont(size=11),
                                command=self._criar_voz_descricao)
        b_criar.pack(side="left", padx=(6, 0))
        Tooltip(b_criar, "Voice Design: cria uma voz do zero a partir de uma "
                         "descrição (idade, tom, sotaque, jeito de falar). Ocupa "
                         "uma vaga de voz do plano e tem limite diário na HeyGen.")
        lim = ctk.CTkFrame(vrow, fg_color="transparent")
        lim.pack(fill="x", padx=14, pady=(0, 8), side="bottom")
        self.vozes_lim_btn = ctk.CTkButton(
            lim, text="Informar limite", width=110, height=24, fg_color=GLASS_2,
            hover_color=GLASS_3, text_color=TXT_DIM, font=ctk.CTkFont(size=11),
            command=self._informar_limite_vozes)
        self.vozes_lim_btn.pack(side="right")
        Tooltip(self.vozes_lim_btn, "A HeyGen mostra o limite de vozes do plano "
                                    "no site, mas não pela API. Digite o número "
                                    "uma vez e o app calcula quanto falta.")
        self.vozes_lim_lbl = self._hint(lim, "", margem=520)
        self.vozes_lim_lbl.pack(side="left", fill="x", expand=True)
        self.n_vozes_api = None
        self.vs_speed = SliderRow(vin, "forward", "Velocidade", "", 0.5, 2.0, 30,
                                  min(2.0, max(0.5, float(self.cfg["vs_speed"]))),
                                  lambda v: f"{v:.2f}x",
                                  lambda v: self._save_voice_settings(), color=CYAN)
        self.vs_speed.pack(side="right", fill="x", expand=True, padx=(24, 0))
        self._dica_linha(self.vs_speed, "Velocidade da fala, sem mudar o tom. 1,00x "
                                        "é o normal. Vai até 2x; com o ajuste fino "
                                        "ligado, a HeyGen limita em 1,5x. No "
                                        "HeyGen Voice com voz instantânea, quem "
                                        "aplica a velocidade é o app, no áudio "
                                        "pronto.")
        loc = ctk.CTkFrame(vrow, fg_color="transparent")
        self.voz_loc_row = loc
        loc.pack(fill="x", padx=14, pady=(0, 6))
        ctk.CTkLabel(loc, text="Sotaque", width=70, anchor="w", text_color=TXT_DIM,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(side="left")
        self.vs_locale = ChipGroup(
            loc, list(TTS_LOCALES), self.cfg.get("vs_locale") if
            self.cfg.get("vs_locale") in TTS_LOCALES else "Automático",
            lambda v: self._save_voice_settings())
        self.vs_locale.pack(side="left")
        for rot, ch in self.vs_locale.chips.items():
            Tooltip(ch, "Deixa a HeyGen detectar o idioma pelo texto."
                    if rot == "Automático" else
                    f"Fala com o idioma e o sotaque {rot}. Em vozes que não mudam "
                    "de sotaque, vale só como indicação do idioma.")
        self.vs_locale_hint = self._hint(loc, "", margem=560)
        self.vs_locale_hint.pack(side="left", padx=10, fill="x", expand=True)

        # ajustes do HeyGen Voice (aparece no lugar do ajuste fino)
        hv = self._card(v)
        self.hv_card = hv
        hh = ctk.CTkFrame(hv, fg_color="transparent")
        hh.pack(fill="x", padx=14, pady=(10, 2))
        IconLabel(hh, "wave", "Ajustes do HeyGen Voice", size=17, fsize=13).pack(
            side="left")
        self.hv_note = self._hint(hv, "", margem=230)
        self.hv_note.pack(anchor="w", fill="x", padx=14, pady=(0, 6))
        hcols = ctk.CTkFrame(hv, fg_color="transparent")
        hcols.pack(fill="x", padx=14, pady=(0, 6))
        hesq = ctk.CTkFrame(hcols, fg_color="transparent")
        hesq.pack(side="left", fill="x", expand=True, padx=(0, 14))
        hdir = ctk.CTkFrame(hcols, fg_color="transparent")
        hdir.pack(side="left", fill="x", expand=True, padx=(14, 0))
        hsalvar = lambda _v=None: self._save_voice_settings()
        self.hv_boost = SliderRow(hesq, "spark", "Expressividade", "", 0.0, 1.0, 20,
                                  float(self.cfg.get("hv_boost", 1.0)),
                                  lambda x: f"{x:.2f}", hsalvar)
        self.hv_boost.pack(fill="x", pady=3)
        self._dica_linha(self.hv_boost,
                         "Reforço de expressividade das vozes instantâneas e do "
                         "catálogo. 1,00 é o mais expressivo (padrão da HeyGen); "
                         "baixe para uma leitura mais contida. Não é aplicado "
                         "quando o texto tem marcações como [excited].")
        nrow = ctk.CTkFrame(hesq, fg_color="transparent")
        nrow.pack(fill="x", pady=(8, 3))
        ctk.CTkLabel(nrow, text="Números e datas", width=112, anchor="w",
                     text_color=TXT_DIM,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(side="left")
        self.hv_norm = ChipGroup(
            nrow, list(HV_NORMALIZAR), self.cfg.get("hv_norm") if
            self.cfg.get("hv_norm") in HV_NORMALIZAR else "Automática", hsalvar)
        self.hv_norm.pack(side="left")
        for rot, ch in self.hv_norm.chips.items():
            Tooltip(ch, "Normalização de texto: transforma números, moedas e "
                        "datas em palavras antes de falar (R$ 97 vira noventa e "
                        "sete reais). Desligada, a voz lê como está escrito.")
        self.hv_pitch = SliderRow(hdir, "lines", "Tom (semitons)", "", -12, 12, 24,
                                  float(self.cfg.get("hv_pitch", 0)),
                                  lambda x: f"{int(round(x)):+d}", hsalvar)
        self.hv_pitch.pack(fill="x", pady=3)
        self._dica_linha(self.hv_pitch,
                         "Sobe ou desce o tom da voz em semitons. Só existe em "
                         "voz profissional (treinada com 20 minutos ou mais).")
        self.hv_var = SliderRow(hdir, "wave", "Variação do tom", "", 0.0, 2.0, 20,
                                float(self.cfg.get("hv_var", 1.0)),
                                lambda x: f"{x:.1f}x", hsalvar)
        self.hv_var.pack(fill="x", pady=3)
        self._dica_linha(self.hv_var,
                         "Quanto o tom sobe e desce ao longo da fala. 1,0x é o "
                         "natural da voz; menos deixa monótono, mais deixa "
                         "teatral. Só em voz profissional.")
        prow = ctk.CTkFrame(hv, fg_color="transparent")
        prow.pack(fill="x", padx=14, pady=(0, 12))
        ctk.CTkLabel(prow, text="Pronúncia", width=112, anchor="nw",
                     text_color=TXT_DIM,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(side="left",
                                                                    anchor="n")
        self.hv_pron = ctk.CTkTextbox(prow, height=52, fg_color=GLASS_2,
                                      border_width=0, text_color=TXT,
                                      corner_radius=R_CTRL, wrap="none",
                                      font=ctk.CTkFont(size=11))
        self.hv_pron.pack(side="left", fill="x", expand=True)
        self.hv_pron.insert("1.0", self.cfg.get("hv_pron", ""))
        self.hv_pron.bind("<KeyRelease>", lambda e: self._save_voice_settings())
        Tooltip(self.hv_pron, "Dicionário de pronúncia, uma linha por termo, no "
                              "alfabeto fonético (IPA) entre barras. Exemplo:\n"
                              "Glyco = /ˈɡlaɪkoʊ/\nServe para nome de produto e "
                              "marca. Não vale no Turbo grátis.")

        # ajuste fino: os controles da tela Edit Voice da HeyGen
        fino = self._card(v)
        self.fino_card = fino
        fino.pack(fill="x", pady=4)
        fh = ctk.CTkFrame(fino, fg_color="transparent")
        fh.pack(fill="x", padx=14, pady=(10, 2))
        IconLabel(fh, "gauge", "Ajuste fino", size=17, fsize=13).pack(side="left")
        self.vs_fino = ctk.CTkSwitch(fh, text="  Ligado", progress_color=ACCENT,
                                     fg_color=GLASS_3, text_color=TXT,
                                     font=ctk.CTkFont(size=12),
                                     command=self._fino_changed)
        self.vs_fino.pack(side="right")
        if self.cfg.get("vs_fino"):
            self.vs_fino.select()
        Tooltip(self.vs_fino, "Desligado: a prévia é direta e rápida, só com "
                              "motor, velocidade e sotaque. Ligado: vale tudo "
                              "abaixo; a HeyGen fala o texto com esses valores e o "
                              "app extrai o áudio, o que leva uns 20 segundos.")
        self.fino_note = self._hint(fino, "", margem=230)
        self.fino_note.pack(anchor="w", fill="x", padx=14, pady=(0, 6))
        cols = ctk.CTkFrame(fino, fg_color="transparent")
        cols.pack(fill="x", padx=14, pady=(0, 12))
        esq = ctk.CTkFrame(cols, fg_color="transparent")
        esq.pack(side="left", fill="x", expand=True, padx=(0, 14))
        dire = ctk.CTkFrame(cols, fg_color="transparent")
        dire.pack(side="left", fill="x", expand=True, padx=(14, 0))
        salvar = lambda _v=None: self._save_voice_settings()
        self.vs_estab = SliderRow(esq, "wave", "Estabilidade", "", 0.0, 1.0, 20,
                                  float(self.cfg.get("vs_estab", 0.5)),
                                  self._fmt_estab, salvar)
        self.vs_estab.pack(fill="x", pady=3)
        self._dica_linha(self.vs_estab,
                         "Quanto a voz se mantém igual de uma frase para outra. "
                         "Baixa: mais emoção e variação, com risco de sair "
                         "instável. Alta: mais constante e contida. No V3 e no V4 "
                         "só existem três posições: Criativa, Natural e Robusta.")
        self.vs_simil = SliderRow(esq, "user", "Semelhança", "", 0.0, 1.0, 20,
                                  float(self.cfg.get("vs_simil", 0.75)),
                                  lambda x: f"{x:.2f}", salvar)
        self.vs_simil.pack(fill="x", pady=3)
        self._dica_linha(self.vs_simil,
                         "Quanto a fala fica fiel à gravação original da voz. "
                         "Alta: mais parecida, mas pode copiar ruído e defeitos da "
                         "amostra. Baixa: mais limpa e mais genérica.")
        self.vs_estilo = SliderRow(esq, "spark", "Estilo", "", 0.0, 1.0, 20,
                                   float(self.cfg.get("vs_estilo", 0.0)),
                                   lambda x: f"{x:.2f}", salvar)
        self.vs_estilo.pack(fill="x", pady=3)
        self._dica_linha(self.vs_estilo,
                         "Exagera o jeito de falar da voz original. Zero é o mais "
                         "estável e o padrão da HeyGen. Valores altos dão mais "
                         "personalidade e deixam a fala menos previsível.")
        self.vs_volume = SliderRow(dire, "speaker", "Volume", "", 0.0, 1.0, 20,
                                   float(self.cfg.get("vs_volume", 1.0)),
                                   lambda x: f"{int(round(x * 100))}%", salvar)
        self.vs_volume.pack(fill="x", pady=3)
        self._dica_linha(self.vs_volume,
                         "Volume da voz no áudio gerado. 100% é o original; baixe "
                         "quando a voz for misturada com música.")
        self.vs_pitch = SliderRow(dire, "lines", "Tom", "", -50, 50, 100,
                                  float(self.cfg.get("vs_pitch", 0)),
                                  lambda x: f"{int(round(x)):+d}", salvar)
        self.vs_pitch.pack(fill="x", pady=3)
        self._dica_linha(self.vs_pitch,
                         "Deixa a voz mais grave (negativo) ou mais aguda "
                         "(positivo). Zero é o tom natural. Mudanças grandes soam "
                         "artificiais.")
        brow = ctk.CTkFrame(dire, fg_color="transparent")
        brow.pack(fill="x", pady=(8, 3))
        self.vs_boost = ctk.CTkSwitch(brow, text="  Reforço de locutor",
                                      progress_color=ACCENT, fg_color=GLASS_3,
                                      text_color=TXT, font=ctk.CTkFont(size=12),
                                      command=salvar)
        self.vs_boost.pack(side="left")
        if self.cfg.get("vs_boost", True):
            self.vs_boost.select()
        Tooltip(self.vs_boost, "Aproxima ainda mais a fala do timbre da voz "
                               "original. Vem ligado na HeyGen; desligue se a voz "
                               "sair com chiado ou artefato.")

        # gaveta com as vozes (abre aqui dentro, sem janela solta)
        self.voice_drawer = ctk.CTkFrame(vrow, fg_color=GLASS_2, corner_radius=R_CTRL,
                                         border_width=1, border_color=ACCENT)
        dhead = ctk.CTkFrame(self.voice_drawer, fg_color="transparent")
        dhead.pack(fill="x", padx=10, pady=(9, 4))
        self.voice_search = ctk.CTkEntry(dhead, height=30, fg_color=GLASS,
                                         border_color=BORDER, text_color=TXT,
                                         placeholder_text="Buscar voz...")
        self.voice_search.pack(side="left", fill="x", expand=True)
        self.voice_search.bind("<KeyRelease>", lambda e: self._buscar_voz())
        ctk.CTkButton(dhead, text="", image=icon("refresh", 13, TXT), width=30,
                      height=30, fg_color=GLASS, hover_color=BORDER,
                      command=self._reload_voices).pack(side="left", padx=4)
        ctk.CTkButton(dhead, text="", image=icon("x", 13, TXT), width=30, height=30,
                      fg_color=GLASS, hover_color=RED,
                      command=self._close_voice_drawer).pack(side="left", padx=(4, 0))
        self.voice_up = ctk.CTkButton(dhead, text="▲", width=30, height=30,
                                      fg_color=GLASS, hover_color=BORDER,
                                      text_color=TXT, font=ctk.CTkFont(size=11),
                                      command=lambda: self._rolar_vozes(-3))
        self.voice_up.pack(side="left", padx=(6, 2))
        self.voice_down = ctk.CTkButton(dhead, text="▼", width=30, height=30,
                                        fg_color=GLASS, hover_color=BORDER,
                                        text_color=TXT, font=ctk.CTkFont(size=11),
                                        command=lambda: self._rolar_vozes(3))
        self.voice_down.pack(side="left", padx=(0, 2))
        # lista simples: uma área rolável dentro de outra travava a interface
        # no macOS. Mostramos poucas linhas e a busca filtra o resto.
        self.voice_rows = ctk.CTkFrame(self.voice_drawer, fg_color="transparent")
        self.voice_rows.pack(fill="x", padx=8, pady=(0, 4))
        self.voice_more = ctk.CTkLabel(self.voice_drawer, text="",
                                       text_color=TXT_DIM, anchor="w",
                                       font=ctk.CTkFont(size=10))
        self.voice_more.pack(fill="x", padx=12, pady=(0, 8))

        # texto
        cbox = self._card(v)
        self.texto_card = cbox
        cbox.pack(fill="x", pady=4)
        chead = ctk.CTkFrame(cbox, fg_color="transparent")
        chead.pack(fill="x", padx=14, pady=(10, 6))
        IconLabel(chead, "film", "Texto", size=17, fsize=13).pack(side="left")
        self.copy_count = ctk.CTkLabel(chead, text="0 palavras", text_color=TXT_DIM,
                                       font=ctk.CTkFont(size=11))
        self.copy_count.pack(side="right")
        # atalhos que entram no texto onde o cursor está
        trow = ctk.CTkFrame(cbox, fg_color="transparent")
        trow.pack(fill="x", padx=14, pady=(0, 6))

        def atalho(pai, rotulo, trecho, dica):
            b = ctk.CTkButton(pai, text=rotulo, height=24, width=10, corner_radius=R_PNL,
                              fg_color=GLASS_2, hover_color=GLASS_3, text_color=TXT,
                              font=ctk.CTkFont(size=11),
                              command=lambda t=trecho: self._inserir_no_texto(t))
            b.pack(side="left", padx=(0, 5))
            Tooltip(b, dica)
            return b
        b05 = atalho(trow, "Pausa 0,5 s", "",
                     "Insere uma pausa de meio segundo onde o cursor está.")
        b05.configure(command=lambda: self._inserir_no_texto(self._tag_pausa(0.5)))
        b10 = atalho(trow, "Pausa 1 s", "",
                     "Insere uma pausa de um segundo onde o cursor está.")
        b10.configure(command=lambda: self._inserir_no_texto(self._tag_pausa(1.0)))
        self.tag_row = ctk.CTkFrame(trow, fg_color="transparent")
        for t in TTS_TAGS:
            atalho(self.tag_row, t, t + " ",
                   "Marcação de emoção: a voz interpreta, não lê em voz alta. "
                   "Só nos modelos ElevenLabs V3 e V4.")
        self.tag_row_hv = ctk.CTkFrame(trow, fg_color="transparent")
        for t in TTS_TAGS_HV:
            atalho(self.tag_row_hv, t, t + " ",
                   "Marcação do HeyGen Voice: a voz interpreta o trecho seguinte "
                   "desse jeito, sem ler a marcação. Vale qualquer expressão em "
                   "inglês entre colchetes ([like a news anchor], [nervous]...). "
                   "Só em voz instantânea ou do catálogo.")
        self.copy_box = ctk.CTkTextbox(cbox, height=120, fg_color=GLASS_2,
                                       border_width=0, text_color=TXT,
                                       corner_radius=R_PNL, wrap="word")
        self.copy_box.pack(fill="x", padx=14)
        self._preparar_textbox(self.copy_box)
        self.copy_box.bind("<KeyRelease>",
                           lambda e: (self._marcar_previa(False), self._recalc()))
        crow = ctk.CTkFrame(cbox, fg_color="transparent")
        crow.pack(fill="x", padx=14, pady=12)
        self.tts_prev_btn = ctk.CTkButton(
            crow, text="  Ouvir prévia", image=icon("play", 15, TXT_DIM),
            compound="left", height=34, width=160, fg_color=GLASS_3,
            hover_color=BORDER, text_color=TXT_DIM,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._gen_voice_preview)
        self.tts_prev_btn.pack(side="left")
        Tooltip(self.tts_prev_btn, "Gera o áudio do texto com a voz, o motor e os "
                                   "ajustes desta tela, e toca. Gasta crédito a "
                                   "cada geração; clicar de novo sem mudar nada só "
                                   "toca o que já foi gerado.")
        self.use_audio_btn = ctk.CTkButton(
            crow, text="  Usar no Estúdio", image=icon("arrow", 15, INK),
            compound="right", height=34, width=170, corner_radius=R_CTRL,
            fg_color=GLASS_3, hover_color=BORDER, text_color=TXT_DIM,
            font=ctk.CTkFont(size=13, weight="bold"), state="disabled",
            command=self._usar_audio_gerado)
        self.use_audio_btn.pack(side="left", padx=6)
        Tooltip(self.use_audio_btn, "Leva o áudio gerado para a lista de áudios "
                                    "do Estúdio, pronto para virar vídeo.")
        self.save_audio_btn = ctk.CTkButton(
            crow, text="  Baixar MP3", image=icon("download", 14, TXT),
            compound="left", height=34, width=140, fg_color=GLASS_3,
            hover_color=BORDER, text_color=TXT, state="disabled",
            command=self._salvar_audio_gerado)
        self.save_audio_btn.pack(side="left", padx=6)
        Tooltip(self.save_audio_btn, "Salva o áudio gerado como MP3 na pasta de "
                                     "saída.")
        self.prev_note = ctk.CTkLabel(crow, text="", text_color=TXT_DIM,
                                      justify="left", wraplength=300,
                                      font=ctk.CTkFont(size=10))
        self.prev_note.pack(side="left", padx=8)

        # Voice Changer: troca a voz de um áudio pronto (speech to speech)
        vc, _vh = self._step_card(
            "", "replace", "Voice Changer",
            "Mesmas palavras e mesmo tempo, na voz escolhida acima", parent=v)
        self.vc_card = vc
        self.vc_src = ""
        self.vc_saida = ""
        self.vc_rodando = False
        faixa, self.vc_nome, self.vc_meta, _p = self._drop_row(
            vc, "speaker", "Nenhum áudio escolhido",
            "Arraste aqui ou escolha: MP3, WAV, M4A, AAC, FLAC ou OGG",
            "Escolher áudio", self._vc_pick)
        self._bind_drop(faixa, "vc")
        self._bind_drop(vc, "vc")
        vopt = ctk.CTkFrame(vc, fg_color="transparent")
        vopt.pack(fill="x", padx=14, pady=(0, 4))
        self.vc_ruido = ctk.CTkSwitch(vopt, text="  Remover ruído de fundo",
                                      progress_color=ACCENT, fg_color=GLASS_3,
                                      text_color=TXT, font=ctk.CTkFont(size=12),
                                      command=self._vc_salvar)
        self.vc_ruido.pack(side="left")
        if self.cfg.get("vc_ruido"):
            self.vc_ruido.select()
        Tooltip(self.vc_ruido, "A HeyGen limpa o ruído da gravação antes de "
                               "trocar a voz. Deixa a conversão mais lenta; use "
                               "quando o áudio tiver chiado ou música baixa.")
        self.vc_alvo = ctk.CTkLabel(vopt, text="", text_color=TXT_DIM, anchor="e",
                                    font=ctk.CTkFont(size=11))
        self.vc_alvo.pack(side="right")
        self.vc_hint = self._hint(
            vc, "Aceita só as vozes instantâneas da sua conta (as do catálogo e "
                "as profissionais não). Cada trecho vai até 5 minutos: áudio "
                "maior é dividido nos silêncios, convertido em partes e emendado. "
                "A HeyGen não publica o preço da troca de voz, então o app mede o "
                "débito no saldo e mostra ao terminar.", margem=230)
        self.vc_hint.pack(anchor="w", fill="x", padx=14, pady=(2, 8))
        vrow2 = ctk.CTkFrame(vc, fg_color="transparent")
        vrow2.pack(fill="x", padx=14, pady=(0, 12))
        self.vc_btn = ctk.CTkButton(
            vrow2, text="  Trocar a voz", image=icon("replace", 15, INK),
            compound="left", height=34, width=170, fg_color=ACCENT,
            hover_color=ACCENT_HOVER, text_color=INK,
            font=ctk.CTkFont(size=13, weight="bold"), command=self._vc_run)
        self.vc_btn.pack(side="left")
        self.vc_play = ctk.CTkButton(
            vrow2, text="  Ouvir", image=icon("play", 14, TXT), compound="left",
            height=34, width=100, fg_color=GLASS_3, hover_color=BORDER,
            text_color=TXT, state="disabled",
            command=lambda: self._play_file(self.vc_saida))
        self.vc_play.pack(side="left", padx=6)
        self.vc_usar = ctk.CTkButton(
            vrow2, text="  Usar no Estúdio", image=icon("arrow", 15, TXT),
            compound="right", height=34, width=160, fg_color=GLASS_3,
            hover_color=BORDER, text_color=TXT, state="disabled",
            command=lambda: self._levar_ao_estudio(self.vc_saida))
        self.vc_usar.pack(side="left")
        self.vc_abrir = ctk.CTkButton(
            vrow2, text="  Abrir pasta", image=icon("folder", 14, TXT),
            compound="left", height=34, width=124, fg_color=GLASS_3,
            hover_color=BORDER, text_color=TXT, state="disabled",
            command=lambda: open_in_finder(str(Path(self.vc_saida).parent)))
        self.vc_abrir.pack(side="left", padx=6)
        self.vc_status = ctk.CTkLabel(vrow2, text="", text_color=TXT_DIM,
                                      justify="left", wraplength=300,
                                      font=ctk.CTkFont(size=10))
        self.vc_status.pack(side="left", padx=8)

        self._tts_engine_changed(self.cfg["tts_engine"], salvar=False)
        self._fino_changed(salvar=False)
        self._voz_modo_changed(self.voz_modo.get(), salvar=False)

    @staticmethod
    def _preparar_textbox(caixa):
        """Seleção azul (em vez do marrom do Tk) e desfazer/refazer ligados."""
        try:
            tx = caixa._textbox
            # o desfazer vem primeiro: se uma cor falhar, ele já está ligado
            tx.configure(undo=True, autoseparators=True, maxundo=-1)
            try:
                # o Tk puro só aceita uma cor, não o par (claro, escuro)
                tx.configure(selectbackground=cor(ACCENT), selectforeground=INK,
                             inactiveselectbackground=cor(GLASS_3),
                             insertbackground=cor(CYAN))
            except Exception:
                pass

            def _undo(_e, t=tx):
                try:
                    t.edit_undo()
                except Exception:
                    pass
                return "break"

            def _redo(_e, t=tx):
                try:
                    t.edit_redo()
                except Exception:
                    pass
                return "break"

            for seq in ("<Control-z>", "<Command-z>"):
                tx.bind(seq, _undo)
            for seq in ("<Control-y>", "<Control-Z>", "<Command-Z>",
                        "<Shift-Command-z>", "<Shift-Control-z>"):
                tx.bind(seq, _redo)
        except Exception:
            pass

    # ---------------------------------------------------------------------
    #  VSL (troca de termos, local)
    # ---------------------------------------------------------------------
    def _build_vsl_view(self):
        self.vsl_view = ctk.CTkFrame(self.stage, fg_color="transparent")
        v = self.vsl_view

        topo = self._card(v)
        topo.pack(fill="x", pady=4)
        th = ctk.CTkFrame(topo, fg_color="transparent")
        th.pack(fill="x", padx=14, pady=(10, 2))
        IconLabel(th, "replace", "Trocar termos numa locução pronta", size=17,
                  fsize=13).pack(side="left")
        ctk.CTkLabel(
            topo, text="Você diz quais palavras mudam, o app regrava só as frases "
                       "que contêm essas palavras, com a voz do próprio locutor, "
                       "e devolve o áudio com a MESMA duração — para voltar na "
                       "timeline sem quebrar o corte. Roda neste computador, "
                       "sem gastar crédito.",
            text_color=TXT_DIM, justify="left", anchor="w", wraplength=680,
            font=ctk.CTkFont(size=11)).pack(anchor="w", fill="x", padx=14,
                                           pady=(0, 12))

        # ambiente faltando (só aparece quando falta algo)
        self.vsl_install = self._card(v)
        ih = ctk.CTkFrame(self.vsl_install, fg_color="transparent")
        ih.pack(fill="x", padx=14, pady=(10, 2))
        IconLabel(ih, "warn", "Ambiente local incompleto", size=17, color=AMBER,
                  fsize=13).pack(side="left")
        self.vsl_install_txt = ctk.CTkLabel(self.vsl_install, text="",
                                            text_color=TXT_DIM, justify="left",
                                            anchor="w", wraplength=680,
                                            font=ctk.CTkFont(size=11))
        self.vsl_install_txt.pack(anchor="w", fill="x", padx=14)
        self.vsl_install_btn = ctk.CTkButton(
            self.vsl_install, text="  Instalar ambiente (alguns minutos)",
            image=icon("download", 15, INK), compound="left", height=34,
            width=280, fg_color=ACCENT, hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(size=12, weight="bold"), command=self._vsl_instalar)
        self.vsl_install_btn.pack(anchor="w", padx=14, pady=(8, 12))

        # 1. áudio
        card, head = self._step_card("1", "speaker", "Áudio", parent=v,
                                     hint="O ideal é o master mixado, com voz e música juntas")
        self.vsl_audio_card = card
        drop, self.vsl_name, self.vsl_meta, _p = self._drop_row(
            card, "speaker", "Nenhum áudio escolhido",
            "Arraste o arquivo aqui: MP3, WAV ou o MP4 da VSL",
            "Escolher áudio", self._vsl_pick_src)
        self._bind_drop(drop, "vsl")
        opts = ctk.CTkFrame(card, fg_color="transparent")
        opts.pack(fill="x", padx=14, pady=(0, 10))
        ctk.CTkLabel(opts, text="Idioma", text_color=TXT_DIM,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(side="left",
                                                                     padx=(0, 8))
        self.vsl_lang = ChipGroup(opts, list(VSL_LANGS),
                                  VSL_LANG_LABEL.get(self.cfg["vsl_lang"], "EN"),
                                  self._vsl_lang_changed)
        self.vsl_lang.pack(side="left")
        self.vsl_music = ctk.CTkSwitch(opts, text="  Tem música ou efeitos de fundo",
                                       progress_color=ACCENT, fg_color=GLASS_3,
                                       text_color=TXT, font=ctk.CTkFont(size=12),
                                       command=self._vsl_music_changed)
        if self.cfg.get("vsl_music", True):
            self.vsl_music.select()
        self.vsl_music.pack(side="left", padx=24)
        ctk.CTkLabel(opts, text="Voz", text_color=TXT_DIM,
                     font=ctk.CTkFont(size=12)).pack(side="left", padx=(8, 8))
        self.vsl_voz = ChipGroup(opts, list(VSL_VOZES),
                                 VSL_VOZ_LABEL.get(self.cfg.get("vsl_voz", "local"), "Local"),
                                 self._vsl_voz_changed)
        self.vsl_voz.pack(side="left")
        Tooltip(self.vsl_voz, "Local: as frases são regravadas neste computador, sem "
                              "gastar crédito. Local + HeyGen: depois disso, o HeyGen "
                              "troca a voz dessas frases por um clone do locutor (som "
                              "completo, com agudos). Gasta créditos e cria uma voz "
                              "clonada por locutor na sua conta, que o app apaga ao terminar.")
        Tooltip(self.vsl_music, "Ligado: o app separa voz e fundo antes de mexer, "
                                "e usa o fundo real dentro dos trechos regravados. "
                                "Desligue só se o arquivo for voz pura.")

        # 2. trocas
        card, head = self._step_card("2", "replace", "Trocas", parent=v,
                                     hint="Palavra antiga → palavra nova")
        self.vsl_swaps_card = card
        ctk.CTkButton(head, text="  Adicionar", image=icon("plus", 13, TXT),
                      compound="left", width=110, height=28, fg_color=GLASS_3,
                      hover_color=BORDER, text_color=TXT,
                      font=ctk.CTkFont(size=11),
                      command=lambda: self._vsl_add_row()).pack(side="right")
        self.vsl_rows_box = ctk.CTkFrame(card, fg_color="transparent")
        self.vsl_rows_box.pack(fill="x", padx=14, pady=(0, 6))
        acao = ctk.CTkFrame(card, fg_color="transparent")
        acao.pack(fill="x", padx=14, pady=(2, 12))
        self.vsl_go_btn = ctk.CTkButton(
            acao, text="  Analisar", image=icon("arrow", 16, INK),
            compound="right", height=36, width=170, corner_radius=R_CTRL,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"), command=self._vsl_analisar)
        self.vsl_go_btn.pack(side="left")
        self.vsl_cancel_btn = ctk.CTkButton(
            acao, text="  Cancelar", image=icon("x", 12, TXT_DIM), compound="left",
            height=36, width=110, corner_radius=R_CTRL, fg_color=GLASS_2,
            hover_color=RED, text_color=TXT_DIM, command=self._vsl_cancelar)
        self.vsl_status = ctk.CTkLabel(acao, text="", text_color=TXT_DIM,
                                       justify="left", wraplength=440,
                                       font=ctk.CTkFont(size=11))
        self.vsl_status.pack(side="left", padx=12)
        for linha in self.cfg.get("vsl_swaps") or []:
            self._vsl_add_row(*(list(linha) + ["", "", ""])[:3])
        if not self.vsl_rows:
            self._vsl_add_row()

        # troca de potes: sempre à vista (abre com o áudio desta sessão ou
        # reabre um projeto já feito, achando a pasta de trabalho do vídeo)
        card, head = self._step_card("", "film", "Trocar o pote no vídeo", parent=v,
                                     hint="usa o áudio novo; imagens e vídeos no Higgsfield")
        self.vsl_potes_card = card
        linha = ctk.CTkFrame(card, fg_color="transparent")
        linha.pack(fill="x", padx=14, pady=(0, 12))
        ctk.CTkButton(linha, text="  Abrir troca de potes", image=icon("film", 14, INK),
                      compound="left", height=34, width=210, corner_radius=R_CTRL,
                      fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      font=ctk.CTkFont(size=12, weight="bold"),
                      command=self._vsl_trocar_potes).pack(side="left")
        self._hint(linha, "Primeiro troque os termos do MP4 aqui em cima (o pote novo entra "
                          "por cima do vídeo com o áudio novo). Depois, mesmo em outro dia, é "
                          "só abrir: o app acha o trabalho feito daquele vídeo.",
                   margem=480).pack(side="left", padx=12)

        # 3. andamento
        card, head = self._step_card("", "loader", "Andamento", parent=v)
        self.vsl_prog_card = card
        self.vsl_log_toggle = ctk.CTkButton(head, text="Detalhes", width=80,
                                            height=26, fg_color=GLASS_2,
                                            hover_color=GLASS_3, text_color=TXT_DIM,
                                            font=ctk.CTkFont(size=11),
                                            command=self._vsl_toggle_log)
        self.vsl_log_toggle.pack(side="right")
        steps = ctk.CTkFrame(card, fg_color="transparent")
        steps.pack(fill="x", padx=14, pady=(0, 4))
        self.vsl_steps = {}
        col = None
        for i, (chave, nome) in enumerate(VSL_ETAPAS):
            if i % 6 == 0:
                col = ctk.CTkFrame(steps, fg_color="transparent")
                col.pack(side="left", fill="x", expand=True, anchor="n")
            linha = ctk.CTkFrame(col, fg_color="transparent")
            linha.pack(fill="x", pady=1)
            ic = ctk.CTkLabel(linha, text="", image=icon("loader", 13, OFF),
                              width=20, height=20)
            ic.pack(side="left", padx=(0, 6))
            lb = ctk.CTkLabel(linha, text=nome, text_color=OFF, anchor="w",
                              font=ctk.CTkFont(size=11))
            lb.pack(side="left")
            self.vsl_steps[chave] = (ic, lb)
        self._vsl_t0, self._vsl_dur = {}, {}
        self._vsl_fim_total, self._vsl_tique_id = False, None
        self.vsl_tempo_total = ctk.CTkLabel(card, text="", text_color=TXT_DIM, anchor="w",
                                            font=ctk.CTkFont(size=11, weight="bold"))
        self.vsl_tempo_total.pack(anchor="w", padx=14, pady=(2, 0))
        self.vsl_bar = ctk.CTkProgressBar(card, height=6, corner_radius=3,
                                          fg_color=GLASS_3, progress_color=ACCENT)
        self.vsl_bar.set(0)
        self.vsl_bar.pack(fill="x", padx=14, pady=(6, 10))
        self.vsl_log = ctk.CTkTextbox(card, height=150, fg_color=GLASS_2,
                                      border_width=0, text_color=TXT_DIM,
                                      corner_radius=R_PNL, wrap="none",
                                      font=ctk.CTkFont(family="Menlo" if MACOS
                                                       else "Consolas", size=10))
        self.vsl_log.configure(state="disabled")
        self._vsl_log_aberto = False

        # 4. revisão
        card, head = self._step_card("", "check", "Revisar antes de gerar",
                                     parent=v)
        self.vsl_review_card = card
        self.vsl_review_sum = ctk.CTkLabel(card, text="", text_color=TXT,
                                           justify="left", anchor="w",
                                           wraplength=680,
                                           font=ctk.CTkFont(size=12))
        self.vsl_review_sum.pack(anchor="w", fill="x", padx=14)
        self.vsl_review_warn = ctk.CTkLabel(card, text="", text_color=AMBER,
                                            justify="left", anchor="w",
                                            wraplength=680,
                                            font=ctk.CTkFont(size=11))
        self.vsl_review_warn.pack(anchor="w", fill="x", padx=14, pady=(4, 0))
        self.vsl_review_box = ctk.CTkTextbox(card, height=170, fg_color=GLASS_2,
                                             border_width=0, text_color=TXT,
                                             corner_radius=R_PNL, wrap="word",
                                             font=ctk.CTkFont(size=11))
        self.vsl_review_box.pack(fill="x", padx=14, pady=(8, 8))
        self.vsl_review_box.configure(state="disabled")
        # grafias parecidas com o nome antigo que o transcritor escreveu diferente
        self.vsl_var_box = ctk.CTkFrame(card, fg_color="transparent", height=4)
        self.vsl_var_box.pack(fill="x", padx=14, pady=(0, 6))
        rrow = ctk.CTkFrame(card, fg_color="transparent")
        rrow.pack(fill="x", padx=14, pady=(0, 12))
        self.vsl_gen_btn = ctk.CTkButton(
            rrow, text="  Gerar áudio novo", image=icon("arrow", 16, INK),
            compound="right", height=36, width=200, corner_radius=R_CTRL,
            fg_color=GREEN, hover_color=GREEN_HOVER, text_color=INK,
            font=ctk.CTkFont(size=13, weight="bold"), command=self._vsl_gerar)
        self.vsl_gen_btn.pack(side="left")
        ctk.CTkButton(rrow, text="  Ver transcrição", image=icon("folder", 13, TXT),
                      compound="left", height=36, width=150, fg_color=GLASS_3,
                      hover_color=BORDER, text_color=TXT,
                      command=self._vsl_abrir_work).pack(side="left", padx=8)
        ctk.CTkLabel(rrow, text="A geração leva cerca de 35 s por trecho regravado",
                     text_color=TXT_DIM, font=ctk.CTkFont(size=10)).pack(
            side="left", padx=6)

        # 5. resultado
        card, head = self._step_card("", "check", "Pronto", parent=v)
        self.vsl_result_card = card
        self.vsl_result_sum = ctk.CTkLabel(card, text="", text_color=TXT,
                                           justify="left", anchor="w",
                                           wraplength=680,
                                           font=ctk.CTkFont(size=12))
        self.vsl_result_sum.pack(anchor="w", fill="x", padx=14)
        self.vsl_result_warn = ctk.CTkLabel(card, text="", text_color=AMBER,
                                            justify="left", anchor="w",
                                            wraplength=680,
                                            font=ctk.CTkFont(size=11))
        self.vsl_result_warn.pack(anchor="w", fill="x", padx=14, pady=(4, 0))
        prow = ctk.CTkFrame(card, fg_color="transparent")
        prow.pack(fill="x", padx=14, pady=(10, 12))
        self.vsl_play_btn = ctk.CTkButton(
            prow, text="  Ouvir", image=icon("play", 14, INK),
            compound="left", height=36, width=120, corner_radius=R_CTRL,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"), command=self._vsl_ouvir)
        self.vsl_play_btn.pack(side="left")
        ctk.CTkButton(prow, text="  Abrir pasta", image=icon("folder", 13, TXT),
                      compound="left", height=36, width=140, fg_color=GLASS_3,
                      hover_color=BORDER, text_color=TXT,
                      command=lambda: open_in_finder(self.outdir)).pack(
            side="left", padx=8)
        b_est = ctk.CTkButton(prow, text="  Usar no Estúdio", image=icon("arrow", 14, TXT),
                              compound="right", height=36, width=160, fg_color=GLASS_3,
                              hover_color=BORDER, text_color=TXT,
                              command=self._vsl_usar_no_estudio)
        b_est.pack(side="left")
        Tooltip(b_est, "Leva o áudio novo para o Estúdio, na bandeja HeyGen. Nada é "
                       "enviado nem cobrado até você clicar em Gerar vídeo lá.")

        # aplicar o áudio novo no vídeo original pela HeyGen (só quando a
        # entrada foi um vídeo) — é o único ponto da aba que sai da máquina
        self.vsl_lip_row = ctk.CTkFrame(card, fg_color="transparent")
        linha = ctk.CTkFrame(self.vsl_lip_row, fg_color="transparent")
        linha.pack(fill="x")
        ctk.CTkLabel(linha, text="Aplicar no vídeo original (Lipsync HeyGen)",
                     text_color=TXT, font=ctk.CTkFont(size=12, weight="bold")).pack(
            side="left")
        self.vsl_lip_mode = ChipGroup(linha, ["Rápido", "Preciso"], "Rápido",
                                      lambda v: None)
        self.vsl_lip_mode.pack(side="left", padx=10)
        self.vsl_lip_btn = ctk.CTkButton(
            linha, text="  Aplicar", image=icon("film", 14, INK),
            compound="left", height=32, width=120, corner_radius=R_CTRL,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(size=12, weight="bold"), command=self._vsl_lipsync)
        self.vsl_lip_btn.pack(side="left")
        self.vsl_lip_status = self._hint(linha, "", margem=520)
        self.vsl_lip_status.pack(side="left", padx=10)
        self._aviso_heygen(self.vsl_lip_row,
                           "Integra com a HeyGen: envia o vídeo original e o áudio "
                           "novo para a conta e gasta créditos do plano. O custo real "
                           "aparece medido no saldo ao terminar.").pack(
            fill="x", pady=(6, 0))

        # trocar o pote nas imagens do vídeo (Higgsfield) — só com vídeo na entrada
        self.vsl_pote_row = ctk.CTkFrame(card, fg_color="transparent")
        linha = ctk.CTkFrame(self.vsl_pote_row, fg_color="transparent")
        linha.pack(fill="x")
        ctk.CTkLabel(linha, text="Trocar o pote no vídeo", text_color=TXT,
                     font=ctk.CTkFont(size=12, weight="bold")).pack(side="left")
        ctk.CTkButton(linha, text="  Abrir troca de potes", image=icon("film", 14, INK),
                      compound="left", height=32, width=190, corner_radius=R_CTRL,
                      fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      font=ctk.CTkFont(size=12, weight="bold"),
                      command=self._vsl_trocar_potes).pack(side="left", padx=10)
        self._hint(linha, "acha as cenas com o pote antigo, gera imagem e vídeo com o "
                          "pote novo no Higgsfield e monta o MP4 + XML com as legendas "
                          "refeitas", margem=420).pack(side="left")

        self._vsl_checar_ambiente()
        self._vsl_set_state(0)

    # -- linhas de troca ------------------------------------------------------
    def _vsl_add_row(self, antigo: str = "", novo: str = "", falado: str = ""):
        row = ctk.CTkFrame(self.vsl_rows_box, fg_color="transparent")
        row.pack(fill="x", pady=2)
        e1 = ctk.CTkEntry(row, height=32, fg_color=GLASS_2, border_color=BORDER,
                          text_color=TXT, placeholder_text="Palavra antiga")
        e1.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(row, text="", image=icon("arrow", 14, CYAN), width=30,
                     height=20).pack(side="left", padx=4)
        e2 = ctk.CTkEntry(row, height=32, fg_color=GLASS_2, border_color=BORDER,
                          text_color=TXT, placeholder_text="Palavra nova")
        e2.pack(side="left", fill="x", expand=True)
        # como a voz deve falar o termo novo ("Jell" lido como "gel"): o texto e a
        # legenda continuam com a grafia certa, só a voz usa esta forma
        e3 = ctk.CTkEntry(row, height=32, width=190, fg_color=GLASS_2, border_color=BORDER,
                          text_color=TXT, placeholder_text="como se fala (opcional)")
        e3.pack(side="left", padx=(6, 0))
        Tooltip(e3, "Opcional. Escreva o termo novo do jeito que ele SOA, quando a voz "
                    "ou a conferência erram a pronúncia. Ex.: Honey Jell Power → "
                    "“Honey Gel Power”. O texto, o SRT e as legendas continuam com a "
                    "grafia certa.")
        ctk.CTkButton(row, text="", image=icon("x", 12, TXT_DIM), width=30,
                      height=30, fg_color=GLASS_2, hover_color=RED,
                      command=lambda: self._vsl_remove_row(row)).pack(
            side="left", padx=(6, 0))
        if antigo:
            e1.insert(0, antigo)
        if novo:
            e2.insert(0, novo)
        if falado:
            e3.insert(0, falado)
        for e in (e1, e2, e3):
            e.bind("<KeyRelease>", lambda _e: self._vsl_save_rows())
        self.vsl_rows.append((row, e1, e2, e3))
        if not antigo:
            e1.focus_set()
        self.after(20, self._ajustar_rolagem_suave)

    def _vsl_remove_row(self, row):
        def agora():
            self.vsl_rows = [r for r in self.vsl_rows if r[0] is not row]
            try:
                row.destroy()
            except Exception:
                pass
            if not self.vsl_rows:
                self._vsl_add_row()
            self._vsl_save_rows()
        self.after(10, agora)

    def _vsl_pares(self) -> list:
        out = []
        for r in self.vsl_rows:
            try:
                out.append((r[1].get().strip(), r[2].get().strip()))
            except Exception:
                pass
        return out

    def _vsl_falados(self) -> dict:
        """{termo novo: como a voz deve falar} das linhas com pronúncia."""
        out = {}
        for r in self.vsl_rows:
            try:
                novo, falado = r[2].get().strip(), r[3].get().strip()
            except Exception:
                continue
            if novo and falado and falado != novo:
                out[novo] = falado
        return out

    def _vsl_save_rows(self):
        linhas = []
        for r in self.vsl_rows:
            try:
                a, b, f = r[1].get().strip(), r[2].get().strip(), r[3].get().strip()
            except Exception:
                continue
            if a or b:
                linhas.append([a, b, f] if f else [a, b])
        self.cfg["vsl_swaps"] = linhas
        save_cfg(self.cfg)

    def _vsl_lang_changed(self, valor: str):
        self.cfg["vsl_lang"] = VSL_LANGS.get(valor, "en")
        save_cfg(self.cfg)

    def _vsl_voz_changed(self, valor: str):
        self.cfg["vsl_voz"] = VSL_VOZES.get(valor, "local")
        save_cfg(self.cfg)

    def _vsl_config_voz(self, perguntar: bool) -> bool:
        """Passa a escolha de voz para o runner. Com HeyGen e `perguntar`,
        confirma o gasto antes. False = o usuário cancelou."""
        r = self.vsl_runner
        quer = self.cfg.get("vsl_voz", "local") == "heygen"
        if quer and not self.api:
            messagebox.showinfo(APP_NAME, "Para usar “Local + HeyGen”, entre na sua conta "
                                "HeyGen primeiro (botão no topo). Ou escolha “Local”.",
                                parent=self)
            return False
        if quer and perguntar:
            minutos = float(self.vsl_resultado.get("minutos") or 0)
            taxa = self._vc_taxa()
            custo = (f"Estimativa pelo que já foi medido: ~{max(1, math.ceil(minutos * taxa))} "
                     "créditos." if taxa and minutos else
                     "A HeyGen não publica o preço da troca de voz; o saldo mostra o "
                     "débito ao terminar.")
            resp = messagebox.askyesnocancel(
                APP_NAME,
                "Acabamento de voz no HeyGen\n\n"
                "• O app clona a voz de cada locutor das frases trocadas na sua conta "
                "HeyGen (uma voz por locutor, com o nome “VSL …”) e apaga essas vozes da conta assim que termina.\n"
                f"• Depois troca a voz das frases regravadas (~{minutos:.1f} min). {custo}\n"
                "• Use só com voz que você tem permissão de usar.\n\n"
                "Se o HeyGen falhar, o áudio sai com a voz local.\n\n"
                "Sim = com HeyGen   ·   Não = só local desta vez   ·   Cancelar = não gerar",
                parent=self)
            if resp is None:
                return False
            quer = bool(resp)
        r.voz_hg = quer
        r.api = self.api if quer else None
        return True

    def _vsl_music_changed(self):
        self.cfg["vsl_music"] = bool(self.vsl_music.get())
        save_cfg(self.cfg)

    def _vsl_toggle_log(self):
        self._vsl_log_aberto = not self._vsl_log_aberto
        if self._vsl_log_aberto:
            self.vsl_log.pack(fill="x", padx=14, pady=(0, 12))
            self.vsl_log_toggle.configure(text="Esconder")
        else:
            self.vsl_log.pack_forget()
            self.vsl_log_toggle.configure(text="Detalhes")
        self.after(20, self._ajustar_rolagem_suave)

    # ---------------------------------------------------------------------
    #  Legenda (transcrição por palavra + SRT, local)
    # ---------------------------------------------------------------------
    def _aviso_heygen(self, parent, texto: str):
        """Aviso padrão onde algo da bandeja Local toca a HeyGen."""
        row = ctk.CTkFrame(parent, fg_color="transparent")
        ic_lbl(row, "globe", 14, AMBER, pad=(0, 6)).pack_configure(pady=0)
        self._hint(row, texto, cor=AMBER, margem=200).pack(side="left", fill="x",
                                                          expand=True)
        return row

    def _build_legenda_view(self):
        self.legenda_view = ctk.CTkFrame(self.stage, fg_color="transparent")
        v = self.legenda_view
        self.leg_src = ""
        self.leg_words: list = []
        self.leg_dur = 0.0
        self.leg_runner: LegendaRunner | None = None
        self.leg_blocos: list = []

        topo = self._card(v)
        topo.pack(fill="x", pady=4)
        th = ctk.CTkFrame(topo, fg_color="transparent")
        th.pack(fill="x", padx=14, pady=(10, 2))
        IconLabel(th, "captions", "Transcrever e legendar", size=17, fsize=13).pack(
            side="left")
        self._hint(topo, "Transcreve o áudio com o modelo large-v3 e tempo de cada "
                         "palavra, deixa você corrigir o texto e monta o SRT com as "
                         "opções do Premiere: uma ou duas linhas, limite de caracteres, "
                         "duração mínima e intervalo entre legendas. Sem intervalo, cada "
                         "legenda vai até o começo da seguinte, sem buracos.").pack(
            anchor="w", fill="x", padx=14, pady=(0, 12))

        # 1. arquivo
        card, head = self._step_card("1", "speaker", "Arquivo", parent=v,
                                     hint="Áudio ou vídeo")
        drop, self.leg_name, self.leg_meta, _p = self._drop_row(
            card, "speaker", "Nenhum arquivo escolhido",
            "Arraste aqui: MP3, WAV, M4A ou MP4", "Escolher", self._leg_pick)
        self._bind_drop(drop, "legenda")
        opts = ctk.CTkFrame(card, fg_color="transparent")
        opts.pack(fill="x", padx=14, pady=(0, 8))
        ctk.CTkLabel(opts, text="Idioma", text_color=TXT_DIM,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(side="left",
                                                                     padx=(0, 8))
        self.leg_lang = ChipGroup(opts, ["Auto", "PT", "EN", "ES"],
                                  self.cfg.get("leg_lang", "Auto"),
                                  lambda v: self._salvar_leg_opcoes())
        self.leg_lang.pack(side="left")
        acao = ctk.CTkFrame(card, fg_color="transparent")
        acao.pack(fill="x", padx=14, pady=(0, 12))
        self.leg_go_btn = ctk.CTkButton(
            acao, text="  Transcrever", image=icon("arrow", 16, INK),
            compound="right", height=36, width=160, corner_radius=R_CTRL,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"), command=self._leg_transcrever)
        self.leg_go_btn.pack(side="left")
        self.leg_cancel_btn = ctk.CTkButton(
            acao, text="  Cancelar", image=icon("x", 12, TXT_DIM), compound="left",
            height=36, width=110, corner_radius=R_CTRL, fg_color=GLASS_2,
            hover_color=RED, text_color=TXT_DIM, command=self._leg_cancel)
        self.leg_status = self._hint(acao, "", margem=420)
        self.leg_status.pack(side="left", padx=12)

        # andamento
        card, head = self._step_card("", "loader", "Andamento", parent=v)
        self.leg_prog_card = card
        self.leg_log_toggle = ctk.CTkButton(head, text="Detalhes", width=80, height=26,
                                            fg_color=GLASS_2, hover_color=GLASS_3,
                                            text_color=TXT_DIM,
                                            font=ctk.CTkFont(size=11),
                                            command=self._leg_toggle_log)
        self.leg_log_toggle.pack(side="right")
        self.leg_bar = ctk.CTkProgressBar(card, height=6, corner_radius=3,
                                          fg_color=GLASS_3, progress_color=ACCENT)
        self.leg_bar.set(0)
        self.leg_bar.pack(fill="x", padx=14, pady=(4, 10))
        self.leg_log = ctk.CTkTextbox(card, height=130, fg_color=GLASS_2,
                                      border_width=0, text_color=TXT_DIM,
                                      corner_radius=R_CTRL, wrap="none",
                                      font=ctk.CTkFont(family="Menlo" if MACOS
                                                       else "Consolas", size=10))
        self.leg_log.configure(state="disabled")
        self._leg_log_aberto = False

        # 2. texto
        card, head = self._step_card("2", "film", "Texto transcrito", parent=v,
                                     hint="Corrija nomes e termos; o tempo de cada "
                                          "palavra é mantido. Cmd/Ctrl+Z desfaz")
        self.leg_text_card = card
        ctk.CTkButton(head, text="Voltar ao original", width=130, height=26,
                      fg_color=GLASS_2, hover_color=GLASS_3, text_color=TXT_DIM,
                      font=ctk.CTkFont(size=11),
                      command=self._leg_texto_original).pack(side="right")
        # busca no texto: lupa, campo, anterior/próxima
        brow = ctk.CTkFrame(card, fg_color="transparent")
        brow.pack(fill="x", padx=14, pady=(0, 6))
        ic_lbl(brow, "search", 15, TXT_DIM, pad=(0, 6)).pack_configure(pady=0)
        self.leg_busca = ctk.CTkEntry(brow, height=30, width=260, fg_color=GLASS_2,
                                      border_color=BORDER, text_color=TXT,
                                      placeholder_text="Buscar no texto")
        self.leg_busca.pack(side="left")
        self.leg_busca.bind("<Return>", lambda e: self._leg_buscar(1))
        self.leg_busca.bind("<Shift-Return>", lambda e: self._leg_buscar(-1))
        self.leg_busca.bind("<KeyRelease>", lambda e: self._leg_buscar(0))
        ctk.CTkButton(brow, text="▲", width=30, height=30, fg_color=GLASS_2,
                      hover_color=GLASS_3, text_color=TXT, font=ctk.CTkFont(size=11),
                      command=lambda: self._leg_buscar(-1)).pack(side="left", padx=(6, 2))
        ctk.CTkButton(brow, text="▼", width=30, height=30, fg_color=GLASS_2,
                      hover_color=GLASS_3, text_color=TXT, font=ctk.CTkFont(size=11),
                      command=lambda: self._leg_buscar(1)).pack(side="left")
        self.leg_busca_info = ctk.CTkLabel(brow, text="", text_color=TXT_DIM,
                                           font=ctk.CTkFont(size=11))
        self.leg_busca_info.pack(side="left", padx=10)
        self.leg_text = ctk.CTkTextbox(card, height=180, fg_color=GLASS_2,
                                       border_width=0, text_color=TXT,
                                       corner_radius=R_CTRL, wrap="word",
                                       font=ctk.CTkFont(size=12))
        self.leg_text.pack(fill="x", padx=14, pady=(0, 12))
        self._preparar_textbox(self.leg_text)
        try:
            self.leg_text._textbox.tag_configure("busca", background="#5E5536",
                                                 foreground="#ECEFF4")
            self.leg_text._textbox.tag_configure("busca_atual", background="#EBCB8B",
                                                 foreground=INK)
        except Exception:
            pass
        self._leg_busca_pos = 0

        # 3. opções
        card, head = self._step_card("3", "ratio", "Opções da legenda", parent=v)
        self.leg_opts_card = card
        grid = ctk.CTkFrame(card, fg_color="transparent")
        grid.pack(fill="x", padx=14, pady=(0, 6))

        def rotulo(pai, texto):
            return ctk.CTkLabel(pai, text=texto, width=150, anchor="w",
                                text_color=TXT_DIM,
                                font=ctk.CTkFont(size=11, weight="bold"))

        r1 = ctk.CTkFrame(grid, fg_color="transparent")
        r1.pack(fill="x", pady=3)
        rotulo(r1, "Layout").pack(side="left")
        self.leg_layout = ChipGroup(r1, LAYOUTS, self.cfg.get("leg_layout", LAYOUTS[1])
                                    if self.cfg.get("leg_layout") in LAYOUTS
                                    else LAYOUTS[1], self._leg_layout_changed)
        self.leg_layout.pack(side="left")
        self.leg_chars = SliderRow(grid, "ratio", "Máximo de caracteres por linha",
                                   "", 16, 64, 48, int(self.cfg.get("leg_chars", 42)),
                                   lambda v: f"{int(v)}",
                                   lambda v: self._salvar_leg_opcoes())
        self.leg_chars.pack(fill="x", pady=2)
        self.leg_min = SliderRow(grid, "clock", "Duração mínima",
                                 "", 0.5, 6.0, 55, float(self.cfg.get("leg_min", 3.0)),
                                 lambda v: f"{v:.1f} s",
                                 lambda v: self._salvar_leg_opcoes())
        self.leg_min.pack(fill="x", pady=2)
        self.leg_gap = SliderRow(grid, "padding", "Intervalo entre legendas",
                                 "0 = uma legenda vai até o começo da próxima",
                                 0.0, 0.5, 25, float(self.cfg.get("leg_gap_s", 0.0)),
                                 lambda v: f"{v:.2f} s",
                                 lambda v: self._salvar_leg_opcoes(), color=GREEN)
        self.leg_gap.pack(fill="x", pady=2)
        r6 = ctk.CTkFrame(grid, fg_color="transparent")
        r6.pack(fill="x", pady=(6, 2))
        self.leg_pont = ctk.CTkSwitch(r6, text="  Remover pontuação",
                                      progress_color=ACCENT, fg_color=GLASS_3,
                                      text_color=TXT, font=ctk.CTkFont(size=12),
                                      command=self._salvar_leg_opcoes)
        if self.cfg.get("leg_pont"):
            self.leg_pont.select()
        self.leg_pont.pack(side="left")
        arow = ctk.CTkFrame(card, fg_color="transparent")
        arow.pack(fill="x", padx=14, pady=(4, 12))
        self.leg_gen_btn = ctk.CTkButton(
            arow, text="  Gerar legenda", image=icon("arrow", 16, INK),
            compound="right", height=36, width=170, corner_radius=R_CTRL,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"), command=self._leg_gerar)
        self.leg_gen_btn.pack(side="left")
        self.leg_gen_status = self._hint(arow, "", margem=420)
        self.leg_gen_status.pack(side="left", padx=12)

        # 4. SRT
        card, head = self._step_card("4", "captions", "Legenda (SRT)", parent=v,
                                     hint="Pode editar aqui antes de salvar")
        self.leg_srt_card = card
        self.leg_srt = ctk.CTkTextbox(card, height=220, fg_color=GLASS_2,
                                      border_width=0, text_color=TXT,
                                      corner_radius=R_CTRL, wrap="none",
                                      font=ctk.CTkFont(family="Menlo" if MACOS
                                                       else "Consolas", size=11))
        self.leg_srt.pack(fill="x", padx=14, pady=(0, 8))
        self._preparar_textbox(self.leg_srt)
        srow = ctk.CTkFrame(card, fg_color="transparent")
        srow.pack(fill="x", padx=14, pady=(0, 12))
        ctk.CTkButton(srow, text="  Salvar SRT", image=icon("download", 14, INK),
                      compound="left", height=36, width=150, corner_radius=R_CTRL,
                      fg_color=GREEN, hover_color=GREEN_HOVER, text_color=INK,
                      font=ctk.CTkFont(size=13, weight="bold"),
                      command=self._leg_salvar).pack(side="left")
        ctk.CTkButton(srow, text="  Abrir pasta", image=icon("folder", 13, TXT),
                      compound="left", height=36, width=140, fg_color=GLASS_3,
                      hover_color=BORDER, text_color=TXT,
                      command=lambda: open_in_finder(self.outdir)).pack(side="left",
                                                                        padx=8)
        self.leg_srt_status = self._hint(srow, "", margem=440)
        self.leg_srt_status.pack(side="left", padx=6)

        for c in (self.leg_prog_card, self.leg_text_card, self.leg_opts_card,
                  self.leg_srt_card):
            c.pack_forget()
        self._leg_layout_changed(self.leg_layout.get(), salvar=False)
        self._leg_set_state(False)

    def _leg_layout_changed(self, valor: str, salvar: bool = True):
        """Com “Uma palavra”, limite de caracteres e duração mínima não se
        aplicam: ficam apagados e travados."""
        aplica = valor != LAYOUTS[2]
        self.leg_chars.habilitar(aplica)
        self.leg_min.habilitar(aplica)
        if salvar:
            self._salvar_leg_opcoes()

    def _salvar_leg_opcoes(self, *_a):
        self.cfg.update({
            "leg_lang": self.leg_lang.get(), "leg_layout": self.leg_layout.get(),
            "leg_chars": int(self.leg_chars.get()),
            "leg_min": round(float(self.leg_min.get()), 1),
            "leg_gap_s": round(float(self.leg_gap.get()), 2),
            "leg_pont": bool(self.leg_pont.get())})
        self.cfg.pop("leg_gap", None)
        self.cfg.pop("leg_fps", None)
        save_cfg(self.cfg)

    def _leg_buscar(self, direcao: int):
        """Realça todas as ocorrências e vai para a anterior/próxima."""
        tx = self.leg_text._textbox
        termo = self.leg_busca.get().strip()
        tx.tag_remove("busca", "1.0", "end")
        tx.tag_remove("busca_atual", "1.0", "end")
        if not termo:
            self.leg_busca_info.configure(text="")
            return
        achados = []
        pos = "1.0"
        while True:
            pos = tx.search(termo, pos, stopindex="end", nocase=True)
            if not pos:
                break
            fim = f"{pos}+{len(termo)}c"
            achados.append((pos, fim))
            tx.tag_add("busca", pos, fim)
            pos = fim
        if not achados:
            self.leg_busca_info.configure(text="Nada encontrado", text_color=AMBER)
            return
        if direcao:
            self._leg_busca_pos = (self._leg_busca_pos + direcao) % len(achados)
        else:
            self._leg_busca_pos = min(self._leg_busca_pos, len(achados) - 1)
        ini, fim = achados[self._leg_busca_pos]
        tx.tag_add("busca_atual", ini, fim)
        tx.see(ini)
        self.leg_busca_info.configure(
            text=f"{self._leg_busca_pos + 1} de {len(achados)}", text_color=TXT_DIM)

    def _leg_pick(self):
        p = filedialog.askopenfilename(
            title="Arquivo para transcrever (áudio ou vídeo)",
            filetypes=[("Áudio ou vídeo", " ".join(f"*{e}" for e in VSL_EXT))])
        if p:
            self._leg_set_src(p)

    def _leg_set_src(self, p: str):
        self.leg_src = p
        self.leg_name.configure(text=Path(p).name)
        dur = FF.duration(p)
        self.leg_meta.configure(text=f"{fmt_time(dur)} · pronto para transcrever"
                                if dur else "Pronto para transcrever")
        self.leg_words = []
        for c in (self.leg_text_card, self.leg_opts_card, self.leg_srt_card):
            c.pack_forget()
        self.leg_status.configure(text="", text_color=TXT_DIM)
        self._leg_set_state(False)

    def _leg_set_state(self, ocupado: bool):
        pode = bool(self.leg_src) and self.vsl_env.ok
        self.leg_go_btn.configure(
            state="disabled" if (ocupado or not pode) else "normal",
            text="  Transcrevendo..." if ocupado else "  Transcrever")
        if ocupado:
            self.leg_cancel_btn.pack(side="left", padx=(8, 0))
        else:
            self.leg_cancel_btn.pack_forget()
        if not self.vsl_env.ok:
            self.leg_status.configure(
                text="Falta o ambiente local (" + ", ".join(self.vsl_env.faltando)
                     + "). Instale pela aba VSL.", text_color=AMBER)

    def _leg_toggle_log(self):
        self._leg_log_aberto = not self._leg_log_aberto
        if self._leg_log_aberto:
            self.leg_log.pack(fill="x", padx=14, pady=(0, 12))
            self.leg_log_toggle.configure(text="Esconder")
        else:
            self.leg_log.pack_forget()
            self.leg_log_toggle.configure(text="Detalhes")
        self.after(20, self._ajustar_rolagem_suave)

    def _leg_log_add(self, linha: str):
        try:
            self.leg_log.configure(state="normal")
            self.leg_log.insert("end", linha + "\n")
            total = int(self.leg_log.index("end-1c").split(".")[0])
            if total > 300:
                self.leg_log.delete("1.0", f"{total - 200}.0")
            self.leg_log.see("end")
            self.leg_log.configure(state="disabled")
        except Exception:
            pass

    def _leg_transcrever(self):
        if self.leg_runner is not None or not self.leg_src:
            return
        self.vsl_env = VslEnv()
        if not self.vsl_env.ok:
            self._leg_set_state(False)
            return
        lang = {"Auto": "auto", "PT": "pt", "EN": "en", "ES": "es"}[self.leg_lang.get()]
        self.leg_log.configure(state="normal")
        self.leg_log.delete("1.0", "end")
        self.leg_log.configure(state="disabled")
        self.leg_prog_card.pack(fill="x", pady=4, after=self.leg_prog_card.master
                                .winfo_children()[1])
        self.leg_bar.configure(mode="indeterminate")
        self.leg_bar.start()
        self.leg_runner = LegendaRunner(
            self.vsl_env, self.leg_src, lang,
            on_status=lambda t: self.after(0, lambda: self.leg_status.configure(
                text=t, text_color=TXT_DIM)),
            on_log=lambda l: self.after(0, lambda: self._leg_log_add(l)),
            on_done=lambda w, d, e: self.after(0, lambda: self._leg_done(w, d, e)))
        self._leg_set_state(True)
        self.leg_status.configure(text="Começando...", text_color=TXT_DIM)
        self.leg_runner.start()

    def _leg_cancel(self):
        if self.leg_runner is not None:
            self.leg_runner.cancelar()
            self.leg_status.configure(text="Cancelando...", text_color=TXT_DIM)

    def _leg_done(self, palavras: list, duracao: float, erro: str):
        self.leg_runner = None
        try:
            self.leg_bar.stop()
            self.leg_bar.configure(mode="determinate")
            self.leg_bar.set(1.0 if not erro else 0)
        except Exception:
            pass
        self._leg_set_state(False)
        if erro == "cancelado":
            self.leg_status.configure(text="Cancelado.", text_color=TXT_DIM)
            return
        if erro:
            self.leg_status.configure(text=f"Não deu: {erro}"[:200], text_color=RED)
            if not self._leg_log_aberto:
                self._leg_toggle_log()
            return
        if not palavras:
            self.leg_status.configure(text="O transcritor não encontrou fala no arquivo.",
                                      text_color=AMBER)
            return
        self.leg_words, self.leg_dur = palavras, duracao
        self.leg_status.configure(
            text=f"{len(palavras)} palavras transcritas. Revise o texto abaixo e "
                 "clique em Gerar legenda.", text_color=GREEN)
        self._leg_texto_original()
        self.leg_text_card.pack(fill="x", pady=4)
        self.leg_opts_card.pack(fill="x", pady=4)
        self.leg_srt_card.pack_forget()
        self.after(200, lambda: self._rolar_ate(self.leg_text_card))
        self._leg_gerar()

    def _leg_texto_original(self):
        """Mostra a transcrição com uma frase por linha (mais fácil de revisar)."""
        linhas, atual = [], []
        for w, _a, _b in self.leg_words:
            atual.append(w)
            if w.rstrip("\"”')").endswith((".", "?", "!", "…")):
                linhas.append(" ".join(atual))
                atual = []
        if atual:
            linhas.append(" ".join(atual))
        self.leg_text.delete("1.0", "end")
        self.leg_text.insert("1.0", "\n".join(linhas))
        try:
            # o desfazer começa daqui: Cmd/Ctrl+Z não apaga o texto carregado
            self.leg_text._textbox.edit_reset()
        except Exception:
            pass
        self._leg_busca_pos = 0
        self._leg_buscar(0)

    def _leg_gerar(self):
        if not self.leg_words:
            self.leg_gen_status.configure(text="Transcreva o arquivo primeiro.",
                                          text_color=RED)
            return
        self._salvar_leg_opcoes()
        texto = self.leg_text.get("1.0", "end").strip()
        alinhadas = alinhar_texto_a_palavras(texto, self.leg_words)
        gap = round(float(self.leg_gap.get()), 2)
        self.leg_blocos = montar_legendas(
            alinhadas, self.leg_layout.get(), int(self.leg_chars.get()),
            float(self.leg_min.get()), gap, bool(self.leg_pont.get()), self.leg_dur)
        self.leg_srt.delete("1.0", "end")
        self.leg_srt.insert("1.0", srt_de_blocos(self.leg_blocos))
        try:
            self.leg_srt._textbox.edit_reset()
        except Exception:
            pass
        n = len(self.leg_blocos)
        self.leg_gen_status.configure(
            text=f"{n} legenda{'s' if n != 1 else ''} · sem buracos entre elas"
                 if gap == 0 else
                 f"{n} legenda{'s' if n != 1 else ''} · intervalo de {gap:.2f} s",
            text_color=GREEN)
        self.leg_srt_status.configure(text="", text_color=TXT_DIM)
        self.leg_srt_card.pack(fill="x", pady=4)
        self.after(20, self._ajustar_rolagem_suave)

    def _leg_salvar(self):
        texto = self.leg_srt.get("1.0", "end").strip()
        blocos = blocos_de_srt(texto)
        if not blocos:
            self.leg_srt_status.configure(text="O SRT está vazio ou mal formado.",
                                          text_color=RED)
            return
        # renumera, garante a ordem e corta invasões; o resto dos tempos que o
        # usuário editou fica como está
        blocos = sem_sobreposicao(blocos)
        try:
            self.outdir = pasta_valida(self.outdir)
        except RuntimeError as exc:
            self.leg_srt_status.configure(text=str(exc), text_color=RED)
            return
        stem = Path(self.leg_src).stem if self.leg_src else "legenda"
        dest = Path(self.outdir) / f"{stem}.srt"
        i = 2
        while dest.exists():
            dest = Path(self.outdir) / f"{stem}_{i}.srt"
            i += 1
        dest.write_text(srt_de_blocos(blocos), "utf-8")
        self.leg_srt_status.configure(text=f"Salvo: {dest.name}", text_color=GREEN)
        open_in_finder(self.outdir)

    # ---------------------------------------------------------------------
    #  Traduzir (HeyGen): vídeo pronto em outros idiomas
    # ---------------------------------------------------------------------
    def _build_trad_view(self):
        self.trad_view = ctk.CTkFrame(self.stage, fg_color="transparent")
        v = self.trad_view
        self.trad_src = ""
        self.trad_dur = 0.0
        self.trad_idiomas_todos: list[str] = []
        self.trad_sel: list[str] = [x for x in self.cfg.get("trad_idiomas", [])
                                    if isinstance(x, str)]
        self.trad_rodando = False
        self.trad_linhas: dict = {}

        topo = self._card(v)
        topo.pack(fill="x", pady=4)
        th = ctk.CTkFrame(topo, fg_color="transparent")
        th.pack(fill="x", padx=14, pady=(10, 2))
        IconLabel(th, "globe", "Traduzir vídeo", size=17, fsize=13).pack(side="left")
        self._hint(topo, "Traduz um vídeo pronto para outros idiomas com a voz do "
                         "próprio locutor e a boca sincronizada, direto na HeyGen. "
                         "Cada idioma vira um MP4 e um SRT na pasta de saída. O "
                         "preço é por minuto de vídeo e por idioma: 6 créditos no "
                         "modo Rápido, 10 no Preciso e 4 só com o áudio "
                         "traduzido.").pack(anchor="w", fill="x", padx=14,
                                            pady=(0, 12))

        card, _h = self._step_card("1", "film", "Vídeo", parent=v,
                                   hint="MP4 ou MOV, até 200 MB")
        drop, self.trad_nome, self.trad_meta, _p = self._drop_row(
            card, "film", "Nenhum vídeo escolhido", "Arraste aqui um MP4 ou MOV",
            "Escolher", self._trad_pick)
        self._bind_drop(drop, "traduzir")

        card, _h = self._step_card("2", "globe", "Idiomas", parent=v,
                                   hint="Um ou vários; cada um é cobrado à parte")
        self.trad_sel_lbl = self._hint(card, "", cor=TXT, tamanho=12)
        self.trad_sel_lbl.pack(anchor="w", fill="x", padx=14, pady=(0, 6))
        brow = ctk.CTkFrame(card, fg_color="transparent")
        brow.pack(fill="x", padx=14, pady=(0, 6))
        ic_lbl(brow, "search", 15, TXT_DIM, pad=(0, 6)).pack_configure(pady=0)
        self.trad_busca = ctk.CTkEntry(brow, height=30, width=300, fg_color=GLASS_2,
                                       border_color=BORDER, text_color=TXT,
                                       placeholder_text="Buscar em inglês: Spanish, "
                                                        "French, German...")
        self.trad_busca.pack(side="left")
        self.trad_busca.bind("<KeyRelease>", lambda e: self._trad_render_idiomas())
        ctk.CTkButton(brow, text="Limpar escolha", width=120, height=30,
                      fg_color=GLASS_2, hover_color=GLASS_3, text_color=TXT_DIM,
                      font=ctk.CTkFont(size=11),
                      command=self._trad_limpar_sel).pack(side="left", padx=8)
        self.trad_grade = ctk.CTkFrame(card, fg_color="transparent")
        self.trad_grade.pack(fill="x", padx=14, pady=(0, 12))
        self.trad_grade_info = self._hint(card, "", margem=300)
        self.trad_grade_info.pack(anchor="w", fill="x", padx=14, pady=(0, 10))

        card, _h = self._step_card("3", "gauge", "Opções", parent=v)
        grid = ctk.CTkFrame(card, fg_color="transparent")
        grid.pack(fill="x", padx=14, pady=(0, 10))

        def rotulo(pai, texto):
            return ctk.CTkLabel(pai, text=texto, width=96, anchor="w",
                                text_color=TXT_DIM,
                                font=ctk.CTkFont(size=11, weight="bold"))

        r1 = ctk.CTkFrame(grid, fg_color="transparent")
        r1.pack(fill="x", pady=3)
        rotulo(r1, "Modo").pack(side="left")
        self.trad_modo = ChipGroup(r1, list(TRAD_MODOS),
                                   self.cfg.get("trad_modo") if self.cfg.get("trad_modo")
                                   in TRAD_MODOS else "Rápido", self._trad_opcoes)
        self.trad_modo.pack(side="left")
        self._hint(grid, "Rápido serve para quem fala de frente para a câmera. "
                         "Preciso lida melhor com rosto de perfil, mão na frente da "
                         "boca e mais de uma pessoa. Só o áudio troca a voz e mantém "
                         "a boca original.", margem=230).pack(
            fill="x", padx=(96, 0), pady=(0, 2))
        r2 = ctk.CTkFrame(grid, fg_color="transparent")
        r2.pack(fill="x", pady=3)
        rotulo(r2, "Locutores").pack(side="left")
        self.trad_loc = ChipGroup(r2, ["Auto", "1", "2", "3"],
                                  self.cfg.get("trad_loc") if self.cfg.get("trad_loc")
                                  in ("Auto", "1", "2", "3") else "Auto",
                                  self._trad_opcoes)
        self.trad_loc.pack(side="left")
        self._hint(grid, "Dizer quantas pessoas falam ajuda a separar as vozes.",
                   margem=230).pack(fill="x", padx=(96, 0), pady=(0, 2))
        r3 = ctk.CTkFrame(grid, fg_color="transparent")
        r3.pack(fill="x", pady=(6, 2))
        self.trad_musica = ctk.CTkSwitch(r3, text="  Remover a música de fundo",
                                         progress_color=ACCENT, fg_color=GLASS_3,
                                         text_color=TXT, font=ctk.CTkFont(size=12),
                                         command=self._trad_opcoes)
        self.trad_musica.pack(side="left")
        self.trad_realce = ctk.CTkSwitch(r3, text="  Melhorar a voz",
                                         progress_color=ACCENT, fg_color=GLASS_3,
                                         text_color=TXT, font=ctk.CTkFont(size=12),
                                         command=self._trad_opcoes)
        self.trad_realce.pack(side="left", padx=24)
        if self.cfg.get("trad_musica"):
            self.trad_musica.select()
        if self.cfg.get("trad_realce"):
            self.trad_realce.select()

        acao = ctk.CTkFrame(card, fg_color="transparent")
        acao.pack(fill="x", padx=14, pady=(6, 12))
        self.trad_go_btn = ctk.CTkButton(
            acao, text="  Traduzir", image=icon("arrow", 16, INK),
            compound="right", height=36, width=150, corner_radius=R_CTRL,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"), command=self._trad_run)
        self.trad_go_btn.pack(side="left")
        self.trad_status = self._hint(acao, "", margem=420)
        self.trad_status.pack(side="left", padx=12)

        card, _h = self._step_card("", "loader", "Andamento", parent=v)
        self.trad_prog_card = card
        self.trad_rows = ctk.CTkFrame(card, fg_color="transparent")
        self.trad_rows.pack(fill="x", padx=14, pady=(0, 6))
        prow = ctk.CTkFrame(card, fg_color="transparent")
        prow.pack(fill="x", padx=14, pady=(4, 12))
        ctk.CTkButton(prow, text="  Abrir pasta", image=icon("folder", 13, TXT),
                      compound="left", height=32, width=140, fg_color=GLASS_3,
                      hover_color=BORDER, text_color=TXT,
                      command=lambda: open_in_finder(self.outdir)).pack(side="left")
        self.trad_prog_card.pack_forget()
        self._trad_pintar_sel()
        self._trad_render_idiomas()

    def _trad_opcoes(self, *_a):
        self.cfg.update({"trad_modo": self.trad_modo.get(),
                         "trad_loc": self.trad_loc.get(),
                         "trad_musica": bool(self.trad_musica.get()),
                         "trad_realce": bool(self.trad_realce.get()),
                         "trad_idiomas": list(self.trad_sel)})
        save_cfg(self.cfg)
        self._recalc()

    def _trad_pick(self):
        p = filedialog.askopenfilename(
            title="Vídeo para traduzir",
            filetypes=[("Vídeo", " ".join(f"*{e}" for e in VID_EXT))])
        if p:
            self._trad_set_src(p)

    def _trad_set_src(self, p: str):
        self.trad_src = p
        try:
            self.trad_dur = FF.duration(p)
        except Exception:
            self.trad_dur = 0.0
        mb = os.path.getsize(p) / (1024 * 1024) if os.path.exists(p) else 0
        self.trad_nome.configure(text=Path(p).name)
        self.trad_meta.configure(
            text=f"{fmt_time(self.trad_dur)} · {mb:.0f} MB"
                 + ("  ·  passa do limite de 200 MB da HeyGen" if mb > 200 else ""),
            text_color=RED if mb > 200 else TXT_DIM)
        self._recalc()

    def _trad_carregar_idiomas(self):
        if not self.api:
            self.trad_grade_info.configure(
                text="Entre na conta HeyGen para carregar a lista completa de "
                     "idiomas. Os mais usados já aparecem acima.", text_color=TXT_DIM)
            return
        self.trad_grade_info.configure(text="Carregando os idiomas da HeyGen...",
                                       text_color=TXT_DIM)
        api = self.api

        def work():
            try:
                lista = api.traducao_idiomas()
            except Exception as exc:
                lista, erro = [], str(exc)
            else:
                erro = ""
            self.after(0, lambda: self._trad_idiomas_prontos(lista, erro))
        threading.Thread(target=work, daemon=True).start()

    def _trad_idiomas_prontos(self, lista: list, erro: str):
        if lista:
            self.trad_idiomas_todos = lista
            self.trad_grade_info.configure(text=f"{len(lista)} idiomas disponíveis.",
                                           text_color=TXT_DIM)
        else:
            self.trad_grade_info.configure(
                text="Não deu para carregar os idiomas: " + erro_amigavel(erro)[:120],
                text_color=AMBER)
        self._trad_render_idiomas()

    def _trad_render_idiomas(self):
        for w in self.trad_grade.winfo_children():
            w.destroy()
        todos = self.trad_idiomas_todos or TRAD_FAVORITOS
        termo = self.trad_busca.get().strip().lower() if hasattr(self, "trad_busca") \
            else ""
        if termo:
            achados = [x for x in todos if termo in x.lower()]
        else:
            achados = [x for x in TRAD_FAVORITOS if x in todos] + \
                      [x for x in self.trad_sel if x not in TRAD_FAVORITOS]
        achados = list(dict.fromkeys(achados))[:24]
        if not achados:
            ctk.CTkLabel(self.trad_grade, text="Nenhum idioma com esse nome.",
                         text_color=TXT_DIM, font=ctk.CTkFont(size=11)).grid(
                row=0, column=0, sticky="w")
            return
        for i, nome in enumerate(achados):
            on = nome in self.trad_sel
            ctk.CTkButton(self.trad_grade, text=nome, height=28, corner_radius=R_PNL,
                          fg_color=CHIP_ON if on else GLASS_2,
                          hover_color=ACCENT_HOVER if on else GLASS_3,
                          text_color=INK if on else TXT,
                          font=ctk.CTkFont(size=11),
                          command=lambda n=nome: self._trad_toggle(n)).grid(
                row=i // 3, column=i % 3, sticky="ew", padx=3, pady=3)
        for c in range(3):
            self.trad_grade.grid_columnconfigure(c, weight=1)

    def _trad_toggle(self, nome: str):
        if nome in self.trad_sel:
            self.trad_sel.remove(nome)
        else:
            self.trad_sel.append(nome)
        self._trad_pintar_sel()
        self._trad_render_idiomas()
        self._trad_opcoes()

    def _trad_limpar_sel(self):
        self.trad_sel.clear()
        self._trad_pintar_sel()
        self._trad_render_idiomas()
        self._trad_opcoes()

    def _trad_pintar_sel(self):
        n = len(self.trad_sel)
        self.trad_sel_lbl.configure(
            text=("Escolhidos: " + ", ".join(self.trad_sel)) if n else
            "Nenhum idioma escolhido ainda.",
            text_color=TXT if n else TXT_DIM)

    def _trad_estimativa(self) -> int:
        taxa = TRAD_MODOS[self.trad_modo.get()][2]
        n = len(self.trad_sel)
        if not (self.trad_dur and n):
            return 0
        return int(math.ceil(self.trad_dur / 60.0 * taxa * n))

    def _trad_custo(self):
        n = len(self.trad_sel)
        cr = self._trad_estimativa()
        if not cr:
            self._linha_custo("")
        else:
            have = int(self.account.get("credits", 0))
            self._linha_custo(f"~{fmt_time(self.trad_dur)} × {n} idioma"
                              + ("s" if n != 1 else ""), f"~{cr}",
                              f"sobram ~{max(0, have - cr)}",
                              cor=RED if (have and cr > have) else CYAN)
        taxa = TRAD_MODOS[self.trad_modo.get()][2]
        self.toast.configure(text=f"Tradução · {self.trad_modo.get()} · {int(taxa)} "
                                  "créditos por minuto, por idioma",
                             text_color=TXT_DIM)

    def _trad_run(self):
        if self.trad_rodando:
            return
        if not self.api:
            self.trad_status.configure(text="Entre na conta HeyGen primeiro.",
                                       text_color=RED)
            return
        if not self.trad_src or not os.path.exists(self.trad_src):
            self.trad_status.configure(text="Escolha o vídeo.", text_color=RED)
            return
        if not self.trad_sel:
            self.trad_status.configure(text="Escolha pelo menos um idioma.",
                                       text_color=RED)
            return
        try:
            self.outdir = pasta_valida(self.outdir)
        except RuntimeError as exc:
            self.trad_status.configure(text=str(exc), text_color=RED)
            return
        modo_lbl = self.trad_modo.get()
        modo, so_audio, _taxa = TRAD_MODOS[modo_lbl]
        idiomas = list(self.trad_sel)
        estimado = self._trad_estimativa()
        if not messagebox.askokcancel(
                APP_NAME, f"Traduzir “{Path(self.trad_src).name}” para "
                          f"{len(idiomas)} idioma(s) no modo {modo_lbl}?\n\n"
                          f"Estimativa: ~{estimado} créditos. O valor real é medido "
                          "no saldo ao terminar."):
            return
        loc = 0 if self.trad_loc.get() == "Auto" else int(self.trad_loc.get())
        sem_musica, realce = bool(self.trad_musica.get()), bool(self.trad_realce.get())
        src, api, dur, outdir = self.trad_src, self.api, self.trad_dur, self.outdir
        self.trad_rodando = True
        self.trad_go_btn.configure(state="disabled")
        for w in self.trad_rows.winfo_children():
            w.destroy()
        self.trad_linhas = {}
        for nome in idiomas:
            row = ctk.CTkFrame(self.trad_rows, fg_color=GLASS_2, corner_radius=R_CTRL)
            row.pack(fill="x", pady=2)
            ctk.CTkLabel(row, text=nome, text_color=TXT, anchor="w", width=220,
                         font=ctk.CTkFont(size=12, weight="bold")).pack(
                side="left", padx=10, pady=6)
            st = ctk.CTkLabel(row, text="Na fila", text_color=TXT_DIM, anchor="w",
                              font=ctk.CTkFont(size=11))
            st.pack(side="left", fill="x", expand=True)
            self.trad_linhas[nome] = st
        self.trad_prog_card.pack(fill="x", pady=4)
        self.after(60, self._ajustar_rolagem)

        def diz(msg, cor=TXT_DIM):
            self.after(0, lambda: self.trad_status.configure(text=msg, text_color=cor))

        def linha(nome, msg, cor=TXT_DIM):
            lbl = self.trad_linhas.get(nome)
            if lbl is not None:
                self.after(0, lambda: lbl.configure(text=msg, text_color=cor))

        def work():
            ok = 0
            try:
                diz("Enviando o vídeo para a HeyGen...")
                asset = api.upload(src)
                saldo_antes = self._saldo_agora()
                diz("Pedindo a tradução...")
                ids = api.traduzir(asset, idiomas, modo, so_audio, loc, sem_musica,
                                   realce, titulo=Path(src).stem)
                pend = {}
                for i, (tid, nome) in enumerate(ids):
                    nome = nome if nome in self.trad_linhas else (
                        idiomas[i] if i < len(idiomas) else nome)
                    pend[tid] = nome
                    linha(nome, "Traduzindo...")
                inicio = time.time()
                stem = re.sub(r"[^\w\-.]+", "_", Path(src).stem)[:40] or "video"
                while pend and time.time() - inicio < 3 * 3600:
                    for tid, nome in list(pend.items()):
                        try:
                            info = api.traducao_status(tid)
                        except Exception as exc:
                            linha(nome, f"Consultando de novo ({erro_amigavel(str(exc))[:60]})")
                            continue
                        st = info["status"]
                        if st in ("completed", "success", "done") and info["url"]:
                            linha(nome, "Baixando...")
                            slug = re.sub(r"[^\w]+", "_", nome).strip("_").lower()
                            dest = Path(outdir) / f"{stem}_{slug}.mp4"
                            k = 2
                            while dest.exists():
                                dest = Path(outdir) / f"{stem}_{slug}_{k}.mp4"
                                k += 1
                            download(info["url"], str(dest))
                            if info.get("srt"):
                                try:
                                    download(info["srt"], str(dest.with_suffix(".srt")))
                                except Exception:
                                    pass
                            linha(nome, f"Pronto → {dest.name}", GREEN)
                            pend.pop(tid)
                            ok += 1
                        elif st in ("failed", "error"):
                            linha(nome, "Falhou: " + erro_amigavel(
                                info["error"] or "a HeyGen recusou")[:90], RED)
                            pend.pop(tid)
                        else:
                            linha(nome, f"Traduzindo ({st}) · "
                                        f"{fmt_time(time.time() - inicio)}")
                    if pend:
                        time.sleep(8)
                for nome in pend.values():
                    linha(nome, "Tempo esgotado; confira no site da HeyGen.", AMBER)
                real = self._custo_medido(saldo_antes)
                self._registrar_uso_extra(
                    "traducao", f"{Path(src).name} → {len(idiomas)} idioma(s)",
                    dur * len(idiomas), estimado, real)
                diz(f"Pronto: {ok} de {len(idiomas)} idiomas"
                    + (f" · {int(round(real))} créditos (medido no saldo)" if real
                       else ""), GREEN if ok else AMBER)
                if ok:
                    self.after(0, lambda: open_in_finder(outdir))
                threading.Thread(target=self._refresh_credits, daemon=True).start()
            except Exception as exc:
                diz("Não deu: " + erro_amigavel(str(exc))[:200], RED)
            finally:
                self.trad_rodando = False
                self.after(0, lambda: self.trad_go_btn.configure(state="normal"))

        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------------
    #  Limpar fala (HeyGen): tira vícios de fala e pausas longas
    # ---------------------------------------------------------------------
    def _build_limpa_view(self):
        self.limpa_view = ctk.CTkFrame(self.stage, fg_color="transparent")
        v = self.limpa_view
        self.limpa_src = ""
        self.limpa_dur = 0.0
        self.limpa_rodando = False

        topo = self._card(v)
        topo.pack(fill="x", pady=4)
        th = ctk.CTkFrame(topo, fg_color="transparent")
        th.pack(fill="x", padx=14, pady=(10, 2))
        IconLabel(th, "scissors", "Limpar fala", size=17, fsize=13).pack(side="left")
        self._hint(topo, "Tira vícios de fala (“é...”, “hã”, “tipo”) e pausas "
                         "longas de um vídeo gravado e devolve o vídeo limpo, sem "
                         "etapa de revisão. A HeyGen publica só o preço da API, "
                         "US$ 0,30 por minuto de vídeo com mínimo de 1 minuto; ela "
                         "não diz quanto isso tira dos créditos do plano, então o "
                         "app mede no saldo e mostra ao terminar. Se nada for "
                         "cortado, a HeyGen devolve o valor. Para cortar só os "
                         "silêncios de um áudio, o Estúdio faz isso de "
                         "graça.").pack(anchor="w", fill="x", padx=14, pady=(0, 12))

        card, _h = self._step_card("1", "film", "Vídeo", parent=v,
                                   hint="MP4 ou MOV, até 200 MB")
        drop, self.limpa_nome, self.limpa_meta, _p = self._drop_row(
            card, "film", "Nenhum vídeo escolhido", "Arraste aqui um MP4 ou MOV",
            "Escolher", self._limpa_pick)
        self._bind_drop(drop, "limpar")
        acao = ctk.CTkFrame(card, fg_color="transparent")
        acao.pack(fill="x", padx=14, pady=(0, 12))
        self.limpa_go_btn = ctk.CTkButton(
            acao, text="  Limpar vídeo", image=icon("arrow", 16, INK),
            compound="right", height=36, width=160, corner_radius=R_CTRL,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"), command=self._limpa_run)
        self.limpa_go_btn.pack(side="left")
        self.limpa_status = self._hint(acao, "", margem=420)
        self.limpa_status.pack(side="left", padx=12)
        self.limpa_bar = ctk.CTkProgressBar(card, height=6, corner_radius=3,
                                            fg_color=GLASS_3, progress_color=ACCENT)
        self.limpa_bar.set(0)

    def _limpa_pick(self):
        p = filedialog.askopenfilename(
            title="Vídeo para limpar",
            filetypes=[("Vídeo", " ".join(f"*{e}" for e in VID_EXT))])
        if p:
            self._limpa_set_src(p)

    def _limpa_set_src(self, p: str):
        self.limpa_src = p
        try:
            self.limpa_dur = FF.duration(p)
        except Exception:
            self.limpa_dur = 0.0
        mb = os.path.getsize(p) / (1024 * 1024) if os.path.exists(p) else 0
        self.limpa_nome.configure(text=Path(p).name)
        self.limpa_meta.configure(
            text=f"{fmt_time(self.limpa_dur)} · {mb:.0f} MB"
                 + ("  ·  passa do limite de 200 MB da HeyGen" if mb > 200 else ""),
            text_color=RED if mb > 200 else TXT_DIM)
        self._recalc()

    def _limpa_run(self):
        if self.limpa_rodando:
            return
        if not self.api:
            self.limpa_status.configure(text="Entre na conta HeyGen primeiro.",
                                        text_color=RED)
            return
        if not self.limpa_src or not os.path.exists(self.limpa_src):
            self.limpa_status.configure(text="Escolha o vídeo.", text_color=RED)
            return
        try:
            self.outdir = pasta_valida(self.outdir)
        except RuntimeError as exc:
            self.limpa_status.configure(text=str(exc), text_color=RED)
            return
        usd = max(1.0, self.limpa_dur / 60.0) * LIMPEZA_USD_MIN
        if not messagebox.askokcancel(
                APP_NAME, f"Limpar “{Path(self.limpa_src).name}”?\n\n"
                          f"Na tabela da API custa cerca de US$ {usd:.2f}. O débito "
                          "real em créditos é medido no saldo ao terminar."):
            return
        src, api, dur, outdir = self.limpa_src, self.api, self.limpa_dur, self.outdir
        self.limpa_rodando = True
        self.limpa_go_btn.configure(state="disabled")
        self.limpa_bar.pack(fill="x", padx=14, pady=(0, 12))
        self.limpa_bar.set(0)

        def diz(msg, cor=TXT_DIM):
            self.after(0, lambda: self.limpa_status.configure(text=msg, text_color=cor))

        def work():
            try:
                diz("Enviando o vídeo para a HeyGen...")
                asset = api.upload(src)
                saldo_antes = self._saldo_agora()
                fid = api.limpar_fala(asset, titulo=Path(src).stem)
                inicio = time.time()
                info = {}
                while time.time() - inicio < 2 * 3600:
                    info = api.limpeza_status(fid)
                    st = info["status"]
                    if st in ("completed", "success", "done") and info["url"]:
                        break
                    if st in ("failed", "error"):
                        raise RuntimeError(info["error"] or "a HeyGen recusou")
                    try:
                        frac = float(info.get("progress") or 0)
                        frac = frac / 100.0 if frac > 1 else frac
                        self.after(0, lambda f=frac: self.limpa_bar.set(max(0.02, f)))
                    except (TypeError, ValueError):
                        pass
                    diz(f"Limpando ({st}) · {fmt_time(time.time() - inicio)}")
                    time.sleep(6)
                else:
                    raise RuntimeError("tempo esgotado; confira no site da HeyGen")
                diz("Baixando o vídeo limpo...")
                stem = re.sub(r"[^\w\-.]+", "_", Path(src).stem)[:40] or "video"
                dest = Path(outdir) / f"{stem}_limpo.mp4"
                k = 2
                while dest.exists():
                    dest = Path(outdir) / f"{stem}_limpo_{k}.mp4"
                    k += 1
                download(info["url"], str(dest))
                self.after(0, lambda: self.limpa_bar.set(1.0))
                real = self._custo_medido(saldo_antes)
                self._registrar_uso_extra("limpeza", f"{Path(src).name} (limpo)", dur,
                                          0, real)
                extra = []
                if info.get("cortes") is not None:
                    extra.append(f"{info['cortes']} cortes")
                if info.get("reducao") is not None:
                    try:
                        extra.append(f"{float(info['reducao']):.0f}% mais curto")
                    except (TypeError, ValueError):
                        pass
                if real:
                    extra.append(f"{int(round(real))} créditos (medido no saldo)")
                diz(f"Pronto → {dest.name}" + (" · " + " · ".join(extra) if extra
                                               else ""), GREEN)
                self.after(0, lambda: open_in_finder(outdir))
                threading.Thread(target=self._refresh_credits, daemon=True).start()
            except Exception as exc:
                diz("Não deu: " + erro_amigavel(str(exc))[:200], RED)
            finally:
                self.limpa_rodando = False
                self.after(0, lambda: self.limpa_go_btn.configure(state="normal"))

        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------------
    #  Looks novos para um avatar da conta (HeyGen)
    # ---------------------------------------------------------------------
    def _abrir_looks(self):
        if not self.api:
            self._say("Entre na sua conta HeyGen primeiro.", err=True)
            return
        if not self.avatar_conta:
            self._say("Escolha um avatar da sua conta primeiro.", err=True)
            return
        av = dict(self.avatar_conta)
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title("Looks novos")
        win.geometry("640x600")
        win.transient(self)
        win.after(60, lambda: (win.lift(), win.focus_force()))
        IconLabel(win, "spark", f"Looks novos para “{av['nome'][:40]}”", size=18,
                  fsize=14).pack(anchor="w", padx=18, pady=(16, 2))
        ctk.CTkLabel(win, text="Escolha um modelo. Cada look custa 1 crédito e entra "
                               "na sua conta, ao lado deste avatar. Um pacote gera "
                               "vários looks de uma vez.",
                     text_color=TXT_DIM, justify="left", anchor="w", wraplength=600,
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=18, pady=(0, 8))
        topo = ctk.CTkFrame(win, fg_color="transparent")
        topo.pack(fill="x", padx=18, pady=(0, 6))
        estado = {"todos": [], "pagina": 0, "filtro": ""}
        grade = ctk.CTkFrame(win, fg_color="transparent")
        grade.pack(fill="both", expand=True, padx=14, pady=4)
        nav = ctk.CTkFrame(win, fg_color="transparent")
        nav.pack(fill="x", padx=18, pady=(4, 4))
        status = ctk.CTkLabel(win, text="Carregando os modelos...", text_color=TXT_DIM,
                              anchor="w", justify="left", wraplength=600,
                              font=ctk.CTkFont(size=11))
        status.pack(fill="x", padx=18, pady=(2, 14))
        POR_PAGINA = 6

        def diz(msg, cor=TXT_DIM):
            try:
                status.configure(text=msg, text_color=cor)
            except Exception:
                pass

        def pagina(delta=0):
            termo = estado["filtro"].strip().lower()
            todos = [t for t in estado["todos"] if termo in t["nome"].lower()] \
                if termo else estado["todos"]
            total = max(1, math.ceil(len(todos) / POR_PAGINA))
            estado["pagina"] = max(0, min(total - 1, estado["pagina"] + delta))
            for w in grade.winfo_children():
                w.destroy()
            ini = estado["pagina"] * POR_PAGINA
            for i, t in enumerate(todos[ini:ini + POR_PAGINA]):
                c = ctk.CTkFrame(grade, fg_color=GLASS, corner_radius=R_PNL,
                                 border_width=1, border_color=BORDER)
                c.grid(row=i // 2, column=i % 2, sticky="nsew", padx=4, pady=4)
                thumb = ctk.CTkLabel(c, text="", width=56, height=56,
                                     fg_color=GLASS_2, corner_radius=R_CTRL)
                thumb.pack(side="left", padx=8, pady=8)
                if t["previa"]:
                    self._thumb_avatar(t["previa"], thumb, 56)
                info = ctk.CTkFrame(c, fg_color="transparent")
                info.pack(side="left", fill="both", expand=True, pady=6)
                ctk.CTkLabel(info, text=t["nome"][:30], text_color=TXT, anchor="w",
                             font=ctk.CTkFont(size=12, weight="bold")).pack(anchor="w")
                tipo = "Pacote" if t["tipo"] == "look_pack" else "Modelo único"
                ctk.CTkLabel(info, text=f"{tipo} · {t['n']} looks · {t['n']} créditos",
                             text_color=TXT_DIM, anchor="w",
                             font=ctk.CTkFont(size=10)).pack(anchor="w")
                ctk.CTkButton(info, text="Gerar", width=70, height=24,
                              fg_color=ACCENT, hover_color=ACCENT_HOVER,
                              font=ctk.CTkFont(size=11),
                              command=lambda tt=t: gerar(tt)).pack(anchor="w", pady=(4, 0))
            for col in range(2):
                grade.grid_columnconfigure(col, weight=1)
            pag_lbl.configure(text=f"Página {estado['pagina'] + 1} de {total}")

        ctk.CTkButton(nav, text="◀", width=34, height=28, fg_color=GLASS_2,
                      hover_color=GLASS_3, text_color=TXT,
                      command=lambda: pagina(-1)).pack(side="left")
        pag_lbl = ctk.CTkLabel(nav, text="", text_color=TXT_DIM,
                               font=ctk.CTkFont(size=11))
        pag_lbl.pack(side="left", padx=10)
        ctk.CTkButton(nav, text="▶", width=34, height=28, fg_color=GLASS_2,
                      hover_color=GLASS_3, text_color=TXT,
                      command=lambda: pagina(1)).pack(side="left")

        def carregar(genero_lbl: str):
            self.cfg["looks_genero"] = genero_lbl
            save_cfg(self.cfg)
            genero = {"Feminino": "female", "Masculino": "male"}.get(genero_lbl, "")
            diz("Carregando os modelos...")
            api = self.api

            def work():
                try:
                    lista = api.look_templates(genero)
                    erro = ""
                except Exception as exc:
                    lista, erro = [], str(exc)

                def pronto():
                    estado["todos"], estado["pagina"] = lista, 0
                    pagina(0)
                    diz(f"{len(lista)} modelos." if lista else
                        "Não deu para listar os modelos: "
                        + erro_amigavel(erro)[:140], TXT_DIM if lista else AMBER)
                self.after(0, pronto)
            threading.Thread(target=work, daemon=True).start()

        genero0 = self.cfg.get("looks_genero") if self.cfg.get("looks_genero") in (
            "Feminino", "Masculino", "Todos") else "Todos"
        ChipGroup(topo, ["Feminino", "Masculino", "Todos"], genero0,
                  carregar).pack(side="left")
        busca = ctk.CTkEntry(topo, height=30, width=200, fg_color=GLASS_2,
                             border_color=BORDER, text_color=TXT,
                             placeholder_text="Buscar modelo pelo nome")
        busca.pack(side="right")

        def filtrar(_e=None):
            estado["filtro"] = busca.get()
            estado["pagina"] = 0
            pagina(0)
        busca.bind("<KeyRelease>", filtrar)

        def gerar(t: dict):
            if not messagebox.askokcancel(
                    APP_NAME, f"Gerar {t['n']} look(s) do modelo “{t['nome']}” para "
                              f"“{av['nome']}”?\n\nCusta cerca de {t['n']} crédito(s).",
                    parent=win):
                return
            api = self.api
            aspect = "9:16" if self.cfg.get("aspect") == "9:16" else ""

            def work():
                try:
                    saldo_antes = self._saldo_agora()
                    ids = api.gerar_looks(av["id"], t["id"], t["tipo"], aspect)
                    self.after(0, lambda: diz(f"Gerando {len(ids)} look(s)..."))
                    inicio, prontos, falhas = time.time(), set(), set()
                    while len(prontos) + len(falhas) < len(ids) and \
                            time.time() - inicio < 1800:
                        for lid in ids:
                            if lid in prontos or lid in falhas:
                                continue
                            try:
                                st = api.look_status(lid)["status"]
                            except Exception:
                                continue
                            if st in ("completed", "complete", "ready", "success"):
                                prontos.add(lid)
                            elif st in ("failed", "error"):
                                falhas.add(lid)
                        self.after(0, lambda p=len(prontos): diz(
                            f"Gerando looks: {p} de {len(ids)} prontos · "
                            f"{fmt_time(time.time() - inicio)}"))
                        if len(prontos) + len(falhas) < len(ids):
                            time.sleep(8)
                    real = self._custo_medido(saldo_antes)
                    self._registrar_uso_extra("looks", f"Looks “{t['nome']}” · "
                                              f"{av['nome']}", 0, t["n"], real)
                    msg = (f"{len(prontos)} look(s) prontos"
                           + (f", {len(falhas)} falharam" if falhas else "")
                           + (f" · {int(round(real))} créditos (medido)" if real
                              else "")
                           + ". Eles já aparecem em Escolher avatar.")
                    self.after(0, lambda: (diz(msg, GREEN if prontos else AMBER),
                                           self._say(msg),
                                           self._carregar_avatares(True)))
                    threading.Thread(target=self._refresh_credits, daemon=True).start()
                except Exception as exc:
                    self.after(0, lambda m=str(exc): diz(
                        "Não deu: " + erro_amigavel(m)[:200], RED))
            threading.Thread(target=work, daemon=True).start()

        carregar(genero0)

    # ---------------------------------------------------------------------
    #  Demucs (separar voz e fundo, local)
    # ---------------------------------------------------------------------
    def _build_demucs_view(self):
        self.demucs_view = ctk.CTkFrame(self.stage, fg_color="transparent")
        v = self.demucs_view
        self.dm_files: list[str] = []
        self.dm_runner: DemucsRunner | None = None
        self.dm_saidas: list[str] = []

        topo = self._card(v)
        topo.pack(fill="x", pady=4)
        th = ctk.CTkFrame(topo, fg_color="transparent")
        th.pack(fill="x", padx=14, pady=(10, 2))
        IconLabel(th, "music", "Separar voz e fundo", size=17, fsize=13).pack(
            side="left")
        self._hint(topo, "Entra um áudio ou vídeo mixado e saem dois arquivos: a voz "
                         "sozinha e o fundo (música e efeitos). Dois separadores: o "
                         "Demucs, o mesmo da aba VSL, e o Mel-Band Roformer, que isola "
                         "a voz com muito menos música vazando. Tudo roda neste "
                         "computador. Serve para limpar uma locução, trocar a trilha "
                         "ou subir só a voz para a HeyGen.").pack(
            anchor="w", fill="x", padx=14, pady=(0, 12))

        card, head = self._step_card("1", "speaker", "Arquivos", parent=v,
                                     hint="Áudio ou vídeo, um ou vários")
        self.dm_card = card
        drop, _n, self.dm_meta, _p = self._drop_row(
            card, "speaker", "Arquivos para separar",
            "Arraste aqui: MP3, WAV, M4A ou MP4", "Escolher", self._dm_pick)
        self._bind_drop(drop, "demucs")
        self.dm_list = ctk.CTkFrame(card, fg_color="transparent")
        opts = ctk.CTkFrame(card, fg_color="transparent")
        opts.pack(fill="x", padx=14, pady=(0, 10))
        self.dm_opts = opts
        ctk.CTkLabel(opts, text="Formato de saída", text_color=TXT_DIM,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(side="left",
                                                                     padx=(0, 8))
        self.dm_fmt = ChipGroup(opts, ["WAV 24 bits", "MP3 320 kbps"],
                                self.cfg.get("demucs_fmt", "WAV 24 bits"),
                                self._dm_fmt_changed)
        self.dm_fmt.pack(side="left")
        Tooltip(self.dm_fmt.chips["WAV 24 bits"], "Sem perda, para edição. Arquivo "
                                                  "grande.")
        Tooltip(self.dm_fmt.chips["MP3 320 kbps"], "Compacto, para ouvir ou enviar.")
        mrow = ctk.CTkFrame(card, fg_color="transparent")
        mrow.pack(fill="x", padx=14, pady=(0, 4))
        self.dm_modelo_row = mrow
        ctk.CTkLabel(mrow, text="Separador", text_color=TXT_DIM,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(side="left",
                                                                     padx=(0, 8))
        self.dm_modelo = ChipGroup(
            mrow, SEP_MODELOS, self.cfg.get("demucs_modelo") if
            self.cfg.get("demucs_modelo") in SEP_MODELOS else SEP_MODELOS[0],
            self._dm_modelo_changed, icons={"Demucs": "music",
                                            "Mel-Band Roformer": "wave"})
        self.dm_modelo.pack(side="left")
        for nome, chip in self.dm_modelo.chips.items():
            Tooltip(chip, SEP_DESC[nome])
        self.dm_modelo_hint = self._hint(card, "", margem=230)
        self.dm_modelo_hint.pack(anchor="w", fill="x", padx=14, pady=(0, 8))
        acao = ctk.CTkFrame(card, fg_color="transparent")
        acao.pack(fill="x", padx=14, pady=(0, 12))
        self.dm_go_btn = ctk.CTkButton(
            acao, text="  Separar", image=icon("arrow", 16, INK),
            compound="right", height=36, width=150, corner_radius=R_CTRL,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"), command=self._dm_run)
        self.dm_go_btn.pack(side="left")
        self.dm_cancel_btn = ctk.CTkButton(
            acao, text="  Cancelar", image=icon("x", 12, TXT_DIM), compound="left",
            height=36, width=110, corner_radius=R_CTRL, fg_color=GLASS_2,
            hover_color=RED, text_color=TXT_DIM, command=self._dm_cancel)
        self.dm_status = self._hint(acao, "", margem=420)
        self.dm_status.pack(side="left", padx=12)

        # andamento
        card, head = self._step_card("", "loader", "Andamento", parent=v)
        self.dm_prog_card = card
        self.dm_log_toggle = ctk.CTkButton(head, text="Detalhes", width=80, height=26,
                                           fg_color=GLASS_2, hover_color=GLASS_3,
                                           text_color=TXT_DIM,
                                           font=ctk.CTkFont(size=11),
                                           command=self._dm_toggle_log)
        self.dm_log_toggle.pack(side="right")
        self.dm_bar = ctk.CTkProgressBar(card, height=6, corner_radius=3,
                                         fg_color=GLASS_3, progress_color=ACCENT)
        self.dm_bar.set(0)
        self.dm_bar.pack(fill="x", padx=14, pady=(4, 10))
        self.dm_log = ctk.CTkTextbox(card, height=150, fg_color=GLASS_2,
                                     border_width=0, text_color=TXT_DIM,
                                     corner_radius=R_CTRL, wrap="none",
                                     font=ctk.CTkFont(family="Menlo" if MACOS
                                                      else "Consolas", size=10))
        self.dm_log.configure(state="disabled")
        self._dm_log_aberto = False

        # resultado
        card, head = self._step_card("", "check", "Pronto", parent=v)
        self.dm_result_card = card
        self.dm_result = self._hint(card, "", cor=TXT, tamanho=12)
        self.dm_result.pack(anchor="w", fill="x", padx=14)
        prow = ctk.CTkFrame(card, fg_color="transparent")
        prow.pack(fill="x", padx=14, pady=(10, 12))
        ctk.CTkButton(prow, text="  Abrir pasta", image=icon("folder", 13, TXT),
                      compound="left", height=36, width=140, fg_color=GLASS_3,
                      hover_color=BORDER, text_color=TXT,
                      command=lambda: open_in_finder(self.outdir)).pack(side="left")
        b_voz = ctk.CTkButton(prow, text="  Usar a voz no Estúdio",
                              image=icon("arrow", 14, TXT), compound="right",
                              height=36, width=190, fg_color=GLASS_3,
                              hover_color=BORDER, text_color=TXT,
                              command=self._dm_usar_voz)
        b_voz.pack(side="left", padx=8)
        Tooltip(b_voz, "Leva a voz separada para o Estúdio, na bandeja HeyGen. Nada "
                       "é enviado nem cobrado até você clicar em Gerar vídeo lá.")
        # andamento e resultado só aparecem quando há o que mostrar
        self.dm_prog_card.pack_forget()
        self.dm_result_card.pack_forget()
        self._dm_set_state(False)
        self._dm_modelo_changed(self.dm_modelo.get(), salvar=False)

    def _dm_fmt_changed(self, valor: str):
        self.cfg["demucs_fmt"] = valor
        save_cfg(self.cfg)

    def _dm_modelo_changed(self, valor: str, salvar: bool = True):
        self.cfg["demucs_modelo"] = valor
        if salvar:
            save_cfg(self.cfg)
        texto = SEP_DESC.get(valor, "")
        if valor == SEP_MODELOS[1]:
            pronto = (roformer_model_dir() / ROFORMER_CKPT).exists()
            texto += (" Modelo já baixado neste computador." if pronto else
                      " Neste computador o modelo ainda não foi baixado.")
        self.dm_modelo_hint.configure(text=texto)

    def _dm_pick(self):
        ps = filedialog.askopenfilenames(
            title="Arquivos para separar (áudio ou vídeo)",
            filetypes=[("Áudio ou vídeo", " ".join(f"*{e}" for e in VSL_EXT))])
        if isinstance(ps, str):
            ps = self.tk.splitlist(ps) if ps.strip() else ()
        self._dm_add([str(p) for p in ps if str(p).strip()])

    def _dm_add(self, novos: list):
        for p in novos:
            p = os.path.abspath(p)
            if p not in self.dm_files and Path(p).suffix.lower() in VSL_EXT:
                self.dm_files.append(p)
        self._dm_render_list()

    def _dm_remove(self, p: str):
        def agora():
            self.dm_files = [f for f in self.dm_files if f != p]
            self._dm_render_list()
        self.after(10, agora)

    def _dm_render_list(self):
        for w in self.dm_list.winfo_children():
            w.destroy()
        n = len(self.dm_files)
        self.dm_meta.configure(
            text="Arraste aqui: MP3, WAV, M4A ou MP4" if not n else
            f"{n} arquivo{'s' if n > 1 else ''} na lista")
        if n:
            self.dm_list.pack(fill="x", padx=14, pady=(0, 6), before=self.dm_opts)
        else:
            self.dm_list.pack_forget()
        for f in self.dm_files:
            row = ctk.CTkFrame(self.dm_list, fg_color=GLASS_2, corner_radius=R_CTRL)
            row.pack(fill="x", pady=2)
            ctk.CTkLabel(row, text=Path(f).name, text_color=TXT, anchor="w",
                         font=ctk.CTkFont(size=12)).pack(side="left", padx=10, pady=6)
            ctk.CTkLabel(row, text=fmt_time(FF.duration(f)), text_color=TXT_DIM,
                         font=ctk.CTkFont(size=11)).pack(side="left")
            ctk.CTkButton(row, text="", image=icon("x", 12, TXT_DIM), width=30,
                          height=26, fg_color="transparent", hover_color=RED,
                          command=lambda p=f: self._dm_remove(p)).pack(side="right",
                                                                       padx=6)
        self._dm_set_state(self.dm_runner is not None)
        self.after(20, self._ajustar_rolagem_suave)

    def _dm_set_state(self, ocupado: bool):
        pode = bool(self.dm_files) and self.vsl_env.ok
        self.dm_go_btn.configure(state="disabled" if (ocupado or not pode) else "normal",
                                 text="  Separando..." if ocupado else "  Separar")
        if ocupado:
            self.dm_cancel_btn.pack(side="left", padx=(8, 0))
        else:
            self.dm_cancel_btn.pack_forget()
        if not self.vsl_env.ok:
            self.dm_status.configure(
                text="Falta o ambiente local (" + ", ".join(self.vsl_env.faltando)
                     + "). Instale pela aba VSL.", text_color=AMBER)

    def _dm_toggle_log(self):
        self._dm_log_aberto = not self._dm_log_aberto
        if self._dm_log_aberto:
            self.dm_log.pack(fill="x", padx=14, pady=(0, 12))
            self.dm_log_toggle.configure(text="Esconder")
        else:
            self.dm_log.pack_forget()
            self.dm_log_toggle.configure(text="Detalhes")
        self.after(20, self._ajustar_rolagem_suave)

    def _dm_log_add(self, linha: str):
        try:
            self.dm_log.configure(state="normal")
            self.dm_log.insert("end", linha + "\n")
            total = int(self.dm_log.index("end-1c").split(".")[0])
            if total > 400:
                self.dm_log.delete("1.0", f"{total - 300}.0")
            self.dm_log.see("end")
            self.dm_log.configure(state="disabled")
        except Exception:
            pass

    def _dm_run(self):
        if self.dm_runner is not None or not self.dm_files:
            return
        self.vsl_env = VslEnv()
        if not self.vsl_env.ok:
            self._dm_set_state(False)
            return
        try:
            self.outdir = pasta_valida(self.outdir)
        except RuntimeError as exc:
            self.dm_status.configure(text=str(exc), text_color=RED)
            return
        formato = "mp3" if self.dm_fmt.get().startswith("MP3") else "wav"
        modelo = SEP_API.get(self.dm_modelo.get(), "demucs")
        self.dm_log.configure(state="normal")
        self.dm_log.delete("1.0", "end")
        self.dm_log.configure(state="disabled")
        self.dm_result_card.pack_forget()
        self.dm_prog_card.pack(fill="x", pady=4)
        self.dm_bar.configure(mode="indeterminate")
        self.dm_bar.start()
        self.dm_runner = DemucsRunner(
            self.vsl_env, self.dm_files, self.outdir, formato,
            on_status=lambda t: self.after(0, lambda: self.dm_status.configure(
                text=t, text_color=TXT_DIM)),
            on_log=lambda l: self.after(0, lambda: self._dm_log_add(l)),
            on_done=lambda s, e: self.after(0, lambda: self._dm_done(s, e)),
            modelo=modelo)
        self._dm_set_state(True)
        self.dm_status.configure(
            text="Começando... a primeira vez baixa o modelo do Roformer (900 MB)."
                 if modelo == "roformer" else
                 "Começando... a primeira vez baixa o modelo do Demucs (uns 80 MB).",
            text_color=TXT_DIM)
        self.dm_runner.start()

    def _dm_cancel(self):
        if self.dm_runner is not None:
            self.dm_runner.cancelar()
            self.dm_status.configure(text="Cancelando...", text_color=TXT_DIM)

    def _dm_done(self, saidas: list, erro: str):
        self.dm_runner = None
        try:
            self.dm_bar.stop()
            self.dm_bar.configure(mode="determinate")
            self.dm_bar.set(1.0 if not erro else 0)
        except Exception:
            pass
        self.dm_saidas = saidas
        self._dm_set_state(False)
        if erro == "cancelado":
            self.dm_status.configure(text="Cancelado.", text_color=TXT_DIM)
            return
        if erro:
            self.dm_status.configure(text=f"Não deu: {erro}"[:200], text_color=RED)
            if not self._dm_log_aberto:
                self._dm_toggle_log()
            return
        self.dm_status.configure(text="Pronto.", text_color=GREEN)
        nomes = "\n".join("• " + Path(s).name for s in saidas)
        self.dm_result.configure(text=f"Arquivos salvos na pasta de saída:\n{nomes}")
        self.dm_result_card.pack(fill="x", pady=4)
        self.after(200, lambda: self._rolar_ate(self.dm_result_card))
        open_in_finder(self.outdir)

    def _dm_usar_voz(self):
        vozes = [s for s in self.dm_saidas if "_voz." in Path(s).name]
        if not vozes:
            self.dm_status.configure(text="Separe um arquivo primeiro.", text_color=RED)
            return
        self._show_view("estudio")
        self._set_audios(list(self.audios) + vozes)
        self._say(f"{len(vozes)} arquivo(s) de voz entraram na lista de áudios.")

    # ---------------------------------------------------------------------
    #  Fila e Consumo
    # ---------------------------------------------------------------------
    # ---------------------------------------------------------------------
    #  Inverter imagem (foto em negativo para a HeyGen, vídeo de volta)
    # ---------------------------------------------------------------------
    # A HeyGen gera um vídeo melhor quando recebe a foto em NEGATIVO com só os
    # olhos e a boca em cores normais; depois o vídeo gerado é desinvertido
    # aqui. Tudo roda neste computador (inverter.py), com as bibliotecas numa
    # pasta própria (<config>/inverter-libs): nada é instalado no ambiente do
    # app nem no da parte Local.
    def _build_inverter_view(self):
        self.inverter_view = ctk.CTkFrame(self.stage, fg_color="transparent")
        v = self.inverter_view
        self.inv_foto = ""
        self.inv_img = ""               # imagem invertida pronta
        self.inv_video = ""
        self.inv_final = ""
        self.inv_ocupado = False
        self.inv_proc = None
        self._inv_thumbs = []

        topo = self._card(v)
        topo.pack(fill="x", pady=4)
        th = ctk.CTkFrame(topo, fg_color="transparent")
        th.pack(fill="x", padx=14, pady=(10, 2))
        IconLabel(th, "photo", "Foto invertida → HeyGen → vídeo final", size=17,
                  fsize=13).pack(side="left")
        self._hint(topo, "A foto vai para a HeyGen em negativo, só com os olhos e a "
                         "boca em cores normais: o vídeo gerado sai com mais "
                         "qualidade. Depois o app devolve as cores normais ao "
                         "vídeo. São 3 passos. Os passos 1 e 3 rodam neste "
                         "computador e não gastam crédito.").pack(
            anchor="w", fill="x", padx=14, pady=(0, 12))

        # 1. imagem invertida
        card, _head = self._step_card("1", "photo", "Gerar a imagem invertida", parent=v,
                                      hint="A partir de uma foto normal, já tratada")
        drop, self.inv_foto_nome, self.inv_foto_meta, self.inv_foto_prev = self._drop_row(
            card, "photo", "Nenhuma foto escolhida",
            "Arraste a foto aqui, ou escolha um arquivo PNG, JPG ou WEBP"
            if self.dnd_ok else "PNG, JPG ou WEBP",
            "Escolher foto", self._inv_pick_foto, ic_btn="photo")
        self._bind_drop(drop, "inv_foto")
        self._hint(card, "A foto certa faz toda a diferença: rosto de frente, dentes "
                         "à mostra (sorriso aberto), olhos bem abertos, rosto inteiro "
                         "sem nada na frente, imagem nítida e bem iluminada. Olho "
                         "fechado, boca fechada ou foto borrada: troque de foto.",
                   margem=230).pack(anchor="w", fill="x", padx=14, pady=(0, 8))
        acao = ctk.CTkFrame(card, fg_color="transparent")
        acao.pack(fill="x", padx=14, pady=(0, 10))
        self.inv_img_btn = ctk.CTkButton(
            acao, text="  Gerar imagem invertida", image=icon("arrow", 16, INK),
            compound="right", height=36, width=230, corner_radius=R_CTRL,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=INK,
            font=ctk.CTkFont(size=13, weight="bold"), command=self._inv_gerar_imagem)
        self.inv_img_btn.pack(side="left")
        self.inv_img_status = self._hint(acao, "", margem=480)
        self.inv_img_status.pack(side="left", padx=12)
        self.inv_res = ctk.CTkFrame(card, fg_color="transparent")     # aparece quando fica pronta
        self.inv_res_a = ctk.CTkLabel(self.inv_res, text="", width=120, height=120,
                                      fg_color=GLASS_3, corner_radius=R_CTRL)
        self.inv_res_a.pack(side="left", padx=(14, 6), pady=(0, 12))
        self.inv_res_b = ctk.CTkLabel(self.inv_res, text="", width=120, height=120,
                                      fg_color=GLASS_3, corner_radius=R_CTRL)
        self.inv_res_b.pack(side="left", padx=6, pady=(0, 12))
        lado = ctk.CTkFrame(self.inv_res, fg_color="transparent")
        lado.pack(side="left", padx=12, pady=(0, 12))
        self.inv_res_txt = ctk.CTkLabel(lado, text="", text_color=TXT_DIM, anchor="w",
                                        justify="left", font=ctk.CTkFont(size=11))
        self.inv_res_txt.pack(anchor="w", pady=(0, 8))
        ctk.CTkButton(lado, text="  Usar no HeyGen", image=icon("arrow", 15, INK),
                      compound="right", height=34, width=190, corner_radius=R_CTRL,
                      fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=INK,
                      font=ctk.CTkFont(size=13, weight="bold"),
                      command=self._inv_usar_no_heygen).pack(anchor="w")
        ctk.CTkButton(lado, text=" Abrir pasta", image=icon("folder", 12, TXT),
                      compound="left", height=26, width=120, fg_color=GLASS_2,
                      hover_color=GLASS_3, text_color=TXT, font=ctk.CTkFont(size=11),
                      command=lambda: self.inv_img and open_in_finder(
                          str(Path(self.inv_img).parent))).pack(anchor="w", pady=(6, 0))

        # 2. vídeo na HeyGen
        card, _head = self._step_card("2", "film", "Gerar o vídeo na HeyGen", parent=v,
                                      hint="No Estúdio, com a imagem invertida como foto")
        self._hint(card, "“Usar no HeyGen” abre o Estúdio já com a imagem invertida "
                         "como foto: escolha o áudio e gere o vídeo normalmente. "
                         "Quando ele ficar pronto, a Fila mostra o botão "
                         "“Desinverter” nesse vídeo.", margem=230).pack(
            anchor="w", fill="x", padx=14, pady=(2, 12))

        # 3. desinverter
        card, _head = self._step_card("3", "refresh", "Desinverter o vídeo", parent=v,
                                      hint="Volta as cores ao normal, mantendo olhos e boca")
        drop, self.inv_vid_nome, self.inv_vid_meta, _p = self._drop_row(
            card, "film", "Nenhum vídeo escolhido",
            "Arraste aqui o vídeo que saiu da HeyGen (MP4 ou MOV), ou use o botão "
            "“Desinverter” da Fila" if self.dnd_ok else "MP4 ou MOV",
            "Escolher vídeo", self._inv_pick_video, ic_btn="film")
        self._bind_drop(drop, "inv_video")
        acao = ctk.CTkFrame(card, fg_color="transparent")
        acao.pack(fill="x", padx=14, pady=(0, 8))
        self.inv_vid_btn = ctk.CTkButton(
            acao, text="  Desinverter vídeo", image=icon("arrow", 16, INK),
            compound="right", height=36, width=200, corner_radius=R_CTRL,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=INK,
            font=ctk.CTkFont(size=13, weight="bold"), command=self._inv_desinverter)
        self.inv_vid_btn.pack(side="left")
        self.inv_cancel_btn = ctk.CTkButton(
            acao, text="  Cancelar", image=icon("x", 12, TXT_DIM), compound="left",
            height=36, width=110, corner_radius=R_CTRL, fg_color=GLASS_2,
            hover_color=RED, text_color=TXT_DIM, command=self._inv_cancelar)
        self.inv_vid_status = self._hint(acao, "", margem=520)
        self.inv_vid_status.pack(side="left", padx=12)
        self.inv_bar = ctk.CTkProgressBar(card, height=6, corner_radius=3,
                                          fg_color=GLASS_3, progress_color=ACCENT)
        self.inv_bar.set(0)
        self.inv_bar.pack(fill="x", padx=14, pady=(2, 10))
        fim = ctk.CTkFrame(card, fg_color="transparent")
        fim.pack(fill="x", padx=14, pady=(0, 12))
        self.inv_abrir_btn = ctk.CTkButton(
            fim, text=" Abrir vídeo final", image=icon("play", 12, TXT), compound="left",
            height=28, width=150, fg_color=GLASS_2, hover_color=GLASS_3, text_color=TXT,
            font=ctk.CTkFont(size=11), command=lambda: self._inv_abrir(self.inv_final))
        self.inv_pasta_btn = ctk.CTkButton(
            fim, text=" Abrir pasta", image=icon("folder", 12, TXT), compound="left",
            height=28, width=120, fg_color=GLASS_2, hover_color=GLASS_3, text_color=TXT,
            font=ctk.CTkFont(size=11),
            command=lambda: self.inv_final and open_in_finder(str(Path(self.inv_final).parent)))

    # -- arquivos --------------------------------------------------------------
    def _inv_pick_foto(self):
        p = filedialog.askopenfilename(
            title="Foto para inverter",
            filetypes=[("Imagens", " ".join(f"*{e}" for e in IMG_EXT))])
        if p:
            self._inv_set_foto(p)

    def _inv_miniatura(self, caminho: str, lado: int):
        try:
            from PIL import Image
            im = Image.open(caminho)
            w, h = im.size
            k = lado / max(w, h)
            mini = im.convert("RGB").resize((max(1, int(w * k)), max(1, int(h * k))))
            try:
                return photo_from_pil(mini), (w, h)
            except tk.TclError:
                return photo_from_pil(mini, master=self), (w, h)
        except Exception:
            return None, None

    def _inv_set_foto(self, p: str):
        if self.inv_ocupado:
            return
        self.inv_foto = p
        self.inv_img = ""
        self.inv_res.pack_forget()
        self.inv_foto_nome.configure(text=Path(p).name)
        mini, tam = self._inv_miniatura(p, 48)
        if mini is not None:
            self._inv_foto_pv = mini
            self.inv_foto_prev.configure(image=mini, text="")
            self.inv_foto_meta.configure(text=f"{tam[0]}×{tam[1]} px")
        else:
            self.inv_foto_meta.configure(text="Prévia indisponível")
        aviso = ""
        if Path(p).stem.lower().endswith("_invertida"):
            aviso = "Esta já parece ser uma imagem invertida: escolha a foto normal."
        self.inv_img_status.configure(text=aviso, text_color=AMBER)

    def _inv_pick_video(self):
        p = filedialog.askopenfilename(
            title="Vídeo da HeyGen (feito com a foto invertida)",
            filetypes=[("Vídeo", "*.mp4 *.mov *.m4v *.webm")])
        if p:
            self._inv_set_video(p)

    def _inv_set_video(self, p: str):
        if self.inv_ocupado:
            return
        self.inv_video = p
        self.inv_final = ""
        self.inv_vid_nome.configure(text=Path(p).name)
        try:
            self.inv_vid_meta.configure(text=f"{os.path.getsize(p) / 1e6:.1f} MB  ·  "
                                             f"{Path(p).parent}")
        except OSError:
            self.inv_vid_meta.configure(text=str(Path(p).parent))
        self.inv_bar.set(0)
        self.inv_abrir_btn.pack_forget(); self.inv_pasta_btn.pack_forget()
        aviso = ""
        if Path(p).stem.lower().endswith("_final"):
            aviso = "Este já parece ser um vídeo final (desinvertido)."
        self.inv_vid_status.configure(text=aviso, text_color=AMBER)

    @staticmethod
    def _inv_abrir(caminho: str):
        if not caminho or not os.path.exists(caminho):
            return
        try:
            if WINDOWS:
                os.startfile(caminho)                    # noqa: S606
            elif MACOS:
                subprocess.Popen(["open", caminho])
            else:
                subprocess.Popen(["xdg-open", caminho])
        except Exception:
            open_in_finder(str(Path(caminho).parent))

    # -- processo local ---------------------------------------------------------
    @staticmethod
    def _inv_python() -> str:
        exe = Path(sys.executable)
        if WINDOWS:
            cand = exe.with_name("python.exe")           # pythonw não tem saída de texto
            if cand.exists():
                return str(cand)
        return str(exe)

    @staticmethod
    def _inv_env(libs: Path) -> dict:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(libs)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env.pop("PYTHONHOME", None)
        return env

    def _inv_preparar(self, on_msg) -> Path:
        """Garante as bibliotecas do inversor (só na primeira vez). Bloqueia."""
        script = _SCRIPTS_APP / "inverter.py"
        if not script.exists():
            raise RuntimeError("o arquivo inverter.py não está na pasta do app: "
                               "reinstale ou atualize o app")
        libs = CFG_DIR / "inverter-libs"
        marca = libs / "pronto.txt"
        py = self._inv_python()
        if marca.exists():
            return libs
        on_msg("Preparando o inversor (só na primeira vez, 1 a 3 minutos)…")
        libs.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([py, "-m", "pip", "install", "-q", "--disable-pip-version-check",
                            "--upgrade", "--target", str(libs), "mediapipe"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", **opcoes_processo())
        if r.returncode != 0:
            fim = " | ".join((r.stderr or r.stdout or "").strip().splitlines()[-3:])
            registrar_erro_cru({"onde": "inverter: instalar", "erro": (r.stderr or r.stdout or "")[-3000:]})
            raise RuntimeError("não deu para instalar o que o inversor precisa "
                               f"(precisa de internet na primeira vez): {fim[:220]}")
        on_msg("Conferindo o inversor…")
        r = subprocess.run([py, str(script), "teste"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=self._inv_env(libs),
                           **opcoes_processo())
        if r.returncode != 0 or "OK" not in (r.stdout or ""):
            fim = " | ".join(((r.stderr or "") + (r.stdout or "")).strip().splitlines()[-3:])
            registrar_erro_cru({"onde": "inverter: teste", "erro": ((r.stderr or "") + (r.stdout or ""))[-3000:]})
            raise RuntimeError(f"o inversor não abriu neste computador: {fim[:220]}")
        marca.write_text(APP_VERSION, "utf-8")
        return libs

    def _inv_rodar(self, args: list, on_prog) -> tuple:
        """Roda o inverter.py e devolve (arquivo de saída, avisos). Bloqueia."""
        libs = self._inv_preparar(lambda t: on_prog(None, t))
        cmd = [self._inv_python(), str(_SCRIPTS_APP / "inverter.py"), *args]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace",
                             env=self._inv_env(libs), **opcoes_processo())
        self.inv_proc = p
        saida, falha, avisos, resto = "", "", [], []
        try:
            for linha in p.stdout:
                linha = linha.rstrip("\r\n")
                if linha.startswith("PROG "):
                    try:
                        _t, f, txt = linha.split(" ", 2)
                        on_prog(float(f), txt)
                    except ValueError:
                        pass
                elif linha.startswith("OK "):
                    saida = linha[3:].strip()
                elif linha.startswith("ERRO "):
                    falha = linha[5:].strip()
                elif linha.startswith("AVISO "):
                    avisos.append(linha[6:].strip())
                elif linha.strip():
                    resto.append(linha)
                    del resto[:-25]
        finally:
            p.wait()
            self.inv_proc = None
        if getattr(self, "_inv_cancelado", False):
            raise RuntimeError("cancelado")
        if falha:
            raise RuntimeError(falha)
        if p.returncode != 0 or not saida:
            registrar_erro_cru({"onde": "inverter: " + " ".join(args[:1]), "erro": "\n".join(resto)[-3000:]})
            raise RuntimeError("o inversor parou sem terminar"
                               + (f": {resto[-1][:160]}" if resto else ""))
        return saida, avisos

    def _inv_ocupar(self, on: bool, video: bool = False):
        self.inv_ocupado = on
        self.inv_img_btn.configure(state="disabled" if on else "normal")
        self.inv_vid_btn.configure(state="disabled" if on else "normal")
        if on and video:
            self.inv_cancel_btn.pack(side="left", padx=(8, 0), after=self.inv_vid_btn)
        else:
            self.inv_cancel_btn.pack_forget()

    # -- passo 1 -----------------------------------------------------------------
    def _inv_gerar_imagem(self):
        if self.inv_ocupado:
            return
        if not self.inv_foto or not os.path.exists(self.inv_foto):
            self.inv_img_status.configure(text="Escolha a foto primeiro.", text_color=AMBER)
            return
        foto = self.inv_foto
        self._inv_cancelado = False
        self._inv_ocupar(True)
        self.inv_res.pack_forget()
        self.inv_img_status.configure(text="Analisando o rosto…", text_color=TXT_DIM)

        def prog(_f, txt):
            self.after(0, lambda: self.inv_img_status.configure(text=txt, text_color=TXT_DIM))

        def trabalho():
            try:
                saida, _av = self._inv_rodar(["imagem", "--foto", foto], prog)
                self.after(0, lambda: self._inv_imagem_pronta(foto, saida))
            except Exception as e:
                msg = str(e) or type(e).__name__
                self.after(0, lambda: (self._inv_ocupar(False), self.inv_img_status.configure(
                    text=msg[:300], text_color=RED)))
        threading.Thread(target=trabalho, daemon=True).start()

    def _inv_imagem_pronta(self, foto: str, saida: str):
        self._inv_ocupar(False)
        self.inv_img = saida
        self.inv_img_status.configure(text="Imagem invertida pronta.", text_color=GREEN)
        a, _t = self._inv_miniatura(foto, 116)
        b, _t = self._inv_miniatura(saida, 116)
        self._inv_thumbs = [a, b]
        if a is not None:
            self.inv_res_a.configure(image=a, text="")
        if b is not None:
            self.inv_res_b.configure(image=b, text="")
        self.inv_res_txt.configure(
            text=f"Salva ao lado da foto:\n{Path(saida).name}\n"
                 "Olhos e boca normais, o resto em negativo.")
        self.inv_res.pack(fill="x")
        self.after(60, self._ajustar_rolagem)

    def _inv_usar_no_heygen(self):
        if not self.inv_img or not os.path.exists(self.inv_img):
            return
        try:
            self.origem_group.set("Foto nova")
            self._trocar_origem_avatar("Foto nova")
        except Exception:
            pass
        self._set_photo(self.inv_img)
        self._show_view("estudio")
        self._say("Imagem invertida colocada como foto. Escolha o áudio e gere o vídeo.")

    # -- passo 3 -----------------------------------------------------------------
    def _inv_desinverter_job(self, job):
        """Botão "Desinverter" da Fila: abre o passo 3 com o vídeo e já começa."""
        if not job.out_path or not os.path.exists(job.out_path):
            self._say("O vídeo ainda não está na pasta.", err=True)
            return
        self._show_view("inverter")
        if self.inv_ocupado:
            self._say("O inversor está ocupado: espere terminar.", err=True)
            return
        self._inv_set_video(job.out_path)
        self._inv_desinverter()

    def _inv_desinverter(self):
        if self.inv_ocupado:
            return
        if not self.inv_video or not os.path.exists(self.inv_video):
            self.inv_vid_status.configure(text="Escolha o vídeo primeiro.", text_color=AMBER)
            return
        video = self.inv_video
        try:
            ff = FF.exe()
        except Exception as e:
            self.inv_vid_status.configure(text=f"Não achei o ffmpeg: {erro_curto(e)}", text_color=RED)
            return
        self._inv_cancelado = False
        self._inv_ocupar(True, video=True)
        self.inv_abrir_btn.pack_forget(); self.inv_pasta_btn.pack_forget()
        self.inv_bar.set(0)
        self.inv_vid_status.configure(text="Analisando o rosto…", text_color=TXT_DIM)

        def prog(f, txt):
            def ui():
                self.inv_vid_status.configure(text=txt, text_color=TXT_DIM)
                if f is not None:
                    self.inv_bar.set(f)
            self.after(0, ui)

        def trabalho():
            try:
                saida, avisos = self._inv_rodar(["video", "--video", video, "--ffmpeg", ff], prog)
                self.after(0, lambda: self._inv_video_pronto(saida, avisos))
            except Exception as e:
                msg = str(e) or type(e).__name__
                cancelou = msg == "cancelado"

                def ui():
                    self._inv_ocupar(False)
                    self.inv_bar.set(0)
                    self.inv_vid_status.configure(
                        text="Cancelado." if cancelou else msg[:300],
                        text_color=TXT_DIM if cancelou else RED)
                self.after(0, ui)
        threading.Thread(target=trabalho, daemon=True).start()

    def _inv_cancelar(self):
        self._inv_cancelado = True
        p = self.inv_proc
        if p is not None:
            try:
                p.kill()
            except Exception:
                pass

    def _inv_video_pronto(self, saida: str, avisos: list):
        self._inv_ocupar(False)
        self.inv_final = saida
        self.inv_bar.set(1)
        txt = f"Pronto: {Path(saida).name} (mesma pasta do vídeo, com o áudio original)."
        if avisos:
            txt += " Atenção: " + avisos[0]
        self.inv_vid_status.configure(text=txt, text_color=AMBER if avisos else GREEN)
        self.inv_abrir_btn.pack(side="left")
        self.inv_pasta_btn.pack(side="left", padx=8)

    def _build_queue_view(self):
        self.queue_view = ctk.CTkFrame(self.stage, fg_color="transparent")
        self.q_frame = ctk.CTkFrame(self.queue_view, fg_color="transparent")
        self.q_frame.pack(fill="x")
        self.q_empty = self._card(self.q_frame)
        self.q_empty.pack(fill="x", pady=6)
        ctk.CTkLabel(self.q_empty, text="", image=icon("film", 30, TXT_DIM),
                     width=40, height=40).pack(pady=(26, 4))
        ctk.CTkLabel(self.q_empty,
                     text="A fila está vazia.\nMonte as três etapas no Estúdio e "
                          "clique em “Gerar vídeo”.",
                     text_color=TXT_DIM, justify="center",
                     font=ctk.CTkFont(size=12)).pack(pady=(0, 28))

    def _build_usage_view(self):
        self.usage_view = ctk.CTkFrame(self.stage, fg_color="transparent")

        topo = self._card(self.usage_view)
        topo.pack(fill="x", pady=4)
        linha = ctk.CTkFrame(topo, fg_color="transparent")
        linha.pack(fill="x", padx=16, pady=(14, 4))
        IconLabel(linha, "coins", "Créditos usados por este app", size=17,
                  fsize=13).pack(side="left")
        self.usage_range = ChipGroup(linha, ["Hoje", "7 dias", "30 dias", "Tudo",
                                             "Personalizado"],
                                     self.cfg.get("usage_range", "30 dias"),
                                     self._range_changed, per_row=5)
        self.usage_range.pack(side="right")

        self.usage_used = ctk.CTkLabel(topo, text="", text_color=TXT, anchor="w",
                                       font=ctk.CTkFont(size=19, weight="bold"))
        self.usage_used.pack(fill="x", padx=16, pady=(6, 0))
        self.usage_bar = CreditBar(topo, height=18)
        self.usage_bar.pack(fill="x", padx=16, pady=(4, 6))

        leg = ctk.CTkFrame(topo, fg_color="transparent")
        leg.pack(fill="x", padx=16, pady=(0, 14))
        self.usage_legend = {}
        for chave, cor, nome in (("gasto", ACCENT, "Gasto"),
                                 ("resto", GLASS_3, "Disponível")):
            item = ctk.CTkFrame(leg, fg_color=GLASS_2, corner_radius=R_CTRL)
            item.pack(side="left", padx=(0, 6))
            ctk.CTkLabel(item, text="●", text_color=cor, width=10,
                         font=ctk.CTkFont(size=11)).pack(side="left", padx=(8, 2),
                                                         pady=4)
            lb = ctk.CTkLabel(item, text=nome, text_color=TXT_DIM,
                              font=ctk.CTkFont(size=11))
            lb.pack(side="left", padx=(0, 10))
            self.usage_legend[chave] = lb

        # calendário do período personalizado (só aparece quando escolhido)
        self.cal = Calendario(self.usage_view, ao_mudar=self._paint_usage)
        self.usage_list = ctk.CTkFrame(self.usage_view, fg_color="transparent")
        self.usage_list.pack(fill="x")

    def _range_changed(self, valor: str):
        self.cfg["usage_range"] = valor
        save_cfg(self.cfg)
        if valor == "Personalizado":
            self.cal.pack(fill="x", pady=(0, 4), before=self.usage_list)
        else:
            self.cal.pack_forget()
        self._paint_usage()

    def _periodo(self) -> tuple[float, float, str]:
        """Início e fim do filtro atual, em timestamp."""
        escolha = self.usage_range.get()
        agora = time.time()
        if escolha == "Hoje":
            hoje = time.localtime()
            inicio = time.mktime((hoje.tm_year, hoje.tm_mon, hoje.tm_mday,
                                  0, 0, 0, 0, 0, -1))
            return inicio, agora, "hoje"
        if escolha == "7 dias":
            return agora - 7 * 86400, agora, "últimos 7 dias"
        if escolha == "30 dias":
            return agora - 30 * 86400, agora, "últimos 30 dias"
        if escolha == "Personalizado":
            ini, fim = self.cal.intervalo()
            if ini:
                return ini, fim, self.cal.rotulo()
            return 0.0, agora, "escolha as datas no calendário"
        return 0.0, agora, "todo o período"

    def _paint_usage(self):
        if not hasattr(self, "usage_bar"):
            return
        ini, fim, rotulo = self._periodo()
        total = self._usage_totals(ini, fim)
        saldo = float(self.account.get("credits", 0))
        self.usage_used.configure(
            text=f"{int(total)} créditos usados em {rotulo}  ·  "
                 f"{int(saldo)} disponíveis")
        self.usage_bar.set_dados(0, total, 0, saldo)
        self.usage_legend["gasto"].configure(text=f"Gasto · {int(total)}")
        self.usage_legend["resto"].configure(text=f"Disponível · {int(saldo)}")

        for w in self.usage_list.winfo_children():
            w.destroy()
        regs = [r for r in reversed(self.cfg.get("usage", []))
                if isinstance(r, dict) and ini <= r.get("ts", 0) <= fim]
        if not regs:
            vazio = self._card(self.usage_list)
            vazio.pack(fill="x", pady=4)
            ctk.CTkLabel(vazio, text="Nenhum vídeo gerado neste período.",
                         text_color=TXT_DIM,
                         font=ctk.CTkFont(size=12)).pack(pady=22)
            return
        for r in regs[:40]:
            row = ctk.CTkFrame(self.usage_list, fg_color=GLASS, corner_radius=R_PNL,
                               border_width=1, border_color=BORDER)
            row.pack(fill="x", pady=2)
            quando = time.strftime("%d/%m %H:%M", time.localtime(r.get("ts", 0)))
            ctk.CTkLabel(row, text=quando, text_color=TXT_DIM, width=84, anchor="w",
                         font=ctk.CTkFont(size=11)).pack(side="left", padx=(12, 0))
            ctk.CTkLabel(row, text=str(r.get("titulo", ""))[:52], text_color=TXT,
                         anchor="w", font=ctk.CTkFont(size=12)).pack(side="left",
                                                                     padx=4)
            real = float(r.get("credits_real") or 0)
            previsto = int(r.get("credits", 0) or 0)
            ctk.CTkLabel(row, text=(f"{int(round(real))}" if real
                                    else f"≈{previsto}" if previsto else "—"),
                         text_color=CYAN,
                         font=ctk.CTkFont(size=12,
                                          weight="bold")).pack(side="right",
                                                               padx=(2, 10))
            ctk.CTkLabel(row, text="", image=icon("coins", 13, CYAN), width=18,
                         height=18).pack(side="right")
            motor = r.get("engine", ENGINE)
            ctk.CTkLabel(row, text=ENGINE_LABEL.get(motor, motor), text_color=TXT_DIM,
                         font=ctk.CTkFont(size=11)).pack(side="right", pady=6,
                                                         padx=6)
            # registros novos guardam o vídeo: dá para reabrir e rebaixar
            # mesmo que o MP4 local tenha sido apagado (os antigos não têm)
            if r.get("video_id"):
                ctk.CTkButton(row, text="", image=icon("refresh", 12, TXT_DIM),
                              width=26, height=22, fg_color="transparent",
                              hover_color=GLASS_3,
                              command=lambda vid=r["video_id"],
                              t=str(r.get("titulo", "video")):
                              self._rebaixar_video(vid, t)).pack(side="right")
            if r.get("page"):
                ctk.CTkButton(row, text="", image=icon("globe", 12, TXT_DIM),
                              width=26, height=22, fg_color="transparent",
                              hover_color=GLASS_3,
                              command=lambda u=r["page"]:
                              webbrowser.open(u)).pack(side="right")

    def _rebaixar_video(self, video_id: str, titulo: str):
        """Baixa de novo um vídeo antigo direto da HeyGen (não custa nada)."""
        if not self.api:
            self._say("Entre na sua conta HeyGen primeiro.", err=True)
            return
        self._say(f"Buscando “{titulo[:40]}” na sua conta...")

        def work():
            try:
                info = self.api.video_status(video_id)
                url = info.get("url", "")
                if not url:
                    st = info.get("status", "?")
                    raise RuntimeError(
                        f"o vídeo está “{st}” e sem link — se for antigo, o "
                        "link pode ter expirado; abra pelo site")
                destino = pasta_valida(self.outdir)
                safe = re.sub(r"[^\w\-.]+", "_", titulo)[:50] or "video"
                dest = Path(destino) / f"{safe}_rebaixado.mp4"
                i = 2
                while dest.exists():
                    dest = Path(destino) / f"{safe}_rebaixado_{i}.mp4"
                    i += 1
                download(url, str(dest))
                self.after(0, lambda: self._say(
                    f"Baixado de novo → {dest.name}"))
            except Exception as e:
                self.after(0, lambda m=str(e): self._say(
                    f"Não deu para rebaixar: {m}"[:120], err=True))

        threading.Thread(target=work, daemon=True).start()

    def _build_actionbar(self, parent):
        bar = ctk.CTkFrame(parent, fg_color=SIDEBAR, corner_radius=0, height=62)
        bar.grid(row=2, column=0, sticky="ew")
        bar.grid_propagate(False)
        bar.pack_propagate(False)
        ctk.CTkFrame(bar, fg_color=BORDER, height=1, corner_radius=0).place(
            x=0, y=0, relwidth=1.0)
        inner = ctk.CTkFrame(bar, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=12, pady=7)

        left = ctk.CTkFrame(inner, fg_color="transparent")
        left.pack(side="left", fill="y")
        linha_custo = ctk.CTkFrame(left, fg_color="transparent")
        linha_custo.pack(anchor="w")
        self.cost_lbl = ctk.CTkLabel(linha_custo, text="—", text_color=TXT,
                                     anchor="w", font=f_mono(12))
        self.cost_lbl.pack(side="left")
        self.cost_coin = ctk.CTkLabel(linha_custo, text="",
                                      image=icon("coins", 15, CYAN),
                                      width=22, height=22)
        self.cost_coin.pack(side="left", padx=(8, 2))
        self.cost_val = ctk.CTkLabel(linha_custo, text="", text_color=CYAN,
                                     font=f_mono(12))
        self.cost_val.pack(side="left")
        self.cost_rest = ctk.CTkLabel(linha_custo, text="", text_color=TXT_DIM,
                                      font=ctk.CTkFont(size=12))
        self.cost_rest.pack(side="left", padx=(8, 0))
        linha2 = ctk.CTkFrame(left, fg_color="transparent")
        linha2.pack(anchor="w", pady=(2, 0))
        self.toast = ctk.CTkLabel(linha2, text="Pronto.", text_color=TXT_DIM,
                                  anchor="w", font=ctk.CTkFont(size=11))
        self.toast.pack(side="left")
        self.cost_extra = ctk.CTkLabel(linha2, text="", text_color=AMBER, anchor="w",
                                       font=ctk.CTkFont(size=10))
        self.cost_extra.pack(side="left", padx=10)

        self.gen_btn = ctk.CTkButton(inner, text="GERAR VÍDEO  ",
                                     image=icon("arrow", 18, INK),
                                     compound="right", height=42, width=200,
                                     corner_radius=R_CTRL, fg_color=ACCENT,
                                     hover_color=ACCENT_HOVER, text_color=INK,
                                     font=f_cond(22),
                                     command=lambda: self._enqueue(start=True))
        self.gen_btn.pack(side="right")
        self.queue_btn = ctk.CTkButton(
            inner, text="  Adicionar à fila", image=icon("plus", 15, TXT),
            compound="left", height=42, width=170, corner_radius=R_CTRL,
            fg_color=GLASS_2, hover_color=GLASS_3, text_color=TXT,
            border_width=1, border_color=LINE_STRONG,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=lambda: self._enqueue(start=False))
        self.queue_btn.pack(side="right", padx=10)

    # -- navegação ---------------------------------------------------------
    def _ligar_rolagem(self):
        """Faz a roda do mouse rolar a área que está sob o cursor.

        O CustomTkinter só rola quando o ponteiro está sobre a barra; sobre os
        cartões, campos e sliders o evento se perdia.
        """
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(seq, self._rolar, add="+")

    def _rolar(self, evento):
        try:
            widget = self.winfo_containing(evento.x_root, evento.y_root)
        except Exception:
            widget = None

        # dentro da gaveta de vozes, a roda anda na lista de vozes
        drawer = getattr(self, "voice_drawer", None)
        if drawer is not None and drawer.winfo_ismapped():
            w = widget
            while w is not None:
                if w is drawer:
                    if getattr(evento, "num", None) == 4:
                        self._rolar_vozes(-1)
                    elif getattr(evento, "num", None) == 5:
                        self._rolar_vozes(1)
                    else:
                        self._rolar_vozes(-1 if evento.delta > 0 else 1)
                    return "break"
                pai = getattr(w, "master", None)
                if pai is w:
                    break
                w = pai
        # caixas de texto roláveis (log, revisão) rolam sozinhas
        w = widget
        while w is not None:
            if isinstance(w, (tk.Text, ctk.CTkTextbox)):
                return None
            pai = getattr(w, "master", None)
            if pai is w:
                break
            w = pai
        alvo = None
        while widget is not None:
            if isinstance(widget, ctk.CTkScrollableFrame):
                alvo = widget
                break
            parent = getattr(widget, "master", None)
            if parent is widget:
                break
            widget = parent
        if alvo is None:
            alvo = self.stage
        canvas = getattr(alvo, "_parent_canvas", None)
        if canvas is None:
            return
        if getattr(evento, "num", None) == 4:
            passos = -2
        elif getattr(evento, "num", None) == 5:
            passos = 2
        else:
            delta = evento.delta
            passos = -2 if delta > 0 else 2
            if abs(delta) >= 120:               # mouse comum (Windows/Linux)
                passos = int(-delta / 120) * 2
        try:
            canvas.yview_scroll(passos, "units")
        except Exception:
            pass
        return "break"

    def _show_view(self, key: str):
        self.view = key
        for k, (b, ic) in self.nav_btns.items():
            on = k == key
            b.configure(text_color=TXT if on else TXT_DIM)
            self.nav_lines[k].configure(
                fg_color=self.nav_cor.get(k, ACCENT) if on else BG)
        vistas = [self.avatar_card, self.fala_card, self.render_card,
                  self.voice_view, self.vsl_view, self.legenda_view,
                  self.demucs_view, self.queue_view, self.usage_view,
                  self.trad_view, self.limpa_view]
        if hasattr(self, "help_view"):
            vistas.append(self.help_view)     # só existe depois da 1ª abertura
        if hasattr(self, "inverter_view"):
            vistas.append(self.inverter_view)  # idem
        for w in vistas:
            w.pack_forget()
        # os botões de vídeo só fazem sentido no Estúdio
        if key == "estudio":
            self.gen_btn.pack(side="right")
            self.queue_btn.pack(side="right", padx=10)
        else:
            self.gen_btn.pack_forget()
            self.queue_btn.pack_forget()
        titulos = {"estudio": ("Estúdio", "foto + áudio → vídeo"),
                   "inverter": ("Inverter imagem",
                                "foto em negativo para a HeyGen → vídeo de volta às cores"),
                   "voz": ("Voz", "texto → áudio, ou troca a voz de um áudio pronto"),
                   "traduzir": ("Traduzir", "vídeo pronto em outro idioma"),
                   "limpar": ("Limpar fala", "tira vícios de fala e pausas"),
                   "vsl": ("VSL", "trocar termos na locução"),
                   "demucs": ("Demucs", "separar voz e fundo"),
                   "legenda": ("Legenda", "transcrição precisa e SRT"),
                   "fila": ("Fila", "vídeos em processamento"),
                   "uso": ("Consumo", "créditos gastos por este app"),
                   "ajuda": ("Ajuda", "como o app funciona e quanto custa")}
        t, s = titulos.get(key, ("", ""))
        self.head_title.configure(text=t.upper())
        self.head_sub.configure(text=s)
        local = key in ("vsl", "legenda", "demucs", "inverter")
        self.head_kick.configure(
            text="LOCAL  ·  RODA NESTE COMPUTADOR  ·  NÃO GASTA CRÉDITO" if local
            else "D1 AVATAR CREATOR" if key == "ajuda"
            else "HEYGEN  ·  HISTÓRICO DA CONTA" if key in ("fila", "uso")
            else "HEYGEN  ·  USA A SUA CONTA  ·  GASTA CRÉDITOS DO PLANO",
            text_color=GREEN if local else FAINT if key == "ajuda" else ACCENT)
        self.head_sub.configure(text_color=GREEN if local else ACCENT)
        if key == "estudio":
            self.avatar_card.pack(fill="x", pady=4)
            self.fala_card.pack(fill="x", pady=4)
            self.render_card.pack(fill="x", pady=4)
            self._sync_audio_ui()
        elif key == "voz":
            self.voice_view.pack(fill="x", pady=4)
        elif key == "traduzir":
            self.trad_view.pack(fill="x", pady=4)
            if not self.trad_idiomas_todos:
                self._trad_carregar_idiomas()
        elif key == "limpar":
            self.limpa_view.pack(fill="x", pady=4)
        elif key == "inverter":
            if not hasattr(self, "inverter_view"):
                self._build_inverter_view()
                self._registrar_wraps(self.inverter_view)
                self.after(100, self._aplicar_wraps)
            self.inverter_view.pack(fill="x", pady=4)
        elif key == "vsl":
            self.vsl_view.pack(fill="x", pady=4)
        elif key == "demucs":
            self.demucs_view.pack(fill="x", pady=4)
        elif key == "legenda":
            self.legenda_view.pack(fill="x", pady=4)
        elif key == "fila":
            self.queue_view.pack(fill="x", pady=4)
            # as linhas são criadas com a aba escondida; sem reempacotar, o
            # frame rolável fica com altura zero e a fila parecia vazia
            self.after(20, self._reempacotar_fila)
        elif key == "ajuda":
            if not hasattr(self, "help_view"):
                self._build_help_view()
                self._registrar_wraps(self.help_view)
                self.after(100, self._aplicar_wraps)
            self.help_view.pack(fill="x", pady=4)
        else:
            self.usage_view.pack(fill="x", pady=4)
            self._paint_usage()
        self._recalc()
        # duas vezes: a primeira antes de o Tk medir os cartões novos, a
        # segunda depois — senão a Ajuda abria rolada para o meio
        self.after(20, self._ajustar_rolagem)
        self.after(150, self._ajustar_rolagem)
        self.after(450, self._ajustar_rolagem)

    # -- login -------------------------------------------------------------
    def _show_login(self):
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title("Conectar conta HeyGen")
        win.geometry("560x480")
        win.transient(self)
        win.after(80, lambda: (win.lift(), win.focus_force()))

        mk = d1_mark(56)
        if mk is not None:
            ctk.CTkLabel(win, text="", image=mk, width=64,
                         height=64).pack(pady=(20, 2))
        ctk.CTkLabel(win, text="Conectar sua conta HeyGen", text_color=TXT,
                     font=ctk.CTkFont(size=18, weight="bold")).pack()
        ctk.CTkLabel(win, text="O navegador abre uma vez para você autorizar. "
                               "Nada de chave para digitar.",
                     text_color=TXT_DIM, wraplength=440,
                     font=ctk.CTkFont(size=12)).pack(pady=(4, 0))

        body = ctk.CTkFrame(win, fg_color=GLASS, corner_radius=R_PNL, border_width=1,
                            border_color=BORDER)
        body.pack(fill="x", padx=20, pady=16)
        ctk.CTkLabel(body, text="Você entra na sua conta HeyGen e autoriza o app. "
                                "Os vídeos usam os créditos da sua assinatura.",
                     text_color=TXT, justify="left", wraplength=440,
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=16,
                                                     pady=(16, 10))
        btn = ctk.CTkButton(body, text="  Conectar pelo navegador",
                            image=icon("globe", 17, INK), compound="left",
                            height=46, corner_radius=R_CTRL, fg_color=ACCENT,
                            hover_color=ACCENT_HOVER,
                            font=ctk.CTkFont(size=14, weight="bold"))
        btn.pack(fill="x", padx=16)
        msg = ctk.CTkLabel(body, text="", text_color=TXT_DIM, justify="left",
                           wraplength=470, font=ctk.CTkFont(size=11))
        msg.pack(anchor="w", padx=16, pady=(10, 16))

        def step(m):
            self.after(0, lambda: msg.configure(text=m, text_color=TXT_DIM))

        def go():
            btn.configure(state="disabled", text="  Aguardando o navegador...")

            def work():
                try:
                    cred = browser_login(self.cfg.get("oauth_client"), on_step=step)
                    self.cfg["oauth_client"] = {
                        "client_id": cred["client_id"],
                        "redirect_uri": cred["redirect_uri"]}
                    ok, motivo = self._login_mcp(cred)
                    if ok:
                        self.after(0, win.destroy)
                        return
                    raise AuthError(motivo or "a conta não respondeu")
                except Exception as exc:
                    err = str(exc)
                    self.after(0, lambda m=err: (
                        btn.configure(state="normal",
                                      text="  Conectar pelo navegador"),
                        msg.configure(text=f"Não deu: {m}", text_color=RED)))

            threading.Thread(target=work, daemon=True).start()

        btn.configure(command=go)

        # alternativa para quem usa plano de API
        alt = ctk.CTkFrame(win, fg_color="transparent")
        alt.pack(fill="x", padx=20)
        keybox = ctk.CTkFrame(win, fg_color="transparent")
        ent = ctk.CTkEntry(keybox, height=38, show="•", fg_color=GLASS_2,
                           border_color=BORDER, placeholder_text="x-api-key")
        ent.pack(side="left", fill="x", expand=True)
        kmsg = ctk.CTkLabel(win, text="", text_color=RED, font=ctk.CTkFont(size=11))
        self._key_shown = False

        def use_key():
            k = ent.get().strip()
            if not k:
                kmsg.configure(text="Cole a API key.", text_color=RED)
                return
            if self._login(k, kind="api_key"):
                win.destroy()
            else:
                kmsg.configure(text="Key inválida ou sem permissão.", text_color=RED)

        ctk.CTkButton(keybox, text="Usar", height=38, width=90, fg_color=ACCENT,
                      hover_color=ACCENT_HOVER,
                      command=use_key).pack(side="left", padx=8)
        ent.bind("<Return>", lambda e: use_key())

        def toggle_key():
            self._key_shown = not self._key_shown
            if self._key_shown:
                keybox.pack(fill="x", padx=20, pady=(8, 0))
                kmsg.pack(pady=(4, 0))
                ent.focus()
            else:
                keybox.pack_forget()
                kmsg.pack_forget()

        ctk.CTkButton(alt, text="Tenho um plano de API e prefiro usar a key",
                      height=30, fg_color="transparent", hover_color=GLASS_2,
                      text_color=TXT_DIM, font=ctk.CTkFont(size=11),
                      command=toggle_key).pack(anchor="w")

    def _save_cred(self, cred: dict):
        self.cfg["mcp_cred"] = cred
        save_cfg(self.cfg)

    def _login_mcp(self, cred: dict, silent: bool = False) -> tuple[bool, str]:
        """Conecta com o acesso vindo do navegador. Tenta o servidor MCP e, se
        ele recusar, tenta a API direta com o mesmo acesso.
        Devolve (deu certo, motivo da falha)."""
        problemas: list[str] = []
        api = None
        info: dict = {}
        kind = ""
        # O acesso mais novo fica sempre aqui: o cliente MCP pode renovar o
        # token por conta própria no meio da tentativa, e renovar de novo com o
        # refresh_token velho faz a HeyGen revogar a sessão.
        atual = {"cred": dict(cred)}

        def renovado(c: dict):
            atual["cred"] = c
            self._save_cred(c)

        for tentativa in (1, 2):
            antes = atual["cred"].get("access_token")
            try:
                api = HeyGenMcp(atual["cred"], on_refresh=renovado)
                info = api.me()
                kind = "mcp"
                break
            except Exception as exc:
                problemas.append(f"MCP: {exc}")
                api = None
                # a HeyGen às vezes recusa um token ainda dentro do prazo:
                # renova uma vez (se o cliente já não renovou) antes de desistir
                if tentativa == 1 and any(x in str(exc) for x in ("401", "403",
                                                                    "recusado")):
                    if atual["cred"].get("access_token") == antes:
                        try:
                            with _TRAVA_TOKEN:
                                novo = refresh_login(atual["cred"])
                            renovado(novo)
                        except Exception as e2:
                            problemas.append(f"renovação: {e2}")
                            break
                    continue
                break
        if api is None:
            try:
                c = atual["cred"]
                api = HeyGen(c.get("access_token", ""), kind="oauth", cred=c,
                             on_refresh=renovado)
                info = api.me()
                kind = "oauth"
            except Exception as exc:
                problemas.append(f"API: {exc}")
                detalhe = " · ".join(problemas)[:400]
                try:
                    CFG_DIR.mkdir(parents=True, exist_ok=True)
                    (CFG_DIR / "ultimo_erro_login.log").write_text(detalhe, "utf-8")
                except Exception:
                    pass
                if not silent:
                    self.after(0, lambda m=detalhe: self._say(m, err=True))
                return False, detalhe
        self._depois_do_login(api, info, kind)
        self._save_cred(api.mcp.cred if kind == "mcp" else (api.cred or atual["cred"]))
        return True, ""

    def _login(self, key: str, kind: str = "api_key", silent: bool = False) -> bool:
        try:
            api = HeyGen(key, kind=kind)
            info = api.me()
        except Exception as exc:
            err = str(exc)
            if silent:
                self.after(0, lambda m=err: self.acct_lbl.configure(
                    text=f"Falha: {m}"))
            return False
        if kind == "api_key":
            self.cfg["api_key"] = key
        save_cfg(self.cfg)
        self._depois_do_login(api, info, kind)
        return True

    def _depois_do_login(self, api, info: dict, kind: str):
        self.api, self.account, self.auth_kind = api, info, kind
        self.after(0, self._paint_account)
        threading.Thread(target=self._load_voices, daemon=True).start()
        self.after(0, self._recalc)
        self.after(800, self._retomar_pendentes)

    def _paint_account(self):
        self.dot.configure(text_color=GREEN)
        email = str(self.account.get("email", ""))
        if len(email) > 22:
            email = email[:21] + "…"
        self.acct_lbl.configure(text=email)
        self.auth_btn.configure(text="Sair", fg_color=GLASS_2, text_color=TXT,
                                border_color=LINE_STRONG,
                                hover_color=GLASS_3, command=self._logout)
        texto = f"PLANO {str(self.account.get('plan', '')).upper()}".strip()
        try:
            dia = time.strptime(str(self.account.get("renova", ""))[:10], "%Y-%m-%d")
            texto += f"  ·  RENOVA {time.strftime('%d/%m', dia)}"
        except ValueError:
            pass
        self.plan_lbl.configure(text=texto)
        self.cred_lbl.configure(text=f"{int(self.account.get('credits', 0)):,}"
                                .replace(",", "."))
        if self.view == "uso":
            self._paint_usage()       # o saldo entra na barra de consumo
        self.after(50, self._ajustar_altura_minima)   # o cartão da conta mudou

    def _auto_connect(self):
        """Reconecta sozinho: sessão MCP salva, variável de ambiente ou API key."""
        cred = self.cfg.get("mcp_cred")
        if isinstance(cred, dict) and cred.get("access_token"):
            ok, motivo = self._login_mcp(cred, silent=True)
            if ok:
                return
            if "401" in motivo or "403" in motivo or "recusado" in motivo:
                # token vencido e sem renovação: o único jeito é autorizar de novo
                self.after(0, lambda: (
                    self.acct_lbl.configure(text="Sessão expirou"),
                    self._say("Sua sessão HeyGen expirou. Clique em Conectar "
                              "para autorizar de novo.", err=True)))
                return
        env = os.environ.get("HEYGEN_API_KEY", "").strip()
        if env and self._login(env, kind="api_key", silent=True):
            return
        saved = self.cfg.get("api_key", "")
        if saved and self._login(saved, kind="api_key", silent=True):
            return
        self.after(0, lambda: (
            self.acct_lbl.configure(text="Desconectado"),
            self._say("Clique em Conectar para usar sua conta HeyGen.")))

    def _logout(self):
        self.api = None
        self.auth_kind = ""
        # Para a fila ANTES de devolver a retomada: o que não saiu é cancelado
        # (zero crédito) e o que já foi pago para de ser acompanhado aqui. A
        # trava só é solta quando o worker e os downloads de lote param; até
        # lá outra janela não pega os mesmos vídeos. No próximo login (desta
        # janela ou de outra) _retomar_pendentes pega a trava de novo.
        self._parar_fila()
        with self._trava_fila:
            self._soltar_pendente = True
        self._talvez_soltar_trava()
        self._retomada_feita = False
        self.minhas_vozes = []
        self.catalogo = {}
        self.voice = None
        self.cfg.pop("api_key", None)
        self.cfg.pop("mcp_cred", None)
        save_cfg(self.cfg)
        self.dot.configure(text_color=RED)
        self.acct_lbl.configure(text="Desconectado")
        self.plan_lbl.configure(text="")
        self.cred_lbl.configure(text="—")
        self.auth_btn.configure(text="Conectar", fg_color=ACCENT, text_color=INK,
                                border_color=ACCENT,
                                hover_color=ACCENT_HOVER, command=self._show_login)

    def _refresh_credits(self):
        if not self.api:
            return
        try:
            self.account = self.api.me()
            self.after(0, self._paint_account)
        except Exception:
            pass

    # -- arquivos ----------------------------------------------------------
    def _pick_photo(self):
        p = filedialog.askopenfilename(
            title="Foto do avatar",
            filetypes=[("Imagens", " ".join(f"*{e}" for e in IMG_EXT))])
        if p:
            self._set_photo(p)

    def _set_photo(self, p: str):
        self.photo = p
        self.photo_name.configure(text=Path(p).name)
        self.photo_clear.pack(side="right")
        try:
            from PIL import Image
            img = Image.open(p)
            w, h = img.size
            self.photo_meta.configure(text=f"{w}×{h} px")
            k = 48 / max(w, h)
            thumb = img.resize((max(1, int(w * k)), max(1, int(h * k))))
            try:
                self._pv = photo_from_pil(thumb)
                self.preview.configure(image=self._pv, text="")
            except tk.TclError:
                # "pyimageNN does not exist": o ImageTk registra a imagem num
                # interpretador Tk que não é o desta janela (acontece depois de
                # abrir/fechar janelinhas). O PhotoImage cru com master=self
                # nasce garantidamente no interpretador certo.
                self._pv = photo_from_pil(thumb.convert("RGB"), master=self)
                if self._pv is None:
                    raise
                self.preview.configure(image=self._pv, text="")
        except Exception as exc:
            self.photo_meta.configure(text=f"Prévia indisponível ({exc})"[:60])
        self._recalc()

    def _clear_photo(self):
        self.photo = ""
        self._pv = None
        self.preview.configure(image=icon("photo", 22, CYAN), text="")
        self.photo_name.configure(text="Nenhuma foto escolhida")
        self.photo_meta.configure(
            text="Arraste a imagem aqui, ou escolha um arquivo PNG, JPG ou WEBP" if self.dnd_ok else "PNG, JPG ou WEBP")
        self.photo_clear.pack_forget()
        self._recalc()

    def _pick_audio(self):
        ps = filedialog.askopenfilenames(
            title="Áudios (dá para escolher vários de uma vez)",
            filetypes=[("Áudio", " ".join(f"*{e}" for e in AUD_EXT))])
        # em alguns Tk do macOS isso volta como string do Tcl, não como tupla:
        # sem o splitlist, um caminho com espaço virava vários pedaços
        if isinstance(ps, str):
            ps = self.tk.splitlist(ps) if ps.strip() else ()
        novos = [str(p) for p in ps if str(p).strip()]
        if not novos:
            return
        # SEMPRE acrescenta ao que já está na lista — nunca substitui
        self._set_audios(list(self.audios) + novos)

    def _set_audios(self, paths: list[str]):
        anterior = self._cur_audio()
        seen, uniq = set(), []
        for p in paths:
            p = str(p).strip()
            if not p:
                continue
            try:
                p = os.path.abspath(os.path.expanduser(p))
            except Exception:
                pass
            chave = os.path.normcase(p)
            if chave not in seen:
                seen.add(chave)
                uniq.append(p)
        self.audios = uniq
        # mantém tocando/ouvindo o mesmo arquivo de antes, se ele continua aqui
        try:
            self.sel_audio = self.audios.index(anterior) if anterior else 0
        except ValueError:
            self.sel_audio = 0
        if self.sel_audio >= len(self.audios):
            self.sel_audio = 0
        n = len(self.audios)
        if n > 1:
            texto = f"{n} arquivos: viram {n} vídeos separados, com o mesmo avatar"
        elif n == 1:
            texto = "1 arquivo. Adicione mais para gerar vários vídeos de uma vez"
        else:
            texto = "MP3, WAV ou M4A: gravação própria, ElevenLabs ou a aba Voz"
        self.audio_meta.configure(text=texto)
        self._render_audio_list()
        self._sync_audio_ui()
        self._load_wave()
        self._recalc()

    def _sync_audio_ui(self):
        """Sem áudio na lista, some com a lista, a onda e o player — assim não
        sobra buraco no cartão."""
        has = bool(self.audios)
        self.audio_list.pack_forget()
        self.wave.pack_forget()
        self.player_bar.pack_forget()
        if not has:
            return
        self.audio_list.pack(fill="x", padx=14, pady=(0, 4),
                             before=self.ajustes_box)
        if FF.disponivel():
            self.wave.pack(fill="x", padx=14, pady=(0, 6), before=self.ajustes_box)
            self.player_bar.pack(fill="x", padx=14, pady=(0, 10),
                                 before=self.ajustes_box)

    def _render_audio_list(self):
        for w in self.audio_list.winfo_children():
            w.destroy()
        for i, a in enumerate(self.audios):
            sel = i == self.sel_audio
            row = ctk.CTkFrame(self.audio_list, fg_color=GLASS_2, corner_radius=R_PNL,
                               border_width=1,
                               border_color=ACCENT if sel else GLASS_2)
            row.pack(fill="x", pady=3)
            ctk.CTkButton(row, text="", image=icon("play", 13,
                                                   INK if sel else TXT_DIM),
                          width=34, height=28,
                          fg_color=ACCENT if sel else GLASS_3,
                          hover_color=ACCENT_HOVER,
                          command=lambda k=i: self._select_audio(k)).pack(side="left",
                                                                         padx=8, pady=6)
            ctk.CTkLabel(row, text=f"{i + 1}. {Path(a).name}", text_color=TXT,
                         font=ctk.CTkFont(size=12)).pack(side="left")
            ctk.CTkLabel(row, text=f"   {fmt_time(FF.duration(a))}", text_color=TXT_DIM,
                         font=ctk.CTkFont(size=11)).pack(side="left")
            ctk.CTkButton(row, text="", image=icon("x", 12, TXT_DIM), width=30,
                          height=28, fg_color=GLASS_3, hover_color=RED,
                          command=lambda k=i: self._remove_audio(k)).pack(side="right",
                                                                         padx=8)
            ctk.CTkButton(row, text="", image=icon("download", 12, TXT_DIM), width=30,
                          height=28, fg_color=GLASS_3, hover_color=BORDER,
                          command=lambda c=a: self._salvar_copia(c)).pack(
                side="right", padx=(0, 2))

    def _salvar_copia(self, caminho: str):
        """Salva uma cópia de um áudio da lista onde o usuário quiser."""
        if not os.path.exists(caminho):
            self._say("Arquivo não encontrado.", err=True)
            return
        destino = filedialog.asksaveasfilename(
            title="Salvar áudio", defaultextension=Path(caminho).suffix or ".mp3",
            initialfile=Path(caminho).name, initialdir=self.outdir)
        if not destino:
            return
        try:
            shutil.copyfile(caminho, destino)
            self._say(f"Áudio salvo em {Path(destino).name}.")
        except Exception as exc:
            self._say(f"Não deu para salvar: {exc}", err=True)

    def _select_audio(self, i):
        # a lista inteira é reconstruída: destruir o próprio botão que disparou
        # o clique trava o Tk no macOS. Sai do evento primeiro (after).
        self.after(10, lambda k=i: self._selecionar_audio_agora(k))

    def _selecionar_audio_agora(self, i):
        if not (0 <= i < len(self.audios)):
            return
        self.sel_audio = i
        self._render_audio_list()
        self._load_wave()

    def _remove_audio(self, i):
        self.after(10, lambda k=i: self._remover_audio_agora(k))

    def _remover_audio_agora(self, i):
        if not (0 <= i < len(self.audios)):
            return
        caminho = self.audios[i]
        # se era este que estava tocando, para antes de tirar da lista
        try:
            if self.player.arquivo == caminho:
                self.player.parar()
        except Exception:
            pass
        lst = list(self.audios)
        lst.pop(i)
        self._set_audios(lst)

    def _pick_outdir(self):
        d = filedialog.askdirectory(title="Pasta de saída")
        if d:
            try:
                d = pasta_valida(d)
            except RuntimeError as exc:
                self._say(str(exc), err=True)
                return
            self.outdir = d
            self.cfg["outdir"] = d
            save_cfg(self.cfg)
            self.out_lbl.configure(text=caminho_curto(d))

    # -- modos -------------------------------------------------------------
    def _usando_avatar_conta(self) -> bool:
        return self.origem_group.get() == "Avatar da conta"

    def _aspect_changed(self, value: str):
        self.aspect_preview.set(value)
        self._recalc()

    @staticmethod
    def _dica_linha(linha, texto: str):
        """Mesma dica no título, no ícone, no valor e na barra de um controle."""
        for w in (linha._titulo, linha._icone, linha.box, linha.slider):
            try:
                Tooltip(w, texto)
            except Exception:
                pass

    def _fmt_estab(self, v: float) -> str:
        if TTS_MOTOR.get(self.cfg.get("tts_engine", ""), ("", ""))[1] in MODELOS_3_PASSOS:
            return ESTAB_NOME[round(float(v) * 2) / 2]
        return f"{float(v):.2f}"

    def _fino_ligado(self) -> bool:
        # o ajuste fino é dos motores antigos; no HeyGen Voice ele não existe
        return hasattr(self, "vs_fino") and bool(self.vs_fino.get()) \
            and not self._hv_ativo()

    def _hv_ativo(self) -> bool:
        return hasattr(self, "tts_group") and self.tts_group.get() in TTS_HV

    def _voz_profissional(self) -> bool:
        return (self.voice or {}).get("modo") == "professional"

    def _tag_pausa(self, segundos: float) -> str:
        """Pausa no formato que o motor entende: voz instantânea do HeyGen
        Voice usa [pause]; os outros casos usam <break>."""
        if self._hv_ativo() and not self._voz_profissional():
            return "[pause] " * max(1, int(round(segundos / 0.5)))
        return f'<break time="{segundos:g}s"/>'

    def _hv_opcoes(self, voz: dict) -> dict:
        return {"modo": voz.get("modo", ""),
                "locale": TTS_LOCALES.get(self.vs_locale.get(), ""),
                "boost": float(self.hv_boost.get()),
                "normalizar": HV_NORMALIZAR.get(self.hv_norm.get(), "auto"),
                "pronuncia": ler_pronuncias(self.hv_pron.get("1.0", "end")),
                "speed": float(self.vs_speed.get()),
                "pitch_shift": float(self.hv_pitch.get()),
                "pitch_variance": float(self.hv_var.get())}

    def _hv_pintar(self):
        """Liga os controles que valem para a voz escolhida e explica o resto."""
        if not hasattr(self, "hv_var"):
            return
        pro = self._voz_profissional()
        self.hv_boost.habilitar(not pro)
        self.hv_pitch.habilitar(pro)
        self.hv_var.habilitar(pro)
        if not self.voice:
            texto = ("Escolha uma voz. As instantâneas e as do catálogo usam "
                     "expressividade e marcações; as profissionais usam tom, "
                     "variação e pausas.")
        elif pro:
            texto = ("Voz profissional: valem velocidade, tom, variação do tom e "
                     "pausas <break>. Expressividade e marcações como [excited] "
                     "não são interpretadas.")
        else:
            texto = ("Voz instantânea: valem expressividade e marcações no texto "
                     "([excited], [whispers], [pause]...). Tom e variação só "
                     "existem em voz profissional; a velocidade é aplicada pelo "
                     "app no áudio pronto, sem mudar o tom.")
        self.hv_note.configure(text=texto)

    def _voz_modo_changed(self, modo: str, salvar: bool = True):
        """Mostra os cartões do modo escolhido: texto para voz ou Voice Changer.
        O cartão da voz é o mesmo nos dois."""
        if not hasattr(self, "vc_card"):
            return
        self.cfg["voz_modo"] = modo
        if salvar:
            save_cfg(self.cfg)
        troca_voz = modo == VOZ_MODOS[1]
        for w in (self.tts_card, self.hv_card, self.fino_card, self.texto_card,
                  self.vc_card):
            w.pack_forget()
        if troca_voz:
            self.voz_loc_row.pack_forget()
            self.vs_speed.pack_forget()
            self.vc_card.pack(fill="x", pady=4)
            self.voz_modo_hint.configure(
                text="Troca a voz de um áudio pronto por uma voz da sua conta")
        else:
            self.vs_speed.pack(side="right", fill="x", expand=True, padx=(24, 0))
            self.voz_loc_row.pack(fill="x", padx=14, pady=(0, 6))
            self.tts_card.pack(fill="x", pady=4, before=self.voz_card)
            (self.hv_card if self._hv_ativo() else self.fino_card).pack(
                fill="x", pady=4)
            self.texto_card.pack(fill="x", pady=4)
            self.voz_modo_hint.configure(
                text="Escreve o texto e a voz escolhida fala")
        if troca_voz and self.voice_fonte.get() != "Minhas vozes":
            self.voice_fonte.set("Minhas vozes")
            self._fonte_voz_changed("Minhas vozes")
        self._vc_pintar()
        if hasattr(self, "cost_lbl"):       # o rodapé nasce depois das telas
            self._recalc()

    def _voice_changer_ativo(self) -> bool:
        return hasattr(self, "voz_modo") and self.voz_modo.get() == VOZ_MODOS[1]

    # -- Voice Changer -----------------------------------------------------
    def _vc_salvar(self):
        self.cfg["vc_ruido"] = bool(self.vc_ruido.get())
        save_cfg(self.cfg)

    def _vc_pick(self):
        caminho = filedialog.askopenfilename(
            title="Áudio que vai trocar de voz",
            filetypes=[("Áudio", " ".join(f"*{e}" for e in AUD_EXT))])
        if caminho:
            self._vc_set_src(caminho)

    def _vc_set_src(self, caminho: str):
        self.vc_src = caminho
        self.vc_saida = ""
        self.vc_dur = FF.duration(caminho) if FF.disponivel() else 0.0
        self.vc_nome.configure(text=Path(caminho).name)
        partes = max(1, math.ceil(self.vc_dur / (STS_MAX_S - 20))) \
            if self.vc_dur > STS_MAX_S - 2 else 1
        meta = fmt_time(self.vc_dur) if self.vc_dur else "duração desconhecida"
        if partes > 1:
            meta += f"  ·  será dividido em {partes} trechos de até 5 minutos"
        self.vc_meta.configure(text=meta)
        for b in (self.vc_play, self.vc_usar, self.vc_abrir):
            b.configure(state="disabled")
        self.vc_status.configure(text="", text_color=TXT_DIM)
        self._vc_pintar()
        self._recalc()

    def _vc_taxa(self) -> float:
        """Créditos por minuto da troca de voz, medidos no saldo (0 = ainda
        não medido)."""
        a = (self.cfg.get("taxas_medidas") or {}).get("sts")
        return a[0] / a[1] * 60.0 if a and a[1] >= TAXA_MIN_S else 0.0

    def _vc_pintar(self):
        if not hasattr(self, "vc_alvo"):
            return
        v = self.voice or {}
        if not v:
            texto, corn = "Escolha a voz de destino acima", AMBER
        elif not v.get("mine"):
            texto, corn = "Voz do catálogo não serve: escolha uma das suas", AMBER
        elif v.get("modo") == "professional":
            texto, corn = "Voz profissional não é aceita na troca de voz", AMBER
        else:
            texto, corn = f"Voz de destino: {v.get('name', '')}", TXT_DIM
        self.vc_alvo.configure(text=texto, text_color=corn)

    def _vc_run(self):
        if self.vc_rodando:
            return
        if not self.api:
            self._say("Entre na sua conta HeyGen primeiro.", err=True)
            return
        v = dict(self.voice or {})
        if not v or not v.get("mine") or v.get("modo") == "professional":
            self._say("Escolha uma voz instantânea da sua conta como destino.",
                      err=True)
            return
        origem = self.vc_src
        if not origem or not os.path.exists(origem):
            self._say("Escolha o áudio que vai trocar de voz.", err=True)
            return
        dur = float(getattr(self, "vc_dur", 0.0) or 0.0)
        if dur > STS_MAX_S - 2 and not FF.disponivel():
            self._say("Áudio acima de 5 minutos precisa do ffmpeg para ser "
                      "dividido, e ele não foi encontrado.", err=True)
            return
        taxa = self._vc_taxa()
        custo = (f"Estimativa pelo que já foi medido: ~{max(1, math.ceil(dur / 60.0 * taxa))} "
                 "créditos." if taxa and dur else
                 "A HeyGen não publica o preço da troca de voz. O app mede o "
                 "débito no saldo e mostra ao terminar.")
        if not messagebox.askyesno(
                APP_NAME, f"Trocar a voz de “{Path(origem).name}” "
                          f"({fmt_time(dur) if dur else 'duração desconhecida'}) "
                          f"para “{v.get('name', '')}”?\n\n{custo}\n\n"
                          "Se a HeyGen der erro no meio, o app não repete "
                          "sozinho: você decide se tenta de novo."):
            return
        try:
            self.outdir = pasta_valida(self.outdir)
        except RuntimeError as exc:
            self._say(str(exc), err=True)
            return
        api, sem_ruido, pasta = self.api, bool(self.vc_ruido.get()), self.outdir
        self.vc_rodando = True
        self.vc_btn.configure(state="disabled")

        def status(msg, corn=TXT_DIM):
            self.after(0, lambda: (self.vc_status.configure(text=msg, text_color=corn),
                                   self._say(msg, err=corn is RED)))

        def work():
            feitos = 0
            try:
                saldo_antes = self._saldo_agora()
                status("Preparando o áudio...")
                tmp = self.tmpdir / f"vc_{int(time.time())}"
                partes = partes_para_sts(origem, tmp)
                prontos = []
                for i, (arq, _d) in enumerate(partes, 1):
                    rot = f"trecho {i} de {len(partes)}" if len(partes) > 1 else "áudio"
                    status(f"Enviando o {rot}...")
                    asset = api.upload(arq)
                    status(f"A HeyGen está trocando a voz do {rot} (até uns 2 "
                           "minutos e meio)...")
                    r = api.convert_speech(v["id"], asset, sem_ruido)
                    feitos = i
                    destino_parte = tmp / f"convertido_{i:02d}.wav"
                    tmp.mkdir(parents=True, exist_ok=True)
                    download(r["url"], str(destino_parte))
                    prontos.append(str(destino_parte))
                status("Juntando e salvando...")
                limpo = re.sub(r"[^\w\- ]+", "", v.get("name", "voz")).strip()[:30] \
                    or "voz"
                base = f"{Path(origem).stem[:60]} - {limpo}"
                saida = Path(pasta) / f"{base}.wav"
                n = 2
                while saida.exists():
                    saida = Path(pasta) / f"{base} ({n}).wav"
                    n += 1
                if len(prontos) > 1 and FF.disponivel():
                    juntar_audios(prontos, str(saida))
                else:
                    shutil.copyfile(prontos[0], str(saida))
                dur_final = (FF.duration(str(saida)) if FF.disponivel() else 0.0) \
                    or dur
                real = self._custo_medido(saldo_antes)
                if real and dur_final:
                    medidas = self.cfg.setdefault("taxas_medidas", {})
                    a = medidas.get("sts") or [0.0, 0.0]
                    medidas["sts"] = [round(a[0] + real, 2), round(a[1] + dur_final, 2)]
                self._registrar_uso_extra(
                    "troca", f"{Path(origem).name} → {v.get('name', 'voz')}",
                    dur_final, math.ceil(dur_final / 60.0 * taxa) if taxa else 0,
                    real)
                custo_txt = (f" · {int(round(real))} crédito(s), medido no saldo"
                             if real else "")
                self.vc_saida = str(saida)

                def fim():
                    for b in (self.vc_play, self.vc_usar, self.vc_abrir):
                        b.configure(state="normal")
                    self._recalc()
                self.after(0, fim)
                status(f"Pronto: {saida.name}{custo_txt}.", GREEN)
                threading.Thread(target=self._refresh_credits, daemon=True).start()
            except Exception as exc:
                err = erro_amigavel(str(exc))
                extra = (f" Os {feitos} primeiro(s) trecho(s) já foram convertidos "
                         "e cobrados." if feitos else "")
                status(f"Erro na troca de voz: {err}.{extra}", RED)
            finally:
                self.vc_rodando = False
                self.after(0, lambda: self.vc_btn.configure(state="normal"))

        threading.Thread(target=work, daemon=True).start()

    # -- criar voz por descrição (Voice Design) ----------------------------
    def _criar_voz_descricao(self):
        if not self.api:
            self._say("Entre na sua conta HeyGen primeiro.", err=True)
            return
        if not hasattr(self.api, "design_voice"):
            self._say("Criar voz por descrição não está disponível nesta conexão.",
                      err=True)
            return
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title("Criar voz por descrição")
        win.transient(self)
        win.resizable(False, False)
        try:
            x = self.winfo_rootx() + (self.winfo_width() - 520) // 2
            y = self.winfo_rooty() + (self.winfo_height() - 420) // 3
            win.geometry(f"520x420+{max(0, x)}+{max(0, y)}")
        except Exception:
            win.geometry("520x420")
        win.after(60, lambda: (win.lift(), win.focus_force()))
        IconLabel(win, "spark", "Criar voz por descrição", size=18, fsize=15).pack(
            pady=(18, 2))
        ctk.CTkLabel(win, text="A HeyGen cria uma voz nova a partir do texto abaixo. "
                               "Ela ocupa uma vaga de voz do plano.",
                     text_color=TXT_DIM, font=ctk.CTkFont(size=11)).pack()
        ent = ctk.CTkEntry(win, width=440, height=34, fg_color=GLASS_2,
                           border_color=BORDER, text_color=TXT,
                           placeholder_text="Nome da voz. Ex.: Narrador VSL")
        ent.pack(pady=(14, 8))
        ent.focus()
        lrow = ctk.CTkFrame(win, fg_color="transparent")
        lrow.pack()
        ctk.CTkLabel(lrow, text="Idioma", text_color=TXT_DIM,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(side="left",
                                                                    padx=(0, 8))
        idioma = ChipGroup(lrow, list(IDIOMAS_VOZ),
                           self.cfg.get("voz_idioma") if
                           self.cfg.get("voz_idioma") in IDIOMAS_VOZ else "Inglês",
                           lambda _v: None)
        idioma.pack(side="left")
        desc = ctk.CTkTextbox(win, width=440, height=130, fg_color=GLASS_2,
                              border_width=0, text_color=TXT, corner_radius=R_CTRL,
                              wrap="word")
        desc.pack(pady=(10, 4))
        ctk.CTkLabel(win, text="Descreva idade, tom, sotaque e jeito de falar. "
                               "Ex.: homem de uns 40 anos, voz grave e calma, "
                               "sotaque americano, ritmo pausado de narrador.",
                     text_color=TXT_DIM, wraplength=440, justify="left",
                     font=ctk.CTkFont(size=10)).pack()
        aviso = ctk.CTkLabel(win, text="", text_color=RED, font=ctk.CTkFont(size=11))
        aviso.pack()
        linha = ctk.CTkFrame(win, fg_color="transparent")
        linha.pack(pady=6)

        def confirmar():
            nome, texto = ent.get().strip(), desc.get("1.0", "end").strip()
            if len(nome) < 2:
                aviso.configure(text="Escreva um nome com pelo menos 2 letras.")
                return
            if len(texto) < 20:
                aviso.configure(text="Descreva a voz com um pouco mais de detalhe.")
                return
            self.cfg["voz_idioma"] = idioma.get()
            save_cfg(self.cfg)
            win.destroy()
            self._confirm_criar_voz(nome, IDIOMAS_VOZ[idioma.get()], texto)

        ctk.CTkButton(linha, text="Cancelar", height=34, width=120,
                      fg_color=GLASS_2, hover_color=GLASS_3, text_color=TXT,
                      command=win.destroy).pack(side="left", padx=6)
        ctk.CTkButton(linha, text="Criar voz", height=34, width=150,
                      fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=INK,
                      font=ctk.CTkFont(size=13, weight="bold"),
                      command=confirmar).pack(side="left", padx=6)
        win.bind("<Escape>", lambda e: win.destroy())

    def _confirm_criar_voz(self, nome: str, idioma: str, descricao: str):
        api = self.api
        self._say(f"Criando a voz “{nome}”...")

        def work():
            try:
                vid = api.design_voice(nome, idioma, descricao)
                info = self._esperar_voz(api, vid, f"Criando a voz “{nome}”")
                self.cfg.setdefault("my_voices", []).append(
                    {"id": vid, "name": nome, "ts": time.time()})
                save_cfg(self.cfg)
                self._load_voices(forcar=True)
                self.after(0, lambda: (
                    self._set_voice({"id": vid, "name": nome, "lang": idioma,
                                     "gender": "", "preview": info.get("preview", ""),
                                     "engine": "", "modo": "instant", "mine": True}),
                    self._render_voice_rows(),
                    self._say(f"Voz “{nome}” criada. Toque a amostra para ouvir "
                              "antes de usar.")))
            except Exception as exc:
                err = self._erro_de_vaga(str(exc))
                self.after(0, lambda m=err: self._say(f"Erro ao criar a voz: {m}",
                                                     err=True))

        threading.Thread(target=work, daemon=True).start()

    def _esperar_voz(self, api, vid: str, rotulo: str, limite_s: int = 900) -> dict:
        """Acompanha uma voz recém-criada até ficar pronta (ACTIVE)."""
        inicio = time.time()
        while time.time() - inicio < limite_s:
            info = api.get_voice(vid)
            st = info["status"]
            if st in VOZ_PRONTA:
                return info
            if st in VOZ_FALHOU:
                raise RuntimeError("a HeyGen recusou"
                                   + (f": {info['motivo']}" if info.get("motivo")
                                      else " a amostra"))
            passou = time.time() - inicio
            self.after(0, lambda d=passou: self._say(
                f"{rotulo} · {fmt_time(d)} decorridos"))
            time.sleep(6)
        raise RuntimeError("passou de 15 minutos sem terminar; confira em Vozes "
                           "no site da HeyGen")

    @staticmethod
    def _erro_de_vaga(err: str) -> str:
        if any(x in err.lower() for x in ("limit", "quota", "slot", "maximum",
                                          "exceed")):
            return ("você chegou ao limite de vozes do plano (ou ao limite diário "
                    "de criação). Apague as que não usa em Vozes, no site da "
                    "HeyGen, e tente de novo; a vaga pode levar algumas horas "
                    "para liberar")
        return err

    def _fino_changed(self, salvar: bool = True):
        """Liga e desliga os controles conforme o interruptor e o motor."""
        if not hasattr(self, "vs_boost"):
            return
        ligado = self._fino_ligado()
        engine = TTS_MOTOR.get(self.tts_group.get(), ("", ""))[0]
        eleven = engine == "elevenlabs"
        for linha in (self.vs_volume, self.vs_pitch):
            linha.habilitar(ligado)
        for linha in (self.vs_estab, self.vs_simil, self.vs_estilo):
            linha.habilitar(ligado and eleven)
        self.vs_boost.configure(state="normal" if (ligado and eleven) else "disabled")
        self.vs_estab.box.configure(text=self._fmt_estab(self.vs_estab.get()))
        if not ligado:
            texto, corn = ("Desligado: a prévia é direta e rápida, só com motor, "
                           "velocidade e sotaque. Ligue para usar os controles da "
                           "tela Edit Voice da HeyGen."), TXT_DIM
        elif engine == "orca":
            texto, corn = ("O Orca não aceita ajuste fino na HeyGen. Com ele, valem "
                           "só volume, tom, velocidade e sotaque, pelo motor padrão "
                           "da voz."), AMBER
        elif not eleven:
            texto, corn = ("Estabilidade, semelhança, estilo e reforço são da "
                           "ElevenLabs. Com este motor valem volume, tom, "
                           "velocidade e sotaque."), TXT_DIM
        else:
            texto, corn = ("Ligado: a HeyGen fala o texto com estes valores e o app "
                           "extrai o áudio. Cada prévia leva uns 20 segundos."), TXT_DIM
        self.fino_note.configure(text=texto, text_color=corn)
        self._hv_pintar()
        if salvar:
            self._save_voice_settings()

    def _fundo_fala(self, api) -> str:
        """Imagem escura que serve de quadro para a narração do ajuste fino.
        Sobe uma vez e o identificador fica guardado."""
        aid = self.cfg.get("fala_fundo_asset", "")
        if aid:
            return aid
        from PIL import Image as _Img
        png = self.tmpdir / "fundo_fala.png"
        _Img.new("RGB", (512, 512), "#101010").save(png)
        aid = api.upload(str(png))
        self.cfg["fala_fundo_asset"] = aid
        save_cfg(self.cfg)
        return aid

    def _fala_fina(self, api, voz_id: str, texto: str, ajustes: dict,
                   avisar=lambda m: None) -> tuple:
        """Gera a narração com todos os ajustes e devolve (mp3, duração)."""
        if not FF.disponivel():
            raise RuntimeError("o ajuste fino precisa do ffmpeg para extrair o "
                               "áudio, e ele não foi encontrado neste computador")
        ultimo = "a HeyGen não concluiu a narração"
        for tentativa in (1, 2):
            asset = self._fundo_fala(api)
            vid = api.enviar_video(montar_fala_fina(voz_id, texto, ajustes, asset))
            inicio, info = time.time(), {"status": "waiting"}
            while time.time() - inicio < 900:
                info = api.video_status(vid)
                if info["status"] in ("completed", "failed", "error"):
                    break
                avisar(f"A HeyGen está falando o texto com o ajuste fino · "
                       f"{fmt_time(time.time() - inicio)}")
                time.sleep(4)
            if info["status"] == "completed" and info.get("url"):
                mp4 = self.tmpdir / f"fala_{int(time.time())}.mp4"
                download(info["url"], str(mp4))
                mp3 = mp4.with_suffix(".mp3")
                p = FF.run(["-y", "-hide_banner", "-loglevel", "error", "-i", str(mp4),
                            "-vn", "-ar", "44100", "-b:a", "192k", str(mp3)])
                if p.returncode != 0 or not mp3.exists():
                    raise RuntimeError("não deu para extrair o áudio da narração")
                try:
                    mp4.unlink()
                    api.delete_video(vid)      # o vídeo era só o veículo do áudio
                except Exception:
                    pass
                return str(mp3), FF.duration(str(mp3))
            ultimo = str(info.get("error") or ultimo)
            # imagem de fundo vencida ou apagada na HeyGen: sobe outra e repete
            if tentativa == 1 and any(x in ultimo.lower() for x in
                                      ("asset", "image", "source")):
                self.cfg.pop("fala_fundo_asset", None)
                continue
            break
        raise RuntimeError(ultimo)

    def _chave_ritmo(self, voz: dict | None = None, rotulo: str = "") -> str:
        voz = voz if voz is not None else (self.voice or {})
        return f"{voz.get('id', '')}|{rotulo or self.tts_group.get()}"

    def _aprender_ritmo(self, voz: dict, rotulo: str, texto: str, dur: float,
                        velocidade: float) -> None:
        """Guarda o ritmo real desta voz (caracteres por segundo a 1,0x): é o
        que a previsão de duração usa na próxima vez."""
        try:
            fala = max(0.0, dur - pausas_do_texto(texto))
            aprender_ritmo(self.cfg.setdefault("ritmo_voz", {}),
                           self._chave_ritmo(voz, rotulo),
                           len(texto_falado(texto)), fala * max(0.5, velocidade))
            save_cfg(self.cfg)
        except Exception:
            pass

    def _save_voice_settings(self, *_a):
        self.cfg["vs_speed"] = float(self.vs_speed.get())
        if hasattr(self, "vs_boost"):
            self.cfg.update({"vs_fino": self._fino_ligado(),
                             "vs_estab": round(float(self.vs_estab.get()), 2),
                             "vs_simil": round(float(self.vs_simil.get()), 2),
                             "vs_estilo": round(float(self.vs_estilo.get()), 2),
                             "vs_volume": round(float(self.vs_volume.get()), 2),
                             "vs_pitch": int(round(float(self.vs_pitch.get()))),
                             "vs_boost": bool(self.vs_boost.get())})
        if hasattr(self, "vs_locale"):
            self.cfg["vs_locale"] = self.vs_locale.get()
        if hasattr(self, "hv_pron"):
            self.cfg.update({"hv_boost": round(float(self.hv_boost.get()), 2),
                             "hv_norm": self.hv_norm.get(),
                             "hv_pitch": int(round(float(self.hv_pitch.get()))),
                             "hv_var": round(float(self.hv_var.get()), 1),
                             "hv_pron": self.hv_pron.get("1.0", "end").strip()})
        save_cfg(self.cfg)
        if hasattr(self, "tts_prev_btn"):
            self._marcar_previa(False)       # a prévia antiga não vale mais
            self._paint_preview_note()

    def _inserir_no_texto(self, trecho: str):
        try:
            self.copy_box.insert("insert", trecho)
            self.copy_box.focus_set()
        except Exception:
            return
        self._marcar_previa(False)
        self._recalc()

    def _motor_da_voz_ok(self) -> tuple:
        """(aceita, texto) para a voz e o motor escolhidos."""
        engine, modelo = TTS_MOTOR.get(self.tts_group.get(), ("", ""))
        v = self.voice or {}
        aceitos = v.get("engines") or []
        if not v:
            return True, ""
        if engine == "heygen_voice":
            if v.get("modo") == "professional" and modelo != "heygen-voice-1":
                return False, (f"“{v.get('name', '')}” é uma voz profissional: só "
                               "fala pelo motor HeyGen Voice (sem Turbo).")
            return True, ""
        if not aceitos:
            return True, ""
        nomes = ", ".join(MOTOR_NOME.get(e, e) for e in aceitos) or "não informado"
        if engine and aceitos and engine not in aceitos:
            return False, (f"“{v.get('name', '')}” não aceita este motor. Ela "
                           f"aceita: {nomes}.")
        return True, f"“{v.get('name', '')}” aceita: {nomes}."

    def _tts_engine_changed(self, label: str, salvar: bool = True):
        self.cfg["tts_engine"] = label
        if salvar:
            save_cfg(self.cfg)
        self.tts_note.configure(text=ENGINE_DESC.get(label, ""))
        if hasattr(self, "tag_row"):
            self.tag_row.pack_forget()
            self.tag_row_hv.pack_forget()
            if label in TTS_HV:
                self.tag_row_hv.pack(side="left", padx=(8, 0))
            elif label in TTS_COM_TAGS:
                self.tag_row.pack(side="left", padx=(8, 0))
            self._marcar_previa(False)       # outro motor = outra prévia
        if hasattr(self, "vc_card") and not self._voice_changer_ativo():
            # HeyGen Voice tem ajustes próprios; os outros usam o ajuste fino
            hv_on = label in TTS_HV
            (self.fino_card if hv_on else self.hv_card).pack_forget()
            (self.hv_card if hv_on else self.fino_card).pack(
                fill="x", pady=4, before=self.texto_card)
        self._fino_changed(salvar=False)
        self._paint_preview_note()
        # o catálogo depende do motor; as vozes clonadas não
        if self.voice_drawer.winfo_ismapped() and self.voice_fonte.get() == "Catálogo":
            self._reload_voices()

    def _fonte_voz_changed(self, _v: str):
        self.voice_offset = 0
        if self.voice_drawer.winfo_ismapped():
            self._reload_voices(so_se_faltar=True)

    # -- waveform / player -------------------------------------------------
    def _cur_audio(self) -> str:
        if not self.audios:
            return ""
        i = min(max(0, self.sel_audio), len(self.audios) - 1)
        return self.audios[i]

    def _load_wave(self):
        a = self._cur_audio()
        if not a:
            self.wave.load([], 0, [])
            return

        def work():
            try:
                peaks, total = FF.peaks(a), FF.duration(a)
                cuts = self._cuts_for(a)
                self.after(0, lambda: self.wave.load(peaks, total, cuts))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _cuts_for(self, path: str) -> list[tuple[float, float]]:
        if not self.cut_sw.get():
            return []
        key = f"{path}|{int(self.s_thr.get())}|{int(self.s_min.get())}|{int(self.s_pad.get())}"
        if key not in self.cuts_cache:
            pad = int(self.s_pad.get()) / 1000.0
            sil = FF.silences(path, int(self.s_thr.get()), int(self.s_min.get()))
            self.cuts_cache[key] = [(s + pad, e - pad) for s, e in sil
                                    if (e - pad) - (s + pad) > 0.02]
        return self.cuts_cache[key]

    def _toggle_play(self):
        a = self._cur_audio()
        if not a:
            return
        self.player.carregar(a)
        if self.player.ativo:
            self.player.pausar()
        else:
            self.player.tocar(self.player.posicao)
        self._pintar_play()

    def _pintar_play(self):
        tocando = self.player.ativo
        self.play_btn.configure(
            image=icon("pause" if tocando else "play", 14, INK))
        self._play_icon = "pause" if tocando else "play"

    def _seek(self, sec):
        self.wave.set_pos(sec)
        a = self._cur_audio()
        if a:
            self.player.carregar(a)
            self.player.procurar(sec)
            self._pintar_play()

    # -- custo -------------------------------------------------------------
    def _toggle_corte(self):
        self._sync_corte()
        self._recalc()

    def _sync_corte(self):
        """Chavinha do corte desligada: os três ajustes somem. A Velocidade
        fica de fora de propósito — ela acelera o áudio mesmo sem corte."""
        if self.cut_sw.get():
            self.cut_wrap.pack(fill="x", pady=(4, 0), before=self.s_spd)
        else:
            self.cut_wrap.pack_forget()

    def _reset_sliders(self):
        self.s_thr.set(DEFAULTS["threshold_db"])
        self.s_min.set(DEFAULTS["min_silence_ms"])
        self.s_pad.set(DEFAULTS["padding_ms"])
        self.s_spd.set(DEFAULTS["speed"])
        self._recalc()

    def _motor_changed(self, valor: str):
        self.cfg["motor"] = valor
        save_cfg(self.cfg)
        self._motor_estado = None
        self._recalc()

    def _motor_efetivo(self) -> str:
        """Com avatar da conta vale o motor escolhido. Com foto nova, o Avatar 6
        também vale (vai direto pela imagem; se a HeyGen recusar, o app cria um
        avatar com a foto); o Avatar V não aceita foto nova e cai no Avatar IV."""
        if not hasattr(self, "motor_group"):
            return ENGINE
        motor = MOTOR_API.get(self.cfg.get("motor", ""), ENGINE)
        if self._usando_avatar_conta() or motor in AVATAR_6:
            return motor
        return ENGINE

    def _taxa_medida(self, motor: str, has_motion: bool) -> float:
        return taxa_aprendida(self.cfg.get("taxas_medidas"), motor,
                              self._look_video(), has_motion)

    def _sync_motor(self):
        if not hasattr(self, "motor_group"):
            return
        conta = self._usando_avatar_conta()
        motor = self._motor_efetivo()
        a = self.avatar_conta if conta else None
        aceita = bool(a) and (motor in a.get("engines", [])
                              or not a.get("engines"))
        has_motion = bool(self.motion.get().strip())
        medida = self._taxa_medida(motor, has_motion) if motor in AVATAR_6 else 0.0
        estado = (conta, motor, aceita, round(medida, 1))
        if estado == self._motor_estado:
            return
        self._motor_estado = estado
        self.motor_group.set_enabled(True)
        if conta:
            self.motor_group.bloquear(())
            self.motor_group.set(self.cfg.get("motor") if self.cfg.get("motor")
                                 in MOTORES else MOTORES[0])
        else:
            # foto nova: Avatar IV (direto) ou Avatar 6 (via avatar criado)
            self.motor_group.bloquear(("Avatar V",))
            self.motor_group.set(self.cfg.get("motor") if motor in AVATAR_6
                                 else MOTORES[0])
        self.expr_group.set_enabled(motor != "avatar_v")
        self.expr_hint.configure(
            text="No Avatar 6 são dois níveis: Baixa reduz gestos e expressões; "
                 "Média e Alta deixam o movimento normal do modelo."
            if motor in AVATAR_6 else
            "O Avatar V não tem ajuste de expressão." if motor == "avatar_v" else
            "Quanto o avatar se mexe. Baixa é o padrão, e nenhum nível muda o "
            "preço.")
        nome = ENGINE_LABEL.get(motor, motor)
        if not conta and motor not in AVATAR_6:
            self.motor_hint.configure(
                text="Foto nova no Avatar IV e no Avatar 6 é animada direto, sem "
                     "criar avatar. O Avatar V só funciona com um avatar da "
                     "conta.",
                text_color=TXT_DIM)
        elif motor != ENGINE and a and not aceita:
            self.motor_hint.configure(
                text=f"Este avatar não lista o {nome} entre os motores aceitos; "
                     "a HeyGen pode recusar o render.", text_color=AMBER)
        elif motor == "avatar_v":
            self.motor_hint.configure(
                text="Avatar V: qualidade maior, 48 créditos por minuto (o triplo "
                     "do Avatar IV com foto). A expressão não se aplica a ele.",
                text_color=AMBER)
        elif motor in AVATAR_6:
            qual = ("Avatar 6 Pro: a qualidade mais alta do Avatar 6; gasta mais "
                    "créditos que o Turbo." if motor == "heygen-avatar-6" else
                    "Avatar 6 Turbo: o motor mais novo da HeyGen, na versão que "
                    "gasta menos créditos que a Pro.")
            preco = (f" Nos seus renders saiu a cerca de {medida:.0f} créditos "
                     "por minuto (medido no saldo)." if medida else
                     f" Estimativa inicial: {int(CREDITS_6_INICIAL)} créditos por "
                     "minuto, a taxa do Avatar V (a HeyGen ainda não publicou a "
                     "do Avatar 6). No primeiro render o app mede o débito no "
                     "saldo e passa a usar a taxa real.")
            resto = (" Sai sempre em 1080p, um vídeo por vez. Looks antigos "
                     "podem ser recusados." if conta else
                     " Com foto nova, a foto é animada direto, sem criar avatar. "
                     "Se a HeyGen recusar esse caminho, o app cria um avatar com "
                     "a foto na sua conta (uma vez por foto) e renderiza nele; "
                     "o custo da criação aparece medido na aba Consumo. Sai "
                     "sempre em 1080p, um vídeo por vez.")
            self.motor_hint.configure(text=qual + preco + resto,
                                      text_color=AMBER)
        else:
            self.motor_hint.configure(
                text="Avatar IV é o padrão e o mais barato. O Avatar V custa 48 "
                     "créditos por minuto; o Avatar 6 é o motor mais novo, "
                     "estimado em 48 e medido no saldo.",
                text_color=TXT_DIM)

    def _recalc(self, _e=None):
        """Recalcula custo e marcas. Chamado a cada mexida de slider, então o
        trabalho pesado (detecção de silêncio) vai para uma thread com atraso."""
        self.cuts_cache.clear()
        asp = self.aspect_group.get()
        self.fmt_hint.configure(
            text=ASPECT_HINT.get(asp, "") + (
                "  ·  o Avatar 6 sai sempre em 1080p"
                if self._motor_efetivo() in AVATAR_6 else
                "  ·  a resolução não muda o preço"))
        has_motion = bool(self.motion.get().strip())
        self._paint_motion_hint(has_motion)
        self._sync_motor()
        self._schedule_marks()

        if self.view == "voz":
            if self._voice_changer_ativo():
                dur = float(getattr(self, "vc_dur", 0.0) or 0.0) if self.vc_src else 0.0
                taxa = self._vc_taxa()
                self._linha_custo(
                    f"{fmt_time(dur)} de áudio" if dur else "",
                    f"~{max(1, math.ceil(dur / 60.0 * taxa))} créditos"
                    if (dur and taxa) else "",
                    (f"≈{taxa:.1f}".replace(".", ",") + " créditos/min (medido)")
                    if taxa else "")
                self.toast.configure(
                    text="Voice Changer: o áudio sai com a mesma duração; o custo "
                         "é medido no saldo ao terminar.", text_color=TXT_DIM)
                return
            text = self.copy_box.get("1.0", "end").strip()
            # pausas e marcações de emoção não são faladas: ficam fora da conta
            falado = texto_falado(text)
            words = len(falado.split())
            self.copy_count.configure(text=f"{words} palavras · {len(falado)} "
                                           "caracteres")
            vel = float(self.vs_speed.get())
            if self._fino_ligado():
                vel = min(1.5, vel)
            secs, origem = prever_fala(text, vel, self.cfg.get("ritmo_voz", {}),
                                       self._chave_ritmo())
            nota = {"voz": "pelo ritmo medido desta voz neste motor",
                    "geral": "pelo ritmo médio das suas gerações",
                    "padrao": "estimativa geral; acerta depois da 1ª geração"}
            self._linha_custo(f"≈{fmt_time(secs)} de fala" if words else "",
                              resto=nota[origem] if words else "")
            self.toast.configure(
                text="Turbo grátis: sem custo até 30/11/2026, com limite diário."
                if self.tts_group.get() == "Turbo grátis" else
                "Cada prévia gasta crédito; o valor e a duração reais aparecem "
                "ao terminar.", text_color=TXT_DIM)
            return
        if self.view == "inverter":
            self._linha_custo("")
            self.toast.configure(text="Inverter e desinverter rodam neste computador "
                                      "e não gastam crédito. Só o vídeo na HeyGen "
                                      "(Estúdio) gasta.", text_color=TXT_DIM)
            return
        if self.view == "vsl":
            self._linha_custo("")
            self.toast.configure(text="A troca de termos roda neste computador "
                                      "e não gasta crédito.", text_color=TXT_DIM)
            return
        if self.view == "demucs":
            self._linha_custo("")
            self.toast.configure(text="A separação roda neste computador e não "
                                      "gasta crédito.", text_color=TXT_DIM)
            return
        if self.view == "legenda":
            self._linha_custo("")
            self.toast.configure(text="A transcrição roda neste computador e não "
                                      "gasta crédito.", text_color=TXT_DIM)
            return
        if self.view == "traduzir":
            self._trad_custo()
            return
        if self.view == "limpar":
            dur = self.limpa_dur
            self._linha_custo(f"~{fmt_time(dur)} de vídeo" if dur else "",
                              f"~US$ {max(1.0, dur / 60.0) * LIMPEZA_USD_MIN:.2f}"
                              if dur else "", "")
            self.toast.configure(text="Preço da API; o débito real em créditos é "
                                      "medido no saldo ao terminar.",
                                 text_color=TXT_DIM)
            return
        if self.view != "estudio":
            self._linha_custo("")
            return

        if not self.audios:
            self._linha_custo("")
            # limpa o aviso que ficou de outra aba (Limpar fala, VSL...)
            self.toast.configure(text="Escolha o avatar e o áudio para ver o custo "
                                      "antes de gerar.", text_color=TXT_DIM)
            self.gen_btn.configure(text="GERAR VÍDEO  ")
            self.wave.set_resumo("")
            return

        # Arrastar um slider dispara dezenas de _recalc por segundo, e cada
        # worker roda ffmpeg por arquivo. Junta tudo numa atualização só, 180 ms
        # depois da última mexida, e numera para jogar fora resultado velho.
        self._custo_gen = getattr(self, "_custo_gen", 0) + 1
        gen = self._custo_gen

        def work():
            try:
                bruto = sum(FF.duration(p) for p in self.audios)
                cortado = sum(estimate_duration(p, bool(self.cut_sw.get()),
                                                int(self.s_thr.get()),
                                                int(self.s_min.get()),
                                                int(self.s_pad.get()), 1.0)
                              for p in self.audios)
                vel = float(self.s_spd.get())
                total = cortado / max(0.1, vel)
                resumo = f"áudio {fmt_time(bruto)}"
                if bool(self.cut_sw.get()) and bruto - cortado > 0.3:
                    resumo += f"  −{fmt_time(bruto - cortado)} de pausas"
                if abs(vel - 1.0) > 0.01:
                    resumo += f"  ·  {vel:.1f}x"
                resumo += f"  →  vídeo {fmt_time(total)}"
                if gen != self._custo_gen:
                    return          # outra mexida já superou esta: descarta
                self.after(0, lambda r=resumo: self.wave.set_resumo(r))
                self.after(0, lambda: self._show_cost(total, has_motion,
                                                      self._look_video()))
            except Exception:
                pass

        if getattr(self, "_custo_job", None):
            try:
                self.after_cancel(self._custo_job)
            except Exception:
                pass
        self._custo_job = self.after(
            180, lambda: (setattr(self, "_custo_job", None),
                          threading.Thread(target=work, daemon=True).start()))

    def _linha_custo(self, tempo: str, valor: str = "", resto: str = "",
                     cor=CYAN):
        """Linha de custo do rodapé. Sem valor, a moeda some junto."""
        self.cost_lbl.configure(text=tempo or "—")
        self.cost_val.configure(text=valor, text_color=cor)
        self.cost_rest.configure(text=resto)
        self.cost_extra.configure(text="")
        if valor:
            if not self.cost_coin.winfo_ismapped():
                self.cost_coin.pack(side="left", padx=(8, 2), after=self.cost_lbl)
        else:
            self.cost_coin.pack_forget()

    def _look_video(self) -> bool:
        """Avatar da conta com look de vídeo (digital twin / studio) custa mais
        que foto. Foto nova e photo avatar contam como foto."""
        return bool(self._usando_avatar_conta() and self.avatar_conta
                    and self.avatar_conta.get("tipo") not in ("", "photo_avatar"))

    def _show_cost(self, secs: float, has_motion: bool, look_video: bool = False):
        motor = self._motor_efetivo()
        medidas = self.cfg.get("taxas_medidas")
        cr = credits_for(secs, has_motion, look_video, motor, medidas)
        taxa = taxa_motor(has_motion, look_video, motor, medidas)
        have = int(self.account.get("credits", 0))
        nome = ENGINE_LABEL.get(motor, motor)
        quantos = len(self.audios)
        if motor in AVATAR_6 and not cr:
            # sem preço publicado e sem render medido ainda: não inventa número
            self._linha_custo(f"~{fmt_time(secs)} de vídeo", "a medir",
                              f"saldo {have}" if have else "", cor=AMBER)
            # o aviso do rodapé é de uma linha só: texto longo espreme os botões
            self.toast.configure(
                text=f"{nome} · {self.aspect_group.get()} · 1080p · preço não "
                     "publicado: medido no saldo ao terminar",
                text_color=AMBER)
            self.gen_btn.configure(text="GERAR VÍDEO  ")
            self.cost_extra.configure(
                text=f"{quantos} vídeos nesta leva" if quantos > 1 else "",
                text_color=TXT_DIM)
            return
        self._linha_custo(f"~{fmt_time(secs)} de vídeo", f"~{cr}",
                          f"sobram ~{max(0, have - cr)}",
                          cor=RED if (have and cr > have) else CYAN)
        if motor in AVATAR_6:
            medido = bool(self._taxa_medida(motor, has_motion))
            detalhe = (f"1080p · ≈{taxa:.0f} créditos/min "
                       + ("(medido)" if medido else "(estimativa inicial)")
                       + ("  ·  motion ativo" if has_motion else ""))
        else:
            detalhe = (f"{self.res_group.get()} · {int(taxa)} créditos/min"
                       + ("" if motor == "avatar_v" else
                          "  ·  look de vídeo" if look_video else
                          f"  ·  motion ativo ({int(CREDITS_FOTO)} + "
                          f"{int(CREDITS_MOTION)})" if has_motion else ""))
        self.toast.configure(
            text=f"{nome} · {self.aspect_group.get()} · {detalhe}",
            text_color=AMBER if (has_motion or motor != ENGINE) else TXT_DIM)
        self.gen_btn.configure(text=f"GERAR VÍDEO  ·  ~{cr}  ")
        self.cost_extra.configure(
            text=f"{quantos} vídeos nesta leva" if quantos > 1 else "",
            text_color=TXT_DIM)

    def _paint_motion_hint(self, has_motion: bool):
        motor = self._motor_efetivo()
        total = int(CREDITS_FOTO + CREDITS_MOTION)
        if motor in AVATAR_6:
            texto = ("Motion preenchido: o Avatar 6 segue o texto em foto e em "
                     "vídeo, e ele vale mais que o nível de expressão. O custo "
                     "sai medido no saldo." if has_motion else
                     "Movimento descrito em texto. O Avatar 6 segue em foto e em "
                     "vídeo; o custo sai medido no saldo.")
        elif motor == "avatar_v":
            texto = ("Motion preenchido: o Avatar V segue o texto sem mudar a "
                     "taxa de 48 créditos por minuto." if has_motion else
                     "Movimento descrito em texto. No Avatar V não muda o preço.")
        elif self._look_video():
            texto = ("O Avatar IV só segue o motion em look de foto; neste "
                     "avatar de vídeo o texto é ignorado. Use o Avatar V ou o "
                     "Avatar 6 para dirigir o movimento.")
        elif has_motion:
            texto = (f"Motion preenchido: soma {int(CREDITS_MOTION)} créditos por "
                     f"minuto à taxa normal, {total} no total (custom expressive "
                     "motion). Apague o campo para pagar o normal.")
        else:
            texto = (f"Movimento descrito em texto. Soma {int(CREDITS_MOTION)} "
                     f"créditos por minuto ao custo ({total} no total com foto)")
        alerta = has_motion and not (motor == ENGINE and self._look_video())
        self.motion_hint.configure(text=texto,
                                   text_color=AMBER if alerta else TXT_DIM)
        self.motion.configure(border_color=AMBER if alerta else BORDER)

    def _schedule_marks(self):
        """Junta várias mexidas seguidas em uma só atualização da onda."""
        if getattr(self, "_marks_job", None):
            try:
                self.after_cancel(self._marks_job)
            except Exception:
                pass
        self._marks_job = self.after(220, self._refresh_marks_async)

    def _refresh_marks_async(self):
        self._marks_job = None
        a = self._cur_audio()
        if not a or not self.wave.peaks:
            return

        def work():
            try:
                cuts = self._cuts_for(a)
                self.after(0, lambda: self.wave.set_cuts(cuts))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    # -- consumo do app -----------------------------------------------------
    def _usage_totals(self, inicio: float = 0.0, fim: float = 0.0) -> float:
        """Soma o que ESTE app gastou no período pedido."""
        fim = fim or time.time() + 60
        total = 0.0
        for reg in self.cfg.get("usage", []):
            if isinstance(reg, dict) and inicio <= reg.get("ts", 0) <= fim:
                total += float(reg.get("credits_real") or reg.get("credits", 0))
        return total

    def _registrar_uso(self, job: "Job", segundos: float, creditos: int,
                       real: float = 0.0):
        registros = self.cfg.setdefault("usage", [])
        job.uso_registrado = True
        registros.append({"ts": time.time(),
                          "engine": job.opts.get("motor", ENGINE),
                          "credits": creditos, "credits_real": round(real, 1),
                          "seconds": round(segundos, 1),
                          "titulo": f"{Path(job.photo).name} + {job.label}",
                          "video_id": job.video_id, "page": job.page_url})
        del registros[:-500]
        save_cfg(self.cfg)
        try:
            self.after(0, self._paint_usage)
        except Exception:
            pass          # janela fechando não pode perder o registro (já salvo)

    def _registrar_uso_extra(self, tipo: str, titulo: str, segundos: float,
                             estimado: float, real: float = 0.0, pagina: str = ""):
        registros = self.cfg.setdefault("usage", [])
        registros.append({"ts": time.time(), "engine": tipo,
                          "credits": int(math.ceil(estimado)),
                          "credits_real": round(real, 1),
                          "seconds": round(segundos, 1), "titulo": titulo[:80],
                          "page": pagina})
        del registros[:-500]
        save_cfg(self.cfg)
        try:
            self.after(0, self._paint_usage)
        except Exception:
            pass

    # -- vozes -------------------------------------------------------------
    def _engine_api(self) -> str:
        return ENGINE_API.get(self.tts_group.get(), "")

    def _load_voices(self, forcar: bool = False, catalogo: bool = False):
        """Carrega as vozes clonadas (sempre) e, se pedido, o catálogo público
        do motor escolhido. Cache de 5 minutos para as clonadas."""
        if not self.api:
            return
        self.voices_loading = True
        try:
            if forcar or not self.minhas_vozes or \
                    time.time() - getattr(self, "voices_ts", 0) > 300:
                vs = self.api.voices()
                self.n_vozes_api = len(vs)
                self.after(0, self._pintar_limite_vozes)
                # data local de cada clonagem: rede de segurança para quando
                # a API não devolve create_time
                locais = {str(m["id"]): float(m.get("ts", 0) or 0)
                          for m in self.cfg.get("my_voices", [])
                          if isinstance(m, dict) and m.get("id")}
                for i, v in enumerate(vs):
                    v["mine"] = True
                    v.setdefault("ordem", i)
                    if not v.get("criado"):
                        v["criado"] = locais.get(v["id"], 0.0)
                conhecidas = {v["id"] for v in vs}
                extras = [{"id": m["id"], "name": m.get("name", m["id"]), "lang": "",
                           "gender": "", "preview": "", "engine": "",
                           "mine": True, "criado": float(m.get("ts", 0) or 0),
                           "ordem": 10_000 + i}
                          for i, m in enumerate(self.cfg.get("my_voices", []))
                          # só as clonadas há pouco, que a HeyGen ainda pode não
                          # listar; as antigas que sumiram foram APAGADAS lá e
                          # ficavam aparecendo aqui para sempre
                          if m.get("id") not in conhecidas
                          and time.time() - float(m.get("ts", 0) or 0) < 1800]
                vivas = [m for m in self.cfg.get("my_voices", [])
                         if isinstance(m, dict) and (
                             m.get("id") in conhecidas
                             or time.time() - float(m.get("ts", 0) or 0) < 1800)]
                if len(vivas) != len(self.cfg.get("my_voices", [])):
                    self.cfg["my_voices"] = vivas
                    save_cfg(self.cfg)
                self.after(0, lambda ids=conhecidas | {e["id"] for e in extras}:
                           self._conferir_voz_escolhida(ids))
                self.minhas_vozes = ordenar_recentes(vs + extras)
                self.voices_ts = time.time()
            if catalogo:
                eng = self._engine_api()
                if forcar or eng not in self.catalogo:
                    pub = self.api.voices(engine=eng, limit=100, types=("public",))
                    for v in pub:
                        v["mine"] = False
                    self.catalogo[eng] = pub
        except Exception as exc:
            err = str(exc)
            self.after(0, lambda m=err: self._say(
                f"Não deu para listar as vozes: {m}", err=True))
        finally:
            self.voices_loading = False

    def _vozes_visiveis(self) -> list[dict]:
        if self.voice_fonte.get() == "Catálogo":
            return self.catalogo.get(self._engine_api(), [])
        return self.minhas_vozes

    def _checar_desenho(self):
        """Ícones e miniaturas dependem do Pillow; avisa se ele falhou."""
        teste = icon("check", 14, TXT)
        if teste is not None:
            self._say(f"D1 Avatar Creator {APP_VERSION}")
            return
        motivo = ICON_ERRO or "Pillow indisponível"
        try:
            CFG_DIR.mkdir(parents=True, exist_ok=True)
            (CFG_DIR / "diagnostico.log").write_text(
                f"falha ao desenhar icones: {motivo}\n", "utf-8")
        except Exception:
            pass
        self._say(f"Ícones desativados ({motivo[:70]}). O app funciona igual.",
                  err=True)

    def _checar_ffmpeg(self):
        """Sem ffmpeg o app continua gerando vídeo; só o preparo do áudio some."""
        if FF.disponivel():
            return
        self.ajustes_box.pack_forget()
        aviso = ctk.CTkLabel(
            self.own_box,
            text="Cortar silêncios, velocidade e a onda do áudio precisam do "
                 "ffmpeg, que não está neste computador. O vídeo é gerado "
                 "normalmente com o áudio original.",
            text_color=AMBER, justify="left", anchor="w", wraplength=600,
            font=ctk.CTkFont(size=11))
        aviso.pack(fill="x", padx=14, pady=(0, 10))
        self._say("Sem ffmpeg: o áudio vai como está. Para cortar silêncios, "
                  "instale com “brew install ffmpeg”.")

    def _toggle_voice_drawer(self):
        if self.voice_drawer.winfo_ismapped():
            self._close_voice_drawer()
            return
        if not self.api:
            self._say("Entre na sua conta HeyGen primeiro.", err=True)
            return
        # abre imediatamente; a consulta ao servidor acontece depois
        self.voice_offset = 0
        self.voice_drawer.pack(fill="x", padx=14, pady=(0, 12))
        self._reload_voices(so_se_faltar=True)

    def _close_voice_drawer(self):
        self.voice_drawer.pack_forget()

    def _reload_voices(self, so_se_faltar: bool = False):
        if not self.api:
            return
        if so_se_faltar and self._vozes_visiveis():
            self._render_voice_rows()
            return
        if self.voices_loading:
            return
        self._render_voice_rows(carregando=True)
        catalogo = self.voice_fonte.get() == "Catálogo"

        def work():
            self._load_voices(forcar=not so_se_faltar, catalogo=catalogo)
            self.after(0, self._render_voice_rows)

        threading.Thread(target=work, daemon=True).start()

    def _render_voice_rows(self, carregando: bool = False):
        for w in self.voice_rows.winfo_children():
            w.destroy()
        # os botões morrem junto com as linhas: o registro tem de recomeçar
        self.voice_play_btns = {}
        if carregando:
            ctk.CTkLabel(self.voice_rows, text="Carregando as vozes...",
                         text_color=TXT_DIM,
                         font=ctk.CTkFont(size=11)).pack(pady=14)
            self.voice_more.configure(text="")
            return
        termo = self.voice_search.get().strip().lower()
        todas = self._vozes_visiveis()
        combinam = [v for v in todas
                    if not termo or termo in
                    f"{v['name']} {v.get('lang', '')} {v.get('gender', '')}".lower()]
        LIMITE = 7
        total = len(combinam)
        # rolagem própria: em vez de uma área rolável dentro de outra (que
        # travava no macOS), a roda do mouse desloca a janela de 7 linhas
        maximo = max(0, total - LIMITE)
        self.voice_offset = max(0, min(self.voice_offset, maximo))
        inicio = self.voice_offset
        mostrados = 0
        for v in combinam[inicio:inicio + LIMITE]:
            mostrados += 1
            sel = bool(self.voice and self.voice["id"] == v["id"])
            row = ctk.CTkFrame(self.voice_rows, fg_color=GLASS_3 if sel else GLASS,
                               corner_radius=R_CTRL, border_width=1,
                               border_color=ACCENT if sel else BORDER)
            row.pack(fill="x", pady=2)
            ctk.CTkButton(row, text=("★ " if v.get("mine") else "") + v["name"],
                          anchor="w", height=28, fg_color="transparent",
                          hover_color=GLASS_3, text_color=TXT if not sel else CYAN,
                          font=ctk.CTkFont(size=12),
                          command=lambda vv=v: self._choose_voice(vv)).pack(
                side="left", fill="x", expand=True, padx=(4, 0), pady=3)
            meta = " · ".join(x for x in (v.get("lang", ""), v.get("gender", "")) if x)
            if meta:
                ctk.CTkLabel(row, text=meta, text_color=TXT_DIM,
                             font=ctk.CTkFont(size=10)).pack(side="left", padx=6)
            if v.get("preview"):
                b = ctk.CTkButton(row, text="", image=icon("play", 12, TXT_DIM),
                                  width=28, height=26, fg_color="transparent",
                                  hover_color=GLASS_3,
                                  command=lambda u=v["preview"], i=v["id"]:
                                  self._play_url(u, i))
                b.pack(side="right", padx=4)
                self.voice_play_btns[v["id"]] = b
            if v.get("mine"):
                lx = ctk.CTkButton(row, text="", image=icon("trash", 12, TXT_DIM),
                                   width=28, height=26, fg_color="transparent",
                                   hover_color=RED,
                                   command=lambda vv=v: self._excluir_voz(vv))
                lx.pack(side="right", padx=(4, 0))
                Tooltip(lx, "Excluir esta voz da sua conta HeyGen (pede "
                            "confirmação; não tem volta).")
        if not mostrados:
            if termo:
                txt = "Nada encontrado com esse termo."
            elif self.voice_fonte.get() == "Catálogo":
                txt = "O catálogo deste motor voltou vazio. Tente outro motor."
            else:
                txt = "Nenhuma voz clonada nesta conta. Use “Clonar voz”."
            ctk.CTkLabel(self.voice_rows, text=txt, text_color=TXT_DIM,
                         wraplength=430,
                         font=ctk.CTkFont(size=11)).pack(pady=12)
            self.voice_more.configure(text="")
        elif total > mostrados:
            self.voice_more.configure(
                text=f"{inicio + 1}–{inicio + mostrados} de {total} · "
                     "role aqui ou use as setas")
        else:
            self.voice_more.configure(
                text=f"{total} voz" if total == 1 else f"{total} vozes")
        pode_subir = inicio > 0
        pode_descer = inicio + mostrados < total
        self.voice_up.configure(state="normal" if pode_subir else "disabled",
                                text_color=TXT if pode_subir else OFF)
        self.voice_down.configure(state="normal" if pode_descer else "disabled",
                                  text_color=TXT if pode_descer else OFF)
        self._ligar_roda_vozes()

    def _wheel_vozes(self, evento):
        num = getattr(evento, "num", None)
        if num == 4:
            self._rolar_vozes(-1)
        elif num == 5:
            self._rolar_vozes(1)
        else:
            self._rolar_vozes(-1 if getattr(evento, "delta", 0) > 0 else 1)
        return "break"

    def _ligar_roda_vozes(self, widget=None):
        """Liga a roda do mouse na gaveta e em tudo que está dentro dela."""
        alvo = widget or self.voice_drawer
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            try:
                alvo.bind(seq, self._wheel_vozes)
            except Exception:
                pass
        for filho in alvo.winfo_children():
            self._ligar_roda_vozes(filho)

    def _buscar_voz(self):
        self.voice_offset = 0
        self._render_voice_rows()

    def _rolar_vozes(self, passos: int) -> None:
        termo = self.voice_search.get().strip().lower()
        total = len([v for v in self._vozes_visiveis()
                     if not termo or termo in
                     f"{v['name']} {v.get('lang', '')} {v.get('gender', '')}".lower()])
        novo = max(0, min(self.voice_offset + passos, max(0, total - 7)))
        if novo == self.voice_offset:
            return
        self.voice_offset = novo
        self._render_voice_rows()

    def _choose_voice(self, v: dict):
        self._set_voice(v)
        self._close_voice_drawer()

    def _amostra_path(self, url: str) -> Path:
        """Mesma URL, mesmo arquivo. Sem isso cada clique baixava um MP3 novo e
        o botão nunca reconhecia que era a mesma amostra — nunca pausava."""
        chave = hashlib.sha1(url.encode("utf-8", "ignore")).hexdigest()[:14]
        return self.tmpdir / f"amostra_{chave}.mp3"

    def _play_voice_sample(self):
        """Toca — ou pausa — a amostra da voz escolhida (catálogo da HeyGen)."""
        if not self.voice:
            self._say("Escolha uma voz primeiro.", err=True)
            return
        url = self.voice.get("preview")
        if not url:
            self._say("Esta voz não tem amostra no catálogo.", err=True)
            return
        self._play_url(url, self.voice["id"])

    def _play_file(self, path: str):
        """Toca (ou pausa) uma amostra/prévia dentro do próprio app."""
        if self.sample_player.arquivo == path and self.sample_player.ativo:
            self.sample_player.pausar()
            return
        self.sample_player.carregar(path)
        self.sample_player.tocar(0.0 if self.sample_player.posicao >=
                                 self.sample_player.duracao - 0.05
                                 else self.sample_player.posicao)

    def _play_url(self, url: str, voice_id: str = ""):
        if not url:
            return
        destino = self._amostra_path(url)
        # já está tocando esta amostra: o mesmo botão pausa
        if self.sample_player.arquivo == str(destino) and self.sample_player.ativo:
            self.sample_player.pausar()
            self._pintar_amostras()
            return
        self.sample_voice = voice_id
        if destino.exists() and destino.stat().st_size > 0:
            self._play_file(str(destino))
            self._pintar_amostras()
            return

        def work():
            try:
                download(url, str(destino))
                self.after(0, lambda: (self._play_file(str(destino)),
                                       self._pintar_amostras()))
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda m=err: self._say(f"Não deu para tocar: {m}",
                                                     err=True))

        threading.Thread(target=work, daemon=True).start()

    def _pintar_amostras(self):
        """Deixa em pausa o botão da amostra que está tocando."""
        tocando = self.sample_player.ativo
        atual = self.sample_voice if tocando else ""
        for vid, btn in list(self.voice_play_btns.items()):
            try:
                se = vid == atual
                btn.configure(image=icon("pause" if se else "play", 12,
                                         CYAN if se else TXT_DIM))
            except Exception:
                self.voice_play_btns.pop(vid, None)
        atual_sel = bool(self.voice and atual == self.voice["id"])
        self.sample_btn.configure(
            image=icon("pause" if atual_sel else "play", 13,
                       CYAN if atual_sel else TXT))

    def _set_voice(self, v: dict):
        self.voice = v
        self._marcar_previa(False)
        motor = (self.cfg.get("motor_da_voz") or {}).get(v.get("id", ""))
        if motor in TTS_MOTOR and motor != self.tts_group.get() \
                and not self._voice_changer_ativo():
            self.tts_group.set(motor)
            self._tts_engine_changed(motor)
        star = "★ " if v.get("mine") else ""
        meta = f"  ({v['lang']})" if v.get("lang") else ""
        self.voice_btn.configure(text=f"{star}{v['name']}{meta}")
        self._paint_preview_note()
        self._recalc()

    def _paint_preview_note(self):
        if not hasattr(self, "prev_note"):
            return
        ok, texto = self._motor_da_voz_ok()
        if hasattr(self, "tts_compat"):
            self.tts_compat.configure(text=texto, text_color=TXT_DIM if ok else AMBER)
        if hasattr(self, "vs_locale_hint"):
            v = self.voice or {}
            self.vs_locale_hint.configure(
                text="" if not v else
                "Esta voz aceita sotaque regional." if v.get("tem_locale") else
                "Esta voz não muda de sotaque; a escolha vale só como idioma.")
        self._hv_pintar()
        self._vc_pintar()
        if not self.voice:
            self.prev_note.configure(text="Escolha uma voz para ouvir o texto.",
                                     text_color=TXT_DIM)
        elif not ok:
            self.prev_note.configure(text="Troque o motor ou a voz para gerar.",
                                     text_color=AMBER)
        elif self._fino_ligado():
            self.prev_note.configure(
                text=f"Prévia com ajuste fino pelo {self.tts_group.get()}: uns 20 "
                     "segundos, e gasta crédito.", text_color=TXT_DIM)
        elif self.tts_group.get() == "Turbo grátis":
            self.prev_note.configure(
                text="A prévia sai pelo Turbo grátis e não gasta crédito (até "
                     "30/11/2026).", text_color=TXT_DIM)
        else:
            self.prev_note.configure(
                text=f"A prévia sai pelo motor {self.tts_group.get()} e gasta "
                     "crédito.", text_color=TXT_DIM)

    def _conferir_voz_escolhida(self, ids: set):
        """Depois de recarregar: atualiza a voz escolhida com o que a HeyGen diz
        dela hoje, ou tira a escolha se a voz foi apagada."""
        v = self.voice
        if not v or not v.get("mine"):
            return
        if v["id"] not in ids:
            self.voice = None
            self.voice_btn.configure(text="Escolher voz")
            self._marcar_previa(False)
            self._paint_preview_note()
            self._say(f"A voz “{v.get('name', '')}” não existe mais na HeyGen; "
                      "escolha outra.", err=True)
            return
        nova = next((x for x in self.minhas_vozes if x["id"] == v["id"]), None)
        if nova and nova is not v:
            self.voice = nova
            self._paint_preview_note()

    def _pintar_limite_vozes(self):
        if not hasattr(self, "vozes_lim_lbl"):
            return
        n = self.n_vozes_api
        if n is None:
            self.vozes_lim_lbl.configure(text="")
            return
        try:
            lim = int(self.cfg.get("limite_vozes") or 0)
        except (TypeError, ValueError):
            lim = 0
        if lim <= 0:
            self.vozes_lim_lbl.configure(
                text=f"{n} vozes clonadas na sua conta. Informe o limite do plano "
                     "para ver quantas faltam.", text_color=TXT_DIM)
            return
        falta = max(0, lim - n)
        self.vozes_lim_lbl.configure(
            text=(f"{n} de {lim} vozes clonadas · faltam {falta} para o limite do "
                  "plano." if falta else
                  f"{n} de {lim} vozes: limite do plano atingido. Apague vozes que "
                  "não usa no site da HeyGen para clonar outra."),
            text_color=RED if falta == 0 else AMBER if falta <= 3 else GREEN)

    def _informar_limite_vozes(self):
        atual = self.cfg.get("limite_vozes") or ""
        d = ctk.CTkInputDialog(title="Limite de vozes",
                               text="Quantas vozes clonadas o seu plano permite? "
                                    "O número aparece no site da HeyGen, em Vozes."
                                    + (f" Atual: {atual}." if atual else ""))
        valor = (d.get_input() or "").strip()
        if not valor:
            return
        try:
            n = int(valor)
            if n < 0:
                raise ValueError
        except ValueError:
            self._say("Digite só o número de vozes, por exemplo 100.", err=True)
            return
        self.cfg["limite_vozes"] = n
        save_cfg(self.cfg)
        self._pintar_limite_vozes()

    def _clone_voice(self):
        """Escolhe a amostra e abre a janelinha pedindo o nome da voz."""
        if not self.api:
            self._say("Entre na sua conta HeyGen primeiro.", err=True)
            return
        caminho = filedialog.askopenfilename(
            title="Amostra da voz (60 a 90 segundos, fala limpa)",
            filetypes=[("Áudio", " ".join(f"*{e}" for e in AUD_EXT))])
        if not caminho:
            return
        self._clone_file = caminho
        self._pedir_nome_voz(caminho)

    def _pedir_nome_voz(self, caminho: str):
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title("Clonar voz")
        win.transient(self)
        win.resizable(False, False)
        try:
            x = self.winfo_rootx() + (self.winfo_width() - 500) // 2
            y = self.winfo_rooty() + (self.winfo_height() - 430) // 3
            win.geometry(f"500x430+{max(0, x)}+{max(0, y)}")
        except Exception:
            win.geometry("500x430")
        win.after(60, lambda: (win.lift(), win.focus_force()))

        IconLabel(win, "mic", "Clonar voz", size=18, fsize=15).pack(pady=(18, 2))
        ctk.CTkLabel(win, text=f"Amostra: {Path(caminho).name}", text_color=TXT_DIM,
                     font=ctk.CTkFont(size=11)).pack()
        ent = ctk.CTkEntry(win, width=420, height=36, fg_color=GLASS_2,
                           border_color=BORDER, text_color=TXT,
                           placeholder_text="Nome da voz. Ex.: Voz principal VSL")
        ent.insert(0, Path(caminho).stem[:40])
        ent.pack(pady=(14, 10))
        ent.focus()

        caixa = ctk.CTkFrame(win, fg_color=GLASS, corner_radius=R_PNL,
                             border_width=1, border_color=BORDER)
        caixa.pack(fill="x", padx=40)
        frow = ctk.CTkFrame(caixa, fg_color="transparent")
        frow.pack(fill="x", padx=12, pady=(10, 2))
        ctk.CTkLabel(frow, text="Fidelidade", width=82, anchor="w",
                     text_color=TXT_DIM,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(side="left")
        nivel = ChipGroup(frow, list(CLONE_NIVEIS),
                          self.cfg.get("clone_nivel") if
                          self.cfg.get("clone_nivel") in CLONE_NIVEIS
                          else "Muito alta", lambda _v: None)
        nivel.pack(side="left")
        ctk.CTkLabel(caixa, text="Quanto a voz nova segue a gravação. Mais alta: "
                                 "mais parecida, mas copia também ruído e defeitos "
                                 "da amostra. Mais baixa: mais limpa e genérica.",
                     text_color=TXT_DIM, wraplength=390, justify="left",
                     font=ctk.CTkFont(size=10)).pack(anchor="w", padx=12)
        ruido = ctk.CTkSwitch(caixa, text="  Remover ruído de fundo da amostra",
                              progress_color=ACCENT, fg_color=GLASS_3,
                              text_color=TXT, font=ctk.CTkFont(size=12))
        ruido.pack(anchor="w", padx=12, pady=(10, 4))
        if self.cfg.get("clone_ruido", True):
            ruido.select()
        comparar = ctk.CTkSwitch(caixa, text="  Criar 3 versões para comparar",
                                 progress_color=ACCENT, fg_color=GLASS_3,
                                 text_color=TXT, font=ctk.CTkFont(size=12),
                                 command=lambda: nivel.set_enabled(
                                     not comparar.get()))
        comparar.pack(anchor="w", padx=12, pady=(4, 2))
        ctk.CTkLabel(caixa, text="Cria a voz nas fidelidades Alta, Muito alta e "
                                 "Máxima, toca a amostra de cada uma e você fica "
                                 "com a que preferir; as outras são apagadas. "
                                 "Precisa de 3 vagas de voz livres por alguns "
                                 "minutos.",
                     text_color=TXT_DIM, wraplength=390, justify="left",
                     font=ctk.CTkFont(size=10)).pack(anchor="w", padx=12,
                                                     pady=(0, 10))
        aviso = ctk.CTkLabel(win, text="", text_color=RED,
                             font=ctk.CTkFont(size=11))
        aviso.pack()
        linha = ctk.CTkFrame(win, fg_color="transparent")
        linha.pack(pady=4)

        def confirmar():
            nome = ent.get().strip()
            if len(nome) < 2:
                aviso.configure(text="Escreva um nome com pelo menos 2 letras.")
                return
            self.cfg.update({"clone_nivel": nivel.get(),
                             "clone_ruido": bool(ruido.get())})
            save_cfg(self.cfg)
            varios = bool(comparar.get())
            sem_ruido = bool(ruido.get())
            escolhido = nivel.get()
            win.destroy()
            self._confirm_clone(nome, CLONE_COMPARAR if varios else (escolhido,),
                                sem_ruido)

        ctk.CTkButton(linha, text="Cancelar", height=34, width=120,
                      fg_color=GLASS_2, hover_color=GLASS_3, text_color=TXT,
                      command=win.destroy).pack(side="left", padx=6)
        ctk.CTkButton(linha, text="Clonar voz", height=34, width=150,
                      fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=INK,
                      font=ctk.CTkFont(size=13, weight="bold"),
                      command=confirmar).pack(side="left", padx=6)
        ent.bind("<Return>", lambda e: confirmar())
        win.bind("<Escape>", lambda e: win.destroy())

    def _confirm_clone(self, nome: str = "", niveis: tuple = ("Muito alta",),
                       sem_ruido: bool = True):
        caminho = getattr(self, "_clone_file", "")
        if not caminho or not self.api:
            return
        nome = (nome or "").strip() or \
            f"Voz clonada {len(self.cfg.get('my_voices', [])) + 1}"
        varios = len(niveis) > 1
        api = self.api
        self._say(f"Clonando “{nome}”. Isso pode levar alguns minutos...")

        def work():
            versoes = []
            try:
                envio = caminho
                if Path(caminho).suffix.lower() not in AUDIO_UPLOAD_OK:
                    self.after(0, lambda: self._say(
                        "Convertendo a amostra para MP3 (a HeyGen não aceita "
                        f"{Path(caminho).suffix.upper().lstrip('.')})..."))
                    envio = audio_para_upload(caminho, self.tmpdir)
                self.after(0, lambda: self._say(f"Enviando a amostra de “{nome}”..."))
                asset = api.upload(envio)
                erro_versao = ""
                for i, rot in enumerate(niveis, 1):
                    rotulo = f"{nome} ({rot.lower()})" if varios else nome
                    etapa = (f"Clonando a versão {i} de {len(niveis)} ({rot})"
                             if varios else f"Clonando “{nome}”")
                    try:
                        vid = api.clone_voice(asset, rotulo,
                                              similarity=CLONE_NIVEIS[rot],
                                              sem_ruido=sem_ruido)
                        info = self._esperar_voz(api, vid, etapa)
                        versoes.append({"id": vid, "name": rotulo, "nivel": rot,
                                        "preview": info.get("preview", "")})
                    except Exception as exc:
                        erro_versao = str(exc)
                        if not versoes or not varios:
                            raise
                        break            # fica com as versões que deram certo
                if len(versoes) == 1:
                    self._adotar_voz_clonada(versoes[0])
                    return
                self._load_voices(forcar=True)
                self.after(0, lambda: self._escolher_versao(
                    nome, versoes, self._erro_de_vaga(erro_versao)
                    if erro_versao else ""))
            except Exception as exc:
                err = self._erro_de_vaga(str(exc))
                self.after(0, lambda m=err: self._say(f"Erro ao clonar a voz: {m}",
                                                     err=True))

        threading.Thread(target=work, daemon=True).start()

    def _adotar_voz_clonada(self, versao: dict):
        """Guarda a voz nova, escolhe ela e deixa no motor padrão dos clones.
        Pode ser chamada de qualquer thread."""
        vid, nome = versao["id"], versao["name"]
        self.cfg.setdefault("my_voices", []).append(
            {"id": vid, "name": nome, "ts": time.time()})
        self.cfg.setdefault("motor_da_voz", {})[vid] = MOTOR_APOS_CLONAR
        save_cfg(self.cfg)
        self._load_voices(forcar=True)
        self.after(0, lambda: (
            self._set_voice({"id": vid, "name": nome, "lang": "", "gender": "",
                             "preview": versao.get("preview", ""), "engine": "",
                             "modo": "instant", "mine": True}),
            self._render_voice_rows(),
            self._say(f"Voz “{nome}” pronta, no motor {MOTOR_APOS_CLONAR}. "
                      "Dá para trocar o motor no topo da tela.")))

    def _escolher_versao(self, nome: str, versoes: list, aviso: str = ""):
        """Depois de clonar em várias fidelidades: ouvir cada uma e ficar com
        a preferida. As outras são apagadas da conta."""
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title("Escolher a versão da voz")
        win.transient(self)
        win.resizable(False, False)
        alto = 190 + 52 * len(versoes) + (30 if aviso else 0)
        try:
            x = self.winfo_rootx() + (self.winfo_width() - 500) // 2
            y = self.winfo_rooty() + (self.winfo_height() - alto) // 3
            win.geometry(f"500x{alto}+{max(0, x)}+{max(0, y)}")
        except Exception:
            win.geometry(f"500x{alto}")
        win.after(60, lambda: (win.lift(), win.focus_force()))
        IconLabel(win, "mic", f"Versões de “{nome[:30]}”", size=18,
                  fsize=15).pack(pady=(18, 2))
        ctk.CTkLabel(win, text="Ouça cada uma e fique com a que soar melhor. As "
                               "outras são apagadas da sua conta.",
                     text_color=TXT_DIM, font=ctk.CTkFont(size=11)).pack()
        if aviso:
            ctk.CTkLabel(win, text=f"Nem todas saíram: {aviso[:90]}",
                         text_color=AMBER, wraplength=440,
                         font=ctk.CTkFont(size=10)).pack(pady=(4, 0))
        corpo = ctk.CTkFrame(win, fg_color="transparent")
        corpo.pack(fill="x", padx=30, pady=(12, 4))

        def ficar(escolhida: dict):
            win.destroy()
            self.sample_player.pausar()
            outras = [v for v in versoes if v["id"] != escolhida["id"]]
            api = self.api

            def work():
                falhas = 0
                for v in outras:
                    try:
                        api.delete_voice(v["id"])
                    except Exception:
                        falhas += 1
                self._adotar_voz_clonada(escolhida)
                if falhas:
                    self.after(600, lambda: self._say(
                        f"Fiquei com “{escolhida['name']}”, mas {falhas} "
                        "versão(ões) não foram apagadas: apague na lista de "
                        "vozes (ícone de lixeira).", err=True))

            threading.Thread(target=work, daemon=True).start()

        for v in versoes:
            row = ctk.CTkFrame(corpo, fg_color=GLASS, corner_radius=R_CTRL,
                               border_width=1, border_color=BORDER)
            row.pack(fill="x", pady=3)
            ctk.CTkLabel(row, text=f"Fidelidade {v['nivel'].lower()}",
                         text_color=TXT, anchor="w",
                         font=ctk.CTkFont(size=12, weight="bold")).pack(
                side="left", padx=12, pady=10)
            ctk.CTkButton(row, text="Ficar com esta", height=28, width=120,
                          fg_color=ACCENT, hover_color=ACCENT_HOVER,
                          text_color=INK, font=ctk.CTkFont(size=12, weight="bold"),
                          command=lambda vv=v: ficar(vv)).pack(side="right",
                                                               padx=(4, 10))
            b = ctk.CTkButton(row, text="  Ouvir", image=icon("play", 12, TXT),
                              compound="left", height=28, width=90,
                              fg_color=GLASS_3, hover_color=BORDER, text_color=TXT,
                              state="normal" if v.get("preview") else "disabled",
                              command=lambda vv=v: self._play_url(vv["preview"],
                                                                  vv["id"]))
            b.pack(side="right", padx=4)

        def manter_todas():
            win.destroy()
            for v in versoes:
                self.cfg.setdefault("my_voices", []).append(
                    {"id": v["id"], "name": v["name"], "ts": time.time()})
                self.cfg.setdefault("motor_da_voz", {})[v["id"]] = MOTOR_APOS_CLONAR
            save_cfg(self.cfg)
            self._render_voice_rows()
            self._say(f"As {len(versoes)} versões ficaram na sua lista de vozes.")

        ctk.CTkButton(win, text="Manter todas", height=30, width=140,
                      fg_color=GLASS_2, hover_color=GLASS_3, text_color=TXT_DIM,
                      font=ctk.CTkFont(size=11),
                      command=manter_todas).pack(pady=(8, 0))
        win.protocol("WM_DELETE_WINDOW", manter_todas)

    def _excluir_voz(self, v: dict):
        """Apaga uma voz da conta HeyGen (não tem volta)."""
        if not self.api or not v.get("mine"):
            return
        if not hasattr(self.api, "delete_voice"):
            self._say("Excluir voz não está disponível nesta conexão.", err=True)
            return
        if not messagebox.askyesno(
                APP_NAME, f"Excluir a voz “{v.get('name', '')}” da sua conta "
                          "HeyGen?\n\nIsso não pode ser desfeito: a voz some "
                          "daqui e do site, e os projetos que usam essa voz "
                          "deixam de poder gerar com ela.", icon="warning",
                default="no"):
            return
        api, vid = self.api, v["id"]
        self._say(f"Excluindo “{v.get('name', '')}”...")

        def work():
            try:
                api.delete_voice(vid)
            except Exception as exc:
                err = erro_amigavel(str(exc))
                self.after(0, lambda m=err: self._say(
                    f"Não deu para excluir a voz: {m}", err=True))
                return
            self.cfg["my_voices"] = [m for m in self.cfg.get("my_voices", [])
                                     if m.get("id") != vid]
            self.cfg.get("motor_da_voz", {}).pop(vid, None)
            save_cfg(self.cfg)
            self.minhas_vozes = [x for x in self.minhas_vozes if x["id"] != vid]
            self.n_vozes_api = len(self.minhas_vozes)

            def fim():
                if self.voice and self.voice.get("id") == vid:
                    self.voice = None
                    self.voice_btn.configure(text="Escolher voz")
                    self._marcar_previa(False)
                    self._paint_preview_note()
                self._pintar_limite_vozes()
                self._render_voice_rows()
                self._say(f"Voz “{v.get('name', '')}” excluída da conta.")
            self.after(0, fim)

        threading.Thread(target=work, daemon=True).start()

    def _marcar_previa(self, pronta: bool):
        """Cinza = ainda não há prévia. Azul = prévia pronta, clique para ouvir."""
        self.previa_pronta = pronta
        if pronta:
            self.tts_prev_btn.configure(
                text="  Ouvir prévia", image=icon("play", 15, INK),
                fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=INK)
            self.save_audio_btn.configure(state="normal")
            self.use_audio_btn.configure(state="normal", fg_color=GREEN,
                                         hover_color=GREEN_HOVER,
                                         text_color=INK)
        else:
            self.tts_prev_btn.configure(
                text="  Ouvir prévia", image=icon("play", 15, TXT_DIM),
                fg_color=GLASS_3, hover_color=BORDER, text_color=TXT_DIM)
            self.save_audio_btn.configure(state="disabled")
            self.use_audio_btn.configure(state="disabled", fg_color=GLASS_3,
                                         hover_color=BORDER, text_color=TXT_DIM)

    def _tocar_previa(self):
        caminho = getattr(self, "ultimo_audio", "")
        if caminho and os.path.exists(caminho):
            self._play_file(caminho)
        else:
            self._say("Gere a prévia primeiro.", err=True)

    def _usar_audio_gerado(self):
        """Manda a voz gerada para a lista do Estúdio e troca de aba."""
        origem = getattr(self, "ultimo_audio", "")
        if not origem or not os.path.exists(origem):
            self._say("Gere a voz primeiro.", err=True)
            return
        nome = f"voz_{time.strftime('%H%M%S')}.mp3"
        destino = self.tmpdir / nome
        try:
            if os.path.abspath(origem) != os.path.abspath(str(destino)):
                shutil.copyfile(origem, destino)
        except Exception:
            destino = Path(origem)
        self._levar_ao_estudio(str(destino))

    def _levar_ao_estudio(self, caminho: str):
        self._show_view("estudio")
        self._set_audios(list(self.audios) + [caminho])
        self.sel_audio = len(self.audios) - 1
        self._render_audio_list()
        self._load_wave()
        self._say(f"“{Path(caminho).name}” entrou na lista de áudios. Escolha o "
                  "avatar e gere o vídeo.")

    def _salvar_audio_gerado(self):
        """Salva no disco o último áudio que a voz gerou."""
        origem = getattr(self, "ultimo_audio", "")
        if not origem or not os.path.exists(origem):
            self._say("Gere a prévia antes de baixar.", err=True)
            return
        nome = f"voz_{time.strftime('%Y-%m-%d_%H%M%S')}.mp3"
        destino = filedialog.asksaveasfilename(
            title="Salvar o áudio gerado", defaultextension=".mp3",
            initialfile=nome, initialdir=self.outdir,
            filetypes=[("MP3", "*.mp3")])
        if not destino:
            return
        try:
            shutil.copyfile(origem, destino)
            self._say(f"Áudio salvo em {Path(destino).name}.")
            open_in_finder(str(Path(destino).parent))
        except Exception as exc:
            self._say(f"Não deu para salvar: {exc}", err=True)

    def _gen_voice_preview(self):
        # já existe prévia: o clique toca — e, se estiver tocando, pausa
        if getattr(self, "previa_pronta", False):
            self._tocar_previa()
            return
        if not self.api or not self.voice:
            self._say("Entre na conta e escolha uma voz.", err=True)
            return
        text = self.copy_box.get("1.0", "end").strip()
        if len(text) < 3:
            self._say("Escreva o texto que a voz vai falar.", err=True)
            return
        ok, motivo = self._motor_da_voz_ok()
        if not ok:
            self._say(motivo, err=True)
            return
        rotulo = self.tts_group.get()
        engine, model = TTS_MOTOR.get(rotulo, ("", ""))
        escolha = TTS_LOCALES.get(self.vs_locale.get(), "")
        voz = dict(self.voice)
        velocidade = float(self.vs_speed.get())
        api = self.api
        fino = self._fino_ligado()
        ajustes = {"engine": engine, "model": model, "locale": escolha,
                   "speed": velocidade, "pitch": self.vs_pitch.get(),
                   "volume": self.vs_volume.get(), "stability": self.vs_estab.get(),
                   "similarity": self.vs_simil.get(), "style": self.vs_estilo.get(),
                   "boost": bool(self.vs_boost.get())}
        self._say(f"Gerando a prévia com {rotulo}"
                  + (" e ajuste fino (uns 20 segundos)..." if fino else "..."))

        def work():
            try:
                saldo_antes = self._saldo_agora()
                if fino:
                    caminho, dur = self._fala_fina(
                        api, voz["id"], text, ajustes,
                        avisar=lambda m: self.after(0, lambda: self._say(m)))
                    self.ultimo_audio = caminho
                    self._aprender_ritmo(voz, rotulo, text, dur,
                                         min(1.5, velocidade))
                    real = self._custo_medido(saldo_antes)
                    self._registrar_uso_extra("voz", f"{voz.get('name', 'voz')} · "
                                              f"{rotulo} · ajuste fino", dur, 1, real)
                    custo = (f" · {int(round(real))} crédito(s), medido no saldo"
                             if real else "")
                    msg = (f"Voz pronta com {rotulo} e ajuste fino{custo}. Clique em "
                           "“Usar no Estúdio” para gerar o vídeo com ela.")
                    self.after(0, lambda: (self._marcar_previa(True),
                                           self._tocar_previa(), self._say(msg)))
                    threading.Thread(target=self._refresh_credits,
                                     daemon=True).start()
                    return
                hv = engine == "heygen_voice"
                r = api.speech(voz["id"], text, speed=velocidade, engine=engine,
                               model=model, locale=escolha,
                               opcoes=self._hv_opcoes(voz) if hv else None)
                marca = int(time.time())
                bruto = self.tmpdir / f"voz_{marca}.bruto"
                dest = self.tmpdir / f"voz_{marca}.mp3"
                download(r["url"], str(bruto))
                # o HeyGen Voice devolve WAV e só acelera voz profissional:
                # aqui vira MP3 e, na voz instantânea, ganha a velocidade pedida
                vel_local = velocidade if (hv and voz.get("modo") != "professional") \
                    else 1.0
                finalizar_mp3(str(bruto), str(dest), vel_local)
                try:
                    bruto.unlink()
                except OSError:
                    pass
                self.ultimo_audio = str(dest)
                dur_real = (FF.duration(str(dest)) if FF.disponivel() else 0.0) \
                    or r["duration"]
                self._aprender_ritmo(voz, rotulo, text, dur_real, velocidade)
                if voz.get("mine"):
                    self.cfg.setdefault("motor_da_voz", {})[voz["id"]] = rotulo
                real = self._custo_medido(saldo_antes)
                self._registrar_uso_extra("voz", f"{voz.get('name', 'voz')} · "
                                          f"{rotulo}", dur_real, 1, real)
                usado = MOTOR_NOME.get(r["engine"], r["engine"])
                # se a HeyGen falou por outro motor, a tela avisa em vez de fingir
                trocou = bool(engine and r["engine"] and
                              not r["engine"].startswith(engine))
                custo = (f" · {int(round(real))} crédito(s), medido no saldo"
                         if real else "")
                custo += f" · {fmt_time(dur_real)} de áudio"
                msg = (f"Atenção: pedi {rotulo}, mas a HeyGen falou pelo motor "
                       f"{usado}.{custo}" if trocou else
                       f"Voz pronta com {rotulo}"
                       + (f" (motor {usado})" if usado else "") + f"{custo}. "
                       "Clique em “Usar no Estúdio” para gerar o vídeo com ela.")
                self.after(0, lambda: (
                    self._marcar_previa(True),
                    self._tocar_previa(),
                    self._say(msg, err=trocou)))
                threading.Thread(target=self._refresh_credits, daemon=True).start()
            except Exception as exc:
                err = erro_amigavel(str(exc))
                self.after(0, lambda m=err: self._say(f"Erro ao gerar a voz: {m}",
                                                     err=True))

        threading.Thread(target=work, daemon=True).start()

    # -- fila --------------------------------------------------------------
    def _enqueue(self, start: bool = True):
        if not self.api:
            messagebox.showwarning(APP_NAME, "Entre na sua conta HeyGen primeiro.")
            return
        if self._usando_avatar_conta():
            if not self.avatar_conta:
                self._say("Escolha um avatar da sua conta.", err=True)
                return
        elif not self.photo:
            self._say("Escolha a foto do avatar.", err=True)
            return
        if not self.audios:
            messagebox.showwarning(APP_NAME, "Escolha pelo menos um arquivo de áudio.")
            return

        opts = {
            "cut": bool(self.cut_sw.get()), "thr": int(self.s_thr.get()),
            "min": int(self.s_min.get()), "pad": int(self.s_pad.get()),
            "speed": float(self.s_spd.get()), "aspect": self.aspect_group.get(),
            "resolution": self.res_group.get(),
            "expressiveness": EXPR_VALUE[self.expr_group.get()],
            "motion": self.motion.get().strip(),
            "look_video": self._look_video(),
            "motor": self._motor_efetivo(),
            "fit": FIT_LABEL.get(self.fit_group.get(), ""),
            "legenda": {LEGENDA_LABEL[1]: "srt", LEGENDA_LABEL[2]: "embutida"}.get(
                self.legenda_group.get(), ""),
        }
        self.cfg.update({
            "cut_silence": opts["cut"], "threshold_db": opts["thr"],
            "min_silence_ms": opts["min"], "padding_ms": opts["pad"],
            "speed": opts["speed"], "aspect": opts["aspect"],
            "resolution": opts["resolution"],
            "expressiveness": opts["expressiveness"], "motion": opts["motion"],
            "fit": self.fit_group.get(), "legenda": self.legenda_group.get()})
        save_cfg(self.cfg)
        try:
            self.outdir = pasta_valida(self.outdir)
            self.cfg["outdir"] = self.outdir
            save_cfg(self.cfg)
            self.out_lbl.configure(text=caminho_curto(self.outdir))
        except RuntimeError as exc:
            self._say(str(exc), err=True)
            return

        conta = self._usando_avatar_conta()
        pronto = self.avatar_conta["id"] if conta else ""
        rotulo_foto = self.avatar_conta["nome"] if conta else self.photo

        # Dedupe: o mesmo pedido (áudio, foto/avatar e opções) não entra de
        # novo enquanto o anterior está vivo. Isso pega o duplo clique em
        # GERAR e o "Adicionar à fila" repetido. Job parado (sem resposta ou
        # download pendente) também conta: o vídeo dele já foi cobrado.
        try:
            id_foto = pronto or hash_arquivo(self.photo)
        except OSError:
            self._say("Não achei o arquivo da foto.", err=True)
            return
        vivas = {j.chave for j in self.jobs
                 if j.chave and not (j.done or j.failed or j.cancelled)}
        new: list[Job] = []
        repetidos = 0
        for a in self.audios:
            try:
                chave = chave_render(a, id_foto, opts)
            except OSError:
                self._say(f"Não achei o áudio {Path(a).name}.", err=True)
                continue
            if chave in vivas:
                repetidos += 1
                continue
            vivas.add(chave)          # o mesmo áudio duas vezes na lista
            self.job_n += 1
            new.append(Job(n=self.job_n, photo=rotulo_foto, audio=a,
                           opts=dict(opts), avatar_pronto=pronto,
                           label=Path(a).name, chave=chave))
        if not new:
            if repetidos:
                self._say("Esse pedido já está na fila: nada foi enviado de novo.",
                          err=True)
            return
        for j in new:
            self.jobs.append(j)
            self._add_job_row(j)
        if self._lote_elegivel(new):
            # entram juntos: uma chamada dispara todos os renders em paralelo
            for j in new:
                j.status = f"Na fila (lote de {len(new)})..."
            self.q.put(list(new))
        else:
            for j in new:
                self.q.put(j)
        self.q_empty.pack_forget()
        self.after(40, self._ajustar_rolagem)
        self._say(f"Job {', '.join('#' + str(j.n) for j in new)} na fila.")
        if start:
            self._show_view("fila")

    def _ajustar_rolagem(self):
        """Recalcula a área rolável e volta ao topo.

        Sem isso a região de rolagem guardava a altura da aba anterior e a
        página abria no meio, com um vão em branco por cima do conteúdo.
        """
        try:
            self.stage.update_idletasks()
            canvas = self.stage._parent_canvas
            caixa = canvas.bbox("all")
            if caixa:
                canvas.configure(scrollregion=caixa)
            canvas.yview_moveto(0.0)
        except Exception:
            pass

    def _ajustar_rolagem_suave(self):
        """Mesma coisa, sem voltar ao topo (para quando algo cresce na tela)."""
        try:
            self.stage.update_idletasks()
            canvas = self.stage._parent_canvas
            caixa = canvas.bbox("all")
            if caixa:
                canvas.configure(scrollregion=caixa)
        except Exception:
            pass

    def _reempacotar_fila(self):
        for j in self.jobs:
            if j.row:
                linha = j.row[0]
                try:
                    linha.pack_forget()
                    linha.pack(fill="x", pady=4)
                except Exception:
                    pass
        self.q_frame.update_idletasks()
        self._ajustar_rolagem()

    def _add_job_row(self, job: Job):
        row = self._card(self.q_frame)
        row.pack(fill="x", pady=4)
        inner = ctk.CTkFrame(row, fg_color="transparent")
        inner.pack(fill="x", padx=12, pady=10)

        # miniatura da foto usada
        thumb = ctk.CTkLabel(inner, text="", width=54, height=54,
                             fg_color=GLASS_3, corner_radius=R_CTRL)
        thumb.pack(side="left", padx=(0, 10))
        try:
            if not os.path.exists(job.photo):
                raise FileNotFoundError
            from PIL import Image
            img = Image.open(job.photo)
            w, h = img.size
            k = 50 / max(w, h)
            mini = img.resize((max(1, int(w * k)), max(1, int(h * k))))
            job.thumb_img = photo_from_pil(mini)
            thumb.configure(image=job.thumb_img)
        except Exception:
            thumb.configure(image=icon("user", 22, TXT_DIM))

        col = ctk.CTkFrame(inner, fg_color="transparent")
        col.pack(side="left", fill="x", expand=True)

        linha1 = ctk.CTkFrame(col, fg_color="transparent")
        linha1.pack(fill="x", anchor="w")
        ctk.CTkLabel(linha1, text=f"#{job.n}", text_color=CYAN, width=26,
                     font=ctk.CTkFont(size=12, weight="bold")).pack(side="left")
        ctk.CTkLabel(linha1, text=Path(job.photo).name, text_color=TXT,
                     font=ctk.CTkFont(size=13, weight="bold")).pack(side="left")
        ctk.CTkLabel(linha1, text="  +  ", text_color=TXT_DIM,
                     font=ctk.CTkFont(size=12)).pack(side="left")
        ic_lbl(linha1, "speaker", 13, CYAN, pad=(0, 4))
        ctk.CTkLabel(linha1, text=job.label, text_color=TXT,
                     font=ctk.CTkFont(size=13, weight="bold")).pack(side="left")

        motor_job = job.opts.get("motor", ENGINE)
        ctk.CTkLabel(col, text=f"{ENGINE_LABEL.get(motor_job, motor_job)}  ·  "
                               f"{job.opts['aspect']}  ·  "
                               + ("1080p" if motor_job in AVATAR_6
                                  else job.opts['resolution']),
                     text_color=TXT_DIM, anchor="w",
                     font=ctk.CTkFont(size=11)).pack(fill="x", pady=(1, 3))

        st_row = ctk.CTkFrame(col, fg_color="transparent")
        st_row.pack(fill="x", anchor="w")
        ic = ctk.CTkLabel(st_row, text="", image=icon("loader", 14, TXT_DIM),
                          width=22, height=22)
        ic.pack(side="left", padx=(0, 5))
        st = ctk.CTkLabel(st_row, text="Na fila", text_color=TXT_DIM, anchor="w",
                          justify="left", wraplength=430,
                          font=ctk.CTkFont(size=11))
        st.pack(side="left")
        job.pct_lbl = ctk.CTkLabel(st_row, text="", text_color=CYAN,
                                   font=ctk.CTkFont(size=11, weight="bold"))
        job.pct_lbl.pack(side="right", padx=6)
        job.bar = ctk.CTkProgressBar(col, height=5, corner_radius=3,
                                     fg_color=GLASS_3, progress_color=ACCENT)
        job.bar.set(0)
        job.bar.pack(fill="x", pady=(5, 0))

        lado = ctk.CTkFrame(inner, fg_color="transparent", width=124)
        lado.pack(side="right", padx=(8, 0))
        job.web_btn = ctk.CTkButton(
            lado, text=" HeyGen", image=icon("globe", 12, TXT),
            compound="left", width=118, height=25, fg_color=GLASS_2,
            hover_color=GLASS_3, text_color=TXT, font=ctk.CTkFont(size=11),
            command=lambda: job.page_url and webbrowser.open(job.page_url))
        btn = ctk.CTkButton(lado, text=" Abrir pasta", image=icon("folder", 12, TXT),
                            compound="left", width=118, height=25, fg_color=GLASS_2,
                            hover_color=GLASS_3, text_color=TXT,
                            font=ctk.CTkFont(size=11),
                            command=lambda: self._abrir_pasta_do_job(job))
        job.cancel_btn = ctk.CTkButton(
            lado, text=" Cancelar", image=icon("x", 11, TXT_DIM), compound="left",
            width=118, height=25, fg_color=GLASS_2, hover_color=RED,
            text_color=TXT_DIM, font=ctk.CTkFont(size=11),
            command=lambda: self._cancelar(job))
        job.cancel_btn.pack(pady=(0, 3))
        # vídeo feito com a foto em negativo (aba Inverter): quando fica pronto
        # ganha o botão que devolve as cores normais
        if Path(str(job.photo)).stem.lower().endswith("_invertida"):
            job.inv_btn = ctk.CTkButton(
                lado, text=" Desinverter", image=icon("refresh", 12, INK),
                compound="left", width=118, height=25, fg_color=ACCENT,
                hover_color=ACCENT_HOVER, text_color=INK,
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda: self._inv_desinverter_job(job))
        job.row = (row, st, btn, ic)

    def _tick(self):
        # Duas contas na aba, porque "pendente" virou duas coisas:
        #   andando = esperando a vez, enviando, renderizando ou baixando
        #   parados = já cobrados, mas parados aqui (sem resposta da HeyGen,
        #             download que não chegou ou logout): pedem atenção, não
        #             clique em Gerar
        # FILA (2) · FILA (2 · 1!) · FILA (1!)
        # cancelado (logout ou Cancelar antes do envio) não anda mais; se o
        # envio terminou depois e ele virou parado, conta como parado
        andando = sum(1 for j in self.jobs
                      if not (j.done or j.failed or j.parado or j.cancelled))
        parados = sum(1 for j in self.jobs
                      if j.parado and not j.done and not j.failed)
        b, ic = self.nav_btns["fila"]
        partes = ([str(andando)] if andando else []) + (
            [f"{parados}!"] if parados else [])
        rotulo = "FILA" + (f" ({' · '.join(partes)})" if partes else "")
        b.configure(text=rotulo)
        # Rótulo maior que a largura reservada (ex.: "FILA (123 · 45!)"): o
        # botão cresce e a largura mínima da janela é recalculada, senão as
        # últimas abas saem da tela. Só cresce: encolher a cada contagem
        # faria a barra pular.
        precisa = self._fila_fonte.measure(rotulo) + 10
        if precisa > self._fila_largura:
            self._fila_largura = precisa
            b.configure(width=precisa)
            self._ajustar_altura_minima()
        if getattr(self, "_fila_dica", None) is None:
            self._fila_dica = Tooltip(b, "")
        dica = []
        if andando:
            dica.append(f"{andando} em andamento ou esperando a vez.")
        if parados:
            dica.append(f"{parados} parado(s): já cobrado(s), sem resposta da "
                        "HeyGen, download pendente ou parado no logout. Não "
                        "gere de novo: o app retoma no próximo login ou ao "
                        "reabrir.")
        self._fila_dica.set_text(" ".join(dica))
        for j in self.jobs:
            if not j.row:
                continue
            _row, st, btn, icl = j.row
            # cancelado (só j.cancelled) aparece como encerrado, em vermelho;
            # cancelado que virou parado (o envio terminou depois) fica âmbar
            encerrado = j.failed or (j.cancelled and not j.parado)
            if j.done:
                name, col = "check", GREEN
            elif j.parado and not j.failed:
                name, col = "warn", AMBER
            elif encerrado:
                name, col = "warn", RED
            else:
                name, col = "loader", TXT_DIM
            st.configure(text=j.status, text_color=col)
            icl.configure(image=icon(name, 15, col))
            if j.bar is not None:
                if j.done:
                    self._bar_parada(j)
                    j.bar.set(1.0)
                    j.bar.configure(progress_color=GREEN)
                    j.pct_lbl.configure(text="100%", text_color=GREEN)
                elif j.parado and not j.failed:
                    self._bar_parada(j)
                    j.bar.configure(progress_color=AMBER)
                    j.pct_lbl.configure(text="", text_color=AMBER)
                elif encerrado:
                    self._bar_parada(j)
                    j.bar.set(0)
                    j.bar.configure(progress_color=RED)
                    j.pct_lbl.configure(text="", text_color=RED)
                elif j.progress is None:
                    # sem porcentagem confiável: barra em movimento, sem número
                    if not j.bar_anim:
                        j.bar_anim = True
                        j.bar.configure(mode="indeterminate",
                                        progress_color=ACCENT)
                        j.bar.start()
                    j.pct_lbl.configure(text="")
                else:
                    self._bar_parada(j)
                    j.bar.set(j.progress)
                    j.pct_lbl.configure(
                        text=f"{int(j.progress * 100)}%" if j.progress else "",
                        text_color=CYAN)
            if j.page_url and j.web_btn is not None and \
                    not j.web_btn.winfo_ismapped():
                j.web_btn.pack(pady=(0, 3))
            if (j.done or encerrado) and j.cancel_btn is not None \
                    and j.cancel_btn.winfo_ismapped():
                j.cancel_btn.pack_forget()
            if not btn.winfo_ismapped():
                btn.pack(pady=(0, 3))
            if j.done and j.inv_btn is not None and not j.inv_btn.winfo_ismapped() \
                    and j.out_path:
                j.inv_btn.pack(pady=(0, 3))
        self.after(400, self._tick)

    def _poll_player(self):
        """Loop leve (60 ms) só para o cursor andar liso."""
        try:
            if self.player.ativo:
                pos = self.player.posicao
                self.wave.set_pos(pos)
                self.time_lbl.configure(
                    text=f"{fmt_time(pos)} / {fmt_time(self.player.duracao)}")
                if self._play_icon != "pause":
                    self._pintar_play()
            elif self._play_icon != "play":
                self._pintar_play()
            # prévia da voz: mesmo botão vira pausa enquanto toca
            tocando = self.sample_player.ativo
            if tocando != self._prev_tocando:
                self._prev_tocando = tocando
                self.tts_prev_btn.configure(
                    text="  Pausar" if tocando else "  Ouvir prévia",
                    image=icon("pause" if tocando else "play", 15,
                               INK if getattr(self, "previa_pronta", False)
                               else TXT_DIM))
                self.vsl_play_btn.configure(
                    text="  Pausar" if tocando else "  Ouvir",
                    image=icon("pause" if tocando else "play", 14, INK))
                # o áudio pode ter acabado sozinho: devolve os ▷ ao normal
                self._pintar_amostras()
        except Exception:
            pass
        self.after(60, self._poll_player)

    def _abrir_pasta_do_job(self, job: "Job"):
        """Abre a pasta do arquivo; se ainda não há arquivo, abre a de saída."""
        if job.out_path and os.path.exists(job.out_path):
            try:
                if MACOS:
                    subprocess.Popen(["open", "-R", job.out_path])
                elif WINDOWS:
                    subprocess.Popen(["explorer", "/select,",
                                      os.path.normpath(job.out_path)])
                else:
                    open_in_finder(str(Path(job.out_path).parent))
            except Exception:
                open_in_finder(str(Path(job.out_path).parent))
        else:
            open_in_finder(self.outdir)

    def _cancelar(self, job: "Job"):
        """Cancela o job. Antes do envio, nada é cobrado — é garantido."""
        if job.done or job.failed or job.cancelled:
            return
        if not job.enviado:
            # só cancelled, como no logout: se o envio estava no ar, o checa()
            # vira interrupção e a mensagem abaixo é trocada pela verdadeira
            job.cancelled = True
            job.status = "Cancelado antes de enviar — nenhum crédito usado"
            self._say("Cancelado. Nada foi enviado à HeyGen, zero crédito.")
            self._bar_parada(job)
            if job.cancel_btn is not None:
                job.cancel_btn.pack_forget()
            return
        # já foi enviado: aviso honesto antes de confirmar
        self._confirmar_cancelamento(job)

    def _confirmar_cancelamento(self, job: "Job"):
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title("Cancelar geração")
        win.geometry("470x230")
        win.transient(self)
        win.after(80, lambda: (win.lift(), win.focus_force()))
        IconLabel(win, "warn", "Este vídeo já foi enviado", size=18, color=AMBER,
                  fsize=15).pack(pady=(20, 6))
        ctk.CTkLabel(
            win,
            text="A HeyGen cobra no momento em que aceita o pedido, então cancelar "
                 "agora provavelmente NÃO devolve o que já foi descontado.\n\n"
                 "O app vai parar de acompanhar e apagar o vídeo da sua conta.",
            text_color=TXT_DIM, justify="left", wraplength=420,
            font=ctk.CTkFont(size=12)).pack(padx=22)
        linha = ctk.CTkFrame(win, fg_color="transparent")
        linha.pack(pady=18)

        def confirmar():
            job.excluir_na_heygen = True     # antes de cancelled: checa() lê os dois
            job.cancelled = True
            job.status = "Cancelando..."
            win.destroy()

            def work():
                # Só é cancelado de verdade se o vídeo SAIU da HeyGen. Sem id
                # (lote que ainda não informou), sem login ou com o delete
                # recusado, o vídeo continua pago lá: vira interrompido, o
                # registro segue "enviado" e o próximo login retoma, em vez
                # de ficar pago e sem dono.
                erro = ""
                if not job.video_id:
                    erro = "a HeyGen ainda não informou o id do vídeo"
                elif not self.api:
                    erro = "sem conexão com a conta"
                else:
                    try:
                        self.api.delete_video(job.video_id)
                    except Exception as exc:
                        erro = erro_curto(exc, 60)
                if not erro:
                    gravar_render(job.uid, estado="cancelado")  # apagado: não retomar
                    job.status = "Cancelado — vídeo apagado na HeyGen"
                else:
                    job.excluir_na_heygen = False
                    job.interrompido = True
                    job.sem_acompanhamento = True   # antes do worker: o texto abaixo fica
                    if job.video_id:
                        gravar_render(job.uid, erro=f"cancelar: apagar na HeyGen "
                                                    f"falhou ({erro})")
                    job.status = (f"Não deu para apagar na HeyGen ({erro}). O vídeo "
                                  "segue pago lá: não gere de novo. O app volta a "
                                  "acompanhar no próximo login ou ao reabrir, ou "
                                  "abra pelo botão HeyGen")
                self.after(0, lambda: (self._bar_parada(job),
                                       job.cancel_btn.pack_forget()
                                       if job.cancel_btn is not None else None))

            threading.Thread(target=work, daemon=True).start()

        ctk.CTkButton(linha, text="Manter gerando", height=34, width=150,
                      fg_color=GLASS_2, hover_color=GLASS_3, text_color=TXT,
                      command=win.destroy).pack(side="left", padx=6)
        ctk.CTkButton(linha, text="Cancelar mesmo assim", height=34, width=190,
                      fg_color=RED, hover_color=RED_HOVER,
                      command=confirmar).pack(side="left", padx=6)

    @staticmethod
    def _bar_parada(job: "Job"):
        if job.bar_anim:
            try:
                job.bar.stop()
                job.bar.configure(mode="determinate")
            except Exception:
                pass
            job.bar_anim = False

    def _say(self, msg: str, err: bool = False):
        self.toast.configure(text=msg, text_color=RED if err else GREEN)

    # -- worker ------------------------------------------------------------
    def _parar_fila(self):
        """Logout: nada novo sai e nada pago fica sem dono.
        · não enviado (esperando ou preparando): cancela; zero crédito.
        · já enviado (pago): só para de acompanhar. O registro segue
          "enviado" e o próximo login (desta janela ou de outra) retoma."""
        for j in self.jobs:
            if j.done or j.failed or j.cancelled or j.parado:
                continue
            if j.enviado:
                j.interrompido = True
            else:
                # só cancelled: se o envio estava no ar e terminar agora, o
                # checa() transforma em interrupção (sem "Falhou", retomável)
                j.cancelled = True
                j.status = "Cancelado no logout: nada foi enviado à HeyGen"

    def _agendar_reconferencia(self, job: Job, motivo: str):
        """Prazo estourado: o job fica parado (âmbar, registro "enviado") e o
        app confere de novo sozinho daqui a RECONFERIR_APOS_S, com janela curta.
        Depois de RECONFERIR_MAX vezes, fica para a retomada ao reabrir."""
        job.sem_acompanhamento = True
        if job.reconferencias >= RECONFERIR_MAX or not job.video_id:
            job.status = (f"Sem acompanhamento: {motivo}. O vídeo já foi pedido "
                          "e segue na HeyGen; não gere de novo. "
                          + ("O app volta a conferir ao reabrir, ou abra pelo "
                             "botão HeyGen" if job.video_id else
                             "Confira no site da HeyGen"))
            return
        quando = time.strftime("%H:%M", time.localtime(time.time()
                                                        + RECONFERIR_APOS_S))
        job.status = (f"Sem acompanhamento: {motivo}. O vídeo segue sendo feito "
                      f"na HeyGen; não gere de novo. O app confere de novo às "
                      f"{quando}")
        # Roda na thread do worker (worker e _run_lote): o timer de 15 min é
        # criado na thread da interface, pelo after(0), como o resto do app
        # faz com o que sai de thread
        self.after(0, lambda: self.after(int(RECONFERIR_APOS_S * 1000),
                                         lambda: self._reconferir(job)))

    def _reconferir(self, job: Job):
        """Põe de volta na fila um job parado por prazo, só para consultar e
        baixar (nada é enviado). Não mexe se, no meio tempo, ele foi retomado
        por outro caminho, cancelado, interrompido no logout ou o registro
        mudou de estado."""
        reg = ler_renders().get(job.uid, {})
        if (job not in self.jobs or not self.api or not job.sem_acompanhamento
                or job.done or job.cancelled or job.interrompido
                or reg.get("estado") not in ("enviado", "baixar")):
            return
        job.reconferencias += 1
        job.sem_acompanhamento = False
        job.retomado = True                  # só consulta e baixa
        job.prazo_s = PRAZO_RECONFERIR_S
        job.status = (f"Conferindo de novo na HeyGen ({job.reconferencias}ª "
                      f"de {RECONFERIR_MAX})...")
        self.q.put(job)

    def _talvez_soltar_trava(self):
        """Solta a trava da retomada pedida no logout, mas só com a fila parada:
        se algum job ainda baixa ou consulta, outra janela não pode pegar o
        mesmo vídeo (mesmo nome, mesmo .part)."""
        with self._trava_fila:
            if not self._soltar_pendente or self._rodando is not None \
                    or self._baixando:
                return
            self._soltar_pendente = False
        soltar_trava_retomada()

    def _fim_do_item(self):
        with self._trava_fila:
            self._rodando = None
        self._talvez_soltar_trava()

    def _worker(self):
        while True:
            item = self.q.get()
            with self._trava_fila:
                self._rodando = item
            if isinstance(item, list):
                # lote: vários jobs entram juntos e renderizam em paralelo
                try:
                    self._run_lote(item)
                except _LoteRecusado:
                    # a submissão do lote falhou ANTES de qualquer render, então
                    # nada foi gerado nem cobrado: volta ao caminho um-a-um
                    for j in item:
                        if not (j.done or j.failed or j.cancelled):
                            j.status = "Na fila (um a um)..."
                            self.q.put(j)
                except Exception as e:
                    for j in item:
                        if not (j.done or j.failed or j.cancelled):
                            if not getattr(e, "_cru_registrado", False):
                                self._erro_cru(j, "lote", exc=e)
                            j.failed = True
                            j.status = f"Falhou: {erro_amigavel(str(e))}"
                finally:
                    threading.Thread(target=self._refresh_credits,
                                     daemon=True).start()
                    self._fim_do_item()
                    self.q.task_done()
                continue
            job = item
            if job.cancelled:
                self._fim_do_item()
                self.q.task_done()
                continue
            try:
                self._run_job(job)
                job.status = f"Pronto → {Path(job.out_path).name}" + (
                    f"  ·  {int(round(job.custo_real))} créditos (medido no saldo)"
                    if job.custo_real else "")
                job.done = True
            except JobCancelado:
                # job.cancelled já diz tudo; a tela mostra cancelado em vermelho.
                # Se o Cancelar confirmado já virou interrupção (o delete na
                # HeyGen falhou), o texto dele fica.
                if not job.parado and not job.status.startswith("Cancelado"):
                    job.status = "Cancelado"
            except DownloadFalhou as e:
                # não é "Falhou": o render deu certo e foi cobrado
                job.download_pendente = True
                job.status = self._aviso_download_pendente(job, str(e))
            except PrazoEsgotado as e:
                # não é "Falhou": o vídeo segue rendendo na HeyGen
                self._agendar_reconferencia(job, str(e))
            except SemAcompanhamento as e:
                # não é "Falhou": o vídeo foi pedido e segue na HeyGen. Se quem
                # parou foi o Cancelar com delete falho, o texto dele já está lá
                if not job.sem_acompanhamento:
                    job.sem_acompanhamento = True
                    job.status = (f"Sem acompanhamento: {e}. O vídeo {job.video_id} "
                                  "já foi pedido e segue na HeyGen; não gere de "
                                  "novo. O app volta a acompanhar no próximo login "
                                  "ou ao reabrir, ou abra pelo botão HeyGen")
            except Exception as e:
                # rede de segurança: falha que nenhum ponto acima gravou
                # (upload, preparo do áudio, criação do avatar...) vai crua
                # para erros_crus.log
                if not getattr(e, "_cru_registrado", False):
                    self._erro_cru(job, "falha", exc=e)
                job.failed = True
                job.status = f"Falhou: {erro_amigavel(str(e))}"
            finally:
                threading.Thread(target=self._refresh_credits, daemon=True).start()
                self._fim_do_item()
                self.q.task_done()

    # -- aba Ajuda -----------------------------------------------------------
    def _build_help_view(self):
        """Explica o app inteiro. Construída só na primeira abertura para não
        atrasar o boot."""
        self.help_view = ctk.CTkFrame(self.stage, fg_color="transparent")
        v = self.help_view

        def cartao(icone, titulo, corpo, cor=CYAN):
            c = self._card(v)
            c.pack(fill="x", pady=5)
            head = ctk.CTkFrame(c, fg_color="transparent")
            head.pack(fill="x", padx=16, pady=(13, 2))
            ic_lbl(head, icone, 17, cor, pad=(0, 8)).pack_configure(pady=0)
            ctk.CTkLabel(head, text=titulo, text_color=TXT,
                         font=ctk.CTkFont(size=13, weight="bold")).pack(side="left")
            ctk.CTkLabel(c, text=corpo, text_color=TXT_DIM, justify="left",
                         anchor="w", wraplength=690,
                         font=ctk.CTkFont(size=12)).pack(anchor="w", fill="x",
                                                         padx=16, pady=(2, 13))
            return c

        def linha_custo(pai, icone, nome, valor, nota, cor=CYAN):
            r = ctk.CTkFrame(pai, fg_color=GLASS_2, corner_radius=R_CTRL, height=44)
            r.pack(fill="x", padx=16, pady=3)
            r.pack_propagate(False)
            ic_lbl(r, icone, 15, cor, pad=(12, 8)).pack_configure(pady=12)
            ctk.CTkLabel(r, text=nome, text_color=TXT, anchor="w",
                         font=ctk.CTkFont(size=12, weight="bold")).pack(
                side="left", pady=12)
            ctk.CTkLabel(r, text=nota, text_color=TXT_DIM,
                         font=ctk.CTkFont(size=11)).pack(side="left", padx=10)
            ctk.CTkLabel(r, text=valor, text_color=cor,
                         font=ctk.CTkFont(size=12, weight="bold")).pack(
                side="right", padx=14)

        cartao("spark", "Estúdio: foto + áudio → vídeo",
               "1. Escolha uma foto nova ou um avatar que já existe na sua conta.\n"
               "2. Adicione um ou vários áudios. Cada áudio vira um vídeo, todos "
               "com a mesma foto.\n"
               "3. Acerte formato, expressão e legenda, e clique em Gerar vídeo. "
               "O MP4 pronto é salvo na pasta de saída.\n\n"
               "O padrão é o Avatar IV: a foto é animada diretamente, sem "
               "criar nem treinar avatar, e sem custo de criação. Com um avatar da "
               "conta dá para escolher o Avatar V, de qualidade maior, a 48 "
               "créditos por minuto, ou o Avatar 6, o motor mais novo da HeyGen, "
               "nas versões Turbo e Pro (a Pro tem qualidade maior e gasta mais). "
               "A HeyGen ainda não publicou o preço do Avatar 6 em créditos: o "
               "app começa estimando 48 por minuto (a taxa do Avatar V), mede o "
               "débito no saldo a cada render e, depois do primeiro, estima os "
               "seguintes pela taxa medida. O Avatar 6 sai sempre em "
               "1080p, um vídeo por vez, e pode recusar looks antigos. Ele "
               "também funciona com foto nova, animada direto, sem criar "
               "avatar. Se a HeyGen recusar esse caminho, o app cria um avatar "
               "com a foto (uma vez por foto; nas próximas reaproveita) e "
               "renderiza nele; esse avatar fica na sua conta e aparece em "
               "“Avatar da conta”. "
               "Com um avatar da conta escolhido, “Gerar looks "
               "novos” cria roupas e cenários novos a 1 crédito por look. Com a "
               "legenda embutida, o app salva o vídeo com e sem legenda quando a "
               "HeyGen devolve as duas versões. Antes de gerar, "
               "você pode ouvir o áudio, cortar silêncios (a onda mostra onde) e "
               "acelerar a fala sem mudar o tom. A HeyGen cobra por minuto de "
               "vídeo, então cada segundo cortado é economia direta.")

        cartao("wand", "Voz: texto → MP3",
               "A aba tem dois modos. Em “Texto para voz”, escreva o texto, "
               "escolha uma voz clonada (★) ou uma do catálogo e clique em Ouvir "
               "prévia. O motor escolhido no topo é o que fala de verdade. O "
               "HeyGen Voice é o modelo próprio da HeyGen, o mesmo do site, nas "
               "versões normal, Turbo e Turbo grátis (sem custo até 30/11/2026, "
               "com limite diário); os outros são ElevenLabs V4, V3, "
               "Multilingual v2, Turbo, Flash, Orca e Starfish. Dá para mudar a "
               "velocidade (0,5x a 2x), o idioma e inserir pausas e marcações "
               "como [excited] e [whispers]. No HeyGen Voice aparecem os ajustes "
               "dele: expressividade, leitura de números e datas, dicionário de "
               "pronúncia e, em voz profissional, tom e variação do tom.\n\n"
               "Em “Voice Changer”, escolha um áudio pronto e uma voz "
               "instantânea da sua conta: a HeyGen devolve o mesmo áudio, com as "
               "mesmas palavras e o mesmo tempo, na voz escolhida. Áudio acima "
               "de 5 minutos é dividido nos silêncios, convertido em partes e "
               "emendado. O WAV pronto vai para a pasta de saída. A HeyGen não "
               "publica o preço dessa troca; o app mede no saldo.\n\n"
               "“Clonar voz” cria uma voz a partir de uma gravação e “Criar "
               "voz” cria uma do zero a partir de uma descrição. A duração "
               "prevista no rodapé usa o ritmo medido de cada voz, então fica "
               "mais certa depois da primeira geração.\n\n"
               "Para os motores ElevenLabs, o cartão Ajuste fino tem os "
               "controles da tela Edit Voice da "
               "HeyGen: estabilidade, semelhança, estilo, reforço de locutor, "
               "volume e tom. Com ele ligado, a HeyGen fala o texto com esses "
               "valores e o app extrai o áudio, o que leva uns 20 segundos por "
               "prévia. Passe o mouse sobre cada controle para ver o que ele faz. "
               "A lista de vozes vem direto da HeyGen: voz apagada lá some "
               "daqui.\n\n"
               "Cada prévia gasta crédito, e o valor medido aparece ao terminar. "
               "“Usar no Estúdio” leva o MP3 para a lista de áudios.")

        cartao("globe", "Traduzir: vídeo pronto em outro idioma",
               "Escolha um MP4 ou MOV, marque os idiomas (a busca é em inglês, "
               "como a HeyGen chama cada um) e o modo. A HeyGen clona a voz do "
               "locutor, traduz e refaz a boca. Cada idioma vira um MP4 e um SRT "
               "na pasta de saída. Rápido custa 6 créditos por minuto, Preciso 10 "
               "e Só o áudio 4, sempre por idioma. O app pede confirmação com a "
               "estimativa antes de enviar e mede o débito real no saldo.")

        cartao("scissors", "Limpar fala: tirar vícios e pausas",
               "Manda um vídeo gravado e recebe de volta o mesmo vídeo sem “é...”, "
               "“hã”, “tipo” e pausas longas, salvo como _limpo.mp4. A HeyGen só "
               "publica o preço da API (US$ 0,30 por minuto, mínimo de 1 minuto); "
               "o débito real em créditos aparece medido ao terminar. Se nada for "
               "cortado, a HeyGen devolve o valor.")

        cartao("replace", "VSL: trocar termos numa locução pronta",
               "Serve para rebrand ou correção: trocar o nome do produto, de "
               "“caixas” para “frascos”, e assim por diante, num áudio já gravado. "
               "Você lista as palavras antigas e as novas. O app transcreve, "
               "encontra as frases que mudam, clona a voz do próprio locutor, "
               "regrava apenas essas frases e as encaixa de volta no arquivo "
               "original. O áudio novo tem exatamente a mesma duração, então o "
               "vídeo já editado continua sincronizado.\n\n"
               "Fluxo: Analisar (alguns minutos: separa a música, transcreve e "
               "planeja) → revisar a lista de frases → Gerar áudio novo (cerca de "
               "35 s por frase). Saem um WAV, uma legenda SRT e o roteiro final "
               "na pasta de saída. Tudo roda neste computador, sem crédito.\n\n"
               "Se a entrada foi o MP4 da VSL, aparece “Aplicar no vídeo "
               "original”: o Lipsync da HeyGen refaz a boca com o áudio novo. "
               "Esse passo gasta créditos do plano, e o custo aparece medido no "
               "saldo ao terminar.")

        cartao("photo", "Inverter imagem: foto em negativo para a HeyGen",
               "A HeyGen gera um vídeo melhor quando a foto vai em negativo, só "
               "com os olhos e a boca em cores normais. São 3 passos: (1) na aba "
               "Inverter, escolha a foto e clique em “Gerar imagem invertida” (ela "
               "é salva ao lado da foto, com “_invertida” no nome); (2) “Usar no "
               "HeyGen” leva a imagem para o Estúdio: gere o vídeo normalmente; "
               "(3) quando ficar pronto, a Fila mostra o botão “Desinverter”, que "
               "devolve as cores normais e salva um MP4 com “_final” no nome, na "
               "mesma pasta, com o áudio original. A foto certa: rosto de frente, "
               "dentes à mostra, olhos bem abertos, nítida. Os passos 1 e 3 rodam "
               "neste computador e não gastam crédito; na primeira vez o app "
               "instala o que precisa (1 a 3 minutos, com internet).")

        cartao("music", "Demucs: separar voz e fundo",
               "Entra um áudio ou vídeo mixado e saem dois arquivos: a voz "
               "sozinha e o fundo (música e efeitos), em WAV de 24 bits ou MP3 "
               "de 320 kbps. Dois separadores: o Demucs, rápido e o mesmo da aba "
               "VSL, e o Mel-Band Roformer, modelo de vocais que isola a voz com "
               "muito menos música e efeito vazando. O Roformer baixa um modelo "
               "de 900 MB na primeira vez e leva uns 40 segundos por 2 minutos de "
               "áudio. Tudo roda neste computador, sem crédito. Dá para colocar "
               "vários arquivos de uma vez. “Usar a voz no Estúdio” leva a voz "
               "separada direto para a lista de áudios.")

        cartao("captions", "Legenda: transcrição precisa e SRT",
               "Transcreve o áudio ou vídeo com o modelo large-v3 e tempo de cada "
               "palavra. Você corrige o texto (nomes, termos) sem perder o tempo "
               "das palavras, e monta o SRT com as opções do Premiere: uma ou "
               "duas linhas ou uma palavra, máximo de caracteres por linha, duração "
               "mínima, intervalo entre legendas e remoção de pontuação. Com "
               "intervalo zero, cada legenda vai até o começo da seguinte, sem "
               "buracos. O texto tem busca (lupa) e desfazer com Cmd/Ctrl+Z. "
               "O SRT pode ser editado na tela antes de salvar. Tudo roda neste "
               "computador, sem crédito.")

        cartao("globe", "Bandejas HeyGen e Local",
               "A barra lateral separa o que passa pela HeyGen (Estúdio, Voz, "
               "Traduzir, Limpar fala, Fila, Consumo) do que roda só neste "
               "computador (VSL, Legenda, "
               "Demucs). Na bandeja Local nada sai da máquina, com uma exceção "
               "sinalizada em laranja na própria tela: o botão “Aplicar no vídeo "
               "original” da VSL, que usa o Lipsync da HeyGen e gasta créditos. "
               "Os botões “Usar no Estúdio” apenas levam o arquivo para a bandeja "
               "HeyGen; nada é enviado até você clicar em Gerar vídeo.")

        cartao("gauge", "Requisitos mínimos da parte Local",
               "MAC: Apple Silicon (M1 ou mais novo), macOS 13 ou mais novo, "
               "8 GB de memória (16 GB recomendados), 10 GB livres em disco e "
               "Homebrew instalado. A primeira instalação baixa os modelos (voz "
               "1,2 GB, transcrição 1,6 GB, separação 300 MB) e leva de 5 a 20 "
               "minutos; depois tudo funciona sem internet. Mac Intel não é "
               "suportado.\n\n"
               "WINDOWS: Windows 10 ou 11 de 64 bits, 16 GB de memória, 15 GB "
               "livres em disco e uma placa de vídeo com 6 GB ou mais de VRAM: "
               "NVIDIA (CUDA) ou AMD Radeon RX 9000 ou RX 7000 (ROCm, com o "
               "driver Adrenalin atualizado). O instalador reconhece a placa "
               "sozinho. Com AMD, a regravação de voz e a separação usam a "
               "placa, e a transcrição roda no processador. Sem placa compatível, "
               "Legenda e Demucs funcionam no processador (mais lentos), mas a "
               "regravação de voz da VSL fica de 10 a 25 vezes mais lenta e não "
               "é recomendada.\n\n"
               "TEMPO ESPERADO: transcrição de 30 min de áudio leva uns 3 a 5 "
               "min num Mac M-series; a separação (Demucs) uns 10 a 15 min; uma "
               "VSL de 35 min com 100 frases trocadas, de 1 a 2 horas.")

        cartao("film", "Fila",
               "Cada vídeo vira um cartão com status, barra de progresso, botão "
               "de cancelar, abrir a pasta e abrir no site da HeyGen. Com três "
               "ou mais áudios de uma vez, o app envia tudo numa chamada só e a "
               "HeyGen renderiza em paralelo: o preço não muda, só a espera.\n\n"
               "O crédito é debitado quando a HeyGen aceita o pedido; cancelar "
               "antes do envio não custa nada. Se o download local falhar, o "
               "vídeo continua no site (botão HeyGen do cartão).")

        tc = self._card(v)
        tc.pack(fill="x", pady=5)
        head = ctk.CTkFrame(tc, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(13, 4))
        ic_lbl(head, "coins", 17, AMBER, pad=(0, 8)).pack_configure(pady=0)
        ctk.CTkLabel(head, text="Quanto custa cada coisa", text_color=TXT,
                     font=ctk.CTkFont(size=13, weight="bold")).pack(side="left")
        linha_custo(tc, "iv", "Avatar IV com foto", "16 cr/min",
                    "Foto nova ou photo avatar da conta", ACCENT)
        linha_custo(tc, "user", "Avatar IV com look de vídeo", "31 cr/min",
                    "Digital twin ou studio avatar da conta", ACCENT)
        linha_custo(tc, "zap", "Motion no Avatar IV", "+40 cr/min",
                    "Somado à taxa normal: 56 com foto", RED)
        linha_custo(tc, "spark", "Avatar V", "48 cr/min",
                    "Só com avatar da conta; foto ou look de vídeo", RED)
        linha_custo(tc, "spark", "Avatar 6 Turbo", "≈48 cr/min",
                    "Estimativa inicial; trocada pela taxa medida no 1º render",
                    AMBER)
        linha_custo(tc, "spark", "Avatar 6 Pro", "≈48 cr/min",
                    "Estimativa inicial; deve gastar mais que o Turbo", AMBER)
        linha_custo(tc, "replace", "Voice Changer", "medido",
                    "Troca de voz; a HeyGen não publica o preço", AMBER)
        linha_custo(tc, "zap", "Voz no Turbo grátis", "0",
                    "HeyGen Voice Turbo Free, até 30/11/2026", GREEN)
        linha_custo(tc, "user", "Avatar da foto (Avatar 6)", "medido",
                    "Só se a HeyGen recusar o Avatar 6 direto da foto", AMBER)
        linha_custo(tc, "globe", "Traduzir vídeo", "6 · 10 · 4 cr/min",
                    "Rápido · Preciso · Só o áudio, por idioma", AMBER)
        linha_custo(tc, "scissors", "Limpar fala", "US$ 0,30/min",
                    "Preço da API; o débito em créditos é medido", AMBER)
        linha_custo(tc, "user", "Looks novos do avatar", "1 cr/look",
                    "Um pacote gera vários looks", AMBER)
        linha_custo(tc, "spark", "Expressão Baixa, Média ou Alta", "0 cr extra",
                    "Não muda o preço; Baixa é o padrão", GREEN)
        linha_custo(tc, "wand", "Gerar voz (prévia ou MP3)", "a partir de 1 cr",
                    "Por geração; o valor medido aparece ao terminar", AMBER)
        linha_custo(tc, "mic", "Listar vozes, amostras e clonagem", "0 cr",
                    "A clonagem instantânea segue liberada no plano", GREEN)
        linha_custo(tc, "replace", "VSL (troca de termos)", "0 cr",
                    "Roda neste computador, não passa pela HeyGen", GREEN)
        ctk.CTkLabel(tc, text="A barra embaixo do Estúdio mostra a conta antes de "
                              "gerar, inclusive quantos créditos sobram. A "
                              "resolução (720p ou 1080p) não muda o preço. "
                              "Valores da tabela de créditos da HeyGen conferida "
                              "em 13/11/2026; a HeyGen avisa que a taxa pode "
                              "variar por conta, e o que vale é o débito medido.",
                     text_color=TXT_DIM, justify="left", wraplength=690,
                     font=ctk.CTkFont(size=11)).pack(anchor="w", padx=16,
                                                     pady=(6, 13))

        cartao("check", "Como gastar menos",
               "1. Motion só quando importa: no Avatar IV ele soma 40 créditos "
               "por minuto, de 16 para 56 com foto.\n"
               "2. Corte os silêncios e acelere: a HeyGen cobra por minuto. Tirar "
               "40 s de pausas de um áudio de 3 min é desconto direto; 1,1x de "
               "velocidade economiza cerca de 9%.\n"
               "3. Teste curto primeiro: valide foto e voz com um áudio de 10 a "
               "15 s antes de rodar a VSL inteira.\n"
               "4. 1080p não custa mais que 720p: gere sempre em 1080p.\n"
               "5. Rebrand pela aba VSL: trocar o nome do produto numa locução "
               "pronta não custa crédito e não desincroniza o vídeo.\n"
               "6. Confira o custo medido: ao terminar, a fila e a aba Consumo "
               "mostram quantos créditos a HeyGen debitou de verdade.", GREEN)

    # -- lote de vídeos ------------------------------------------------------
    def _lote_elegivel(self, jobs: list) -> bool:
        """O lote só entra quando é seguro: MCP com a ferramenta de batch e 3+
        vídeos."""
        api = self.api
        if api is None or len(jobs) < 3:
            return False
        if not self.cfg.get("usar_lote", True):
            return False
        # a HeyGen não aceita o Avatar 6 em lote: esses vão um a um, e é o
        # caminho um a um que mede o custo de cada vídeo no saldo
        if any(j.opts.get("motor") in AVATAR_6 for j in jobs):
            return False
        if getattr(api, "kind", "") != "mcp" or not hasattr(api, "tem_lote"):
            return False
        try:
            return bool(api.tem_lote())
        except Exception:
            return False

    def _preparar_job(self, job: Job, foto_cache: dict) -> tuple[dict, float]:
        """Processa o áudio, sobe os assets e monta o corpo do pedido.
        Devolve (payload, duração prevista)."""
        api = self.api
        o = job.opts
        job.status = "Processando o áudio..."
        wav = self.tmpdir / f"job{job.n}.wav"
        audio_path, dur = process_audio(job.audio, str(wav), o["cut"], o["thr"],
                                        o["min"], o["pad"], o["speed"])
        avatar_id = job.avatar_pronto
        if (not avatar_id and o.get("motor") in AVATAR_6
                and not self._a6_foto_direto):
            # Fallback: nesta sessão a HeyGen já recusou o Avatar 6 direto da
            # foto, então a foto vira um avatar da conta primeiro (vem antes
            # do áudio para a recusa da foto aparecer logo). No caminho normal
            # o Avatar 6 vai direto pela imagem, como o Avatar IV.
            avatar_id = self._avatar_da_foto(job, foto_cache)
        job.status = "Enviando o áudio..."
        audio_asset = api.upload(audio_para_upload(audio_path, self.tmpdir))
        image_asset = ""
        if not avatar_id:
            if job.photo not in foto_cache:
                job.status = "Enviando a foto..."
                foto_cache[job.photo] = api.upload(job.photo)
            image_asset = foto_cache[job.photo]
        payload = self._payload_do_job(job, avatar_id=avatar_id,
                                       image_asset=image_asset,
                                       audio_asset=audio_asset)
        return payload, dur

    def _erro_cru(self, job: Job, etapa: str, exc: BaseException | None = None,
                  bruto=None, payload: dict | None = None) -> None:
        """Grava em erros_crus.log o erro original de um render que falhou,
        com o job, a etapa e o pedido que saiu. Marca a exceção para o worker
        não gravar a mesma falha duas vezes."""
        ev = {"etapa": etapa, "job": job.uid, "n": job.n,
              "foto": Path(job.photo).name, "audio": Path(job.audio).name,
              "motor": job.opts.get("motor", ENGINE),
              "video_id": job.video_id or None}
        if payload:
            ev["pedido_campos"] = sorted(payload)
            ev["pedido"] = {k: payload[k] for k in (
                "type", "engine", "aspect_ratio", "resolution", "fit",
                "expressiveness", "motion_expressiveness", "motion_prompt",
                "caption", "image", "avatar_id", "audio_asset_id")
                if k in payload}
        if exc is not None:
            ev.update(erro_cru_da_excecao(exc))
            ev["tela"] = erro_amigavel(str(exc))[:200]   # o que a tela mostrou
            try:
                exc._cru_registrado = True
            except Exception:
                pass
        if bruto is not None:
            ev["resposta"] = bruto
        registrar_erro_cru(ev)

    def _payload_do_job(self, job: Job, *, avatar_id: str = "",
                        image_asset: str = "", audio_asset: str = "") -> dict:
        o = job.opts
        titulo = f"{Path(job.photo).stem} · {job.label}"[:80]
        return montar_video_payload(
            aspect=o["aspect"], resolution=o["resolution"], title=titulo,
            avatar_id=avatar_id, image_asset_id=image_asset,
            audio_asset_id=audio_asset, expressiveness=o["expressiveness"],
            motion=o["motion"], fit=o.get("fit", ""),
            legenda=o.get("legenda", ""), motor=o.get("motor", ENGINE))

    def _avatar_da_foto(self, job: Job, foto_cache: dict) -> str:
        """Devolve o id do avatar (look) desta foto, criando se preciso.

        Só FALLBACK: o Avatar 6 com foto nova vai direto pela imagem
        (create_video_from_image). Este caminho, que vira a foto num photo
        avatar, só roda se a HeyGen recusar o direto. Cada foto é criada UMA
        vez: o id fica guardado em
        cfg["avatares_foto"] pela impressão digital do arquivo, e os próximos
        vídeos com a mesma foto reaproveitam. O registro é salvo assim que a
        HeyGen devolve o id — se o app fechar no meio do treino, a próxima
        tentativa espera o mesmo avatar em vez de criar outro.
        """
        api = self.api
        if not hasattr(api, "criar_avatar_foto"):
            raise RuntimeError("esta conexão não cria avatar a partir de foto; "
                               "use o Avatar IV ou um avatar da conta")
        foto = Path(job.photo)
        chave = hash_arquivo(job.photo)
        guardados = self.cfg.setdefault("avatares_foto", {})
        reg = guardados.get(chave) or {}
        look_id = str(reg.get("look_id") or "")
        saldo_antes, criado_agora = 0.0, False

        if look_id:
            job.status = "Conferindo o avatar já criado com esta foto..."
            try:
                st = api.avatar_foto_status(look_id)
            except ApiError as e:
                m = str(e).lower()
                if not any(x in m for x in ("not_found", "not found", "404")):
                    raise
                st = {"status": "sumiu", "error": ""}    # apagado no site
            if st["status"] in ("sumiu", "failed"):
                guardados.pop(chave, None)
                save_cfg(self.cfg)
                look_id = ""

        if not look_id:
            if job.photo not in foto_cache:
                job.status = "Enviando a foto..."
                foto_cache[job.photo] = api.upload(job.photo)
            if job.cancelled:
                raise JobCancelado()
            saldo_antes = self._saldo_agora()
            job.status = "Criando o avatar desta foto na sua conta..."
            nome = f"{foto.stem[:44]} · D1"
            ids = api.criar_avatar_foto(nome, foto_cache[job.photo])
            look_id, criado_agora = ids["look_id"], True
            guardados[chave] = {"look_id": look_id, "group_id": ids["group_id"],
                                "nome": nome, "arquivo": foto.name,
                                "ts": time.time()}
            save_cfg(self.cfg)
            st = {"status": "processing", "error": ""}

        inicio, deadline = time.time(), time.time() + 1200
        while st["status"] != "completed":
            if st["status"] == "failed":
                guardados.pop(chave, None)
                save_cfg(self.cfg)
                motivo = st["error"] or "sem detalhe"
                self._erro_cru(job, "avatar_da_foto", bruto=st.get("bruto"))
                if "moderation" in motivo.lower():
                    falha = RuntimeError(
                        "a HeyGen recusou esta foto para virar avatar (filtro "
                        "automático de imagem). Tente outra foto da mesma pessoa "
                        f"ou use o Avatar IV. Detalhe: {motivo[:160]}")
                else:
                    falha = RuntimeError("a HeyGen não conseguiu criar o avatar "
                                         f"desta foto: {motivo[:200]}")
                falha._cru_registrado = True
                raise falha
            if job.cancelled:
                raise JobCancelado()
            if time.time() > deadline:
                raise RuntimeError(
                    "o avatar desta foto ainda está sendo preparado pela HeyGen "
                    "depois de 20 minutos. Ele continua na sua conta: tente "
                    "gerar de novo daqui a pouco, que o app reaproveita")
            job.status = ("Preparando o avatar desta foto na HeyGen · "
                          f"{fmt_time(time.time() - inicio)} decorridos")
            time.sleep(4)
            st = api.avatar_foto_status(look_id)

        if criado_agora:
            real = self._custo_medido(saldo_antes)
            self._registrar_uso_extra("avatar_foto",
                                      f"Avatar da foto {foto.name}", 0.0, 0.0,
                                      real=real)
        return look_id

    def _custo_medido(self, saldo_antes: float) -> float:
        """Diferença real de saldo na conta depois do render. É o número que
        vale — a estimativa usa a tabela pública, esta usa a fatura."""
        if not self.api or saldo_antes <= 0:
            return 0.0
        try:
            depois = float(self.api.me().get("credits", 0))
        except Exception:
            return 0.0
        diff = saldo_antes - depois
        return diff if 0 < diff < 100000 else 0.0

    def _saldo_agora(self) -> float:
        try:
            return float(self.api.me().get("credits", 0)) if self.api else 0.0
        except Exception:
            return 0.0

    def _run_lote(self, jobs: list):
        """Prepara os assets, manda tudo numa chamada e acompanha o lote.

        Se a submissão falhar por qualquer motivo, levanta _LoteRecusado e o
        worker devolve os jobs ao caminho serial — nada foi gerado nem cobrado
        até a submissão ser aceita.
        """
        api = self.api
        vivos = [j for j in jobs if not j.cancelled]
        if not vivos:
            return
        payloads, metas = [], []
        foto_cache: dict = {}
        try:
            for j in vivos:
                payload, dur = self._preparar_job(j, foto_cache)
                payloads.append(payload)
                metas.append((j, dur))
        except Exception as e:
            raise _LoteRecusado(str(e))

        # logout (ou cancelamento) durante o preparo: esses não saem
        restantes = [(p, m) for p, m in zip(payloads, metas) if not m[0].cancelled]
        if not restantes:
            return
        payloads = [p for p, _m in restantes]
        metas = [m for _p, m in restantes]
        for j, _d in metas:
            j.status = f"Enviando o lote ({len(metas)} vídeos)..."
        saldo_antes = self._saldo_agora()
        try:
            batch_id = api.criar_lote(payloads)
        except Exception as e:
            for (j, _d), p in zip(metas, payloads):
                self._erro_cru(j, "envio_lote", exc=e, payload=p)
            raise _LoteRecusado(str(e))
        for j, _d in metas:
            j.enviado = True
            j.started = time.time()
            j.status = "Renderizando no HeyGen (em lote)..."

        pendentes = {i: (j, d) for i, (j, d) in enumerate(metas)}
        ids: dict = {}
        falhas_seguidas = 0
        deadline = time.time() + PRAZO_RENDER_S
        while pendentes and time.time() < deadline:
            time.sleep(6)
            try:
                itens = api.lote_status(batch_id)
                falhas_seguidas = 0
            except Exception:
                falhas_seguidas += 1
                if falhas_seguidas < 4:
                    continue
                itens = []      # 4 erros seguidos: passa a olhar vídeo a vídeo

            for i in list(pendentes):
                j, dur = pendentes[i]
                if j.excluir_na_heygen:
                    pendentes.pop(i)          # o usuário cancelou e apagou
                    continue
                if j.interrompido or j.cancelled:
                    # Todo job aqui já foi enviado (pago): logout, ou cancelamento
                    # que chegou durante o envio do lote, interrompe em vez de
                    # cancelar. O próximo login retoma pelo video_id (se o lote
                    # já o informou)
                    j.sem_acompanhamento = True
                    j.status = ("Sem acompanhamento: o acompanhamento parou no "
                                "logout. O vídeo já foi pedido; não gere de novo"
                                + ("; o app retoma no próximo login" if j.video_id
                                   else "; confira no site da HeyGen"))
                    pendentes.pop(i)
                    continue
                info = None
                if itens and i < len(itens):
                    it = itens[i]
                    if it["video_id"]:
                        novo_id = ids.get(i) != it["video_id"]
                        ids[i] = it["video_id"]
                        j.video_id = it["video_id"]
                        if not j.page_url:
                            j.page_url = (f"https://app.heygen.com/videos/"
                                          f"{it['video_id']}")
                        if novo_id:
                            # o lote só revela o video_id no status: grava
                            # assim que ele aparece
                            j.dur = dur
                            gravar_render(j.uid, estado="enviado",
                                          video_id=j.video_id, page=j.page_url,
                                          dur=dur, lote=batch_id,
                                          **self._resumo_job(j))
                    info = {"status": it["status"], "error": it["error"],
                            "url": "", "progress": 0, "bruto": it.get("bruto")}
                elif ids.get(i):
                    # o batch parou de responder: consulta o vídeo direto
                    try:
                        info = api.video_status(ids[i])
                    except Exception:
                        continue
                if info is None:
                    continue

                estado = info["status"]
                if estado in ("failed", "error", "cancelled"):
                    self._erro_cru(j, "render_lote", bruto=info.get("bruto"))
                    j.failed = True
                    j.status = ("Falhou: "
                                + erro_amigavel(info["error"] or "render recusado"))
                    gravar_render(j.uid, estado="falhou",
                                  erro=str(info["error"] or "render recusado")[:300])
                    pendentes.pop(i)
                elif estado in ("completed", "success", "done", "ready"):
                    url, srt = info.get("url", ""), info.get("srt", "")
                    if not url and ids.get(i):
                        try:
                            det = api.video_status(ids[i])
                            url, srt = det.get("url", ""), det.get("srt", "")
                        except Exception:
                            url = ""
                    if not url:
                        continue        # completo mas sem link ainda: espera
                    pendentes.pop(i)
                    self._registrar_uso(j, dur, credits_for(
                        dur, bool(j.opts["motion"]), j.opts.get("look_video", False),
                        j.opts.get("motor", ENGINE)))
                    gravar_render(j.uid, estado="baixar")
                    self._baixar_video_lote(j, url, srt)
                else:
                    decorrido = time.time() - j.started
                    j.progress = None
                    j.status = (f"Renderizando em lote ({estado}) · "
                                f"{fmt_time(decorrido)} decorridos")
        for i, (j, _d) in pendentes.items():
            if not (j.done or j.failed or j.parado):
                # prazo do lote estourado: não é "Falhou". Com o video_id, o
                # job segue sozinho pelo caminho um a um (só consulta e baixa)
                self._agendar_reconferencia(
                    j, f"o lote não terminou em {PRAZO_RENDER_S // 60} min")
        real = self._custo_medido(saldo_antes)
        if real:
            self.after(0, lambda r=real: self._say(
                f"Lote concluído: {int(round(r))} créditos debitados na conta "
                "(medido no saldo)."))

    def _nome_base(self, job: Job) -> Path:
        """<áudio>_<formato>_<uid8>.mp4 na pasta de saída: o nome que este job
        sempre usa, sem sufixo."""
        destino = pasta_valida(self.outdir)
        safe = re.sub(r"[^\w\-.]+", "_",
                      f"{Path(job.audio).stem}_{job.opts['aspect'].replace(':', 'x')}")
        return Path(destino) / f"{safe or 'video'}_{job.uid[:8]}.mp4"

    def _destino_video(self, job: Job) -> Path:
        """Nome do MP4 fixo pelo uid do job, não pelo número da fila: job.n
        recomeça em 1 a cada abertura e o vídeo de hoje gravava por cima do de
        ontem feito com o mesmo áudio. O .part do download (dest + ".part")
        herda o uid, então dois jobs nunca escrevem no mesmo arquivo parcial.

        Um job retomado tem o mesmo uid e cai no MESMO nome. Sufixo (_2, _3)
        só quando já existe ali um MP4 completo (mp4_completo), que não pode
        ser apagado. Arquivo quebrado no lugar é trocado pelo download novo
        (que é atômico); o .part que sobrou é reescrito do zero."""
        base = self._nome_base(job)
        dest, i = base, 2
        while dest.exists() and mp4_completo(dest):
            dest = base.with_name(f"{base.stem}_{i}{base.suffix}")
            i += 1
        return dest

    def _baixar_video_lote(self, job, url: str, srt: str = ""):
        """Baixa em thread própria: um download não segura o resto do lote.
        Conta em self._baixando: o logout só solta a trava da retomada depois
        que esses downloads terminam."""
        with self._trava_fila:
            self._baixando += 1

        def work():
            try:
                self._baixar_lote_agora(job, url, srt)
            finally:
                with self._trava_fila:
                    self._baixando -= 1
                self._talvez_soltar_trava()
        threading.Thread(target=work, daemon=True).start()

    def _baixar_lote_agora(self, job, url: str, srt: str = ""):
        """O download de um vídeo do lote (roda na thread de _baixar_video_lote)."""
        try:
            leg = ""
            if job.opts.get("legenda") == "embutida" and job.video_id:
                try:
                    leg = self.api.video_status(job.video_id).get("legendado", "")
                except Exception:
                    leg = ""
            self._baixar_job(job, url, srt, leg)
            job.progress = 1.0
            job.status = f"Pronto → {Path(job.out_path).name}"
            job.done = True
        except DownloadFalhou as e:
            job.download_pendente = True
            job.status = self._aviso_download_pendente(job, str(e))
        except Exception as e:
            # erro fora do download (ex.: pasta de saída sumiu): o vídeo
            # segue pago e em "baixar", então também não é "Falhou"
            gravar_render(job.uid, estado="baixar", erro=erro_curto(e, 300))
            job.download_pendente = True
            job.status = self._aviso_download_pendente(job, erro_curto(e, 120))

    def _run_job(self, job: Job):
        api = self.api
        if api is None:
            raise RuntimeError("sem conexão com a conta")

        def checa():
            # Job enviado (pago) não é cancelado, é interrompido: o vídeo segue
            # na HeyGen e o registro "enviado" é retomado depois. Isso cobre a
            # corrida em que o logout (ou o Cancelar de antes do envio) marcou
            # cancelled enquanto enviar_video ainda estava no ar. Só o Cancelar
            # confirmado pelo usuário num vídeo pago (que apaga o vídeo na
            # HeyGen) encerra como cancelado depois do envio.
            if job.enviado and not job.excluir_na_heygen and (
                    job.interrompido or job.cancelled):
                raise SemAcompanhamento("o acompanhamento parou no logout"
                                        if job.interrompido else
                                        "o cancelamento chegou depois do envio")
            if job.cancelled:
                raise JobCancelado()

        checa()
        if job.retomado:
            # pedido de uma sessão anterior: nada é preparado nem enviado de
            # novo. O saldo de antes se perdeu, então não há custo medido.
            video_id, dur, saldo_antes = job.video_id, job.dur, 0.0
            job.status = "Retomando: conferindo o vídeo na HeyGen..."
        else:
            payload, dur = self._preparar_job(job, {})
            checa()
            motor_job = job.opts.get("motor", ENGINE)
            job.status = (f"Usando o avatar da sua conta no "
                          f"{ENGINE_LABEL.get(motor_job, 'Avatar IV')}..."
                          if job.avatar_pronto else
                          f"Pedindo o vídeo no {ENGINE_LABEL.get(motor_job, motor_job)}..."
                          if motor_job in AVATAR_6
                          else "Enviando a foto para o Avatar IV...")
            saldo_antes = self._saldo_agora()
            try:
                video_id = api.enviar_video(payload)
            except Exception as e:
                self._erro_cru(job, "envio", exc=e, payload=payload)
                if not (payload.get("type") == "image" and motor_job in AVATAR_6
                        and recusa_do_avatar6_na_imagem(e)):
                    raise
                # A HeyGen recusou o Avatar 6 direto da foto (recusa de formato:
                # nada foi criado nem cobrado). Fallback: o caminho antigo,
                # criando o avatar desta foto e renderizando nele. A foto já
                # subida e o áudio são reaproveitados. As próximas fotos desta
                # sessão já vão direto pelo fallback.
                self._a6_foto_direto = False
                job.status = ("A HeyGen não aceitou o Avatar 6 direto da foto; "
                              "criando o avatar desta foto na sua conta...")
                avatar_id = self._avatar_da_foto(
                    job, {job.photo: payload["image"]["asset_id"]})
                checa()
                payload = self._payload_do_job(
                    job, avatar_id=avatar_id,
                    audio_asset=payload["audio_asset_id"])
                saldo_antes = self._saldo_agora()   # sem o débito da criação
                try:
                    video_id = api.enviar_video(payload)
                except Exception as e2:
                    self._erro_cru(job, "envio_pelo_avatar_da_foto", exc=e2,
                                   payload=payload)
                    raise
            job.enviado = True
            job.video_id = video_id
            job.dur = dur
            job.page_url = f"https://app.heygen.com/videos/{video_id}"
            # gravado logo depois do aceite: a partir daqui o vídeo é cobrado,
            # então tem que sobreviver ao app fechar
            gravar_render(job.uid, estado="enviado", video_id=video_id,
                          page=job.page_url, dur=dur, **self._resumo_job(job))

        checa()
        job.status = "Renderizando no HeyGen..."
        job.started = time.time()
        # a API não devolve porcentagem nesta rota; quando ela vier, usamos a
        # real. Sem ela, estimamos pelo tempo típico de render.
        job.eta = 45 + dur * 5.0
        prazo = job.prazo_s or PRAZO_RENDER_S
        url, srt, leg, deadline = "", "", "", time.time() + prazo
        sem_resposta, progresso_antes = 0, job.progress
        while time.time() < deadline:
            checa()
            try:
                # já repete erro passageiro (3 vezes), sem passar do prazo
                info = api.video_status(video_id, prazo=deadline)
            except Exception as e:
                # o vídeo já foi pedido e cobrado: queda de rede, 429 ou 5xx no
                # status não podem virar "Falhou" (o usuário geraria de novo e
                # pagaria duas vezes). Só erro definitivo encerra.
                if tipo_de_erro(e) == "definitivo":
                    # login recusado não diz nada do vídeo: o registro segue
                    # "enviado" e é retomado depois de entrar de novo
                    if not isinstance(e, AuthError):
                        gravar_render(job.uid, estado="falhou",
                                      erro=erro_curto(e, 300))
                    self._erro_cru(job, "status", exc=e)
                    raise
                if not sem_resposta:
                    progresso_antes = job.progress
                sem_resposta += 1
                if sem_resposta >= SEM_RESPOSTA_MAX:
                    raise SemAcompanhamento(
                        f"a HeyGen não respondeu a {sem_resposta} consultas "
                        f"seguidas ({erro_curto(e, 50)})") from None
                espera = min(60, 5 * sem_resposta, max(0.0, deadline - time.time()))
                job.progress = None
                job.status = (f"Sem resposta da HeyGen ({erro_curto(e, 50)}). O "
                              "vídeo segue sendo feito lá; nova consulta em "
                              f"{int(espera)} s · {sem_resposta}/{SEM_RESPOSTA_MAX}")
                time.sleep(espera)
                continue
            if sem_resposta:
                # a consulta voltou: a barra volta ao que era antes da queda
                job.progress, sem_resposta = progresso_antes, 0
            if info["status"] == "completed" and info["url"]:
                url, srt = info["url"], info.get("srt", "")
                leg = info.get("legendado", "")
                job.progress = 1.0
                # registra aqui: a partir deste ponto o crédito já foi cobrado,
                # mesmo que o download local falhe depois. Job retomado depois
                # de "baixar" já foi anotado: não conta duas vezes.
                if not job.uso_registrado:
                    # sem o saldo de antes (job retomado, ou a leitura do saldo
                    # falhou no envio) não existe medida: custo 0 e nada de
                    # aprender taxa com um número que não foi medido
                    medido = saldo_antes > 0
                    job.custo_real = (self._custo_medido(saldo_antes)
                                      if medido else 0.0)
                    motor = job.opts.get("motor", ENGINE)
                    com_motion = bool(job.opts["motion"])
                    look_video = job.opts.get("look_video", False)
                    medidas = self.cfg.setdefault("taxas_medidas", {})
                    previsto = credits_for(dur, com_motion, look_video, motor,
                                           medidas)
                    if motor in AVATAR_6 and medido:
                        # sem preço publicado: este render vira a régua dos
                        # próximos
                        aprender_taxa(medidas, motor, look_video, com_motion,
                                      job.custo_real, dur)
                    self._registrar_uso(job, dur, previsto, real=job.custo_real)
                gravar_render(job.uid, estado="baixar")
                break
            if info["status"] in ("failed", "error"):
                gravar_render(job.uid, estado="falhou",
                              erro=str(info["error"] or "render falhou")[:300])
                # a resposta inteira do status (failure_code, failure_message
                # e o resto), não só a mensagem que vai para a tela
                self._erro_cru(job, "render", bruto=info.get("bruto"))
                falha = RuntimeError(info["error"] or "render falhou")
                falha._cru_registrado = True
                raise falha
            decorrido = time.time() - job.started
            if info.get("page") and not job.page_url:
                job.page_url = str(info["page"])
            if info.get("progress"):
                job.progress = min(0.99, float(info["progress"]) / 100.0)
                job.status = f"Renderizando · {fmt_time(decorrido)} decorridos"
            else:
                # sem porcentagem: só o tempo e uma barra em movimento
                job.progress = None
                extra = ("" if decorrido < job.eta
                         else "  ·  está demorando mais que o normal")
                job.status = (f"Renderizando ({info['status']}) · "
                              f"{fmt_time(decorrido)} decorridos{extra}")
            time.sleep(5)
        if not url:
            # não falhou, só não terminou: o vídeo segue pago e rendendo na
            # HeyGen; o registro fica "enviado" e o worker agenda outra
            # conferência
            raise PrazoEsgotado(f"a HeyGen ainda não terminou depois de "
                                f"{int(prazo // 60)} min")

        self._baixar_job(job, url, srt, leg)

    def _baixar_job(self, job: Job, url: str, srt: str = "", leg: str = ""):
        """Baixa o MP4 (e o SRT e o legendado) de um vídeo já pronto e pago.

        Até DOWNLOAD_TENTATIVAS vezes; entre uma e outra pede um link novo à
        HeyGen, porque o link assinado vence (docs video-details.md). Se nada
        der certo levanta DownloadFalhou: o registro fica em "baixar" e o app
        baixa de novo ao reabrir, sem render novo.

        Se o nome deste job (que leva o uid) já tem um MP4 completo, o vídeo
        já chegou numa tentativa anterior (ex.: o app caiu entre o download e
        o registro "pronto"): marca pronto sem baixar de novo."""
        try:
            base = self._nome_base(job)
            if base.exists() and mp4_completo(base):
                job.out_path = str(base)
                if not base.with_suffix(".srt").exists():
                    self._baixar_srt(srt, base)
                legendado = base.with_name(base.stem + "_legendado" + base.suffix)
                if not legendado.exists():
                    self._baixar_legendado(job, base, url, leg)
                gravar_render(job.uid, estado="pronto", saida=str(base), erro="")
                return
            dest = self._destino_video(job)
        except Exception as e:            # pasta de saída sumiu ou sem permissão
            gravar_render(job.uid, estado="baixar", erro=erro_curto(e, 300))
            raise DownloadFalhou(erro_curto(e, 120)) from None
        ultimo: Exception | None = None
        for tentativa in range(1, DOWNLOAD_TENTATIVAS + 1):
            job.status = "Baixando o MP4..." + (
                f" (tentativa {tentativa} de {DOWNLOAD_TENTATIVAS})"
                if tentativa > 1 else "")
            try:
                download(url, str(dest))
                ultimo = None
                break
            except Exception as e:
                ultimo = e
                if tentativa == DOWNLOAD_TENTATIVAS:
                    break
                time.sleep(5 * tentativa)
                try:
                    if self.api and job.video_id:
                        novo = self.api.video_status(job.video_id)
                        url = novo.get("url") or url
                        srt = novo.get("srt") or srt
                        leg = novo.get("legendado") or leg
                except Exception:
                    pass                  # fica com o link que já tinha
        if ultimo is not None:
            gravar_render(job.uid, estado="baixar", erro=erro_curto(ultimo, 300))
            raise DownloadFalhou(erro_curto(ultimo, 120)) from None
        job.out_path = str(dest)
        self._baixar_srt(srt, dest)
        self._baixar_legendado(job, dest, url, leg)
        gravar_render(job.uid, estado="pronto", saida=str(dest), erro="")

    @staticmethod
    def _aviso_download_pendente(job: Job, motivo: str) -> str:
        return (f"Renderizou (já cobrado), mas o download não chegou: {motivo}. "
                "Não gere de novo: o app baixa outra vez ao reabrir, sem custo, "
                "ou abra pelo botão HeyGen")

    def _resumo_job(self, job: Job) -> dict:
        """O que vai para renders.json: o bastante para retomar sem a tela."""
        return {"n": job.n, "audio": job.audio, "foto": job.photo,
                "label": job.label, "opts": job.opts,
                "avatar": job.avatar_pronto, "chave": job.chave}

    def _retomar_pendentes(self):
        """Volta a acompanhar os vídeos já pedidos (e cobrados) que não chegaram
        ao disco: app fechado no meio, rede fora, sem acompanhamento. Nada é
        preparado nem enviado de novo: só consulta o status e baixa. Roda uma
        vez por sessão, depois do login."""
        if self._retomada_feita or not self.api:
            return
        self._retomada_feita = True
        with self._trava_fila:
            # login de novo antes da fila parar: a trava fica com esta janela
            self._soltar_pendente = False
        if not pegar_trava_retomada():
            # outra janela do app já cuida dos vídeos pedidos: esta não mexe
            self._say("Outra janela do app já está acompanhando os vídeos "
                      "pedidos; esta não retoma nada.")
            return
        agora = time.time()
        # Job desta sessão que parou (logout, sem resposta, download pendente)
        # é retomado como os outros. Job ainda rodando fica de fora: dois
        # acompanhando o mesmo vídeo baixariam no mesmo .part.
        ativos = {j.uid for j in self.jobs
                  if not (j.done or j.failed or j.parado)}
        novos = []
        regs = sorted(ler_renders().items(), key=lambda kv: kv[1].get("ts", 0))
        for uid, r in regs:
            estado = r.get("estado")
            if (uid in ativos or estado not in ("enviado", "baixar")
                    or not r.get("video_id")
                    or agora - float(r.get("ts", 0)) > RETOMAR_MAX_S):
                continue
            opts = dict(r.get("opts") or {})
            opts.setdefault("aspect", "16:9")
            opts.setdefault("resolution", "1080p")
            opts.setdefault("motion", "")
            self.job_n += 1
            novos.append(Job(
                n=self.job_n, photo=r.get("foto", ""), audio=r.get("audio", ""),
                opts=opts, avatar_pronto=r.get("avatar", ""),
                label=r.get("label", ""), uid=uid, chave=r.get("chave", ""),
                video_id=r["video_id"],
                page_url=r.get("page", ""), enviado=True, retomado=True,
                dur=float(r.get("dur", 0) or 0),
                uso_registrado=(estado == "baixar"),
                status="Retomando um vídeo já pedido (sem custo novo)..."))
        # o card parado desta sessão dá lugar ao retomado: sem isso ele ficava
        # âmbar e contado como parado até fechar o app
        retomados = {j.uid for j in novos}
        for velho in [j for j in self.jobs if j.uid in retomados and j.parado]:
            self.jobs.remove(velho)
            if velho.row:
                try:
                    velho.row[0].destroy()
                except Exception:
                    pass
        for j in novos:
            self.jobs.append(j)
            self._add_job_row(j)
            self.q.put(j)
        if novos:
            self.q_empty.pack_forget()
            self._say(f"{len(novos)} vídeo(s) já pedidos voltaram para a fila: "
                      "só acompanhar e baixar, sem custo novo.")

    def _baixar_legendado(self, job, dest: Path, url: str, leg: str):
        """Com a legenda embutida, a HeyGen pode devolver à parte uma versão com
        a legenda queimada (captioned_video_url). Salva as duas, com e sem
        legenda; se vierem iguais, fica só uma."""
        if job.opts.get("legenda") != "embutida" or not leg or leg == url:
            return
        alvo = dest.with_name(dest.stem + "_legendado" + dest.suffix)
        try:
            download(leg, str(alvo))
            import hashlib

            def sha(p):
                h = hashlib.sha256()
                with open(p, "rb") as f:
                    for bloco in iter(lambda: f.read(1 << 20), b""):
                        h.update(bloco)
                return h.hexdigest()
            if alvo.stat().st_size == dest.stat().st_size and sha(alvo) == sha(dest):
                alvo.unlink()
        except Exception:
            pass

    @staticmethod
    def _baixar_srt(srt_url: str, dest_mp4: Path):
        """A legenda vem de graça com o vídeo; salva ao lado, com o mesmo nome."""
        if not srt_url:
            return
        try:
            download(srt_url, str(dest_mp4.with_suffix(".srt")), timeout=120)
        except Exception:
            pass

    # ---------------------------------------------------------------------
    #  VSL — lógica
    # ---------------------------------------------------------------------
    def _vsl_checar_ambiente(self):
        self.vsl_env = VslEnv()
        env = self.vsl_env
        if env.ok:
            self.vsl_install.pack_forget()
            return
        if env.skill is None:
            texto = ("A pasta vsl-term-swap, que vem dentro do pacote do app, não "
                     "foi encontrada. Abra o instalador de novo (o .app no Mac ou o "
                     f".bat no Windows), ou copie a pasta para {VSL_SKILL_DIRS[0]}.")
            self.vsl_install_btn.pack_forget()
        else:
            texto = ("Falta: " + ", ".join(env.faltando) + ". O instalador baixa "
                     "o motor de voz, o transcritor e o modelo (~3 GB na primeira "
                     "vez). Precisa do Homebrew instalado.")
            self.vsl_install_btn.pack(anchor="w", padx=14, pady=(8, 12))
        self.vsl_install_txt.configure(text=texto)
        self.vsl_install.pack(fill="x", pady=4, after=self.vsl_view.winfo_children()[0])

    def _vsl_instalar(self):
        if self.vsl_runner is not None or self.vsl_fase in (1, 3):
            return
        env = self.vsl_env
        self.vsl_install_btn.configure(state="disabled", text="  Instalando...")
        self._vsl_reset_steps()
        self.vsl_prog_card.pack(fill="x", pady=4)
        if not self._vsl_log_aberto:
            self._vsl_toggle_log()
        self._vsl_log_clear()

        def work():
            try:
                # VTS_PKG_DIR: o instalador do Windows procura o ffmpeg-win.zip
                # que vem no pacote, ao lado da pasta da skill
                ambiente = dict(os.environ, PATH=vsl_path())
                if env.skill is not None:
                    ambiente["VTS_PKG_DIR"] = str(env.skill.parent)
                proc = subprocess.Popen(
                    env.setup_cmd(), stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                    errors="replace", stdin=subprocess.DEVNULL,
                    env=ambiente, **opcoes_processo())
                for linha in proc.stdout:
                    self.after(0, lambda l=linha.rstrip(): self._vsl_log_add(l))
                rc = proc.wait()
            except Exception as exc:
                rc = 1
                self.after(0, lambda m=str(exc): self._vsl_log_add(f"erro: {m}"))

            def fim():
                self.vsl_install_btn.configure(
                    state="normal", text="  Instalar ambiente (alguns minutos)")
                self._vsl_checar_ambiente()
                if rc == 0 and self.vsl_env.ok:
                    self.vsl_status.configure(text="Ambiente pronto.", text_color=GREEN)
                else:
                    self.vsl_status.configure(
                        text="A instalação não terminou. Veja os detalhes acima "
                             "ou rode scripts/setup.sh no Terminal.",
                        text_color=RED)
            self.after(0, fim)

        threading.Thread(target=work, daemon=True).start()

    def _vsl_pick_src(self):
        p = filedialog.askopenfilename(
            title="Áudio (ou vídeo) da VSL",
            filetypes=[("Áudio ou vídeo", " ".join(f"*{e}" for e in VSL_EXT))])
        if p:
            self._vsl_set_src(p)

    def _vsl_set_src(self, p: str):
        self.vsl_src = p
        self.vsl_name.configure(text=Path(p).name)
        dur = FF.duration(p)
        self.vsl_meta.configure(
            text=f"{fmt_time(dur)} · pronto para analisar" if dur
            else "pronto para analisar")
        self._vsl_set_state(0)
        self.vsl_status.configure(text="", text_color=TXT_DIM)

    def _vsl_set_state(self, fase: int):
        self.vsl_fase = fase
        ocupado = fase in (1, 3)
        pares = [(a, b) for a, b in self._vsl_pares() if a and b]
        pode = bool(self.vsl_src) and bool(pares) and self.vsl_env.ok
        if fase == 1:
            self.vsl_go_btn.configure(state="disabled", text="  Analisando...")
        elif fase == 3:
            self.vsl_go_btn.configure(state="disabled", text="  Gerando...")
        else:
            self.vsl_go_btn.configure(
                state="normal" if pode else "disabled",
                text="  Analisar de novo" if fase in (2, 4) else "  Analisar")
        if ocupado:
            self.vsl_cancel_btn.pack(side="left", padx=(8, 0))
        else:
            self.vsl_cancel_btn.pack_forget()
        # cartões que dependem da fase
        self.vsl_prog_card.pack_forget()
        self.vsl_review_card.pack_forget()
        self.vsl_result_card.pack_forget()
        if fase >= 1:
            self.vsl_prog_card.pack(fill="x", pady=4)
        if fase in (2, 3):
            self.vsl_review_card.pack(fill="x", pady=4)
            self.vsl_gen_btn.configure(state="disabled" if fase == 3 else "normal")
        if fase == 4:
            self.vsl_result_card.pack(fill="x", pady=4)
        self.after(20, self._ajustar_rolagem_suave)

    # -- quanto cada etapa levou: fica na tela até o fim, e no fim vem o total --
    def _vsl_tempos_arq(self):
        w = getattr(self, "vsl_work", None)
        return (Path(w) / "tempos_etapas.json") if w else None

    def _vsl_tempos_ler(self) -> dict:
        """Tempos já gastos nesta pasta de trabalho (análise reaproveitada, app
        reaberto, "Analisar de novo"): continuam valendo."""
        try:
            d = json.loads(self._vsl_tempos_arq().read_text("utf-8"))
            validas = dict(VSL_ETAPAS)
            return {k: float(v) for k, v in d.items() if k in validas and float(v) >= 0}
        except Exception:
            return {}

    def _vsl_tempos_salvar(self):
        arq = self._vsl_tempos_arq()
        try:
            if arq is not None and arq.parent.is_dir():
                arq.write_text(json.dumps({k: round(v, 1) for k, v in self._vsl_dur.items()}),
                               "utf-8")
        except Exception:
            pass

    def _vsl_levou(self, chave: str) -> float:
        t = self._vsl_dur.get(chave, 0.0)
        if chave in self._vsl_t0:
            t += time.time() - self._vsl_t0[chave]
        return t

    def _vsl_tempo_txt(self, chave: str, rodando: bool = False) -> str:
        if chave not in self._vsl_dur and chave not in self._vsl_t0:
            return ""                                   # a etapa não rodou
        t = self._vsl_levou(chave)
        if t < 1:
            return "" if rodando else "  ·  menos de 1 s"
        return ("  " if rodando else "  ·  ") + fmt_dur(t)

    def _vsl_total_mostrar(self):
        total = sum(self._vsl_levou(k) for k in set(self._vsl_dur) | set(self._vsl_t0))
        try:
            if total < 1:
                self.vsl_tempo_total.configure(text="")
            elif self._vsl_fim_total:
                self.vsl_tempo_total.configure(text=f"Tempo total: {fmt_dur(total)}",
                                               text_color=GREEN)
            else:
                self.vsl_tempo_total.configure(text=f"Tempo até agora: {fmt_dur(total)}",
                                               text_color=TXT_DIM)
        except Exception:
            pass

    def _vsl_tique(self):
        """Uma vez por segundo enquanto alguma etapa roda: o tempo dela anda."""
        self._vsl_tique_id = None
        if not self._vsl_t0:
            return
        nomes = dict(VSL_ETAPAS)
        for chave in list(self._vsl_t0):
            _ic, lb = self.vsl_steps.get(chave, (None, None))
            if lb is not None:
                lb.configure(text=nomes[chave] + "…" + self._vsl_tempo_txt(chave, True))
        self._vsl_total_mostrar()
        self._vsl_tique_id = self.after(1000, self._vsl_tique)

    def _vsl_fechar_tempos(self, fim: bool = False):
        """Fecha a conta das etapas que ainda estavam correndo (erro,
        cancelamento) e, com `fim`, troca "até agora" por "Tempo total"."""
        if not hasattr(self, "_vsl_t0"):
            return
        nomes = dict(VSL_ETAPAS)
        for chave in list(self._vsl_t0):
            self._vsl_dur[chave] = (self._vsl_dur.get(chave, 0.0)
                                    + time.time() - self._vsl_t0.pop(chave))
            _ic, lb = self.vsl_steps.get(chave, (None, None))
            if lb is not None:
                lb.configure(text=nomes[chave] + self._vsl_tempo_txt(chave))
        self._vsl_tempos_salvar()
        self._vsl_fim_total = fim
        self._vsl_total_mostrar()

    def _vsl_reset_steps(self, manter: bool = False):
        """`manter`: a pasta de trabalho é a mesma (só o plano muda): os tempos
        que as etapas já levaram continuam na tela."""
        self._vsl_t0 = {}
        self._vsl_dur = self._vsl_tempos_ler() if manter else {}
        self._vsl_fim_total = False
        nomes = dict(VSL_ETAPAS)
        for chave, (ic, lb) in self.vsl_steps.items():
            ic.configure(image=icon("loader", 13, OFF))
            lb.configure(text=nomes.get(chave, "") + self._vsl_tempo_txt(chave), text_color=OFF)
        self._vsl_total_mostrar()
        self.vsl_bar.configure(mode="determinate")
        self.vsl_bar.set(0)

    def _vsl_log_clear(self):
        self.vsl_log.configure(state="normal")
        self.vsl_log.delete("1.0", "end")
        self.vsl_log.configure(state="disabled")

    def _vsl_log_add(self, linha: str):
        try:
            self.vsl_log.configure(state="normal")
            self.vsl_log.insert("end", linha + "\n")
            # mantém só o fim: o log de uma VSL longa passa de milhares de linhas
            total = int(self.vsl_log.index("end-1c").split(".")[0])
            if total > 600:
                self.vsl_log.delete("1.0", f"{total - 400}.0")
            self.vsl_log.see("end")
            self.vsl_log.configure(state="disabled")
        except Exception:
            pass

    def _vsl_on_step(self, chave: str, estado: str, detalhe: str):
        ic, lb = self.vsl_steps.get(chave, (None, None))
        if ic is None:
            return
        nome = dict(VSL_ETAPAS)[chave]
        # quanto cada etapa levou (uma etapa pode rodar em mais de um pedaço:
        # os tempos somam)
        if not hasattr(self, "_vsl_t0"):
            self._vsl_t0, self._vsl_dur = {}, {}
            self._vsl_fim_total, self._vsl_tique_id = False, None
        if estado == "run":
            self._vsl_t0[chave] = time.time()
            self._vsl_fim_total = False
            if self._vsl_tique_id is None:
                self._vsl_tique_id = self.after(1000, self._vsl_tique)
        elif chave in self._vsl_t0:
            self._vsl_dur[chave] = (self._vsl_dur.get(chave, 0.0)
                                    + time.time() - self._vsl_t0.pop(chave))
            self._vsl_tempos_salvar()
        tempo = self._vsl_tempo_txt(chave)
        self._vsl_total_mostrar()
        if estado == "run":
            ic.configure(image=icon("loader", 13, CYAN))
            lb.configure(text=nome + "…" + self._vsl_tempo_txt(chave, True), text_color=TXT)
            self.vsl_status.configure(text=nome + "…", text_color=TXT_DIM)
            if chave in ("separar", "transcrever", "gerar"):
                self.vsl_bar.configure(mode="indeterminate")
                self.vsl_bar.start()
        elif estado == "ok":
            ic.configure(image=icon("check", 13, GREEN))
            lb.configure(text=nome + tempo, text_color=TXT_DIM)
        elif estado == "skip":
            ic.configure(image=icon("check", 13, OFF))
            lb.configure(text=(f"{nome} · {detalhe}" if detalhe else nome) + tempo,
                         text_color=OFF)
        elif estado == "fail":
            ic.configure(image=icon("warn", 13, RED))
            lb.configure(text=nome + tempo, text_color=RED)
        if estado != "run":
            try:
                self.vsl_bar.stop()
                self.vsl_bar.configure(mode="determinate")
            except Exception:
                pass

    def _vsl_on_progress(self, frac):
        try:
            if frac is None:
                self.vsl_bar.configure(mode="indeterminate")
                self.vsl_bar.start()
            else:
                self.vsl_bar.stop()
                self.vsl_bar.configure(mode="determinate")
                self.vsl_bar.set(max(0.0, min(1.0, float(frac))))
                self.vsl_status.configure(
                    text=f"Regravando as frases alteradas · {int(frac * 100)}%",
                    text_color=TXT_DIM)
        except Exception:
            pass

    def _vsl_novo_runner(self) -> VslRunner:
        pares = [(a, b) for a, b in self._vsl_pares() if a and b]
        return VslRunner(
            self.vsl_env, self.vsl_work, self.vsl_src, self.cfg["vsl_lang"],
            bool(self.vsl_music.get()), montar_swaps(pares, self.vsl_overrides,
                                                     self.vsl_variantes,
                                                     self._vsl_falados()),
            self.outdir,
            on_step=lambda c, e, d: self.after(0, lambda: self._vsl_on_step(c, e, d)),
            on_log=lambda l: self.after(0, lambda: self._vsl_log_add(l)),
            on_progress=lambda f: self.after(0, lambda: self._vsl_on_progress(f)),
            on_done=lambda r, e: self.after(0, lambda: self._vsl_on_done(r, e)))

    def _vsl_analisar(self):
        if self.vsl_fase in (1, 3):
            return
        if not self.vsl_env.ok:
            self._vsl_checar_ambiente()
            if not self.vsl_env.ok:
                self.vsl_status.configure(text="Instale o ambiente primeiro.",
                                          text_color=RED)
                return
        if not self.vsl_src or not os.path.exists(self.vsl_src):
            self.vsl_status.configure(text="Escolha o áudio da VSL.", text_color=RED)
            return
        self._vsl_save_rows()
        pares = [(a, b) for a, b in self._vsl_pares() if a and b]
        if not pares:
            self.vsl_status.configure(
                text="Preencha pelo menos uma troca completa (antiga → nova).",
                text_color=RED)
            return
        try:
            self.outdir = pasta_valida(self.outdir)
        except RuntimeError as exc:
            self.vsl_status.configure(text=str(exc), text_color=RED)
            return
        assinatura = (self.vsl_src, self.cfg["vsl_lang"], bool(self.vsl_music.get()))
        rapido = (self.vsl_analise == assinatura and self.vsl_work is not None
                  and (self.vsl_work / "words_all.json").exists()
                  and (self.vsl_work / "preflight.json").exists())
        if not rapido:
            # análise feita antes (app fechado no meio): reaproveita em vez de
            # separar e transcrever tudo de novo; as frases já boas também ficam
            antiga = self._vsl_achar_analise(assinatura)
            if antiga is not None:
                self.vsl_work = antiga
                self.vsl_analise = assinatura
                rapido = True
            else:
                stem = re.sub(r"[^\w\-.]+", "_", Path(self.vsl_src).stem)[:40] or "vsl"
                self.vsl_work = (Path(self.outdir) / "VSL"
                                 / f"{stem}_{time.strftime('%Y%m%d_%H%M%S')}")
            self.vsl_overrides = {}
            self.vsl_variantes = []
        self._vsl_reset_steps(manter=rapido)
        self._vsl_log_clear()
        self.vsl_resultado = {}
        self.vsl_runner = self._vsl_novo_runner()
        self.vsl_runner_fase = 3 if rapido else 1
        self._vsl_set_state(1)
        self.vsl_status.configure(
            text="Refazendo o plano com as trocas novas..." if rapido else
            "Analisando. A separação e a transcrição levam alguns minutos numa "
            "VSL longa.", text_color=TXT_DIM)
        self.vsl_runner.start(self.vsl_runner_fase)

    @staticmethod
    def _vsl_marca_fonte(src: str) -> dict:
        st = os.stat(src)
        return {"src": str(Path(src).resolve()), "size": st.st_size, "mtime": int(st.st_mtime)}

    def _vsl_achar_analise(self, assinatura) -> Path | None:
        """Pasta de uma análise completa deste mesmo áudio (mesmo idioma e mesma
        opção de música). Pergunta antes de usar."""
        src, lang, music = assinatura
        stem = re.sub(r"[^\w\-.]+", "_", Path(src).stem)[:40] or "vsl"
        # a análise pode ter sido feita com OUTRA pasta de saída: procura na
        # atual, ao lado do vídeo, nas pastas já usadas e em */VSL da Área de
        # Trabalho/Documentos/Downloads (até 3 níveis)
        bases = [Path(self.outdir) / "VSL", Path(src).parent / "VSL",
                 Path(src).parent.parent / "VSL"]
        bases += [Path(b) for b in (self.cfg.get("vsl_pastas") or [])]
        for raiz in ("Desktop", "Documents", "Downloads", "OneDrive/Desktop",
                     "OneDrive/Área de Trabalho"):
            r_ = Path.home() / raiz
            for nivel in ("VSL", "*/VSL", "*/*/VSL", "*/*/*/VSL"):
                try:
                    bases += list(r_.glob(nivel))
                except Exception:
                    pass
        vistos, pastas = set(), []
        for b in bases:
            try:
                for d in b.glob(f"{glob.escape(stem)}_*"):
                    k = str(d.resolve()).lower()
                    if k not in vistos and d.is_dir():
                        vistos.add(k)
                        pastas.append(d)
            except Exception:
                pass
        # mais recente primeiro (o nome termina em _AAAAMMDD_HHMMSS)
        pastas.sort(key=lambda d: d.name[-15:], reverse=True)
        try:
            marca = self._vsl_marca_fonte(src)
        except OSError:
            return None
        for d in pastas:
            if not ((d / "words_all.json").exists() and (d / "preflight.json").exists()
                    and (d / "units.json").exists()):
                continue
            try:
                info = json.loads((d / "analise_app.json").read_text("utf-8"))
                if (info.get("fonte") != marca or info.get("lang") != lang
                        or bool(info.get("music")) != bool(music)):
                    continue
                # análise feita antes da correção da transcrição (frases de
                # minutos emendadas, menções do nome puladas): não reaproveita
                if int(info.get("versao", 1)) != VSL_ANALISE_VERSAO:
                    continue
            except FileNotFoundError:
                continue                     # pasta de versão antiga: analisa de novo
            except Exception:
                continue
            quando = time.strftime("%d/%m %H:%M", time.localtime(d.stat().st_mtime))
            if messagebox.askyesno(
                    APP_NAME, f"Este áudio já foi analisado ({quando}).\n\nUsar essa "
                    "análise? Leva segundos em vez de minutos, e as frases que já ficaram "
                    "boas não são regravadas.\n\nNão = analisar tudo do zero.", parent=self):
                return d
            return None
        return None

    def _vsl_gerar(self):
        if self.vsl_fase != 2 or self.vsl_runner is None:
            return
        pendente = ({a.lower() for a, _ in self._vsl_variantes_marcadas()}
                    - {a.lower() for a, _ in self.vsl_variantes})
        if pendente:
            if messagebox.askyesno(APP_NAME, "Há grafias do nome antigo marcadas que ainda "
                                   "não entraram no plano. Aplicar antes de gerar?\n\n"
                                   + "\n".join(sorted(pendente)), parent=self):
                self._vsl_aplicar_variantes()
                return
        if not self._vsl_config_voz(True):
            return
        self.vsl_runner_fase = 2
        self._vsl_set_state(3)
        self.vsl_status.configure(text="Regravando as frases alteradas...",
                                  text_color=TXT_DIM)
        self.vsl_runner.start(2)

    def _vsl_rodar(self, fase: int, texto: str):
        self.vsl_runner_fase = fase
        self._vsl_set_state(3)
        self.vsl_status.configure(text=texto, text_color=TXT_DIM)
        self.vsl_runner.start(fase)

    def _vsl_mostrar_problemas(self):
        """Frases que a conferência reprovou: ouvir e decidir, em vez de perder
        a geração inteira por causa de uma palavra que o transcritor escreve
        diferente (marca nova quase sempre)."""
        r = self.vsl_runner
        if r is None:
            return
        work, probs, parada = r.work, list(r.problemas), r.parada
        cont: dict = {}
        for p_ in probs:
            for w in {str(x).lower() for x in p_.get("faltou") or []
                      if not str(x).startswith("(")}:
                cont[w] = cont.get(w, 0) + 1
        palavra = (parada or {}).get("palavra") or ""
        if not palavra and cont:
            w, n = max(cont.items(), key=lambda x: x[1])
            if n >= max(2, 0.6 * len(probs)):
                palavra = w

        jan = ctk.CTkToplevel(self, fg_color=BG)
        jan.title("Frases para ouvir")
        jan.transient(self)
        jan.geometry("780x620")
        if parada:
            topo = (f"Parei depois de {parada.get('feitas')} de {parada.get('total')} frases: "
                    f"a conferência não achou “{palavra}” em quase todas. Assim você não "
                    "espera horas por um problema que se repete.")
        else:
            topo = (f"{len(probs)} frase(s) foram regravadas, mas a conferência acha que falta "
                    "palavra nelas. Muitas vezes a palavra está lá e é o transcritor que "
                    "escreve diferente.")
        ctk.CTkLabel(jan, text=topo, text_color=AMBER, wraplength=740, justify="left",
                     anchor="w", font=ctk.CTkFont(size=13, weight="bold")
                     ).pack(fill="x", padx=16, pady=(14, 4))
        ctk.CTkLabel(jan, text="Ouça. Ruins: “Refazer só essas” regrava só elas, com "
                     "tentativas novas (pode clicar de novo se alguma continuar ruim). "
                     "Boas: “está bom: terminar”.",
                     text_color=TXT_DIM, wraplength=740, justify="left", anchor="w",
                     font=ctk.CTkFont(size=12)).pack(fill="x", padx=16, pady=(0, 8))
        lista = ctk.CTkScrollableFrame(jan, fg_color=GLASS_3)
        lista.pack(fill="both", expand=True, padx=16)
        for p_ in probs:
            linha = ctk.CTkFrame(lista, fg_color="transparent")
            linha.pack(fill="x", pady=3)
            wav = work / "gen" / f"{p_.get('u', '')}.wav"
            ctk.CTkButton(linha, text="▶ Ouvir", width=74, fg_color=ACCENT,
                          hover_color=ACCENT_HOVER, text_color=INK,
                          state="normal" if wav.exists() else "disabled",
                          command=lambda w_=str(wav): abrir_arquivo(w_)).pack(side="left")
            falt = ", ".join(str(x) for x in p_.get("faltou") or [])
            ctk.CTkLabel(linha, text=f"{str(p_.get('texto', ''))[:110]}\nfaltou: {falt}",
                         text_color=TXT, justify="left", anchor="w", wraplength=620,
                         font=ctk.CTkFont(size=11)).pack(side="left", padx=8, fill="x")

        bar = ctk.CTkFrame(jan, fg_color="transparent")
        bar.pack(fill="x", padx=16, pady=12)

        def fechar():
            try:
                jan.grab_release()
            except Exception:
                pass
            jan.destroy()

        def palavra_esta_la():
            fechar()
            if palavra and palavra not in r.ignorar:
                r.ignorar.append(palavra)
            self._vsl_rodar(2, f"Continuando sem cobrar “{palavra}”. Só as frases que faltam "
                               "(ou com outro problema) são regravadas...")

        def aceitar():
            fechar()
            self._vsl_rodar(4, "Emendando as frases como estão...")

        def refazer():
            fechar()
            r.rodada += 1
            self._vsl_rodar(2, f"Regravando só as {len(probs)} frase(s) reprovadas, com "
                               "tentativas novas. As que ficaram boas não são mexidas...")

        # frases com tempo impossível na transcrição (ex.: 0.3 s para 25 sílabas):
        # refazer não adianta; a saída é pular e manter o áudio original nelas
        errados, longas = [], []
        try:
            uni = {f"u_{x['a']}_{x['b']}": x for x in
                   json.loads((work / "units.json").read_text("utf-8"))}
        except Exception:
            uni = {}
        for p_ in probs:
            x = uni.get(p_.get("u"))
            if p_.get("longa"):
                longas.append(p_)
            elif p_.get("tempo_errado") or (x and (x["end"] - x["start"]) > 0 and
                                            int(x.get("syl_novo") or 0)
                                            / (x["end"] - x["start"]) > 12):
                errados.append(p_)

        def pular():
            fechar()
            segs = {}
            try:
                txt = (work / "transcript.srt").read_text("utf-8").strip()
                for blk in re.split(r"\n\s*\n", txt):
                    L = blk.strip().split("\n")
                    if len(L) >= 3 and L[0].strip().isdigit():
                        segs[int(L[0])] = " ".join(L[2:]).strip()
            except Exception:
                pass
            n = 0
            for p_ in errados + longas:
                m = re.match(r"u_(\d+)_(\d+)$", str(p_.get("u")))
                if not m:
                    continue
                for k in range(int(m.group(1)), int(m.group(2)) + 1):
                    if k in segs:
                        self.vsl_overrides[segs[k]] = segs[k]   # sem troca = áudio original
                        n += 1
            if not n:
                messagebox.showerror(APP_NAME, "Não consegui achar essas frases na "
                                     "transcrição.", parent=self)
                return
            self._vsl_analisar()
            self.vsl_status.configure(
                text=f"{len(errados) + len(longas)} frase(s) puladas (ficam com o áudio "
                     "original — ouça esse ponto no final). Refazendo o plano; depois "
                     "clique em “Gerar áudio novo”.", text_color=TXT_DIM)

        def corrigir():
            fechar()
            r.retempo_units = [str(p_.get("u")) for p_ in errados]
            self._vsl_rodar(5, f"Corrigindo o tempo de {len(errados)} frase(s): transcrevo de "
                               "novo só aquele trecho e regravo. As frases boas não são "
                               "mexidas...")

        if errados:
            ctk.CTkLabel(jan, text=f"{len(errados)} frase(s) estão com o tempo errado na "
                         "transcrição (menos de 1 segundo para a frase inteira). Refazer não "
                         "resolve. “Corrigir o tempo” acha o tempo certo e regrava; se a "
                         "frase nem é falada ali, mantém o áudio original.",
                         text_color=RED, wraplength=740, justify="left", anchor="w",
                         font=ctk.CTkFont(size=12, weight="bold")
                         ).pack(fill="x", padx=16, pady=(0, 4), before=bar)
            ctk.CTkButton(bar, text=f"Corrigir o tempo ({len(errados)})",
                          fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=INK,
                          command=corrigir).pack(side="left", padx=(0, 8))
        if longas:
            ctk.CTkLabel(jan, text=f"{len(longas)} trecho(s) têm mais de 40 segundos seguidos sem "
                         "fim de frase na transcrição. O motor de voz não grava um trecho desse "
                         "tamanho de uma vez (tentar derruba o motor e pode travar a placa de "
                         "vídeo). Refazer não resolve: “Pular” mantém o áudio original neles.",
                         text_color=RED, wraplength=740, justify="left", anchor="w",
                         font=ctk.CTkFont(size=12, weight="bold")
                         ).pack(fill="x", padx=16, pady=(0, 4), before=bar)
        if errados or longas:
            ctk.CTkButton(bar, text=f"Pular ({len(errados) + len(longas)})",
                          fg_color=GLASS_3 if errados else ACCENT,
                          hover_color=BORDER if errados else ACCENT_HOVER,
                          text_color=TXT if errados else INK, width=100,
                          command=pular).pack(side="left", padx=(0, 8))
        if len(errados) + len(longas) < len(probs):
            ctk.CTkButton(bar, text=f"Refazer só essas ({len(probs) - len(errados) - len(longas)})",
                          fg_color=GLASS_3 if (errados or longas) else ACCENT,
                          hover_color=BORDER if (errados or longas) else ACCENT_HOVER,
                          text_color=TXT if (errados or longas) else INK,
                          command=refazer).pack(side="left", padx=(0, 8))

        if palavra:
            ctk.CTkButton(bar, text=f"“{palavra}” está lá: continuar", fg_color=GLASS_3,
                          hover_color=BORDER, text_color=TXT,
                          command=palavra_esta_la).pack(side="left")
        if not parada and not errados and not longas:
            ctk.CTkButton(bar, text="Ouvi, está bom: terminar", fg_color=GLASS_3,
                          hover_color=BORDER, text_color=TXT,
                          command=aceitar).pack(side="left", padx=8)
        ctk.CTkButton(bar, text="Fechar", fg_color=GLASS_3, hover_color=BORDER,
                      text_color=TXT, width=90, command=fechar).pack(side="right")
        ctk.CTkLabel(jan, text="Se a palavra NÃO está lá ou soa errada: feche, preencha "
                     "“como se fala” na troca (do jeito que ela soa) e clique em Analisar "
                     "de novo. O que já ficou bom é aproveitado.", text_color=TXT_DIM,
                     wraplength=740, justify="left", anchor="w",
                     font=ctk.CTkFont(size=11)).pack(fill="x", padx=16, pady=(0, 12))
        # a janela não pode ficar escondida atrás do app: sem ela o usuário só vê
        # a etapa em vermelho e não sabe que há uma decisão esperando
        def _frente():
            try:
                jan.attributes("-topmost", True)
                jan.lift()
                jan.focus_force()
                jan.after(600, lambda: jan.attributes("-topmost", False))
            except Exception:
                pass
        jan.after(80, _frente)

    def _vsl_cancelar(self):
        if self.vsl_runner is not None:
            self.vsl_runner.cancelar()
            self.vsl_status.configure(text="Cancelando...", text_color=TXT_DIM)

    def _vsl_on_done(self, resultado, erro: str):
        fase = self.vsl_fase
        r_ = self.vsl_runner
        if r_ is not None and getattr(r_, "pular_textos", None):
            for t in r_.pular_textos:
                self.vsl_overrides[t] = t
            r_.pular_textos = []
        try:
            self.vsl_bar.stop()
            self.vsl_bar.configure(mode="determinate")
        except Exception:
            pass
        self._vsl_fechar_tempos(fim=not erro and fase != 1)
        if erro == "cancelado":
            self.vsl_status.configure(text="Cancelado.", text_color=TXT_DIM)
            self._vsl_set_state(2 if fase == 3 else 0)
            return
        if erro == "problemas" and self.vsl_runner is not None:
            self._vsl_set_state(2)
            self.vsl_status.configure(
                text="A conferência reprovou algumas frases. Ouça e decida na janela "
                     "que abriu.", text_color=AMBER)
            self.after(100, self._vsl_mostrar_problemas)
            return
        if erro:
            self.vsl_status.configure(text=f"Não deu: {erro}", text_color=RED)
            if not self._vsl_log_aberto:
                self._vsl_toggle_log()
            self._vsl_set_state(2 if fase == 3 else 0)
            return
        if fase == 1:
            self.vsl_resultado = resultado or {}
            self._vsl_fill_review(self.vsl_resultado)
            self._vsl_set_state(2)
            self.vsl_status.configure(
                text="Análise pronta. Revise a lista e clique em “Gerar áudio novo”.",
                text_color=GREEN)
            self.vsl_bar.set(1.0)
            self.after(200, lambda: self._rolar_ate(self.vsl_review_card))
            if self.vsl_runner_fase == 1:
                # análise completa: registra o que foi analisado, para o
                # replanejamento rápido quando só as trocas mudam
                self.vsl_analise = (self.vsl_src, self.cfg["vsl_lang"],
                                    bool(self.vsl_music.get()))
                try:
                    lst = [x for x in (self.cfg.get("vsl_pastas") or [])
                           if x != str(self.vsl_work.parent)]
                    self.cfg["vsl_pastas"] = ([str(self.vsl_work.parent)] + lst)[:10]
                    save_cfg(self.cfg)
                except Exception:
                    pass
                try:
                    (self.vsl_work / "analise_app.json").write_text(json.dumps(
                        {"fonte": self._vsl_marca_fonte(self.vsl_src),
                         "lang": self.cfg["vsl_lang"],
                         "music": bool(self.vsl_music.get()),
                         "versao": VSL_ANALISE_VERSAO}), "utf-8")
                except Exception:
                    pass
        else:
            self.vsl_resultado.update(resultado or {})
            self._vsl_fill_result(self.vsl_resultado)
            self._vsl_set_state(4)
            self.vsl_status.configure(text="Áudio novo pronto.", text_color=GREEN)
            self.vsl_bar.set(1.0)
            self.after(200, lambda: self._rolar_ate(self.vsl_result_card))
            open_in_finder(self.outdir)

    def _rolar_ate(self, widget):
        """Rola a tela até um cartão que acabou de aparecer embaixo."""
        try:
            self.stage.update_idletasks()
            canvas = self.stage._parent_canvas
            caixa = canvas.bbox("all")
            if caixa:
                canvas.configure(scrollregion=caixa)
            altura = max(1, caixa[3] - caixa[1]) if caixa else 1
            canvas.yview_moveto(max(0.0, (widget.winfo_y() - 8) / altura))
        except Exception:
            pass

    def _vsl_mostrar_variantes(self) -> int:
        """Lista o que parece o nome antigo escrito de outro jeito; devolve quantas."""
        for w in self.vsl_var_box.winfo_children():
            w.destroy()
        self._vsl_sug = []
        try:
            words = json.loads((self.vsl_work / "words_all.json").read_text("utf-8"))
        except Exception:
            return 0
        pares = [(a, b) for a, b in self._vsl_pares() if a and b]
        regras = [t["find"] for t in montar_swaps(pares, None, self.vsl_variantes)["terms"]]
        sug = achar_grafias_parecidas(words, pares, regras)
        if not sug and not self.vsl_variantes:
            return 0
        ctk.CTkLabel(self.vsl_var_box, text="O nome antigo pode estar escrito de outro jeito "
                     "na transcrição. Marque o que É o produto:", text_color=AMBER,
                     anchor="w", justify="left", font=ctk.CTkFont(size=12, weight="bold")
                     ).pack(anchor="w", pady=(4, 2))
        for achar, novo in self.vsl_variantes:
            v = tk.BooleanVar(value=True)
            ctk.CTkCheckBox(self.vsl_var_box, text=f"incluída: “{achar}”  →  {novo}", variable=v,
                            checkbox_width=16, checkbox_height=16, text_color=GREEN,
                            font=ctk.CTkFont(size=11)).pack(anchor="w", pady=1)
            self._vsl_sug.append(({"tipo": "incluída", "achar": achar, "novo": novo}, v))
        rotulo = {"nome completo": "nome completo", "grafia": "parecido com “{de}”",
                  "sozinha": "palavra sozinha"}
        for s_ in sug:
            v = tk.BooleanVar(value=bool(s_["marcado"]))
            quando = (", ".join(fmt_time(t) for t in s_["tempos"][:5])
                      + (" …" if len(s_["tempos"]) > 5 else ""))
            ctk.CTkCheckBox(self.vsl_var_box, variable=v, checkbox_width=16, checkbox_height=16,
                            text=f"{rotulo[s_['tipo']].format(de=s_.get('de', ''))}: “{s_['texto']}”  ·  {s_['n']}x  ·  {quando}\n"
                                 f"     {s_['contexto']}",
                            text_color=TXT, font=ctk.CTkFont(size=11)).pack(anchor="w", pady=1)
            self._vsl_sug.append((s_, v))
        ctk.CTkButton(self.vsl_var_box, text="  Aplicar as marcadas e refazer o plano",
                      image=icon("refresh", 13, INK), compound="left", height=30, width=280,
                      fg_color=AMBER, hover_color=ACCENT_HOVER, text_color=INK,
                      font=ctk.CTkFont(size=12, weight="bold"),
                      command=self._vsl_aplicar_variantes).pack(anchor="w", pady=(6, 2))
        return len(sug)

    def _vsl_variantes_marcadas(self) -> list:
        """(achar, novo) do que está marcado; grafia parecida também leva junto a
        palavra a mais do nome completo ("Honey Pick" + "Gelatin")."""
        marc = [s_ for s_, v in self._vsl_sug if v.get()]
        sufixos = [s_["achar"].split()[-1] for s_ in marc if s_["tipo"] == "nome completo"]
        out = []
        for s_ in marc:
            out.append((s_["achar"], s_["novo"]))
            if s_["tipo"] == "grafia":
                out += [(f"{s_['achar']} {p}", s_["novo"]) for p in sufixos]
        vistos, final = set(), []
        for a, b in out:
            if a.lower() not in vistos:
                vistos.add(a.lower()); final.append((a, b))
        return final

    def _vsl_aplicar_variantes(self):
        self.vsl_variantes = self._vsl_variantes_marcadas()
        self._vsl_analisar()          # a transcrição já existe: só refaz o plano

    def _vsl_fill_review(self, r: dict):
        trocas = r.get("trocas", [])
        dur = r.get("duracao", 0.0)
        seg, uni = r.get("segmentos", 0), r.get("unidades", 0)
        partes = ["1 frase muda" if seg == 1 else f"{seg} frases mudam",
                  "1 trecho será regravado" if uni == 1
                  else f"{uni} trechos serão regravados",
                  f"{r.get('minutos', 0):.1f} min"
                  + (f" de {dur / 60:.1f} min" if dur else "") + " de fala nova"]
        self.vsl_review_sum.configure(text="  ·  ".join(partes))
        avisos = list(r.get("avisos", []))
        if r.get("locutores", 1) > 1:
            avisos.insert(0, f"o áudio tem {r['locutores']} vozes diferentes: cada "
                             "trecho é regravado com a voz de quem fala nele")
        self.vsl_review_warn.configure(text="\n".join("• " + a for a in avisos))
        self.vsl_review_box.configure(state="normal")
        self.vsl_review_box.delete("1.0", "end")
        if trocas:
            for antigo, novo in trocas:
                self.vsl_review_box.insert("end", f"{antigo}\n   →  {novo}\n\n")
        else:
            self.vsl_review_box.insert(
                "end", "Nenhuma frase casou com as palavras informadas. Confira a "
                       "grafia (o transcritor pode ter escrito o termo de outro "
                       "jeito — abra a transcrição) e analise de novo.")
        self.vsl_review_box.configure(state="disabled")
        self.vsl_gen_btn.configure(state="normal" if trocas else "disabled")
        n = self._vsl_mostrar_variantes()
        if n:
            atual = self.vsl_review_warn.cget("text")
            self.vsl_review_warn.configure(
                text=(atual + "\n" if atual else "") +
                f"• achei {n} jeito(s) parecido(s) de escrever o nome antigo que a troca "
                "ainda não pega — confira e marque abaixo")

    def _vsl_fill_result(self, r: dict):
        saida = r.get("saida", "")
        linhas = [f"Áudio novo: {Path(saida).name}" if saida else "Áudio novo pronto"]
        if r.get("preservado"):
            linhas.append(f"{r['preservado']:.1f}% do original ficou intacto, "
                          "amostra por amostra")
        if r.get("voz_hg"):
            c, m = r["voz_hg"]
            linhas.append(f"acabamento HeyGen: {c} frase(s) com a voz trocada"
                          + (f", {m} ficaram com a voz local (ver Detalhes)" if m else ""))
        if r.get("conferidas"):
            ok, n = r["conferidas"]
            linhas.append(f"{ok} de {n} frases trocadas conferem palavra por palavra"
                          + ("" if ok == n else " (as outras estão no relatório: ouça esses pontos)"))
        elif r.get("similaridade"):
            om = r.get("omissoes", 0)
            linhas.append(f"leitura de conferência bate {r['similaridade']:.1f}% "
                          f"com o roteiro · {om or 'nenhuma'} omissão"
                          + ("" if om == 1 else "" if not om else "s") + " apontada")
        total = sum(getattr(self, "_vsl_dur", {}).values())
        if total >= 1:
            linhas.append(f"tempo total das etapas: {fmt_dur(total)}")
        arquivos = r.get("arquivos", {})
        extras = [Path(p).name for k, p in arquivos.items() if k != "saida.wav"]
        if extras:
            linhas.append("também na pasta: " + ", ".join(extras))
        self.vsl_result_sum.configure(text="\n".join(linhas))
        self.vsl_result_warn.configure(
            text="\n".join("• " + a for a in r.get("alertas", [])))
        if Path(self.vsl_src).suffix.lower() in (".mp4", ".mov", ".m4v"):
            self.vsl_lip_status.configure(text="", text_color=TXT_DIM)
            self.vsl_lip_btn.configure(state="normal")
            self.vsl_lip_row.pack(fill="x", padx=14, pady=(0, 12))
            self.vsl_pote_row.pack(fill="x", padx=14, pady=(0, 12))
        else:
            self.vsl_lip_row.pack_forget()
            self.vsl_pote_row.pack_forget()

    def _vsl_achar_trabalho(self, video: str) -> Path | None:
        """Pasta de trabalho mais nova deste vídeo com o áudio novo pronto."""
        stem = re.sub(r"[^\w\-.]+", "_", Path(video).stem)[:40] or "vsl"
        cands = []
        for base in {Path(self.outdir), Path(video).parent}:
            pasta = base / "VSL"
            if pasta.is_dir():
                cands += [p for p in pasta.iterdir() if p.is_dir() and p.name.startswith(stem + "_")
                          if (p / "saida.wav").exists() and (p / "words_all.json").exists()]
        return max(cands, key=lambda p: p.stat().st_mtime) if cands else None

    def _vsl_trocar_potes(self):
        """Abre a troca de potes: com o áudio novo desta sessão ou reabrindo um
        trabalho já feito do mesmo vídeo."""
        jan = getattr(self, "_potes_janela", None)
        if jan is not None and jan.winfo_exists():
            jan.lift(); jan.focus_force()
            return
        video_ext = (".mp4", ".mov", ".m4v")
        saida = self.vsl_resultado.get("saida", "")
        video, work, audio = self.vsl_src, self.vsl_work, saida
        sessao_ok = (saida and os.path.exists(saida) and video and os.path.exists(video)
                     and Path(video).suffix.lower() in video_ext and work)
        if not sessao_ok:
            if not (video and Path(video).suffix.lower() in video_ext and os.path.exists(video)):
                video = filedialog.askopenfilename(
                    parent=self, title="Vídeo da VSL (o MP4 original, com o pote antigo)",
                    filetypes=[("Vídeo", "*.mp4 *.mov *.m4v")])
                if not video:
                    return
            work = self._vsl_achar_trabalho(video)
            if work is None:
                pasta = filedialog.askdirectory(
                    parent=self, title="Pasta de trabalho da troca de termos deste vídeo "
                                       "(dentro de VSL, na pasta de saída)")
                work = Path(pasta) if pasta else None
            if work is None or not (work / "saida.wav").exists():
                messagebox.showinfo(
                    APP_NAME, "Não achei o áudio novo deste vídeo.\n\nFaça primeiro a troca "
                    "de termos dele aqui na aba VSL (Analisar e Gerar áudio novo): a troca "
                    "de potes monta o vídeo com esse áudio.", parent=self)
                return
            audio = str(work / "saida.wav")
        pares = [(a, b) for a, b in self._vsl_pares() if a and b]
        self._potes_janela = PotesJanela(self, video, audio, work, pares, self.outdir)

    def _vsl_lipsync(self):
        """Manda vídeo original + áudio novo para o Lipsync da HeyGen."""
        saida = self.vsl_resultado.get("saida", "")
        if not self.api:
            self.vsl_lip_status.configure(text="Entre na conta HeyGen primeiro.",
                                          text_color=RED)
            return
        if not (saida and os.path.exists(saida) and os.path.exists(self.vsl_src)):
            self.vsl_lip_status.configure(text="Gere o áudio novo primeiro.",
                                          text_color=RED)
            return
        modo = "precision" if self.vsl_lip_mode.get() == "Preciso" else "speed"
        src, api = self.vsl_src, self.api
        self.vsl_lip_btn.configure(state="disabled")

        def diz(msg, cor=TXT_DIM):
            self.after(0, lambda: self.vsl_lip_status.configure(text=msg,
                                                                text_color=cor))

        def work():
            try:
                diz("Enviando o vídeo original...")
                video_asset = api.upload(src)
                diz("Enviando o áudio novo...")
                audio_asset = api.upload(saida)
                saldo_antes = self._saldo_agora()
                lid = api.lipsync(video_asset, audio_asset, modo,
                                  title=f"{Path(src).stem} · termos trocados")
                inicio = time.time()
                url, srt = "", ""
                while time.time() - inicio < 5400:
                    info = api.lipsync_status(lid)
                    if info["status"] in ("completed", "success", "done") and info["url"]:
                        url, srt = info["url"], info.get("srt", "")
                        break
                    if info["status"] in ("failed", "error"):
                        raise RuntimeError(info["error"] or "a HeyGen recusou o lipsync")
                    diz(f"HeyGen refazendo a boca ({info['status']}) · "
                        f"{fmt_time(time.time() - inicio)}")
                    time.sleep(6)
                if not url:
                    raise RuntimeError("tempo esgotado à espera do lipsync")
                diz("Baixando o vídeo...")
                dest = Path(self.outdir) / f"{Path(src).stem}_novo_lipsync.mp4"
                download(url, str(dest))
                self._baixar_srt(srt, dest)
                real = self._custo_medido(saldo_antes)
                self.vsl_resultado["lipsync"] = str(dest)
                diz(f"Pronto → {dest.name}"
                    + (f" · {int(round(real))} créditos (medido no saldo)" if real
                       else ""), GREEN)
                self.after(0, lambda: open_in_finder(self.outdir))
                threading.Thread(target=self._refresh_credits, daemon=True).start()
            except Exception as exc:
                diz(f"Não deu: {erro_amigavel(str(exc))}"[:200], RED)
                self.after(0, lambda: self.vsl_lip_btn.configure(state="normal"))

        threading.Thread(target=work, daemon=True).start()

    def _vsl_ouvir(self):
        saida = self.vsl_resultado.get("saida", "")
        if saida and os.path.exists(saida):
            self._play_file(saida)
        else:
            self.vsl_status.configure(text="O áudio novo não foi encontrado.",
                                      text_color=RED)

    def _vsl_abrir_work(self):
        if self.vsl_work and self.vsl_work.exists():
            alvo = self.vsl_work / "transcript.srt"
            open_in_finder(str(alvo if alvo.exists() else self.vsl_work))

    def _vsl_usar_no_estudio(self):
        saida = self.vsl_resultado.get("saida", "")
        if saida and os.path.exists(saida):
            self._levar_ao_estudio(saida)



def main():
    try:
        App().mainloop()
    except Exception:
        # qualquer erro inesperado: grava o log e mostra na tela em vez de
        # simplesmente fechar a janela sem explicação
        import traceback
        detail = traceback.format_exc()
        try:
            CFG_DIR.mkdir(parents=True, exist_ok=True)
            (CFG_DIR / "ultimo_erro.log").write_text(detail, "utf-8")
        except Exception:
            pass
        print(detail, file=sys.stderr)
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror(
                f"{APP_NAME} — erro ao abrir",
                detail.strip().splitlines()[-1] + "\n\nDetalhes salvos em:\n"
                + str(CFG_DIR / "ultimo_erro.log"))
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
