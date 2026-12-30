"""단가 프리셋: 세트 구성과 단가 자동 합산."""


def parts_of(db, set_id):
    return db.execute(
        "SELECT pp.id, pp.qty, p.id AS part_id, p.name, p.unit, p.unit_price FROM preset_parts pp "
        "JOIN presets p ON p.id = pp.part_id WHERE pp.set_id = ? ORDER BY pp.id",
        (set_id,),
    ).fetchall()


def recompute_sets(db, client_id):
    """구성 부위가 있는 세트의 단가를 부위 단가 합으로 맞춘다."""
    cond, args = ("client_id IS NULL", ()) if client_id is None else ("client_id = ?", (client_id,))
    sets = db.execute(
        f"SELECT id FROM presets WHERE {cond} AND EXISTS (SELECT 1 FROM preset_parts pp WHERE pp.set_id = presets.id)",
        args,
    ).fetchall()
    for s in sets:
        total = sum(p["unit_price"] * p["qty"] for p in parts_of(db, s["id"]))
        db.execute("UPDATE presets SET unit_price = ? WHERE id = ?", (total, s["id"]))


def copy_presets(db, source_client_id, target_client_id):
    """프리셋과 세트 구성을 다른 업체로 복사. 같은 분류·이름·단위가 이미 있으면 그것을 재사용한다."""
    cond, args = ("client_id IS NULL", ()) if source_client_id is None else ("client_id = ?", (source_client_id,))
    rows = db.execute(f"SELECT * FROM presets WHERE {cond} ORDER BY sort_order, id", args).fetchall()
    id_map, new_ids, copied = {}, {}, 0
    for r in rows:
        dup = db.execute(
            "SELECT id FROM presets WHERE client_id = ? AND category = ? AND name = ? AND unit = ?",
            (target_client_id, r["category"], r["name"], r["unit"]),
        ).fetchone()
        if dup:
            id_map[r["id"]] = dup["id"]
            continue
        id_map[r["id"]] = db.execute(
            "INSERT INTO presets (client_id, category, name, unit, unit_price, sort_order) VALUES (?, ?, ?, ?, ?, ?)",
            (target_client_id, r["category"], r["name"], r["unit"], r["unit_price"], r["sort_order"]),
        ).lastrowid
        new_ids[r["id"]] = id_map[r["id"]]
        copied += 1
    for r in rows:
        new_set = id_map[r["id"]]
        if db.execute("SELECT 1 FROM preset_parts WHERE set_id = ?", (new_set,)).fetchone():
            continue  # 이미 구성이 있는 세트는 건드리지 않는다
        for part in db.execute("SELECT * FROM preset_parts WHERE set_id = ?", (r["id"],)).fetchall():
            if part["part_id"] in id_map:
                db.execute("INSERT INTO preset_parts (set_id, part_id, qty) VALUES (?, ?, ?)",
                           (new_set, id_map[part["part_id"]], part["qty"]))
    from .pricegrid import copy_grid
    copy_grid(db, source_client_id, target_client_id, new_ids)
    recompute_sets(db, target_client_id)
    return copied
