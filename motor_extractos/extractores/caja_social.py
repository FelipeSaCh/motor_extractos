"""Banco Caja Social: extracto individual (cuenta de ahorros o corriente) con columnas Fecha, Transacción, Documento,
Lugar, Débitos, Créditos y Saldos. El detalle del movimiento (remitente, beneficiario PSE) viene en la línea siguiente
y puede pasar a la página siguiente."""
import re

from motor_extractos.extractores import Extraccion
from motor_extractos.infraestructura.lectura_pdf import agrupar_filas, leer_paginas
from motor_extractos.nucleo.constantes import DELIMITADOR
from motor_extractos.nucleo.numeros import a_float
from motor_extractos.nucleo.texto import sin_tildes

COLUMNAS = ["FECHA", "DESCRIPCIÓN", "DOCUMENTO", "LUGAR", "VALOR", "SALDO"]
SIN_MOVIMIENTOS = "No se encontraron movimientos en el extracto de Banco Caja Social o el formato es irreconocible."
MESES = {"ENE": 1, "FEB": 2, "MAR": 3, "ABR": 4, "MAY": 5, "JUN": 6, "JUL": 7, "AGO": 8, "SEP": 9, "SET": 9, "OCT": 10,
         "NOV": 11, "DIC": 12}
_MONTO = re.compile(r"^-?[\d,]+\.\d{2}$")
_DIA = re.compile(r"^\d{1,2}$")
_PERIODO = re.compile(r"(?i)periodo del informe.*?de\s+([a-z]+)\s+(?:de\s+(\d{4})\s+)?a\s+\d{1,2}\s+de\s+([a-z]+)\s+de\s+(\d{4})",
                      re.S)
_MES_LARGO = {"ENERO": 1, "FEBRERO": 2, "MARZO": 3, "ABRIL": 4, "MAYO": 5, "JUNIO": 6, "JULIO": 7, "AGOSTO": 8,
              "SEPTIEMBRE": 9, "SETIEMBRE": 9, "OCTUBRE": 10, "NOVIEMBRE": 11, "DICIEMBRE": 12}
FIN_PAGINA = ("CONTINUA EN LA SIGUIENTE", "INFORMACION IMPORTANTE", "PAG.")
ENCABEZADO = ("FECHA", "TRANSACCION", "DOCUMENTO", "LUGAR")


def _norm(texto):
    return sin_tildes(str(texto or "")).upper()


def _periodo(texto):
    """(año final, mes final) del 'Periodo del Informe'."""
    m = _PERIODO.search(sin_tildes(texto or ""))
    if not m:
        return None, None
    return int(m[4]), _MES_LARGO.get(m[3].upper())


def _saldos(filas):
    """Saldo anterior y nuevo saldo de la fila de resumen (debajo de 'Saldo Anterior ... Nuevo Saldo')."""
    for i, fila in enumerate(filas[:-1]):
        texto = _norm(" ".join(w["text"] for w in fila))
        if "SALDO ANTERIOR" in texto and "NUEVO SALDO" in texto:
            montos = [w["text"] for w in filas[i + 1] if _MONTO.match(w["text"])]
            if len(montos) >= 2:
                return a_float(montos[0]), a_float(montos[-1])
    return None, None


def _cuenta(filas):
    """Número y clase de la cuenta: 'Cuenta De Ahorros' / 'Cuenta Corriente' y en la fila siguiente el número
    (el PDF le superpone asteriscos)."""
    for i, fila in enumerate(filas[:-1]):
        texto = _norm(" ".join(w["text"] for w in fila))
        clase = "AHORROS" if "CUENTA DE AHORROS" in texto else "CORRIENTE" if "CUENTA CORRIENTE" in texto else ""
        if not clase:
            continue
        for w in filas[i + 1]:
            numero = w["text"].replace("*", "")
            if re.fullmatch(r"[\d*]{6,}", w["text"]) and len(numero) >= 6:
                return numero, clase
    return "", ""


