"""거래처 단가표: 품목(줄) x 원단(칸) + 특정 팀·지점샘플 같은 특별 단가 (사용자 결정 2026-12-30).

- 줄 = presets 한 건. '모든 원단' 일반 단가는 지금처럼 presets.unit_price 에 둔다 (0 = 비어 있음).
- 원단·특별 단가 이름은 price_axes, 그 칸의 단가는 price_cells (special_id·fabric_id 0 = 일반·모든 원단).
- 원단은 작업일지 원단 칸에서, 특별 단가는 작업명·장부 복사본에서 '찾을 글자'로 알아본다 (그 거래처 작업에서만).
"""
import collections
import datetime as dt
import hashlib
import json
import re

CATEGORIES = ("인쇄", "재단", "유니폼", "부속", "기타")
KINDS = ("fabric", "special")
MAX_PRICE = 100000000


class GridError(Exception):
    """화면에 그대로 보여 줄 저장 오류."""


def squash(text):
    return re.sub(r"\s+", "", str(text or ""))


def split_keys(text):
    return [k for k in (squash(x) for x in str(text or "").split(",")) if k]


def find_axes(axes, text):
    """글자가 맞는 것들 (긴 글자로 찾은 것 먼저). 한 글자는 따로 떨어진 낱말일 때만: '나'는 '나 원정' O, '나무' X."""
    whole = squash(text)
    words = set(re.split(r"[^가-힣A-Za-z0-9]+", str(text or "")))
    found = []
    for i, a in enumerate(axes):
        size = max([len(k) for k in split_keys(a["keys"]) if (k in words if len(k) == 1 else k in whole)] or [0])
        if size:
            found.append((-size, i, a))
    return [a for _, _, a in sorted(found, key=lambda x: x[:2])]


# ---------- 읽기 ----------

