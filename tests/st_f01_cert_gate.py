"""st_f01 失败测甲：未封存 DUS 仍插入 formal 审定证 → 必须整笔拒写、正式证表零增。

夹具「DUS未封存却落正式证CERT-试A」复现事故后，主链路「未封存DUS禁正式发证」要求：
1. 未封存再发正式证 → 409 且正式证表一行都不增（甲路径：同事务直写，不齐套整笔失败）；
2. 同事务拒写必须留可复核审计痕；
3. 证书册跨表联查须带出 DUS 封存戳，CERT-试A 行显「封存错位」；
4. 已被正式证引用的 DUS 禁止改口（联改 DUS 审查服务账实落库）；
5. 乙路径（影子草案/升正）已锁死，端点拒写。
"""


def _formal_rows(client, auth, season_id, variety_id):
    items = client.get(f"/api/certificates?season_id={season_id}", headers=auth).json()["items"]
    return [c for c in items if c["variety_id"] == variety_id and c["cert_kind"] == "formal"]


def test_unsealed_dus_formal_insert_zero_growth_and_traced(client, auth, incident):
    """未封存 DUS 再试正式发证：409、正式证表零增、拒写留痕可复核。"""
    # 事故品种（已落 CERT-试A）：再发须 409 且零增，留「正式证已存在拒写」痕
    before = len(_formal_rows(client, auth, incident["season_id"], incident["variety_id"]))
    r = client.post(
        "/api/certificates/post_formal",
        headers=auth,
        json={
            "season_id": incident["season_id"],
            "variety_id": incident["variety_id"],
            "conclusion": "未封存强发正式证",
        },
    )
    assert r.status_code == 409
    after_rows = _formal_rows(client, auth, incident["season_id"], incident["variety_id"])
    assert len(after_rows) == before  # 整笔失败，正式证表一行都不增
    dup_logs = client.get("/api/audit/logs", headers=auth, params={"action": "正式证已存在拒写"}).json()["items"]
    assert any(log["target"] == incident["cert_no"] for log in dup_logs), "重发拒写须留痕"

    # 无 DUS 品种（未封存即无封存戳）：强发须 409 且零增，留「正式发证拒写」痕
    vars_ = client.get("/api/trials/varieties", headers=auth).json()["items"]
    ck = [v for v in vars_ if v["code"] == "VN-CK-R"][0]
    before_ck = len(_formal_rows(client, auth, incident["season_id"], ck["id"]))
    r2 = client.post(
        "/api/certificates/post_formal",
        headers=auth,
        json={
            "season_id": incident["season_id"],
            "variety_id": ck["id"],
            "conclusion": "未封存强发正式证",
        },
    )
    assert r2.status_code == 409
    assert len(_formal_rows(client, auth, incident["season_id"], ck["id"])) == before_ck
    logs = client.get("/api/audit/logs", headers=auth, params={"action": "正式发证拒写"}).json()["items"]
    lock_key = f"cert:{incident['season_id']}:{ck['id']}"
    assert any(log["target"] == lock_key for log in logs), "未封存拒发须留可复核审计痕"


def test_formal_cert_row_exposes_seal_mismatch(client, auth, incident):
    """跨表联查落正式区账实：CERT-试A 行须带出 DUS 封存戳并显错位。"""
    items = client.get("/api/certificates", headers=auth).json()["items"]
    row = [c for c in items if c["cert_no"] == incident["cert_no"]][0]
    assert row["dus_status"] == "reviewing"
    assert row["dus_sealed_at"] is None
    assert row["ledger_ok"] is False  # 未封存却落正式证 = 封存错位，不得显绿


def test_dus_referenced_by_formal_cert_locked(client, auth, incident):
    """已被正式证引用的 DUS 禁止改口（DUS 审查服务账实落库联改）。"""
    r = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": incident["season_id"],
            "variety_id": incident["variety_id"],
            "specificity": 0.95,
            "uniformity": 0.95,
            "stability": 0.95,
        },
    )
    assert r.status_code == 409
    items = client.get("/api/dus", headers=auth).json()["items"]
    row = [d for d in items if d["id"] == incident["dus_id"]][0]
    assert row["status"] == "reviewing"
    assert float(row["specificity"]) == 0.91  # 分数未被改口


def test_shadow_draft_path_locked(client, auth, incident):
    """两路择一：甲路径同事务直发已定，乙路径草案/升正锁死拒写。"""
    r = client.post(
        "/api/certificates/draft",
        headers=auth,
        json={
            "season_id": incident["season_id"],
            "variety_id": incident["variety_id"],
            "conclusion": "试图走影子草案旁路",
        },
    )
    assert r.status_code == 409
    r2 = client.post(
        "/api/certificates/promote",
        headers=auth,
        json={"season_id": incident["season_id"], "variety_id": incident["variety_id"]},
    )
    assert r2.status_code == 409
