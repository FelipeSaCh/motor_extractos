"""Planilla integrada de autoliquidación de aportes de Compensar (Mi Planilla) en PDF → comprobante PS1."""
import re

import pdfplumber

from motor_extractos.nucleo.config import RUTA_ADMINISTRADORAS
from motor_extractos.nucleo.numeros import a_float
from motor_extractos.nucleo.texto import codigo as _codigo, normalizar
from motor_extractos.servicios import seguridad_social
from motor_extractos.servicios.aportes_en_linea import ADMINISTRADORAS_PILA
from motor_extractos.servicios.seguridad_social import (ARL, CCF, PARAFISCALES, PENSION, SALUD, TIPO_EMPLEADOS,
                                                       TOLERANCIA, GeneradorSeguridadSocial)

OPCIONES = seguridad_social.OPCIONES
SECCIONES = {"TOTALES SALUD": SALUD, "TOTALES PENSION": PENSION, "TOTALES RIESGOS LABORALES": ARL,
             "TOTALES CAJAS": CCF, "TOTALES PARAFISCALES": PARAFISCALES}
PARAFISCALES_PILA = {"SENA": ADMINISTRADORAS_PILA["SENA"], "ICBF": ADMINISTRADORAS_PILA["ICBF"],
                     "ESAP": ("899999054", "ESAP"), "MEN": ("899999001", "MINISTERIO DE EDUCACION")}
_OMITIR = ("DIAS", "AFILIADOS", "AUTORIZACION", "RADICADO", "NETO", "SUBTOTAL", "FONDO SOLIDARIDAD", "TOTAL A PAGAR",
           "NOMBRE", "NIT", "CODIGO")
_CREDITO = ("INCAPACIDADES", "LICENCIA", "OTROS SISTEMAS", "SALDO A FAVOR")
_VALOR = ("COTIZACION", "UPC", "VOLUNTARIO", "FSP", "VALOR APORTE")


def _tipo_columna(encabezado: str) -> str:
    if "DIAS" in encabezado:
        return ""
    if "MORA" in encabezado:
        return "mora"
    if any(k in encabezado for k in _OMITIR):
        return "pagar" if encabezado == "TOTAL A PAGAR" else ""
    if any(k in encabezado for k in _CREDITO):
        return "credito"
    return "val" if any(k in encabezado for k in _VALOR) else ""


def _columnas(enc, sub):
    """Encabezado de dos filas (celdas combinadas = None) → {n° columna: (encabezado, tipo)}."""
    cols, previo = {}, ""
    for i, h in enumerate(enc):
        previo = previo if h is None else normalizar(h)
        s = normalizar(sub[i]) if sub and i < len(sub) and sub[i] else ""
        texto = f"{previo} {s}".strip()
        cols[i] = (texto, _tipo_columna(texto))
    return cols


