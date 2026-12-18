#!/usr/bin/env python3
"""PrtMCP - servidor MCP da impressora Lexmark X864de (rede, protocolo IPP). Versao: ver VERSAO.

Fala direto com a impressora (sem driver, sem spooler do Windows).
Dependencias: mcp (FastMCP) e pymupdf  ->  pip install -r requirements.txt

Variaveis de ambiente (todas opcionais):
  IMPRESSORA_HOSTS      lista separada por virgula, na ordem de tentativa
                        (padrao: 192.168.0.22,Genoveva.local,192.168.0.23)
  IMPRESSORA_PORTA      porta IPP (padrao 631)
  IMPRESSORA_FORMATO    "pcl" (padrao, raster 1 bit, deterministico) ou "ps" (cinza 8 bits)
  IMPRESSORA_MAX_FOLHAS limite de paginas/folhas por trabalho sem confirmacao do usuario (padrao 5)

Bandejas (padrao do autor; troque em prtmcp.json, ver prtmcp.exemplo.json, ou IMPRESSORA_CONFIG=caminho):
  tray-1 = A4 (padrao para A4) | tray-2 = A3 (padrao para A3) | tray-3 = vazia
  tray-4 = A4 de DESCARTE/RASCUNHO, so pode receber impressao de UM lado (nunca duplex nem caderninho);
           so e usada quando o usuario pede rascunho (rascunho=true)

Modos de impressao:
  normal      1 pagina por face (ou N por face com paginas_por_folha), duplex opcional
  caderninho  livreto dobrado: reordena as paginas, 2 por face em paisagem, frente e verso;
              dobre as folhas ao meio e empilhe (A3 -> livreto A4; A4 -> livreto A5)
"""
import base64, datetime as dt, http.client, io, json, math, os, re, struct, sys, time, zlib
from pathlib import Path
from mcp.server.fastmcp import FastMCP

VERSAO = "1.03"  # historico: 1.03 sem a moldura externa em volta das paginas no caderninho (ela ia ate a beirada da folha e perdia o lado do vinco; continua so no N-up); 1.02 renomeado PrtMCP, bandejas fixas (tray-4 = rascunho 1 lado), limite 5 paginas; 1.01 versao inicial
HERE = Path(__file__).resolve().parent
HOSTS = [h.strip() for h in os.environ.get("IMPRESSORA_HOSTS", "192.168.0.22,Genoveva.local,192.168.0.23").split(",") if h.strip()]
PORTA = int(os.environ.get("IMPRESSORA_PORTA", "631"))
FORMATO = os.environ.get("IMPRESSORA_FORMATO", "pcl").lower()
MAX_FOLHAS = int(os.environ.get("IMPRESSORA_MAX_FOLHAS", "5"))
BANDEJA_PADRAO = {"a4": "tray-1", "a3": "tray-2"}  # demais papeis: automatico (a impressora escolhe)
ROTULOS_BANDEJA = {"tray-1": "bandeja 1 - papel A4 normal", "tray-2": "bandeja 2 - papel A3 normal", "tray-3": "bandeja 3 - vazia",
                   "tray-4": "bandeja 4 - A4 de RASCUNHO (so 1 lado, nunca duplex)", "alternate": "alternativa/multiuso"}
BANDEJA_RASCUNHO = "tray-4"
# Bandejas da SUA impressora: copie prtmcp.exemplo.json para prtmcp.json (ao lado deste arquivo) ou aponte
# IMPRESSORA_CONFIG para outro caminho. Chaves: bandeja_padrao {"a4":"tray-1",...}, rotulos {"tray-1":"texto",...},
# bandeja_rascunho ("tray-4", ou "" se nao houver). O que nao estiver no arquivo fica como acima.
_cfg = Path(os.environ.get("IMPRESSORA_CONFIG", str(HERE / "prtmcp.json")))
if _cfg.is_file():
    try:
        _c = json.loads(_cfg.read_text(encoding="utf-8"))
        BANDEJA_PADRAO = _c.get("bandeja_padrao", BANDEJA_PADRAO)
        ROTULOS_BANDEJA = _c.get("rotulos", ROTULOS_BANDEJA)
        BANDEJA_RASCUNHO = _c.get("bandeja_rascunho", BANDEJA_RASCUNHO)
    except Exception as _e:
        print("PrtMCP: prtmcp.json invalido (%s); usando bandejas padrao" % _e, file=sys.stderr)
CAMINHO_IPP = "/ipp/print"
PASTA_COPIAS = HERE / "impressos"
HISTORICO = HERE / "historico.jsonl"
MARGEM_FISICA_MM = 4.23  # area nao imprimivel da X864de (media-*-margin = 423)

mcp = FastMCP("prtmcp")

# nome: (media IPP, largura pt, altura pt, codigo PCL ou None)
PAPEIS = {
    "a3": ("iso_a3_297x420mm", 841.89, 1190.55, 27),
    "a4": ("iso_a4_210x297mm", 595.28, 841.89, 26),
    "a5": ("iso_a5_148x210mm", 419.53, 595.28, None),
    "b4": ("jis_b4_257x364mm", 728.50, 1031.81, None),
    "b5": ("jis_b5_182x257mm", 515.91, 728.50, None),
    "carta": ("na_letter_8.5x11in", 612.0, 792.0, None),
    "oficio": ("na_legal_8.5x14in", 612.0, 1008.0, None),
    "tabloide": ("na_ledger_11x17in", 792.0, 1224.0, None),
}

# ------------------------------------------------------------------ IPP (cliente minimo)
_req = [0]
_host_ok = [None]
OPS = {"print": 0x02, "validate": 0x04, "cancel": 0x08, "job_attrs": 0x09, "jobs": 0x0A,
       "printer_attrs": 0x0B, "pause": 0x10, "resume": 0x11, "purge": 0x12}
