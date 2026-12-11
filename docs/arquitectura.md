# MiniFTP: arquitectura y plan de implementación

## 1. Propósito y alcance

MiniFTP es una aplicación educativa cliente-servidor para consultar y descargar archivos de ejemplo mediante sockets TCP.

El servidor escucha exclusivamente en `localhost` y atiende a un cliente cada vez. El cliente muestra un listado numerado, permite seleccionar un archivo y guarda su contenido en `descargas/`.

Restricciones del proyecto:

- Python y biblioteca estándar exclusivamente.
- Sin FTP real, FTPS, SFTP ni acceso remoto.
- Sin hilos ni concurrencia.
- El servidor solo publica archivos de ejemplo de `servidor_archivos/`.
- El cliente solo escribe en `descargas/`.
- No se sobrescribe una descarga existente sin autorización explícita.
- Este documento define un diseño; no implica que la aplicación esté implementada.

## 2. Arquitectura propuesta

```text
Usuario
  |
  v
cliente.py -- protocolo.py -- TCP / localhost -- protocolo.py -- servidor.py
     |                                                         |       |
     +----------------------- safe_paths.py -------------------+       v
                                                            servidor_archivos/
```

### `servidor.py`

- Abre un socket TCP asociado a `127.0.0.1` y al puerto que se apruebe.
- Acepta una conexión y la atiende secuencialmente, sin hilos ni procesos trabajadores.
- Procesa solicitudes hasta que el cliente envía `QUIT` o la conexión termina.
- Lista únicamente archivos regulares directamente dentro de `servidor_archivos/`.
- Valida cada nombre solicitado y transmite el archivo por bloques.
- Al terminar la sesión, cierra la conexión y vuelve a esperar otro cliente.

Una conexión activa bloquea la atención de las demás. El sistema operativo podría mantener otras conexiones en espera en la cola del socket; no se procesarían en paralelo.

### `cliente.py`

- Se conecta al servidor local y gestiona la interacción con el usuario.
- Solicita el listado y muestra los archivos numerados desde 1.
- Convierte la selección numérica en el nombre exacto de la entrada seleccionada.
- Solicita la descarga y guarda los bytes recibidos en `descargas/`.
- Si ya existe el destino local, pide autorización antes de reemplazarlo.
- Informa errores de conexión, selección, escritura o transferencia sin declarar éxito si la descarga quedó incompleta.

### `protocolo.py`

Módulo compartido por cliente y servidor, responsable de:

- Codificar y leer mensajes de control.
- Completar lecturas y escrituras aunque TCP entregue o acepte solo una parte de los bytes.
- Decodificar y validar JSON, versión y límites de mensaje.
- Evitar que cliente y servidor implementen reglas incompatibles de encuadre.

### `safe_paths.py`

- Centraliza la validación del directorio raíz y las operaciones sobre sus archivos hijos.
- En plataformas compatibles, mantiene abierto un descriptor del directorio y realiza operaciones relativas
  a él, verificando la identidad al abrirlo.
- En Windows utiliza la alternativa basada en rutas de la biblioteca estándar. Esta alternativa valida
  resolución y metadatos, pero no elimina completamente la carrera ante la sustitución concurrente del
  directorio raíz; esa limitación permanece pendiente de una garantía específica de Windows.

### Archivos de pruebas propuestos

- `tests/test_protocolo.py`: encuadre, mensajes fragmentados, EOF prematuro y datos inválidos.
- `tests/test_servidor.py`: listado, validación de nombres y errores.
- `tests/test_cliente_servidor.py`: flujos completos de listado y descarga usando sockets locales.

Las pruebas de integración conducen la función síncrona de sesión desde hilos de prueba cortos para permitir que cliente y servidor intercambien datos; la aplicación de producción no crea hilos ni atiende clientes en paralelo.

## 3. Protocolo TCP propuesto

TCP ofrece un flujo de bytes y no conserva las fronteras entre llamadas a `send`. Una llamada a `recv` puede devolver menos bytes de los solicitados, y varios mensajes enviados por separado pueden recibirse juntos. Por ello, los mensajes de control tendrán encuadre explícito.

### 3.1 Encuadre de mensajes de control

Cada mensaje de control usa:

```text
[4 bytes: longitud sin signo, orden de red]
[N bytes: objeto JSON codificado como UTF-8]
```

El prefijo representa el número de bytes del JSON codificado, no el número de caracteres. El receptor lee exactamente los cuatro bytes del prefijo y, después, exactamente los `N` bytes del cuerpo. Cada objeto JSON incluye `v: 1` como versión del protocolo.

