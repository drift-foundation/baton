"""The confined side of the narrow mediated process accounting reader.

Work 028/03Q. A FALLBACK for a runtime where `/proc` reads are DENIED (a
stricter confinement, a hidepid mount). The round-3 verification boundary
("deny credentials only") grants `/proc` reads and keeps another process's
environment, memory and descriptors unreadable by Landlock's ptrace scoping,
so a confined verifier normally reads `/proc` directly. The verification
supervisor still serves a few narrow queries from outside the boundary
(`verification_isolation.ProcessAccountingReader`) and delivers the socket
address in ``BATON_PROCESS_ACCOUNTING``.

Callers keep preferring their own ``/proc`` and consult this reader only when
that read was DENIED: absence of the variable, a dead reader or a malformed
answer all yield ``None``, and every caller already treats an unanswerable
read as unknown rather than as a pass. No credential byte, command line or
environment travels this channel in either direction.
"""
import json
import os
import socket

VARIABLE = "BATON_PROCESS_ACCOUNTING"
_LIMIT = 65536


def mediated(query):
    """One accounting answer (a dict) from the delivered reader, or None."""
    address = os.environ.get(VARIABLE)
    if not address:
        return None
    try:
        held = socket.socket(socket.AF_UNIX)
        try:
            held.settimeout(5)
            held.connect(address)
            held.sendall(query.encode("ascii") + b"\n")
            pieces = []
            received = 0
            while received < _LIMIT:
                piece = held.recv(4096)
                if not piece:
                    break
                pieces.append(piece)
                received += len(piece)
        finally:
            held.close()
        answer = json.loads(b"".join(pieces))
    except (OSError, ValueError, UnicodeEncodeError):
        return None
    return answer if type(answer) is dict else None
