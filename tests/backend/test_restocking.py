"""
Tests for restocking API endpoints (recommendations and submitted orders).
"""
import pytest


class TestRestockingRecommendations:
    """Test suite for GET /api/restocking/recommendations."""

    def test_recommendations_structure(self, client):
        """Test the response shape for a mid-sized budget."""
        response = client.get("/api/restocking/recommendations?budget=5000")
        assert response.status_code == 200

        data = response.json()
        for field in ["budget", "total_cost", "remaining_budget", "full_restock_cost",
                      "lead_time_days", "recommendations"]:
            assert field in data
        assert len(data["recommendations"]) > 0

        rec = data["recommendations"][0]
        for field in ["sku", "name", "trend", "forecasted_demand", "current_stock", "shortfall",
                      "unit_cost", "lead_time_days", "recommended_quantity", "line_total",
                      "fully_covered"]:
            assert field in rec

    def test_zero_budget_recommends_nothing(self, client):
        """Test that a zero budget yields no recommendations."""
        data = client.get("/api/restocking/recommendations?budget=0").json()
        assert data["recommendations"] == []
        assert data["total_cost"] == 0
        assert data["lead_time_days"] == 0
        # Slider maximum must still be available at zero budget
        assert data["full_restock_cost"] > 0

    def test_negative_budget_rejected(self, client):
        """Test that a negative budget returns 400."""
        response = client.get("/api/restocking/recommendations?budget=-1")
        assert response.status_code == 400
        assert "detail" in response.json()

    def test_total_never_exceeds_budget(self, client):
        """Test that recommendations always fit inside the budget."""
        for budget in [10, 250, 1000, 5000, 12345.67]:
            data = client.get(f"/api/restocking/recommendations?budget={budget}").json()
            assert data["total_cost"] <= budget
            assert abs(data["total_cost"] + data["remaining_budget"] - budget) < 0.01

    def test_line_totals_and_quantities(self, client):
        """Test line totals and that no line exceeds its shortfall."""
        data = client.get("/api/restocking/recommendations?budget=8000").json()
        for rec in data["recommendations"]:
            assert 0 < rec["recommended_quantity"] <= rec["shortfall"]
            assert abs(rec["line_total"] - rec["recommended_quantity"] * rec["unit_cost"]) < 0.01
            assert rec["fully_covered"] == (rec["recommended_quantity"] == rec["shortfall"])
        assert abs(data["total_cost"] - sum(r["line_total"] for r in data["recommendations"])) < 0.01

    def test_lead_time_is_slowest_item(self, client):
        """Test that the order lead time is the maximum item lead time."""
        data = client.get("/api/restocking/recommendations?budget=8000").json()
        assert data["lead_time_days"] == max(r["lead_time_days"] for r in data["recommendations"])

    def test_full_budget_covers_every_shortfall(self, client):
        """Test that the full restock cost buys every shortfall in full."""
        full = client.get("/api/restocking/recommendations?budget=0").json()["full_restock_cost"]
        data = client.get(f"/api/restocking/recommendations?budget={full}").json()
        assert data["recommendations"]
        assert all(r["fully_covered"] for r in data["recommendations"])

    def test_items_without_shortfall_excluded(self, client):
        """Test that SKUs already stocked above forecast are never recommended."""
        data = client.get("/api/restocking/recommendations?budget=100000").json()
        assert all(r["shortfall"] > 0 for r in data["recommendations"])
        # MTR-304 has a decreasing forecast below its stock
        assert "MTR-304" not in [r["sku"] for r in data["recommendations"]]

    def test_most_urgent_first(self, client):
        """Test recommendations are ordered by urgency, highest first."""
        data = client.get("/api/restocking/recommendations?budget=100000").json()
        urgencies = [r["urgency"] for r in data["recommendations"]]
        assert urgencies == sorted(urgencies, reverse=True)


class TestRestockingOrders:
    """Test suite for POST/GET /api/restocking/orders."""

    def _valid_order(self, client, budget=5000):
        recs = client.get(f"/api/restocking/recommendations?budget={budget}").json()["recommendations"]
        return {
            "budget": budget,
            "items": [{"sku": r["sku"], "quantity": r["recommended_quantity"]} for r in recs],
        }

    def test_create_order(self, client):
        """Test submitting a valid order."""
        payload = self._valid_order(client)
        response = client.post("/api/restocking/orders", json=payload)
        assert response.status_code == 201

        order = response.json()
        assert order["id"].startswith("RST-")
        assert order["status"] == "Submitted"
        assert order["total_cost"] <= payload["budget"]
        assert order["lead_time_days"] == max(i["lead_time_days"] for i in order["items"])
        assert len(order["items"]) == len(payload["items"])
        assert "T" in order["expected_delivery"]

    def test_created_order_is_listed(self, client):
        """Test that a submitted order appears in the list, newest first."""
        created = client.post("/api/restocking/orders", json=self._valid_order(client)).json()
        listed = client.get("/api/restocking/orders")
        assert listed.status_code == 200
        orders = listed.json()
        assert orders[0]["id"] == created["id"]

    def test_server_ignores_client_prices(self, client):
        """Test that totals come from the catalog, not from the client."""
        payload = self._valid_order(client)
        payload["items"][0]["unit_cost"] = 0.01  # unknown extra field must not be trusted
        order = client.post("/api/restocking/orders", json=payload).json()
        assert order["items"][0]["unit_cost"] > 0.01

    def test_empty_order_rejected(self, client):
        """Test that an order with no items returns 400."""
        response = client.post("/api/restocking/orders", json={"budget": 1000, "items": []})
        assert response.status_code == 400

    def test_unknown_sku_rejected(self, client):
        """Test that an unknown SKU returns 400."""
        response = client.post("/api/restocking/orders",
                               json={"budget": 1000, "items": [{"sku": "NOPE-000", "quantity": 1}]})
        assert response.status_code == 400
        assert "unknown sku" in response.json()["detail"].lower()

    def test_non_positive_quantity_rejected(self, client):
        """Test that zero or negative quantities return 400."""
        for qty in [0, -5]:
            response = client.post("/api/restocking/orders",
                                   json={"budget": 1000, "items": [{"sku": "WDG-001", "quantity": qty}]})
            assert response.status_code == 400

    def test_over_budget_rejected(self, client):
        """Test that an order costing more than the budget returns 400."""
        response = client.post("/api/restocking/orders",
                               json={"budget": 10, "items": [{"sku": "WDG-001", "quantity": 100}]})
        assert response.status_code == 400
        assert "budget" in response.json()["detail"].lower()

    def test_invalid_body_returns_422(self, client):
        """Test that a malformed body fails Pydantic validation."""
        response = client.post("/api/restocking/orders", json={"items": []})
        assert response.status_code == 422