class Book:
    """한 거래처의 단가표 (단가 고르기용)."""

    def __init__(self, presets, axes=(), cells=(), part_sets=(), tiers=()):
        self.presets = {p["id"]: p for p in presets}
        self.by_name = {}
        for p in presets:
            if p["category"] != "인쇄":
                self.by_name.setdefault(squash(p["name"]), p)
        self.fabrics = [a for a in axes if a["kind"] == "fabric"]
        self.specials = [a for a in axes if a["kind"] == "special"]
        self.cells = {(c["preset_id"], c["special_id"], c["fabric_id"]): c["price"] for c in cells}
        self.tiers = [dict(t) for t in tiers]
        self.parts = collections.defaultdict(list)
        for r in part_sets:
            self.parts[r["set_id"]].append((r["part_id"], r["qty"]))

    def _set_parts(self, p):
        """세트를 이루는 부위 [(단가 줄, 수량)]. 직접 정한 구성이 없으면 '반팔세트' = '반팔상의' + '하의'."""
        if self.parts.get(p["id"]):
            return [(self.presets[i], q) for i, q in self.parts[p["id"]] if i in self.presets]
        name = squash(p["name"])
        if p["category"] == "인쇄" or not name.endswith("세트"):
            return []
        two = [self.by_name.get(name[:-2] + "상의"), self.by_name.get("하의")]
        return [(x, 1) for x in two] if all(two) else []

    def price(self, p, specials=(), fabric=0):
        """단가 (없으면 None). 특별(그 원단 > 모든 원단) > 일반(그 원단) > 세트면 부위 합 > 일반(모든 원단)."""
        pid = p["id"]
        for s in specials:
            for f in ((fabric, 0) if fabric else (0,)):
                if (pid, s, f) in self.cells:
                    return self.cells[(pid, s, f)]
        if fabric and (pid, 0, fabric) in self.cells:
            return self.cells[(pid, 0, fabric)]
        base = p["unit_price"] or None
        parts = self._set_parts(p)
        if parts:
            explicit = bool(self.parts.get(pid))  # 구성을 정한 세트의 unit_price 는 늘 부위 합이라 '직접 적은 값'이 아님
            differs = any((x["id"], s, f) in self.cells for x, _ in parts for s, f in
                          [(0, fabric)] * bool(fabric) + ([(s, f) for s in specials for f in (fabric, 0)] if explicit else []))
            if base is None or differs:
                got = [(self.price(x, specials, fabric), q) for x, q in parts]
                if all(v is not None for v, _ in got):
                    return sum(v * q for v, q in got)
        return base

    def tier(self, qty, sample):
        """인쇄 수량에 맞는 추가 단가: 샘플비가 있으면 샘플 작업은 그것, 아니면 '이상~미만' 구간. 없으면 None."""
        if sample:
            for t in self.tiers:
                if t["kind"] == "sample":
                    return t
        for t in self.tiers:
            if t["kind"] == "range" and qty and t["lo"] <= qty and (t["hi"] is None or qty < t["hi"]):
                return t
        return None

    def tier_price(self, t, under, unit):
        """추가 단가의 일반/언더지 금액. 언더지를 비워 두면 기본 단가에서 언더지가 비싼 만큼 더한다."""
        if not under:
            return t["price"]
        if t["under"] is not None:
            return t["under"]
        if t["per"] == "job":
            return t["price"]
        base = {}
        for p in self.presets.values():
            if p["category"] == "인쇄" and p["unit"] == unit and p["unit_price"]:
                base.setdefault("언더" in p["name"], p["unit_price"])
        return t["price"] + (max(base[True] - base[False], 0) if len(base) == 2 else 0)

    def options(self, p):
        """이 품목에 등록해 둔 단가 전부 [(이름, 단가)]: 명세서 줄에서 골라 바꾸기용. 두 가지 이상일 때만 쓸모가 있다."""
        out = [("기본", self.price(p))]
        for s in [None] + self.specials:
            for f in [None] + self.fabrics:
                key = (p["id"], s["id"] if s else 0, f["id"] if f else 0)
                if key in self.cells:
                    out.append((" · ".join(a["name"] for a in (f, s) if a), self.cells[key]))
        if p["category"] == "인쇄":
            under = "언더" in p["name"]
            for t in self.tiers:
                name = "샘플비" if t["kind"] == "sample" else f"{t['lo']:g} 이상" + ("" if t["hi"] is None else f" {t['hi']:g} 미만")
                out.append((name + (" (한 건)" if t["per"] == "job" else ""), self.tier_price(t, under, p["unit"])))
        out = [(n, v) for n, v in out if v]
        return out if len({v for _, v in out}) > 1 else []

    def by_fabric(self, p):
        """이 품목의 일반 단가가 원단마다 다른지."""
        return any((p["id"], 0, f["id"]) in self.cells for f in self.fabrics)

    def context(self, work):
        """작업 1건에서 원단과 특별 단가를 알아본다."""
        fabrics = find_axes(self.fabrics, _get(work, "fabric"))
        specials = find_axes(self.specials, f"{_get(work, 'job_name')} {_get(work, 'ledger_name')}")
        return {"fabric_text": _get(work, "fabric"), "fabrics": fabrics, "specials": specials,
                "fabric": fabrics[0]["id"] if fabrics else 0, "special": [s["id"] for s in specials]}

    def pick(self, p, ctx):
        """(단가 또는 None, 확인할 것 목록)"""
        value = self.price(p, ctx["special"], ctx["fabric"])
        asks = []
        if self.fabrics and not ctx["fabrics"] and (self.by_fabric(p) or value is None):
            asks.append((f"원단 '{ctx['fabric_text']}'이(가) 단가표에 없습니다" if ctx["fabric_text"] else "작업일지에 원단이 비어 있습니다")
                        + ("" if value is None else ": 모든 원단 단가로 넣음"))
        elif value is None:
            asks.append("단가표 칸이 비어 있습니다")
        if len(ctx["fabrics"]) > 1 and self.by_fabric(p):
            asks.append("원단이 " + "·".join(a["name"] for a in ctx["fabrics"]) + " 여러 칸에 맞습니다")
        return value, asks

    @staticmethod
    def is_sample(work):
        return bool(_get(work, "sample") or re.search("샘플|셈플", squash(f"{_get(work, 'job_name')} {_get(work, 'ledger_name')}")))

    def sample_special(self, p, ctx, work):
        """그냥 '샘플'이라고만 적힌 작업인데 이 품목에 '지점샘플' 같은 샘플 단가가 따로 있으면 그 이름 (확인용)."""
        if not self.is_sample(work):
            return None
        for a in self.specials:
            if re.search("샘플|셈플", a["name"]) and a["id"] not in ctx["special"] \
                    and any(k[0] == p["id"] and k[1] == a["id"] for k in self.cells):
                return a["name"]
        return None


