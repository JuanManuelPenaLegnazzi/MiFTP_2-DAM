# MiniFTP

MiniFTP es un proyecto educativo cliente-servidor para aprender sockets TCP con Python. El cliente consulta un listado numerado de archivos de ejemplo y descarga el seleccionado desde un servidor local.

## Alcance

- Python y biblioteca estándar exclusivamente.
- TCP limitado a `127.0.0.1`; el servidor atiende un cliente a la vez.
- Sin FTP real, acceso remoto, hilos ni concurrencia.
- El servidor solo publica archivos de `servidor_archivos/`.
- El cliente guarda archivos en `descargas/` y no sobrescribe un destino sin autorización.
- El protocolo usa mensajes de control JSON con prefijo de longitud, transmite archivos por bloques y verifica la descarga mediante tamaño y SHA-256.

La arquitectura y el protocolo están descritos en [docs/arquitectura.md](docs/arquitectura.md); los requisitos están en [docs/requisitos.md](docs/requisitos.md).

## Requisitos para ejecutar

Python 3.10 o posterior. No hay dependencias externas ni instalación de paquetes.

## Ejecución en Windows

Abre PowerShell o una terminal en la carpeta del proyecto.

1. Inicia el servidor:

   ```powershell
   python servidor.py
   ```

2. En una segunda terminal, inicia el cliente:

   ```powershell
   python cliente.py
   ```

3. Selecciona el número del archivo en el menú. Escribe `q` para cerrar la sesión.

El servidor escucha por defecto en `127.0.0.1:5001`. Para usar otro puerto, indícalo en ambos programas:

```powershell
python servidor.py --port 5002
python cliente.py --port 5002
```

Detén el servidor con `Ctrl+C`. Los archivos descargados se guardan dentro de `descargas/`, relativo a la ubicación del proyecto, independientemente de la carpeta actual de la terminal.

Si un archivo con el mismo nombre ya existe, el cliente pregunta antes de reemplazarlo. Si la transferencia se interrumpe o falla la validación, se elimina el archivo temporal y no se conserva una descarga parcial como archivo final.

## Pruebas

Ejecuta la suite con la biblioteca estándar:

```powershell
python -m unittest discover -s tests -v
```

Las pruebas usan sockets locales, directorios temporales y fixtures aislados; no necesitan paquetes adicionales.

## Estructura

```text
.github/
  copilot-instructions.md
  agents/                 # Mentor, Arquitecto, Desarrollador, Tester, Revisor y GitHub
cliente.py                # Interfaz de línea de comandos y receptor
servidor.py               # Servidor TCP secuencial
protocolo.py              # Encuadre y validación de mensajes
docs/
  arquitectura.md
  requisitos.md
servidor_archivos/        # Fixtures ofrecidos por el servidor
descargas/                # Destino local, excluido del control de versiones
tests/                    # Pruebas unittest
```
