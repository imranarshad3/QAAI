"""Regression tests for requirement-document upload.

Covers the Dec 4, 2026 bug where every upload failed with a 500: the router
called validate_upload / check_magic / safe_storage_path / extract_text with
arguments in the wrong order (and passed the ExtractedDocument object instead
of its text). Uploading the LittleLove documentation .md reproduced it live.
"""

from __future__ import annotations


def _project(client) -> str:
    r = client.post("/api/v1/projects", json={"name": "Docs", "description": "d"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_upload_markdown_succeeds_and_extracts_text(client):
    project_id = _project(client)
    body = b"# LittleLove\n\nKids clothes in Pakistan.\n"
    r = client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": ("notes.md", body, "text/markdown")},
    )
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["filename"] == "notes.md"
    assert doc["size_bytes"] == len(body)
    assert doc["processing_status"] == "extracted"
    assert doc["storage_path"].startswith("uploads/")
    assert doc["storage_path"].endswith(".md")
    assert "Kids clothes in Pakistan." in doc["extracted_text"]


def test_upload_unsupported_type_is_rejected_not_500(client):
    project_id = _project(client)
    r = client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": ("evil.exe", b"MZ...", "application/octet-stream")},
    )
    assert r.status_code == 422, r.text
    assert "Unsupported file type" in r.text


def test_upload_empty_file_is_rejected_not_500(client):
    project_id = _project(client)
    r = client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": ("empty.md", b"", "text/markdown")},
    )
    assert r.status_code == 422, r.text
    assert "empty" in r.text
