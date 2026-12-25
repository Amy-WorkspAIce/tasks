"""The hub's account events reach Tasks sessions already open, and name boxes suggest people
(AMY-159, AMY-199)."""

from tests.test_accounts import app_client, sign_in, token  # noqa: F401


def test_a_role_change_reaches_an_open_session(app_client):  # noqa: F811
    c = app_client
    alex = sign_in(c, "alex", "admin")
    assert c.get("/api/me", headers=alex).json()["role"] == "admin"
    event = token("alex", kind="account-changed", role="member")
    assert c.post("/api/auth/hub/account-changed", json={"token": event}).status_code == 200
    assert c.get("/api/me", headers=alex).json()["role"] == "member"
    out = token("alex", kind="account-changed", role="member", sign_out=True)
    assert c.post("/api/auth/hub/account-changed", json={"token": out}).status_code == 200
    assert c.get("/api/me", headers=alex).status_code == 401


def test_a_deleted_account_is_signed_out(app_client):  # noqa: F811
    c = app_client
    sam = sign_in(c, "sam")
    gone = token("sam", kind="account-deleted")
    assert c.post("/api/auth/hub/account-deleted", json={"token": gone}).status_code == 200
    assert c.get("/api/me", headers=sam).status_code == 401
    forged = token("kim", kind="account-deleted", secret="wrong")
    assert c.post("/api/auth/hub/account-deleted", json={"token": forged}).status_code == 401


def test_name_boxes_suggest_people_who_used_tasks(app_client):  # noqa: F811
    c = app_client
    alex = sign_in(c, "alex", "admin")
    sign_in(c, "alma")
    sign_in(c, "sam")
    r = c.get("/api/people/suggest?q=al", headers=alex)
    assert r.status_code == 200
    assert [p["username"] for p in r.json()["people"]] == ["alex", "alma"]
    assert c.get("/api/people/suggest?q=al").status_code == 401
