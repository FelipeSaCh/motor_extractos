import re

import pdfplumber

from motor_extractos.nucleo.texto import sin_tildes

_PATRON_FINANCIERO = re.compile(r"^-?[\d.,]+$")
_PATRON_PAG = re.compile(r"(?i)^p[áa]g(?:ina)?\.?$")
_SECUENCIA_PAG = (re.compile(r"^\d+$"), re.compile(r"(?i)^de\.?$"), re.compile(r"^\d+$"))

FRASES_CUENTA = (
    "NUMERO DE CUENTA", "NUMERO DE LA CUENTA", "NO. DE CUENTA", "NO DE CUENTA", "NRO. CUENTA", "NRO CUENTA",
    "CUENTA NO.", "CUENTA NO", "CUENTA NRO.", "CUENTA NRO", "CUENTA N°", "CUENTA #",
    "CUENTA DE AHORROS", "CUENTA AHORROS", "CUENTA CORRIENTE", "CTA. AHORROS", "CTA AHORROS",
    "CTA. CORRIENTE", "CTA CORRIENTE", "CTA.", "CTA", "NUMERO DE PRODUCTO", "PRODUCTO", "NÚMERO",
)
_NUMERO_CUENTA = r"[^\d\n]{0,25}\n?[^\d\n]{0,10}(\d[\d -]{4,24}\d)"
PAGINAS_CUENTA = 2


def _patron_frase(frase):
    palabras = [re.escape(p) for p in sin_tildes(frase).split()]
    return re.compile(r"(?<![A-Z])" + r"\s*".join(palabras) + r"(?![A-Z])" + _NUMERO_CUENTA)


_PATRONES_CUENTA = [_patron_frase(f) for f in FRASES_CUENTA]


def buscar_cuenta_bancaria(texto):
    texto = sin_tildes(texto or "")
    for patron in _PATRONES_CUENTA:
        for m in patron.finditer(texto):
            numero = re.sub(r"\s", "", m[1])
            if sum(c.isdigit() for c in numero) >= 6:
                return numero
    return ""


def es_numero_financiero(texto):
    return bool(texto) and bool(_PATRON_FINANCIERO.match(texto.strip().replace("$", "").replace(" ", "")))


def limpiar_pie_pagina(words_fila, frases=()):
    if frases:
        linea = " ".join(w["text"] for w in words_fila).upper()
        if any(f in linea for f in frases):
            return []
    textos = [w["text"].strip() for w in words_fila]
    quitar, i = set(), 0
    while i < len(textos):
        if not _PATRON_PAG.match(textos[i]):
            i += 1
            continue
        j = i + 1
        for patron in _SECUENCIA_PAG:
            if j >= len(textos) or not patron.match(textos[j]):
                break
            j += 1
        quitar.update(range(i, j))
        i = j
    return [w for k, w in enumerate(words_fila) if k not in quitar] if quitar else words_fila


def agrupar_filas(words, paso):
    filas = {}
    for w in words:
        filas.setdefault(round(w["top"] / paso) * paso, []).append(w)
    return [sorted(filas[y], key=lambda w: w["x0"]) for y in sorted(filas)]


def centro_x(w):
    return (w["x0"] + w["x1"]) / 2.0


_ESCALA_OCR = 4
_TOLERANCIA_FILA_OCR = 3.0
_motor_ocr = None


def _ocr():
    global _motor_ocr
    if _motor_ocr is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as e:
            raise RuntimeError(
                "El PDF es una imagen (escaneado o reimpreso) y no tiene texto. "
                "Instale rapidocr_onnxruntime para leerlo con OCR."
            ) from e
        _motor_ocr = RapidOCR()
    return _motor_ocr


def es_pagina_imagen(page):
    return not getattr(page, "chars", True) and bool(getattr(page, "images", None))


def _palabras_ocr(page):
    import numpy as np

    img = np.array(page.to_image(resolution=72 * _ESCALA_OCR, antialias=True).original.convert("RGB"))
    resultado, _ = _ocr()(img)
    cajas = []
    for caja, texto, _conf in resultado or []:
        xs, ys = [p[0] / _ESCALA_OCR for p in caja], [p[1] / _ESCALA_OCR for p in caja]
        cajas.append((min(xs), max(xs), min(ys), max(ys), texto))
    cajas.sort(key=lambda c: (c[2] + c[3]) / 2)

    palabras, centro_fila, top_fila = [], None, None
    for x0, x1, top, bottom, texto in cajas:
        centro = (top + bottom) / 2
        if centro_fila is None or centro - centro_fila > _TOLERANCIA_FILA_OCR:
            centro_fila, top_fila = centro, top
        ancho = (x1 - x0) / max(len(texto), 1)
        for m in re.finditer(r"\S+", texto):
            palabras.append({"text": m[0], "x0": x0 + m.start() * ancho, "x1": x0 + m.end() * ancho,
                             "top": top_fila, "bottom": bottom})
    return sorted(palabras, key=lambda w: (w["top"], w["x0"]))


def palabras_pagina(page):
    """extract_words(); si la página es solo imagen, palabras obtenidas por OCR (en puntos PDF)."""
    if not es_pagina_imagen(page):
        return page.extract_words()
    if not hasattr(page, "_palabras_ocr"):
        page._palabras_ocr = _palabras_ocr(page)
    return page._palabras_ocr


def texto_pagina(page):
    if not es_pagina_imagen(page):
        return page.extract_text() or ""
    return "\n".join(" ".join(w["text"] for w in fila) for fila in agrupar_filas(palabras_pagina(page), 2.0))


def leer_paginas(pdf_path, procesar_pagina, progreso=None):
    """Abre el PDF una sola vez: aplica procesar_pagina(page) -> list a cada página,
    reporta progreso(n, total) y detecta la cuenta bancaria en las primeras páginas."""
    lineas, textos = [], []
    with pdfplumber.open(pdf_path) as pdf:
        total = len(pdf.pages)
        for n, page in enumerate(pdf.pages, start=1):
            if n <= PAGINAS_CUENTA:
                textos.append(texto_pagina(page))
            lineas += procesar_pagina(page)
            if progreso:
                progreso(n, total)
    return lineas, buscar_cuenta_bancaria("\n".join(textos))


def texto_pdf(pdf_path):
    with pdfplumber.open(pdf_path) as pdf:
        return "\n".join(p.extract_text() or "" for p in pdf.pages)


def texto_y_tablas(pdf_path):
    """Texto (ignorando caracteres rotados) y tablas de todas las páginas."""
    textos, bloques = [], []
    with pdfplumber.open(pdf_path) as pdf:
        for pagina in pdf.pages:
            p = pagina.filter(lambda o: o.get("object_type") != "char" or o.get("upright", True))
            textos.append(p.extract_text() or "")
            bloques += [[[str(c or "").strip() for c in f] for f in t] for t in p.extract_tables()]
    return "\n".join(textos), bloques