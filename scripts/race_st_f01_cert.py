#!/usr/bin/env python3
"""st_f01 并发双请求压迫脚本：多路并发抢「审定发证互斥」正式发证。

P6 压迫目标 >110：默认 60 对 = 120 路并发 post_formal 同季同品种。
修复前（无锁）：多路 200 双成，正式证表多行、证号撞号 → 退出码 1。
修复后（同事务互斥）：恰一路 200 落证，其余 409 只留争用/拒写痕 → 退出码 0。

用法: python3 scripts/race_st_f01_cert.py [--base-url http://127.0.0.1:12801] [--pairs 60]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import threading
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = Path(os.environ.get("SEEDTRIAL_DB", str(ROOT / "data" / "seedtrial.db")))


def sha_password(pw: str) -> str:
    return hashlib.sha256(f"seedtrial::{pw}".encode()).hexdigest()


def call(base: str, method: str, path: str, token: str | None = None, body: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(
        base + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:
            return e.code, {}


def ensure_second_dispatcher() -> None:
    conn = sqlite3.connect(DB)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO users(username,password_hash,display_name,role) VALUES (?,?,?,?)",
            ("dispatcher_b", sha_password("seedtrial"), "审定调度员乙", "dispatcher"),
        )
        conn.commit()
    finally:
        conn.close()


def login(base: str, username: str) -> str:
    code, body = call(base, "POST", "/api/auth/login", body={"username": username, "password": "seedtrial"})
    if code != 200:
        raise SystemExit(f"登录失败 {username}: {code} {body}")
    return body["token"]


def setup_sealed_target(base: str, token: str, run_tag: str) -> tuple[int, int]:
    """自建压迫专用试验季：入试→小区→性状→DUS→封存，返回 (season_id, variety_id)。"""
    h = token
    code, seasons = call(base, "GET", "/api/trials/seasons", h)
    code, varieties = call(base, "GET", "/api/trials/varieties", h)
    rice = [v for v in varieties["items"] if v["code"] == "VN-RY-01"][0]
    code, season = call(
        base, "POST", "/api/trials/seasons", h,
        body={"code": f"SQ-RACE-{run_tag}", "crop": "水稻", "region": "长江中游", "year": 2026},
    )
    if code != 200:
        raise SystemExit(f"开压迫季失败: {code} {season}")
    season_id = season["id"]
    code, entry = call(base, "POST", "/api/trials/entries", h, body={"season_id": season_id, "variety_id": rice["id"], "entry_role": "candidate"})
    if code != 200:
        raise SystemExit(f"入试失败: {code} {entry}")
    code, _ = call(base, "POST", "/api/plots/batch", h, body={"season_id": season_id, "entry_id": entry["id"], "prefix": "PR", "replicates": 2, "plot_role": "candidate", "area_m2": 20.0})
    code, plots = call(base, "GET", f"/api/plots?season_id={season_id}", h)
    readings = [
        {"trait_code": t, "value_num": v}
        for t, v in {"T-PH": 105.0, "T-HD": 92.0, "T-YL": 520.0, "T-RS": 3.0, "T-GL": 2.0}.items()
    ]
    for p in plots["items"]:
        code, resp = call(base, "POST", "/api/phenotypes/batch", h, body={"plot_id": p["id"], "readings": readings})
        if code != 200:
            raise SystemExit(f"性状记载失败: {code} {resp}")
    code, dus = call(base, "POST", "/api/dus/reviews", h, body={"season_id": season_id, "variety_id": rice["id"], "specificity": 0.9, "uniformity": 0.9, "stability": 0.9})
    if code != 200:
        raise SystemExit(f"DUS 审查失败: {code} {dus}")
    code, sealed = call(base, "POST", f"/api/dus/{dus['id']}/seal", h)
    if code != 200:
        raise SystemExit(f"DUS 封存失败: {code} {sealed}")
    return season_id, rice["id"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:12801")
    ap.add_argument("--pairs", type=int, default=60, help="并发对数；总请求=2×对数（P6>110）")
    args = ap.parse_args()
    total = args.pairs * 2
    print(f"[race_st_f01_cert] 目标 {args.base_url} 并发 {args.pairs} 对 / {total} 路（P6>110）")

    ensure_second_dispatcher()
    tok_a = login(args.base_url, "dispatcher")
    tok_b = login(args.base_url, "dispatcher_b")
    run_tag = os.environ.get("RACE_TAG") or str(int(__import__("time").time()))
    season_id, variety_id = setup_sealed_target(args.base_url, tok_a, run_tag)
    print(f"[race] 压迫对象 season={season_id} variety={variety_id}（DUS 已封存）")

    barrier = threading.Barrier(total)
    results: list[int] = []
    lock = threading.Lock()

    def fire(token: str) -> None:
        barrier.wait()
        code, _ = call(
            args.base_url, "POST", "/api/certificates/post_formal", token,
            body={"season_id": season_id, "variety_id": variety_id, "conclusion": "并发压迫竞发"},
        )
        with lock:
            results.append(code)

    threads = [
        threading.Thread(target=fire, args=(tok_a if i % 2 == 0 else tok_b,))
        for i in range(total)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    won = results.count(200)
    refused = results.count(409)
    print(f"[race] 结果: 200×{won} 409×{refused} 其它×{len(results) - won - refused}")

    code, certs = call(args.base_url, "GET", f"/api/certificates?season_id={season_id}", tok_a)
    formal = [c for c in certs["items"] if c["variety_id"] == variety_id and c["cert_kind"] == "formal"]
    cert_nos = {c["cert_no"] for c in formal}
    print(f"[race] 正式证行数={len(formal)} 证号={sorted(cert_nos)}")

    q1 = urllib.parse.quote("证锁争用")
    q2 = urllib.parse.quote("正式证已存在拒写")
    code, contention = call(args.base_url, "GET", f"/api/audit/logs?action={q1}&limit=300", tok_a)
    code2, dup = call(args.base_url, "GET", f"/api/audit/logs?action={q2}&limit=300", tok_a)
    lock_key = f"cert:{season_id}:{variety_id}"
    traces = [l for l in contention["items"] + dup["items"] if l["target"] in (lock_key,) or l["target"].startswith("CERT-")]
    print(f"[race] 争用/拒写痕={len(traces)}")

    ok = won == 1 and len(formal) == 1 and len(cert_nos) == 1 and refused == total - 1
    print("[race] " + ("PASS 恰一路落证，落败方仅留痕" if ok else "FAIL 无锁双成，正式证位被多路写入"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