ESTADO_IMPRESSORA = {3: "ociosa (pronta)", 4: "imprimindo", 5: "parada"}
ESTADO_JOB = {3: "na fila", 4: "retido", 5: "imprimindo", 6: "parado", 7: "cancelado", 8: "abortado", 9: "concluido"}
MOTIVOS = {
    "media-empty": "SEM PAPEL em alguma bandeja", "media-needed": "precisa de papel", "media-jam": "ATOLAMENTO de papel",
    "media-low": "pouco papel", "toner-low": "toner acabando", "toner-empty": "TONER ACABOU", "marker-supply-low": "toner acabando",
    "marker-supply-empty": "TONER ACABOU", "cover-open": "tampa aberta", "door-open": "porta aberta", "offline": "fora de linha",
    "paused": "pausada", "spool-area-full": "memoria de spool cheia", "input-tray-missing": "bandeja de entrada ausente",
    "output-area-full": "bandeja de saida cheia", "output-tray-missing": "bandeja de saida ausente", "none": "nenhum aviso",
    "other": "outro", "moving-to-paused": "pausando", "shutdown": "desligando", "connecting-to-device": "conectando",
    "timed-out": "tempo esgotado", "stopping": "parando", "stopped-partly": "parada em parte", "developer-low": "revelador acabando",
    "fuser-over-temp": "fusor quente demais", "fuser-under-temp": "fusor frio demais", "opc-near-eol": "fotocondutor perto do fim",
    "opc-life-over": "FOTOCONDUTOR no fim", "interlock-open": "trava aberta",
}


def _attr(tag, name, value):
    nb = name.encode()
    if isinstance(value, bool):
        vb = b"\x01" if value else b"\x00"
    elif isinstance(value, int):
        vb = struct.pack(">i", value)
    elif isinstance(value, bytes):
        vb = value
    else:
        vb = str(value).encode("utf-8")
    return bytes([tag]) + struct.pack(">H", len(nb)) + nb + struct.pack(">H", len(vb)) + vb


def _multi(tag, name, valores):
    return b"".join(_attr(tag, name if i == 0 else "", v) for i, v in enumerate(valores))


def _montar(op, host, op_attrs=(), job_attrs=(), dados=b""):
    _req[0] += 1
    b = b"\x02\x00" + struct.pack(">HI", op, _req[0]) + b"\x01"
    b += _attr(0x47, "attributes-charset", "utf-8") + _attr(0x48, "attributes-natural-language", "en")
    b += _attr(0x45, "printer-uri", "ipp://%s%s" % (host, CAMINHO_IPP))
    b += b"".join(op_attrs)
    if job_attrs:
        b += b"\x02" + b"".join(job_attrs)
    return b + b"\x03" + dados


def _decodifica(t, raw):
    if t in (0x21, 0x23):
        return struct.unpack(">i", raw)[0] if len(raw) == 4 else raw
    if t == 0x22:
        return bool(raw[0])
    if t == 0x33 and len(raw) == 8:
        return tuple(struct.unpack(">ii", raw))
    if t == 0x32 and len(raw) == 9:
        x, y, u = struct.unpack(">iib", raw)
        return "%dx%d%s" % (x, y, "dpi" if u == 3 else "dpcm")
    if t == 0x31 and len(raw) >= 11:
        a, mo, d, h, mi, s = struct.unpack(">HBBBBB", raw[:7])
        return "%04d-%02d-%02d %02d:%02d:%02d" % (a, mo, d, h, mi, s)
    if t in (0x41, 0x42, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49, 0x35, 0x36):
        return raw.decode("utf-8", "replace")
    return raw


def _colecao(d, p):
    obj, nome = {}, None
    while True:
        t = d[p]; p += 1
        nl = struct.unpack(">H", d[p:p + 2])[0]; p += 2 + nl
        vl = struct.unpack(">H", d[p:p + 2])[0]; raw = d[p + 2:p + 2 + vl]; p += 2 + vl
        if t == 0x37:
            return obj, p
        if t == 0x4A:
            nome = raw.decode(); obj[nome] = []; continue
        if t == 0x34:
            v, p = _colecao(d, p)
        else:
            v = _decodifica(t, raw)
        obj[nome].append(v)


def _interpreta(d):
    status = struct.unpack(">H", d[2:4])[0]
    p, grupos, cur, ultimo = 8, [], None, None
    while p < len(d):
        t = d[p]; p += 1
        if t == 0x03:
            break
        if t <= 0x0F:
            cur = {"_g": t}; grupos.append(cur); ultimo = None; continue
        nl = struct.unpack(">H", d[p:p + 2])[0]; nome = d[p + 2:p + 2 + nl].decode(); p += 2 + nl
        vl = struct.unpack(">H", d[p:p + 2])[0]; raw = d[p + 2:p + 2 + vl]; p += 2 + vl
        if t == 0x34:
            v, p = _colecao(d, p)
        else:
            v = _decodifica(t, raw)
        if nl:
            ultimo = nome; cur[ultimo] = [v]
        else:
            cur[ultimo].append(v)
    return status, grupos


def _post(host, corpo, timeout):
    c = http.client.HTTPConnection(host, PORTA, timeout=timeout)
    try:
        c.request("POST", CAMINHO_IPP, body=corpo, headers={"Content-Type": "application/ipp", "Accept": "application/ipp"})
        r = c.getresponse(); d = r.read()
        if r.status != 200:
            raise RuntimeError("HTTP %d da impressora" % r.status)
        return d
    finally:
        c.close()


