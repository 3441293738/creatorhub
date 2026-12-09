from desktop import controller as controller_module


TEST_URL = "http://127.0.0.1:49152"


class FakeResponse:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    def __init__(self, status):
        self.status = status
        self.requests = []

    def open(self, url, timeout):
        self.requests.append((url, timeout))
        return FakeResponse(self.status)


def make_controller(tmp_path, status=200):
    opener = FakeOpener(status)
    instance = controller_module.Controller(
        tmp_path,
        health_url=TEST_URL + "/health",
        workbench_url=TEST_URL,
        health_opener=opener,
    )
    return instance, opener


def test_start_attaches_to_healthy_workbench_without_spawning(monkeypatch, tmp_path):
    instance, opener = make_controller(tmp_path)
    opened = []
    monkeypatch.setattr(controller_module.webbrowser, "open", lambda url: opened.append(url))
    monkeypatch.setattr(controller_module, "terminate_owned", lambda process: (_ for _ in ()).throw(AssertionError("external process must not be terminated")))

    instance.start()

    assert instance.phase == "attached"
    assert instance.url == TEST_URL
    assert instance.process is None
    assert instance.worker is None
    assert opened == [TEST_URL]
    assert opener.requests == [(TEST_URL + "/health", 2)]

    exited = []
    instance.exit_window = lambda: exited.append(True)
    instance.stop(exiting=True)

    assert instance.phase == "stopped"
    assert instance.url is None
    assert exited == [True]
    assert instance.state()["can_stop"] is False


def test_open_panel_attaches_even_when_auto_open_is_disabled(monkeypatch, tmp_path):
    instance, _ = make_controller(tmp_path)
    instance.preferences["open_on_ready"] = False
    opened = []
    monkeypatch.setattr(controller_module.webbrowser, "open", lambda url: opened.append(url))

    instance.open_panel()

    assert instance.phase == "attached"
    assert opened == [TEST_URL]


def test_unhealthy_workbench_does_not_attach(tmp_path):
    instance, _ = make_controller(tmp_path, status=503)

    assert instance.external_health_ok() is False
    assert instance.attach_external() is None
    assert instance.phase == "stopped"
    assert instance.url is None
