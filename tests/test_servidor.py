import os
import stat
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from typing import BinaryIO
from unittest.mock import patch

from protocolo import PROTOCOL_VERSION, recv_exact, recv_message, send_message
from safe_paths import DirectoryAnchor, UnsafePathError
from servidor import (
    RequestError,
    _open_authorized_file,
    _validated_root,
    handle_client,
    list_files,
)


class ServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name) / "servidor_archivos"
        self.root.mkdir()
        (self.root / "zeta.txt").write_text("último", encoding="utf-8")
        (self.root / "archivo con espacios.txt").write_bytes(b"hello\x00world")
        (self.root / "vacio.bin").write_bytes(b"")
        (self.root / "subdirectorio").mkdir()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _start_session(
        self,
    ) -> tuple[socket.socket, threading.Thread, list[BaseException]]:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(3)
        port = listener.getsockname()[1]
        errors: list[BaseException] = []
        accepted: list[socket.socket] = []

        def serve_one() -> None:
            try:
                connection, _ = listener.accept()
                accepted.append(connection)
                with connection:
                    connection.settimeout(2)
                    handle_client(connection, self.root)
            except BaseException as exc:
                errors.append(exc)
            finally:
                listener.close()

        worker = threading.Thread(target=serve_one)
        worker.start()
        client = socket.create_connection(("127.0.0.1", port), timeout=2)
        client.settimeout(2)
        self.addCleanup(self._cleanup_session, client, listener, accepted, worker)
        return client, worker, errors

    def _cleanup_session(
        self,
        client: socket.socket,
        listener: socket.socket,
        accepted: list[socket.socket],
        worker: threading.Thread,
    ) -> None:
        client.close()
        listener.close()
        for connection in accepted:
            connection.close()
        worker.join(timeout=3)
        if worker.is_alive():
            self.fail("El servidor de prueba no se detuvo dentro del tiempo límite.")

    def _finish_session(
        self,
        client: socket.socket,
        worker: threading.Thread,
        errors: list[BaseException],
    ) -> None:
        with client:
            send_message(client, {"v": PROTOCOL_VERSION, "op": "QUIT"})
            self.assertEqual(recv_message(client)["op"], "QUIT")
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])

    def test_list_contains_only_direct_regular_files_in_stable_order(self) -> None:
        self.assertEqual(
            list_files(self.root),
            [
                {"name": "archivo con espacios.txt", "size": 11},
                {"name": "vacio.bin", "size": 0},
                {"name": "zeta.txt", "size": 7},
            ],
        )

    def test_list_omits_symbolic_links(self) -> None:
        link = self.root / "enlace.txt"
        link.write_text("simulación de enlace", encoding="utf-8")
        original_stat_child = DirectoryAnchor.stat_child

        def stat_child(directory: DirectoryAnchor, name: str) -> os.stat_result:
            if name == link.name:
                return os.stat_result((stat.S_IFLNK, 0, 0, 0, 0, 0, 0, 0, 0, 0))
            return original_stat_child(directory, name)

        with patch.object(DirectoryAnchor, "stat_child", stat_child):
            self.assertNotIn(
                "enlace.txt", {entry["name"] for entry in list_files(self.root)}
            )

    def test_rejects_authorized_root_that_resolves_elsewhere(self) -> None:
        outside = Path(self.temp_dir.name) / "outside"
        outside.mkdir()
        original_resolve = Path.resolve

        def redirected_resolve(path: Path, strict: bool = False) -> Path:
            if path == self.root:
                return outside
            return original_resolve(path, strict=strict)

        with patch.object(Path, "resolve", autospec=True, side_effect=redirected_resolve):
            with self.assertRaises(OSError):
                _validated_root(self.root)

    def test_get_streams_exact_binary_bytes_and_done_frame(self) -> None:
        client, worker, errors = self._start_session()
        send_message(
            client,
            {"v": PROTOCOL_VERSION, "op": "GET", "name": "archivo con espacios.txt"},
        )
        response = recv_message(client)
        self.assertEqual(response["size"], 11)
        self.assertEqual(recv_exact(client, 11), b"hello\x00world")
        completion = recv_message(client)
        self.assertEqual(completion["op"], "DONE")
        self.assertEqual(completion["size"], 11)
        self._finish_session(client, worker, errors)

    def test_rejects_path_traversal_without_reading_outside_root(self) -> None:
        outside = Path(self.temp_dir.name) / "secret.txt"
        outside.write_text("secret", encoding="utf-8")
        client, worker, errors = self._start_session()
        send_message(
            client,
            {"v": PROTOCOL_VERSION, "op": "GET", "name": "../secret.txt"},
        )
        response = recv_message(client)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "INVALID_NAME")
        self._finish_session(client, worker, errors)

    def test_missing_file_returns_not_found_error(self) -> None:
        client, worker, errors = self._start_session()
        send_message(
            client,
            {"v": PROTOCOL_VERSION, "op": "GET", "name": "no-existe.txt"},
        )
        response = recv_message(client)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "NOT_FOUND")
        self._finish_session(client, worker, errors)

    def test_rejects_direct_request_for_symbolic_link(self) -> None:
        link = self.root / "enlace.txt"
        link.write_text("simulación de enlace", encoding="utf-8")
        client, worker, errors = self._start_session()

        def open_regular_file(
            directory: DirectoryAnchor, name: str
        ) -> tuple[BinaryIO, int]:
            if name == link.name:
                raise UnsafePathError("symbolic links are not allowed")
            raise AssertionError(f"unexpected file request: {name}")

        with patch.object(DirectoryAnchor, "open_regular_file", open_regular_file):
            send_message(
                client,
                {"v": PROTOCOL_VERSION, "op": "GET", "name": "enlace.txt"},
            )
            response = recv_message(client)
            self.assertFalse(response["ok"])
            self.assertEqual(response["error"]["code"], "INVALID_NAME")
        self._finish_session(client, worker, errors)

    def test_rejects_file_over_configured_size_limit(self) -> None:
        client, worker, errors = self._start_session()
        with patch("servidor.MAX_FILE_SIZE", 5):
            self.assertNotIn(
                "archivo con espacios.txt",
                {entry["name"] for entry in list_files(self.root)},
            )
            send_message(
                client,
                {
                    "v": PROTOCOL_VERSION,
                    "op": "GET",
                    "name": "archivo con espacios.txt",
                },
            )
            response = recv_message(client)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "TOO_LARGE")
        self._finish_session(client, worker, errors)

    def test_idle_client_timeout_closes_session_without_raising(self) -> None:
        server_socket, client_socket = socket.socketpair()
        server_socket.settimeout(0.05)
        errors: list[BaseException] = []

        def serve_idle_client() -> None:
            try:
                handle_client(server_socket, self.root)
            except BaseException as exc:
                errors.append(exc)
            finally:
                server_socket.close()

        worker = threading.Thread(target=serve_idle_client)
        worker.start()
        worker.join(timeout=2)
        client_socket.close()
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])

    def test_rejects_child_path_that_resolves_outside_root(self) -> None:
        def open_regular_file(
            directory: DirectoryAnchor, name: str
        ) -> tuple[BinaryIO, int]:
            raise UnsafePathError("file resolves outside its authorized directory")

        with patch.object(DirectoryAnchor, "open_regular_file", open_regular_file):
            with self.assertRaises(RequestError):
                _open_authorized_file(self.root, "escape.txt")

    def test_listing_omits_child_resolving_outside_like_a_junction(self) -> None:
        redirected = self.root / "junction-like.txt"
        redirected.write_text("simulación", encoding="utf-8")
        original_stat_child = DirectoryAnchor.stat_child

        def stat_child(directory: DirectoryAnchor, name: str) -> os.stat_result:
            if name == redirected.name:
                return os.stat_result((stat.S_IFLNK, 0, 0, 0, 0, 0, 0, 0, 0, 0))
            return original_stat_child(directory, name)

        with patch.object(DirectoryAnchor, "stat_child", stat_child):
            names = {entry["name"] for entry in list_files(self.root)}
        self.assertNotIn(redirected.name, names)


if __name__ == "__main__":
    unittest.main()
