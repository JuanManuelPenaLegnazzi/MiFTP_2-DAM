import contextlib
import hashlib
import io
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from cliente import (
    DownloadError,
    _download_root,
    download_file,
    main as client_main,
    request_listing,
    run_client,
)
from protocolo import PROTOCOL_VERSION, recv_message, send_message
from servidor import handle_client


class ClientServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name) / "server"
        self.downloads = Path(self.temp_dir.name) / "downloads"
        self.root.mkdir()
        self.downloads.mkdir()
        (self.root / "archivo con espacios.bin").write_bytes(
            bytes(range(256)) * 1024
        )
        (self.root / "texto.txt").write_bytes(
            "MiniFTP texto\nlínea con acentos".encode("utf-8")
        )
        (self.root / "vacio.txt").write_bytes(b"")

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
        client: socket.socket | None,
        listener: socket.socket,
        accepted: list[socket.socket],
        worker: threading.Thread,
    ) -> None:
        if client is not None:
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

    def test_list_and_download_binary_file_by_name(self) -> None:
        client, worker, errors = self._start_session()
        listing = request_listing(client)
        self.assertIn("archivo con espacios.bin", [entry["name"] for entry in listing])
        entry = next(item for item in listing if item["name"] == "archivo con espacios.bin")
        target = download_file(
            client,
            str(entry["name"]),
            int(entry["size"]),
            self.downloads,
            confirm_overwrite=lambda _: False,
        )
        self.assertEqual(target, self.downloads / "archivo con espacios.bin")
        data = target.read_bytes()
        self.assertEqual(data, (self.root / "archivo con espacios.bin").read_bytes())
        self.assertEqual(
            hashlib.sha256(data).hexdigest(),
            hashlib.sha256((self.root / "archivo con espacios.bin").read_bytes()).hexdigest(),
        )
        self._finish_session(client, worker, errors)

    def test_text_binary_empty_and_spaced_file_hashes_match(self) -> None:
        client, worker, errors = self._start_session()
        listing = request_listing(client)
        expected_names = {"texto.txt", "archivo con espacios.bin", "vacio.txt"}
        self.assertTrue(expected_names.issubset({entry["name"] for entry in listing}))

        for name in sorted(expected_names):
            with self.subTest(name=name):
                entry = next(item for item in listing if item["name"] == name)
                target = download_file(
                    client,
                    name,
                    int(entry["size"]),
                    self.downloads,
                )
                self.assertIsNotNone(target)
                source_hash = hashlib.sha256((self.root / name).read_bytes()).hexdigest()
                downloaded_hash = hashlib.sha256(target.read_bytes()).hexdigest()
                self.assertEqual(downloaded_hash, source_hash)
        self._finish_session(client, worker, errors)

    def test_missing_file_is_reported_without_creating_a_download(self) -> None:
        client, worker, errors = self._start_session()
        with self.assertRaises(DownloadError):
            download_file(client, "no-existe.txt", 1, self.downloads)
        self.assertEqual(list(self.downloads.iterdir()), [])
        self._finish_session(client, worker, errors)

    def test_downloads_empty_file(self) -> None:
        client, worker, errors = self._start_session()
        entry = next(item for item in request_listing(client) if item["name"] == "vacio.txt")
        target = download_file(
            client,
            str(entry["name"]),
            int(entry["size"]),
            self.downloads,
        )
        self.assertEqual(target.stat().st_size, 0)
        self._finish_session(client, worker, errors)

    def test_declined_overwrite_keeps_existing_file_unchanged(self) -> None:
        target = self.downloads / "vacio.txt"
        target.write_bytes(b"existing")
        client, worker, errors = self._start_session()
        result = download_file(
            client,
            "vacio.txt",
            0,
            self.downloads,
            confirm_overwrite=lambda _: False,
        )
        self.assertIsNone(result)
        self.assertEqual(target.read_bytes(), b"existing")
        self._finish_session(client, worker, errors)

    def test_authorized_overwrite_replaces_only_after_complete_download(self) -> None:
        target = self.downloads / "vacio.txt"
        target.write_bytes(b"existing")
        client, worker, errors = self._start_session()
        result = download_file(
            client,
            "vacio.txt",
            0,
            self.downloads,
            confirm_overwrite=lambda _: True,
        )
        self.assertEqual(result, target)
        self.assertEqual(target.read_bytes(), b"")
        self._finish_session(client, worker, errors)

    def test_prompts_if_destination_appears_during_download(self) -> None:
        target = self.downloads / "race.txt"
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(3)
        port = listener.getsockname()[1]
        errors: list[BaseException] = []
        data = b"fresh"

        def send_after_destination_appears() -> None:
            try:
                connection, _ = listener.accept()
                with connection:
                    connection.settimeout(2)
                    request = recv_message(connection)
                    self.assertEqual(request["op"], "GET")
                    target.write_bytes(b"concurrent")
                    send_message(
                        connection,
                        {
                            "v": PROTOCOL_VERSION,
                            "ok": True,
                            "op": "GET",
                            "name": "race.txt",
                            "size": len(data),
                        },
                    )
                    connection.sendall(data)
                    send_message(
                        connection,
                        {
                            "v": PROTOCOL_VERSION,
                            "ok": True,
                            "op": "DONE",
                            "size": len(data),
                            "sha256": hashlib.sha256(data).hexdigest(),
                        },
                    )
            except BaseException as exc:
                errors.append(exc)
            finally:
                listener.close()

        worker = threading.Thread(target=send_after_destination_appears)
        worker.start()
        client = socket.create_connection(("127.0.0.1", port), timeout=2)
        client.settimeout(2)
        self.addCleanup(self._cleanup_session, client, listener, [], worker)
        with client, patch("builtins.input", return_value="n"):
            result = download_file(client, "race.txt", len(data), self.downloads)
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertIsNone(result)
        self.assertEqual(target.read_bytes(), b"concurrent")
        self.assertEqual(sorted(path.name for path in self.downloads.iterdir()), ["race.txt"])

    def test_interactive_menu_selects_and_downloads_text_file(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(3)
        port = listener.getsockname()[1]
        errors: list[BaseException] = []

        def serve_one() -> None:
            try:
                connection, _ = listener.accept()
                with connection:
                    connection.settimeout(2)
                    handle_client(connection, self.root)
            except BaseException as exc:
                errors.append(exc)
            finally:
                listener.close()

        worker = threading.Thread(target=serve_one)
        worker.start()
        self.addCleanup(
            self._cleanup_session, None, listener, [], worker
        )
        output = io.StringIO()
        with patch("builtins.input", side_effect=["2", "q"]), contextlib.redirect_stdout(output):
            run_client(port, self.downloads)
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(
            (self.downloads / "texto.txt").read_bytes(),
            (self.root / "texto.txt").read_bytes(),
        )
        self.assertIn("2. texto.txt", output.getvalue())
        self.assertIn("Descarga completada", output.getvalue())

    def test_menu_rejects_non_numeric_and_out_of_range_selections(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(3)
        port = listener.getsockname()[1]
        errors: list[BaseException] = []

        def serve_one() -> None:
            try:
                connection, _ = listener.accept()
                with connection:
                    connection.settimeout(2)
                    handle_client(connection, self.root)
            except BaseException as exc:
                errors.append(exc)
            finally:
                listener.close()

        worker = threading.Thread(target=serve_one)
        worker.start()
        output = io.StringIO()
        choices = ["no-numérico", "0", "99", "2", "q"]
        with patch("builtins.input", side_effect=choices), contextlib.redirect_stdout(output):
            run_client(port, self.downloads)
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue((self.downloads / "texto.txt").is_file())
        self.assertIn("Selección no válida", output.getvalue())
        self.assertIn("Selección fuera del rango", output.getvalue())
        self.assertIn("Descarga completada", output.getvalue())

    def test_client_reports_server_unavailable(self) -> None:
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()

        stderr = io.StringIO()
        with patch.object(sys, "argv", ["cliente.py", "--port", str(port)]):
            with patch("cliente.CONNECT_TIMEOUT", 1):
                with patch("sys.stderr", stderr):
                    with self.assertRaises(SystemExit) as result:
                        client_main()

        self.assertEqual(result.exception.code, 1)
        self.assertIn("No se pudo conectar con MiniFTP", stderr.getvalue())

    def test_rejects_real_symlink_pointing_outside_server_directory(self) -> None:
        outside = Path(self.temp_dir.name) / "outside.txt"
        outside.write_bytes(b"must not be served")
        link = self.root / "enlace-externo.txt"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"No se pudo crear un symlink en este Windows: {exc}")

        client, worker, errors = self._start_session()
        listing = request_listing(client)
        self.assertNotIn(link.name, {entry["name"] for entry in listing})
        with self.assertRaises(DownloadError):
            download_file(client, link.name, outside.stat().st_size, self.downloads)
        self.assertEqual(list(self.downloads.iterdir()), [])
        self._finish_session(client, worker, errors)

    def test_incomplete_transfer_leaves_no_final_or_temporary_file(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(3)
        port = listener.getsockname()[1]

        def send_incomplete() -> None:
            connection, _ = listener.accept()
            with connection:
                recv_message(connection)
                send_message(
                    connection,
                    {
                        "v": PROTOCOL_VERSION,
                        "ok": True,
                        "op": "GET",
                        "name": "archivo con espacios.bin",
                        "size": 20,
                    },
                )
                connection.sendall(b"partial")
            listener.close()

        worker = threading.Thread(target=send_incomplete)
        worker.start()
        self.addCleanup(self._cleanup_session, None, listener, [], worker)
        client = socket.create_connection(("127.0.0.1", port), timeout=2)
        client.settimeout(2)
        with client:
            with self.assertRaises(DownloadError):
                download_file(
                    client,
                    "archivo con espacios.bin",
                    20,
                    self.downloads,
                )
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertFalse((self.downloads / "archivo con espacios.bin").exists())
        self.assertEqual(list(self.downloads.iterdir()), [])

    def test_invalid_sha256_leaves_no_final_or_temporary_file(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(3)
        port = listener.getsockname()[1]
        errors: list[BaseException] = []
        content = b"valid bytes but invalid reported checksum"

        def send_bad_checksum() -> None:
            try:
                connection, _ = listener.accept()
                with connection:
                    connection.settimeout(2)
                    recv_message(connection)
                    send_message(
                        connection,
                        {
                            "v": PROTOCOL_VERSION,
                            "ok": True,
                            "op": "GET",
                            "name": "hash.bin",
                            "size": len(content),
                        },
                    )
                    connection.sendall(content)
                    send_message(
                        connection,
                        {
                            "v": PROTOCOL_VERSION,
                            "ok": True,
                            "op": "DONE",
                            "size": len(content),
                            "sha256": "0" * 64,
                        },
                    )
            except BaseException as exc:
                errors.append(exc)
            finally:
                listener.close()

        worker = threading.Thread(target=send_bad_checksum)
        worker.start()
        client = socket.create_connection(("127.0.0.1", port), timeout=2)
        client.settimeout(2)
        self.addCleanup(self._cleanup_session, client, listener, [], worker)
        with client:
            with self.assertRaises(DownloadError):
                download_file(client, "hash.bin", len(content), self.downloads)
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(list(self.downloads.iterdir()), [])

    def test_rejects_download_directory_that_resolves_elsewhere(self) -> None:
        outside = Path(self.temp_dir.name) / "outside"
        outside.mkdir()
        original_resolve = Path.resolve

        def redirected_resolve(path: Path, strict: bool = False) -> Path:
            if path == self.downloads:
                return outside
            return original_resolve(path, strict=strict)

        with patch.object(Path, "resolve", autospec=True, side_effect=redirected_resolve):
            with self.assertRaises(DownloadError):
                _download_root(self.downloads)


if __name__ == "__main__":
    unittest.main()
