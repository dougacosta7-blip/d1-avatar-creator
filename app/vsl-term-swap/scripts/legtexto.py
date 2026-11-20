"""Texto das legendas refeitas: vem do ÁUDIO, não da leitura da imagem.

A leitura da imagem (OCR) erra letra, junta palavra, lê o rótulo do pote como
se fosse legenda e perde número e símbolo. O que foi FALADO está na
transcrição palavra por palavra (words_all.json), com tempo. Aqui a leitura da
imagem serve só para duas coisas: saber QUAIS palavras faladas cada legenda
mostra (onde ela começa e termina) e onde a legenda original quebra a linha.
O texto que vai para a tela é sempre o das palavras faladas.

Sem dependências além da biblioteca padrão (testável fora do app).
"""
import difflib
import re

_SO = re.compile(r"[^a-z0-9$%']")
_NUM = re.compile(r"^[$€£]?\d[\d.,]*%?$")


def norm(w):
    return _SO.sub("", str(w).lower().replace("’", "'"))


def letras(w):
    return re.sub(r"[^a-z0-9]", "", str(w).lower())


# --------------------------------------------------------------------------
# palavras do áudio
# --------------------------------------------------------------------------
def juntar_tokens(words):
    """O transcritor separa "100" de "%", "15" de ",000" e "$" do número.
    Devolve [[texto, t0, t1], ...] com esses pedaços colados na palavra."""
    out = []
    for w in words:
        t = str(w[0]).strip()
        if not t:
            continue
        cola = bool(out) and (
            t in ("%", "%.", "%,") or re.match(r"^[,.]\d", t) is not None
            or (out[-1][0] in ("$", "US$", "R$") and re.match(r"^\d", t) is not None))
        if cola:
            out[-1][0] += t
            out[-1][2] = float(w[2])
        else:
            out.append([t, float(w[1]), float(w[2])])
    return out


# --------------------------------------------------------------------------
# qual trecho falado cada legenda mostra
# --------------------------------------------------------------------------
def _casar_bloco(linhas_ocr, words, lo, hi):
    """Casa as letras lidas na imagem com as letras faladas em words[lo:hi].
    Devolve (casou, toks, lido):
      casou = {indice da palavra: {linha: letras casadas}}
      toks  = [(texto lido, linha)] na ordem da leitura
      lido  = {indice do token: {indice da palavra: letras casadas}}"""
    fal, dono = [], []                       # letras faladas e de qual palavra
    for j in range(lo, hi):
        for ch in letras(words[j][0]):
            fal.append(ch); dono.append(j)
    lid, linha, tok, toks = [], [], [], []
    for li, ts in enumerate(linhas_ocr):
        for t in ts:
            toks.append((t, li))
            for ch in letras(t):
                lid.append(ch); linha.append(li); tok.append(len(toks) - 1)
    casou, lido = {}, {}
    if not fal or not lid:
        return casou, toks, lido
    sm = difflib.SequenceMatcher(None, lid, fal, autojunk=False)
    for a, b, n in sm.get_matching_blocks():
        if n < 3:                            # letra solta casa com qualquer coisa
            continue
        for k in range(n):
            d = casou.setdefault(dono[b + k], {})
            d[linha[a + k]] = d.get(linha[a + k], 0) + 1
            e = lido.setdefault(tok[a + k], {})
            e[dono[b + k]] = e.get(dono[b + k], 0) + 1
    return casou, toks, lido


_NUMEROS = set("""zero one two three four five six seven eight nine ten eleven twelve
thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty
sixty seventy eighty ninety hundred thousand million billion and dollars dollar cents cent
percent point""".split())
_CURTAS = set("i a to of in on at is it be we he me my so no up or an as by do go if us am oh ok".split())


def _palavra_limpa(t, vocab):
    n = norm(t).strip("'")
    if not n or not re.fullmatch(r"[a-z']+", n):
        return False
    if len(n) < 2 and n not in _CURTAS:
        return False
    return n in vocab