La implementación de la primera versión usa un máximo de 1 MiB para el cuerpo de control. El receptor rechaza una longitud superior antes de leer el cuerpo.

Ejemplo esquemático:

```text
[longitud de 4 bytes][{"v":1,"op":"LIST"}]
```

### 3.2 Solicitud de listado: `LIST`

Solicitud:

```json
{"v":1,"op":"LIST"}
```

Respuesta correcta:

```json
{
  "v": 1,
  "ok": true,
  "op": "LIST",
  "files": [
    {"name": "archivo con espacios.txt", "size": 77},
    {"name": "ejemplo.txt", "size": 99}
  ]
}
```

`files` contiene nombres, no rutas, y el tamaño de cada archivo en bytes. El servidor omite subdirectorios, enlaces simbólicos y archivos mayores de 64 MiB. El servidor ordena las entradas alfabéticamente para que el cliente las muestre en un orden estable.

### 3.3 Selección

El cliente presenta, por ejemplo:

```text
1. archivo con espacios.txt (77 bytes)
2. ejemplo.txt (99 bytes)
```

La selección debe ser un entero dentro del rango mostrado. El cliente busca el nombre correspondiente en la lista recibida. No envía el índice al servidor; envía el nombre exacto, de modo que la transferencia no depende de que ambos lados mantengan listas numeradas idénticas.

### 3.4 Solicitud de descarga: `GET`

Solicitud:

```json
{"v":1,"op":"GET","name":"archivo con espacios.txt"}
```

El nombre es una cadena JSON, así que los espacios no requieren separadores especiales.

Si la solicitud es válida, el servidor envía primero una respuesta de control:

```json
{
  "v": 1,
  "ok": true,
  "op": "GET",
  "name": "archivo con espacios.txt",
  "size": 77
}
```

A continuación, envía exactamente `size` bytes de contenido binario. Al concluir, envía un mensaje de control final:

```json
{
  "v": 1,
  "ok": true,
  "op": "DONE",
  "size": 77,
  "sha256": "<64 caracteres hexadecimales>"
}
```

El servidor calcula SHA-256 mientras lee y transmite el archivo; el cliente lo calcula mientras lo recibe y compara ambos valores. El mensaje `DONE` confirma que se alcanzó el final previsto de la transferencia.

El tamaño determina el límite entre el contenido binario y el siguiente mensaje de control: el receptor lee exactamente esa cantidad de bytes. Un archivo vacío usa `size: 0`, no transmite bytes de contenido y debe ir seguido igualmente de `DONE`.

La transferencia se hace por bloques internos, por ejemplo de 64 KiB, sin cargar el archivo entero en memoria. Los bloques no son mensajes del protocolo ni agregan encabezados a los datos del archivo.

### 3.5 Respuestas de error

Un error detectado antes de empezar el contenido se comunica con un mensaje de control:

```json
{
  "v": 1,
  "ok": false,
  "error": {
    "code": "NOT_FOUND",
    "message": "El archivo solicitado no está disponible."
  }
}
```

Códigos propuestos:

| Código | Significado |
|---|---|
| `BAD_REQUEST` | JSON inválido, campos ausentes o tipos incorrectos. |
| `UNKNOWN_OPERATION` | Operación distinta de `LIST`, `GET` o `QUIT`. |
| `INVALID_NAME` | Nombre vacío, con separadores o que no sea un nombre simple. |
| `NOT_FOUND` | Archivo que no existe en el directorio autorizado. |
| `TOO_LARGE` | Archivo por encima del máximo aprobado, si se define uno. |
| `IO_ERROR` | Error de lectura o escritura del archivo. |
| `PROTOCOL_ERROR` | Versión o secuencia de mensajes no admitida. |

Los mensajes no revelan rutas absolutas, trazas ni información interna del sistema.

Si ocurre un error de lectura después de comenzar el contenido binario, el servidor cierra la conexión: no debe insertar una respuesta JSON entre los bytes del archivo. El cliente considera fallida cualquier transferencia que reciba menos bytes de los declarados, no reciba `DONE` o no valide el tamaño/hash; descarta el archivo temporal.

### 3.6 Cierre: `QUIT`

Solicitud:

```json
{"v":1,"op":"QUIT"}
```

Respuesta:

```json
{"v":1,"ok":true,"op":"QUIT"}
```

Después de responder, el servidor cierra la conexión de esa sesión y vuelve a aceptar clientes.

## 4. Seguridad, rutas y fallos

### Aislamiento del servidor

