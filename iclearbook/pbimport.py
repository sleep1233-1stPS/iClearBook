"""판매박사(판매박사Ace) 백업 파일(.FDB, Firebird 2.5) 가져오기.

- 읽기(read_fdb): Firebird 임베디드 리더로 백업 파일을 열어 거래처·판매/수금 전표·품목을 꺼낸다.
  윈도우에서는 처음 한 번 Firebird 2.5 임베디드(무료, 약 5MB)를 data/firebird 에 내려받는다.
- 넣기(import_data): 판매박사에서 온 전표는 pb_slips/pb_lines 에 통째로 다시 넣는다(다시 불러와도 두 번 들어가지 않음).
  거래처는 판매박사 번호(pb_id) 또는 같은 상호로 연결하고, iClearBook 쪽에 비어 있는 칸만 채운다.
- 원장은 '판매박사 기준일'까지는 판매박사 전표, 그 다음 날부터는 iClearBook 자료를 쓴다(ledger.py).
"""
import datetime as dt
import io
import os
import re
import shutil
import struct
import tempfile
import urllib.request
import zipfile

FB_URL = {
    64: "https://github.com/FirebirdSQL/firebird/releases/download/R2_5_9/Firebird-2.5.9.27139-0_x64_embed.zip",
    32: "https://github.com/FirebirdSQL/firebird/releases/download/R2_5_9/Firebird-2.5.9.27139-0_Win32_embed.zip",
}
SALE, RECEIPT, BUY, PAY = "판 매", "수 금", "구 매", "지 불"
KINDS = {SALE: "판매", RECEIPT: "수금", BUY: "구매", PAY: "지불"}
METHODS = {"통장": "통장", "현금": "현금", "카드": "카드", "어음": "어음", "DC": "할인", "D.C": "할인"}


class PBError(Exception):
    pass


# ---------- 읽기 ----------

def fb_dir(data_dir):
    return os.path.join(data_dir, "firebird")


def ensure_reader(data_dir):
    """Firebird 임베디드 라이브러리 경로. 없으면(윈도우) 내려받는다."""
    env = os.environ.get("ICB_FBCLIENT")
    if env:
        return env
    if os.name != "nt":
        raise PBError("이 PC에서는 판매박사 파일을 읽을 수 없습니다 (윈도우 전용). ICB_FBCLIENT 를 지정하세요.")
    folder = fb_dir(data_dir)
    dll = os.path.join(folder, "fbembed.dll")
    if os.path.exists(dll):
        return dll
    bits = struct.calcsize("P") * 8
    try:
        with urllib.request.urlopen(FB_URL[bits], timeout=60) as res:
            blob = res.read()
        os.makedirs(folder, exist_ok=True)
        zipfile.ZipFile(io.BytesIO(blob)).extractall(folder)
    except Exception as exc:  # 인터넷 문제 등
        raise PBError(f"판매박사 파일을 읽는 프로그램(Firebird 2.5)을 내려받지 못했습니다: {exc}") from exc
    return dll


def _text(v):
    if v is None:
        return ""
    if isinstance(v, bytes):
        v = v.decode("latin-1")
    return v.encode("latin-1", "replace").decode("cp949", "replace").replace("\x00", "").strip()


def _num(v):
    return float(v or 0)


def _date(v):
    if isinstance(v, (dt.datetime, dt.date)):
        return v.strftime("%Y-%m-%d")
    return ""


def read_fdb(path, data_dir):
    """백업 파일을 읽어 {'clients', 'slips', 'lines', 'last_date'} 를 돌려준다."""
    lib = ensure_reader(data_dir)
    try:
        import fdb
    except ImportError as exc:
        raise PBError("fdb 패키지가 없습니다. run.bat 을 다시 실행해 주세요.") from exc
    if not os.environ.get("ICB_FBCLIENT"):
        os.environ["FIREBIRD"] = os.path.dirname(lib)  # 판매박사가 깔아 둔 다른 Firebird 와 섞이지 않게
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(os.path.dirname(lib))
    tmpdir = tempfile.mkdtemp(prefix="icb_pb_")
    work = os.path.join(tmpdir, "pb.fdb")
    try:
        shutil.copyfile(path, work)  # 원본은 건드리지 않는다
        try:
            fdb.load_api(lib)
        except Exception:
            pass  # 이미 불러온 경우
        try:
            con = fdb.connect(dsn=work, user="SYSDBA", password="masterkey", charset="ISO8859_1")
        except Exception as exc:
            raise PBError(f"판매박사 백업 파일을 열 수 없습니다: {exc}") from exc
        try:
            return _read(con)
        finally:
            con.close()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _rows(con, sql, args=()):
    cur = con.cursor()
    cur.execute(sql, args)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _enc(s):
    return s.encode("cp949").decode("latin-1")


