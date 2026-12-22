import re

import pdfplumber

from motor_extractos.extractores import Extraccion
from motor_extractos.infraestructura.lectura_pdf import (agrupar_filas, centro_x, es_pagina_imagen, leer_paginas,
                                                         palabras_pagina, texto_pagina)
from motor_extractos.nucleo.constantes import DELIMITADOR
from motor_extractos.nucleo.numeros import a_float

TIPO_COMUN = "COMUN"
TIPO_DAMAS = "DAMAS"
TIPO_CORRIENTE = "CORRIENTE"
TIPOS_CUENTA = {
    TIPO_COMUN: "Cuenta de ahorros común (Valor / Clase de Movimiento)",
    TIPO_DAMAS: "Cuenta de ahorros DAMAS (Débito / Crédito)",
    TIPO_CORRIENTE: "Cuenta corriente (Clase de Movimiento / Oficina / Doc. / Valor / Saldo)",
}
COLUMNAS = ["FECHA", "COD TRANS", "DESCRIPCIÓN", "CIUDAD", "OFICINA/CANAL", "DOCUMENTO", "VALOR", "SALDO"]
SIN_MOVIMIENTOS = "No se encontraron movimientos del extracto o el formato es irreconocible."

FRASES_PIE_PAGINA = [
    "LA IMPORTANCIA DEL AHORRO",
    "RESUMEN MES",
    "RECONOCERÁN A PARTIR DE SALDOS",
    "ESTE PRODUCTO CUENTA CON SEGURO",
    "CUALQUIER DIFERENCIA CON EL SALDO",
    "REVISORÍA",
    "DEFENSOR DEL CONSUMIDOR",
    "TELÉFONO:",
    "CORREO ELECTRÓNICO",
    "PARA MAYOR INFORMACIÓN EN",
    "DAVIVIENDA A PARTIR DEL",
]

_PATRON_MONTO = re.compile(r"^\$?-?[\d,]+\.\d{2}$")
_PATRON_ENTERO = re.compile(r"^\d+$")
_PATRON_DIA_MES = re.compile(r"^\d{1,2}$")
_PATRON_SALDO = re.compile(r"^-?[\d.]+$")
_PATRON_ANO = re.compile(
    r"(?i)(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)\s*/\s*(20\d{2})"
)
_ETIQUETAS_SALDO = {("SALDO", "ANTERIOR"): "anterior", ("NUEVO", "SALDO"): "nuevo"}


def _tipo_desde_texto(texto):
    texto = re.sub(r"\s", "", (texto or "").upper())
    if re.search(r"CLASEDEMOVIMIENTOOFICINADOC\.?VALORSALDO", texto):
        return TIPO_CORRIENTE
    if "CLASEDEMOVIMIENTO" in texto:
        return TIPO_COMUN
    if re.search(r"DESCRIPCI[OÓ]N.*D[EÉ]BITO.*CR[EÉ]DITO", texto):
        return TIPO_DAMAS
    return None


def detectar_tipo_cuenta(pdf_path):
    with pdfplumber.open(pdf_path) as pdf:
        return _tipo_desde_texto(texto_pagina(pdf.pages[0]))


OPCIONES = {"tipo_cuenta": ("Tipo de cuenta Davivienda", "Seleccione el tipo de extracto:", TIPOS_CUENTA, detectar_tipo_cuenta)}


def _fecha(dia, mes, year):
    base = f"{dia.zfill(2)}/{mes.zfill(2)}"
    return f"{base}/{year}" if year else base


def _saldos(words):
    saldos = {"anterior": None, "nuevo": None}
    for i in range(len(words) - 1):
        clave = _ETIQUETAS_SALDO.get((words[i]["text"].upper(), words[i + 1]["text"].upper()))
        if not clave:
            continue
        for w in words[i + 2:i + 6]:
            txt = w["text"].replace("$", "").replace(",", "")
            if _PATRON_SALDO.match(txt):
                saldos[clave] = float(txt)
                break
    return saldos["anterior"], saldos["nuevo"]