def _escolher_trecho(X, Y, vocab):
    """Entre duas âncoras a imagem mostra X e a transcrição ouviu Y (os dois
    diferentes). Devolve "imagem" só quando a imagem é claramente melhor:
    número escrito em algarismo, ou a transcrição engoliu palavras
    ("had already bought" lido, "got" ouvido). No resto vale o áudio."""
    if not X or not Y:
        return "audio"
    if all(_NUM.match(x.strip(".,!?;:")) for x in X) and all(
            norm(y).strip("'") in _NUMEROS or _NUM.match(y.strip(".,!?;:")) for y in Y):
        # "$59" na tela, "fifty nine dollars" na fala — mas "14,946" falado vale
        # mais que ",946" lido pela metade
        if not any(re.search(r"\d", y) for y in Y):
            return "imagem"
        return "audio"
    if len(X) > len(Y) and all(_palavra_limpa(x, vocab) for x in X) \
            and all(norm(X[k]) != norm(X[k + 1]) for k in range(len(X) - 1)):
        return "imagem"
    return "audio"


def _sem_gagueira(itens):
    """Tira a cópia NÃO lida na imagem de um trecho repetido em seguida
    ("there won't there won't be"): o transcritor às vezes repete palavras
    que foram ditas uma vez só. A cópia que a legenda mostra fica."""
    mudou = True
    while mudou:
        mudou = False
        for tam in (4, 3, 2, 1):
            for i in range(0, len(itens) - 2 * tam + 1):
                a, b = itens[i:i + tam], itens[i + tam:i + 2 * tam]
                if [norm(x[0]) for x in a] != [norm(x[0]) for x in b] or not all(norm(x[0]) for x in a):
                    continue
                if tam == 1 and len(norm(a[0][0])) < 3:
                    continue                 # "no no", "so so": pode ser fala de verdade
                if all(x[2] is None for x in a):
                    del itens[i:i + tam]; mudou = True
                elif all(x[2] is None for x in b):
                    del itens[i + tam:i + 2 * tam]; mudou = True
                if mudou:
                    break
            if mudou:
                break
    return itens


