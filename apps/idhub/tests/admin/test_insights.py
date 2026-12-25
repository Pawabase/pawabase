"""What Analytics reads about signing in, from sign-ins whose numbers are known."""

BASE = "/admin/v1"


async def _sign_in(akz, email, password="correct-horse-1"):
    return await akz.http.post("/auth/v1/token", json={"grant_type": "password", "email": email, "password": password}, headers=akz.headers())


async def test_sign_ins_are_counted_by_time_method_reason_and_address(akz):
    await akz.signup("ada@example.com")
    before = (await akz.admin.get(f"{BASE}/insights", params={"minutes": 60}))["totals"]
    assert (await _sign_in(akz, "ada@example.com")).status_code == 200
    assert (await _sign_in(akz, "ada@example.com", "wrong-password-1")).status_code == 400
    assert (await _sign_in(akz, "nobody@example.com")).status_code == 400
    for minutes in (15, 60, 1440, 20160):
        found = await akz.admin.get(f"{BASE}/insights", params={"minutes": minutes})
        assert found["totals"] == {"sign_ins": before["sign_ins"] + 1, "failures": 2, "people": 1, "new_users": 1}
        assert found["previous"] == {"sign_ins": 0, "failures": 0, "people": 0, "new_users": 0}
        for name in ("sign_ins", "failures", "new_users"):
            assert sum(point[name] for point in found["series"]) == found["totals"][name]
        assert sum(hour["n"] for hour in found["hours"]) == found["totals"]["sign_ins"]
    assert {row["reason"]: row["n"] for row in found["reasons"]} == {"unknown email": 1, "wrong password": 1}
    password = next(row for row in found["methods"] if row["method"] == "password")
    assert password["failures"] == 2 and password["people"] == 1
    assert all(row["failures"] == 2 and row["accounts"] == 2 for row in found["addresses"])
