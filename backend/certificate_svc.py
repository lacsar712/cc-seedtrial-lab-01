"""审定证书：甲路径同事务直发（封存校验+互斥占位+正式证插入捆同一事务）。

取舍已定：乙路径（影子草案/升正）锁死，端点拒写留痕。
未封存 DUS 时整笔事务失败，正式证表一行都不增；拒写痕迹入审计可复核。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from auth import AuthHeader, require_dispatcher, require_user
from db import connect, immediate_txn, now_iso, sealed_dus_for_variety, write_audit, write_refusal_trace
from i18n_labels import decorate_cert_item
from policies import cert_lock_key

router = APIRouter(tags=["certificate"])

LOCKED_SIDE_PATH = "审定班已锁死甲路径（同事务直发），影子草案旁路关闭"


class FormalCertIn(BaseModel):
    season_id: int
    variety_id: int
    conclusion: str = Field(min_length=2, max_length=200)


class DraftCertIn(BaseModel):
    season_id: int
    variety_id: int
    conclusion: str = Field(min_length=2, max_length=200)


class PromoteIn(BaseModel):
    season_id: int
    variety_id: int


def _next_cert_no(conn, season_id: int) -> str:
    n = conn.execute(
        "SELECT COUNT(*) c FROM certificates WHERE season_id=? AND cert_kind='formal'",
        (season_id,),
    ).fetchone()["c"]
    return f"CERT-{season_id}-{n + 1:04d}"


_CERT_SELECT = """SELECT c.*, d.status AS dus_status, d.sealed_at AS dus_sealed_at,
       d.sealed_by AS dus_sealed_by,
       v.code AS variety_code, v.name AS variety_name, ts.code AS season_code
       FROM certificates c
       LEFT JOIN dus_reviews d ON d.id=c.dus_id
       JOIN varieties v ON v.id=c.variety_id
       JOIN trial_seasons ts ON ts.id=c.season_id"""


@router.get("/api/certificates")
def list_certs(authorization: AuthHeader, season_id: int | None = None):
    """证书册跨表联查：正式区账实带出 DUS 封存戳，同窗对照显错位。"""
    require_user(authorization)
    with connect() as conn:
        if season_id:
            rows = conn.execute(
                _CERT_SELECT + " WHERE c.season_id=? ORDER BY c.id DESC",
                (season_id,),
            ).fetchall()
        else:
            rows = conn.execute(_CERT_SELECT + " ORDER BY c.id DESC LIMIT 200").fetchall()
    return {"items": [decorate_cert_item(dict(r)) for r in rows]}


@router.post("/api/certificates/draft")
def draft_cert(body: DraftCertIn, authorization: AuthHeader):
    """乙路径已锁死：只留拒写痕，不再落影子草案。"""
    user = require_dispatcher(authorization)
    write_refusal_trace(
        user, "旁路锁死", f"cert:draft:{body.season_id}:{body.variety_id}", {"path": "乙"}
    )
    raise HTTPException(409, LOCKED_SIDE_PATH)


@router.post("/api/certificates/promote")
def promote_draft(body: PromoteIn, authorization: AuthHeader):
    """乙路径已锁死：升正旁路关闭，只留拒写痕。"""
    user = require_dispatcher(authorization)
    write_refusal_trace(
        user, "旁路锁死", f"cert:promote:{body.season_id}:{body.variety_id}", {"path": "乙"}
    )
    raise HTTPException(409, LOCKED_SIDE_PATH)


@router.post("/api/certificates/post_formal")
def post_formal(body: FormalCertIn, authorization: AuthHeader):
    """甲路径正式发证：互斥占位、封存校验、正式证插入捆进同一事务。

    不齐套（锁被他人持有 / 已落正式证 / DUS 未封存）则整笔事务失败，
    正式证表一行都不增；落败方与拒写方只留审计痕，正式证位禁写。
    """
    user = require_dispatcher(authorization)
    lock_key = cert_lock_key(body.season_id, body.variety_id)  # 审定发证互斥占位键
    try:
        with immediate_txn() as conn:
            held = conn.execute(
                "SELECT holder FROM row_locks WHERE lock_key=?", (lock_key,)
            ).fetchone()
            if held and held["holder"] != user:
                raise _Refusal(
                    "证锁争用",
                    lock_key,
                    {"mutex": "审定发证互斥", "holder": held["holder"]},
                    "审定发证互斥被他人持有，本路仅留争用痕",
                )
            if not held:
                conn.execute(
                    """INSERT INTO row_locks(lock_key,holder,acquired_at,ttl_seconds)
                       VALUES (?,?,?,?)""",
                    (lock_key, user, now_iso(), 300),
                )
            dup = conn.execute(
                """SELECT cert_no FROM certificates
                   WHERE season_id=? AND variety_id=? AND cert_kind='formal'""",
                (body.season_id, body.variety_id),
            ).fetchone()
            if dup:
                raise _Refusal(
                    "正式证已存在拒写",
                    dup["cert_no"],
                    {"lock_key": lock_key},
                    "该品种本季已落正式证，禁止重发",
                )
            sealed = sealed_dus_for_variety(conn, body.season_id, body.variety_id)
            if not sealed:
                raise _Refusal(
                    "正式发证拒写",
                    lock_key,
                    {"reason": "DUS未封存", "mutex": "审定发证互斥"},
                    "未封存 DUS，禁止正式审定证回写",
                )
            before = conn.execute(
                """SELECT COUNT(*) c FROM certificates
                   WHERE season_id=? AND variety_id=? AND cert_kind='formal'""",
                (body.season_id, body.variety_id),
            ).fetchone()["c"]
            cert_no = _next_cert_no(conn, body.season_id)
            cur = conn.execute(
                """INSERT INTO certificates(season_id,variety_id,dus_id,cert_no,cert_kind,conclusion,created_at,created_by)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    body.season_id,
                    body.variety_id,
                    sealed["id"],
                    cert_no,
                    "formal",
                    body.conclusion,
                    now_iso(),
                    user,
                ),
            )
            after = conn.execute(
                """SELECT COUNT(*) c FROM certificates
                   WHERE season_id=? AND variety_id=? AND cert_kind='formal'""",
                (body.season_id, body.variety_id),
            ).fetchone()["c"]
            write_audit(
                conn,
                user,
                "正式审定发证",
                cert_no,
                {"before": before, "after": after, "dus_id": sealed["id"], "lock_key": lock_key},
            )
            cert_id = cur.lastrowid
            dus_id = sealed["id"]
    except _Refusal as r:
        # 业务事务已整笔回滚（正式证表零增），此刻另起短事务落拒写痕
        write_refusal_trace(user, r.action, r.target, r.payload)
        raise HTTPException(409, r.detail) from r
    return {
        "id": cert_id,
        "cert_no": cert_no,
        "formal_before": before,
        "formal_after": after,
        "dus_id": dus_id,
    }


class _Refusal(Exception):
    """拒写信号：先随业务事务整笔回滚，出事务后再落拒写痕（避免持锁写痕互等）。"""

    def __init__(self, action: str, target: str, payload: dict, detail: str):
        super().__init__(detail)
        self.action = action
        self.target = target
        self.payload = payload
        self.detail = detail