def _read(con):
    tables = {r["N"].strip() for r in _rows(con, "SELECT RDB$RELATION_NAME AS N FROM RDB$RELATIONS")}
    if not {"GOGAEK", "PANMAETOP", "PANMAE"} <= tables:
        raise PBError("판매박사 백업 파일이 아닙니다 (거래처·전표 표가 없음).")
    clients = []
    for r in _rows(con, "SELECT * FROM GOGAEK"):
        addr = " ".join(x for x in (_text(r["ADDR1"]), _text(r["ADDR2"])) if x)
        clients.append({
            "pb_id": int(r["GOGAEKCOUNT"]), "name": _text(r["GOGAEKNAME"]), "biz_no": _text(r["SAUPNO"]),
            "ceo": _text(r["SAUPNAME"]), "biz_type": _text(r["UPTAE"]), "biz_item": _text(r["JONGMUK"]),
            "phone": _text(r["TEL1"]), "mobile": _text(r["HANDPHON"]), "fax": _text(r["FAX"]),
            "email": _text(r["NAME2"]), "address": addr, "contact": _text(r["DAMDANGNAME"]),
            "memo": _text(r["MEMOTOP"]).replace("\r\n", "\n").strip(), "created": _date(r["GOGAEKDATE"]),
        })
    slips = []
    for r in _rows(con, "SELECT * FROM PANMAETOP WHERE JUNPU_GUBUN IN (?, ?, ?, ?)",
                   tuple(_enc(k) for k in KINDS)):
        kind = KINDS[_text(r["JUNPU_GUBUN"])]
        pay, misu = _num(r["PANMAEPAY"]), _num(r["MISUPAY"])
        title = _text(r["PANMAENAME"]).lstrip("▒")
        method = ""
        m = re.search(r"(?:수금|지불)_([^(（]+)", title)
        if m:
            method = METHODS.get(m.group(1).strip(), m.group(1).strip())
        if kind in ("판매", "수금"):
            sale, receipt, buy, paid = pay, round(pay - misu, 2), 0, 0  # 판매박사 미수 증감(MISUPAY) = 판매 - 수금
        else:
            sale, receipt, buy, paid = 0, 0, pay, round(misu + pay, 2)  # 미수 증감 = 지불 - 구매
        if kind == "수금":
            title = f"{method} 수금" if method else "수금"
        elif kind == "지불" and m:
            title = f"{method} 지불"
        slips.append({
            "pb_id": int(r["JAEPUMPANMAETOPCOUNT"]), "client_pb_id": int(r["GOGAEKCOUNT"] or 0),
            "client_name": _text(r["GOGAEK_NAME"]), "date": _date(r["PANMAEDATE"]), "kind": kind,
            "title": title, "sale": sale, "receipt": receipt, "buy": buy, "paid": paid,
            "supply": _num(r["TOPGITAN2"]), "vat": _num(r["TOPGITAN1"]), "vat_mode": _text(r["TOPGITAS3"]),
            "method": method, "tax_serial": _text(r["TOP_SG_SERIALNUM"]), "memo": _text(r["SUB_MEMO"]),
            "tax_mark": _text(r["JAE_VAT_SS"]),
            # DC(할인): 판매박사는 수금·지불 금액(IBGUMPAY)에 DC를 포함해 잔액을 줄인다. 따로 보여 주려고 보관
            "dc": _num(r["DCPAY"]) if kind in ("수금", "지불") and _num(r["DCPAY"]) > 0 else 0,
        })
    ids = {s["pb_id"] for s in slips if s["kind"] in ("판매", "구매")}
    lines = []
    for r in _rows(con, "SELECT JAEPUMPANMAECOUNT, JAEPUMPANMAETOPCOUNT, PANMAE_NO, JAEPUMNAME, GUGAEK, SURANG, "
                        "DANWI, DANGA, PANMAEPAY, VAT_PAT, SAEBU_BIGO FROM PANMAE"):
        sid = int(r["JAEPUMPANMAETOPCOUNT"] or 0)
        if sid not in ids:
            continue
        lines.append({
            "pb_id": int(r["JAEPUMPANMAECOUNT"]), "slip_pb_id": sid, "no": int(r["PANMAE_NO"] or 0),
            "item_name": _text(r["JAEPUMNAME"]), "spec": _text(r["GUGAEK"]), "qty": _num(r["SURANG"]),
            "unit": _text(r["DANWI"]), "unit_price": _num(r["DANGA"]), "amount": _num(r["PANMAEPAY"]),
            "vat": _num(r["VAT_PAT"]), "note": _text(r["SAEBU_BIGO"]),
        })
    last = max((s["date"] for s in slips if s["date"]), default="")
    return {"clients": clients, "slips": slips, "lines": lines, "last_date": last}


