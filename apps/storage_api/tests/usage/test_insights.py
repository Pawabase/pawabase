"""What Analytics reads about the files a project holds."""

from storage_api.usage import insights

from tests.conftest import MANAGE


def test_a_file_is_told_by_its_name_and_then_by_its_type():
    assert [insights.kind_of(k) for k in ("a.png", "b.mp4", "c.pdf", "d.zip", "e.csv", "f.txt", "g")] == ["Images", "Video", "Documents", "Archives", "Data", "Text", "Other"]
    assert insights.kind_of("photo", "image/webp") == "Images"


async def test_files_are_counted_by_bucket_kind_size_and_day(api):
    for name in ("files", "photos", "empty"):
        await api.studio.post(f"{MANAGE}/buckets", json={"name": name, "public": name == "photos"})
    headers = api.context_headers(role="service")
    for bucket, key, size in (("files", "a/report.pdf", 60), ("files", "notes.txt", 5), ("photos", "one.png", 100), ("photos", "deep/er/two.png", 40)):
        assert (await api.http.put(f"/storage/v1/object/{bucket}/{key}", content=b"x" * size, headers=headers)).status_code == 201
    found = await api.studio.get(f"{MANAGE}/storage-insights")
    assert found["bytes"] == 205 and found["files"] == 4 and found["complete"] is True
    assert [(b["name"], b["files"], b["bytes"], b["public"]) for b in found["buckets"]] == [("photos", 2, 140, True), ("files", 2, 65, False), ("empty", 0, 0, False)]
    assert [(k["kind"], k["files"], k["bytes"]) for k in found["kinds"]] == [("Images", 2, 140), ("Documents", 1, 60), ("Text", 1, 5)]
    assert found["largest"][0] == {"bucket": "photos", "key": "one.png", "bytes": 100}
    assert sum(day["files"] for day in found["added"]) == 4
    assert await api.studio.get(f"{MANAGE}/storage-used") == {"bytes": 205}


async def test_a_walk_stops_at_the_most_files_and_says_so(api, monkeypatch):
    monkeypatch.setattr(insights, "MOST", 2)
    await api.studio.post(f"{MANAGE}/buckets", json={"name": "files", "public": False})
    for n in range(3):
        await api.http.put(f"/storage/v1/object/files/{n}.txt", content=b"x", headers=api.context_headers(role="service"))
    found = await api.db(lambda: insights.read(api.storage_api))
    assert found["files"] == 2 and found["complete"] is False
