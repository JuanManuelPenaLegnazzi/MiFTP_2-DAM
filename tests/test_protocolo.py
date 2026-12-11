import json
import socket
import struct
import threading
import unittest

from protocolo import (
    MAX_CONTROL_SIZE,
    ConnectionClosed,
    ProtocolError,
    recv_message,
    send_message,
)


class ProtocolTests(unittest.TestCase):
    def test_receives_a_frame_sent_one_byte_at_a_time(self) -> None:
        receiver, sender = socket.socketpair()
        message = {"v": 1, "op": "LIST", "text": "archivo con espacios"}
        errors: list[BaseException] = []

        def send_fragmented() -> None:
            try:
                payload = json.dumps(
                    message, ensure_ascii=False, separators=(",", ":")
                ).encode("utf-8")
                frame = struct.pack("!I", len(payload)) + payload
                for byte in frame:
                    sender.sendall(bytes([byte]))
            except BaseException as exc:
                errors.append(exc)
            finally:
                sender.close()

        worker = threading.Thread(target=send_fragmented)
        worker.start()
        with receiver:
            self.assertEqual(recv_message(receiver), message)
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])

    def test_reads_concatenated_control_frames_separately(self) -> None:
        left, right = socket.socketpair()
        with left, right:
            send_message(left, {"v": 1, "op": "LIST"})
            send_message(left, {"v": 1, "op": "QUIT"})
            self.assertEqual(recv_message(right), {"v": 1, "op": "LIST"})
            self.assertEqual(recv_message(right), {"v": 1, "op": "QUIT"})

    def test_rejects_empty_or_oversized_frame(self) -> None:
        for length in (0, MAX_CONTROL_SIZE + 1):
            with self.subTest(length=length):
                left, right = socket.socketpair()
                with left, right:
                    left.sendall(struct.pack("!I", length))
                    with self.assertRaises(ProtocolError):
                        recv_message(right)

    def test_rejects_invalid_json_and_non_object_json(self) -> None:
        for payload in (b"{", b"[]"):
            with self.subTest(payload=payload):
                left, right = socket.socketpair()
                with left, right:
                    left.sendall(struct.pack("!I", len(payload)) + payload)
                    with self.assertRaises(ProtocolError):
                        recv_message(right)

    def test_detects_disconnect_before_frame_is_complete(self) -> None:
        left, right = socket.socketpair()
        with left, right:
            left.sendall(b"\x00\x00")
            left.close()
            with self.assertRaises(ConnectionClosed):
                recv_message(right)


if __name__ == "__main__":
    unittest.main()
