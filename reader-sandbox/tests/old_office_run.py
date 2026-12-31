"""Run core's old_office.convert as the reader does: the arguments are core's checkout, the file, its kind, the work
folder. Run with a Python that has core's packages (test_sandbox.py says which). suveryn_harness is entered without
its __init__ (which loads the whole harness): only the modules this reading imports, its messages and its settings."""
import json, sys, types
from pathlib import Path
core, path, kind, work = sys.argv[1:5]
harness = types.ModuleType("suveryn_harness")
harness.__path__ = [f"{core}/packages/harness/src/suveryn_harness"]
sys.modules["suveryn_harness"] = harness
sys.path[:0] = [f"{core}/packages/rag/src", f"{core}/packages/limits/src"]
from suveryn_harness import libreoffice
from suveryn_rag import old_office
from suveryn_rag.reading import Unreadable
import socket
try:
    socket.getaddrinfo("suveryn-test.example", 80)  # a name never registered: a server reached says "no such name"
    lookup = "answered"
except socket.gaierror as e:
    # EAI_AGAIN: no server could be reached; EAI_NONAME: one was, and answered (the lookup left the sandbox)
    lookup = {socket.EAI_AGAIN: "no_server_reached", socket.EAI_NONAME: "server_answered"}.get(e.errno, f"gaierror {e.errno}")
checked = {"sockets_refused": libreoffice.network_refused(), "lookup": lookup}
try:
    out = old_office.convert(Path(path), kind, Path(work))
    print(json.dumps({**checked, "converted": out.name, "size": out.stat().st_size}))
except Unreadable as e:
    print(json.dumps({**checked, "refused": e.code}))
