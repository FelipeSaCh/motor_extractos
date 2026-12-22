import os
from pathlib import Path

SERVIDOR = r"\\SRV-CONTAB\Servidor de Archivos\2025 SERVIDOR\APLICATIVO FELIPE"
RUTA_ADMINISTRADORAS = SERVIDOR + r"\Documentos_auditor\administradoras.json"

CARPETA_USUARIO = Path(os.getenv("APPDATA") or Path.home()) / "ExtractorExcel"
RUTA_CONFIG_PLANO = CARPETA_USUARIO / "config_plano.json"
