import pytest

from app import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path)
    app.testing = True
    return app.test_client()


def payload(client):
    status = client.get("/api/status").get_json()
    with client.session_transaction() as session:
        return {"csrf": session["csrf"], "user": status["user"], "tip": status["tip"]}


def test_default_buyer(client):
    home = client.get("/").text
    assert "Самофалов Георгий" in home
    assert ">СГ</span>" in home
    assert payload(client)["user"] == "georgiy"
    assert (
        client.post("/tx/bid", data=payload(client) | {"auction": 1, "amount": 2500000}).status_code == 200
    )
    assert "Самофалов Георгий" in client.get("/chain").text
    assert (
        client.get("/chain/export").json[0]["tx"]["args"]["accounts"]["georgiy"][0] == "Самофалов Георгий"
    )


@pytest.mark.parametrize("url", ["/", "/lots/1", "/auctions", "/portfolio", "/market", "/chain"])
def test_pages_for_both_roles(client, url):
    for user in ["georgiy", "bank"]:
        resp = client.post("/profile", data=payload(client) | {"target": user})
        assert resp.status_code == 200
        page = client.get(url)
        assert page.status_code == 200
        assert 'lang="ru"' in page.text
        assert f'data-user="{user}"' in page.text
        assert "https://" not in page.text


def test_web_bid_and_stale_request(client):
    data = payload(client) | {"auction": 1, "amount": "2 500 000"}
    response = client.post("/tx/bid", data=data)
    assert response.status_code == 200
    assert response.json["target"] == "/lots/1"
    stale = client.post("/tx/bid", data=data | {"amount": 2_550_000})
    assert stale.status_code == 409 and stale.json["stale"]
    assert client.get("/api/verify").status_code == 200
    export = client.get("/chain/export").json
    assert len(export) == 17
    assert export[-1]["hash"] == response.json["hash"]
    assert export[-1]["tx"]["previous"] == data["tip"]


def test_profile_and_role_enforcement(client):
    data = payload(client) | {"auction": 1}
    assert client.post("/tx/close", data=data | {"user": "bank"}).status_code == 403
    assert client.post("/tx/close", data=data).status_code == 409
    assert client.post("/profile", data={"target": "bank"}).status_code == 403
    assert client.post("/profile", data=data | {"target": "bank"}).status_code == 200
    assert client.post("/tx/close", data=data).status_code == 403
    assert client.post("/tx/close", data=payload(client) | {"auction": 1}).status_code == 200
    assert "Ставка победителя" in client.get("/").text


def test_invalid_form_and_host(client):
    for amount in ["-1", "nan", "2500000.1", "1" * 50, ""]:
        response = client.post("/tx/bid", data=payload(client) | {"amount": amount, "auction": 1})
        assert response.status_code == 409
    assert client.get("/lots/99").status_code == 404
    assert client.get("/", headers={"Host": "invalid.example"}).status_code == 400
