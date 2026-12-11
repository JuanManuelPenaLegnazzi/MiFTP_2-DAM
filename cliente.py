"""Interactive MiniFTP client for the local server."""

import argparse
import hashlib
import os
import re
import stat
import socket
import sys
from pathlib import Path, PureWindowsPath
from typing import Callable

from protocolo import (
    CHUNK_SIZE,
    DEFAULT_HOST,
    DEFAULT_PORT,
    MAX_FILE_SIZE,
    PROTOCOL_VERSION,
    ProtocolError,
    SOCKET_TIMEOUT,
    recv_exact,
    recv_message,
    send_message,
)
from safe_paths import DirectoryAnchor

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_DOWNLOAD_DIR = PROJECT_DIR / "descargas"
CONNECT_TIMEOUT = 10.0
HOST = DEFAULT_HOST
INACTIVITY_TIMEOUT = SOCKET_TIMEOUT
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")


class ServerError(Exception):
    """A structured error returned by the MiniFTP server."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class DownloadError(Exception):
    """A failed or invalid file download."""


def _valid_name(name: object) -> bool:
    return (
        isinstance(name, str)
        and bool(name)
        and name not in {".", ".."}
        and "\x00" not in name
        and "/" not in name
        and "\\" not in name
        and ":" not in name
        and PureWindowsPath(name).name == name
    )


def _response_or_error(message: dict[str, object]) -> dict[str, object]:
    if message.get("ok") is False:
        error = message.get("error")
        if isinstance(error, dict):
            code = error.get("code")
            text = error.get("message")
            if isinstance(code, str) and isinstance(text, str):
                raise ServerError(code, text)
        raise ProtocolError("server returned a malformed error")
    if message.get("ok") is not True:
        raise ProtocolError("server response is missing its success flag")
    return message


def request_listing(sock: socket.socket) -> list[dict[str, int | str]]:
    send_message(sock, {"v": PROTOCOL_VERSION, "op": "LIST"})
    response = _response_or_error(recv_message(sock))
    if response.get("op") != "LIST" or not isinstance(response.get("files"), list):
        raise ProtocolError("server returned an invalid file listing")

    files: list[dict[str, int | str]] = []
    for entry in response["files"]:
        if not isinstance(entry, dict):
            raise ProtocolError("server returned an invalid file entry")
        name = entry.get("name")
        size = entry.get("size")
        if (
            not _valid_name(name)
            or type(size) is not int
            or size < 0
            or size > MAX_FILE_SIZE
        ):
            raise ProtocolError("server returned invalid file metadata")
        files.append({"name": name, "size": size})
    return files


def _download_root(download_dir: Path) -> Path:
    download_dir.mkdir(parents=True, exist_ok=True)
    try:
        with DirectoryAnchor(download_dir) as directory:
            return directory.path
    except OSError as exc:
        raise DownloadError(
            "El directorio de descargas no es seguro o no está disponible."
        ) from exc


def _confirm_overwrite(
    target: Path,
    confirm_overwrite: Callable[[Path], bool] | None,
) -> bool:
    if confirm_overwrite is not None:
        return confirm_overwrite(target)
    answer = input(f"'{target.name}' ya existe. ¿Sobrescribir? [s/N]: ")
    return answer.strip().casefold() in {"s", "si", "sí"}


def download_file(
    sock: socket.socket,
    name: str,
    expected_size: int,
    download_dir: Path = DEFAULT_DOWNLOAD_DIR,
    confirm_overwrite: Callable[[Path], bool] | None = None,
) -> Path | None:
    """Download one listed file atomically; return None if overwrite is declined."""
    if not _valid_name(name):
        raise DownloadError("El nombre de archivo no es válido.")
    if type(expected_size) is not int or not 0 <= expected_size <= (2**63 - 1):
        raise DownloadError("El tamaño del archivo no es válido.")

    try:
        download_dir.mkdir(parents=True, exist_ok=True)
        with DirectoryAnchor(download_dir) as directory:
            return _download_into_directory(
                sock,
                name,
                expected_size,
                directory,
                confirm_overwrite,
            )
    except OSError as exc:
        raise DownloadError(
            f"No se pudo preparar el directorio de descargas: {exc}"
        ) from exc


def _download_into_directory(
    sock: socket.socket,
    name: str,
    expected_size: int,
    directory: DirectoryAnchor,
    confirm_overwrite: Callable[[Path], bool] | None,
) -> Path | None:
    root = directory.path
    target = directory.child_path(name)

    def destination_exists() -> bool:
        try:
            existing = directory.stat_child(name)
        except FileNotFoundError:
            return False
        if stat.S_ISLNK(existing.st_mode):
            raise DownloadError("No se sobrescriben enlaces simbólicos.")
        if not stat.S_ISREG(existing.st_mode):
            raise DownloadError("El destino existente no es un archivo regular.")
        return True

    overwrite_authorized = False
    if destination_exists():
        if not _confirm_overwrite(target, confirm_overwrite):
            return None
        overwrite_authorized = True

    temporary_name: str | None = None
    try:
        send_message(
            sock,
            {"v": PROTOCOL_VERSION, "op": "GET", "name": name},
        )
        response = _response_or_error(recv_message(sock))
        if (
            response.get("op") != "GET"
            or response.get("name") != name
            or type(response.get("size")) is not int
            or response["size"] != expected_size
        ):
            raise DownloadError("La respuesta del servidor no coincide con el listado.")
        size = response["size"]
        if not 0 <= size <= MAX_FILE_SIZE:
            raise DownloadError("El tamaño anunciado supera el límite permitido.")

        descriptor, temporary_name = directory.create_temporary_file()
        digest = hashlib.sha256()
        remaining = size
        with os.fdopen(descriptor, "wb") as output:
            while remaining:
                block = recv_exact(sock, min(CHUNK_SIZE, remaining))
                output.write(block)
                digest.update(block)
                remaining -= len(block)
            output.flush()
            os.fsync(output.fileno())

        completion = _response_or_error(recv_message(sock))
        remote_digest = completion.get("sha256")
        if (
            completion.get("op") != "DONE"
            or completion.get("size") != size
            or not isinstance(remote_digest, str)
            or SHA256_PATTERN.fullmatch(remote_digest) is None
            or digest.hexdigest() != remote_digest
        ):
            raise DownloadError("La descarga no superó la validación de integridad.")

        if destination_exists():
            if not overwrite_authorized:
                if confirm_overwrite is not None:
                    overwrite_authorized = confirm_overwrite(target)
                else:
                    answer = input(
                        f"'{target.name}' apareció durante la descarga. "
                        "¿Sobrescribir? [s/N]: "
                    )
                    overwrite_authorized = answer.strip().casefold() in {
                        "s",
                        "si",
                        "sí",
                    }
            if not overwrite_authorized:
                return None
        assert temporary_name is not None
        directory.publish(temporary_name, name, overwrite_authorized)
        temporary_name = None
        return target
    except (OSError, ProtocolError, ServerError) as exc:
        raise DownloadError(f"No se pudo completar la descarga: {exc}") from exc
    finally:
        if temporary_name is not None:
            try:
                directory.unlink(temporary_name)
            except FileNotFoundError:
                pass
            except OSError as exc:
                print(
                    f"No se pudo eliminar el archivo temporal {temporary_name}: {exc}",
                    file=sys.stderr,
                )


def _print_listing(files: list[dict[str, int | str]]) -> None:
    if not files:
        print("No hay archivos disponibles.")
        return
    print("\nArchivos disponibles:")
    for index, entry in enumerate(files, start=1):
        print(f"  {index}. {entry['name']} ({entry['size']} bytes)")


def run_client(
    port: int = DEFAULT_PORT,
    download_dir: Path = DEFAULT_DOWNLOAD_DIR,
) -> None:
    with socket.create_connection((HOST, port), timeout=CONNECT_TIMEOUT) as sock:
        sock.settimeout(INACTIVITY_TIMEOUT)
        print(f"Conectado a MiniFTP en {HOST}:{port}.")
        session_usable = True
        try:
            while True:
                files = request_listing(sock)
                _print_listing(files)
                if not files:
                    break
                try:
                    selection = input("\nNúmero para descargar (q para salir): ").strip()
                except EOFError:
                    break
                if selection.casefold() == "q":
                    break
                if not selection.isdecimal():
                    print("Selección no válida; escribe un número del listado o q.")
                    continue
                index = int(selection)
                if not 1 <= index <= len(files):
                    print("Selección fuera del rango del listado.")
                    continue

                entry = files[index - 1]
                try:
                    path = download_file(
                        sock,
                        str(entry["name"]),
                        int(entry["size"]),
                        download_dir,
                    )
                except DownloadError as exc:
                    print(exc)
                    session_usable = False
                    break
                if path is None:
                    print("Descarga cancelada; no se modificó el archivo existente.")
                else:
                    print(f"Descarga completada: {path}")
        except (OSError, ProtocolError, ServerError) as exc:
            print(f"Error de comunicación: {exc}")
            session_usable = False
        finally:
            if session_usable:
                try:
                    send_message(sock, {"v": PROTOCOL_VERSION, "op": "QUIT"})
                    _response_or_error(recv_message(sock))
                except (OSError, ProtocolError, ServerError) as exc:
                    print(f"No se pudo cerrar la sesión limpiamente: {exc}", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description="Cliente local MiniFTP")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port debe estar entre 1 y 65535")
    try:
        run_client(args.port)
    except OSError as exc:
        parser.exit(1, f"No se pudo conectar con MiniFTP: {exc}\n")


if __name__ == "__main__":
    main()
