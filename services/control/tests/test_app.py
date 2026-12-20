def test_it_starts(client):
    assert client.get("/healthz").json()["service"] == "control"
