"""Nesting in the list order (AMY-171) and task titles for references (AMY-174)."""

from tests.conftest import AUTH


def make(c, project, *titles):
    return [
        c.post("/api/tasks", json={"project": project, "title": t}, headers=AUTH).json()["key"]
        for t in titles
    ]


def kids(c, project, parent_key):
    ts = c.get(f"/api/tasks?project={project}", headers=AUTH).json()
    pid = next(t["id"] for t in ts if t["key"] == parent_key) if parent_key else None
    return [t["key"] for t in ts if t["parent_id"] == pid]


def test_reorder_moves_under_a_new_parent_in_one_change(client):
    c = client
    c.post("/api/projects", json={"key": "HOME", "name": "House"}, headers=AUTH)
    paint, buy, tape, sand = make(c, "HOME", "Paint", "Buy paint", "Tape edges", "Sand walls")
    c.post(f"/api/tasks/{paint}/reorder", json={"after": None}, headers=AUTH)

    r = c.post(f"/api/tasks/{buy}/reorder", json={"parent": paint, "last": True}, headers=AUTH)
    assert r.status_code == 200 and r.json()["parent_key"] == paint
    c.post(f"/api/tasks/{tape}/reorder", json={"parent": paint, "last": True}, headers=AUTH)
    c.post(f"/api/tasks/{sand}/reorder", json={"parent": paint, "before": buy}, headers=AUTH)
    assert kids(c, "HOME", paint) == [sand, buy, tape]

    c.post(f"/api/tasks/{tape}/reorder", json={"parent": None, "after": paint}, headers=AUTH)
    assert kids(c, "HOME", None) == [paint, tape]
    assert kids(c, "HOME", paint) == [sand, buy]

    hist = c.get(f"/api/tasks/{tape}", headers=AUTH).json()["activity"]
    assert any(a["field"] == "parent_id" and a["new"] == paint for a in hist)

    r = c.post(f"/api/tasks/{paint}/reorder", json={"parent": buy}, headers=AUTH)
    assert r.status_code == 400 and "under itself" in r.json()["detail"]
    r = c.post(f"/api/tasks/{tape}/reorder", json={"parent": paint, "after": paint}, headers=AUTH)
    assert r.status_code == 400

    r = c.post(f"/api/tasks/{buy}/reorder", json={"after": sand}, headers=AUTH)
    assert r.status_code == 200 and kids(c, "HOME", paint) == [sand, buy]


def test_changing_the_parent_elsewhere_puts_it_last(client):
    c = client
    c.post("/api/projects", json={"key": "HOME", "name": "House"}, headers=AUTH)
    top, a, b, moved = make(c, "HOME", "Top", "A", "B", "Moved")
    for k in (a, b):
        c.post(f"/api/tasks/{k}/reorder", json={"parent": top, "last": True}, headers=AUTH)
    c.patch(f"/api/tasks/{moved}", json={"parent_id": top}, headers=AUTH)
    assert kids(c, "HOME", top) == [a, b, moved]


def test_titles_for_references(client):
    c = client
    c.post("/api/projects", json={"key": "GROC", "name": "Groceries", "kind": "list"}, headers=AUTH)
    (milk,) = make(c, "GROC", "Milk")
    r = c.get(f"/api/tasks/titles?keys={milk.lower()},NOPE-1,,{milk}", headers=AUTH).json()
    assert [x["key"] for x in r] == [milk, milk]
    assert r[0] == {
        "ref": milk.lower(),
        "key": milk,
        "title": "Milk",
        "kind": "list",
        "done": False,
    }