def alinhar_blocos(blocos, words, folga=0.7, vocab=None):
    """blocos = [{"t0", "t1", "linhas": [[token, ...], ...], "npix": n}] —
    TODAS as legendas do trecho, em qualquer ordem; "linhas" é a leitura da
    imagem (vazia na legenda que não foi lida) e "npix" quantas linhas de
    texto a imagem tem. words = palavras faladas [[texto, t0, t1]].

    Devolve, para cada bloco, {"palavras": [indices], "linhas": [[item, ...], ...],
    "ancoras": n}. item = {"t": texto, "j": indice da palavra falada ou None,
    "lido": o mesmo trecho como está na imagem, ou None}. As linhas seguem a
    quebra da legenda original."""
    n = len(words)
    # Medido em VSL real: a legenda sai da tela quando a última palavra dela
    # acaba de ser dita (mediana 0,01 s) e a primeira palavra da legenda
    # seguinte só começa ~0,2 s depois. O meio da palavra decide de quem ela
    # é, com 0,06 s de folga para a legenda que saiu um pouco cedo.
    meio = [(w[1] + w[2]) / 2 - 0.06 for w in words]
    if vocab is None:
        vocab = {norm(w[0]).strip("'") for w in words}
    res = []
    for b in blocos:
        lo = next((j for j in range(n) if words[j][2] > b["t0"] - folga), n)
        hi = next((j for j in range(lo, n) if words[j][1] > b["t1"] + folga), n)
        casou, toks, lido = _casar_bloco(b.get("linhas") or [], words, lo, hi)
        dentro = []
        for j in sorted(casou):
            if sum(casou[j].values()) >= 0.5 * max(1, len(letras(words[j][0]))):
                dentro.append(j)
        # âncora longe do tempo da legenda é coincidência de letras: fora
        dentro = [j for j in dentro if b["t0"] - 1.0 <= meio[j] <= b["t1"] + 1.0]
        anc = set(dentro)
        tok_de = {}                          # token lido -> palavra falada que ele é
        for t, d in lido.items():
            j = max(d, key=d.get)
            if j in anc and d[j] >= 0.5 * max(1, len(letras(toks[t][0]))):
                tok_de[t] = j
        uteis = [t for t in range(len(toks)) if letras(toks[t][0])]
        lin_lidas = len({toks[t][1] for t in tok_de})
        npix = b.get("npix")
        completo = bool(tok_de) and (npix is None or lin_lidas >= npix)
        res.append({"a": dentro[0] if dentro else None, "z": dentro[-1] if dentro else None,
                    "casou": casou, "toks": toks, "lido": lido, "anc": anc, "tok_de": tok_de,
                    "lo": lo, "hi": hi,
                    # a leitura pegou o começo (o fim) da legenda: ela não cresce para trás (frente)
                    "ini_ok": completo and bool(uteis) and uteis[0] in tok_de,
                    "fim_ok": completo and bool(uteis) and uteis[-1] in tok_de})
    ordem = sorted(range(len(blocos)), key=lambda i: blocos[i]["t0"])
    COLA = 0.3
    # 1) legendas lidas vizinhas não disputam a mesma palavra
    lidas = [i for i in ordem if res[i]["a"] is not None]
    for p, q in zip(lidas, lidas[1:]):
        A, B = res[p], res[q]
        if A["z"] >= B["a"]:
            corte = (blocos[p]["t1"] + blocos[q]["t0"]) / 2
            lim = B["a"]
            for j in range(B["a"], A["z"] + 1):
                em_a, em_b = j in A["anc"], j in B["anc"]
                if (em_a and not em_b) or (em_a == em_b and meio[j] < corte):
                    lim = j + 1
            A["z"], B["a"] = lim - 1, lim
    lidas = [i for i in lidas if res[i]["z"] >= res[i]["a"]]
    for i in ordem:
        if res[i]["a"] is not None and res[i]["z"] < res[i]["a"]:
            res[i]["a"] = res[i]["z"] = None
    # 2) pontas: palavra dita enquanto a legenda está na tela e que a leitura perdeu
    for k, i in enumerate(lidas):
        b, r = blocos[i], res[i]
        ant = res[lidas[k - 1]]["z"] if k else -1
        prox = res[lidas[k + 1]]["a"] if k + 1 < len(lidas) else n
        if not r["ini_ok"]:
            while r["a"] - 1 > ant and meio[r["a"] - 1] >= b["t0"]:
                r["a"] -= 1
        if not r["fim_ok"]:
            while r["z"] + 1 < prox and meio[r["z"] + 1] < b["t1"]:
                r["z"] += 1
    # 2b) palavra que ficou sem dono entre duas legendas lidas e coladas: vai
    # para a que NÃO teve a ponta lida (se a leitura viu a última palavra de A,
    # a palavra seguinte não é de A); empate decide pelo tempo
    pos_de = {i: k for k, i in enumerate(ordem)}
    for p, q in zip(lidas, lidas[1:]):
        A, B = res[p], res[q]
        if pos_de[q] != pos_de[p] + 1 or blocos[q]["t0"] - blocos[p]["t1"] >= COLA:
            continue
        if B["a"] - A["z"] <= 1:
            continue
        if A["fim_ok"] and not B["ini_ok"]:
            B["a"] = A["z"] + 1
        elif B["ini_ok"] and not A["fim_ok"]:
            A["z"] = B["a"] - 1
        else:
            corte = (blocos[p]["t1"] + blocos[q]["t0"]) / 2
            lim = B["a"]
            for j in range(A["z"] + 1, B["a"]):
                if meio[j] >= corte:
                    lim = j
                    break
            A["z"], B["a"] = lim - 1, lim
    # 3) legenda sem leitura: fica com o que sobrou entre as vizinhas
    for pos, i in enumerate(ordem):
        r, b = res[i], blocos[i]
        if r["a"] is not None:
            continue
        va = next((ordem[q] for q in range(pos - 1, -1, -1) if res[ordem[q]]["a"] is not None), None)
        vp = next((ordem[q] for q in range(pos + 1, len(ordem)) if res[ordem[q]]["a"] is not None), None)
        piso = res[va]["z"] + 1 if va is not None else 0
        teto = res[vp]["a"] - 1 if vp is not None else n - 1
        # colada numa vizinha lida: a fronteira é a da vizinha; senão, o tempo
        col_a = va is not None and pos and ordem[pos - 1] == va and b["t0"] - blocos[va]["t1"] < COLA
        col_p = vp is not None and pos + 1 < len(ordem) and ordem[pos + 1] == vp \
            and blocos[vp]["t0"] - b["t1"] < COLA
        ts = [j for j in range(max(piso, r["lo"]), min(teto, r["hi"] - 1) + 1)
              if (col_a or meio[j] >= b["t0"]) and (col_p or meio[j] < b["t1"])]
        # colada dos dois lados ainda precisa estar perto do próprio tempo
        ts = [j for j in ts if b["t0"] - 0.9 <= meio[j] <= b["t1"] + 0.9]
        if ts:
            r["a"], r["z"] = ts[0], ts[-1]
    # várias legendas sem leitura em seguida dividem as palavras pelo tempo (regra do meio)
    sem = [i for i in ordem if not res[i]["anc"] and res[i]["a"] is not None]
    for p, q in zip(sem, sem[1:]):
        A, B = res[p], res[q]
        if A["a"] is None or B["a"] is None or A["z"] < B["a"]:
            continue
        corte = (blocos[p]["t1"] + blocos[q]["t0"]) / 2
        lim = B["a"]
        for j in range(B["a"], A["z"] + 1):
            if meio[j] < corte:
                lim = j + 1
        A["z"], B["a"] = lim - 1, lim
    out = []
    for i, b in enumerate(blocos):
        r = res[i]
        if r["a"] is None or r["z"] is None or r["z"] < r["a"]:
            out.append({"palavras": [], "linhas": [], "ancoras": 0})
            continue
        idx = list(range(r["a"], r["z"] + 1))
        toks, casou, tok_de = r["toks"], r["casou"], r["tok_de"]
        pal_de = {}                          # palavra falada -> tokens lidos que são ela
        for t, j in tok_de.items():
            if j in idx:
                pal_de.setdefault(j, []).append(t)
        itens = []                           # [texto, j, lido, linha, último token]
        k = 0
        while k < len(idx):
            j = idx[k]
            ts = sorted(pal_de.get(j, []))
            if ts:
                lid_txt = "".join(toks[t][0] for t in ts) if len(ts) > 1 else toks[ts[0]][0]
                itens.append([words[j][0], j, lid_txt, toks[ts[0]][1], ts[-1]])
                k += 1
                continue
            # trecho sem âncora: a transcrição ouviu Y; a imagem mostra X ali?
            k2 = k
            while k2 < len(idx) and not pal_de.get(idx[k2]):
                k2 += 1
            Y = idx[k:k2]
            t_ant = itens[-1][4] if itens else -1
            t_prox = min(pal_de[idx[k2]]) if k2 < len(idx) else len(toks)
            X = [t for t in range(t_ant + 1, t_prox) if t not in tok_de]
            # palavra lida que foi DITA ali por perto não é palavra que a
            # transcrição engoliu: é leitura fora de ordem
            ja = {norm(words[y][0]) for y in range(r["lo"], r["hi"]) if y not in Y}
            repete = sum(1 for t in X if norm(toks[t][0]) in ja) * 2 >= max(1, len(X))
            if (itens or k2 < len(idx)) and not repete and _escolher_trecho(
                    [toks[t][0] for t in X], [words[y][0] for y in Y], vocab) == "imagem":
                for t in X:
                    itens.append([toks[t][0], None, toks[t][0], toks[t][1], t])
            else:
                for y in Y:
                    c = casou.get(y)
                    itens.append([words[y][0], y, None, max(c, key=c.get) if c else None,
                                  itens[-1][4] if itens else -1])
            k = k2
        itens = _sem_gagueira(itens)
        for q in range(len(itens)):          # sem linha lida: acompanha a vizinha
            if itens[q][3] is None:
                ant = next((itens[x][3] for x in range(q - 1, -1, -1) if itens[x][3] is not None), None)
                prox = next((itens[x][3] for x in range(q + 1, len(itens)) if itens[x][3] is not None), None)
                itens[q][3] = ant if ant is not None else (prox if prox is not None else 0)
        for q in range(1, len(itens)):       # a linha nunca volta para cima
            if itens[q][3] < itens[q - 1][3]:
                itens[q][3] = itens[q - 1][3]
        linhas = []
        for tx, j, ld, li, _t in itens:
            it = {"t": tx, "j": j, "lido": ld}
            if linhas and linhas[-1][0] == li:
                linhas[-1][1].append(it)
            else:
                linhas.append((li, [it]))
        out.append({"palavras": idx, "linhas": [x[1] for x in linhas], "ancoras": len(r["anc"])})
    return out


