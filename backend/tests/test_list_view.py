"""The list view's order: put a task after a sibling, first or last, whatever its status
(AMY-91)."""

from tests.conftest import AUTH


def keys(c, parent=None):
    ts = c.get("/api/tasks?project=GRO", headers=AUTH).json()
    return [t["key"] for t in ts if t["parent_id"] == parent]


def test_reorder_across_statuses_and_inside_a_parent(client):
    c = client
    c.post("/api/projects", json={"key": "GRO", "name": "Groceries"}, headers=AUTH)
    made = [
        c.post("/api/tasks", json={"project": "GRO", "title": t}, headers=AUTH).json()
        for t in ("Milk", "Eggs", "Bread")
    ]
    milk, eggs, bread = (t["key"] for t in made)
    assert keys(c) == [bread, eggs, milk]

    c.post(f"/api/tasks/{bread}/complete", headers=AUTH)
    c.post(f"/api/tasks/{milk}/move", json={"status": "doing"}, headers=AUTH)

    r = c.post(f"/api/tasks/{bread}/reorder", json={"last": True}, headers=AUTH)
    assert r.status_code == 200 and r.json()["status"] == "done"
    assert keys(c) == [eggs, milk, bread]
    c.post(f"/api/tasks/{bread}/reorder", json={"after": eggs}, headers=AUTH)
    assert keys(c) == [eggs, bread, milk]
    c.post(f"/api/tasks/{milk}/reorder", json={"after": None}, headers=AUTH)
    assert keys(c) == [milk, eggs, bread]
    assert c.get(f"/api/tasks/{milk}", headers=AUTH).json()["status"] == "doing"

    pid = made[1]["id"]
    subs = [
        c.post(
            "/api/tasks", json={"project": "GRO", "title": t, "parent_id": pid}, headers=AUTH
        ).json()["key"]  # fmt: skip
        for t in ("Free range", "Dozen")
    ]
    c.post(f"/api/tasks/{subs[0]}/reorder", json={"last": True}, headers=AUTH)
    assert keys(c, pid) == [subs[1], subs[0]]

    r = c.post(f"/api/tasks/{subs[0]}/reorder", json={"after": milk}, headers=AUTH)
    assert r.status_code == 400 and "isn't next to" in r.json()["detail"]
    r = c.post(f"/api/tasks/{milk}/reorder", json={"after": "GRO-99"}, headers=AUTH)
    assert r.status_code == 400