class GeneradorCompensar(GeneradorSeguridadSocial):
    NIT_OPERADOR = "860066942"
    NOMBRE_OPERADOR = "COMPENSAR"
    CODPUC_SALDOS = ""
    MSG_SIN_CUENTA = "Sin tercero o cuenta contable en administradoras.json"

    def __init__(self, ruta_origen, ruta_administradoras=RUTA_ADMINISTRADORAS, tipo_planilla=TIPO_EMPLEADOS):
        super().__init__(ruta_origen, ruta_administradoras, tipo_planilla)

    def _leer(self):
        with pdfplumber.open(self.ruta_origen) as pdf:
            texto = pdf.pages[0].extract_text() or "" if pdf.pages else ""
            filas = [[c if c is None else " ".join(str(c).split()) for c in f]
                     for p in pdf.pages for t in p.extract_tables() or [] for f in t]
        return texto, filas

    @staticmethod
    def _datos(filas) -> dict:
        datos = {}
        for enc, val in zip(filas, filas[1:]):
            for h, v in zip(enc, val):
                k = normalizar(h)
                if k and k not in datos and v:
                    datos[k] = v
        return datos

    def _administradora(self, cod, nit, nombre):
        if nit:
            return nit, nombre
        fila = self._adm[(self._adm["codigo"] == cod) & (self._adm["nit"] != "")]
        if not fila.empty:
            return fila["nit"].iloc[0], fila["nombre"].iloc[0]
        return PARAFISCALES_PILA.get(cod) or ADMINISTRADORAS_PILA.get(cod, ("", nombre))

    def _totales(self, filas) -> list[dict]:
        """[{subsistema, cod, nit, nombre, val, mora, credito, pagar}] de los totales por administradora (pág. 1)."""
        res, seccion, cols, i, cod_par = [], None, None, 0, ""
        while i < len(filas):
            f = filas[i]
            k0 = normalizar(f[0]) if f else ""
            if k0.startswith("TOTALES") or k0 == "DETALLE POR COTIZANTE":
                seccion, cols, cod_par = SECCIONES.get(k0), None, ""
            elif seccion and k0.startswith(("CODIGO", "VALOR APORTE")):
                sub = filas[i + 1] if i + 1 < len(filas) and filas[i + 1] and filas[i + 1][0] == "" else None
                cols = _columnas(f, sub)
                i += 1 if sub else 0
            elif seccion == PARAFISCALES and k0 in PARAFISCALES_PILA and all(c is None for c in f[1:]):
                cod_par = k0
            elif seccion and cols and (k0 if seccion != PARAFISCALES else cod_par):
                r = {"subsistema": seccion, "val": 0.0, "mora": 0.0, "credito": 0.0, "pagar": 0.0,
                     "cod": cod_par if seccion == PARAFISCALES else _codigo(f[0]), "nit": "", "nombre": ""}
                for n, (texto, tipo) in cols.items():
                    v = f[n] if n < len(f) else None
                    if texto == "NIT":
                        r["nit"] = re.sub(r"\D", "", str(v or "").split("-")[0])
                    elif texto == "NOMBRE":
                        r["nombre"] = str(v or "").strip()
                    elif tipo:
                        r[tipo] += abs(a_float(v))
                if any(r[t] for t in ("val", "mora", "credito", "pagar")):
                    res.append(r)
                cod_par = ""
            i += 1
        return res

    def preparar(self):
        texto, filas = self._leer()
        if "AUTOLIQUIDACION DE APORTES" not in normalizar(texto) and "COMPENSAR" not in normalizar(texto):
            raise ValueError("Verifique que sea la planilla integrada de autoliquidación de aportes de Compensar.")
        datos = self._datos(filas)
        fecha = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", datos.get("FECHA PAGO DIA MES ANO", ""))
        planilla = datos.get("NUMERO PLANILLA", "")
        if not fecha or not planilla:
            raise ValueError("No se encontró la fecha de pago o el número de planilla de Compensar.")
        dia, mes, ano = map(int, fecha.groups())
        self.nit_empresa = re.sub(r"\D", "", datos.get("NUMERO", ""))
        self._cargar_administradoras()

        filas_c, sin_cuenta, total = [], [], 0.0
        for r in self._totales(filas):
            nit, nombre = self._administradora(r["cod"], r["nit"], r["nombre"])
            nombre = nombre or r["cod"]
            if r["pagar"] and abs(r["val"] + r["mora"] - r["credito"] - r["pagar"]) > TOLERANCIA:
                raise ValueError(f"{nombre}: aporte + mora - descuentos ({r['val'] + r['mora'] - r['credito']:,.0f}) "
                                 f"no coincide con el total a pagar ({r['pagar']:,.0f}).")
            if r["val"]:
                cuenta = self._cuenta(r["cod"], nit, nombre, r["subsistema"])
                if not cuenta:
                    sin_cuenta.append(f"{r['cod']} {nombre}".strip())
                filas_c.append(self._fila(cuenta, nit, nombre, debito=r["val"]))
            if r["mora"]:
                filas_c.append(self._fila(self.CODPUC_INTERESES_MORA, nit, nombre, debito=r["mora"]))
            if r["credito"]:
                filas_c.append(self._fila(self.CODPUC_SALDOS, nit, nombre, credito=r["credito"]))
            total += r["val"] + r["mora"] - r["credito"]
        if not filas_c:
            raise ValueError("No se encontraron administradoras en la planilla.")

        pagado = a_float(datos.get("TOTAL A PAGAR")) if datos.get("TOTAL A PAGAR") else total
        if abs(pagado - total) > TOLERANCIA:
            raise ValueError(f"La suma de administradoras ({total:,.0f}) no coincide con el total a pagar "
                             f"({pagado:,.0f}).")

        self._advertir_sin_cuenta(sin_cuenta)
        if any(f["credito"] == f["credito"] and f["credito"] and not f["codpuc_auto"] for f in filas_c):
            self.advertencias.append("La planilla descuenta incapacidades/saldos a favor: "
                                     "asigne la cuenta por cobrar en las líneas crédito sin cuenta.")
        periodo = re.match(r"\d{4}-(\d{1,2})", datos.get("PERIODO PENSION") or datos.get("PERIODO SALUD") or "")
        nombre_mes = self.MESES[int(periodo.group(1)) - 1] if periodo else self.MESES[mes - 1]
        filas_c.append(self._contrapartida(round(pagado, 2)))
        return self._comprobante(filas_c, ano, mes, dia, f"PAGO SEGURIDAD SOCIAL {nombre_mes} PLANILLA {planilla}")


Generador = GeneradorCompensar