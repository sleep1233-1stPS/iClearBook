import os
import zipfile

from iclearbook import backup as bk


def _clients(client):
    return client.get("/clients").get_data(as_text=True)


def test_backup_and_restore_roundtrip(app, client, tmp_path):
    folder = tmp_path / "백업"
    r = client.post("/backup/settings", data={"backup_dir": str(folder), "backup_keep": "5", "backup_on_exit": "1"})
    assert r.status_code == 302
    client.post("/clients/new", data={"name": "가나상사"})
    client.post("/backup/now")
    files = bk.list_backups(str(folder))
    assert len(files) == 1
    with zipfile.ZipFile(files[0]["path"]) as zf:
        assert "iclearbook.db" in zf.namelist()

    client.post("/clients/new", data={"name": "다라스포츠"})
    assert "다라스포츠" in _clients(client)

    r = client.post("/backup/restore", data={"name": files[0]["name"]}, follow_redirects=True)
    assert "복원했습니다" in r.get_data(as_text=True)
    page = _clients(client)
    assert "가나상사" in page and "다라스포츠" not in page
    # 복원 전 상태도 백업으로 남는다
    labels = [b["label"] for b in bk.list_backups(str(folder))]
    assert "복원전" in labels


def test_restore_from_upload_and_reject_garbage(app, client, tmp_path):
    client.post("/backup/settings", data={"backup_dir": str(tmp_path / "b"), "backup_keep": "5"})
    client.post("/clients/new", data={"name": "업로드상사"})
    path = bk.make_backup(app.config["DATABASE"])
    with open(path, "rb") as f:
        data = f.read()
    client.post("/clients/new", data={"name": "나중상사"})
    import io
    r = client.post("/backup/restore", data={"file": (io.BytesIO(data), "x.zip")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "복원했습니다" in r.get_data(as_text=True)
    assert "나중상사" not in _clients(client)

    r = client.post("/backup/restore", data={"file": (io.BytesIO(b"not a db"), "x.db")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "백업 파일이 아니거나" in r.get_data(as_text=True)
    assert "업로드상사" in _clients(client)


def test_prune_and_unknown_name(app, client, tmp_path):
    folder = str(tmp_path / "b")
    client.post("/backup/settings", data={"backup_dir": folder, "backup_keep": "2"})
    for _ in range(4):
        bk.make_backup(app.config["DATABASE"])
    assert len(bk.list_backups(folder)) == 2
    r = client.post("/backup/restore", data={"name": "../../etc/passwd"}, follow_redirects=True)
    assert "찾을 수 없습니다" in r.get_data(as_text=True)


def test_shutdown_backs_up_when_enabled(app, client, tmp_path):
    folder = str(tmp_path / "b")
    client.post("/backup/settings", data={"backup_dir": folder, "backup_keep": "5", "backup_on_exit": "1"})
    r = client.post("/shutdown")
    assert "껐습니다" in r.get_data(as_text=True)
    assert len(bk.list_backups(folder)) == 1
    client.post("/backup/settings", data={"backup_dir": folder, "backup_keep": "5"})
    client.post("/shutdown")
    assert len(bk.list_backups(folder)) == 1
    assert client.get("/backup").status_code == 200


def test_restore_on_another_pc_resets_missing_backup_folder(app, client, tmp_path):
    """다른 PC(예: 지금 PC → 관리자 PC)에서 만든 백업을 복원: 그 PC에만 있던 백업 폴더 경로는 비운다."""
    from iclearbook import create_app
    old_dir = tmp_path / "옛PC" / "백업"
    client.post("/backup/settings", data={"backup_dir": str(old_dir), "backup_keep": "5"})
    client.post("/clients/new", data={"name": "옮길상사"})
    path = bk.make_backup(app.config["DATABASE"])
    with open(path, "rb") as f:
        data = f.read()
    import io, shutil
    shutil.rmtree(tmp_path / "옛PC")  # 새 PC에는 없는 폴더
    new = create_app({"TESTING": True, "DATABASE": str(tmp_path / "new.db")})
    c = new.test_client()
    r = c.post("/backup/restore", data={"file": (io.BytesIO(data), "x.zip")},
               content_type="multipart/form-data", follow_redirects=True)
    assert "복원했습니다" in r.get_data(as_text=True) and "옮길상사" in _clients(c)
    assert bk.read_options(str(tmp_path / "new.db"))["dir"] == bk.default_dir(str(tmp_path / "new.db"))
