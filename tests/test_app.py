import os
import time

import pytest
from fastapi.testclient import TestClient

from backend.config import MAX_BYTES, Settings
from backend.main import create_app
from backend.media import ffmpeg


@pytest.fixture(scope="session")
def video(tmp_path_factory):
    path = tmp_path_factory.mktemp("media") / "test.mp4"
    ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=size=240x136:rate=12:duration=4", "-c:v", "libx264", path
    )
    return path.read_bytes()


@pytest.fixture
def app(tmp_path):
    return create_app(Settings(data=tmp_path, engine="cpu", password="", secure=False, host=""))


@pytest.fixture
def client(app):
    with TestClient(app, headers={"X-Andaaz": "1"}) as c:
        c.get("/api/config")
        yield c


def submit(c, video, notes="00:00 Add 2 cups of milk.\n00:02 Stir until it boils."):
    response = c.post(
        "/api/recipes",
        files={"video": ("../../x.mp4", video, "video/mp4")},
        data={"notes": notes, "title": "Chai"},
    )
    assert response.status_code == 202, response.text
    url = "/api/recipes/" + response.json()["id"]
    for _ in range(120):
        row = c.get(url).json()
        if row["state"] in {"ready", "failed"}:
            return url, row
        time.sleep(0.1)
    pytest.fail("Worker did not finish")


def test_session_cookie(client):
    res = client.get("/api/config")
    assert "httponly" in res.headers["set-cookie"].lower()
    assert "samesite=strict" in res.headers["set-cookie"].lower()
    assert res.headers["cache-control"] == "private, no-store"


def test_private_kitchen_password(tmp_path):
    with TestClient(create_app(Settings(data=tmp_path, password="hello", engine="cpu"))) as c:
        assert c.get("/api/config").status_code == 401
        assert c.get("/api/config", auth=("cook", "hello")).status_code == 200


@pytest.mark.parametrize(
    ("host", "secure", "password", "public_access"),
    [
        ("kitchen.example.org", True, "", False),
        ("kitchen.example.org", False, "", True),
        ("", True, "", True),
        ("kitchen.example.org", True, "private", True),
    ],
)
def test_reject_unsafe_access_settings(host, secure, password, public_access):
    with pytest.raises(ValueError):
        Settings(
            engine="cpu", host=host, secure=secure, password=password, public_access=public_access
        )


def test_public_https_keeps_cookbooks_separate(tmp_path, video):
    settings = Settings(
        data=tmp_path,
        engine="aws",
        bucket="test",
        model="test",
        host="kitchen.example.org",
        secure=True,
        password="",
        public_access=True,
    )
    with TestClient(
        create_app(settings), base_url="https://kitchen.example.org", headers={"X-Andaaz": "1"}
    ) as c:
        response = c.get("/api/config")
        assert response.status_code == 200
        assert "www-authenticate" not in response.headers
        assert response.json()["engine"] == "aws"
        assert "secure" in response.headers["set-cookie"].lower()
        assert c.get("/api/config", headers={"Host": "unexpected.example.org"}).status_code == 400
        url, row = submit(c, video)
        assert row["state"] == "ready"
        assert c.get(url + "/media/clip.mp4").status_code == 200
        c.cookies.clear()
        assert c.get("/api/recipes").json() == []
        assert c.get(url + "/media/clip.mp4").status_code == 404


def test_disallow_cross_site(client):
    assert (
        client.post("/api/recipes", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    )


def test_video_limits(client):
    config = client.get("/api/config").json()
    assert config["maxBytes"] == 2 * 1024**3
    assert config["maxSeconds"] == 900


def test_reject_large_request(client):
    assert (
        client.post(
            "/api/recipes", headers={"Content-Length": str(MAX_BYTES + 65537)}, content=b"x"
        ).status_code
        == 413
    )


def test_video_size_excludes_multipart_fields(client, video, monkeypatch):
    monkeypatch.setattr("backend.main.MAX_BYTES", len(video))
    _, row = submit(client, video)
    assert row["state"] == "ready"
    too_large = client.post("/api/recipes", files={"video": ("video.mp4", video + b"x")})
    assert too_large.status_code == 413


def test_mislabeled_file(client):
    assert client.post("/api/recipes", files={"video": ("test.mp4", b"text")}).status_code == 415


def test_broken_container(client, tmp_path):
    url, row = submit(client, b"0000ftypbroken")
    assert row["state"] == "failed"
    assert client.get(url + "/media/clip.mp4").status_code == 404
    assert not list((tmp_path / "clips").iterdir())


def test_silent_video(client, video):
    _, row = submit(client, video, notes="")
    assert row["state"] == "failed" and "no audio" in row["error"]


def test_upload_edit_range_access_delete(client, video, tmp_path):
    url, row = submit(client, video)
    assert row["state"] == "ready", row
    assert row["frames"] == 4
    assert row["steps"][1]["cue"] == "until it boils"
    assert row["ingredients"][0]["amount"] == "2 cups"
    assert client.get(url + "/media/upload").status_code == 404
    assert client.get(url + "/media/frame_000.jpg").content.startswith(b"\xff\xd8")
    partial = client.get(url + "/media/clip.mp4", headers={"Range": "bytes=0-99"})
    assert partial.status_code == 206 and len(partial.content) == 100
    edit = {k: row[k] for k in ["revision", "title", "cook", "ingredients", "steps"]}
    edit["title"] = "My chai"
    edit["steps"][0]["moment"] = 10
    assert client.put(url, json=edit).status_code == 422
    edit["steps"][0]["moment"] = 1
    edit["steps"][0]["source"] = 1000
    assert client.put(url, json=edit).status_code == 422
    edit["steps"][0]["source"] = 0
    saved = client.put(url, json=edit)
    assert saved.status_code == 200 and saved.json()["revision"] == 2
    assert saved.json()["sources"] == row["sources"]
    assert client.put(url, json=edit).status_code == 409
    assert client.get("/api/recipes").json()[0]["title"] == "My chai"
    token = client.cookies.get("kitchen")
    client.cookies.clear()
    assert not client.get("/api/recipes").json()
    for path in [url, url + "/media/clip.mp4"]:
        assert client.get(path).status_code == 404
    assert client.put(url, json=edit).status_code == 404
    assert client.delete(url).status_code == 404
    client.cookies.clear()
    client.cookies.set("kitchen", token)
    assert client.delete(url).status_code == 204
    assert client.get(url).status_code == 404
    assert not list((tmp_path / "clips").iterdir())


@pytest.mark.skipif(
    not os.getenv("SPEECH_FIXTURE"),
    reason="Set SPEECH_FIXTURE and WHISPER_MODEL to test real ASR",
)
def test_real_whisper(client):
    from pathlib import Path

    _, row = submit(client, Path(os.environ["SPEECH_FIXTURE"]).read_bytes(), notes="")
    assert row["state"] == "ready", row
    assert row["method"] == "cpu" and row["transcript"] and row["steps"]


def test_duration_cap(tmp_path, monkeypatch):
    from backend import media
    from backend.models import ClipError

    monkeypatch.setattr(media, "MAX_SECONDS", 1)
    path = tmp_path / "test.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=size=120x88:rate=8:duration=3", "-c:v", "libx264", path)
    path.rename(tmp_path / "upload")
    with pytest.raises(ClipError, match="longer"):
        media.normalize(tmp_path)
