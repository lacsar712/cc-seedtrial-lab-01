"""st_f01 争用失败测：两路并发抢「审定发证互斥」，无锁则双成。

占位键「审定发证互斥」（cert:{season}:{variety}）：两调度员同刻正式发证，
恰一路 200 落证，落败方仅记证锁争用痕、正式证位禁写。
"""
import threading

from fastapi.testclient import TestClient

import app as appmod
from auth import issue_token


def _seal_rice(client, auth):
    seasons = client.get("/api/trials/seasons", headers=auth).json()["items"]
    season = [s for s in seasons if s["code"] == "SQ-2025A"][0]
    vars_ = client.get("/api/trials/varieties", headers=auth).json()["items"]
    rice = [v for v in vars_ if v["code"] == "VN-RY-01"][0]
    up = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": season["id"],
            "variety_id": rice["id"],
            "specificity": 0.9,
            "uniformity": 0.88,
            "stability": 0.82,
        },
    )
    assert up.status_code == 200
    seal = client.post(f"/api/dus/{up.json()['id']}/seal", headers=auth)
    assert seal.status_code == 200
    return season["id"], rice["id"]


def test_dual_issuance_only_one_wins(client, auth):
    season_id, variety_id = _seal_rice(client, auth)
    other_auth = {"Authorization": f"Bearer {issue_token('dispatcher_b', 'dispatcher')}"}
    lock_key = f"cert:{season_id}:{variety_id}"

    barrier = threading.Barrier(2)
    results = []

    def fire(hdrs):
        # 每线程自带客户端，保证两路真并发
        with TestClient(appmod.app) as cli:
            barrier.wait()
            r = cli.post(
                "/api/certificates/post_formal",
                headers=hdrs,
                json={"season_id": season_id, "variety_id": variety_id, "conclusion": "并发竞发"},
            )
            results.append(r.status_code)

    t1 = threading.Thread(target=fire, args=(auth,))
    t2 = threading.Thread(target=fire, args=(other_auth,))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert sorted(results) == [200, 409], f"无锁双成: {results}"
    # 正式证位恰一行，证号不重复
    items = client.get(f"/api/certificates?season_id={season_id}", headers=auth).json()["items"]
    formal = [c for c in items if c["variety_id"] == variety_id and c["cert_kind"] == "formal"]
    assert len(formal) == 1
    # 落败方仅留证锁争用痕
    logs = client.get("/api/audit/logs", headers=auth, params={"action": "证锁争用"}).json()["items"]
    assert any(log["target"] == lock_key for log in logs), "落败方须留证锁争用痕"
    # 互斥占位键在锁册可见
    locks = client.get("/api/locks", headers=auth).json()["items"]
    assert any(row["lock_key"] == lock_key for row in locks), "审定发证互斥占位键须落锁册"
