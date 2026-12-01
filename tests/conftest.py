import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

os.environ["SEEDTRIAL_DB"] = str(ROOT / "data" / "test_seedtrial.db")
os.environ["SEEDTRIAL_STATIC"] = str(ROOT / "frontend")

INCIDENT_FIXTURE = ROOT / "fixtures" / "st_f01_incident_unsealed_formal.json"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    monkeypatch.setenv("SEEDTRIAL_DB", str(db))
    import db as dbmod
    import app as appmod

    dbmod.DB_PATH = db
    dbmod.init_db(force=True)
    with TestClient(appmod.app) as c:
        yield c


@pytest.fixture()
def token(client):
    r = client.post("/api/auth/login", json={"username": "dispatcher", "password": "seedtrial"})
    assert r.status_code == 200
    return r.json()["token"]


@pytest.fixture()
def auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def incident(client):
    """夹具「DUS未封存却落正式证CERT-试A」：把事故现场种进测试库。

    DUS 审查停在 reviewing（封存戳为空），证书册却已落正式证号 CERT-试A。
    """
    import json
    import sqlite3

    import db as dbmod

    spec = json.loads(INCIDENT_FIXTURE.read_text(encoding="utf-8"))
    conn = sqlite3.connect(dbmod.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        season = conn.execute(
            "SELECT id FROM trial_seasons WHERE code=?", (spec["season_code"],)
        ).fetchone()
        variety = conn.execute(
            "SELECT id FROM varieties WHERE code=?", (spec["variety_code"],)
        ).fetchone()
        d = spec["dus"]
        detail = json.dumps(
            {
                "pillars": {
                    "specificity": d["specificity"],
                    "uniformity": d["uniformity"],
                    "stability": d["stability"],
                },
                "notes": d["notes"],
            },
            ensure_ascii=False,
        )
        cur = conn.execute(
            """INSERT INTO dus_reviews(season_id,variety_id,specificity,uniformity,stability,
               status,sealed_at,sealed_by,detail_json,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                season["id"],
                variety["id"],
                d["specificity"],
                d["uniformity"],
                d["stability"],
                d["status"],
                d["sealed_at"],
                d["sealed_by"],
                detail,
                dbmod.now_iso(),
            ),
        )
        dus_id = cur.lastrowid
        fc = spec["formal_cert"]
        cur = conn.execute(
            """INSERT INTO certificates(season_id,variety_id,dus_id,cert_no,cert_kind,
               conclusion,created_at,created_by) VALUES (?,?,?,?,?,?,?,?)""",
            (
                season["id"],
                variety["id"],
                dus_id,
                fc["cert_no"],
                fc["cert_kind"],
                fc["conclusion"],
                dbmod.now_iso(),
                fc["created_by"],
            ),
        )
        conn.commit()
        return {
            "season_id": season["id"],
            "variety_id": variety["id"],
            "dus_id": dus_id,
            "cert_id": cur.lastrowid,
            "cert_no": fc["cert_no"],
            "spec": spec,
        }
    finally:
        conn.close()