# ---------- 넣기 ----------

CLIENT_COPY = ["biz_no", "ceo", "biz_type", "biz_item", "phone", "mobile", "fax", "email", "address", "contact", "memo"]


def _norm(name):
    n = re.sub(r"\(주\)|㈜|주식회사|\s", "", name or "")
    return n.lower()


def import_data(db, data, cutoff=None, source_name=""):
    """읽은 판매박사 자료를 넣는다. 돌려주는 값: 건수 요약."""
    by_pb = {r["pb_id"]: r["id"] for r in db.execute("SELECT id, pb_id FROM clients WHERE pb_id IS NOT NULL")}
    by_name = {}
    for r in db.execute("SELECT id, name FROM clients WHERE pb_id IS NULL"):
        by_name.setdefault(_norm(r["name"]), r["id"])
    names = {r["name"] for r in db.execute("SELECT name FROM clients")}
    new_clients = linked = 0
    cmap = {}
    for c in data["clients"]:
        if not c["name"]:
            continue
        cid = by_pb.get(c["pb_id"])
        if cid is None:
            cid = by_name.pop(_norm(c["name"]), None)
            if cid is not None:
                db.execute("UPDATE clients SET pb_id = ? WHERE id = ?", (c["pb_id"], cid))
                linked += 1
        if cid is None:
            name = c["name"]
            n = 2
            while name in names:
                name = f"{c['name']} ({n})"
                n += 1
            names.add(name)
            cid = db.execute(
                f"INSERT INTO clients (name, pb_id, created_at, {', '.join(CLIENT_COPY)}) "
                f"VALUES (?, ?, ?, {', '.join('?' * len(CLIENT_COPY))})",
                [name, c["pb_id"], (c["created"] or dt.date.today().isoformat()) + " 00:00:00"]
                + [c[k] for k in CLIENT_COPY],
            ).lastrowid
            new_clients += 1
        else:  # iClearBook 에 비어 있는 칸만 채운다
            for k in CLIENT_COPY:
                if c[k]:
                    db.execute(f"UPDATE clients SET {k} = ? WHERE id = ? AND COALESCE({k}, '') = ''", (c[k], cid))
        cmap[c["pb_id"]] = cid

    db.execute("DELETE FROM pb_lines")
    db.execute("DELETE FROM pb_slips")
    skipped = 0
    for s in data["slips"]:
        cid = cmap.get(s["client_pb_id"])
        if cid is None or not s["date"]:
            skipped += 1
            continue
        db.execute(
            "INSERT INTO pb_slips (id, client_id, slip_date, kind, title, sale, receipt, buy, paid, supply, vat, "
            "vat_mode, method, tax_serial, memo, tax_mark, dc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (s["pb_id"], cid, s["date"], s["kind"], s["title"], s["sale"], s["receipt"], s.get("buy", 0),
             s.get("paid", 0), s["supply"], s["vat"], s["vat_mode"], s["method"], s["tax_serial"], s["memo"],
             s.get("tax_mark", ""), s.get("dc", 0)),
        )
    db.executemany(
        "INSERT INTO pb_lines (id, slip_id, no, item_name, spec, qty, unit, unit_price, amount, vat, note) "
        "SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM pb_slips WHERE id = ?)",
        [(l["pb_id"], l["slip_pb_id"], l["no"], l["item_name"], l["spec"], l["qty"], l["unit"], l["unit_price"],
          l["amount"], l["vat"], l["note"], l["slip_pb_id"]) for l in data["lines"]],
    )
    edited = apply_edits(db)
    cutoff = cutoff or data["last_date"]
    from .db import save_settings
    save_settings(db, {"pb_cutoff": cutoff, "pb_last_date": data["last_date"], "pb_source": source_name,
                       "pb_imported_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M")})
    db.commit()
    count = lambda k: sum(1 for s in data["slips"] if s["kind"] == k)  # noqa: E731
    return {"clients": len(data["clients"]), "new_clients": new_clients, "linked": linked,
            "sales": count("판매"), "receipts": count("수금"), "buys": count("구매"), "pays": count("지불"), "lines": len(data["lines"]),
            "skipped": skipped, "cutoff": cutoff, "last_date": data["last_date"], "edited": edited}


