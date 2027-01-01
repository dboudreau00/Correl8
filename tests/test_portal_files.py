"""The built portal is handed out by name, from what was there at the start."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from correl8 import api


@pytest.fixture
def web(tmp_path, monkeypatch):
    root = tmp_path / "static"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("the portal")
    (root / "assets" / "index-abc.js").write_text("code")
    (root / "favicon.svg").write_text("mark")
    (tmp_path / "secret.txt").write_text("not for anybody")
    monkeypatch.setattr(api, "files", lambda _: tmp_path)
    app = FastAPI()
    api._serve_ui(app)
    return TestClient(app)


def test_files_and_pages(web):
    got = web.get("/assets/index-abc.js")
    assert got.text == "code" and "immutable" in got.headers["cache-control"]
    assert web.get("/favicon.svg").text == "mark" and web.get("/favicon.svg").headers["cache-control"] == "no-cache"
    for page in ("/", "/actors/1", "/assets", "/assets/", "/assets/gone.js"):
        assert web.get(page).text == "the portal", page
    assert web.get("/api/nothing").status_code == 404


@pytest.mark.parametrize("path", ["/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "/assets/%2e%2e/%2e%2e/secret.txt", "/%2fetc/passwd", "/a%00b", "/..%5csecret.txt"])
def test_nothing_else_on_the_disk_is_reached(web, path):
    assert web.get(path).text == "the portal"
