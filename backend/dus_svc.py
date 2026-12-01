"""DUS 审查与封存。账实落库与证书服务联改：被正式证引用即锁口。"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from auth import AuthHeader, require_dispatcher, require_user
from db import connect, immediate_txn, now_iso, write_audit, write_history, write_refusal_trace
from models import DUS_PILLARS, score_ok
from i18n_labels import decorate_dus_item
from season_rules import assert_ready_for_dus_seal

router = APIRouter(tags=["dus"])


class DusIn(BaseModel):
    season_id: int
    variety_id: int
    specificity: float = Field(ge=0, le=1)
    uniformity: float = Field(ge=0, le=1)
    stability: float = Field(ge=0, le=1)
    notes: str = ""


@router.get("/api/dus")
def list_dus(authorization: AuthHeader, season_id: int | None = None):
    """DUS 册同窗对照：每行带出已落正式证号，封存戳与证号分册对读。"""
    require_user(authorization)
    select = """SELECT d.*, v.code AS variety_code, v.name AS variety_name, ts.code AS season_code,
               (SELECT GROUP_CONCAT(c.cert_no) FROM certificates c
                WHERE c.dus_id=d.id AND c.cert_kind='formal') AS formal_cert_nos
               FROM dus_reviews d
               JOIN varieties v ON v.id=d.variety_id
               JOIN trial_seasons ts ON ts.id=d.season_id"""
    with connect() as conn:
        if season_id:
            rows = conn.execute(
                select + " WHERE d.season_id=? ORDER BY d.id DESC",
                (season_id,),
            ).fetchall()
        else:
            rows = conn.execute(select + " ORDER BY d.id DESC LIMIT 200").fetchall()
    return {"items": [decorate_dus_item(dict(r)) for r in rows]}


@router.post("/api/dus/reviews")
def upsert_review(body: DusIn, authorization: AuthHeader):
    """审查改分：同事务核验封存态与正式证引用；被正式证引用即锁口拒写。"""
    user = require_dispatcher(authorization)
    detail = {
        "pillars": {
            "specificity": body.specificity,
            "uniformity": body.uniformity,
            "stability": body.stability,
        },
        "pass_flags": {p: score_ok(p, getattr(body, p)) for p in DUS_PILLARS},
        "notes": body.notes,
    }
    status = "reviewing"
    if all(detail["pass_flags"].values()):
        status = "reviewing"
    else:
        status = "rejected"
    try:
        with immediate_txn() as conn:
            exists = conn.execute(
                "SELECT id, status FROM dus_reviews WHERE season_id=? AND variety_id=?",
                (body.season_id, body.variety_id),
            ).fetchone()
            if exists and exists["status"] == "sealed":
                raise _DusRefusal(
                    "DUS改口拒写",
                    f"dus:{exists['id']}",
                    {"reason": "已封存"},
                    "DUS 已封存，禁止改口",
                )
            if exists:
                refs = conn.execute(
                    """SELECT GROUP_CONCAT(cert_no) nos FROM certificates
                       WHERE dus_id=? AND cert_kind='formal'""",
                    (exists["id"],),
                ).fetchone()["nos"]
                if refs:
                    raise _DusRefusal(
                        "DUS改口拒写",
                        f"dus:{exists['id']}",
                        {"formal_cert_nos": refs},
                        "正式审定证已引用该 DUS，禁止改口",
                    )
            payload = json.dumps(detail, ensure_ascii=False)
            if exists:
                conn.execute(
                    """UPDATE dus_reviews SET specificity=?, uniformity=?, stability=?, status=?,
                       detail_json=?, sealed_at=NULL, sealed_by=NULL WHERE id=?""",
                    (body.specificity, body.uniformity, body.stability, status, payload, exists["id"]),
                )
                rid = exists["id"]
            else:
                cur = conn.execute(
                    """INSERT INTO dus_reviews(season_id,variety_id,specificity,uniformity,stability,
                       status,detail_json,created_at) VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        body.season_id,
                        body.variety_id,
                        body.specificity,
                        body.uniformity,
                        body.stability,
                        status,
                        payload,
                        now_iso(),
                    ),
                )
                rid = cur.lastrowid
            write_audit(conn, user, "DUS审查", f"dus:{rid}", detail["pass_flags"])
    except _DusRefusal as r:
        write_refusal_trace(user, r.action, r.target, r.payload)
        raise HTTPException(409, r.detail) from r
    return {"id": rid, "status": status, "detail": detail}


@router.post("/api/dus/{dus_id}/seal")
def seal_dus(dus_id: int, authorization: AuthHeader):
    """封存：核验、落戳、历史、审计捆进同一事务。"""
    user = require_dispatcher(authorization)
    with immediate_txn() as conn:
        row = conn.execute("SELECT * FROM dus_reviews WHERE id=?", (dus_id,)).fetchone()
        if not row:
            raise HTTPException(404, "DUS 审查不存在")
        if row["status"] == "sealed":
            raise HTTPException(409, "DUS 已封存")
        if row["status"] == "rejected":
            raise HTTPException(409, "未通过审查不可封存")
        for p in DUS_PILLARS:
            if not score_ok(p, float(row[p])):
                raise HTTPException(409, f"DUS 柱 {p} 未达标")
        n = conn.execute(
            """SELECT COUNT(*) c FROM phenotype_records pr
               JOIN field_plots fp ON fp.id=pr.plot_id
               JOIN trial_entries te ON te.id=fp.entry_id
               WHERE fp.season_id=? AND te.variety_id=?""",
            (row["season_id"], row["variety_id"]),
        ).fetchone()["c"]
        kinds = conn.execute(
            """SELECT COUNT(DISTINCT pr.trait_code) c FROM phenotype_records pr
               JOIN field_plots fp ON fp.id=pr.plot_id
               JOIN trial_entries te ON te.id=fp.entry_id
               WHERE fp.season_id=? AND te.variety_id=?""",
            (row["season_id"], row["variety_id"]),
        ).fetchone()["c"]
        reps = conn.execute(
            """SELECT COUNT(DISTINCT fp.replicate_no) c FROM field_plots fp
               JOIN trial_entries te ON te.id=fp.entry_id
               WHERE fp.season_id=? AND te.variety_id=?""",
            (row["season_id"], row["variety_id"]),
        ).fetchone()["c"]
        assert_ready_for_dus_seal(n, kinds, reps)
        conn.execute(
            """UPDATE dus_reviews SET status='sealed', sealed_at=?, sealed_by=? WHERE id=?""",
            (now_iso(), user, dus_id),
        )
        write_history(conn, "dus_reviews", dus_id, "status", row["status"], "sealed", user)
        write_audit(conn, user, "封存DUS", f"dus:{dus_id}", {})
    return {"id": dus_id, "status": "sealed"}


class _DusRefusal(Exception):
    """DUS 拒写信号：业务事务整笔回滚后，由端点另起短事务落拒写痕。"""

    def __init__(self, action: str, target: str, payload: dict, detail: str):
        super().__init__(detail)
        self.action = action
        self.target = target
        self.payload = payload
        self.detail = detail