- Resolver `servidor_archivos/` usando una ruta basada en la ubicación del proyecto, no en el directorio de trabajo actual.
- Aceptar solo nombres simples: sin `/`, `\`, `..`, unidad de disco ni componentes de directorio.
- Verificar que la ruta resuelta permanece dentro del directorio autorizado.
- Servir solo archivos regulares directamente dentro del directorio de ejemplos; rechazar enlaces simbólicos.
- Mantener anclado el directorio autorizado durante la ejecución. En sistemas que ofrecen operaciones
  relativas a descriptores de directorio, abrir el directorio raíz y realizar las operaciones sobre sus hijos
  mediante ese descriptor; comparar la identidad del directorio antes y después de abrirlo.
- En Windows se usa la alternativa de rutas de la biblioteca estándar: se validan rutas resueltas y se comparan
  metadatos antes de usar archivos, pero esto no elimina completamente las carreras si otro proceso sustituye
  concurrentemente el directorio raíz. No se considera cerrada esa limitación sin una garantía y prueba
  específica para Windows.
- No aceptar del cliente rutas absolutas ni rutas relativas.

### Aislamiento del cliente y protección contra sobrescritura

- Resolver `descargas/` con una ruta basada en la ubicación del proyecto.
- Usar únicamente el nombre validado del listado y comprobar que la respuesta `GET` corresponde a la selección.
- Escribir primero en un archivo temporal dentro de `descargas/`.
- Considerar finalizada la descarga solo después de recibir el tamaño esperado, `DONE` y un hash válido.
- Eliminar el temporal si hay desconexión, error de escritura o fallo de validación.
- Si el destino existe, preguntar antes de reemplazarlo. Si el alumno no autoriza el reemplazo, cancelar sin alterar el archivo existente.
- Publicar el temporal validado de forma que no se sobrescriba silenciosamente un destino que haya aparecido entretanto. En plataformas con operaciones relativas a descriptores, la publicación se hace dentro del directorio anclado. En Windows se usa la alternativa de rutas y permanece la limitación documentada para sustituciones concurrentes del directorio.

### Tamaño, memoria y desconexiones

- Usar bloques para transferir datos y escribirlos progresivamente a disco.
- Aplicar un límite explícito a los mensajes de control.
- La primera versión limita los archivos a 64 MiB; los más grandes reciben `TOO_LARGE`.
- Detectar EOF prematuro en prefijo, cuerpo JSON y datos del archivo.
- Una desconexión antes de completar la longitud o recibir `DONE` invalida la descarga.
- Informar errores de apertura, lectura o escritura sin presentar la operación como exitosa.
- Se aplica un timeout de inactividad de 30 segundos para evitar que una sesión detenida bloquee indefinidamente al servidor; se renueva en cada operación de socket y no limita el tiempo total de transferencias activas.

## 5. Flujo completo de ejemplo

```text
Cliente -> Servidor: LIST
Servidor -> Cliente: lista con nombres y tamaños

Cliente: muestra opciones numeradas
Usuario: selecciona 1

Cliente -> Servidor: GET "archivo con espacios.txt"
Servidor -> Cliente: aceptación, nombre y tamaño 77
Servidor -> Cliente: exactamente 77 bytes binarios, por bloques
Servidor -> Cliente: DONE con tamaño y SHA-256

Cliente: valida tamaño y hash
Cliente: solicita autorización si ya existe el destino
Cliente: guarda/publica el archivo completo dentro de descargas/

