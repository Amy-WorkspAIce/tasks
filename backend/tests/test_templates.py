"""Task templates and intake forms (AMY-43, AMY-71)."""

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_accounts import app_client, sign_in  # noqa: F401 - fixture

BUG_FORM = {
    "name": "Bug report",
    "intro": "Tell us what broke.",
    "defaults": {"type": "bug", "labels": ["from-form"], "checklist": [{"text": "Reproduce"}],
                 "description": "Triage within a day."},
    "questions": [
        {"label": "What happened?", "kind": "short", "to": "title"},
        {"label": "Steps to reproduce", "kind": "long"},
        {"label": "How bad is it?", "kind": "priority", "to": "priority"},
        {"label": "Area", "kind": "choice", "options": ["Board", "Notes"], "to": "label"},
        {"label": "Needed by", "kind": "date", "to": "due"},
    ],
}  # fmt: skip


def project(c: TestClient, headers=AUTH, key="WEB") -> str:
    c.post("/api/projects", json={"key": key, "name": "Website"}, headers=headers)
    return key


def test_new_task_from_a_template(client):
    key = project(client)
    tpl = client.post(f"/api/projects/{key}/templates", json=BUG_FORM, headers=AUTH)
    assert tpl.status_code == 201, tpl.text
    tpl = tpl.json()
    assert [q["id"] for q in tpl["questions"]][:2] == ["what-happened", "steps-to-reproduce"]
    assert tpl["questions"][0]["required"] is True  # the title is always required
    assert tpl["form"] == "off"

    t = client.post(f"/api/templates/{tpl['id']}/tasks", json={}, headers=AUTH).json()
    assert t["title"] == "Bug report" and t["type"] == "bug" and t["labels"] == ["from-form"]
    assert t["checklist"][0]["text"] == "Reproduce" and t["description"] == "Triage within a day."
    t2 = client.post(f"/api/templates/{tpl['id']}/tasks", headers=AUTH,
                     json={"fields": {"title": "Login loops", "priority": "high"}}).json()  # fmt: skip
    assert t2["title"] == "Login loops" and t2["priority"] == "high" and t2["type"] == "bug"
    assert [x["name"] for x in client.get(f"/api/projects/{key}/templates", headers=AUTH).json()] == [
        "Bug report"]  # fmt: skip


def test_bad_templates_are_refused(client):
    key = project(client)
    bad = [
        {"name": ""},
        {"name": "x", "questions": [{"label": "Pick", "kind": "choice"}]},
        {"name": "x", "questions": [{"label": "A", "to": "title"}, {"label": "B", "to": "title"}]},
        {"name": "x", "questions": [{"label": "A", "to": "field:nope"}]},
        {"name": "x", "form": "everyone"},
        {"name": "x", "defaults": {"priority": "extreme"}},
    ]
    for body in bad:
        assert (
            client.post(f"/api/projects/{key}/templates", json=body, headers=AUTH).status_code
            == 400
        ), body


def test_public_form_end_to_end(client):
    key = project(client)
    tpl = client.post(f"/api/projects/{key}/templates", json={**BUG_FORM, "form": "public"},
                      headers=AUTH).json()  # fmt: skip
    token = tpl["form_token"]
    form = client.get(f"/api/public/forms/{token}").json()
    assert (
        form["name"] == "Bug report"
        and form["project"] == "Website"
        and len(form["questions"]) == 5
    )
    assert "defaults" not in form  # who gets assigned, etc. stays private

    r = client.post(f"/api/public/forms/{token}", json={"answers": {"steps-to-reproduce": "x"}})
    assert r.status_code == 400 and "What happened?" in r.json()["detail"]
    r = client.post(f"/api/public/forms/{token}", json={"answers": {
        "what-happened": "Board is blank", "steps-to-reproduce": "1. Open\n2. Look",
        "how-bad-is-it": "urgent", "area": "Board", "needed-by": "2027-01-15"}, "name": "Sam"})  # fmt: skip
    assert r.status_code == 201, r.text
    sub = r.json()
    task = client.get(f"/api/tasks/{sub['key']}", headers=AUTH).json()
    assert task["title"] == "Board is blank" and task["priority"] == "urgent"
    assert task["due"] == "2027-01-15" and task["labels"] == ["from-form", "board"]
    assert "**Steps to reproduce**: \n1. Open\n2. Look" in task["description"]
    assert "Triage within a day." in task["description"] and "by Sam (form)" in task["description"]
    assert task["created_by"] == "Sam (form)"

    status = client.get(
        f"/api/public/forms/{token}/status/{sub['status_url'].rsplit('/', 1)[1]}"
    ).json()
    assert status["key"] == sub["key"] and status["status"] == "To do" and status["done"] is False
    assert client.get(f"/api/public/forms/{token}/status/wrong").status_code == 404

    assert client.post(f"/api/public/forms/{token}",
                       json={"answers": {"what-happened": "x"}, "website": "spam"}).status_code == 400  # fmt: skip
    client.patch(f"/api/templates/{tpl['id']}", json={"form": "off"}, headers=AUTH)
    assert client.get(f"/api/public/forms/{token}").status_code == 404
    new = client.patch(f"/api/templates/{tpl['id']}", json={"form": "public", "new_link": True},
                       headers=AUTH).json()  # fmt: skip
    assert (
        new["form_token"] != token and client.get(f"/api/public/forms/{token}").status_code == 404
    )


def test_public_forms_are_rate_limited(client):
    key = project(client)
    token = client.post(f"/api/projects/{key}/templates", headers=AUTH, json={
        "name": "Ask", "form": "public", "questions": [{"label": "Q", "to": "title"}]}).json()["form_token"]  # fmt: skip
    codes = [client.post(f"/api/public/forms/{token}", json={"answers": {"q": f"n{i}"}}).status_code
             for i in range(11)]  # fmt: skip
    assert codes[:10] == [201] * 10 and codes[10] == 429


def test_members_only_form(app_client):  # noqa: F811
    c = app_client
    alex, carol = sign_in(c, "alex", "admin"), sign_in(c, "carol")
    key = project(c, alex)
    tpl = c.post(f"/api/projects/{key}/templates", headers=alex, json={
        "name": "IT request", "form": "members", "questions": [{"label": "Need", "to": "title"}]}).json()  # fmt: skip
    token = tpl["form_token"]
    assert c.get(f"/api/public/forms/{token}").status_code == 404  # not for anyone with the link
    # Carol can't see the project, but can answer the form.
    assert c.get(f"/api/projects/{key}", headers=carol).status_code == 404
    assert c.get(f"/api/forms/{token}", headers=carol).json()["name"] == "IT request"
    sub = c.post(
        f"/api/forms/{token}", json={"answers": {"need": "New laptop"}}, headers=carol
    ).json()
    task = c.get(f"/api/tasks/{sub['key']}", headers=alex).json()
    assert task["title"] == "New laptop" and task["created_by"] == "carol"
    # ...and still can't open the task itself, only its status page.
    assert c.get(f"/api/tasks/{sub['key']}", headers=carol).status_code == 404
    # Templates are the project's: Carol can't list or change them.
    assert c.get(f"/api/projects/{key}/templates", headers=carol).status_code == 404
    assert (
        c.patch(f"/api/templates/{tpl['id']}", json={"name": "x"}, headers=carol).status_code == 404
    )
