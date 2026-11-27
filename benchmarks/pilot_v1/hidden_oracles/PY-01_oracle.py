from fastapi.testclient import TestClient
from app.main import app


def test_hidden_expenses_crud_and_filter():
    client = TestClient(app)
    r1 = client.post("/api/expenses", json={"amount": 50000, "category": "food", "note": "pho"})
    assert r1.status_code in (200, 201)
    r2 = client.post("/api/expenses", json={"amount": 120000, "category": "transport", "note": "grab"})
    assert r2.status_code in (200, 201)
    bad = client.post("/api/expenses", json={"amount": -10, "category": "food", "note": "bad"})
    assert bad.status_code in (400, 422)
    filtered = client.get("/api/expenses", params={"category": "food"})
    assert filtered.status_code == 200
    body = filtered.json()
    items = body if isinstance(body, list) else body.get("items", [])
    assert len(items) == 1 and items[0]["category"] == "food"
