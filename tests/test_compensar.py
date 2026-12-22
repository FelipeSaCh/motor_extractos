import pytest

from motor_extractos.servicios import compensar
from motor_extractos.servicios.fuentes import FUENTES
from motor_extractos.servicios.seguridad_social import TIPO_INDEPENDIENTE

TEXTO = "PLANILLA INTEGRADA DE AUTOLIQUIDACION DE APORTES\nCompensar Operador de Información"
DATOS = [
    ["TIPO", "NÚMERO", "NOMBRE APORTANTE"], ["NI", "900111222", "EMPRESA PRUEBA SAS"],
    ["NÚMERO PLANILLA", "FECHA PAGO (DIA/MES/AÑO)"], ["8812345", "11/05/2026"],
    ["PERIODO SALUD", "PERIODO PENSIÓN", "TOTAL A PAGAR"], ["2026-05", "2026-04", ""],
]
SALUD = [
    ["TOTALES SALUD"] + [None] * 13,
    ["Código EPS", "Nombre", "NIT", "Cotización Obligatoria", "UPC Adicional", "Incapacidades", None,
     "Licencia Maternidad", None, "Días Mora", "Valor Mora", "Valor Mora UPC", "Total a Pagar", "No. Afiliados"],
    ["", "", "", "", "", "No. Autorización", "Valor", "No. Autorización", "Valor", "", "Cotización", "", "", ""],
    ["EPS002", "Salud Total", "800130907-4", "1.234.000", "0", "77", "50.000", "", "0", "5", "1.200", "0", "1.185.200", "2"],
]
PENSION = [
    ["TOTALES PENSIÓN"] + [None] * 12,
    ["Código AFP", "Nombre", "NIT", "Cotización Obligatoria", "Aporte Voluntario Afiliado", "Aporte Voluntario Aportante",
     "Aporte FSP - Solidaridad", "Aporte FSP - Subsistencia", "Días Mora", "Valor Mora Cotización", "Valor Mora FSP",
     "Total a Pagar", "No. Afiliados"],
    ["230301", "Porvenir", "800224808-8", "2.000.000", "0", "0", "10.000", "10.000", "5", "15.300", "0", "2.035.300", "2"],
]
ARL_CCF = [
    ["TOTALES RIESGOS LABORALES"] + [None] * 15,
    ["Código ARL", "Nombre", "NIT", "Cotización", "Incapacidades", None, "Aportes Otros", "Valor Neto", "Días",
     "Valor Mora", "Subtotal", "No. Radicado", "Valor Saldo a", "Fondo", "Total a Pagar", "No. Afiliados"],
    ["", "", "", "Obligatoria", "No. Autorización", "Valor", "Sistemas", "Cotización", "Mora", "Cotización",
     "Cotización", "Saldo a Favor", "Favor", "Solidaridad", "", ""],
    ["14-11", "ARL Sura", "890903790-2", "52.200", "", "", "", "52.200", "5", "100", "52.300", "", "", "522", "52.300", "2"],
    ["TOTALES CAJAS"] + [None] * 7,
    ["Código CCF", "Nombre", "NIT", "Valor Aporte", "Días Mora", "Valor Mora Aporte", "Total a Pagar", "No. Afiliados"],
    ["CCF04", "Comfama", "890900841-1", "400.000", "5", "0", "400.000", "2"],
    ["TOTALES PARAFISCALES"] + [None] * 4,
    ["Valor Aporte", "Días Mora", "Valor Mora Aporte", "Total a Pagar", "No. Afiliados"],
    ["SENA"] + [None] * 4, ["0", "5", "0", "0", "0"],
    ["ICBF"] + [None] * 4, ["0", "5", "0", "0", "0"],
    ["TOTALES POR SUBSISTEMA"] + [None] * 3, ["Salud", "1", "1.234.000", "1.185.200"],
]


@pytest.fixture
def planilla(monkeypatch):
    def leer(filas, texto=TEXTO):
        monkeypatch.setattr(compensar.GeneradorCompensar, "_leer", lambda self: (texto, filas))
        return "c.pdf"
    return leer


def test_registro():
    f = FUENTES["Seguridad social (Compensar)"]
    assert f.planilla and not f.acepta_excel and "tipo_planilla" in f.opciones()


def test_comprobante(planilla, ruta_administradoras):
    filas = [list(f) for f in DATOS + SALUD + PENSION + ARL_CCF]
    filas[5][2] = "$3.672.800"
    gen = compensar.GeneradorCompensar(planilla(filas), ruta_administradoras)
    df = gen.calcular(gen.preparar(), "", {"PS1": 7})
    assert gen.nit_empresa == "900111222"
    assert df["detalle"].iloc[0] == "PAGO SEGURIDAD SOCIAL ABRIL PLANILLA 8812345"
    assert (df["ano"].iloc[0], df["mes"].iloc[0], df["dia"].iloc[0]) == (2026, 5, 11)
    debitos = df[df["debito"].notna()].set_index(["codpuc", "tercero"])["debito"].to_dict()
    assert debitos == {("237005001", "800130907"): 1234000, ("530520001", "800130907"): 1200,
                       ("238030001", "800224808"): 2020000, ("530520001", "800224808"): 15300,
                       ("237006001", "890903790"): 52200, ("530520001", "890903790"): 100,
                       ("237010001", "890900841"): 400000}
    creditos = df[df["credito"].notna()][["codpuc", "tercero", "credito"]].values.tolist()
    assert creditos == [["", "800130907", 50000], ["112005001", "860066942", 3672800]]
    assert any("incapacidades" in a for a in gen.advertencias)
    assert df["debito"].sum() == df["credito"].sum()


def test_independiente(planilla, ruta_administradoras):
    filas = [list(f) for f in DATOS + PENSION]
    filas[5][2] = "$2.035.300"
    gen = compensar.GeneradorCompensar(planilla(filas), ruta_administradoras, TIPO_INDEPENDIENTE)
    assert gen.preparar()["codpuc_auto"].tolist() == ["519605002", "530520001", "112005001"]


def test_total_no_cuadra(planilla, ruta_administradoras):
    filas = [list(f) for f in DATOS + PENSION]
    filas[5][2] = "$9.999.999"
    with pytest.raises(ValueError, match="no coincide"):
        compensar.GeneradorCompensar(planilla(filas), ruta_administradoras).preparar()


def test_no_es_compensar(planilla, ruta_administradoras):
    with pytest.raises(ValueError, match="Compensar"):
        compensar.GeneradorCompensar(planilla(DATOS, "OTRO DOCUMENTO"), ruta_administradoras).preparar()