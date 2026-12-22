import re

from motor_extractos.extractores import Extraccion
from motor_extractos.infraestructura.lectura_pdf import leer_paginas
from motor_extractos.nucleo.constantes import DELIMITADOR
from motor_extractos.nucleo.numeros import a_float
from motor_extractos.nucleo.texto import sin_tildes

COLUMNAS = ["FECHA", "DESCRIPCIÓN", "VALOR", "UNIDADES", "SALDO"]
CLASE = "FIDUCIA"
SIN_MOVIMIENTOS = "No se encontraron movimientos del extracto de la fiduciaria o el formato es irreconocible."
DESC_RENDIMIENTOS = "RENDIMIENTOS NETOS"
DESC_RETENCION = "RETENCION EN LA FUENTE"

_MONTO = r"-?[\d.]+,\d{2}"
_FILA = re.compile(rf"^(\d{{8}})\s+(.+?)\s+({_MONTO})\s+([\d.]+,\d+)\s+({_MONTO})\s*$")
_NUMEROS = re.compile(r"^(?:-?[\d.]+,\d+\s*)+$")
_CUENTA = re.compile(r"CUENTA\s+DE\s+INVERSION\s*:?\s*(\d[\d-]{4,})")
_PERIODO = re.compile(r"HASTA\s*:\s*(\d{8})")
_ENTIDAD = re.compile(r"FIDUCIARIA\s+[A-Z]+")
_SALIDAS = re.compile(r"^(RETIRO|RETEFTE|RETENCION|RTE|GMF|GRAVAMEN|COMISION|CANCELACION|TRASLADO|PAGO|CARGO|DEBITO)")
_RETENCION = re.compile(r"^(RETEFTE|RETENCION|RTE)")
_DESCRIPCIONES = {"RETEFTE": DESC_RETENCION}


def _fecha(aaaammdd):
    return f"{aaaammdd[6:]}/{aaaammdd[4:6]}/{aaaammdd[:4]}"


def _numeros_tras(lineas, *etiquetas):
    """Primera línea solo numérica después del encabezado que contiene todas las etiquetas."""
    for i, linea in enumerate(lineas):
        if all(e in linea for e in etiquetas):
            for sig in lineas[i + 1:i + 4]:
                if _NUMEROS.match(sig.strip()):
                    return [a_float(n) for n in sig.split()]
    return []


def extraer(pdf_path, progreso=None, **_):
    estado = {"textos": []}

    def pagina(page):
        texto = sin_tildes(page.extract_text() or "")
        estado["textos"].append(texto)
        lineas = []
        for linea in texto.splitlines():
            m = _FILA.match(linea.strip())
            if not m:
                continue
            desc = re.sub(r"\s+", " ", m[2]).strip()
            valor = a_float(m[3])
            if _SALIDAS.match(desc):
                valor = -abs(valor)
            lineas.append(DELIMITADOR.join([_fecha(m[1]), _DESCRIPCIONES.get(desc, desc), f"{valor:.2f}", m[4],
                                            f"{a_float(m[5]):.2f}"]))
        return lineas

    lineas, _cuenta = leer_paginas(pdf_path, pagina, progreso)
    texto = "\n".join(estado["textos"])
    renglones = texto.splitlines()
    cuenta = (_CUENTA.search(texto) or [None, _cuenta])[1] or ""
    entidad = _ENTIDAD.search(texto)

    resumen1 = _numeros_tras(renglones, "SALDO ANTERIOR", "ADICIONES")
    resumen2 = _numeros_tras(renglones, "REND", "NUEVO SALDO")
    saldo_anterior = resumen1[0] if resumen1 else None
    rendimientos, retencion, saldo_actual = (resumen2 + [None] * 3)[:3]

    corte = _PERIODO.search(texto)
    if lineas and corte:
        fecha = _fecha(corte[1])
        if rendimientos:
            lineas.append(DELIMITADOR.join([fecha, DESC_RENDIMIENTOS, f"{rendimientos:.2f}", "",
                                            f"{saldo_actual:.2f}" if saldo_actual is not None else ""]))
        listada = -sum(float(p[2]) for p in (l.split(DELIMITADOR) for l in lineas) if _RETENCION.match(p[1]))
        if retencion and round(retencion - listada, 2) > 0:
            lineas.append(DELIMITADOR.join([fecha, DESC_RETENCION, f"{-(retencion - listada):.2f}", "",
                                            f"{saldo_actual:.2f}" if saldo_actual is not None else ""]))

    e = Extraccion(COLUMNAS, lineas, re.sub(r"\D", "", cuenta), saldo_anterior, saldo_actual, CLASE)
    e.banco = entidad[0] if entidad else "FIDUCIARIA"
    return e