# --------------------------------------------------------------------------
# como a legenda original escreve (pontuação e maiúsculas)
# --------------------------------------------------------------------------
def estilo_do_texto(blocos):
    """Olha a leitura das legendas originais: elas terminam palavra com vírgula
    e ponto? Devolve {"pontuacao": bool}."""
    tot = pont = 0
    for b in blocos:
        for l in b.get("linhas") or []:
            for t in l:
                if len(letras(t)) >= 2:
                    tot += 1
                    pont += t[-1:] in ",."
    return {"pontuacao": bool(tot >= 20 and pont / tot >= 0.12)}


def palavra_na_tela(falada, com_pontuacao):
    """A palavra falada do jeito que a legenda mostra."""
    t = str(falada).strip()
    if not com_pontuacao:
        t = re.sub(r"[,.;:]+$", "", t)       # ? e ! ficam: fazem parte da frase
        t = re.sub(r"^[\"“”]+|[\"“”]+$", "", t)
    return t


def _normal(t):
    """Maiúsculas "de gente": tudo minúsculo, TUDO MAIÚSCULO ou Só A Primeira."""
    t = re.sub(r"[^A-Za-z]", "", t)
    return bool(t) and (t.islower() or t.isupper() or t.istitle())


def item_na_tela(it, com_pontuacao):
    """Um item do alinhamento do jeito que vai para a tela: a palavra FALADA,
    com a maiúscula inicial que a legenda original usava quando é a mesma
    palavra ("is manufactured" falado, "Is manufactured" na tela)."""
    t = palavra_na_tela(it["t"], com_pontuacao)
    ld = it.get("lido")
    if it.get("j") is None or not ld or not t:
        return t
    if letras(ld) == letras(t) and _normal(ld) and re.match(r"[A-Za-z]", t) and re.match(r"[A-Za-z]", ld):
        if ld[0].isupper() != t[0].isupper() and not (len(t) > 1 and t.isupper()) and t != "I":
            t = (t[0].upper() if ld[0].isupper() else t[0].lower()) + t[1:]
    return t


