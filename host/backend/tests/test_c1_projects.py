from conftest import make_client

STARTER = "QNX2STUDIO_STARTER_TODO"


def create(client, name):
    r = client.post("/api/projects", json={"display_name": name})
    assert r.status_code == 200, r.text
    return r.json()


def source(client, pid):
    return client.get(f"/api/projects/{pid}/source").json()


def save(client, pid, content, sha, force=False):
    return client.put(f"/api/projects/{pid}/source",
                      json={"content": content, "expected_sha256": sha, "force": force})


def test_v01_two_projects_independent_and_survive_restart(runtime):
    client = make_client()
    a = create(client, "Line A")
    b = create(client, "Line B")
    assert a["project_id"] != b["project_id"]
    assert a["source"]["is_starter_todo"] and STARTER in source(client, a["project_id"])["content"]

    sa = source(client, a["project_id"])
    new_text = "unsigned choose_speed_pct(unsigned q){ return q ? 30u : 0u; }\n"
    assert save(client, a["project_id"], new_text, sa["sha256"]).status_code == 200

    client2 = make_client()  # restart: new app module, same disk
    ids = {p["project_id"] for p in client2.get("/api/projects").json()}
    assert {a["project_id"], b["project_id"]} <= ids
    assert source(client2, a["project_id"])["content"] == new_text
    assert STARTER in source(client2, b["project_id"])["content"]  # untouched sibling
    from app import projects
    assert STARTER in (projects.TEMPLATES_DIR / "conveyor_conv1" / "control.c").read_text(encoding="utf-8")
    assert a["project_id"] in str(projects.project_dir(a["project_id"]))
    assert projects.project_dir(a["project_id"]) != projects.project_dir(b["project_id"])


def test_v02_same_name_never_overwrites(runtime):
    client = make_client()
    first = create(client, "My Line")
    s = source(client, first["project_id"])
    assert save(client, first["project_id"], "unsigned choose_speed_pct(unsigned q){return 1u;}\n", s["sha256"]).status_code == 200
    second = create(client, "My Line")
    assert second["project_id"] != first["project_id"]
    assert second["display_name"] == first["display_name"] == "My Line"
    assert "return 1u" in source(client, first["project_id"])["content"]
    assert STARTER in source(client, second["project_id"])["content"]


def test_v02_external_edit_conflict_detected_and_resolvable(runtime):
    client = make_client()
    p = create(client, "Conflict")
    pid = p["project_id"]
    loaded = source(client, pid)
    from app import projects
    disk_file = projects.project_dir(pid) / "src" / "control.c"
    disk_file.write_text("// edited in VS Code\nunsigned choose_speed_pct(unsigned q){return 55u;}\n", encoding="utf-8")

    r = save(client, pid, "// web edit\n", loaded["sha256"])
    assert r.status_code == 409
    body = r.json()
    assert body["reason"] == "EXTERNAL_EDIT_CONFLICT" and "return 55u" in body["disk_content"]
    assert "return 55u" in disk_file.read_text(encoding="utf-8")  # not overwritten

    reloaded = source(client, pid)
    assert reloaded["sha256"] == body["disk_sha256"]
    assert save(client, pid, "// web edit\n", reloaded["sha256"]).status_code == 200
    assert save(client, pid, "// forced\n", "stale", force=True).status_code == 200
    assert save(client, pid, "x", None).status_code == 400


def test_other_project_files_not_changed_by_conflict(runtime):
    client = make_client()
    a, b = create(client, "A"), create(client, "B")
    before = source(client, b["project_id"])["sha256"]
    save(client, a["project_id"], "// only A\n", source(client, a["project_id"])["sha256"])
    assert source(client, b["project_id"])["sha256"] == before


def test_path_and_id_rejection(runtime):
    client = make_client()
    p = create(client, "Paths")
    pid = p["project_id"]
    for bad in ("../project.json", "/etc/passwd", "src/../../x", "assets/workcell.dxf", "src\\control.c"):
        assert client.get(f"/api/projects/{pid}/source", params={"file": bad}).status_code == 403
    assert client.get("/api/projects/..%2F..%2Fx/source").status_code in (400, 404)
    assert client.get("/api/projects/nope-00000000/source").status_code == 404
    assert client.get("/api/projects/BAD_ID/source").status_code == 400
    assert client.post("/api/projects", json={"display_name": "  "}).status_code == 400
    assert client.post("/api/projects", json={"display_name": "x", "template_id": "other"}).status_code == 404
    assert client.get(f"/api/projects/{pid}/source", params={"file": "src/main.c"}).status_code == 200
    r = client.put(f"/api/projects/{pid}/source", json={"content": "a\x00b", "expected_sha256": "x", "force": True})
    assert r.status_code == 400


def test_save_is_atomic_no_temp_leftovers(runtime):
    client = make_client()
    pid = create(client, "Atomic")["project_id"]
    save(client, pid, "// v1\n", source(client, pid)["sha256"])
    from app import projects
    assert not list((projects.project_dir(pid) / "src").glob(".tmp-*"))
