"""Foto invertida para o HeyGen e vídeo de volta às cores normais.

O HeyGen gera um vídeo melhor quando recebe a foto em NEGATIVO com só os olhos
e a boca em cores normais. Este script faz as duas pontas, tudo na máquina:

  imagem  foto normal            -> <nome>_invertida.png (ao lado da foto)
  video   vídeo do HeyGen        -> <nome>_final.mp4 (mesma pasta, áudio original)

Em cada quadro do vídeo o rosto é achado de novo (a boca abre e fecha, os olhos
piscam): o que está dentro do contorno dos olhos e da boca fica como veio, o
resto é desinvertido.

Saída para o app: linhas "PROG <0..1> <texto>", e no fim "OK <arquivo>" ou
"ERRO <motivo>" (código de saída 2).
"""
import argparse, os, re, subprocess, sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
NOWIN = 0x08000000 if os.name == "nt" else 0
MODELO = HERE / "face_landmarker.task"
URL_MODELO = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/"
              "face_landmarker/float16/1/face_landmarker.task")

# contornos (malha de 468/478 pontos do MediaPipe), em ordem
BOCA = [61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 409, 270, 269, 267, 0, 37, 39, 40, 185]
OLHO_E = [33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246]
OLHO_D = [263, 249, 390, 373, 374, 380, 381, 382, 362, 398, 384, 385, 386, 387, 388, 466]
ROSTO = [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377,
         152, 148, 176, 149, 150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109]


def prog(f, txt):
    print(f"PROG {max(0.0, min(1.0, f)):.3f} {txt}", flush=True)


def erro(msg):
    print(f"ERRO {msg}", flush=True)
    sys.exit(2)


class Rosto:
    """Pontos do rosto num quadro RGB (None quando não acha)."""

    def __init__(self):
        import mediapipe as mp
        self.mp = mp
        self.novo = None; self.velho = None
        try:
            from mediapipe.tasks import python as mpp
            from mediapipe.tasks.python import vision
            if not MODELO.exists():
                self._baixar()
            # o modelo é lido aqui e entregue em memória: o leitor de arquivo
            # do MediaPipe falha em pasta com acento no Windows
            op = vision.FaceLandmarkerOptions(
                base_options=mpp.BaseOptions(model_asset_buffer=MODELO.read_bytes()),
                running_mode=vision.RunningMode.IMAGE, num_faces=1,
                min_face_detection_confidence=0.3, min_face_presence_confidence=0.3)
            self.novo = vision.FaceLandmarker.create_from_options(op)
        except Exception as e:
            self.erro_novo = e
            if hasattr(mp, "solutions"):
                self.velho = mp.solutions.face_mesh.FaceMesh(
                    static_image_mode=True, max_num_faces=1, refine_landmarks=True,
                    min_detection_confidence=0.3)
            else:
                raise

    @staticmethod
    def _baixar():
        import urllib.request
        prog(0.02, "baixando o modelo de rosto (só na primeira vez)")
        tmp = MODELO.with_suffix(".baixando")
        with urllib.request.urlopen(URL_MODELO, timeout=120) as r, open(tmp, "wb") as f:
            f.write(r.read())
        os.replace(tmp, MODELO)

    def fechar(self):
        try:
            if self.novo is not None:
                self.novo.close()
        except Exception:
            pass

    def pontos(self, rgb):
        h, w = rgb.shape[:2]
        rgb = np.ascontiguousarray(rgb)
        if self.novo is not None:
            r = self.novo.detect(self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb))
            if not r.face_landmarks:
                return None
            lm = r.face_landmarks[0]
        else:
            r = self.velho.process(rgb)
            if not r.multi_face_landmarks:
                return None
            lm = r.multi_face_landmarks[0].landmark
        return np.array([[p.x * w, p.y * h] for p in lm], np.float32)


def mascara(pts, h, w):
    """0..1: 1 = olhos e boca (ficam em cores normais)."""
    import cv2
    larg = float(np.linalg.norm(pts[454] - pts[234])) or w * 0.3     # largura do rosto
    m = np.zeros((h, w), np.uint8)
    for idx, folga in ((BOCA, 0.022), (OLHO_E, 0.012), (OLHO_D, 0.012)):
        parte = np.zeros((h, w), np.uint8)
        cv2.fillPoly(parte, [np.round(pts[idx]).astype(np.int32)], 255)
        k = max(1, int(round(larg * folga)))
        parte = cv2.dilate(parte, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1)))
        m = np.maximum(m, parte)
    s = max(0.8, larg / 420.0)
    return cv2.GaussianBlur(m, (0, 0), s).astype(np.float32) / 255.0


