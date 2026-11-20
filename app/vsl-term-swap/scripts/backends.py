"""
Camada de compatibilidade entre plataformas.

Três peças do pipeline não existem igual em todo lugar. Em vez de espalhar
`if windows:` pelo código, cada uma vira uma função com a mesma assinatura e a
escolha do motor acontece só aqui.

  transcrever  -> whisper-cli (binário) ou faster-whisper (pip)
  gerar voz    -> f5-tts-mlx (GPU Apple) ou f5-tts (PyTorch/CUDA)
  esticar      -> pedalboard (pip) ou rubberband (binário)

O motor de voz é o único que muda de verdade: MLX só existe em Apple Silicon.
São o mesmo modelo F5-TTS, com os mesmos parâmetros, e produzem saída
equivalente — foram comparados no mesmo texto e mesma referência.
"""
import os, platform, shutil, subprocess, sys
# PyTorch traz o OpenMP da Intel (libiomp5md.dll) e o CTranslate2 do
# faster-whisper traz o do LLVM (libomp140); juntos no mesmo processo o
# Windows aborta com "OMP: Error #15". Esta variavel deixa os dois conviverem.
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
import numpy as np
import soundfile as sf

IS_MAC_ARM = platform.system() == "Darwin" and platform.machine() == "arm64"

# Windows: FFmpeg PRIVADO da skill na frente de tudo. O torchcodec (motor de
# voz) so carrega libav 4-7; o FFmpeg que a pessoa tem no PATH e imprevisivel
# (numa maquina real era o 8 e o setup parava pedindo comando manual). O setup
# instala um 7.1 em <skill>/ffmpeg-win e aqui ele vence qualquer outro, tanto
# para os subprocessos ffmpeg/ffprobe quanto para as DLLs que o torchcodec
# carrega.
_FF_PRIV = os.path.join(os.environ.get("VSL_SKILL_HOME")
                        or os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "ffmpeg-win", "bin")
if platform.system() == "Windows" and os.path.isdir(_FF_PRIV):
    os.environ["PATH"] = _FF_PRIV + os.pathsep + os.environ.get("PATH", "")
    try:
        os.add_dll_directory(_FF_PRIV)
    except Exception:
        pass
MODEL = os.path.expanduser("~/.cache/whisper-models/ggml-large-v3-turbo.bin")


def _have(mod):
    try:
        __import__(mod); return True
    except Exception:
        return False


def describe():
    """Resumo do que será usado nesta máquina — vai no cabeçalho dos comandos."""
    return {
        "plataforma": f"{platform.system()} {platform.machine()}",
        "transcricao": "whisper-cli" if shutil.which("whisper-cli") else
                       {"ct2-cuda": "faster-whisper (GPU NVIDIA)",
                        "torch-gpu": f"whisper large-v3 (GPU, {_gpu_nome()})",
                        "ct2-cpu": "faster-whisper (CPU)" if _have("faster_whisper") else "AUSENTE"
                        }[asr_engine()],
        "voz": tts_backend(),
        "esticamento": "pedalboard" if _have("pedalboard") else
                       ("rubberband" if shutil.which("rubberband") else "AUSENTE"),
    }


# ------------------------------------------------------------------ transcrição

