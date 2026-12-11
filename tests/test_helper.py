import io
import socket
import threading
import unittest
from unittest.mock import Mock, call, patch

from meshtop.helper import LEGACY_SOCKET, SOCKET, Reader, serve
from meshtop.models import Node, Packet


class HelperTest(unittest.TestCase):
    @patch("meshtop.helper.socket.socket")
    def test_original_socket_only_when_new_one_is_absent(self, socket_cls):
        sock = socket_cls.return_value.__enter__.return_value
        sock.connect.side_effect = [FileNotFoundError(), None]
        sock.makefile.return_value.readline.return_value = b'{"stats":{}}\n'
        self.assertEqual(Reader("stats").read(), ({}, [], []))
        self.assertEqual(sock.connect.call_args_list, [call(SOCKET), call(LEGACY_SOCKET)])
        sock.connect.reset_mock()
        sock.connect.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            Reader("stats").read()
        sock.connect.assert_called_once_with(SOCKET)

    def test_projection_and_cursor(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        packet = Packet(1, 500, "Path", "Flood", path=("AA",))
        node = Node("BB", "Test", "Repeater", 500, "Learned")
        db, api = Mock(), Mock()
        db.read.side_effect = [([packet], [node], ""), ([], [node], "")]
        api.read.return_value = ({"rx_count": 2}, [], [])
        with a.makefile("rwb") as stream:
            thread = threading.Thread(target=serve, args=(stream, stream, api, db), daemon=True)
            thread.start()
            with patch.object(socket.socket, "connect"), \
                    patch("meshtop.helper.socket.socket", return_value=b):
                r = Reader("archive")
                self.assertEqual(r.read(), ([packet], [node], ""))
                self.assertEqual(r.read(), ([], [node], ""))
                r.stream.close()
            thread.join(1)
            self.assertFalse(thread.is_alive())
            api.read.assert_not_called()

    def test_untrusted_request_cannot_select_endpoint_or_return_secrets(self):
        db, api = Mock(), Mock()
        api.read.side_effect = OSError("private data")
        reply = io.BytesIO()
        serve(io.BytesIO(b"stats\nother\narchive\n"), reply, api, db)
        self.assertEqual(reply.getvalue(), b'{"error": "unavailable"}\n')
        db.read.assert_not_called()
        api.read.assert_called_once_with()
