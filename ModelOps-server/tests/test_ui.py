from pathlib import Path

from conftest import admin, ready_service
from streamlit.testing.v1 import AppTest

UI = Path(__file__).resolve().parent.parent / "modelops" / "ui.py"


def test_login_screen_renders_without_backend():
    app = AppTest.from_file(str(UI)).run(timeout=20)
    assert not app.exception
    assert "让模型成为可调用的服务" in [x.value for x in app.title]
    assert app.text_input(key="token").value == ""


def test_connected_overview_renders_real_backend(system, monkeypatch):
    settings, client, _, _ = system
    ready_service(system)

    def call(method, url, **kwargs):
        kwargs.pop("trust_env", None)
        kwargs.pop("follow_redirects", None)
        kwargs.pop("timeout", None)
        kwargs["headers"] = admin(settings)
        return client.request(method, url, **kwargs)

    monkeypatch.setattr("httpx.request", call)
    app = AppTest.from_file(str(UI))
    app.session_state["connected"] = True
    app.session_state["backend_url"] = "http://testserver"
    app.session_state["auth_token"] = settings.admin_token
    app.run(timeout=20)
    assert not app.exception
    assert app.metric[0].value == "1"
    assert len(app.dataframe) == 1


def test_login_connection_survives_widget_removal_and_rerun(system, monkeypatch):
    settings, client, _, _ = system

    def call(method, url, **kwargs):
        kwargs.pop("trust_env", None)
        kwargs.pop("follow_redirects", None)
        kwargs.pop("timeout", None)
        return client.request(method, url, **kwargs)

    monkeypatch.setattr("httpx.request", call)
    app = AppTest.from_file(str(UI)).run(timeout=20)
    app.text_input(key="api_url").set_value("http://testserver")
    app.text_input(key="token").set_value(settings.admin_token)
    app.button[0].click().run(timeout=20)
    assert not app.exception
    app.run(timeout=20)
    assert not app.exception
    assert app.session_state["auth_token"] == settings.admin_token
    assert app.metric[0].value == "0"