def transcribe(wav16, lang, out_prefix):
    """Gera <out_prefix>.srt e .txt. Os dois motores produzem o mesmo formato."""
    if shutil.which("whisper-cli") and os.path.exists(MODEL):
        r = subprocess.run(["whisper-cli", "-m", MODEL, "-f", wav16, "-l", lang,
                            "-osrt", "-otxt", "-of", out_prefix, "-bs", "5", "-bo", "5"],
                           capture_output=True, text=True)
        if os.path.exists(out_prefix + ".srt"):
            return
        raise RuntimeError(f"whisper-cli falhou:\n{r.stderr[-800:]}")

    if not (_have("faster_whisper") or _have("whisper")):
        raise RuntimeError("Nenhum motor de transcrição disponível. "
                           "Rode o instalador da skill.")
    # NVIDIA: faster-whisper na placa; AMD com ROCm: openai-whisper na placa;
    # sem GPU (ou falha nela): faster-whisper na CPU — ver asr_engine().
    m = whisper_model()
    # condition_on_previous_text=False: cada janela de 30 s é transcrita sem
    # herdar o texto da anterior. Com a herança ligada (padrão), um erro vira
    # bola de neve em áudio com música: o transcritor repete a mesma frase,
    # inventa palavra em outro alfabeto e emenda minutos num segmento só sem
    # pontuação (visto numa VSL real: 6 min de fala em 3 segmentos).
    segs, _ = m.transcribe(wav16, language=lang, beam_size=5,
                           vad_filter=False, word_timestamps=False,
                           condition_on_previous_text=False)

    def f2s(x):
        x = max(0.0, x); h = int(x//3600); mi = int(x % 3600//60); s = int(x % 60)
        ms = int(round((x-int(x))*1000))
        if ms == 1000: ms = 0; s += 1
        return f"{h:02d}:{mi:02d}:{s:02d},{ms:03d}"

    rows = [(s.start, s.end, s.text.strip()) for s in segs if s.text.strip()]
    with open(out_prefix + ".srt", "w", encoding="utf-8") as f:
        for i, (a, b, t) in enumerate(rows, 1):
            f.write(f"{i}\n{f2s(a)} --> {f2s(b)}\n{t}\n\n")
    with open(out_prefix + ".txt", "w", encoding="utf-8") as f:
        for _, _, t in rows: f.write(t + "\n")


_WHISPER = None


def asr_engine():
    """Qual motor de transcrição esta máquina usa, sem carregar nada.

    O faster-whisper (CTranslate2) só acelera em NVIDIA: com placa AMD toda a
    transcrição caía na CPU — numa VSL em espanhol foram ~55 min de CPU só em
    transcribe/refine/verify, mais a conferência de cada tentativa no generate.
    Com PyTorch ROCm o mesmo large-v3 roda na placa pelo openai-whisper (a
    implementação original de que o faster-whisper é porte). VSL_ASR=cpu|gpu
    força um lado."""
    force = os.environ.get("VSL_ASR", "auto").lower()
    if _ct2_cuda() and force != "cpu":
        return "ct2-cuda"
    if force != "cpu" and _have("whisper"):
        try:
            import torch
            if torch.cuda.is_available():
                return "torch-gpu"
        except Exception:
            pass
    return "ct2-cpu"


class _Seg:
    __slots__ = ("start", "end", "text", "words")
    def __init__(self, start, end, text, words=None):
        self.start, self.end, self.text, self.words = start, end, text, words


class _Word:
    __slots__ = ("word", "start", "end", "probability")
    def __init__(self, word, start, end, probability=None):
        self.word, self.start, self.end, self.probability = word, start, end, probability


class _TorchWhisper:
    """openai-whisper na GPU (ROCm/CUDA) com a interface do faster-whisper:
    transcribe() devolve (segmentos com .start .end .text .words, info), então
    as chamadas da skill não mudam. Qualquer erro da placa no meio de uma
    transcrição cai para o faster-whisper na CPU, sem derrubar a etapa."""

    def __init__(self):
        import torch, whisper
        if getattr(torch.version, "hip", None):
            # mesmo defeito da AMD do motor de voz e do Demucs: os kernels
            # fundidos de atenção quebram com hipErrorInvalidValue
            torch.backends.cuda.enable_flash_sdp(False)
            torch.backends.cuda.enable_mem_efficient_sdp(False)
        self._whisper = whisper
        self.model = whisper.load_model("large-v3", device="cuda")
        # Os pesos carregam em 32 bits (5.9 GB, pico de 8.8 GB transcrevendo) e
        # o whisper só converte a ENTRADA para 16 bits. Somado ao motor de voz
        # e ao que mais usa a placa, estourava os 16 GB: a placa passava a usar
        # memória compartilhada e cada frase levava minutos em vez de segundos
        # (VSL de 22 frases: 40 min). Em 16 bits ficam 3.0 GB (pico 3.6 GB),
        # com texto e tempos idênticos, medido. O LayerNorm fica em 32 bits
        # porque o whisper o alimenta com float32.
        try:
            self.model.half()
            for sub in self.model.modules():
                if isinstance(sub, torch.nn.LayerNorm):
                    sub.float()
        except Exception:
            pass
        self._cpu = None

    def transcribe(self, audio, language=None, beam_size=5, word_timestamps=False,
                   condition_on_previous_text=True, initial_prompt=None, **_ignorado):
        if not isinstance(audio, str):
            audio = np.asarray(audio, dtype=np.float32)
        try:
            r = self.model.transcribe(
                audio, language=language, beam_size=beam_size,
                word_timestamps=word_timestamps, initial_prompt=initial_prompt,
                condition_on_previous_text=condition_on_previous_text,
                fp16=True, verbose=None)
        except Exception as e:
            print(f"  [ASR] GPU falhou ({str(e)[:80]}); repetindo na CPU", flush=True)
            if self._cpu is None:
                self._cpu = _ct2_model("cpu")
            return self._cpu.transcribe(
                audio, language=language, beam_size=beam_size,
                word_timestamps=word_timestamps, initial_prompt=initial_prompt,
                condition_on_previous_text=condition_on_previous_text, vad_filter=False)
        segs = []
        for s in r["segments"]:
            ws = ([_Word(w["word"], w["start"], w["end"], w.get("probability"))
                   for w in s.get("words", [])] if word_timestamps else None)
            segs.append(_Seg(s["start"], s["end"], s["text"], ws))
        return iter(segs), {"language": r.get("language")}


def _ct2_model(dev):
    from faster_whisper import WhisperModel
    ct = "float16" if dev == "cuda" else "int8"
    thr = 0 if dev == "cuda" else max(4, (os.cpu_count() or 8) // 2)
    return WhisperModel("large-v3", device=dev, compute_type=ct, cpu_threads=thr)


def whisper_model():
    """Carrega o large-v3 uma vez por processo — o generate confere cada
    unidade por ASR, e recarregar o modelo a cada conferência custava segundos
    por tentativa. Na CPU o padrão do CTranslate2 são 4 threads; numa máquina
    de 32 isso deixava a transcrição ~3x mais lenta que o necessário."""
    global _WHISPER
    if _WHISPER is None:
        eng = asr_engine()
        if eng == "torch-gpu":
            try:
                _WHISPER = _TorchWhisper()
            except Exception as e:
                print(f"  [ASR] não carregou na GPU ({str(e)[:80]}); usando a CPU", flush=True)
                eng = "ct2-cpu"
        if _WHISPER is None:
            _WHISPER = _ct2_model("cuda" if eng == "ct2-cuda" else "cpu")
    return _WHISPER


def _ct2_cuda() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def _gpu_torch() -> str:
    """'cuda' em placa NVIDIA (CUDA) ou AMD (ROCm: o torch usa o mesmo nome de
    dispositivo), 'mps' no Mac, senão 'cpu'."""
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
        if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            return "mps"
    except Exception:
        pass
    return "cpu"


def _gpu_nome() -> str:
    try:
        import torch
        if torch.cuda.is_available():
            tipo = "ROCm" if getattr(torch.version, "hip", None) else "CUDA"
            return f"{tipo}, {torch.cuda.get_device_name(0)}"
    except Exception:
        pass
    return ""


# ------------------------------------------------------------------ voz

def tts_backend():
    if IS_MAC_ARM and _have("f5_tts_mlx"): return "f5-tts-mlx (GPU Apple)"
    if _have("f5_tts"):
        try:
            import torch
            return (f"f5-tts ({_gpu_nome()})" if torch.cuda.is_available()
                    else "f5-tts (CPU, LENTO)")
        except Exception:
            return "f5-tts"
    return "AUSENTE"


_TORCH_MODEL = None

# O F5 base só conhece inglês e chinês: em espanhol ele troca palavras
# ("cualquiera que tenga acceso" virou "Coquilla Racutinga") e carrega sotaque.
# Idiomas com checkpoint próprio: (repo HF, arquivo, arquitetura do config).
# O idioma vem de VSL_TTS_LANG, que o generate preenche com --lang.
_F5_LANG = {
    "es": ("jpgallegoar/F5-Spanish", "model_1250000.safetensors", "F5TTS_Base"),
}


def _f5_kwargs():
    spec = _F5_LANG.get(os.environ.get("VSL_TTS_LANG", "en"))
    if not spec:
        return {}
    from huggingface_hub import hf_hub_download
    repo, ckpt, arch = spec
    return {"model": arch, "ckpt_file": hf_hub_download(repo, ckpt),
            "vocab_file": hf_hub_download(repo, "vocab.txt")}


def _torch_model():
    """Carrega o modelo uma vez por processo. Recarregar a cada frase somaria
    minutos ao longo de 80 unidades."""
    global _TORCH_MODEL
    if _TORCH_MODEL is None:
        from f5_tts.api import F5TTS
        import torch
        dev = _gpu_torch()
        # Na AMD (ROCm no Windows, ex.: RX 9070 XT) os kernels fundidos de
        # atenção (flash / mem-efficient) quebram com hipErrorInvalidValue em
        # toda frase. O caminho "math" é o mesmo cálculo e roda na placa.
        if dev == "cuda" and getattr(torch.version, "hip", None):
            torch.backends.cuda.enable_flash_sdp(False)
            torch.backends.cuda.enable_mem_efficient_sdp(False)
        _TORCH_MODEL = (F5TTS(device=dev, **_f5_kwargs()), dev)
    return _TORCH_MODEL


def synth(text, ref_wav, ref_text, total_dur, out_path, seed=1, steps=32,
          venv_py=None):
    """Sintetiza `text` na voz de `ref_wav`.

    `total_dur` é a duração da referência MAIS a do trecho desejado — é assim
    que o F5-TTS recebe a duração alvo nos dois motores. Passar só a duração do
    trecho produz áudio de 0.04s, que é um erro fácil de cometer e difícil de
    diagnosticar.
    """
    if IS_MAC_ARM and _have("f5_tts_mlx"):
        py = venv_py or sys.executable
        r = subprocess.run([py, "-m", "f5_tts_mlx.generate", "--text", text,
                            "--ref-audio", ref_wav, "--ref-text", ref_text,
                            "--output", out_path, "--steps", str(steps),
                            "--seed", str(seed), "--duration", str(round(total_dur, 2))],
                           capture_output=True, text=True)
        if os.path.exists(out_path): return
        raise RuntimeError(f"f5-tts-mlx falhou:\n{r.stderr[-500:]}")

    if not _have("f5_tts"):
        raise RuntimeError("Nenhum motor de voz disponível. Rode o instalador.")
    model, _dev = _torch_model()
    model.infer(ref_file=ref_wav, ref_text=ref_text, gen_text=text,
                nfe_step=steps, seed=seed, fix_duration=round(total_dur, 2),
                file_wave=out_path, show_info=lambda *a, **k: None)
    if not os.path.exists(out_path):
        raise RuntimeError("f5-tts (PyTorch) não gravou o arquivo de saída.")


# ------------------------------------------------------------------ esticamento

def time_stretch(g, ratio, sr, tmpdir="."):
    """Ajusta a duração preservando o tom. `ratio` = saída/entrada.

    pedalboard embute a mesma Rubber Band Library do binário e sai por pip nas
    três plataformas — comparados aqui, devolvem o mesmo número de amostras.
    """
    if _have("pedalboard"):
        import pedalboard
        out = pedalboard.time_stretch(g.reshape(1, -1).astype(np.float32),
                                      sr, 1.0/ratio)[0]
        return out.astype(np.float32)
    if shutil.which("rubberband"):
        a = os.path.join(tmpdir, "_rb_in.wav"); b = os.path.join(tmpdir, "_rb_out.wav")
        sf.write(a, g, sr)
        subprocess.run(["rubberband", "-t", f"{ratio:.6f}", "--fine", "-c", "6", a, b],
                       capture_output=True)
        if os.path.exists(b):
            out, _ = sf.read(b); out = out.astype(np.float32)
            for p in (a, b):
                try: os.remove(p)
                except OSError: pass
            return out
    raise RuntimeError("Nenhum motor de esticamento disponível "
                       "(instale pedalboard ou rubberband).")


# ------------------------------------------------------------------ separação

def separate(mix_wav, out_bg, out_voice, progress=None):
    """Separa `mix_wav` em fundo (música + efeitos) e voz.

    Existe para o fluxo que trabalha no arquivo MIXADO. Ali o master é a fonte
    da verdade e só as janelas trocadas são reconstruídas, então a separação
    serve para preencher o fundo dessas janelas — não para reconstruir o
    arquivo inteiro. Somar stems separados de volta degrada tudo, inclusive os
    trechos que nunca precisaram ser tocados.

    Os stems saem na MESMA taxa e no MESMO número de amostras do mixado, para
    que a janela [i0:i1] signifique a mesma coisa nos três arrays.
    """
    import torch, torchaudio
    from demucs.pretrained import get_model
    from demucs.apply import apply_model

    x, sr = sf.read(mix_wav, dtype="float32", always_2d=True)
    n0 = len(x)
    model = get_model("htdemucs")
    model.eval()
    # antes só Mac (mps) ou CPU: no Windows com placa (NVIDIA ou AMD) o Demucs
    # rodava no processador sem necessidade
    dev = _gpu_torch()
    # Mesmo defeito da AMD visto no motor de voz: o transformer do htdemucs
    # quebra com hipErrorInvalidValue nos kernels fundidos de atenção.
    if dev == "cuda" and getattr(torch.version, "hip", None):
        torch.backends.cuda.enable_flash_sdp(False)
        torch.backends.cuda.enable_mem_efficient_sdp(False)

    # htdemucs foi treinado a 44.1 kHz: separa nessa taxa e volta para a do
    # arquivo, senão os stems ficam com contagem de amostras diferente do master.
    w = torch.from_numpy(x.T)                       # (canais, amostras)
    if w.shape[0] == 1: w = w.repeat(2, 1)
    if sr != model.samplerate:
        w = torchaudio.functional.resample(w, sr, model.samplerate)

    ref = w.mean(0)
    w = (w - ref.mean()) / (ref.std() + 1e-8)
    with torch.no_grad():
        st = apply_model(model, w[None], device=dev, progress=bool(progress),
                         split=True, overlap=0.25)[0]
    st = st * (ref.std() + 1e-8) + ref.mean()

    idx = model.sources.index("vocals")
    voice = st[idx]
    bg = torch.zeros_like(voice)
    for i, name in enumerate(model.sources):
        if i != idx: bg += st[i]

    def back(t):
        if sr != model.samplerate:
            t = torchaudio.functional.resample(t, model.samplerate, sr)
        a = t.T.numpy()
        if x.shape[1] == 1:
            # entrada mono: o modelo trabalhou com o canal duplicado, então
            # os stems voltam mono também — senão o splice soma (n,) com (n,2)
            a = a.mean(1, keepdims=True)
        if a.shape[0] < n0:                          # o resample arredonda
            a = np.vstack([a, np.zeros((n0-a.shape[0], a.shape[1]), np.float32)])
        return a[:n0]

    sf.write(out_voice, back(voice), sr, subtype="FLOAT")
    sf.write(out_bg,    back(bg),    sr, subtype="FLOAT")
    return sr, n0