def texto_das_linhas(linhas, com_pontuacao=False):
    """linhas = saída "linhas" do alinhar_blocos -> ["texto da linha", ...]."""
    return [" ".join(x for x in (item_na_tela(it, com_pontuacao) for it in l) if x)
            for l in linhas]


# --------------------------------------------------------------------------
# troca do nome
# --------------------------------------------------------------------------
def nome_do_termo(find):
    """O nome escrito na troca, de volta do regex que o app monta
    (\\bSentinel[\\s\\-]*Honey[\\s\\-]*Peak\\b -> "Sentinel Honey Peak")."""
    t = str(find).replace("\\b", "").replace("[\\s\\-]*", " ").replace("[\\s\\-]+", " ")
    t = t.replace("\\s*", " ").replace("\\s+", " ").replace("\\-", "-").replace("\\ ", " ")
    t = re.sub(r"\\(.)", r"\1", t)
    if re.search(r"[\[\](){}|^$*+?]", t):
        return ""                            # regex de verdade: não dá para ler o nome
    return re.sub(r"\s+", " ", t).strip()


def achar_nome(toks, nome, minimo=0.84):
    """Onde o nome antigo aparece numa sequência de palavras, tolerando o jeito
    que o transcritor e a leitura escrevem ("Sentinel Honeypeak", "sentinel
    honey peek", "Sentinel Honey Pea", "Sentinel Honey eak").
    Devolve [(i0, i1)] — palavras toks[i0:i1]."""
    alvo = letras(nome)
    partes = [letras(p) for p in nome.split() if letras(p)]
    if len(alvo) < 6 or not partes:
        return []
    L = [letras(t) for t in toks]
    achados, i, n = [], 0, len(toks)
    kmax = len(partes) + 2
    while i < n:
        melhor = None
        if L[i] and L[i][0] == alvo[0]:
            junto = ""
            for k in range(1, kmax + 1):
                if i + k > n:
                    break
                junto += L[i + k - 1]
                if len(junto) > len(alvo) + 4:
                    break
                r = difflib.SequenceMatcher(None, junto, alvo, autojunk=False).ratio()
                # o começo tem de ser o do nome: "Honey" sozinho não é "Honey Peak"
                if r >= minimo and junto[:len(partes[0])] == partes[0][:len(junto)]:
                    if melhor is None or r > melhor[1] + 1e-9:
                        melhor = (k, r)
        if melhor:
            k = melhor[0]
            # o transcritor troca só o fim do nome por outra palavra parecida
            # ("Sentinel Honey. Keep" por "Sentinel Honey Peak"): a palavra
            # seguinte, do tamanho e com as letras do pedaço que faltou, é do nome
            falta = alvo[len("".join(L[i:i + k])):] if alvo.startswith("".join(L[i:i + k])) else ""
            if falta and i + k < n and L[i + k] and abs(len(L[i + k]) - len(falta)) <= 1:
                a_, b_ = list(L[i + k]), list(falta)
                comum = 0
                for ch in a_:
                    if ch in b_:
                        b_.remove(ch); comum += 1
                if 2 * comum / (len(a_) + len(falta)) >= 0.75:
                    k += 1
            achados.append((i, i + k))
            i += k
        else:
            i += 1
    return achados