def _parsear_fila_damas(palabras):
    tokens = [w for w in palabras if w["text"].strip() and w["text"].strip() != "$"]
    textos = [w["text"].strip() for w in tokens]
    if len(textos) < 6 or not (_PATRON_ENTERO.match(textos[0]) and _PATRON_ENTERO.match(textos[1])):
        return None

    montos = []
    while textos and len(montos) < 2 and _PATRON_MONTO.match(textos[-1]):
        montos.insert(0, a_float(textos.pop()))
        tokens.pop()
    if len(montos) < 2:
        return None

    doc = ""
    if len(textos) > 3 and _PATRON_ENTERO.match(textos[-1]):
        doc = textos.pop()
        tokens.pop()

    inicio_desc, oficina = 2, ""
    if len(textos) > 2 and _PATRON_ENTERO.match(textos[2]):
        oficina, inicio_desc = textos[2], 3

    return {
        "dia": textos[0],
        "mes": textos[1],
        "oficina": oficina,
        "descripcion": textos[inicio_desc:],
        "x_desc": tokens[inicio_desc]["x0"] if len(tokens) > inicio_desc else None,
        "doc": doc,
        "valor": montos[1] - montos[0],
    }


def _es_pie(texto):
    texto = texto.replace(" ", "")
    return any(frase.replace(" ", "") in texto for frase in FRASES_PIE_PAGINA)


def _filas_damas(filas, anc, year, salida):
    tx = None
    for palabras in filas:
        texto = " ".join(w["text"] for w in palabras).upper()
        if _es_pie(texto):
            break
        if "DESCRIPCI" in texto and ("DÉBITO" in texto or "DEBITO" in texto):
            continue
        fila = _parsear_fila_damas(palabras) if palabras[0]["x0"] < anc * 0.15 else None
        if fila:
            if tx:
                _guardar_tx(tx, salida)
            tx = {
                "FECHA": _fecha(fila["dia"], fila["mes"], year),
                "VALOR": [f"{fila['valor']:.2f}"],
                "DOCUMENTO": [fila["doc"]],
                "DESCRIPCIÓN": fila["descripcion"],
                "OFICINA": [fila["oficina"]],
                "_x_desc": fila["x_desc"],
            }
        elif (
            tx
            and tx["_x_desc"] is not None
            and palabras[0]["x0"] >= tx["_x_desc"] - 2
            and not any(_PATRON_MONTO.match(w["text"].strip()) for w in palabras)
        ):
            tx["DESCRIPCIÓN"].extend(w["text"] for w in palabras)
    if tx:
        _guardar_tx(tx, salida)


def _filas_comun(filas, anc, year, salida):
    tx = None
    for palabras in filas:
        texto = " ".join(w["text"] for w in palabras).upper()
        if _es_pie(texto):
            break
        if "FECHA" in texto and "VALOR" in texto and "CLASE DE MOVIMIENTO" in texto:
            continue
        dia, mes = (palabras[0]["text"].strip(), palabras[1]["text"].strip()) if len(palabras) >= 2 else ("", "")
        if _PATRON_DIA_MES.match(dia) and _PATRON_DIA_MES.match(mes) and palabras[0]["x0"] < anc * 0.10:
            if tx:
                _guardar_tx(tx, salida)
            tx = {"FECHA": _fecha(dia, mes, year), "VALOR": [], "DOCUMENTO": [], "DESCRIPCIÓN": [], "OFICINA": []}
            for w in palabras[2:]:
                x = centro_x(w)
                clave = ("VALOR" if x < anc * 0.28 else "DOCUMENTO" if x < anc * 0.35
                         else "DESCRIPCIÓN" if x < anc * 0.72 else "OFICINA")
                tx[clave].append(w["text"])
        elif tx and palabras[0]["x0"] >= anc * 0.35:
            for w in palabras:
                tx["DESCRIPCIÓN" if centro_x(w) < anc * 0.72 else "OFICINA"].append(w["text"])
    if tx:
        _guardar_tx(tx, salida)


