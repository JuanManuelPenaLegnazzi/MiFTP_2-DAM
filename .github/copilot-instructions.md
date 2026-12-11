# MiniFTP: contexto e instrucciones para Copilot

MiniFTP es un proyecto educativo cliente-servidor para listar y descargar archivos de un servidor local. Se desarrollará exclusivamente con Python y la biblioteca estándar, usando sockets TCP en `localhost`.

El servidor atiende a un solo cliente a la vez. No se permite acceso remoto, FTP real, FTPS, SFTP, hilos ni concurrencia. Los archivos servidos son únicamente los ejemplos incluidos en `servidor_archivos/`; las descargas del cliente se guardan en `descargas/`.

## Reglas generales

- Antes de cambiar algo, revisa `docs/requisitos.md`, el README y las instrucciones existentes. Conserva las decisiones y convenciones útiles.
- No implementes código, protocolo o comportamiento que contradiga las restricciones del proyecto. No añadas dependencias externas.
- No leas ni sirvas archivos fuera de `servidor_archivos/`; no permitas que un nombre recibido por TCP escape de ese directorio. Evita también que la ruta de descarga salga de `descargas/`.
- Trata TCP como un flujo de bytes: no asumas que una llamada a `recv` devuelve un mensaje completo. Define y respeta encuadres explícitos para mensajes y datos binarios.
- Las descargas deben conservar los bytes exactos y soportar archivos vacíos, binarios y nombres con espacios.
- Maneja errores de conexión, comandos inválidos, archivos inexistentes y escrituras fallidas explícitamente; no informes como correcta una descarga incompleta.
- Mantén los ejemplos del servidor como fixtures de proyecto. No añadas datos privados, secretos ni credenciales.
- Mantén `descargas/` en el control de versiones solo mediante su marcador; los archivos descargados localmente no deben versionarse.
- Implementa MiniFTP únicamente cuando el alumno lo solicite expresamente y sigue el diseño aprobado de `docs/arquitectura.md`.
- Los agentes personalizados de `.github/agents/` deben respetar su rol y las herramientas asignadas en sus definiciones.
- Solo el agente GitHub puede preparar commits o publicar cambios, y únicamente tras autorización expresa del alumno. Los demás agentes no deben crear commits ni hacer push.
- La autorización para publicar debe identificar claramente el repositorio y la rama destino. Antes de publicar, verifica el remoto, la rama actual y los cambios que se incluirán.
- Nunca publiques secretos, credenciales, archivos descargados locales ni otros datos excluidos. No sobrescribas ni reescribas el historial remoto; no uses push forzado.
- Ningún agente puede asumir autorización para commit o publicación a partir de una solicitud de revisión, implementación o pruebas.
- Añade pruebas con `unittest` para cambios de comportamiento y valida con herramientas de la biblioteca estándar.
- Actualiza README y requisitos cuando cambien las decisiones o el comportamiento acordados.
