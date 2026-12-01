#!/usr/bin/env python3
"""st_f01 事故复现播种：夹具「DUS未封存却落正式证CERT-试A」落现网库。

只插不删、幂等：CERT-试A 已存在则跳过。签入与库卷维持现网，不改用户与库位。
用法: python3 scripts/plant_st_f01_incident.py [db_path]
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "st_f01_incident_unsealed_formal.json"
DB = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
    os.environ.get("SEEDTRIAL_DB", str(ROOT / "data" / "seedtrial.db"))
)


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def main() -> int:
    spec = json.loads(FIXTURE.read_text(encoding="utf-8"))
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    try:
        dup = conn.execute(
            "SELECT id FROM certificates WHERE cert_no=?", (spec["formal_cert"]["cert_no"],)
        ).fetchone()
        if dup:
            print(f"已存在 {spec['formal_cert']['cert_no']} (id={dup['id']})，幂等跳过")
            return 0
        season = conn.execute(
            "SELECT id FROM trial_seasons WHERE code=?", (spec["season_code"],)
        ).fetchone()
        variety = conn.execute(
            "SELECT id FROM varieties WHERE code=?", (spec["variety_code"],)
        ).fetchone()
        if not season or not variety:
            print("试验季或品种未播种，先 init_db", file=sys.stderr)
            return 1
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
                now_iso(),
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
                now_iso(),
                fc["created_by"],
            ),
        )
        conn.execute(
            """INSERT INTO audit_logs(actor,action,target,detail_json,created_at)
               VALUES (?,?,?,?,?)""",
            (
                "legacy_op",
                "事故复现",
                fc["cert_no"],
                json.dumps({"fixture": spec["title"], "dus_id": dus_id}, ensure_ascii=False),
                now_iso(),
            ),
        )
        conn.commit()
        print(
            f"事故已复现: dus:{dus_id} 审查中未封存 + 正式证 {fc['cert_no']} (id={cur.lastrowid}) 已落库 {DB}"
        )
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
