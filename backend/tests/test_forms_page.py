"""Forms you can find: the list, what each form received, and form-made cards (AMY-179)."""

from tests.conftest import Mcp
from tests.test_accounts import app_client, sign_in  # noqa: F401
from tests.test_templates import project


def test_forms_list_requests_and_marked_cards(app_client):  # noqa: F811
    c = app_client
    alex, carol = sign_in(c, "alex", "admin"), sign_in(c, "carol")
    key = project(c, alex)
    epic = c.post("/api/tasks", headers=alex,
                  json={"project": key, "title": "Requests", "type": "epic"}).json()  # fmt: skip
    ask = c.post(f"/api/projects/{key}/templates", headers=alex, json={
        "name": "Feature request", "form": "members", "defaults": {"parent_id": epic["id"]},
        "questions": [{"label": "Idea", "to": "title"}]}).json()  # fmt: skip
    c.post(f"/api/projects/{key}/templates", headers=alex,
           json={"name": "Internal", "form": "off"})  # fmt: skip
    sent = c.post(f"/api/forms/{ask['form_token']}", headers=carol,
                  json={"answers": {"idea": "Dark mode"}}).json()  # fmt: skip

    mine = {f["name"]: f for f in c.get("/api/forms", headers=alex).json()}
    assert set(mine) == {"Feature request", "Internal"}
    fr = mine["Feature request"]
    assert fr["requests"] == 1 and fr["can_edit"] and fr["files_under"] == epic["key"]
    assert fr["link"] == f"/f/{ask['form_token']}" and mine["Internal"]["link"] is None

    menu = c.get("/api/forms/menu", headers=carol).json()
    assert menu["app"] == "Tasks"
    assert [(f["title"], f["kind"], f["open"]) for f in menu["forms"]] == [
        ("Feature request", "form", f"/f/{ask['form_token']}")
    ]
    assert menu["forms"][0]["snippet"]

    theirs = c.get("/api/forms", headers=carol).json()
    assert [f["name"] for f in theirs] == ["Feature request"]
    assert theirs[0]["requests"] is None and not theirs[0]["can_edit"]
    assert c.get(f"/api/forms/{ask['id']}/requests", headers=carol).status_code == 404

    got = c.get(f"/api/forms/{ask['id']}/requests", headers=alex).json()["requests"]
    assert [(r["key"], r["by"]) for r in got] == [(sent["key"], "carol")]
    task = c.get(f"/api/tasks/{sent['key']}", headers=alex).json()
    assert task["from_form"]["form"] == "Feature request" and task["from_form"]["by"] == "carol"
    assert c.get(f"/api/tasks/{epic['key']}", headers=alex).json()["from_form"] is None

    found = c.get("/api/find", params={"q": "from:form"}, headers=alex).json()
    keys = [t["key"] for t in found["tasks"]]
    assert keys == [sent["key"]]

    m = Mcp(c)
    m.client.headers.update(alex)
    text, err = m.call("list_forms")
    assert not err and "Feature request" in text and "1 request" in text
    text, err = m.call("form_requests", form=ask["id"])
    assert not err and sent["key"] in text and "carol" in text