def mascara_video(pts, rgb):
    """Máscara para DESINVERTER um quadro do vídeo do HeyGen.

    No vídeo gerado a boca e os olhos não ficam exatamente onde o contorno do
    rosto diz (a boca mexe, o gerador encolhe ou estica a área normal). Com o
    contorno sozinho sobrava um anel azul em volta da boca e dos olhos. Aqui
    quem decide é a COR: a pele em negativo é azulada (azul > vermelho); dentro
    do contorno, o que é azulado é pele invertida e é desinvertido junto. E o
    lábio em cor normal (quente) que passou um pouco do contorno continua
    normal. Medido contra o exemplo do guia do HeyGenDR."""
    import cv2
    h, w = rgb.shape[:2]
    larg = float(np.linalg.norm(pts[454] - pts[234])) or w * 0.3
    b = cv2.GaussianBlur(rgb, (0, 0), 1.0).astype(np.int16)
    azulado = b[..., 2] - b[..., 0]                    # > 0 = pele em negativo

    def area(idx, folga):
        m = np.zeros((h, w), np.uint8)
        cv2.fillPoly(m, [np.round(pts[idx]).astype(np.int32)], 255)
        k = max(1, int(round(larg * folga)))
        return cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1))) > 0

    normal = azulado < 8
    m = (area(BOCA, 0.008) & normal) | (area(BOCA, 0.03) & (azulado < -25))
    m |= (area(OLHO_E, 0.012) | area(OLHO_D, 0.012)) & normal
    m = m.astype(np.uint8) * 255
    # pontinhos soltos (ruído da compressão) não viram buraco nem ilha
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    return cv2.GaussianBlur(m, (0, 0), 0.8).astype(np.float32) / 255.0


def costurar(out, m, larg):
    """Apaga a linha que sobra no encontro das duas áreas.

    Na borda da boca e dos olhos o vídeo do HeyGen mistura a cor normal com a
    negativa: nem desinvertido nem deixado como está o ponto fica certo, e
    aparece um fio cinza-azulado em volta. Essa faixa fina é refeita a partir
    do que há dos dois lados dela (pele de um lado, lábio ou olho do outro)."""
    import cv2
    duro = (m > 0.5).astype(np.uint8)
    if not duro.any():
        return out
    k = max(2, int(round(larg * 0.008)))
    el = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1))
    faixa = cv2.dilate(duro, el) - cv2.erode(duro, el)
    ys, xs = np.nonzero(faixa)
    if not len(ys):
        return out
    y0, y1 = max(0, ys.min() - 12), min(out.shape[0], ys.max() + 13)
    x0, x1 = max(0, xs.min() - 12), min(out.shape[1], xs.max() + 13)
    out = out.copy()
    out[y0:y1, x0:x1] = cv2.inpaint(np.ascontiguousarray(out[y0:y1, x0:x1]),
                                    np.ascontiguousarray(faixa[y0:y1, x0:x1]) * 255, k + 1, cv2.INPAINT_TELEA)
    return out


def compor(rgb, m):
    """Negativo em tudo, menos onde a máscara vale 1."""
    a = m[..., None]
    f = rgb.astype(np.float32)
    return np.clip(f * a + (255.0 - f) * (1.0 - a), 0, 255).astype(np.uint8)


def achar_no_invertido(rosto, rgb, m_ant=None):
    """Pontos do rosto num quadro que veio do HeyGen (negativo, olhos e boca
    normais). O detector precisa de um rosto com cara de rosto: primeiro o
    quadro desinvertido com a máscara do quadro anterior; sem ela, o negativo
    puro (pele normal, olhos e boca trocados) e depois uma segunda passada já
    com a máscara achada."""
    if m_ant is not None:
        p = rosto.pontos(compor(rgb, m_ant))
        if p is not None:
            return p
    p = rosto.pontos(255 - rgb)
    if p is None:
        p = rosto.pontos(rgb)
    if p is None:
        return None
    p2 = rosto.pontos(compor(rgb, mascara_video(p, rgb)))
    return p2 if p2 is not None else p


# ----------------------------------------------------------------------------
def cmd_imagem(a):
    from PIL import Image, ImageOps
    foto = Path(a.foto)
    if not foto.exists():
        erro("não achei a foto")
    prog(0.05, "Abrindo a foto…")
    try:
        im = ImageOps.exif_transpose(Image.open(foto)).convert("RGB")
    except Exception as e:
        erro(f"não consegui abrir a foto ({str(e)[:80]})")
    rgb = np.asarray(im)
    prog(0.25, "Analisando o rosto…")
    rosto = Rosto()
    pts = rosto.pontos(rgb)
    if pts is None:
        erro("Não encontrei um rosto na imagem")
    h, w = rgb.shape[:2]
    prog(0.7, "Invertendo as cores…")
    out = compor(rgb, mascara(pts, h, w))
    saida = Path(a.saida) if a.saida else foto.with_name(foto.stem + "_invertida.png")
    Image.fromarray(out).save(saida)
    rosto.fechar()
    prog(1.0, "Imagem invertida pronta")
    print(f"OK {saida}", flush=True)


