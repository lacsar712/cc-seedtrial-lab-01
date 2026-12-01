"""st_f01 失败测乙：审定证书页把未封存映成可发证假绿 → 必须拆假绿。

假绿分属不同服务，禁止单点救齐：
- 假绿一（证书服务 API）：证书册不交出 DUS 封存对照，未封存正式证被映成正常绿；
- 假绿二（证书页模板）：正式发证按钮不按封存态门控，未封存也亮「可发证」；
- 同窗对照（DUS 审查页）：封存戳与正式证号须同窗对读，禁止借证书页角标代签收。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CERT_VIEW = ROOT / "frontend" / "js" / "views" / "cert_view.js"
DUS_VIEW = ROOT / "frontend" / "js" / "views" / "dus_view.js"
APP_JS = ROOT / "frontend" / "js" / "app.js"


def test_api_does_not_paint_unsealed_as_issuable(client, auth, incident):
    """证书服务 API：未封存的正式证行必须显错位，不得回绿。"""
    items = client.get("/api/certificates", headers=auth).json()["items"]
    row = [c for c in items if c["cert_no"] == incident["cert_no"]][0]
    assert row["ledger_ok"] is False
    assert row["dus_status"] == "reviewing"
    assert row["dus_sealed_at"] is None


def test_cert_page_gates_formal_button_on_seal_state():
    """证书页模板：发证按钮按封存态门控，行级账实错位显红，草案旁路撤下。"""
    src = CERT_VIEW.read_text(encoding="utf-8")
    assert "certSealOk" in src, "发证按钮须按 DUS 封存态门控"
    assert "ledger_ok" in src, "证书行须渲染账实错位徽标"
    assert "封存错位" in src
    assert "draftCert" not in src and "promoteCert" not in src, "乙路径草案旁路须撤下"
    app_src = APP_JS.read_text(encoding="utf-8")
    assert "certSealOk" in app_src, "前端须由 DUS 册同源计算可发证态"


def test_dus_page_shows_formal_cert_crossref(client, auth, incident):
    """同窗对照：DUS 审查页须带出正式证号，与证书页封存戳对读。"""
    items = client.get("/api/dus", headers=auth).json()["items"]
    row = [d for d in items if d["id"] == incident["dus_id"]][0]
    assert incident["cert_no"] in (row["formal_cert_nos"] or "")
    src = DUS_VIEW.read_text(encoding="utf-8")
    assert "formal_cert_nos" in src, "DUS 页须渲染正式证号对照列"