def _columnas(fila):
    """Límites de columna desde el encabezado de la tabla de movimientos."""
    x = {_norm(w["text"]): w for w in fila}
    if not all(k in x for k in ENCABEZADO) or not {"DEBITOS", "CREDITOS"} <= set(x):
        return None
    return {"detalle": x["FECHA"]["x1"] + 5, "trans": x["TRANSACCION"]["x0"] - 15, "doc": x["DOCUMENTO"]["x0"] - 4, "lugar": x["LUGAR"]["x0"] - 35,
            "debito": x["DEBITOS"]["x1"], "credito": x["CREDITOS"]["x1"], "saldo": x["SALDOS"]["x1"] if "SALDOS" in x else None}


def _fecha(mes_txt, dia, anio, mes_fin):
    mes = MESES.get(_norm(mes_txt)[:3])
    if not mes:
        return ""
    if anio and mes_fin and mes > mes_fin:
        anio -= 1
    return f"{int(dia):02d}/{mes:02d}/{anio}" if anio else f"{int(dia):02d}/{mes:02d}"


def _cercano(x1, cols):
    opciones = {k: cols[k] for k in ("debito", "credito", "saldo") if cols.get(k) is not None}
    return min(opciones, key=lambda k: abs(opciones[k] - x1))


class _Lector:
    def __init__(self):
        self.anio = self.mes_fin = None
        self.saldos = (None, None)
        self.cuenta = self.clase = ""
        self.cols = None
        self.tx = None
        self.salida = []

    def _cerrar(self):
        if self.tx:
            t = self.tx
            desc = " ".join(" ".join(p) for p in (t["trans"], t["detalle"]) if p).strip()
            self.salida.append(DELIMITADOR.join([t["fecha"], desc, " ".join(t["doc"]), " ".join(t["lugar"]),
                                                 f"{t['valor']:.2f}", t["saldo"]]))
        self.tx = None

    def pagina(self, page):
        words = [w for w in page.extract_words() if w.get("upright", True)]
        filas = agrupar_filas(words, 2.0)
        if page.page_number == 1:
            self.anio, self.mes_fin = _periodo(page.extract_text())
            self.saldos = _saldos(filas)
            self.cuenta, self.clase = _cuenta(filas)
        en_tabla = False
        for fila in filas:
            texto = _norm(" ".join(w["text"] for w in fila))
            cols = _columnas(fila)
            if cols:
                self.cols, en_tabla = cols, True
                continue
            if not en_tabla:
                continue
            if any(texto.startswith(f) for f in FIN_PAGINA):
                break
            self._fila(fila)
        salida, self.salida = self.salida, []
        return salida

    def _fila(self, fila):
        c = self.cols
        textos = [w["text"] for w in fila]
        es_mov = (len(fila) >= 3 and _norm(textos[0])[:3] in MESES and _DIA.match(textos[1])
                  and fila[0]["x0"] < c["detalle"])
        if not es_mov:
            if self.tx is not None and c["detalle"] <= fila[0]["x0"] < c["doc"]:
                self.tx["detalle"].append(" ".join(textos))
            return
        self._cerrar()
        tx = {"fecha": _fecha(textos[0], textos[1], self.anio, self.mes_fin), "trans": [], "doc": [], "lugar": [],
              "detalle": [], "valor": 0.0, "saldo": ""}
        for w in fila[2:]:
            t = w["text"]
            if _MONTO.match(t) and w["x0"] >= c["lugar"] + 35:
                col = _cercano(w["x1"], c)
                if col == "debito":
                    tx["valor"] -= a_float(t)
                elif col == "credito":
                    tx["valor"] += a_float(t)
                else:
                    tx["saldo"] = f"{a_float(t):.2f}"
            elif w["x0"] < c["doc"]:
                tx["trans"].append(t)
            elif w["x0"] < c["lugar"]:
                tx["doc"].append(t)
            else:
                tx["lugar"].append(t)
        self.tx = tx

    def fin(self):
        self._cerrar()
        salida, self.salida = self.salida, []
        return salida


def extraer(pdf_path, progreso=None, **_):
    lector = _Lector()
    lineas, cuenta = leer_paginas(pdf_path, lector.pagina, progreso)
    lineas += lector.fin()
    return Extraccion(COLUMNAS, lineas, lector.cuenta or cuenta, *lector.saldos, clase=lector.clase)