def _info(ffmpeg, video):
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", video], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NOWIN)
    txt = r.stderr or ""
    m = re.search(r"Stream #.*Video:.*?(\d{2,5})x(\d{2,5})", txt)
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    linha = next((l for l in txt.splitlines() if "Video:" in l), "")
    f = re.search(r"([\d.]+)\s*fps", linha) or re.search(r"([\d.]+)\s*tbr", linha)
    fps = float(f.group(1)) if f else 30.0
    d = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", txt)
    dur = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)) if d else 0.0
    # vídeo gravado deitado com a marca de rotação: o ffmpeg já entrega girado
    rot = re.search(r"rotation of (-?[\d.]+)", txt) or re.search(r"rotate\s*:\s*(-?\d+)", txt)
    if rot and abs(int(float(rot.group(1)))) in (90, 270):
        w, h = h, w
    return {"w": w, "h": h, "fps": fps or 30.0, "dur": dur, "audio": "Audio:" in txt}


def cmd_video(a):
    ffmpeg = a.ffmpeg or "ffmpeg"
    video = Path(a.video)
    if not video.exists():
        erro("não achei o vídeo")
    info = _info(ffmpeg, str(video))
    if not info:
        erro("não consegui ler o vídeo")
    W, H, fps = info["w"], info["h"], info["fps"]
    total = max(1, int(round(info["dur"] * fps)))
    saida = Path(a.saida) if a.saida else video.with_name(video.stem + "_final.mp4")
    if saida.resolve() == video.resolve():
        saida = video.with_name(video.stem + "_final_1.mp4")
    tmp = saida.with_name(saida.stem + ".parcial.mp4")
    prog(0.01, "Analisando o rosto…")
    rosto = Rosto()

    ler = subprocess.Popen([ffmpeg, "-v", "error", "-i", str(video), "-f", "rawvideo",
                            "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE, creationflags=NOWIN)
    fps_txt = f"{fps:.6f}".rstrip("0").rstrip(".")
    cmd = [ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", fps_txt, "-i", "-", "-i", str(video), "-map", "0:v:0", "-map", "1:a:0?",
           "-c:v", "libx264", "-preset", "medium", "-crf", "15", "-pix_fmt", "yuv420p",
           "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
           "-vf", "scale=out_color_matrix=bt709:out_range=tv",
           "-c:a", "copy", "-movflags", "+faststart", "-shortest", str(tmp)]
    log = open(saida.with_name(saida.stem + ".ffmpeg.log"), "w", encoding="utf-8", errors="replace")
    gravar = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=log, creationflags=NOWIN)
    n_bytes = W * H * 3
    m = None; larg = W * 0.3; i = 0; sem_rosto = 0; achou_algum = False
    try:
        while True:
            buf = ler.stdout.read(n_bytes)
            if len(buf) < n_bytes:
                break
            q = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
            pts = achar_no_invertido(rosto, q, m)
            if pts is not None:
                m = mascara_video(pts, q); achou_algum = True
                larg = float(np.linalg.norm(pts[454] - pts[234])) or larg
            else:
                sem_rosto += 1
                if not achou_algum and i >= int(fps * 3):
                    raise RuntimeError("Não encontrei um rosto na imagem")
            # sem rosto neste quadro: vale a máscara do anterior (ou o negativo inteiro)
            out = costurar(compor(q, m), m, larg) if m is not None else (255 - q)
            try:
                gravar.stdin.write(out.tobytes())
            except (BrokenPipeError, OSError):
                raise RuntimeError("o gravador de vídeo parou (veja o arquivo .ffmpeg.log ao lado do vídeo)")
            i += 1
            if i % 5 == 0:
                prog(0.03 + 0.95 * min(1.0, i / total), f"Desinvertendo o vídeo… {min(99, int(100 * i / total))}%")
    except RuntimeError as e:
        for p in (ler, gravar):
            try:
                p.kill()
            except Exception:
                pass
        log.close()
        try:
            tmp.unlink()
        except OSError:
            pass
        erro(str(e))
    finally:
        try:
            ler.stdout.close()
        except Exception:
            pass
    try:
        gravar.stdin.close()
    except Exception:
        pass
    gravar.wait(); ler.wait(); log.close()
    if gravar.returncode != 0 or i == 0 or not tmp.exists():
        erro("não consegui gravar o vídeo final (veja o arquivo .ffmpeg.log ao lado do vídeo)")
    os.replace(tmp, saida)
    try:
        Path(log.name).unlink()
    except OSError:
        pass
    rosto.fechar()
    if sem_rosto:
        print(f"AVISO em {sem_rosto} de {i} quadros o rosto não foi achado: neles valeu o contorno do quadro anterior",
              flush=True)
    prog(1.0, "Vídeo final pronto")
    print(f"OK {saida}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("imagem"); i.add_argument("--foto", required=True); i.add_argument("--saida", default="")
    v = sub.add_parser("video"); v.add_argument("--video", required=True); v.add_argument("--saida", default="")
    v.add_argument("--ffmpeg", default="")
    sub.add_parser("teste")
    a = ap.parse_args()
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if a.cmd == "teste":                                 # as bibliotecas abrem?
        import cv2, mediapipe                            # noqa: F401
        Rosto().fechar()
        print("OK", flush=True); return
    try:
        {"imagem": cmd_imagem, "video": cmd_video}[a.cmd](a)
    except SystemExit:
        raise
    except Exception as e:
        erro(f"{type(e).__name__}: {str(e)[:200]}")


if __name__ == "__main__":
    main()