def _regex_marcas(texto, regs):
    marcas = []
    for r, rep in regs:
        for m in r.finditer(texto):
            if not any(m.start() < f and m.end() > s for s, f, _ in marcas):
                marcas.append((m.start(), m.end(), rep))
    return marcas


def trocar_nomes(linhas_seq, termos):
    """Aplica as trocas na sequência de linhas de legenda (em ordem de tempo).
    termos = [{"find", "replace", "ignorecase"}] do swaps.json. O nome quebrado
    entre duas linhas ou duas legendas vai inteiro para onde começa.
    Devolve (linhas novas, [True/False por linha: o nome estava nela])."""
    regs, nomes = [], []
    for t in termos or []:
        try:
            regs.append((re.compile(t["find"], re.I if t.get("ignorecase", True) else 0),
                         t["replace"]))
        except re.error:
            continue
        nm = nome_do_termo(t["find"])
        if nm:
            nomes.append((nm, t["replace"]))
    g, faixas = "", []
    for t in linhas_seq:
        if g:
            g += " "
        faixas.append((len(g), len(g) + len(t)))
        g += t
    marcas = _regex_marcas(g, regs)
    # variações de escrita do nome que o regex não pega
    pos, toks = [], []
    for m in re.finditer(r"\S+", g):
        pos.append((m.start(), m.end())); toks.append(m.group(0))
    # o nome mais comprido primeiro: "Sentinel Honey Peak" antes de "Sentinel Honey"
    for nm, rep in sorted(nomes, key=lambda x: -len(letras(x[0]))):
        for i0, i1 in achar_nome(toks, nm):
            s, f = pos[i0][0], pos[i1 - 1][1]
            fim = re.search(r"[,.;:!?\"”)]+$", g[s:f])     # pontuação colada no nome fica
            if fim:
                f -= len(fim.group(0))
            sobre = [x for x in marcas if x[0] < f and x[1] > s]
            if sobre:
                # o regex pegou só um pedaço ("Sentinel Honey" de "Sentinel Honey
                # peek"): vale o nome inteiro, senão sobrava "Honey Jell Power peek"
                s = min([s] + [x[0] for x in sobre]); f = max([f] + [x[1] for x in sobre])
                rep = sobre[0][2]
                marcas = [x for x in marcas if x not in sobre]
            marcas.append((s, f, rep))
    marcas.sort()
    novos, tinha = [], []
    for s, f in faixas:
        o, i, achou = "", s, False
        while i < f:
            mk = next((x for x in marcas if x[0] <= i < x[1]), None)
            if mk:
                achou = True
                if mk[0] == i:
                    o += mk[2]
                i = min(f, mk[1])
            else:
                o += g[i]; i += 1
        novos.append(re.sub(r"\s+", " ", o).strip())
        tinha.append(achou)
    return novos, tinha