def _get(row, key):
    try:
        return row[key] or ""
    except (KeyError, IndexError):
        return ""


def load_book(db, client_id):
    mine = "(SELECT id FROM presets WHERE client_id = ?)"
    return Book(
        db.execute("SELECT * FROM presets WHERE client_id = ? ORDER BY sort_order, id", (client_id,)).fetchall(),
        db.execute("SELECT * FROM price_axes WHERE client_id = ? ORDER BY sort_order, id", (client_id,)).fetchall(),
        db.execute(f"SELECT * FROM price_cells WHERE preset_id IN {mine}", (client_id,)).fetchall(),
        db.execute(f"SELECT * FROM preset_parts WHERE set_id IN {mine} ORDER BY id", (client_id,)).fetchall(),
        db.execute("SELECT * FROM print_tiers WHERE client_id = ? ORDER BY kind != 'sample', lo, id", (client_id,)).fetchall())


def price_for_work(db, client_id, preset, work_id):
    """명세서에 손으로 품목을 더할 때: 그 작업의 원단·팀에 맞는 단가."""
    book = load_book(db, client_id)
    work = db.execute("SELECT * FROM work_logs WHERE id = ?", (work_id,)).fetchone() if work_id else None
    if preset["id"] not in book.presets:
        return preset["unit_price"]
    ctx = book.context(work) if work else {"special": [], "fabric": 0}
    return book.price(preset, ctx["special"], ctx["fabric"]) or 0


def variants(db, client_id):
    """판매 입력에서 고를 단가 목록: 기본 줄 + 원단·특별 단가 줄 ('반팔세트 · 싱글')."""
    book, out = load_book(db, client_id), []
    for p in book.presets.values():
        base = book.price(p)
        out.append({"name": p["name"], "unit": p["unit"], "unit_price": base or 0, "category": p["category"]})
        for s in [None] + book.specials:
            for f in [None] + book.fabrics:
                key = (p["id"], s["id"] if s else 0, f["id"] if f else 0)
                if key in book.cells:
                    label = " · ".join([p["name"]] + [a["name"] for a in (f, s) if a])
                    out.append({"name": label, "spec": p["name"], "unit": p["unit"], "unit_price": book.cells[key],
                                "category": p["category"]})
    return out


# ---------- 화면(시트) ----------

