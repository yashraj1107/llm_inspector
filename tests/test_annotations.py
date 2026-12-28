import time
import uuid
import json
import pytest
from fastapi.testclient import TestClient

import llm_inspector
from llm_inspector.storage import get_connection
from llm_inspector.server import app
from llm_inspector.annotations import (
    annotate, get_annotation, delete_annotation, list_annotations
)

def test_annotations_pipeline(auto_inspector):
    conn = get_connection()
    
    # Create a real trace to annotate
    trace_id = "trace-anno-" + str(uuid.uuid4())
    with conn:
        conn.execute(
            "INSERT INTO traces (id, timestamp, provider, model, request_json, response_json, latency_ms, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (trace_id, time.time(), "openai", "gpt-4o", "{}", "{}", 150, "ok")
        )
        
    print(f"\nCreated mock trace for testing annotations: {trace_id}")
    
    try:
        # 1. Annotate a real trace with rating=1 and note="Good response"
        print("\n[1] Annotating trace with rating=1, note='Good response'...")
        res1 = annotate(trace_id, rating=1, note="Good response")
        print(f"    Returned: {res1}")
        assert res1["trace_id"] == trace_id
        assert res1["rating"] == 1
        assert res1["note"] == "Good response"
        assert "annotation_id" in res1
        assert "updated_at" in res1
        print("    PASS: Annotation created successfully.")
        
        # 2. Call get_annotation() for that trace
        print("\n[2] Calling get_annotation()...")
        res2 = get_annotation(trace_id)
        print(f"    Returned: {res2}")
        assert res2 is not None
        assert res2["annotation_id"] == res1["annotation_id"]
        assert res2["rating"] == 1
        assert res2["note"] == "Good response"
        print("    PASS: get_annotation matches created state.")
        
        # Sleep for a moment to guarantee updated_at changes
        time.sleep(0.01)
        
        # 3. Update the annotation to rating=-1 and note="Changed mind"
        print("\n[3] Updating annotation to rating=-1, note='Changed mind'...")
        res3 = annotate(trace_id, rating=-1, note="Changed mind")
        print(f"    Returned: {res3}")
        assert res3["annotation_id"] == res1["annotation_id"]
        assert res3["rating"] == -1
        assert res3["note"] == "Changed mind"
        assert res3["updated_at"] != res1["updated_at"]
        print("    PASS: Annotation updated successfully.")
        
        # 4. Call list_annotations(rating=-1) and list_annotations(rating=1)
        print("\n[4] Listing annotations...")
        neg_list = list_annotations(rating=-1)
        pos_list = list_annotations(rating=1)
        print(f"    Thumbs Down count: {len(neg_list)}")
        print(f"    Thumbs Up count: {len(pos_list)}")
        assert any(x["trace_id"] == trace_id for x in neg_list)
        assert not any(x["trace_id"] == trace_id for x in pos_list)
        print("    PASS: list_annotations filtering correct.")
        
        # 5. Delete the annotation
        print("\n[5] Deleting annotation...")
        delete_annotation(trace_id)
        res5 = get_annotation(trace_id)
        assert res5 is None
        print("    PASS: get_annotation returns None after delete.")
        
        # 6. Delete on trace with no annotation is a no-op
        print("\n[6] Verifying delete no-op on non-existent annotation...")
        delete_annotation(trace_id)  # should not raise
        print("    PASS: delete_annotation is a no-op.")
        
        # 7. Confirm ValueError on invalid rating
        print("\n[7] Verifying ValueError on invalid rating...")
        with pytest.raises(ValueError):
            annotate(trace_id, rating=0)
        with pytest.raises(ValueError):
            annotate(trace_id, rating=2)
        print("    PASS: ValueError raised for invalid ratings.")
        
        # 8. Real API call through FastAPI test client
        print("\n[8] Testing REST API endpoints using TestClient...")
        client = TestClient(app, base_url="http://localhost")
        
        # POST /api/traces/{trace_id}/annotate
        resp_post = client.post(
            f"/api/traces/{trace_id}/annotate",
            json={"rating": 1, "note": "API created note"}
        )
        print(f"    POST /annotate status: {resp_post.status_code}")
        print(f"    POST /annotate body: {resp_post.json()}")
        assert resp_post.status_code == 200
        data = resp_post.json()
        assert data["trace_id"] == trace_id
        assert data["rating"] == 1
        assert data["note"] == "API created note"
        
        # GET /api/traces/{trace_id}/annotation
        resp_get = client.get(f"/api/traces/{trace_id}/annotation")
        print(f"    GET /annotation status: {resp_get.status_code}")
        assert resp_get.status_code == 200
        assert resp_get.json()["note"] == "API created note"
        
        # GET /api/traces/{trace_id} (check embedded annotation)
        resp_trace_detail = client.get(f"/api/traces/{trace_id}")
        print(f"    GET /traces/{trace_id} status: {resp_trace_detail.status_code}")
        assert resp_trace_detail.status_code == 200
        detail_data = resp_trace_detail.json()
        assert "annotation" in detail_data
        assert detail_data["annotation"] is not None
        assert detail_data["annotation"]["rating"] == 1
        assert detail_data["annotation"]["note"] == "API created note"
        
        # DELETE /api/traces/{trace_id}/annotation
        resp_del = client.delete(
            f"/api/traces/{trace_id}/annotation",
            headers={"Content-Type": "application/json"},
        )
        print(f"    DELETE /annotation status: {resp_del.status_code}")
        assert resp_del.status_code == 200
        assert resp_del.json() == {"deleted": True}
        
        # GET /api/traces/{trace_id}/annotation (should 404)
        resp_get_missing = client.get(f"/api/traces/{trace_id}/annotation")
        print(f"    GET /annotation 404 status: {resp_get_missing.status_code}")
        assert resp_get_missing.status_code == 404
        
        print("    PASS: API endpoints verified successfully.")
        
    finally:
        # Cleanup
        with conn:
            conn.execute("DELETE FROM annotations WHERE trace_id = ?", (trace_id,))
            conn.execute("DELETE FROM traces WHERE id = ?", (trace_id,))
        conn.close()

    print("\nALL ANNOTATION TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_annotations_pipeline()
