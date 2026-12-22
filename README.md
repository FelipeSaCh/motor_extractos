# motor_extractos

Lógica de extracción (bancos y planillas de seguridad social) y generación de planos, sin interfaz gráfica.
Lo usan Extractor PDF y Balance.

## Instalación (desarrollo)

```bat
pip install -e "C:\Users\USUARIO\Desktop\Proyectos\motor_extractos[dev]"
```

## Pruebas

```bat
cd /d "C:\Users\USUARIO\Desktop\Proyectos\motor_extractos"
python -m pytest
```

## Compilación con Nuitka

Agregar `--include-package=motor_extractos --include-package-data=pdfminer` al comando de la app que lo use.