def sobras_do_nome(texto, termos):
    """Menções do nome antigo que continuam num texto (roteiro final, legenda):
    [trecho]. Lista vazia = nenhuma."""
    achou = []
    toks = re.findall(r"\S+", texto)
    for t in termos or []:
        try:
            for m in re.finditer(t["find"], texto, re.I if t.get("ignorecase", True) else 0):
                achou.append(texto[max(0, m.start() - 30):m.end() + 30].replace("\n", " "))
        except re.error:
            pass
        nm = nome_do_termo(t["find"])
        if nm:
            for i0, i1 in achar_nome(toks, nm):
                tr = " ".join(toks[max(0, i0 - 4):i1 + 4])
                if not any(tr in a or a in tr for a in achou):
                    achou.append(tr)
    return achou


# --------------------------------------------------------------------------
# linhas: mesma quantidade da original, nunca mais
# --------------------------------------------------------------------------
def repartir(palavras, n, medir):
    """Divide as palavras em até n linhas, na ordem, com a menor linha mais
    larga possível. medir(texto) -> largura em px."""
    palavras = [p for p in palavras if p]
    n = max(1, min(n, len(palavras)))
    if n == 1 or not palavras:
        return [" ".join(palavras)] if palavras else []
    melhor = None

    def rec(ini, resto, cortes):
        nonlocal melhor
        if resto == 1:
            ls = cortes + [palavras[ini:]]
            maior = max(medir(" ".join(l)) for l in ls)
            if melhor is None or maior < melhor[0]:
                melhor = (maior, ls)
            return
        for c in range(ini + 1, len(palavras) - resto + 2):
            rec(c, resto - 1, cortes + [palavras[ini:c]])
    rec(0, n, [])
    return [" ".join(l) for l in melhor[1]]


def ajustar_linhas(linhas, max_linhas, largura_max, medir):
    """As linhas como vieram da legenda original; só mexe se passar da largura
    ou do número de linhas. Nunca devolve mais que max_linhas.
    Devolve (linhas, fator de redução da fonte — 1.0 quando coube)."""
    linhas = [l for l in linhas if l and l.strip()]
    if not linhas:
        return [], 1.0
    max_linhas = max(1, int(max_linhas))
    cabe = lambda ls: max(medir(l) for l in ls) <= largura_max
    if len(linhas) <= max_linhas and cabe(linhas):
        return linhas, 1.0
    palavras = " ".join(linhas).split()
    for n in range(min(len(linhas), max_linhas), max_linhas + 1):
        ls = repartir(palavras, n, medir)
        if cabe(ls):
            return ls, 1.0
    ls = repartir(palavras, max_linhas, medir)
    maior = max(medir(l) for l in ls)
    return ls, max(0.5, min(1.0, largura_max / max(1.0, maior)))
