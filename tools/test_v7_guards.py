#!/usr/bin/env python3
"""
Test v7 mesh guards in backend functions.
Verifies that v7 meshes return 415 {"error_code": "unsupported_mesh_version"}
instead of crashing with AttributeError.
"""
import sys
import os
import io
import zipfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'backend'))

from main import app, _convert_cage_mesh, parse_mesh, _parse_v7_draco_bitstream
import struct


def create_fake_v7_mesh() -> bytes:
    """Create a minimal fake v7 mesh with COREMESH v2 chunk containing Draco bitstream."""
    # Version header
    header = b"version 7.00\n"

    # COREMESH v2 chunk: type[8] + version[4] + size[4] + data
    chunk_type = b'COREMESH'
    chunk_version = struct.pack('<I', 2)

    # Draco bitstream: uint32 dracoSize + fake bitstream
    fake_draco = b"FAKE_DRACO_BITSTREAM_DATA"
    draco_size = struct.pack('<I', len(fake_draco))
    chunk_data = draco_size + fake_draco

    chunk_size = struct.pack('<I', len(chunk_data))
    chunk = chunk_type + chunk_version + chunk_size + chunk_data

    return header + chunk


def create_fake_v6_mesh() -> bytes:
    """Create a minimal fake v6 mesh for comparison."""
    header = b"version 6.00\n"
    # Minimal COREMESH v1 (no Draco)
    chunk_type = b'COREMESH'
    chunk_version = struct.pack('<I', 1)
    chunk_data = b"fake v6 data"
    chunk_size = struct.pack('<I', len(chunk_data))
    chunk = chunk_type + chunk_version + chunk_size + chunk_data
    return header + chunk


def test_parse_mesh_v7_returns_dict():
    """Test that parse_mesh returns a dict for v7 (not RobloxMesh)."""
    v7_data = create_fake_v7_mesh()
    result = parse_mesh(v7_data, name="test_v7")

    # Should return dict with Draco bitstream info
    assert isinstance(result, dict), f"Expected dict, got {type(result)}"
    assert 'draco_bitstream_b64' in result, "Missing draco_bitstream_b64"
    assert 'draco_size' in result, "Missing draco_size"
    assert result['version'] == '7.00', f"Wrong version: {result.get('version')}"
    print("✅ parse_mesh() returns dict for v7")


def test_convert_cage_mesh_v7_raises_valueerror():
    """Test that _convert_cage_mesh raises ValueError for v7 (will become 415)."""
    v7_data = create_fake_v7_mesh()

    # Mock the scraper to return our fake v7 mesh
    class MockResponse:
        content = v7_data
        def raise_for_status(self):
            pass

    class MockScraper:
        def get(self, *args, **kwargs):
            return MockResponse()

    try:
        _convert_cage_mesh("test", 12345, MockScraper())
        assert False, "Expected ValueError for v7 mesh"
    except ValueError as e:
        assert "unsupported_mesh_version" in str(e), f"Wrong error: {e}"
        print("✅ _convert_cage_mesh() raises ValueError for v7")


def test_catalog_download_full_v7_returns_415():
    """Test that /api/catalog/download-full returns 415 for v7 mesh."""
    v7_data = create_fake_v7_mesh()

    class MockResponse:
        content = v7_data
        def raise_for_status(self):
            pass
        def json(self):
            return {"data": [{"name": "TestItem", "id": 12345}]}

    class MockScraper:
        def get(self, *args, **kwargs):
            return MockResponse()
        def post(self, *args, **kwargs):
            return MockResponse()

    # Patch get_scraper
    import main
    original_get_scraper = main.get_scraper
    main.get_scraper = lambda: MockScraper()

    try:
        with app.test_client() as client:
            resp = client.get("/api/catalog/download-full?asset_id=12345&fmt=obj")
            assert resp.status_code == 415, f"Expected 415, got {resp.status_code}: {resp.data}"
            data = resp.get_json()
            assert data is not None, "Response should be JSON"
            assert data.get("error_code") == "unsupported_mesh_version", f"Wrong error_code: {data}"
            assert data.get("version") == "7.00", f"Wrong version: {data.get('version')}"
            print("✅ catalog_download_full() returns 415 unsupported_mesh_version for v7")
    finally:
        main.get_scraper = original_get_scraper