def ipp(op, op_attrs=(), job_attrs=(), dados=b"", timeout=30, host=None):
    """Envia uma operacao IPP. Sem `host`, tenta os enderecos da lista ate um responder."""
    cand = [host] if host else ([_host_ok[0]] if _host_ok[0] else []) + [h for h in HOSTS if h != _host_ok[0]]
    ultimo = None
    for h in cand:
        try:
            st, g = _interpreta(_post(h, _montar(op, h, op_attrs, job_attrs, dados), timeout))
            _host_ok[0] = h
            return st, g, h
        except (OSError, http.client.HTTPException, RuntimeError) as e:
            ultimo = e
    raise RuntimeError("A impressora nao respondeu em %s (%s). Ela esta ligada e na rede? Se o IP mudou, ajuste IMPRESSORA_HOSTS." % (cand, ultimo))


def _grupo(grupos, tag):
    for g in grupos:
        if g["_g"] == tag:
            return g
    return {}


def _val(g, nome, padrao=None):
    v = g.get(nome)
    return v[0] if v else padrao


def _ok(st):
    return st < 0x0100


def _atributos_impressora():
    st, g, h = ipp(OPS["printer_attrs"], [_attr(0x44, "requested-attributes", "all")])
    if not _ok(st):
        raise RuntimeError("IPP erro 0x%04x ao ler a impressora" % st)
    return _grupo(g, 0x04), h


def _trad_motivo(r):
    base = re.sub(r"-(warning|error|report)$", "", r)
    sev = {"warning": "aviso", "error": "ERRO", "report": "info"}.get(r.rsplit("-", 1)[-1], "")
    return "%s%s" % (MOTIVOS.get(base, base), " [%s]" % sev if sev and base != "none" else "")


def _tempo(s):
    s = int(s); d, s = divmod(s, 86400); h, s = divmod(s, 3600); m, _ = divmod(s, 60)
    return ("%dd " % d if d else "") + "%dh%02dmin" % (h, m)


def _bandejas(pa):
    cols = pa.get("media-col-ready", [])
    out = []
    for c in cols:
        ms = (c.get("media-size") or [{}])[0]
        x, y = (ms.get("x-dimension") or [0])[0], (ms.get("y-dimension") or [0])[0]
        fonte = (c.get("media-source") or ["?"])[0]
        out.append("%s: %s (%dx%d mm)" % (ROTULOS_BANDEJA.get(fonte, fonte), _nome_papel(x, y), round(x / 100), round(y / 100)))
    return out


def _nome_papel(x, y):
    for n, (_, w, h, _c) in PAPEIS.items():
        if abs(x / 100 * 72 / 25.4 - w) < 4 and abs(y / 100 * 72 / 25.4 - h) < 4:
            return n.upper()
    return "tamanho especial"


# ------------------------------------------------------------------ PyMuPDF
def _fitz():
    try:
        import pymupdf as f
    except ImportError:
        try:
            import fitz as f
        except ImportError:
            raise RuntimeError("Falta o PyMuPDF. Rode no PowerShell:  pip install pymupdf")
    return f


def _abrir(caminho="", b64="", tipo="pdf"):
    f = _fitz()
    if caminho:
        p = Path(os.path.expanduser(caminho))
        if not p.exists():
            raise RuntimeError("Arquivo nao encontrado: %s" % caminho)
        doc = f.open(str(p))
    elif b64:
        doc = f.open(stream=base64.b64decode(b64), filetype=(tipo or "pdf").lstrip("."))
    else:
        raise RuntimeError("Informe `caminho` (arquivo no PC) ou `conteudo_base64`.")
    if not doc.is_pdf:
        doc = f.open("pdf", doc.convert_to_pdf())
    return doc


def _selecao(spec, n):
    if not spec or not spec.strip():
        return list(range(n))
    idx = []
    for parte in spec.replace(" ", "").split(","):
        if not parte:
            continue
        m = re.fullmatch(r"(\d*)-(\d*)", parte)
        if m:
            a = int(m.group(1) or 1); b = int(m.group(2) or n)
            idx += [i - 1 for i in range(a, b + 1)]
        elif parte.isdigit():
            idx.append(int(parte) - 1)
        else:
            raise RuntimeError("Intervalo de paginas invalido: %r" % parte)
    idx = [i for i in idx if 0 <= i < n]
    if not idx:
        raise RuntimeError("Nenhuma pagina valida em %r (o documento tem %d)." % (spec, n))
    return idx


def _grade(n, Pw, Ph, sw, sh, m, g, forcar=None, colunas=None):
    melhor = None
    for orient in ("retrato", "paisagem"):
        if forcar and orient != forcar:
            continue
        w, h = (Pw, Ph) if orient == "retrato" else (Ph, Pw)
        for c in range(1, n + 1):
            if n % c or (colunas and c != colunas):
                continue
            r = n // c
            cw = (w - 2 * m - (c - 1) * g) / c; ch = (h - 2 * m - (r - 1) * g) / r
            esc = min(cw / sw, ch / sh)
            cand = (esc, orient == "retrato", c, r, w, h, cw, ch, orient)
            if melhor is None or cand[0] > melhor[0] + 1e-6 or (abs(cand[0] - melhor[0]) <= 1e-6 and cand[1] and not melhor[1]):
                melhor = cand
    return melhor


