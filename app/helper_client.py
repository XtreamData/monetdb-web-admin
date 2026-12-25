"""Asks the helper, the only part with administrator rights. See helper/helper.py."""
import json
import os
import socket

SOCKET = os.environ.get("WEBADMIN_HELPER_SOCKET", "/run/monetdb-webadmin/helper.sock")


class HelperError(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def ask(do, wait=40, **details):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(wait)
            s.connect(SOCKET)
            s.sendall(json.dumps({"do": do, **details}).encode() + b"\n")
            with s.makefile("rb") as f:
                reply = json.loads(f.readline() or b"null")
    except (OSError, ValueError):
        reply = None
    if not reply:
        raise HelperError("no_helper", "The portal's helper is not answering.")
    if not reply.pop("ok"):
        raise HelperError(reply["code"], reply["error"])
    return reply