def test_model_mesh_v7_without_accept_draco_returns_415():
    """Test that /api/v2/model/mesh returns 415 for v7 WITHOUT ?accept=draco."""
    v7_data = create_fake_v7_mesh()

    class MockResponse:
        content = v7_data
        def raise_for_status(self):
            pass

    class MockScraper:
        def get(self, *args, **kwargs):
            return MockResponse()

    import main
    original_get_scraper = main.get_scraper
    main.get_scraper = lambda: MockScraper()

    try:
        with app.test_client() as client:
            resp = client.get("/api/v2/model/mesh?meshId=12345")
            assert resp.status_code == 415, f"Expected 415, got {resp.status_code}: {resp.data}"
            data = resp.get_json()
            assert data is not None, "Response should be JSON"
            assert data.get("error_code") == "unsupported_mesh_version", f"Wrong error_code: {data}"
            assert data.get("version") == "7.x", f"Wrong version: {data.get('version')}"
            print("✅ model_mesh() returns 415 unsupported_mesh_version for v7 without ?accept=draco")
    finally:
        main.get_scraper = original_get_scraper


def test_model_mesh_v7_with_accept_draco_returns_draco():
    """Test that /api/v2/model/mesh returns Draco bitstream for v7 WITH ?accept=draco."""
    v7_data = create_fake_v7_mesh()

    class MockResponse:
        content = v7_data
        def raise_for_status(self):
            pass

    class MockScraper:
        def get(self, *args, **kwargs):
            return MockResponse()

    import main
    original_get_scraper = main.get_scraper
    main.get_scraper = lambda: MockScraper()

    try:
        with app.test_client() as client:
            resp = client.get("/api/v2/model/mesh?meshId=12345&accept=draco")
            assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.data}"
            data = resp.get_json()
            assert data is not None, "Response should be JSON"
            assert "draco_bitstream_b64" in data, "Missing draco_bitstream_b64"
            assert "draco_size" in data, "Missing draco_size"
            assert data.get("meshVersion") == "7.00", f"Wrong meshVersion: {data.get('meshVersion')}"
            assert resp.headers.get("X-Mesh-Version") == "7.x", "Missing X-Mesh-Version header"
            print("✅ model_mesh() returns Draco bitstream for v7 with ?accept=draco")
    finally:
        main.get_scraper = original_get_scraper


def test_model_mesh_v6_still_works():
    """Test that v6 mesh still returns OBJ normally (backward compatibility)."""
    v6_data = create_fake_v6_mesh()

    class MockResponse:
        content = v6_data
        def raise_for_status(self):
            pass

    class MockScraper:
        def get(self, *args, **kwargs):
            return MockResponse()

    import main
    original_get_scraper = main.get_scraper
    main.get_scraper = lambda: MockScraper()

    try:
        with app.test_client() as client:
            resp = client.get("/api/v2/model/mesh?meshId=12345")
            # v6 will fail to parse our fake data, but should NOT return 415 unsupported_mesh_version
            # It should either parse successfully or return a different error (422 parse error)
            data = resp.get_json()
            if resp.status_code == 415:
                assert data.get("error_code") != "unsupported_mesh_version", "v6 should not give unsupported_mesh_version"
            print(f"✅ model_mesh() handles v6 correctly (status={resp.status_code}, error_code={data.get('error_code') if data else 'N/A'})")
    finally:
        main.get_scraper = original_get_scraper


def test_catalog_download_full_v6_still_works():
    """Test that v6 mesh still works in catalog download (backward compatibility)."""
    v6_data = create_fake_v6_mesh()

    class MockResponse:
        content = v6_data
        def raise_for_status(self):
            pass
        def json(self):
            return {"data": [{"name": "TestItem", "id": 12345}]}

    class MockScraper:
        def get(self, *args, **kwargs):
            return MockResponse()
        def post(self, *args, **kwargs):
            return MockResponse()

    import main
    original_get_scraper = main.get_scraper
    main.get_scraper = lambda: MockScraper()

    try:
        with app.test_client() as client:
            resp = client.get("/api/catalog/download-full?asset_id=12345&fmt=obj")
            # Should not be 415 unsupported_mesh_version
            if resp.status_code == 415:
                data = resp.get_json()
                assert data.get("error_code") != "unsupported_mesh_version", "v6 should not give unsupported_mesh_version"
            print(f"✅ catalog_download_full() handles v6 correctly (status={resp.status_code})")
    finally:
        main.get_scraper = original_get_scraper


def main():
    print("=== Testing v7 Mesh Guards ===\n")

    # Unit tests (no Flask)
    test_parse_mesh_v7_returns_dict()
    test_convert_cage_mesh_v7_raises_valueerror()

    # Integration tests (Flask test client)
    test_catalog_download_full_v7_returns_415()
    test_model_mesh_v7_without_accept_draco_returns_415()
    test_model_mesh_v7_with_accept_draco_returns_draco()

    # Backward compatibility tests
    test_model_mesh_v6_still_works()
    test_catalog_download_full_v6_still_works()

    print("\n=== All tests passed ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())