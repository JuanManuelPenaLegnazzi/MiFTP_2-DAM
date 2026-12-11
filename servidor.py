"""Single-client-at-a-time MiniFTP server bound to localhost."""

import argparse
import hashlib
import socket
import stat
import sys
from pathlib import Path
from typing import BinaryIO

from protocolo import (
    CHUNK_SIZE,
    DEFAULT_HOST,
    DEFAULT_PORT,
    MAX_FILE_SIZE,
    PROTOCOL_VERSION,
    SOCKET_TIMEOUT,
    ConnectionClosed,
    ProtocolError,
    recv_message,
    send_message,
)
from safe_paths import DirectoryAnchor, UnsafePathError

HOST = DEFAULT_HOST
INACTIVITY_TIMEOUT = SOCKET_TIMEOUT
PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_FILES_DIR = PROJECT_DIR / "servidor_archivos"


class RequestError(Exception):
    """A safe, expected error that can be returned to the client."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _validated_root(files_dir: Path) -> Path:
    with DirectoryAnchor(files_dir) as directory:
        return directory.path


def _valid_name(name: object) -> bool:
    return (
        isinstance(name, str)
        and bool(name)
        and name not in {".", ".."}
        and "\x00" not in name
        and "/" not in name
        and "\\" not in name
        and ":" not in name
    )


def _open_authorized_file(
    files_dir: Path | DirectoryAnchor, name: object
) -> tuple[BinaryIO, int]:
    if not _valid_name(name):
        raise RequestError("INVALID_NAME", "El nombre de archivo no es válido.")

    try:
        if isinstance(files_dir, DirectoryAnchor):
            source, size = files_dir.open_regular_file(str(name))
        else:
            with DirectoryAnchor(files_dir) as directory:
                source, size = directory.open_regular_file(str(name))
        if size > MAX_FILE_SIZE:
            source.close()
            raise RequestError(
                "TOO_LARGE", "El archivo supera el tamaño máximo permitido."
            )
        return source, size
    except RequestError:
        raise
    except FileNotFoundError as exc:
        raise RequestError("NOT_FOUND", "El archivo no está disponible.") from exc
    except UnsafePathError as exc:
        raise RequestError(
            "INVALID_NAME", "El archivo está fuera del directorio autorizado."
        ) from exc
    except OSError as exc:
        raise RequestError("IO_ERROR", "No se pudo acceder al archivo.") from exc


def list_files(files_dir: Path | DirectoryAnchor) -> list[dict[str, int | str]]:
    """Return metadata for regular, direct children of the authorized folder."""
    try:
        if isinstance(files_dir, DirectoryAnchor):
            directory = files_dir
            return _list_files_in_directory(directory)
        with DirectoryAnchor(files_dir) as directory:
            return _list_files_in_directory(directory)
    except OSError as exc:
        raise RequestError("IO_ERROR", "No se pudo listar el directorio.") from exc


def _list_files_in_directory(
    directory: DirectoryAnchor,
) -> list[dict[str, int | str]]:
    entries: list[dict[str, int | str]] = []
    for name in directory.names():
        if not _valid_name(name):
            continue
        try:
            entry_stat = directory.stat_child(name)
            if stat.S_ISLNK(entry_stat.st_mode) or not stat.S_ISREG(
                entry_stat.st_mode
            ):
                continue
            if not directory.descriptor_relative:
                candidate = directory.child_path(name)
                resolved = candidate.resolve(strict=True)
                if (
                    resolved != candidate.absolute()
                    or resolved.parent != directory.path
                ):
                    continue
            if entry_stat.st_size > MAX_FILE_SIZE:
                continue
            entries.append({"name": name, "size": entry_stat.st_size})
        except FileNotFoundError:
            continue
    entries.sort(
        key=lambda item: (str(item["name"]).casefold(), str(item["name"]))
    )
    return entries


def _send_error(sock: socket.socket, code: str, message: str) -> None:
    send_message(
        sock,
        {
            "v": PROTOCOL_VERSION,
            "ok": False,
            "error": {"code": code, "message": message},
        },
    )


def _try_send_error(sock: socket.socket, code: str, message: str) -> bool:
    try:
        _send_error(sock, code, message)
        return True
    except (OSError, ProtocolError) as exc:
        print(f"No se pudo enviar respuesta de error ({code}): {exc}", file=sys.stderr)
        return False


def _validate_request(message: dict[str, object]) -> tuple[str, str | None]:
    operation = message.get("op")
    if not isinstance(operation, str):
        raise RequestError("BAD_REQUEST", "Falta una operación válida.")
    if operation in {"LIST", "QUIT"}:
        if set(message) != {"v", "op"}:
            raise RequestError("BAD_REQUEST", "La solicitud contiene campos inválidos.")
        return operation, None
    if operation == "GET":
        if set(message) != {"v", "op", "name"}:
            raise RequestError("BAD_REQUEST", "La solicitud GET no es válida.")
        name = message.get("name")
        if not _valid_name(name):
            raise RequestError("INVALID_NAME", "El nombre de archivo no es válido.")
        return operation, name
    raise RequestError("UNKNOWN_OPERATION", "La operación no está disponible.")


def _send_file(
    sock: socket.socket, files_dir: Path | DirectoryAnchor, name: str
) -> None:
    source_file, source_stat_size = _open_authorized_file(files_dir, name)
    with source_file as source:
        send_message(
            sock,
            {
                "v": PROTOCOL_VERSION,
                "ok": True,
                "op": "GET",
                "name": name,
                "size": source_stat_size,
            },
        )

        digest = hashlib.sha256()
        remaining = source_stat_size
        while remaining:
            block = source.read(min(CHUNK_SIZE, remaining))
            if not block:
                raise ConnectionClosed("file changed while it was being sent")
            sock.sendall(block)
            digest.update(block)
            remaining -= len(block)

        send_message(
            sock,
            {
                "v": PROTOCOL_VERSION,
                "ok": True,
                "op": "DONE",
                "size": source_stat_size,
                "sha256": digest.hexdigest(),
            },
        )


def handle_client(
    sock: socket.socket,
    files_dir: Path | DirectoryAnchor = DEFAULT_FILES_DIR,
) -> None:
    """Serve one client session. The caller owns and closes the socket."""
    while True:
        try:
            request = recv_message(sock)
        except socket.timeout:
            print("Sesión cerrada por inactividad.")
            return
        except ConnectionClosed:
            return
        except ProtocolError:
            _try_send_error(sock, "PROTOCOL_ERROR", "La solicitud no es válida.")
            return

        try:
            operation, name = _validate_request(request)
            if operation == "LIST":
                send_message(
                    sock,
                    {
                        "v": PROTOCOL_VERSION,
                        "ok": True,
                        "op": "LIST",
                        "files": list_files(files_dir),
                    },
                )
            elif operation == "GET":
                if name is None:
                    if not _try_send_error(
                        sock, "BAD_REQUEST", "Falta el nombre del archivo."
                    ):
                        return
                    continue
                try:
                    _send_file(sock, files_dir, name)
                except RequestError as exc:
                    if not _try_send_error(sock, exc.code, str(exc)):
                        return
                except (ConnectionClosed, OSError):
                    return
            else:
                send_message(
                    sock,
                    {"v": PROTOCOL_VERSION, "ok": True, "op": "QUIT"},
                )
                return
        except RequestError as exc:
            if not _try_send_error(sock, exc.code, str(exc)):
                return
        except ProtocolError:
            _try_send_error(sock, "TOO_LARGE", "La respuesta supera el límite.")
            return
        except (ConnectionClosed, OSError):
            return


def serve_forever(port: int = DEFAULT_PORT, files_dir: Path = DEFAULT_FILES_DIR) -> None:
    """Accept local connections sequentially until interrupted."""
    with DirectoryAnchor(files_dir) as root:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind((HOST, port))
            server.listen(5)
            print(f"MiniFTP escuchando en {HOST}:{port}; archivos: {root.path}")
            while True:
                client, address = server.accept()
                with client:
                    client.settimeout(INACTIVITY_TIMEOUT)
                    print(f"Cliente conectado: {address[0]}:{address[1]}")
                    handle_client(client, root)
                    print("Sesión finalizada.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Servidor local MiniFTP")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port debe estar entre 1 y 65535")
    try:
        serve_forever(args.port)
    except KeyboardInterrupt:
        print("\nServidor MiniFTP detenido.")
    except OSError as exc:
        parser.exit(1, f"No se pudo iniciar el servidor: {exc}\n")


if __name__ == "__main__":
    main()