# ---------- iClearBook에서 판매박사 전표 고치기 ----------
SLIP_EDIT_COLS = ("slip_date", "title", "sale", "receipt", "buy", "paid", "supply", "vat", "vat_mode", "method", "tax_mark")
PB_VAT = {"": "부가세처리", "없음": "부가세없음", "포함": "상품에세액"}       # iClearBook → 판매박사 표기
OUR_VAT = {"부가세처리": "", "부가세없음": "없음", "상품에세액": "포함"}     # 판매박사 → iClearBook 표기


def editable_line(r):
    """판매박사 품목 줄 → 입력 창 줄. 옛 자료는 수량·단가 없이 금액만 있거나, 금액 0원(청구 안 함) 줄이 있어 판매박사 금액이 그대로 나오게 맞춘다."""
    l = {k: r[k] for k in ("item_name", "spec", "unit", "qty", "unit_price")}
    qty, price, amount = l["qty"] or 0, l["unit_price"] or 0, r["amount"] or 0
    if abs(qty * price - amount) > 0.5:  # 판매박사 줄 금액이 기준 (0원 줄은 단가 0으로)
        if not amount:
            l["unit_price"] = 0
        elif qty:
            l["unit_price"] = round(amount / qty, 2)
        else:
            l["qty"], l["unit_price"] = 1, amount
    return l


def _write(db, pb_id, slip=None, lines=None, deleted=False):
    if deleted:
        db.execute("DELETE FROM pb_lines WHERE slip_id = ?", (pb_id,))
        db.execute("DELETE FROM pb_slips WHERE id = ?", (pb_id,))
        return
    if slip:
        cols = [c for c in SLIP_EDIT_COLS if c in slip]
        if cols:
            db.execute(f"UPDATE pb_slips SET {', '.join(c + ' = ?' for c in cols)} WHERE id = ?",
                       [slip[c] for c in cols] + [pb_id])
    if lines is not None:
        db.execute("DELETE FROM pb_lines WHERE slip_id = ?", (pb_id,))
        for i, l in enumerate(lines, 1):
            db.execute("INSERT INTO pb_lines (slip_id, no, item_name, spec, qty, unit, unit_price, amount, vat, note) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, '')",
                       (pb_id, i, l["item_name"], l["spec"], l["qty"], l["unit"], l["unit_price"],
                        round(l["qty"] * l["unit_price"])))


def save_edit(db, pb_id, slip=None, lines=None, deleted=False):
    """판매박사 전표를 고치고(또는 지우고), 다시 가져올 때 다시 덮어쓸 수 있게 기록한다."""
    import json
    old = db.execute("SELECT data FROM pb_edits WHERE pb_id = ?", (pb_id,)).fetchone()
    data = json.loads(old["data"]) if old else {"slip": {}, "lines": None, "deleted": False}
    if deleted:
        data["deleted"] = True
    if slip:
        data["slip"].update(slip)
    if lines is not None:
        data["lines"] = lines
    db.execute("INSERT OR REPLACE INTO pb_edits (pb_id, data, edited_at) VALUES (?, ?, datetime('now', 'localtime'))",
               (pb_id, json.dumps(data, ensure_ascii=False)))
    _write(db, pb_id, slip, lines, deleted)


def apply_edits(db):
    """다시 가져온 뒤 iClearBook에서 고친 내용을 다시 적용한다. 판매박사에서 없어진 전표는 건너뛴다."""
    import json
    n = 0
    for r in db.execute("SELECT pb_id, data FROM pb_edits").fetchall():
        if not db.execute("SELECT 1 FROM pb_slips WHERE id = ?", (r["pb_id"],)).fetchone():
            continue
        d = json.loads(r["data"])
        _write(db, r["pb_id"], d.get("slip"), d.get("lines"), d.get("deleted"))
        n += 1
    return n
