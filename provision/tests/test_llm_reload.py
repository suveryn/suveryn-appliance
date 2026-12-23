"""suveryn-llm-reload (suveryn-tracker#97): which model it loads again after a crash, and its units. The router's
answers here have the shape of llama.cpp's GET /models (tools/server/README.md, "status"). Any machine:

    python3 -m pytest provision/tests/test_llm_reload.py
"""

import importlib.machinery
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
REPO = HERE.parent
loader = importlib.machinery.SourceFileLoader("llm_reload", str(HERE / "suveryn-llm-reload"))
spec = importlib.util.spec_from_loader("llm_reload", loader)
r = importlib.util.module_from_spec(spec)
loader.exec_module(r)


def model(name, value, failed=False, startup=False):
    status = {"value": value, "args": ["llama-server"], "preset": f"[{name}]\nngl = 99\n"
              + ("load-on-startup = true\n" if startup else "")}
    if failed:
        status |= {"failed": True, "exit_code": 1}
    return {"id": name, "object": "model", "status": status}


@pytest.mark.parametrize("models, expected", [
    # the default model crashed, nothing else runs: load it again
    ([model("a", "unloaded", failed=True, startup=True), model("b", "unloaded")], "a"),
    # the other model crashed after somebody switched to it: that one
    ([model("a", "unloaded", startup=True), model("b", "unloaded", failed=True)], "b"),
    # both failed: the one the presets load at startup, and only one (the appliance holds one model)
    ([model("b", "unloaded", failed=True), model("a", "unloaded", failed=True, startup=True)], "a"),
    # a model runs, or is on its way: nothing is pushed out
    ([model("a", "unloaded", failed=True, startup=True), model("b", "loaded")], None),
    ([model("a", "unloaded", failed=True, startup=True), model("b", "loading")], None),
    ([model("a", "unloaded", failed=True, startup=True), model("b", "sleeping")], None),
    # unloaded by a swap or at the administrator's request (exit status 0): not failed, left alone
    ([model("a", "unloaded", startup=True), model("b", "unloaded")], None),
    ([], None),
])
def test_it_loads_a_crashed_model_again_only_while_none_runs(models, expected):
    assert r.to_reload(models) == expected


class Router(BaseHTTPRequestHandler):
    """llama-server's router, as far as the script uses it. ``outcome``: what a load ends in."""
    models, loads, outcome = [], [], "loaded"

    def do_GET(self):
        body = json.dumps({"data": Router.models}).encode()
        self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        name = json.loads(self.rfile.read(int(self.headers["content-length"])))["model"]
        Router.loads.append(name)
        for m in Router.models:
            if m["id"] == name:
                m["status"] = {k: v for k, v in m["status"].items() if k not in ("failed", "exit_code")}
                m["status"]["value"] = Router.outcome
                if Router.outcome == "unloaded":
                    m["status"] |= {"failed": True, "exit_code": 1}
        self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers()
        self.wfile.write(b'{"success": true}')

    def log_message(self, *args):
        pass


@pytest.fixture
def router(monkeypatch, tmp_path):
    server = HTTPServer(("127.0.0.1", 0), Router)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Router.loads, Router.outcome = [], "loaded"
    url = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setattr("sys.argv", ["suveryn-llm-reload", "--url", url, "--state", str(tmp_path), "--poll", "0.01"])
    yield url
    server.shutdown()


def test_it_loads_the_crashed_model_and_says_when_it_is_back(router, capsys):
    Router.models = [model("a", "unloaded", failed=True, startup=True), model("b", "unloaded")]
    assert r.main() == 0
    assert Router.loads == ["a"]
    out = capsys.readouterr().out
    assert "a: its process stopped with an error; loading it again" in out and "a: loaded again in" in out


def test_it_does_nothing_while_a_model_runs(router):
    Router.models = [model("a", "loaded", startup=True), model("b", "unloaded")]
    assert r.main() == 0 and Router.loads == []


