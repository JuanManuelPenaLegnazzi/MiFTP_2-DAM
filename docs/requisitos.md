# Requisitos de MiniFTP

## 1. Propósito

MiniFTP es un proyecto educativo para practicar comunicación cliente-servidor mediante sockets TCP en Python. Permite consultar un catálogo de archivos de ejemplo y descargar un archivo elegido a una carpeta local.

MiniFTP no implementa el protocolo FTP ni es un servicio de transferencia para redes remotas.

## 2. Alcance y restricciones técnicas

- Implementación exclusivamente en Python, usando solo la biblioteca estándar.
- Transporte mediante sockets TCP.
- El servidor escucha únicamente en `localhost` (interfaz de loopback).
- El servidor atiende a un único cliente a la vez; no usar hilos, procesos trabajadores ni mecanismos de concurrencia.
- Los únicos archivos disponibles son los incluidos en `servidor_archivos/`.
- El cliente guarda archivos recibidos en `descargas/`.
- No se implementan cuentas, autenticación, cifrado, acceso remoto, FTP, FTPS ni SFTP.
- La arquitectura, el protocolo y las decisiones aplicadas en la primera versión se documentan en `docs/arquitectura.md`.

## 3. Requisitos funcionales

### RF-01: Conexión local

El cliente podrá establecer una conexión TCP con el servidor en `localhost`. Si el servidor no está disponible, el cliente informará del error sin terminar de forma inesperada.

### RF-02: Listado de archivos

El cliente podrá solicitar y mostrar los nombres de los archivos disponibles en `servidor_archivos/`. El listado no incluirá subdirectorios ni rutas fuera de la carpeta de ejemplos.

### RF-03: Selección y descarga

El cliente podrá seleccionar un archivo listado y solicitar su descarga. El archivo se guardará en `descargas/` conservando su nombre, incluidos espacios.

### RF-04: Conservación exacta de bytes

Las descargas conservarán el contenido binario sin conversiones de texto. Deben funcionar con archivos de texto, binarios y archivos vacíos.

### RF-05: Errores de solicitud

El sistema comunicará claramente una selección no válida, un archivo inexistente o un error de lectura/escritura. Una descarga fallida o incompleta no se presentará como exitosa.

### RF-06: Cierre

El cliente podrá cerrar la sesión de forma ordenada. El servidor liberará la conexión del cliente y quedará disponible para aceptar una conexión posterior, manteniendo el límite de un cliente simultáneo.

## 4. Requisitos técnicos y de seguridad

### RT-01: Manejo de TCP

TCP es un flujo de bytes y no conserva los límites de los mensajes. El protocolo de aplicación debe usar encuadre explícito y operaciones de lectura/escritura que contemplen mensajes parciales.

### RT-02: Transferencia binaria

La respuesta de una descarga debe permitir determinar dónde terminan los datos del archivo (por ejemplo, con una longitud en bytes conocida antes del contenido). El receptor leerá exactamente esa cantidad de bytes; no usará el cierre de conexión como único delimitador del contenido.

### RT-03: Aislamiento de rutas

El servidor validará las solicitudes y solo abrirá archivos contenidos directamente en `servidor_archivos/`. Un nombre enviado por el cliente no se concatenará sin validación para acceder a rutas arbitrarias.

El cliente escribirá exclusivamente dentro de `descargas/` y no permitirá que el nombre recibido cambie el directorio destino.

### RT-04: Concurrencia

El servidor procesará una conexión de cliente cada vez, sin hilos ni otros mecanismos concurrentes. Se documentará que una conexión activa bloquea la atención de nuevos clientes hasta que finalice.

### RT-05: Dependencias

No se instalarán paquetes de terceros. La ejecución y las pruebas usarán exclusivamente módulos de la biblioteca estándar de Python.

### RT-06: Pruebas

Las pruebas futuras usarán `unittest` y sockets locales. Cubrirán como mínimo listado, descarga de texto, descarga binaria, archivo vacío, nombre con espacios, archivo inexistente y manejo de desconexión o transferencia incompleta.

## 5. Datos de ejemplo y estructura

- `servidor_archivos/`: contiene fixtures de texto, binario, vacío y un nombre con espacios.
- `descargas/`: destino de descargas locales; los archivos recibidos se excluyen del control de versiones.
- `tests/`: reservado para pruebas automatizadas.
- `.github/agents/`: contiene los agentes Mentor, Arquitecto, Desarrollador, Tester, Revisor y GitHub. Cada agente debe respetar su rol y herramientas; solo GitHub puede preparar commits o publicar con autorización expresa del alumno.

## 6. Fuera de alcance

- FTP u otros protocolos de transferencia preexistentes.
- Conexiones desde otras máquinas o redes.
- Varios clientes simultáneos, hilos o concurrencia.
- Autenticación, cifrado, gestión de usuarios o permisos avanzados.
- Escritura, borrado o modificación de archivos en el servidor.
- Archivos distintos de los fixtures versionados en `servidor_archivos/`.
- Transferencias de archivos que no estén dentro del límite definido en `docs/arquitectura.md`.