def _filas_corriente(filas, anc, year, salida):
    """Fecha (día mes) | Clase de Movimiento | Oficina | Doc. | Valor | Saldo (valores con signo +/- al final)."""
    tx, x_oficina = None, anc * 0.42
    for palabras in filas:
        texto = " ".join(w["text"] for w in palabras).upper()
        if _es_pie(texto):
            break
        if "MOVIMIENTO" in texto and "SALDO" in texto:
            x_oficina = next((w["x0"] - 40 for w in palabras if w["text"].upper().startswith("OFICINA")), x_oficina)
            continue
        dia, mes = (palabras[0]["text"].strip(), palabras[1]["text"].strip()) if len(palabras) >= 2 else ("", "")
        if _PATRON_DIA_MES.match(dia) and _PATRON_DIA_MES.match(mes) and palabras[0]["x0"] < anc * 0.15:
            resto = [w for w in palabras[2:] if w["text"].strip() != "$"]
            montos = []
            while resto and len(montos) < 2 and _PATRON_MONTO.match(resto[-1]["text"].strip().rstrip("+-")):
                montos.insert(0, resto.pop()["text"])
            if len(montos) < 2:
                continue
            doc = resto.pop()["text"] if resto and _PATRON_ENTERO.match(resto[-1]["text"].strip()) else ""
            if tx:
                _guardar_tx(tx, salida)
            tx = {"FECHA": _fecha(dia, mes, year), "VALOR": [montos[0]], "DOCUMENTO": [doc],
                  "DESCRIPCIÓN": [w["text"] for w in resto if w["x0"] < x_oficina],
                  "OFICINA": [w["text"] for w in resto if w["x0"] >= x_oficina]}
        elif tx and not any(_PATRON_MONTO.match(w["text"].strip().rstrip("+-")) for w in palabras):
            for w in palabras:
                tx["DESCRIPCIÓN" if w["x0"] < x_oficina else "OFICINA"].append(w["text"])
    if tx:
        _guardar_tx(tx, salida)


_PROCESAR = {TIPO_COMUN: _filas_comun, TIPO_DAMAS: _filas_damas, TIPO_CORRIENTE: _filas_corriente}


def _palabras(page, tipo):
    # Cuenta corriente: caracteres muy juntos; con la tolerancia por defecto se unen las palabras.
    if tipo == TIPO_CORRIENTE and not es_pagina_imagen(page):
        return page.extract_words(x_tolerance=1)
    return palabras_pagina(page)


def _guardar_tx(tx, salida):
    desc = " ".join(tx["DESCRIPCIÓN"]).strip()
    oficina = " ".join(tx["OFICINA"]).strip()
    doc = " ".join(tx["DOCUMENTO"]).strip()
    bruto = " ".join(tx["VALOR"]).replace("$", "").replace(" ", "").strip()

    if re.search(r"[.,]\d{2}[+-]?$", bruto):
        # Centavos por posición: tolera separadores mal leídos por OCR (142.000.00).
        signo = "-" if bruto.startswith("-") or bruto.endswith("-") else ""
        valor = f"{signo}{int(re.sub(r'\D', '', bruto)) / 100:.2f}"
    elif bruto.endswith("-"):
        valor = f"-{bruto[:-1].replace(',', '')}"
    elif bruto.endswith("+"):
        valor = bruto[:-1].replace(",", "")
    else:
        valor = bruto.replace(",", "") or "0.0"

    salida.append(DELIMITADOR.join([tx["FECHA"], "", desc, "", oficina, doc, valor, ""]))


def extraer(pdf_path, progreso=None, tipo_cuenta=None, **_):
    estado = {"saldos": (None, None)}

    def pagina(page):
        if page.page_number == 1:
            texto = texto_pagina(page)
            match_ano = _PATRON_ANO.search(texto or "")
            detectado = _tipo_desde_texto(texto)
            if tipo_cuenta and detectado and tipo_cuenta != detectado:
                raise ValueError(
                    f"El extracto corresponde a '{TIPOS_CUENTA[detectado]}', "
                    f"pero se seleccionó '{TIPOS_CUENTA[tipo_cuenta]}'."
                )
            estado.update(year=match_ano.group(1) if match_ano else None, tipo=tipo_cuenta or detectado or TIPO_COMUN)
            estado["procesar"] = _PROCESAR[estado["tipo"]]
            estado["saldos"] = _saldos(_palabras(page, estado["tipo"]))
        words = _palabras(page, estado["tipo"])
        salida = []
        if words:
            estado["procesar"](agrupar_filas(words, 2.0), page.width, estado["year"], salida)
        return salida

    lineas, cuenta = leer_paginas(pdf_path, pagina, progreso)
    return Extraccion(COLUMNAS, lineas, cuenta, *estado["saldos"])