Cliente -> Servidor: QUIT
Servidor -> Cliente: confirmación y cierre de la sesión
```

Los mensajes de control llevan prefijo de longitud. Los bytes del archivo se interpretan únicamente según el tamaño de `GET`, no mediante delimitadores de texto.

## 6. Plan de implementación

| Tarea | Alcance | Criterio de aceptación |
|---|---|---|
| 1. Confirmar configuración inicial | Aplicar los valores recomendados de la sección 9 para la primera versión. | El comportamiento y los límites quedan documentados y probados. |
| 2. Implementar `protocolo.py` | Lectura exacta, escritura completa, JSON y límites de cabecera. | Maneja fragmentación, mensajes concatenados, EOF, JSON/UTF-8 inválido y cabeceras sobredimensionadas. |
| 3. Implementar `servidor.py` | Escucha local y atiende secuencialmente `LIST`, `GET`, `QUIT`. | Solo lista/lee fixtures autorizados; no crea hilos; responde a errores definidos. |
| 4. Implementar `cliente.py` | Conexión, listado numerado, selección, descarga y cierre. | Funciona aunque se invoque desde otro directorio; descarga a la carpeta del proyecto y no sobrescribe sin autorización. |
| 5. Completar manejo de fallos | Desconexiones, archivos desaparecidos/cambiados, errores de disco y transferencias incompletas. | Los fallos no dejan archivos finales parciales ni se presentan como éxitos. |
| 6. Añadir pruebas en `tests/` | Pruebas unitarias e integración con `unittest` y sockets locales. | Se cubren los casos de aceptación de la sección 7; se informan resultados reales. |
| 7. Documentar ejecución | Actualizar README con inicio, uso y limitaciones acordados. | Las instrucciones coinciden con la implementación y no requieren paquetes externos. |

## 7. Criterios de aceptación y pruebas

1. **Conexión:** cliente y servidor se comunican por loopback; si el servidor no está disponible, el cliente informa el error sin terminar inesperadamente.
2. **Listado:** muestra archivos regulares del directorio de ejemplos con numeración desde 1; excluye subdirectorios y enlaces simbólicos.
3. **Selección:** entrada vacía, no numérica o fuera de rango se rechaza sin emitir un `GET` incorrecto.
4. **Texto:** la descarga coincide byte a byte con el fixture y queda dentro de `descargas/`.
5. **Binario:** contenido y hash coinciden con el fixture; no hay conversión de texto.
6. **Archivo vacío:** se crea como archivo de cero bytes y se valida su mensaje `DONE`.
7. **Nombre con espacios:** se lista, selecciona y descarga sin truncamiento.
8. **Archivo inexistente o nombre manipulado:** se informa el error y no se accede a rutas fuera de `servidor_archivos/`.
9. **Fragmentación TCP:** pruebas fuerzan prefijo, JSON y datos a llegar en fragmentos; el protocolo reconstruye correctamente el mensaje/archivo.
10. **Desconexión prematura:** se interrumpe el socket durante una descarga; el cliente falla, elimina el temporal y no deja archivo final parcial.
11. **Integridad:** tamaño incorrecto, falta de `DONE` o hash no coincidente invalida la descarga.
12. **No sobrescritura:** rechazar reemplazo conserva el archivo existente; autorizarlo solo lo reemplaza después de validar la nueva descarga.
13. **Error de escritura:** no se comunica éxito si el disco o destino produce un error; se limpia el temporal cuando sea posible.
14. **Sesión secuencial:** el servidor no procesa dos clientes simultáneamente y puede aceptar otro al terminar la sesión activa.
15. **Límites:** se rechazan mensajes de control mayores a 1 MiB y archivos mayores a 64 MiB.

## 8. Valores recomendados originalmente

Esta sección conserva las recomendaciones originales del diseño. Para la implementación actual se adoptan los valores del apartado 9:

1. **Puerto local:** `127.0.0.1:5001` como valor inicial.
2. **Tamaño máximo de archivo:** 64 MiB u otro límite.
3. **Tamaño máximo del cuerpo de control:** 1 MiB.
4. **Tamaño de bloque:** 64 KiB.
5. **Timeout de inactividad:** 30 segundos.
6. **Sobrescritura:** pedir confirmación cuando ya exista el destino; reemplazar solo tras permiso y descarga validada.
7. **Integridad:** incluir SHA-256 en `DONE` y verificarlo en el cliente.
8. **Orden del listado:** alfabético para que la numeración sea estable durante la sesión.
9. **Conexiones en espera:** permitir que el sistema operativo mantenga conexiones pendientes sin procesarlas, o cerrarlas/rechazarlas durante una sesión activa.
10. **Error durante el envío:** cerrar la conexión si ya comenzó el flujo binario y no se puede enviar una respuesta de control inequívoca.

## 9. Decisiones aplicadas en la primera versión

Para implementar la primera versión se usan los valores recomendados en el diseño:

- Host: `127.0.0.1`.
- Puerto por defecto: `5001`, configurable con `--port`.
- Tamaño máximo de archivo: 64 MiB.
- Tamaño máximo de cuerpo de control: 1 MiB.
- Bloques de transferencia: 64 KiB.
- Timeout de inactividad en sockets: 30 segundos.
- Integridad: SHA-256 verificado al final de cada descarga.
- Listado ordenado alfabéticamente, sin enlaces simbólicos.
- Los archivos por encima de 64 MiB no se incluyen en el listado.
- Descargas en temporal dentro de `descargas/`; no se reemplaza un destino existente sin autorización y la publicación es atómica.
- El servidor procesa sesiones de forma secuencial; el sistema operativo puede mantener conexiones pendientes en la cola del socket.
- Si falla una transferencia después de empezar el contenido, se cierra la conexión para no mezclar datos binarios con respuestas de control.

Los valores pueden cambiarse en una iteración posterior si se actualiza también la documentación y las pruebas.