def state(db, client_id):
    """단가표 화면에 넘길 내용. 칸 이름 = '특별id|원단id'."""
    book = load_book(db, client_id)
    items = []
    for p in sorted(book.presets.values(), key=lambda p: CATEGORIES.index(p["category"]) if p["category"] in CATEGORIES else 9):
        cells = {f"{s}|{f}": v for (pid, s, f), v in book.cells.items() if pid == p["id"]}
        parts = [[i, q] for i, q in book.parts.get(p["id"], [])]
        if p["unit_price"] and not parts:
            cells["0|0"] = p["unit_price"]
        items.append({"id": p["id"], "category": p["category"], "name": p["name"], "unit": p["unit"], "p": cells, "parts": parts})
    axes = {k: [{"id": a["id"], "name": a["name"], "keys": a["keys"]} for a in rows]
            for k, rows in (("fabrics", book.fabrics), ("specials", book.specials))}
    tiers = [{k: t[k] for k in ("kind", "lo", "hi", "price", "under", "per")} for t in book.tiers]
    out = dict(axes, items=items, tiers=tiers)
    out["sig"] = hashlib.sha1(json.dumps(out, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return out


def save(db, client_id, data):
    """화면에서 보낸 단가표를 저장한다. 새 줄·칸의 id 는 음수로 온다."""
    if data.get("sig") != state(db, client_id)["sig"]:
        raise GridError("다른 창에서 이 거래처 단가가 바뀌었습니다. 화면을 새로 연 뒤 다시 고쳐 주세요.")
    ids = {"fabrics": {0: 0}, "specials": {0: 0}}
    for field, kind in (("fabrics", "fabric"), ("specials", "special")):
        have = {r["id"] for r in db.execute("SELECT id FROM price_axes WHERE client_id = ? AND kind = ?", (client_id, kind))}
        rows, names = data.get(field) or [], set()
        for a in rows:
            name = " ".join(str(a.get("name") or "").split())
            if not name or squash(name) in names:
                raise GridError(f"원단·특별 단가 이름이 비었거나 겹칩니다: '{name}'")
            names.add(squash(name))
        gone = have - {int(a["id"]) for a in rows}
        for aid in gone:
            db.execute("DELETE FROM price_axes WHERE id = ?", (aid,))
            db.execute(f"DELETE FROM price_cells WHERE {kind}_id = ?", (aid,))
        for n, a in enumerate(rows):
            aid, name = int(a["id"]), " ".join(str(a["name"]).split())
            keys = ", ".join(x.strip() for x in str(a.get("keys") or "").split(",") if x.strip())
            if aid in have:
                db.execute("UPDATE price_axes SET name = ?, keys = ?, sort_order = ? WHERE id = ?", (name, keys, n, aid))
                ids[field][aid] = aid
            else:
                ids[field][aid] = db.execute(
                    "INSERT INTO price_axes (client_id, kind, name, keys, sort_order) VALUES (?, ?, ?, ?, ?)",
                    (client_id, kind, name, keys, n)).lastrowid
    have = {r["id"] for r in db.execute("SELECT id FROM presets WHERE client_id = ?", (client_id,))}
    items = data.get("items") or []
    for pid in have - {int(i["id"]) for i in items}:
        db.execute("DELETE FROM presets WHERE id = ?", (pid,))
    seen = set()
    for n, i in enumerate(items):
        pid, name, unit = int(i["id"]), " ".join(str(i.get("name") or "").split()), str(i.get("unit") or "").strip()
        cat = i.get("category")
        if not name or not unit or cat not in CATEGORIES:
            raise GridError("품목 이름·단위·분류가 빈 줄이 있습니다.")
        if (cat, squash(name), unit) in seen and pid not in have:
            raise GridError(f"'{name}' 품목이 두 번 있습니다.")
        seen.add((cat, squash(name), unit))
        cells = {}
        for key, v in (i.get("p") or {}).items():
            s, f = (int(x) for x in key.split("|"))
            if s not in ids["specials"] or f not in ids["fabrics"] or v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v < MAX_PRICE:
                raise GridError(f"'{name}' 단가를 읽을 수 없습니다: {v}")
            cells[(ids["specials"][s], ids["fabrics"][f])] = int(round(v))
        base = cells.pop((0, 0), 0)
        if pid in have:
            db.execute("UPDATE presets SET category = ?, name = ?, unit = ?, unit_price = ?, sort_order = ? WHERE id = ?",
                       (cat, name, unit, base, n, pid))
            if base:  # 세트 단가를 직접 적으면 부위 합 대신 그 값을 쓴다
                db.execute("DELETE FROM preset_parts WHERE set_id = ?", (pid,))
        else:
            pid = db.execute("INSERT INTO presets (client_id, category, name, unit, unit_price, sort_order) "
                             "VALUES (?, ?, ?, ?, ?, ?)", (client_id, cat, name, unit, base, n)).lastrowid
        db.execute("DELETE FROM price_cells WHERE preset_id = ?", (pid,))
        db.executemany("INSERT INTO price_cells (preset_id, special_id, fabric_id, price) VALUES (?, ?, ?, ?)",
                       [(pid, s, f, v) for (s, f), v in cells.items()])
    _save_tiers(db, client_id, data.get("tiers") or [])
    from .presets import recompute_sets
    recompute_sets(db, client_id)


def _save_tiers(db, client_id, tiers):
    rows = []
    for t in tiers:
        kind, per = t.get("kind"), "job" if t.get("per") == "job" else ""
        lo, hi, price, under = (None if t.get(k) in (None, "") else float(t[k]) for k in ("lo", "hi", "price", "under"))
        lo = lo or 0
        if kind not in ("sample", "range") or price is None or not 0 <= price < MAX_PRICE or not 0 <= (under or 0) < MAX_PRICE:
            raise GridError("인쇄 추가 단가에 금액이 빈 줄이 있습니다.")
        if kind == "range" and (lo < 0 or (hi is not None and hi <= lo)):
            raise GridError(f"인쇄 구간을 확인해 주세요: {lo:g} 이상 {hi:g} 미만")
        if kind == "sample":
            lo, hi = 0, None
        rows.append((client_id, kind, lo, hi, int(round(price)), None if under is None else int(round(under)), per))
    if sum(1 for r in rows if r[1] == "sample") > 1:
        raise GridError("샘플비는 한 줄만 둘 수 있습니다.")
    ranges = sorted((r for r in rows if r[1] == "range"), key=lambda r: r[2])
    for a, b in zip(ranges, ranges[1:]):
        if a[3] is None or b[2] < a[3]:
            raise GridError(f"인쇄 구간이 겹칩니다: {b[2]:g}부터 시작하는 구간")
    db.execute("DELETE FROM print_tiers WHERE client_id = ?", (client_id,))
    db.executemany("INSERT INTO print_tiers (client_id, kind, lo, hi, price, under, per) VALUES (?, ?, ?, ?, ?, ?, ?)", rows)


def copy_grid(db, source_client_id, target_client_id, id_map):
    """프리셋 복사 때 원단·특별 단가도 함께. id_map = 새로 만든 품목만 {원래 id: 새 id}."""
    if source_client_id is None or not id_map:
        return
    axis = {0: 0}
    for a in db.execute("SELECT * FROM price_axes WHERE client_id = ? ORDER BY sort_order, id", (source_client_id,)).fetchall():
        same = db.execute("SELECT id FROM price_axes WHERE client_id = ? AND kind = ? AND name = ?",
                          (target_client_id, a["kind"], a["name"])).fetchone()
        axis[a["id"]] = same["id"] if same else db.execute(
            "INSERT INTO price_axes (client_id, kind, name, keys, sort_order) VALUES (?, ?, ?, ?, ?)",
            (target_client_id, a["kind"], a["name"], a["keys"], a["sort_order"])).lastrowid
    for old, new in id_map.items():
        for c in db.execute("SELECT * FROM price_cells WHERE preset_id = ?", (old,)).fetchall():
            db.execute("INSERT OR IGNORE INTO price_cells (preset_id, special_id, fabric_id, price) VALUES (?, ?, ?, ?)",
                       (new, axis[c["special_id"]], axis[c["fabric_id"]], c["price"]))


# ---------- 청구 내역으로 초안 만들기 ----------

_QTY_TAIL = re.compile(r"\s*\d+(?:\.\d+)?\s*(?:장|벌|개|야드|미터)?\s*$")


def _issued_lines(db, client_id):
    """이 거래처에 청구한 줄 [(날짜, 품명, 규격, 단위, 단가)]: 판매박사 판매 전표 + 확정 명세서."""
    rows = [tuple(r) for r in db.execute(
        "SELECT s.slip_date, l.item_name, l.spec, l.unit, l.unit_price FROM pb_lines l JOIN pb_slips s ON s.id = l.slip_id "
        "WHERE s.client_id = ? AND s.kind = '판매'", (client_id,))]
    rows += [tuple(r) for r in db.execute(
        "SELECT s.issue_date, l.item_name, l.spec, l.unit, l.unit_price FROM statement_lines l "
        "JOIN statements s ON s.id = l.statement_id WHERE s.client_id = ? AND s.status = '확정' "
        "AND COALESCE(l.ship_key, '') = ''", (client_id,))]
    return rows


def draft(db, client_id, fabrics, specials):
    """최근 1년 청구 내역에서 품목·칸마다 가장 많이 쓴 최근 단가를 고른다. 저장하지 않는다.

    fabrics·specials 는 화면에 지금 있는 칸 [{id, name, keys}] (아직 저장 안 한 것도 됨).
    돌려주는 값: {'items': [{name, unit, category, p: {칸: {v, n, last, others}}}], 'lines', 'once', 'from', 'to'}
    """
    rows = [r for r in _issued_lines(db, client_id) if r[0] and (r[4] or 0) > 0 and "택배" not in (r[1] or "")
            and (r[3] or "").strip() not in ("", "건")]
    if not rows:
        return {"items": [], "lines": 0, "once": 0, "from": "", "to": ""}
    last = max(r[0] for r in rows)
    since = (dt.date.fromisoformat(last[:10]) - dt.timedelta(days=365)).isoformat()
    rows = sorted(r for r in rows if r[0] >= since)
    has_print = any(r[3].strip() in ("야드", "미터") for r in rows)
    groups = {}
    for date, item, spec, unit, price in rows:
        unit, spec = unit.strip(), _QTY_TAIL.sub("", (spec or "").strip()).strip()
        if unit in ("야드", "미터"):
            if spec == "" or spec.startswith("인쇄"):
                spec, cat = ("인쇄(언더지)" if "언더" in spec else "인쇄"), "인쇄"
            else:
                cat = "기타"
        else:
            # 인쇄(야드)를 따로 청구하지 않는 거래처의 상의·하의 단가는 재단비가 아니라 완제품 값
            cat = "재단" if has_print else "유니폼"
            unit = "벌" if spec.endswith("세트") else ("장" if unit == "벌" else unit)  # '반팔상의 1벌'처럼 잘못 적은 단위
        if not spec:
            continue
        f, s = find_axes(fabrics, item), find_axes(specials, item)
        g = groups.setdefault((cat, squash(spec), unit), {"names": collections.Counter(), "cells": {}, "n": 0})
        g["names"][spec] += 1
        g["n"] += 1
        g["cells"].setdefault(f"{s[0]['id'] if s else 0}|{f[0]['id'] if f else 0}", []).append((date, int(round(price))))
    items, once = [], 0
    for (cat, _, unit), g in groups.items():
        if g["n"] < 2:
            once += 1  # 한 번만 쓴 품목은 오타·일회성일 때가 많아 넣지 않는다
            continue
        cells = {}
        for key, vals in g["cells"].items():
            recent = [v for _, v in vals[-10:]]
            count = collections.Counter(recent)
            best = max(count, key=lambda v: (count[v], max(i for i, x in enumerate(recent) if x == v)))
            others = [[v, n] for v, n in count.most_common() if v != best]
            cells[key] = {"v": best, "n": len(vals), "last": vals[-1][0], "others": others,
                          "check": count[best] * 10 < len(recent) * 7}
        base = cells.get("0|0")
        for key in list(cells):  # 일반 단가와 같은 특별 단가 칸은 비워 둔다
            s, f = key.split("|")
            same = cells.get(f"0|{f}") or base
            if s != "0" and same and same["v"] == cells[key]["v"]:
                del cells[key]
        items.append({"name": g["names"].most_common(1)[0][0], "unit": unit, "category": cat, "n": g["n"], "p": cells})
    items.sort(key=lambda i: (CATEGORIES.index(i["category"]), -i["n"]))
    return {"items": items, "lines": len(rows), "once": once, "from": rows[0][0], "to": last}


def used_fabrics(db, client_id):
    """이 거래처 작업일지에 쓴 원단 이름 (많이 쓴 순)."""
    return [dict(name=r[0], n=r[1]) for r in db.execute(
        "SELECT fabric, COUNT(*) FROM work_logs WHERE client_id = ? AND COALESCE(fabric, '') != '' "
        "GROUP BY fabric ORDER BY COUNT(*) DESC, fabric LIMIT 20", (client_id,))]