def _montar_folhas(src, indices, papel, modo, por_folha, moldura):
    """Devolve (doc_logico, orientacao). Cada pagina do doc e uma face de folha."""
    f = _fitz()
    _, Pw, Ph, _c = PAPEIS[papel]
    sw = max(src[i].rect.width for i in indices); sh = max(src[i].rect.height for i in indices)
    if modo == "caderninho":
        n = 2
        seq = list(indices) + [None] * (-len(indices) % 4)
        N = len(seq); ordem = []
        for k in range(N // 4):
            ordem += [seq[N - 1 - 2 * k], seq[2 * k], seq[2 * k + 1], seq[N - 2 - 2 * k]]
        seq = ordem
        m, g = 14.0, 0.0
        gr = _grade(2, Pw, Ph, sw, sh, m, g, forcar="paisagem", colunas=2)
    else:
        n = max(1, por_folha); seq = list(indices)
        m, g = (0.0, 0.0) if n == 1 else (10.0, 6.0)
        gr = _grade(n, Pw, Ph, sw, sh, m, g)
    _, _, c, r, w, h, cw, ch, orient = gr
    out = f.open()
    for k in range(0, len(seq), n):
        pg = out.new_page(width=w, height=h)
        for j, idx in enumerate(seq[k:k + n]):
            if idx is None:
                continue
            x0 = m + (j % c) * (cw + g); y0 = m + (j // c) * (ch + g)
            rc = f.Rect(x0, y0, x0 + cw, y0 + ch)
            pg.show_pdf_page(rc, src, idx)
            if moldura and n > 1:
                pg.draw_rect(rc, color=(0.55, 0.55, 0.55), width=0.4)
    return out, orient


def _raster(pagina, dpi, rot):
    f = _fitz()
    if rot:
        pagina.set_rotation(rot)
    pix = pagina.get_pixmap(matrix=f.Matrix(dpi / 72.0, dpi / 72.0), colorspace=f.csGRAY, alpha=False)
    return pix.width, pix.height, pix.samples


def _pcl(paginas, dpi, duplex_code, papel_code, limiar):
    ESC = b"\x1b"
    o = io.BytesIO()
    o.write(ESC + b"E" + ESC + b"&u%dD" % dpi + ESC + b"*t%dR" % dpi + ESC + b"&l0O")
    if papel_code:
        o.write(ESC + b"&l%dA" % papel_code)
    o.write(ESC + b"&l%dS" % duplex_code)
    corte = int(round(MARGEM_FISICA_MM / 25.4 * dpi / 8.0)) * 8  # a origem do PCL fica na margem fisica
    tabela = bytes([49 if i < limiar else 48 for i in range(256)])
    for (w, h, amostras) in paginas:
        largura = w - corte; largura += -largura % 8; nb = largura // 8
        o.write(ESC + b"*p0x0Y" + ESC + b"*r0F" + ESC + b"*r%dS" % largura + ESC + b"*r1A" + ESC + b"*b0M")
        for y in range(corte, h):
            linha = amostras[y * w + corte:(y + 1) * w].translate(tabela)
            linha += b"0" * (largura - len(linha))
            o.write(ESC + b"*b%dW" % nb + int(linha, 2).to_bytes(nb, "big"))
        o.write(ESC + b"*rC" + b"\x0c")
    o.write(ESC + b"E")
    return o.getvalue()


def _postscript(paginas, Wpt, Hpt, duplex, tumble):
    o = io.BytesIO()
    o.write(("%%!PS-Adobe-3.0\n%%%%Creator: impressora_mcp %s\n%%%%Pages: %d\n%%%%EndComments\n" % (VERSAO, len(paginas))).encode())
    o.write(("<< /PageSize [%.2f %.2f] /Duplex %s /Tumble %s >> setpagedevice\n" % (Wpt, Hpt, str(duplex).lower(), str(tumble).lower())).encode())
    for i, (w, h, amostras) in enumerate(paginas, 1):
        z = base64.a85encode(zlib.compress(amostras, 6), wrapcol=76)
        o.write(("%%%%Page: %d %d\ngsave /DeviceGray setcolorspace %.2f %.2f scale\n" % (i, i, Wpt, Hpt)).encode())
        o.write(("currentfile /ASCII85Decode filter /FlateDecode filter /F exch def\n<< /ImageType 1 /Width %d /Height %d /BitsPerComponent 8 "
                 "/Decode [0 1] /ImageMatrix [%d 0 0 -%d 0 %d] /DataSource F >> image\n" % (w, h, w, h, h)).encode())
        o.write(z + b"~>\nF closefile\ngrestore showpage\n")
    o.write(b"%%EOF\n")
    return o.getvalue()


# ------------------------------------------------------------------ nucleo de impressao
def _imprimir_doc(src, nome, paginas="", modo="normal", por_folha=1, duplex=False, virar="auto", papel="a4",
                  bandeja="auto", copias=1, dpi=0, formato="", simular=False, confirmar_excesso=False, limiar=150, rascunho=False):
    papel = papel.lower().replace("-", "").strip()
    if papel not in PAPEIS:
        raise RuntimeError("Papel %r nao suportado. Use: %s" % (papel, ", ".join(PAPEIS)))
    if rascunho:
        bandeja = BANDEJA_RASCUNHO
    if bandeja == BANDEJA_RASCUNHO:  # a bandeja 4 so aceita papel ja usado de um lado
        if papel != "a4":
            return "NAO IMPRIMI: a bandeja 4 (rascunho) so tem papel A4."
        if duplex or modo.lower() in ("caderninho", "livreto", "caderno"):
            return "NAO IMPRIMI: a bandeja 4 tem papel de descarte que so pode ser impresso de UM lado (nada de duplex nem caderninho). Use a bandeja 1 (A4 novo) ou tire o duplex."
    if not bandeja or bandeja == "auto":
        bandeja = BANDEJA_PADRAO.get(papel, "auto")
    modo = modo.lower().strip()
    if modo in ("livreto", "caderno"):
        modo = "caderninho"
    if modo not in ("normal", "caderninho"):
        raise RuntimeError("modo deve ser 'normal' ou 'caderninho'")
    if por_folha not in (1, 2, 3, 4, 6, 8, 9, 12, 16):
        raise RuntimeError("paginas_por_folha deve ser 1, 2, 3, 4, 6, 8, 9, 12 ou 16")
    copias = max(1, min(int(copias), 999))
    formato = (formato or FORMATO).lower()
    dpi = int(dpi) or (600 if formato == "pcl" else 300)
    indices = _selecao(paginas, src.page_count)
    media, Pw, Ph, pcl_papel = PAPEIS[papel]
    logico, orient = _montar_folhas(src, indices, papel, modo, por_folha, moldura=(modo != "caderninho"))  # moldura so separa paginas no N-up; no livreto nao
    faces = logico.page_count
    if modo == "caderninho":
        duplex = True
    if virar not in ("auto", "longa", "curta"):
        raise RuntimeError("virar deve ser auto, longa ou curta")
    if virar == "auto":
        virar = "curta" if (orient == "paisagem" or modo == "caderninho") else "longa"  # bordas da folha fisica (retrato)
    sides = "one-sided" if not duplex else ("two-sided-short-edge" if virar == "curta" else "two-sided-long-edge")
    folhas = math.ceil(faces / 2) if duplex else faces
    total = folhas * copias
    desc = "%s | %s | %s%s | %s | %d copia(s) | %d pagina(s) do documento -> %d face(s), %d folha(s) por copia (%d no total)" % (
        nome, "caderninho (livreto dobrado)" if modo == "caderninho" else ("%d por folha" % por_folha if por_folha > 1 else "normal"),
        papel.upper(), " [" + ROTULOS_BANDEJA.get(bandeja, bandeja) + "]" if bandeja != "auto" else "", {"one-sided": "so frente", "two-sided-long-edge": "duplex (vira na borda longa)", "two-sided-short-edge": "duplex (vira na borda curta)"}[sides],
        copias, len(indices), faces, folhas, total)
    if (len(indices) * copias > MAX_FOLHAS or total > MAX_FOLHAS) and not confirmar_excesso:
        return "NAO IMPRIMI ainda: %s.\nPASSA DE %d PAGINAS/FOLHAS. Pergunte ao usuario se pode imprimir e, so com o sim dele, repita com confirmar_excesso=true." % (desc, MAX_FOLHAS)
    ja = [_attr(0x21, "copies", copias), _attr(0x44, "sides", sides), _attr(0x44, "media", media), _attr(0x44, "output-mode", "monochrome")]
    if bandeja and bandeja != "auto":
        ja.append(_attr(0x44, "media-source", bandeja))
    if formato == "pcl":
        ja.append(_attr(0x32, "printer-resolution", struct.pack(">iib", dpi, dpi, 3)))
    fmt = "application/vnd.hp-PCL" if formato == "pcl" else "application/postscript"
    op = [_attr(0x42, "requesting-user-name", "claude"), _attr(0x42, "job-name", nome[:60]), _attr(0x49, "document-format", fmt)]
    pa, host = _atributos_impressora()
    st, g, _h = ipp(OPS["validate"], op, ja, host=host)
    if not _ok(st):
        return "NAO IMPRIMI: a impressora recusou o trabalho na validacao (IPP 0x%04x). %s" % (st, desc)
    if simular:
        PASTA_COPIAS.mkdir(exist_ok=True)
        prev = PASTA_COPIAS / ("previa_%s.pdf" % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
        logico.save(str(prev))
        return "SIMULACAO (nada foi impresso; a impressora aceitou os parametros): %s.\nPrevia das faces em %s" % (desc, prev)
    rot = 90 if orient == "paisagem" else 0
    paginas_r = []
    for i in range(faces):
        pg = logico[i]
        w, h, am = _raster(pg, dpi, rot)
        paginas_r.append((w, h, am))
    if formato == "pcl":
        dados = _pcl(paginas_r, dpi, {"one-sided": 0, "two-sided-long-edge": 1, "two-sided-short-edge": 2}[sides], pcl_papel, limiar)
    else:
        dados = _postscript(paginas_r, Pw, Ph, duplex, virar == "curta")
    PASTA_COPIAS.mkdir(exist_ok=True)
    copia = PASTA_COPIAS / ("%s_%s.pdf" % (dt.datetime.now().strftime("%Y%m%d-%H%M%S"), re.sub(r"[^\w.-]+", "_", nome)[:40]))
    logico.save(str(copia))
    st, g, _h = ipp(OPS["print"], op, ja, dados=dados, timeout=300, host=host)
    if not _ok(st):
        return "ERRO: a impressora recusou o envio (IPP 0x%04x). %s" % (st, desc)
    jid = _val(_grupo(g, 0x02), "job-id")
    estado = ""
    if jid:
        for _ in range(25):
            time.sleep(1)
            s2, g2, _h = ipp(OPS["job_attrs"], [_attr(0x21, "job-id", jid)], host=host)
            if not _ok(s2):
                break
            a = _grupo(g2, 0x02); js = _val(a, "job-state", 0)
            estado = "%s%s" % (ESTADO_JOB.get(js, js), " (%s)" % ", ".join(a.get("job-state-reasons", [])) if a.get("job-state-reasons") else "")
            if js in (7, 8, 9):
                break
    with open(HISTORICO, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"quando": dt.datetime.now().isoformat(timespec="seconds"), "job": jid, "nome": nome, "modo": modo, "papel": papel,
                             "sides": sides, "copias": copias, "folhas": total, "formato": formato, "copia": str(copia)}, ensure_ascii=False) + "\n")
    return "ENVIADO (job #%s, formato %s, %d dpi): %s.\nEstado: %s.\nCopia do que foi enviado: %s" % (jid, formato.upper(), dpi, desc, estado or "enviado", copia)


# ------------------------------------------------------------------ ferramentas MCP
@mcp.tool()
def impressora_status() -> str:
    """Estado da impressora Lexmark: pronta/imprimindo/parada, avisos (sem papel, toner, atolamento), nivel de toner,
    papel carregado em cada bandeja, fila e endereco. Use antes de imprimir para conferir se ha papel A3/A4."""
    pa, host = _atributos_impressora()
    n = pa.get("marker-names", []); lv = pa.get("marker-levels", []); lo = pa.get("marker-low-levels", [])
    toner = ["%s: %s%%%s" % (n[i] if i < len(n) else "toner", lv[i], " (BAIXO)" if i < len(lo) and isinstance(lv[i], int) and lv[i] <= lo[i] else "") for i in range(len(lv))]
    motivos = [_trad_motivo(r) for r in pa.get("printer-state-reasons", [])]
    return "\n".join([
        "Impressora: %s em %s (PrtMCP v%s)" % (_val(pa, "printer-make-and-model"), host, VERSAO),
        "Estado: %s | aceitando trabalhos: %s" % (ESTADO_IMPRESSORA.get(_val(pa, "printer-state"), _val(pa, "printer-state")), "sim" if _val(pa, "printer-is-accepting-jobs") else "NAO"),
        "Avisos: %s" % ("; ".join(motivos) or "nenhum"),
        "Toner: %s" % (", ".join(toner) or "n/d"),
        "Papel carregado: %s" % ("; ".join(_bandejas(pa)) or "n/d"),
        "Trabalhos na fila: %s | velocidade: %s ppm | ligada ha %s" % (_val(pa, "queued-job-count", 0), _val(pa, "pages-per-minute", "?"), _tempo(_val(pa, "printer-up-time", 0))),
    ])


@mcp.tool()
def impressora_capacidades() -> str:
    """Tudo que a impressora declara suportar: papeis, bandejas, tipos de midia, duplex, paginas por folha, resolucoes, formatos e operacoes."""
    pa, host = _atributos_impressora()
    ops = {2: "imprimir", 3: "imprimir por URI", 4: "validar", 8: "cancelar", 9: "ver trabalho", 10: "listar trabalhos", 11: "ler atributos", 16: "pausar", 17: "retomar", 18: "limpar fila"}
    res = [str(x) if not isinstance(x, bytes) else "?" for x in pa.get("printer-resolution-supported", [])]
    return "\n".join([
        "Modelo: %s (%s ppm, monocromatica)" % (_val(pa, "printer-make-and-model"), _val(pa, "pages-per-minute")),
        "Papeis: %s" % ", ".join(pa.get("media-supported", [])),
        "Bandejas/fontes: %s" % ", ".join(pa.get("media-source-supported", [])),
        "Tipos de midia: %s" % ", ".join(pa.get("media-type-supported", [])),
        "Duplex (sides): %s" % ", ".join(pa.get("sides-supported", [])),
        "Paginas por folha (number-up): %s" % ", ".join(str(x) for x in pa.get("number-up-supported", [])),
        "Formatos aceitos: %s" % ", ".join(pa.get("document-format-supported", [])),
        "Operacoes IPP: %s" % ", ".join(ops.get(o, str(o)) for o in pa.get("operations-supported", [])),
        "Cópias: 1 a 999 | saida: %s | modos de cor: %s" % (", ".join(pa.get("output-bin-supported", [])), ", ".join(pa.get("output-mode-supported", []))),
        "Observacao: scanner/copiadora/fax do equipamento nao sao expostos por IPP; so impressao e gerenciamento de fila.",
    ])


@mcp.tool()
def impressora_imprimir_arquivo(caminho: str = "", conteudo_base64: str = "", tipo_arquivo: str = "pdf", nome: str = "",
                                paginas: str = "", modo: str = "normal", paginas_por_folha: int = 1, duplex: bool = False,
                                virar: str = "auto", papel: str = "a4", bandeja: str = "auto", copias: int = 1,
                                resolucao_dpi: int = 0, simular: bool = False, confirmar_excesso: bool = False, rascunho: bool = False) -> str:
    """Imprime um PDF, imagem (png/jpg/bmp/tif/svg) ou outro documento (xps, epub...).
    Origem: `caminho` (arquivo no PC do usuario) OU `conteudo_base64` (+ `tipo_arquivo`, ex. "pdf").
    O usuario diz ao pedir: modo ("normal" ou "caderninho" = livreto dobrado: reordena as paginas, 2 por face, frente e verso,
    para dobrar as folhas ao meio), duplex (sim/nao; no caderninho e sempre duplex), papel ("a4" ou "a3"; outros: a5, b4, b5, carta, oficio, tabloide).
    Se ele nao disser: modo normal, sem duplex, A4. `paginas`: ex. "1-3,5,8-". `paginas_por_folha`: 1,2,4,6,9,12,16 (so no modo normal).
    `virar`: auto/longa/curta (borda da folha fisica). `simular=true` valida e gera previa sem imprimir.
    Caderninho funciona em A4 (livreto A5) e em A3 (livreto A4, o "caderno A4").
    BANDEJAS: A4 sai da bandeja 1 e A3 da bandeja 2 (automatico). A bandeja 4 tem papel de DESCARTE ja impresso de um lado: so e usada com rascunho=true
    (o usuario pediu "rascunho"), e nunca com duplex ou caderninho.
    REGRA DO USUARIO: acima de 5 paginas (ou 5 folhas) PERGUNTE ANTES de imprimir e so use confirmar_excesso=true depois do sim dele."""
    doc = _abrir(caminho, conteudo_base64, tipo_arquivo)
    return _imprimir_doc(doc, nome or (Path(caminho).stem if caminho else "documento"), paginas, modo, paginas_por_folha, duplex, virar, papel, bandeja, copias, resolucao_dpi, "", simular, confirmar_excesso, rascunho=rascunho)


@mcp.tool()
def impressora_imprimir_html(html: str, titulo: str = "documento", css: str = "", modo: str = "normal", paginas_por_folha: int = 1,
                             duplex: bool = False, papel: str = "a4", margem_mm: float = 15.0, bandeja: str = "auto", copias: int = 1,
                             simular: bool = False, confirmar_excesso: bool = False, rascunho: bool = False) -> str:
    """Monta um documento a partir de HTML+CSS simples (titulos, listas, tabelas, negrito, cores em tons de cinza) e imprime.
    E o jeito mais barato de imprimir uma lista/checklist/tabela criada na hora: nao precisa gerar PDF.
    Dica: para caixa de marcar use "[ ]" (glifos Unicode podem faltar na fonte). Mesmas opcoes de modo/duplex/papel de impressora_imprimir_arquivo.
    No modo caderninho o texto e paginado em `papel` dividido ao meio (A3 -> paginas A4; A4 -> paginas A5)."""
    f = _fitz()
    base = "A5" if (modo.lower() in ("caderninho", "livreto") and papel.lower() == "a4") else ("A4" if modo.lower() in ("caderninho", "livreto") and papel.lower() == "a3" else papel.lower())
    if base not in PAPEIS and base.lower() not in PAPEIS:
        raise RuntimeError("papel invalido")
    _, w, h, _c = PAPEIS[base.lower()]
    m = margem_mm / 25.4 * 72
    css_base = "body{font-family:sans-serif;font-size:11pt;line-height:1.35} h1{font-size:20pt} h2{font-size:15pt} li{margin-bottom:3pt} td,th{padding:3pt 6pt;border:0.5pt solid #888} table{border-collapse:collapse}"
    story = f.Story(html=html, user_css=css_base + css)
    buf = io.BytesIO(); wr = f.DocumentWriter(buf)
    media = f.Rect(0, 0, w, h); area = media + (m, m, -m, -m)
    mais = 1
    while mais:
        dev = wr.begin_page(media); mais, _ = story.place(area); story.draw(dev); wr.end_page()
    wr.close()
    doc = f.open("pdf", buf.getvalue())
    return _imprimir_doc(doc, titulo, "", modo, paginas_por_folha, duplex, "auto", papel, bandeja, copias, 0, "", simular, confirmar_excesso, rascunho=rascunho)


@mcp.tool()
def impressora_imprimir_texto(texto: str, titulo: str = "", fonte: str = "mono", tamanho_pt: float = 11.0, modo: str = "normal",
                              paginas_por_folha: int = 1, duplex: bool = False, papel: str = "a4", margem_mm: float = 15.0,
                              copias: int = 1, simular: bool = False, confirmar_excesso: bool = False, rascunho: bool = False) -> str:
    """Imprime texto puro (listas, anotacoes, logs). `fonte`: "mono" (Courier, colunas alinhadas) ou "sans". Quebra linhas e pagina sozinho.
    Aceita acentos do portugues; simbolos fora do Latin-1 viram "?". Mesmas opcoes de modo/duplex/papel dos outros comandos."""
    f = _fitz()
    base = papel.lower()
    if modo.lower() in ("caderninho", "livreto"):
        base = {"a3": "a4", "a4": "a5"}.get(base, base)
    _, w, h, _c = PAPEIS[base]
    m = margem_mm / 25.4 * 72
    fn, fb = ("cour", "cobo") if fonte == "mono" else ("helv", "hebo")
    texto = texto.replace("\t", "    ").encode("latin-1", "replace").decode("latin-1")
    largura = w - 2 * m; passo = tamanho_pt * 1.3
    linhas = []
    if titulo:
        linhas += [(titulo, fb, tamanho_pt + 3), ("", fn, tamanho_pt)]
    for bruta in texto.split("\n"):
        recuo = len(bruta) - len(bruta.lstrip(" "))
        atual = ""
        for palavra in re.split(r"(?<= )", bruta) or [""]:
            if atual and f.get_text_length(atual + palavra.rstrip(), fn, tamanho_pt) > largura:
                linhas.append((atual.rstrip(), fn, tamanho_pt)); atual = " " * recuo + palavra.lstrip()
            else:
                atual += palavra
        linhas.append((atual.rstrip(), fn, tamanho_pt))
    doc = f.open(); pg = None; y = 0
    for txt, fonte_l, tam in linhas:
        if pg is None or y + passo > h - m:
            pg = doc.new_page(width=w, height=h); y = m + tamanho_pt
        if txt:
            pg.insert_text((m, y), txt, fontname=fonte_l, fontsize=tam)
        y += passo * (tam / tamanho_pt)
    return _imprimir_doc(doc, titulo or "texto", "", modo, paginas_por_folha, duplex, "auto", papel, "auto", copias, 0, "", simular, confirmar_excesso, rascunho=rascunho)


@mcp.tool()
def impressora_pagina_teste(tipo: str = "simples", papel: str = "a4", duplex: bool = False) -> str:
    """Imprime uma pagina de teste. tipo="simples": moldura, regua de 100 mm e cantos (confere escala e margens).
    tipo="caderninho": 4 paginas numeradas com seta de 'topo' impressas como livreto dobrado (dobre ao meio para conferir a ordem e o lado de cada pagina)."""
    f = _fitz()
    base = papel.lower()
    if tipo == "caderninho":
        _, w, h, _c = PAPEIS[{"a3": "a4", "a4": "a5"}.get(base, base)]
        doc = f.open()
        for i in range(1, 5):
            pg = doc.new_page(width=w, height=h)
            pg.draw_rect(f.Rect(20, 20, w - 20, h - 20), width=1)
            pg.insert_text((w / 2 - 40, h / 2), str(i), fontname="hebo", fontsize=120)
            pg.insert_text((30, 50), "Pagina %d  (topo da pagina)" % i, fontname="helv", fontsize=14)
            pg.draw_line((w / 2, 70), (w / 2, 140), width=2); pg.draw_polyline([(w / 2 - 8, 82), (w / 2, 66), (w / 2 + 8, 82)], width=2)
        return _imprimir_doc(doc, "teste caderninho", "", "caderninho", 1, True, "auto", base, "auto", 1, 0, "", False, False)
    _, w, h, _c = PAPEIS[base]
    doc = f.open(); pg = doc.new_page(width=w, height=h)
    pg.draw_rect(f.Rect(12, 12, w - 12, h - 12), width=1)
    mm = 72 / 25.4
    pg.draw_line((40, 120), (40 + 100 * mm, 120), width=1)
    for k in range(0, 101, 10):
        pg.draw_line((40 + k * mm, 112), (40 + k * mm, 128), width=0.8)
    pg.insert_text((40, 100), "Regua: 100 mm entre os tracos extremos", fontname="helv", fontsize=11)
    pg.insert_text((40, 60), "Teste da impressora (impressora_mcp v%s) - %s - %s" % (VERSAO, base.upper(), dt.datetime.now().strftime("%d/%m/%Y %H:%M")), fontname="hebo", fontsize=12)
    pg.insert_text((40, 160), "Acentuacao: ação, coração, ÀÉÍÓÚ, çñ - 0123456789", fontname="helv", fontsize=12)
    pg.insert_text((40, 190), "Mono: |ilI1| 0O  texto de teste de nitidez em corpo 10", fontname="cour", fontsize=10)
    return _imprimir_doc(doc, "teste", "", "normal", 1, duplex, "auto", base, "auto", 1, 0, "", False, False)


@mcp.tool()
def impressora_trabalhos(quais: str = "pendentes") -> str:
    """Lista trabalhos na fila da impressora. quais: "pendentes" (padrao) ou "concluidos" (se a impressora guardar historico)."""
    which = "not-completed" if quais.startswith("pend") else "completed"
    pedir = ["job-id", "job-name", "job-state", "job-state-reasons", "job-originating-user-name", "job-impressions-completed", "job-media-sheets-completed"]
    st, g, _h = ipp(OPS["jobs"], [_attr(0x44, "which-jobs", which), _attr(0x21, "limit", 30), _multi(0x44, "requested-attributes", pedir)])
    if not _ok(st):
        return "A impressora nao listou os trabalhos (IPP 0x%04x)." % st
    js = [x for x in g if x["_g"] == 0x02]
    if not js:
        return "Nenhum trabalho %s." % ("pendente" if which == "not-completed" else "concluido registrado")
    return "\n".join("#%s  %s  [%s]  usuario: %s  folhas: %s" % (_val(j, "job-id"), _val(j, "job-name", "?"), ESTADO_JOB.get(_val(j, "job-state"), _val(j, "job-state")),
                                                           _val(j, "job-originating-user-name", "?"), _val(j, "job-media-sheets-completed", "-")) for j in js)


@mcp.tool()
def impressora_cancelar(job_id: int) -> str:
    """Cancela um trabalho pelo numero (veja impressora_trabalhos)."""
    st, g, _h = ipp(OPS["cancel"], [_attr(0x21, "job-id", int(job_id))])
    return "Trabalho #%d cancelado." % job_id if _ok(st) else "Nao consegui cancelar #%d (IPP 0x%04x). Talvez ja tenha terminado." % (job_id, st)


@mcp.tool()
def impressora_cancelar_todos(confirmar: bool = False) -> str:
    """Apaga TODOS os trabalhos da fila. So execute com confirmar=true depois de o usuario concordar."""
    if not confirmar:
        return "Nada feito. Isso apaga todos os trabalhos da fila; confirme com o usuario e repita com confirmar=true."
    st, g, _h = ipp(OPS["purge"], [_attr(0x22, "purge-jobs", True)])
    return "Fila limpa." if _ok(st) else "A impressora recusou limpar a fila (IPP 0x%04x)." % st


@mcp.tool()
def impressora_pausar() -> str:
    """Pausa a impressora (para de pegar novos trabalhos). Use impressora_retomar para continuar."""
    st, g, _h = ipp(OPS["pause"])
    return "Impressora pausada." if _ok(st) else "A impressora recusou pausar (IPP 0x%04x)." % st


@mcp.tool()
def impressora_retomar() -> str:
    """Retoma a impressora pausada."""
    st, g, _h = ipp(OPS["resume"])
    return "Impressora retomada." if _ok(st) else "A impressora recusou retomar (IPP 0x%04x)." % st


@mcp.tool()
def impressora_historico(ultimos: int = 10) -> str:
    """Mostra o que este servidor ja enviou para imprimir (data, nome, modo, papel, folhas e a copia salva em impressos/)."""
    if not HISTORICO.exists():
        return "Nenhuma impressao registrada ainda."
    linhas = HISTORICO.read_text(encoding="utf-8").strip().splitlines()[-max(1, ultimos):]
    out = []
    for l in linhas:
        d = json.loads(l)
        out.append("%s  #%s  %s  (%s, %s, %s, %s folhas)" % (d["quando"], d["job"], d["nome"], d["modo"], d["papel"].upper(), d["sides"], d["folhas"]))
    return "\n".join(out)


if __name__ == "__main__":
    mcp.run()