def test_a_model_that_keeps_failing_is_tried_three_times_then_left_to_the_next_question(router, capsys, tmp_path):
    Router.models, Router.outcome = [model("a", "unloaded", failed=True, startup=True)], "unloaded"
    assert [r.main() for _ in range(5)] == [1, 1, 1, 0, 0]
    assert Router.loads == ["a", "a", "a"]
    err = capsys.readouterr().err
    assert "a: not loaded again (attempt 1 of 3)" in err
    assert "a: not loaded again after 3 attempts in a row; no more tries until a model has run" in err
    # a question loads it after all: the count starts again
    Router.models[0]["status"] = {"value": "loaded", "args": []}
    assert r.main() == 0 and not (tmp_path / "failed-loads").exists()


def test_no_model_server_is_nothing_to_do(monkeypatch, tmp_path):
    """systemd restarts the server itself (Restart=on-failure); during a stop or an update nothing answers."""
    monkeypatch.setattr("sys.argv", ["suveryn-llm-reload", "--url", "http://127.0.0.1:9", "--state", str(tmp_path)])
    assert r.main() == 0


def test_the_timer_runs_it_every_30_seconds_as_the_model_servers_user():
    timer = (HERE / "systemd" / "suveryn-llm-reload.timer").read_text()
    assert "OnUnitActiveSec=30s" in timer and "WantedBy=timers.target" in timer
    service = (HERE / "systemd" / "suveryn-llm-reload.service").read_text()
    assert "User=suveryn-llm" in service and "Type=oneshot" in service
    assert "ExecStart=/usr/bin/python3 -I /opt/suveryn/bin/suveryn-llm-reload" in service
    # it waits for the same settings the model server does (the read-only system: enabled before first boot)
    assert "ConditionPathExists=/etc/suveryn/llama-presets.ini" in service.split("[Service]")[0]
    # its count of failed loads in a row is kept between runs, and the default --state is that folder
    assert "RuntimeDirectory=suveryn-llm-reload" in service and "RuntimeDirectoryPreserve=yes" in service
    assert '"/run/suveryn-llm-reload"' in (HERE / "suveryn-llm-reload").read_text()


def test_provisioning_installs_the_script_and_its_units(monkeypatch, tmp_path):
    """install_service_units, run with the machine's folders in a temporary one."""
    loader = importlib.machinery.SourceFileLoader("provision", str(HERE / "suveryn-provision"))
    p = importlib.util.module_from_spec(importlib.util.spec_from_loader("provision", loader))
    loader.exec_module(p)
    copied = []
    monkeypatch.setattr(p, "OPT", tmp_path / "opt")
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    monkeypatch.setattr(p, "systemd_running", lambda: False)
    monkeypatch.setattr(p.shutil, "copy2", lambda src, dst: copied.append((Path(src).name, str(dst))))
    monkeypatch.setattr(p.os, "chmod", lambda *a: None)
    p.install_service_units()
    assert ("suveryn-llm-reload", str(tmp_path / "opt" / "bin" / "suveryn-llm-reload")) in copied
    for unit in ("suveryn-llm-reload.service", "suveryn-llm-reload.timer"):
        assert (unit, f"/etc/systemd/system/{unit}") in copied


def test_both_installations_put_it_where_the_unit_runs_it_and_enable_the_timer():
    postinst = (REPO / "image" / "mkosi" / "mkosi.postinst.chroot").read_text()
    assert 'install -m 0755 "$app"/provision/suveryn-llm-reload /opt/suveryn/bin/suveryn-llm-reload' in postinst
    assert "systemctl enable suveryn-llm-reload.timer" in postinst
    provision = (HERE / "suveryn-provision").read_text()
    assert 'OPT / "bin" / "suveryn-llm-reload"' in provision
    assert '"systemctl", "enable", "--now", "suveryn-llm-reload.timer"' in provision
